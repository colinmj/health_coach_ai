"""Policy layer: domain exceptions, and their translation to the same HTTP errors as before."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api.deps import check_budget_dependency, require_feature
from policy.errors import BudgetExhausted, FeatureNotAvailable, ToolLimitReached
from policy.feature_gates import check_feature
from policy.tiers import TIERS, TOOL_LIMITS, Feature, FEATURE_MATRIX
from policy.token_budget import check_budget
from policy.tool_limits import check_tool_limits
from policy.usage import is_in_cooldown, next_period_reset, parse_invoked_at


def _locked_feature(tier: str) -> Feature:
    return next(f for f in Feature if f not in FEATURE_MATRIX.get(tier, set()))


# ─── usage helpers ────────────────────────────────────────────────────────────

def test_next_period_reset_rolls_over_december():
    assert next_period_reset(datetime(2026, 12, 23, tzinfo=timezone.utc)) == "2027-01-01T00:00:00+00:00"
    assert next_period_reset(datetime(2026, 3, 5, tzinfo=timezone.utc)) == "2026-04-01T00:00:00+00:00"


def test_parse_invoked_at_handles_strings_naive_and_none():
    assert parse_invoked_at(None) is None
    assert parse_invoked_at("2026-01-01T10:00:00Z").tzinfo is not None
    naive = parse_invoked_at(datetime(2026, 1, 1, 10))
    assert naive.tzinfo == timezone.utc


def test_is_in_cooldown():
    with patch("policy.usage.COOLDOWNS", {"t": 60}):
        recent = datetime.now(timezone.utc) - timedelta(minutes=5)
        old = datetime.now(timezone.utc) - timedelta(minutes=90)
        assert is_in_cooldown("t", recent.isoformat()) is True
        assert is_in_cooldown("t", old) is False
        assert is_in_cooldown("t", None) is False
        assert is_in_cooldown("other", recent) is False


# ─── feature gate ─────────────────────────────────────────────────────────────

def test_check_feature_raises_with_original_detail():
    feature = _locked_feature("free")
    with patch("policy.feature_gates.get_user_tier", return_value="free"):
        with pytest.raises(FeatureNotAvailable) as ei:
            check_feature(1, feature)
    assert ei.value.status == 403
    assert ei.value.detail["error"] == "feature_not_available"
    assert ei.value.detail["current_tier"] == "free"
    assert ei.value.detail["feature"] == feature.value


def test_require_feature_maps_to_http_403():
    feature = _locked_feature("free")
    dep = require_feature(feature).dependency
    with patch("policy.feature_gates.get_user_tier", return_value="free"):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(dep(user_id=1))
    assert ei.value.status_code == 403
    assert ei.value.detail["error"] == "feature_not_available"


# ─── token budget ─────────────────────────────────────────────────────────────

def test_check_budget_ok_returns_context():
    cap = TIERS["free"]["per_query_tokens"]
    with patch("policy.token_budget.get_user_tier", return_value="free"), \
         patch("policy.token_budget.get_tokens_used", return_value=0):
        assert check_budget(7) == {
            "user_id": 7, "tier": "free",
            "remaining": TIERS["free"]["monthly_tokens"], "per_query_cap": cap,
        }


@pytest.mark.parametrize("used_offset, error", [(0, "monthly_budget_exhausted"), (1, "insufficient_budget")])
def test_check_budget_dependency_maps_to_http_402(used_offset, error):
    limit = TIERS["free"]["monthly_tokens"]
    with patch("policy.token_budget.get_user_tier", return_value="free"), \
         patch("policy.token_budget.get_tokens_used", return_value=limit - used_offset):
        with pytest.raises(BudgetExhausted):
            check_budget(1)
        with pytest.raises(HTTPException) as ei:
            asyncio.run(check_budget_dependency(user_id=1))
    assert ei.value.status_code == 402
    assert ei.value.detail["error"] == error


# ─── tool limits ──────────────────────────────────────────────────────────────

def test_check_tool_limits_raises_domain_error():
    tool, tier_limits = next((t, l) for t, l in TOOL_LIMITS.items() if any(l.values()))
    tier, (daily, _monthly) = next((t, v) for t, v in tier_limits.items() if v)
    with patch("policy.tool_limits.get_tool_usage_row", return_value={"invocations": daily}):
        with pytest.raises(ToolLimitReached) as ei:
            check_tool_limits(1, tool, tier)
    assert ei.value.status == 429
    assert ei.value.detail["error"] == "daily_limit_reached"
