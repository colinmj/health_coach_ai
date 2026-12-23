"""Stripe event dispatch (policy/billing.py). DB writes are mocked."""

from unittest.mock import patch

import pytest

from policy import billing


def _event(type_, obj):
    return {"type": type_, "data": {"object": obj}}


@pytest.fixture
def writes():
    with patch("policy.billing._update_user_tier") as tier, \
         patch("policy.billing._update_subscription_status") as status:
        yield tier, status


def test_subscription_with_known_price_sets_tier(writes):
    sub = {"customer": "cus_1", "status": "active", "items": {"data": [{"price": {"id": "price_test"}}]}}
    with patch.dict("policy.billing.STRIPE_PRICE_TO_TIER", {"price_test": "pro"}):
        billing.handle_stripe_event(_event("customer.subscription.updated", sub))
    writes[0].assert_called_once_with("cus_1", "pro", "active")


def test_unknown_price_writes_nothing(writes):
    sub = {"customer": "cus_1", "items": {"data": [{"price": {"id": "price_unknown"}}]}}
    billing.handle_stripe_event(_event("customer.subscription.created", sub))
    writes[0].assert_not_called()


def test_deleted_reverts_to_free(writes):
    billing.handle_stripe_event(_event("customer.subscription.deleted", {"customer": "cus_1"}))
    writes[0].assert_called_once_with("cus_1", "free", "cancelled")


def test_payment_failed_marks_past_due(writes):
    billing.handle_stripe_event(_event("invoice.payment_failed", {"customer": "cus_1"}))
    writes[1].assert_called_once_with("cus_1", "past_due")


def test_payment_succeeded_without_known_price_marks_active(writes):
    billing.handle_stripe_event(_event("invoice.payment_succeeded", {"customer": "cus_1", "lines": {"data": []}}))
    writes[1].assert_called_once_with("cus_1", "active")


def test_unhandled_event_is_ignored(writes):
    billing.handle_stripe_event(_event("charge.refunded", {}))
    writes[0].assert_not_called()
    writes[1].assert_not_called()
