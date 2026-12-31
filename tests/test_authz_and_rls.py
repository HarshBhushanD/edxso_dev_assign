"""
Integration tests verifying tenant isolation and PostgreSQL FORCE ROW LEVEL SECURITY
under the non-owner `app_user` role.
"""

import uuid

from app.core.db import get_admin_conn, get_app_conn
from app.core.security import hash_password
from app.services.billing import reserve_job_and_credits
from tests.conftest import requires_integration


def _seed_user(label: str, credits: int = 50) -> str:
    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (email, password_hash, role, credits_balance, credits_reserved)
                VALUES (%s, %s, 'user', %s, 0)
                RETURNING id
                """,
                (f"{label}-{uuid.uuid4().hex[:8]}@example.com", hash_password("synthetic-pw"), credits),
            )
            return str(cur.fetchone()["id"])


@requires_integration
def test_app_user_is_non_owner_and_rls_is_forced() -> None:
    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'app_user'"
            )
            role = cur.fetchone()
            assert role is not None
            assert role["rolsuper"] is False
            assert role["rolbypassrls"] is False

            cur.execute(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relname IN ('users', 'jobs', 'credit_ledger', 'audit_logs')
                """
            )
            tables = {r["relname"]: r for r in cur.fetchall()}
            for name in ("users", "jobs", "credit_ledger", "audit_logs"):
                assert tables[name]["relrowsecurity"] is True, f"RLS disabled on {name}"
                assert tables[name]["relforcerowsecurity"] is True, f"FORCE RLS disabled on {name}"


@requires_integration
def test_rls_blocks_cross_tenant_reads_without_where_clause() -> None:
    alice_id = _seed_user("alice")
    bob_id = _seed_user("bob")

    with get_app_conn(user_id=alice_id, role="user") as conn:
        alice_job, _ = reserve_job_and_credits(
            conn,
            user_id=alice_id,
            idempotency_key=f"alice-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="alice secret",
            cost_credits=5,
            max_retries=1,
            simulate_failure=False,
            request_id="req-a",
        )
    with get_app_conn(user_id=bob_id, role="user") as conn:
        bob_job, _ = reserve_job_and_credits(
            conn,
            user_id=bob_id,
            idempotency_key=f"bob-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="bob secret",
            cost_credits=5,
            max_retries=1,
            simulate_failure=False,
            request_id="req-b",
        )

    # Deliberately omit WHERE user_id = ... and verify Postgres RLS filters everything.
    with get_app_conn(user_id=alice_id, role="user") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, user_id FROM jobs")
            job_rows = cur.fetchall()
            assert {str(r["user_id"]) for r in job_rows} == {alice_id}
            assert str(bob_job["id"]) not in {str(r["id"]) for r in job_rows}

            cur.execute("SELECT id FROM users")
            user_rows = cur.fetchall()
            assert [str(r["id"]) for r in user_rows] == [alice_id]

            cur.execute("SELECT user_id FROM credit_ledger")
            ledger_rows = cur.fetchall()
            assert {str(r["user_id"]) for r in ledger_rows} == {alice_id}

            # Direct lookup by Bob's job_id must return zero rows
            cur.execute("SELECT id FROM jobs WHERE id = %s", (str(bob_job["id"]),))
            assert cur.fetchone() is None

    # No tenant context at all -> zero rows returned
    with get_app_conn(user_id=None, role="user") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM jobs")
            assert cur.fetchall() == []
            cur.execute("SELECT id FROM users")
            assert cur.fetchall() == []


@requires_integration
def test_app_user_cannot_update_user_role() -> None:
    import psycopg
    import pytest

    alice_id = _seed_user("alice-priv")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with get_app_conn(user_id=alice_id, role="user") as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET role = 'admin' WHERE id = %s", (alice_id,))
