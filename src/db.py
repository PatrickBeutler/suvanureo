"""
Shared database access for the web app (connection pool + small helpers).

Write ownership (enforced by convention: only these modules write to these tables):
    sync.py              -> decisions, considerations, citations, sync_runs   (raw data)
    triage_service.py    -> triage, triage_manual (who changed it manually; web-app table)
    summary_service.py   -> summaries
Everything else (server.py, chat.py, actions.py) only READS here or calls those modules.
"""

import os
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

_pool = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            os.environ["DATABASE_URL"],
            min_size=1,
            max_size=int(os.environ.get("DB_POOL_SIZE", "5")),
            kwargs={"row_factory": dict_row, "autocommit": True},
            open=True,
        )
    return _pool


def query(sql: str, params=None) -> list[dict]:
    with pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def query_one(sql: str, params=None) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params=None) -> int:
    """Run a statement, return the number of affected rows."""
    with pool().connection() as conn:
        return conn.execute(sql, params).rowcount


_tables: dict[str, bool] = {}


def has_table(name: str) -> bool:
    """True if the table exists (checked once per server start)."""
    if name not in _tables:
        _tables[name] = bool(query_one("SELECT to_regclass(%s) IS NOT NULL AS ok", (name,))["ok"])
    return _tables[name]


@contextmanager
def transaction():
    """All statements on the yielded connection are committed together (or not at all)."""
    with pool().connection() as conn:
        with conn.transaction():
            yield conn
