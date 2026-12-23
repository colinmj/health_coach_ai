"""One-off migration: encrypt plaintext access_token / refresh_token rows.

Run once after setting TOKEN_ENCRYPTION_KEY in .env:
    PYTHONPATH=app python scripts/migrate_encrypt_tokens.py

Already-encrypted rows (Fernet format: gAAAAA...) are skipped automatically.
"""

import os
import sys

from dotenv import load_dotenv

load_dotenv()

from cryptography.fernet import Fernet, InvalidToken  # noqa: E402

from db.connection import get_connection  # noqa: E402
from services.encryption import encrypt_token  # noqa: E402


def _is_encrypted(value: str) -> bool:
    """Fernet tokens are base64url-encoded and always start with 'gAAAAA'."""
    return value.startswith("gAAAAA")


def migrate() -> None:
    key = os.environ.get("TOKEN_ENCRYPTION_KEY")
    if not key:
        print("ERROR: TOKEN_ENCRYPTION_KEY is not set.", file=sys.stderr)
        sys.exit(1)

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, access_token, refresh_token FROM user_integrations "
            "WHERE access_token IS NOT NULL"
        ).fetchall()

    updated = 0
    skipped = 0
    for row in rows:
        row_id = row["id"]
        access = row["access_token"]
        refresh = row["refresh_token"]

        if _is_encrypted(access):
            skipped += 1
            continue

        enc_access = encrypt_token(access)
        enc_refresh = encrypt_token(refresh) if refresh else None

        with get_connection() as conn:
            conn.execute(
                "UPDATE user_integrations SET access_token = %s, refresh_token = %s WHERE id = %s",
                (enc_access, enc_refresh, row_id),
            )
            conn.commit()
        updated += 1

    print(f"Done. Encrypted {updated} rows, skipped {skipped} already-encrypted rows.")


if __name__ == "__main__":
    migrate()
