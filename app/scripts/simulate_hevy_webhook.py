#!/usr/bin/env python
"""Simulate a Hevy workout.created webhook for local testing.

Usage:
    PYTHONPATH=app python app/scripts/simulate_hevy_webhook.py \\
        --workout-id <uuid> --user-id <hevy-user-id>

Options:
    --workout-id      Hevy workout UUID (required)
    --user-id         Hevy user ID, i.e. the value in external_user_id (required)
    --url             Webhook URL (default: http://localhost:8000/webhooks/hevy)
    --bad-signature   Send an intentionally invalid signature
"""

import argparse
import hashlib
import hmac
import json
import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate a Hevy webhook")
    parser.add_argument("--workout-id", required=True, help="Hevy workout UUID")
    parser.add_argument("--user-id", required=True, help="Hevy user ID (external_user_id)")
    parser.add_argument(
        "--url", default="http://localhost:8000/webhooks/hevy", help="Webhook endpoint URL"
    )
    parser.add_argument(
        "--bad-signature", action="store_true", help="Send an intentionally bad signature"
    )
    args = parser.parse_args()

    payload = {
        "type": "workout.created",
        "workoutId": args.workout_id,
        "userId": args.user_id,
    }
    body = json.dumps(payload).encode()

    secret = os.environ.get("HEVY_CLIENT_SECRET", "")
    if not secret:
        print("WARNING: HEVY_CLIENT_SECRET not set — signature will be invalid", file=sys.stderr)

    if args.bad_signature:
        sig = "sha256=badbadbadbadbadbadbadbadbadbadbadbadbadbadbadbadbadbadbadbadbadb"
    else:
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    resp = httpx.post(
        args.url,
        content=body,
        headers={"Content-Type": "application/json", "Hevy-Signature": sig},
    )
    print(f"Status: {resp.status_code}")
    if resp.text:
        print(f"Body:   {resp.text}")


if __name__ == "__main__":
    main()
