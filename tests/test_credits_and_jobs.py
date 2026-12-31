"""
Integration tests proving credit ledger correctness, concurrency safety,
retry handling, and reconciler recovery against live PostgreSQL + Redis.
"""

import concurrent.futures
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.db import get_admin_conn, get_app_conn, get_worker_conn
from app.core.security import hash_password
from app.services.billing import (
    InsufficientCreditsError,
    capture_credits_for_job,
    release_credits_for_job,
    reserve_job_and_credits,
)
from tests.conftest import requires_integration
from worker.reconciler import reconcile_once


def _create_temp_user(credits: int = 10) -> str:
    email = f"test-{uuid.uuid4().hex[:10]}@example.com"
    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (email, password_hash, role, credits_balance, credits_reserved)
                VALUES (%s, %s, 'user', %s, 0)
                RETURNING id
                """,
                (email, hash_password("synthetic-test-pw"), credits),
            )
            return str(cur.fetchone()["id"])


def _get_user_balances(user_id: str) -> tuple[int, int]:
    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT credits_balance, credits_reserved FROM users WHERE id = %s", (user_id,))
            row = cur.fetchone()
            return int(row["credits_balance"]), int(row["credits_reserved"])


def _ledger_types(job_id: str) -> list[str]:
    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT entry_type FROM credit_ledger WHERE job_id = %s ORDER BY created_at ASC",
                (job_id,),
            )
            return [r["entry_type"] for r in cur.fetchall()]


@requires_integration
def test_duplicate_idempotency_key_charges_once() -> None:
    uid = _create_temp_user(credits=20)
    idem = f"dup-{uuid.uuid4()}"

    with get_app_conn(user_id=uid, role="user") as conn:
        job1, replay1 = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=idem,
            style_preset="standard",
            prompt_text="hello",
            cost_credits=5,
            max_retries=2,
            simulate_failure=False,
            request_id="req-1",
        )
    with get_app_conn(user_id=uid, role="user") as conn:
        job2, replay2 = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=idem,
            style_preset="standard",
            prompt_text="hello",
            cost_credits=5,
            max_retries=2,
            simulate_failure=False,
            request_id="req-2",
        )

    assert replay1 is False
    assert replay2 is True
    assert job1["id"] == job2["id"]
    assert _get_user_balances(uid) == (15, 5)
    assert _ledger_types(str(job1["id"])) == ["reserve"]


@requires_integration
def test_concurrent_requests_cannot_double_spend_balance() -> None:
    uid = _create_temp_user(credits=5)  # Enough for EXACTLY ONE standard job

    def attempt(idx: int) -> str:
        try:
            with get_app_conn(user_id=uid, role="user") as conn:
                reserve_job_and_credits(
                    conn,
                    user_id=uid,
                    idempotency_key=f"race-{idx}-{uuid.uuid4()}",
                    style_preset="standard",
                    prompt_text="race",
                    cost_credits=5,
                    max_retries=1,
                    simulate_failure=False,
                    request_id=f"req-{idx}",
                )
            return "reserved"
        except InsufficientCreditsError:
            return "insufficient"

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(attempt, range(6)))

    assert outcomes.count("reserved") == 1
    assert outcomes.count("insufficient") == 5
    assert _get_user_balances(uid) == (0, 5)


@requires_integration
def test_retry_and_capture_charge_once() -> None:
    uid = _create_temp_user(credits=10)
    with get_app_conn(user_id=uid, role="user") as conn:
        job, _ = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=f"cap-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="capture test",
            cost_credits=5,
            max_retries=2,
            simulate_failure=False,
            request_id="req-cap",
        )
    jid = str(job["id"])

    # Simulate duplicate worker capture call across retries
    with get_worker_conn() as conn:
        assert capture_credits_for_job(conn, jid, request_id="req-cap") is True
    with get_worker_conn() as conn:
        assert capture_credits_for_job(conn, jid, request_id="req-cap") is False

    # Releasing after capture must be a no-op
    with get_worker_conn() as conn:
        assert release_credits_for_job(conn, jid, reason="should not release") is False

    assert _get_user_balances(uid) == (5, 0)
    assert _ledger_types(jid) == ["reserve", "capture"]


@requires_integration
def test_final_failure_releases_credit_and_charges_nothing() -> None:
    uid = _create_temp_user(credits=10)
    with get_app_conn(user_id=uid, role="user") as conn:
        job, _ = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=f"fail-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="fail test",
            cost_credits=5,
            max_retries=2,
            simulate_failure=True,
            request_id="req-fail",
        )
    jid = str(job["id"])
    assert _get_user_balances(uid) == (5, 5)

    with get_worker_conn() as conn:
        assert release_credits_for_job(conn, jid, reason="final retry failed") is True
    with get_worker_conn() as conn:
        assert release_credits_for_job(conn, jid, reason="duplicate release") is False

    assert _get_user_balances(uid) == (10, 0)
    assert _ledger_types(jid) == ["reserve", "release"]


@requires_integration
def test_reconciler_releases_abandoned_job_and_requeues_pending() -> None:
    uid = _create_temp_user(credits=20)
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=15)

    with get_app_conn(user_id=uid, role="user") as conn:
        abandoned, _ = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=f"abandoned-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="worker died",
            cost_credits=5,
            max_retries=1,
            simulate_failure=False,
            request_id="req-dead",
        )
        pending, _ = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=f"pending-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="never queued",
            cost_credits=5,
            max_retries=1,
            simulate_failure=False,
            request_id="req-pend",
        )

    ab_id = str(abandoned["id"])
    pe_id = str(pending["id"])

    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE jobs SET status = 'running', rq_job_id = %s, updated_at = %s WHERE id = %s",
                (f"missing-{uuid.uuid4()}", old_ts, ab_id),
            )
            cur.execute(
                "UPDATE jobs SET status = 'pending_enqueue', created_at = %s, updated_at = %s WHERE id = %s",
                (old_ts, old_ts, pe_id),
            )

    summary = reconcile_once()
    assert summary["released"] >= 1
    assert summary["requeued"] >= 1

    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM jobs WHERE id = %s", (ab_id,))
            assert cur.fetchone()["status"] == "failed"
            cur.execute("SELECT status FROM jobs WHERE id = %s", (pe_id,))
            assert cur.fetchone()["status"] == "queued"

    # Abandoned job credit released (5 returned); pending job still reserved (5 held)
    assert _get_user_balances(uid) == (15, 5)
    assert _ledger_types(ab_id) == ["reserve", "release"]


@requires_integration
def test_late_worker_capture_blocked_after_reconciler_release() -> None:
    """Reproduces and guards against a late worker consuming another job's reservation."""
    uid = _create_temp_user(credits=10)

    with get_app_conn(user_id=uid, role="user") as conn:
        job1, _ = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=f"late-1-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="timed out job",
            cost_credits=5,
            max_retries=1,
            simulate_failure=False,
            request_id="req-late-1",
        )
        job2, _ = reserve_job_and_credits(
            conn,
            user_id=uid,
            idempotency_key=f"late-2-{uuid.uuid4()}",
            style_preset="standard",
            prompt_text="other active job",
            cost_credits=5,
            max_retries=1,
            simulate_failure=False,
            request_id="req-late-2",
        )

    j1 = str(job1["id"])
    # Reconciler releases job1 after timeout (balance becomes 5, reserved becomes 5 for job2 only)
    with get_worker_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE jobs SET status = 'failed' WHERE id = %s", (j1,))
        assert release_credits_for_job(conn, j1, reason="stale timeout") is True

    assert _get_user_balances(uid) == (5, 5)

    # Late worker attempts to capture job1: must be blocked so job2's reservation is untouched
    with get_worker_conn() as conn:
        assert capture_credits_for_job(conn, j1, request_id="req-late-1") is False

    assert _get_user_balances(uid) == (5, 5)
    assert _ledger_types(j1) == ["reserve", "release"]


@requires_integration
def test_admin_credit_adjustment_succeeds_and_audits() -> None:
    from fastapi.testclient import TestClient
    from app.core.security import create_access_token
    from app.main import app

    admin_id = _create_temp_user(credits=0)
    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET role = 'admin' WHERE id = %s", (admin_id,))
    target_id = _create_temp_user(credits=10)

    token = create_access_token(user_id=admin_id, email="admin-test@example.com", role="admin")
    client = TestClient(app)
    res = client.post(
        "/api/admin/credits/adjust",
        headers={"Authorization": f"Bearer {token}"},
        json={"user_id": target_id, "amount": 25, "note": "Regression test adjustment"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["credits_balance"] == 35
    assert _get_user_balances(target_id) == (35, 0)

    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT details FROM audit_logs WHERE resource_id = %s AND event_type = 'credit_adjustment'",
                (target_id,),
            )
            audit = cur.fetchone()
            assert audit is not None
            assert audit["details"]["amount"] == 25
            assert audit["details"]["note"] == "Regression test adjustment"
