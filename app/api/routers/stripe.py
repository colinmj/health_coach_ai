"""
Stripe webhook handler.

Tier changes are driven entirely by Stripe events — the users table is always
the source of truth for the current tier.

Register POST /webhooks/stripe in the Stripe dashboard with these events:
  - customer.subscription.created
  - customer.subscription.updated
  - customer.subscription.deleted
  - invoice.payment_failed
  - invoice.payment_succeeded
"""

from __future__ import annotations

import logging
import os

import stripe
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from policy.billing import handle_stripe_event

logger = logging.getLogger(__name__)

router = APIRouter(tags=["stripe"])


# ─── Webhook endpoint ─────────────────────────────────────────────────────────

@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request) -> dict:
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

    if not webhook_secret:
        raise HTTPException(status_code=500, detail="STRIPE_WEBHOOK_SECRET not configured")

    stripe.api_key = os.environ.get("STRIPE_SECRET_KEY", "")

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except stripe.SignatureVerificationError:
        raise HTTPException(status_code=400, detail="Invalid Stripe signature")
    except Exception as exc:
        logger.exception("Failed to construct Stripe event")
        raise HTTPException(status_code=400, detail=str(exc))

    event_type = event["type"]
    logger.info("Stripe webhook: %s", event_type)

    try:
        await run_in_threadpool(handle_stripe_event, event)  # blocking DB writes
    except Exception:
        logger.exception("Error processing Stripe event %s", event_type)
        raise HTTPException(status_code=500, detail="Error processing webhook")

    return {"received": True}
