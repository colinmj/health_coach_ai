# Backward-compat shim — logic lives in runner.py / context.py / followups.py
from agent.runner import run, astream_run  # noqa: F401
from agent.context import build_context_block  # noqa: F401
