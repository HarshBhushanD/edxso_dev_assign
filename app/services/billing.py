import hashlib
import logging
from typing import Any

import psycopg
from psycopg.errors import UniqueViolation

from app.core.metrics import CREDITS_OPERATIONS_TOTAL

logger = logging.getLogger("billing")


class InsufficientCreditsError(Exception):
    def __init__(self, available: int, required: int) -> None:
        self.available = available
        self.required = required
        super().__init__(f"Insufficient credits: available={available}, required={required}")


def hash_prompt(prompt_text: str) -> str:
    return hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()


def reserve_job_and_credits(
    conn: psycopg.Connection,
    *,
    user_id: str,
    idempotency_key: str,
    style_preset: str,
    prompt_text: str,
    cost_credits: int,
    max_retries: int,
    simulate_failure: bool,
    request_id: str,
) -> tuple[dict[str, Any], bool]:
    """
    Atomically create a job and reserve credits with row-level locking on users.

    Returns (job_with_balance_dict, idempotent_replay).
    - Uses SELECT ... FOR UPDATE on the user's balance row to prevent double-spend.
    - Uses UNIQUE (user_id, idempotency_key) on jobs to prevent duplicate charges.
    - Uses UNIQUE (job_id, entry_type) on credit_ledger to guarantee one reserve per job.
    """
    with conn.cursor() as cur:
        # 1. Fast path for idempotent replay
        cur.execute(
            """
            SELECT j.*, u.credits_balance, u.credits_reserved
            FROM jobs j
            JOIN users u ON u.id = j.user_id
            WHERE j.user_id = %s AND j.idempotency_key = %s
            """,
            (user_id, idempotency_key),
        )
        existing = cur.fetchone()
        if existing:
            return dict(existing), True

        # 2. Lock the user's balance row so concurrent requests serialize cleanly
        cur.execute(
            """
            SELECT id, credits_balance, credits_reserved
            FROM users
            WHERE id = %s
            FOR UPDATE
            """,
            (user_id,),
        )
        user_row = cur.fetchone()
        if not user_row:
            raise RuntimeError("Authenticated user row not found")

        available = int(user_row["credits_balance"])
        if available < cost_credits:
            raise InsufficientCreditsError(available=available, required=cost_credits)

        # 3. Create job row inside a savepoint so a concurrent idempotency race recovers gracefully
        prompt_digest = hash_prompt(prompt_text)
        try:
            with conn.transaction():
                cur.execute(
                    """
                    INSERT INTO jobs (
                        user_id, idempotency_key, style_preset, prompt_hash, prompt_text,
                        cost_credits, status, max_retries, simulate_failure, request_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, 'pending_enqueue', %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        user_id,
                        idempotency_key,
                        style_preset,
                        prompt_digest,
                        prompt_text,
                        cost_credits,
                        max_retries,
                        simulate_failure,
                        request_id,
                    ),
                )
                job_row = dict(cur.fetchone())
        except UniqueViolation:
            cur.execute(
                """
                SELECT j.*, u.credits_balance, u.credits_reserved
                FROM jobs j
                JOIN users u ON u.id = j.user_id
                WHERE j.user_id = %s AND j.idempotency_key = %s
                """,
                (user_id, idempotency_key),
            )
            winner = cur.fetchone()
            return dict(winner), True

        # 4. Debit available balance and move into reserved balance
        cur.execute(
            """
            UPDATE users
            SET credits_balance = credits_balance - %s,
                credits_reserved = credits_reserved + %s,
                updated_at = now()
            WHERE id = %s
            RETURNING credits_balance, credits_reserved
            """,
            (cost_credits, cost_credits, user_id),
        )
        updated_user = cur.fetchone()

        # 5. Write reserve ledger entry (unique per job_id + entry_type)
        cur.execute(
            """
            INSERT INTO credit_ledger (
                user_id, job_id, entry_type, amount, balance_delta, reserved_delta, note, request_id
            )
            VALUES (%s, %s, 'reserve', %s, %s, %s, 'Credit reserved on job creation', %s)
            """,
            (user_id, job_row["id"], cost_credits, -cost_credits, cost_credits, request_id),
        )
        CREDITS_OPERATIONS_TOTAL.labels(entry_type="reserve").inc()

        job_row["credits_balance"] = updated_user["credits_balance"]
        job_row["credits_reserved"] = updated_user["credits_reserved"]
        return job_row, False


def capture_credits_for_job(conn: psycopg.Connection, job_id: str, request_id: str = "-") -> bool:
    """
    Idempotently capture a job's reserved credits upon success.
    Refuses to capture if the job already failed or has a release/refund entry,
    preventing a late worker from consuming another job's reservation.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, cost_credits, status FROM jobs WHERE id = %s FOR UPDATE",
            (job_id,),
        )
        job = cur.fetchone()
        if not job or job["status"] == "failed":
            return False

        user_id = job["user_id"]
        cost = int(job["cost_credits"])

        # Never capture if already released or refunded (e.g. by reconciler after timeout)
        cur.execute(
            "SELECT 1 FROM credit_ledger WHERE job_id = %s AND entry_type IN ('release', 'refund')",
            (job_id,),
        )
        if cur.fetchone():
            logger.warning(
                "Skipped capture because job reservation was already released/refunded",
                extra={"job_id": str(job_id), "user_id": str(user_id)},
            )
            return False

        # Ensure a reserve entry exists before capturing
        cur.execute(
            "SELECT 1 FROM credit_ledger WHERE job_id = %s AND entry_type = 'reserve'",
            (job_id,),
        )
        if not cur.fetchone():
            return False

        # Lock user row in consistent order
        cur.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,))

        cur.execute(
            """
            INSERT INTO credit_ledger (
                user_id, job_id, entry_type, amount, balance_delta, reserved_delta, note, request_id
            )
            VALUES (%s, %s, 'capture', %s, 0, %s, 'Credit captured on job success', %s)
            ON CONFLICT (job_id, entry_type) WHERE job_id IS NOT NULL DO NOTHING
            RETURNING id
            """,
            (user_id, job_id, cost, -cost, request_id),
        )
        inserted = cur.fetchone()
        if not inserted:
            return False

        cur.execute(
            """
            UPDATE users
            SET credits_reserved = credits_reserved - %s,
                updated_at = now()
            WHERE id = %s
            """,
            (cost, user_id),
        )
        CREDITS_OPERATIONS_TOTAL.labels(entry_type="capture").inc()
        logger.info("Captured %d credits for job", cost, extra={"job_id": str(job_id), "user_id": str(user_id)})
        return True


