"""
Domain exceptions raised by policy checks.

Each carries the HTTP-ish `status` and the `detail` payload clients already receive,
so the API layer (api/deps.py) can translate them without rebuilding the messages.
Policy code itself never imports FastAPI.
"""

from __future__ import annotations


class PolicyViolation(Exception):
    status: int = 400

    def __init__(self, detail: dict) -> None:
        super().__init__(detail.get("message", detail.get("error", "")))
        self.detail = detail


class FeatureNotAvailable(PolicyViolation):
    """The user's tier does not include the requested feature."""
    status = 403


class BudgetExhausted(PolicyViolation):
    """Pre-flight: not enough monthly token budget to start a query.

    Distinct from token_budget.TokenBudgetExceeded, which is raised mid-run.
    """
    status = 402


class ToolLimitReached(PolicyViolation):
    """Daily or monthly invocation cap for a tool has been hit."""
    status = 429
