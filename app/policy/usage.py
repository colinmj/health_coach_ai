"""
Single home for tier and usage lookups shared by the policy modules and /user endpoints.

Every function takes a plain user_id: no FastAPI, no request context.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from db.connection import get_connection
from policy.tiers import (
    COOLDOWNS,
    FEATURE_MATRIX,
    FEATURE_MIN_TIER,
    TIERS,
    TOOL_LIMITS,
    Feature,
    tier_index,
)


# ─── Queries ──────────────────────────────────────────────────────────────────

def get_user_tier(user_id: int) -> str:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT tier FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()
    return row["tier"] if row else "free"


def get_tokens_used(user_id: int, period: str) -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT tokens_used FROM token_usage WHERE user_id = %s AND period = %s",
            (user_id, period),
        ).fetchone()
    return row["tokens_used"] if row else 0


def get_tool_usage_row(user_id: int, tool_name: str, date: str) -> dict | None:
    """Today's tool_usage row for one tool, or None."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT invocations, tokens_used, last_input_hash, last_result, last_invoked_at "
            "FROM tool_usage WHERE user_id = %s AND tool_name = %s AND date = %s",
            (user_id, tool_name, date),
        ).fetchone()


def get_monthly_tool_invocations(user_id: int, tool_name: str, month: str) -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(invocations), 0) AS total "
            "FROM tool_usage WHERE user_id = %s AND tool_name = %s AND month = %s",
            (user_id, tool_name, month),
        ).fetchone()
    return int(row["total"]) if row else 0


def get_tool_usage_for_period(user_id: int, date: str, month: str) -> tuple[dict[str, dict], dict[str, int]]:
    """Return ({tool_name: today's row}, {tool_name: invocations this month})."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT tool_name, invocations, last_invoked_at FROM tool_usage "
            "WHERE user_id = %s AND date = %s",
            (user_id, date),
        ).fetchall()
        monthly_rows = conn.execute(
            "SELECT tool_name, SUM(invocations) AS total FROM tool_usage "
            "WHERE user_id = %s AND month = %s GROUP BY tool_name",
            (user_id, month),
        ).fetchall()
    daily = {r["tool_name"]: r for r in rows}
    monthly = {r["tool_name"]: int(r["total"]) for r in monthly_rows}
    return daily, monthly


# ─── Pure helpers ─────────────────────────────────────────────────────────────

def parse_invoked_at(value: str | datetime | None) -> datetime | None:
    """Normalise a stored last_invoked_at (ISO string or datetime) to an aware UTC datetime."""
    if value is None:
        return None
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        dt = value
    else:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_in_cooldown(tool_name: str, last_invoked_at: str | datetime | None) -> bool:
    cooldown = COOLDOWNS.get(tool_name)
    last_dt = parse_invoked_at(last_invoked_at)
    if cooldown is None or last_dt is None:
        return False
    return datetime.now(timezone.utc) - last_dt < timedelta(minutes=cooldown)


def next_period_reset(now: datetime) -> str:
    """ISO timestamp of the first day of the next month (UTC), when monthly budgets reset."""
    if now.month == 12:
        return datetime(now.year + 1, 1, 1, tzinfo=timezone.utc).isoformat()
    return datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc).isoformat()


# ─── /user endpoint summaries ─────────────────────────────────────────────────

def get_feature_summary(user_id: int) -> dict:
    """Accessible features plus locked features from higher tiers, with upgrade messaging."""
    tier = get_user_tier(user_id)
    available = FEATURE_MATRIX.get(tier, set())
    accessible = sorted(f.value for f in available)
    locked = []
    for feature in Feature:
        if feature not in available:
            required = FEATURE_MIN_TIER.get(feature, "pro")
            # Only show locked features from the next tier up
            if tier_index(required) > tier_index(tier):
                locked.append({
                    "feature": feature.value,
                    "required_tier": required,
                    "upgrade_message": f"Available on {required.title()} and above.",
                })
    return {"tier": tier, "features": accessible, "locked": locked}


def get_token_usage_summary(user_id: int) -> dict:
    """Monthly token usage and quota for the current period."""
    tier = get_user_tier(user_id)
    monthly_limit = TIERS.get(tier, TIERS["free"])["monthly_tokens"]
    now = datetime.now(timezone.utc)
    period = now.strftime("%Y-%m")
    tokens_used = get_tokens_used(user_id, period)
    return {
        "tier": tier,
        "period": period,
        "tokens_used": tokens_used,
        "monthly_limit": monthly_limit,
        "remaining": max(0, monthly_limit - tokens_used),
        "percent_used": round(tokens_used / monthly_limit * 100, 1) if monthly_limit else 0,
        "resets_at": next_period_reset(now),
    }


def get_tool_usage_summary(user_id: int) -> dict:
    """Per-tool invocation counts, limits, and cooldown state."""
    tier = get_user_tier(user_id)
    now = datetime.now(timezone.utc)
    daily_rows, monthly_totals = get_tool_usage_for_period(
        user_id, now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
    )

    tools = []
    for tool_name, tier_limits in TOOL_LIMITS.items():
        limits = tier_limits.get(tier)
        daily_row = daily_rows.get(tool_name)
        last_invoked_at = daily_row["last_invoked_at"] if daily_row else None
        tools.append({
            "tool_name": tool_name,
            "daily_used": daily_row["invocations"] if daily_row else 0,
            "daily_limit": limits[0] if limits else None,
            "monthly_used": monthly_totals.get(tool_name, 0),
            "monthly_limit": limits[1] if limits else None,
            "last_invoked_at": last_invoked_at.isoformat() if isinstance(last_invoked_at, datetime) else last_invoked_at,
            "in_cooldown": is_in_cooldown(tool_name, last_invoked_at),
            "cooldown_minutes": COOLDOWNS.get(tool_name),
        })
    return {"tier": tier, "tools": tools}
