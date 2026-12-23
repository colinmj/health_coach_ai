import datetime

import analytics.goals as goals_analytics
import analytics.trends as trends_analytics
from agent.tools._config import build_source_map
from agent import sessions
from db.connection import get_connection


def _fetch_compliance_map(user_id: int) -> dict:
    """Return latest compliance row per action_id for the given user."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT ON (action_id)
                action_id, actual_value, met, week_start_date
            FROM action_compliance
            WHERE user_id = %s
            ORDER BY action_id, week_start_date DESC
            """,
            (user_id,),
        ).fetchall()
    return {r["action_id"]: r for r in rows}


def _format_goals_lines(goals: list, compliance_map: dict, soon: datetime.date) -> list[str]:
    """Render goals and their actions into a list of text lines."""
    lines: list[str] = []
    if not goals:
        lines.append("No active goals.\n")
        return lines

    for g in goals:
        goal_label = g.get("title") or g["goal_text"]
        lines.append(f"### Goal ({goal_label}, status={g['status']})")
        if g.get("target_date"):
            lines.append(f"  Target date: {g['target_date']}")
        if g.get("domains"):
            lines.append(f"  Domains: {', '.join(g['domains'])}")
        if not g.get("actions"):
            lines.append(f"  Monitoring only (no actions): {g['goal_text']}")
        for a in g.get("actions", []):
            comp = compliance_map.get(a["id"])
            if comp:
                actual = comp["actual_value"] if comp["actual_value"] is not None else "no data"
                met_str = {True: "✅", False: "❌", None: "—"}.get(comp["met"], "—")
                lines.append(
                    f"  Action: {a['action_text']} "
                    f"[{met_str} actual={actual}, target={a['target_value']}]"
                )
            else:
                lines.append(f"  Action: {a['action_text']} [no compliance data yet]")
    return lines


def _fetch_user_profile(user_id: int) -> dict:
    """Return user profile fields used in system prompt construction."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT name, units, date_of_birth, sex, height_cm, training_iq,
                   injuries, health_conditions, workout_source
            FROM users WHERE id = %s
            """,
            (user_id,),
        ).fetchone()
    return dict(row) if row else {}


def _format_health_lines(profile: dict) -> list[str]:
    """Render free-text injuries and health conditions as single-line profile entries."""
    return [
        # Collapse whitespace so multi-line input can't break the block's markdown structure.
        f"- {label}: {' '.join((profile.get(key) or '').split()) or 'not specified'}"
        for key, label in (
            ("injuries", "Injuries / movement restrictions"),
            ("health_conditions", "Health conditions"),
        )
    ]


def build_context_block(user_id: int, current_session_id: int | None = None, source_map: dict | None = None) -> str:
    """Assemble the structured context block injected into the agent system prompt."""
    today = datetime.date.today()
    soon = today + datetime.timedelta(days=7)

    profile = _fetch_user_profile(user_id)
    units = profile.get("units", "metric")
    goals = goals_analytics.get_goals_with_actions(user_id)
    pinned_insights = [i for i in goals_analytics.get_active_insights(user_id) if i.get("pinned")]
    compliance_map = _fetch_compliance_map(user_id)
    if source_map is None:
        source_map = build_source_map(user_id)

    _DOMAIN_LABELS = {
        "strength":         "Strength training",
        "recovery":         "Recovery & sleep",
        "body_composition": "Body composition",
        "nutrition":        "Nutrition",
        "bloodwork":        "Bloodwork",
    }
    integration_lines = []
    for domain, label in _DOMAIN_LABELS.items():
        if domain in source_map:
            integration_lines.append(f"- {label}: {source_map[domain]}")
        else:
            integration_lines.append(f"- {label}: not connected")

    profile_lines = [f"- Units: {units}"]
    if profile.get("name"):
        profile_lines.insert(0, f"- Name: {profile['name']}")
    if profile.get("date_of_birth"):
        dob = datetime.date.fromisoformat(profile["date_of_birth"])
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        profile_lines.append(f"- Age: {age}")
    if profile.get("sex"):
        profile_lines.append(f"- Sex: {profile['sex']}")
    if profile.get("height_cm"):
        profile_lines.append(f"- Height: {profile['height_cm']} cm")
    profile_lines.append(f"- Training IQ: {profile.get('training_iq') or 'not set'}")
    profile_lines.extend(_format_health_lines(profile))
    workout_source = profile.get("workout_source") or "hevy"
    profile_lines.append(f"- Workout logging: {workout_source}")

    lines = [
        "## User profile\n" + "\n".join(profile_lines) + "\n",
        "## Connected integrations\n" + "\n".join(integration_lines) + "\n",
    ]
    lines.append("## Current goals and actions\n")
    lines.extend(_format_goals_lines(goals, compliance_map, soon))

    if pinned_insights:
        lines.append("\n## Pinned insights")
        for i in pinned_insights:
            lines.append(f"- [{i['correlative_tool']}] {i['insight']} (effect={i['effect']}, confidence={i['confidence']})")

    trends_block = trends_analytics.build_trends_block(user_id)
    if trends_block:
        lines.append(f"\n{trends_block}")

    recent_context = sessions.get_recent_context(user_id, exclude_session_id=current_session_id)
    if recent_context:
        lines.append(
            "\n> ⚠️ Prior session context (below) is for conversational continuity only. "
            "Exercise names, weights, reps, and set counts in it may be incorrect — "
            "they were generated by this model and must NOT be cited as data. "
            "Always re-fetch specific workout data via tools.\n"
        )
        lines.append(f"\n{recent_context}")

    return "\n".join(lines)
