"""Per-user cache of the Hevy exercise template catalog.

Hevy requires every exercise in a pushed workout to reference an exercise_template_id,
so parsed exercises are matched against this catalog (built-in + the account's custom
exercises). The catalog is refreshed from GET /v1/exercise_templates when it is empty
or older than _MAX_AGE.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from integrations.hevy.client import HevyClient

_MAX_AGE = timedelta(hours=24)
_MATCH_THRESHOLD = 0.3   # pg_trgm score (0–1) below which we report "no match"
_HISTORY_BOOST = 0.1     # ranking bonus for templates the user has logged before


def refresh_templates(conn: psycopg.Connection[dict[str, Any]], user_id: int, api_key: str) -> int:
    """Replace the user's cached catalog with the live one from Hevy. Returns row count.

    Caller commits.
    """
    with HevyClient(api_key) as client:
        templates = list(client.iter_exercise_templates())

    now = datetime.now(timezone.utc)
    for t in templates:
        conn.execute(
            """
            INSERT INTO hevy_exercise_templates
                (user_id, template_id, title, exercise_type, primary_muscle_group,
                 equipment, is_custom, synced_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id, template_id) DO UPDATE SET
                title = EXCLUDED.title,
                exercise_type = EXCLUDED.exercise_type,
                primary_muscle_group = EXCLUDED.primary_muscle_group,
                equipment = EXCLUDED.equipment,
                is_custom = EXCLUDED.is_custom,
                synced_at = EXCLUDED.synced_at
            """,
            (
                user_id,
                str(t["id"]),
                t.get("title") or "",
                t.get("type"),
                t.get("primary_muscle_group"),
                t.get("equipment"),
                bool(t.get("is_custom")),
                now,
            ),
        )

    # Drop templates that no longer exist on the account (e.g. deleted custom exercises)
    if templates:
        conn.execute(
            "DELETE FROM hevy_exercise_templates WHERE user_id = %s AND synced_at < %s",
            (user_id, now),
        )
    return len(templates)


def ensure_templates(conn: psycopg.Connection[dict[str, Any]], user_id: int, api_key: str) -> None:
    """Refresh the cached catalog if it is empty or stale. Commits when it refreshes."""
    row = conn.execute(
        "SELECT MAX(synced_at) AS last FROM hevy_exercise_templates WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    last = row["last"] if row else None
    if last is None or datetime.now(timezone.utc) - last > _MAX_AGE:
        refresh_templates(conn, user_id, api_key)
        conn.commit()


# Shared ranking SQL: trigram score of the query against the title, preferring
# templates the user has actually logged before.
_RANKED_SQL = """
    WITH used AS (
        SELECT DISTINCT e.exercise_template_id AS template_id
        FROM hevy_exercises e
        JOIN hevy_workouts w ON e.workout_id = w.id
        WHERE w.user_id = %(user_id)s AND e.exercise_template_id IS NOT NULL
    ), scored AS (
        SELECT t.template_id, t.title, t.exercise_type, t.equipment,
               t.primary_muscle_group, t.is_custom,
               (u.template_id IS NOT NULL) AS used,
               GREATEST(
                   similarity(lower(t.title), lower(%(q)s)),
                   word_similarity(lower(%(q)s), lower(t.title))
               ) AS score
        FROM hevy_exercise_templates t
        LEFT JOIN used u ON u.template_id = t.template_id
        WHERE t.user_id = %(user_id)s
    )
    SELECT * FROM scored
    WHERE score >= %(threshold)s
    ORDER BY score + CASE WHEN used THEN %(boost)s ELSE 0 END DESC, score DESC, title
    LIMIT %(limit)s
"""


def match_template(conn: psycopg.Connection[dict[str, Any]], user_id: int, name: str) -> dict | None:
    """Best catalog match for a parsed exercise name: {exercise_template_id, title, score} or None."""
    name = name.strip()
    if not name:
        return None
    row = conn.execute(
        _RANKED_SQL,
        {"user_id": user_id, "q": name, "threshold": _MATCH_THRESHOLD,
         "boost": _HISTORY_BOOST, "limit": 1},
    ).fetchone()
    if not row:
        return None
    return {
        "exercise_template_id": row["template_id"],
        "title": row["title"],
        "score": float(row["score"]),
    }


def search_templates(
    conn: psycopg.Connection[dict[str, Any]], user_id: int, query: str, limit: int = 20
) -> list[dict]:
    """Search the catalog for the exercise picker. Empty query → the user's most-used templates."""
    query = query.strip()
    if not query:
        rows = conn.execute(
            """
            SELECT t.template_id, t.title, t.exercise_type, t.equipment,
                   t.primary_muscle_group, t.is_custom, TRUE AS used
            FROM hevy_exercise_templates t
            JOIN (
                SELECT e.exercise_template_id, COUNT(*) AS n
                FROM hevy_exercises e
                JOIN hevy_workouts w ON e.workout_id = w.id
                WHERE w.user_id = %(user_id)s
                GROUP BY e.exercise_template_id
            ) h ON h.exercise_template_id = t.template_id
            WHERE t.user_id = %(user_id)s
            ORDER BY h.n DESC, t.title
            LIMIT %(limit)s
            """,
            {"user_id": user_id, "limit": limit},
        ).fetchall()
    else:
        # Substring matches always qualify, so short queries like "row" still find results
        rows = conn.execute(
            _RANKED_SQL.replace(
                "WHERE score >= %(threshold)s",
                "WHERE score >= %(threshold)s OR lower(title) LIKE '%%' || lower(%(q)s) || '%%'",
            ),
            {"user_id": user_id, "q": query, "threshold": _MATCH_THRESHOLD,
             "boost": _HISTORY_BOOST, "limit": limit},
        ).fetchall()

    return [
        {
            "template_id": r["template_id"],
            "title": r["title"],
            "exercise_type": r["exercise_type"],
            "equipment": r["equipment"],
            "primary_muscle_group": r["primary_muscle_group"],
            "is_custom": r["is_custom"],
            "used": r["used"],
        }
        for r in rows
    ]


def get_templates_by_id(
    conn: psycopg.Connection[dict[str, Any]], user_id: int, template_ids: list[str]
) -> dict[str, dict]:
    """Look up cached templates by id → {template_id: row}. Missing ids are absent."""
    if not template_ids:
        return {}
    rows = conn.execute(
        """
        SELECT template_id, title, exercise_type
        FROM hevy_exercise_templates
        WHERE user_id = %s AND template_id = ANY(%s)
        """,
        (user_id, template_ids),
    ).fetchall()
    return {r["template_id"]: r for r in rows}