def release_credits_for_job(
    conn: psycopg.Connection,
    job_id: str,
    reason: str = "Credit released after failure",
    request_id: str = "-",
) -> bool:
    """
    Idempotently release a job's reserved credits on final failure or abandonment.
    Returns True if a release entry was inserted, False if already released or captured.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT id, user_id, cost_credits FROM jobs WHERE id = %s FOR UPDATE", (job_id,))
        job = cur.fetchone()
        if not job:
            return False

        user_id = job["user_id"]
        cost = int(job["cost_credits"])

        # Never release if already captured
        cur.execute(
            "SELECT 1 FROM credit_ledger WHERE job_id = %s AND entry_type = 'capture'",
            (job_id,),
        )
        if cur.fetchone():
            return False

        # Ensure a reserve entry actually exists
        cur.execute(
            "SELECT 1 FROM credit_ledger WHERE job_id = %s AND entry_type = 'reserve'",
            (job_id,),
        )
        if not cur.fetchone():
            return False

        cur.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,))

        cur.execute(
            """
            INSERT INTO credit_ledger (
                user_id, job_id, entry_type, amount, balance_delta, reserved_delta, note, request_id
            )
            VALUES (%s, %s, 'release', %s, %s, %s, %s, %s)
            ON CONFLICT (job_id, entry_type) WHERE job_id IS NOT NULL DO NOTHING
            RETURNING id
            """,
            (user_id, job_id, cost, cost, -cost, reason, request_id),
        )
        inserted = cur.fetchone()
        if not inserted:
            return False

        cur.execute(
            """
            UPDATE users
            SET credits_balance = credits_balance + %s,
                credits_reserved = credits_reserved - %s,
                updated_at = now()
            WHERE id = %s
            """,
            (cost, cost, user_id),
        )
        CREDITS_OPERATIONS_TOTAL.labels(entry_type="release").inc()
        logger.info("Released %d credits for job", cost, extra={"job_id": str(job_id), "user_id": str(user_id)})
        return True
