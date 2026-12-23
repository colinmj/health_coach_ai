"""
FastAPI-only wrappers around policy checks.

Policy functions take a plain user_id and raise domain exceptions (policy.errors);
these dependencies resolve the user and translate those exceptions to the same
HTTPException status codes and detail payloads clients have always received.

They are plain `def` on purpose: the checks hit Postgres, and FastAPI runs sync
dependencies in its threadpool instead of on the event loop.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException

from api.auth import get_current_user_id
from policy.errors import PolicyViolation
from policy.feature_gates import check_feature
from policy.tiers import Feature
from policy.token_budget import check_budget


def policy_http_error(exc: PolicyViolation) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def require_feature(feature: Feature):
    """
    Dependency factory: HTTP 403 if the current user's tier lacks the feature.

    Usage:
        @router.post("/analysis/regression")
        async def regression(_: None = require_feature(Feature.LINEAR_REGRESSION)):
    """
    def dependency(user_id: int = Depends(get_current_user_id)) -> None:
        try:
            check_feature(user_id, feature)
        except PolicyViolation as exc:
            raise policy_http_error(exc) from exc
    return Depends(dependency)


def check_budget_dependency(
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """HTTP 402 if the monthly budget can't cover a query; otherwise the budget context dict."""
    try:
        return check_budget(user_id)
    except PolicyViolation as exc:
        raise policy_http_error(exc) from exc
