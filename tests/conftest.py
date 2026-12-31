import os
import sys
from pathlib import Path

import pytest

# Ensure repo root is importable
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-unit-tests-only")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("TEST_FAILURE_SWITCH_ENABLED", "false")


def postgres_reachable() -> bool:
    try:
        import psycopg
        dsn = os.environ.get(
            "DATABASE_ADMIN_URL",
            "postgresql://postgres:change_me_postgres_owner@127.0.0.1:5432/edxso",
        )
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return True
    except Exception:
        return False


def redis_reachable() -> bool:
    try:
        from redis import Redis
        url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
        r = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        return bool(r.ping())
    except Exception:
        return False


requires_integration = pytest.mark.skipif(
    not (postgres_reachable() and redis_reachable()),
    reason="PostgreSQL and Redis integration stack not reachable in this environment",
)
