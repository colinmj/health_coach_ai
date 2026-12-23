"""
Token budget middleware.

Two-layer protection:
  1. check_budget — pre-flight monthly + per-query check; raises BudgetExhausted
     (api/deps.py exposes it as the check_budget_dependency route dependency)
  2. TokenBudgetCallback — LangChain callback, accumulates tokens mid-run and raises
     if the per-query cap is hit; persists usage after the run (including partial runs).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from policy.errors import BudgetExhausted
from policy.tiers import TIERS
from policy.usage import get_tokens_used, get_user_tier, next_period_reset
from db.connection import get_connection

logger = logging.getLogger(__name__)


# ─── DB helpers ───────────────────────────────────────────────────────────────

def increment_usage(user_id: int, tokens: int) -> None:
    """Add tokens to the current month's usage (upsert)."""
    period = datetime.now(timezone.utc).strftime("%Y-%m")
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO token_usage (user_id, period, tokens_used, updated_at)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, period)
            DO UPDATE SET
                tokens_used = token_usage.tokens_used + EXCLUDED.tokens_used,
                updated_at  = EXCLUDED.updated_at
            """,
            (user_id, period, tokens, now),
        )


# ─── Pre-flight check ─────────────────────────────────────────────────────────

def check_budget(user_id: int) -> dict:
    """
    Check monthly balance before any agent work starts.

    Returns budget context dict so the route can pass it to astream_run:
      {"user_id", "tier", "remaining", "per_query_cap"}

    Raises BudgetExhausted (HTTP 402 at the API layer) on:
      - monthly_budget_exhausted  — balance is zero
      - insufficient_budget       — remaining < 25% of per-query cap
    """
    now = datetime.now(timezone.utc)
    period = now.strftime("%Y-%m")
    tier = get_user_tier(user_id)
    tier_cfg = TIERS.get(tier, TIERS["free"])
    monthly_limit = tier_cfg["monthly_tokens"]
    per_query_cap = tier_cfg["per_query_tokens"]

    tokens_used = get_tokens_used(user_id, period)
    remaining = monthly_limit - tokens_used

    # First day of next month as reset hint for UI
    resets = next_period_reset(now)

    if remaining <= 0:
        raise BudgetExhausted({
            "error": "monthly_budget_exhausted",
            "message": "You've used your monthly token allocation. Your budget resets on the 1st.",
            "resets": resets,
            "tier": tier,
        })

    if remaining < per_query_cap * 0.25:
        raise BudgetExhausted({
            "error": "insufficient_budget",
            "message": f"You have {remaining:,} tokens remaining — not enough for a full query. Your budget resets on the 1st.",
            "remaining": remaining,
            "resets": resets,
            "tier": tier,
        })

    return {
        "user_id": user_id,
        "tier": tier,
        "remaining": remaining,
        "per_query_cap": per_query_cap,
    }


# ─── LangChain mid-run callback ───────────────────────────────────────────────

class TokenBudgetExceeded(Exception):
    """Raised mid-run when the per-query token cap is hit."""
    pass


class TokenBudgetCallback(BaseCallbackHandler):
    """
    Accumulates token usage across all LLM steps in a ReAct loop.
    Raises TokenBudgetExceeded if the per-query cap is hit.
    Persists total usage to DB after the run (call flush() in a finally block).
    """

    def __init__(self, user_id: int, per_query_cap: int) -> None:
        super().__init__()
        self.user_id = user_id
        self.per_query_cap = per_query_cap
        self._total_tokens = 0
        self._flushed = False

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for generations in response.generations:
            for gen in generations:
                usage = getattr(gen, "generation_info", None) or {}
                # Anthropic usage comes through generation_info
                input_tokens = usage.get("input_tokens", 0) or 0
                output_tokens = usage.get("output_tokens", 0) or 0
                # Also check response.llm_output for some providers
                if input_tokens == 0 and output_tokens == 0:
                    llm_out = response.llm_output or {}
                    usage_meta = llm_out.get("usage", {}) or {}
                    input_tokens = usage_meta.get("input_tokens", 0) or 0
                    output_tokens = usage_meta.get("output_tokens", 0) or 0
                self._total_tokens += input_tokens + output_tokens

        if self._total_tokens >= self.per_query_cap:
            logger.warning(
                "Per-query cap hit: user=%s used=%d cap=%d",
                self.user_id, self._total_tokens, self.per_query_cap,
            )
            raise TokenBudgetExceeded(
                f"Per-query token limit of {self.per_query_cap:,} reached."
            )

    def flush(self) -> None:
        """Persist accumulated tokens to DB. Call in a finally block."""
        if self._flushed or self._total_tokens == 0:
            return
        self._flushed = True
        try:
            increment_usage(self.user_id, self._total_tokens)
        except Exception:
            logger.exception("Failed to persist token usage for user %s", self.user_id)

    @property
    def total_tokens(self) -> int:
        return self._total_tokens
