"""Bloodwork upload: extract biomarkers from a PDF/image and store them."""

from db.connection import get_connection
from features.bloodwork.extraction import extract_biomarkers, upsert_biomarkers
from integrations.credentials import mark_synced


def import_bloodwork(user_id: int, content: bytes, content_type: str) -> int:
    """Returns the number of biomarkers stored. Raises ValueError if extraction fails."""
    rows = extract_biomarkers(content, content_type)
    with get_connection() as conn:
        count = upsert_biomarkers(rows, user_id, conn)
        mark_synced(conn, user_id, "bloodwork")
        conn.commit()
    return count
