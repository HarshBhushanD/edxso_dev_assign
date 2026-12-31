from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings


def _normalize_dsn(dsn: str) -> str:
    if dsn.startswith("postgresql+psycopg://"):
        return "postgresql://" + dsn[len("postgresql+psycopg://") :]
    return dsn


@contextmanager
def get_app_conn(user_id: str | None = None, role: str = "user") -> Iterator[psycopg.Connection]:
    """Open a connection as the non-owner app_user role with RLS context set."""
    settings = get_settings()
    with psycopg.connect(_normalize_dsn(settings.database_url), row_factory=dict_row) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                if user_id:
                    cur.execute("SELECT set_config('app.current_user_id', %s, true)", (user_id,))
                else:
                    cur.execute("SELECT set_config('app.current_user_id', '', true)")
                cur.execute("SELECT set_config('app.current_role', %s, true)", (role,))
            yield conn


@contextmanager
def get_worker_conn() -> Iterator[psycopg.Connection]:
    """Open a connection as the non-owner worker_user role."""
    settings = get_settings()
    with psycopg.connect(_normalize_dsn(settings.database_worker_url), row_factory=dict_row) as conn:
        with conn.transaction():
            yield conn


@contextmanager
def get_admin_conn() -> Iterator[psycopg.Connection]:
    """Open a connection as the migration owner role. Never use in request handlers."""
    settings = get_settings()
    with psycopg.connect(_normalize_dsn(settings.database_admin_url), row_factory=dict_row) as conn:
        with conn.transaction():
            yield conn
