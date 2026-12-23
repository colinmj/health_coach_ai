import datetime
import os
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from dotenv import load_dotenv

load_dotenv()

_SCHEMA_FILE = Path(__file__).parent / "postgres_schema.sql"
_SEED_EXERCISES_FILE = Path(__file__).parent / "seed_exercises.sql"


def _serializable_row(cursor):
    """Row factory that converts date/datetime/Decimal to JSON-safe Python primitives."""
    base = dict_row(cursor)

    def make_row(values):
        row = base(values)
        if row is None:
            return {}
        return {
            k: (
                v.isoformat() if isinstance(v, datetime.date)
                else str(v)    if isinstance(v, uuid.UUID)
                else float(v)  if isinstance(v, Decimal)
                else v
            )
            for k, v in row.items()
        }

    return make_row


_pool: ConnectionPool | None = None


def _get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            os.environ["DATABASE_URL"],
            kwargs={"row_factory": _serializable_row},
            min_size=2,
            max_size=10,
            open=True,
        )
    return _pool


def get_connection():
    return _get_pool().connection()


def init_db() -> None:
    """Create all tables, views, and indexes (idempotent), then seed the exercise library."""
    sql = _SCHEMA_FILE.read_text()
    with get_connection() as conn:
        conn.execute(sql)
        count = conn.execute("SELECT COUNT(*) FROM exercises WHERE source = 'adonis'").fetchone()["count"]
        if count == 0:
            conn.execute(_SEED_EXERCISES_FILE.read_text())
