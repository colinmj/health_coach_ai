"""
User tier, feature, and usage endpoints.

  GET /user/features   — accessible features + locked features with upgrade messaging
  GET /user/usage      — monthly token usage and quota
  GET /user/tool-usage — per-tool invocation counts, limits, and cooldown state
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from api.auth import get_current_user_id
from policy.usage import get_feature_summary, get_token_usage_summary, get_tool_usage_summary

router = APIRouter(prefix="/user", tags=["user"])


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/features")
async def get_user_features(user_id: int = Depends(get_current_user_id)) -> dict:
    """Return accessible features and locked features with upgrade messaging."""
    return get_feature_summary(user_id)


@router.get("/usage")
async def get_user_usage(user_id: int = Depends(get_current_user_id)) -> dict:
    """Return monthly token usage and quota for the current period."""
    return get_token_usage_summary(user_id)


@router.get("/tool-usage")
async def get_user_tool_usage(user_id: int = Depends(get_current_user_id)) -> dict:
    """Return per-tool invocation counts, limits, and cooldown state."""
    return get_tool_usage_summary(user_id)
