"""Parse free-text or photo workout notes into structured JSON (Claude-backed)."""

import base64
import json
import os
import time
from datetime import date

import anthropic

from agent.models import EXTRACTION_MODEL, response_text

_PARSE_PROMPT = """You are a fitness data extractor. Extract the workout details from the provided text or image.

Return ONLY a valid JSON object with this exact shape — no prose, no markdown fences:
{{
  "title": "<workout title or null>",
  "date": "<YYYY-MM-DD or today's date if not specified>",
  "exercises": [
    {{
      "name": "<exercise name>",
      "sets": [
        {{
          "reps": <integer or null>,
          "weight": <number exactly as written, or null>,
          "weight_unit": "<kg or lbs>",
          "rpe": <float 1-10 or null>,
          "set_type": "normal"
        }}
      ]
    }}
  ],
  "warnings": ["<any ambiguities or assumptions made>"]
}}

Rules:
- Do NOT convert weights. Report "weight" exactly as written and "weight_unit" as the unit it was written in
- weight_unit must be "kg" or "lbs" (lb, lbs, pounds, # → "lbs"; kg, kgs, kilos → "kg")
- If a weight has no unit, use the user's default unit: {default_unit}
- Write exercise names in full, standard form so they can be matched to an exercise library:
  expand abbreviations (RDL → Romanian Deadlift, OHP → Overhead Press, DB → Dumbbell, BB → Barbell)
  and include the equipment when it is stated (e.g. "Bench Press (Dumbbell)")
- Unknown values must be null — never guess
- If no date is detected use today's date: {today}
- set_type should be "normal" unless clearly indicated as warmup, dropset, or failure"""

LB_TO_KG = 0.45359237
_LBS_ALIASES = {"lb", "lbs", "pound", "pounds", "#"}


def _normalize_unit(raw: object, default: str) -> str:
    unit = str(raw).strip().lower() if raw else ""
    if unit in _LBS_ALIASES:
        return "lbs"
    if unit in {"kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"}:
        return "kg"
    return default


def _normalize_weights(parsed: dict, default_unit: str) -> None:
    """Convert model-reported {weight, weight_unit} sets into canonical weight_kg.

    Sets each exercise's ``weight_unit`` to the unit of its first weighted set
    (or the user's default) so the UI can display the lift in the unit it was logged in.
    Mutates ``parsed`` in place.
    """
    for ex in parsed.get("exercises", []):
        ex_unit: str | None = None
        for s in ex.get("sets", []):
            unit = _normalize_unit(s.pop("weight_unit", None), default_unit)
            weight = s.pop("weight", None)
            if weight is None:
                # Tolerate the legacy shape if the model returns weight_kg directly
                s.setdefault("weight_kg", None)
                continue
            try:
                weight = float(weight)
            except (TypeError, ValueError):
                s["weight_kg"] = None
                continue
            s["weight_kg"] = weight * LB_TO_KG if unit == "lbs" else weight
            ex_unit = ex_unit or unit
        ex["weight_unit"] = ex_unit or default_unit


def parse_workout_input(
    text: str | None,
    image_bytes: bytes | None,
    user_units: str = "metric",
) -> dict:
    """Call Claude to extract structured workout JSON from free-text or an image.

    Returns a dict with keys: title, date, exercises, warnings.
    Each exercise has: name, weight_unit ("kg" | "lbs", as logged), and
    sets (list of {reps, weight_kg, rpe, set_type}); weight_kg is always kilograms.
    Returns {"exercises": [], "warnings": ["Could not parse workout"]} on failure.
    """
    today = date.today().isoformat()
    default_unit = "lbs" if user_units == "imperial" else "kg"
    prompt_text = _PARSE_PROMPT.format(today=today, default_unit=default_unit)

    content: list[dict] = []

    if image_bytes is not None:
        b64 = base64.standard_b64encode(image_bytes).decode()
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": b64,
            },
        })

    if text:
        content.append({"type": "text", "text": f"Workout notes:\n{text}"})

    content.append({"type": "text", "text": prompt_text})

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    _MAX_RETRIES = 3
    for attempt in range(_MAX_RETRIES):
        try:
            response = client.messages.create(
                model=EXTRACTION_MODEL,
                max_tokens=4096,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": content}],
            )
            break
        except anthropic._exceptions.OverloadedError:
            if attempt == _MAX_RETRIES - 1:
                return {"exercises": [], "warnings": ["AI service is temporarily overloaded. Please try again."]}
            time.sleep(2 ** attempt)

    raw = response_text(response)
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {"exercises": [], "warnings": ["Could not parse workout"]}

    # Ensure required keys are present
    parsed.setdefault("title", None)
    parsed.setdefault("date", today)
    parsed.setdefault("exercises", [])
    parsed.setdefault("warnings", [])
    _normalize_weights(parsed, default_unit)

    return parsed
