"""Single source of truth for which Claude models the app uses.

Each constant can be overridden by an environment variable of the same name.
"""

import os
from typing import Any

from dotenv import load_dotenv

# These constants are read at import time, so .env must be loaded first.
load_dotenv()


def _model(env_var: str, default: str) -> str:
    return os.getenv(env_var, "").strip() or default


MAIN_MODEL = _model("MAIN_MODEL", "claude-sonnet-5-5")              # chat and workout-builder agents
FAST_MODEL = _model("FAST_MODEL", "claude-haiku-5-5")               # follow-ups, goal actions
VISION_MODEL = _model("VISION_MODEL", "claude-sonnet-5-5")          # form analysis, progress photos
EXTRACTION_MODEL = _model("EXTRACTION_MODEL", "claude-sonnet-5-5")  # bloodwork, workout parsing


def response_text(response: Any) -> str:
    """Return the text of an Anthropic SDK response, skipping thinking blocks.

    Current models can start a response with a thinking block, so content[0] is not
    necessarily the answer.
    """
    return "".join(block.text for block in response.content if block.type == "text").strip()
