import logging
import os
import time
from datetime import datetime, timedelta, timezone

from prometheus_client import start_http_server
from rq.exceptions import NoSuchJobError
from rq.job import Job as RQJob

from app.core.config import get_settings
from app.core.db import get_worker_conn
from app.core.logging import configure_logging, job_id_ctx, request_id_ctx
from app.services.billing import release_credits_for_job
from app.services.queue import enqueue_generation_job, get_redis
from worker.metrics import (
    RECONCILER_LAST_RUN_TS,
    RECONCILER_RELEASED_TOTAL,
    RECONCILER_REQUEUED_TOTAL,
    RECONCILER_RUNS_TOTAL,
)

logger = logging.getLogger("reconciler")


def reconcile_once() -> dict[str, int]:
    """
    Single reconciliation sweep:
    1. Re-queue jobs persisted in `pending_enqueue` past ENQUEUE_GRACE_SECONDS.
    2. Mark abandoned/stale jobs in `queued`/`running` as failed and release their reservations.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)
    enqueue_cutoff = now - timedelta(seconds=settings.enqueue_grace_seconds)
    stale_cutoff = now - timedelta(seconds=settings.job_stale_timeout_seconds)

    requeued = 0
    released = 0
    redis_conn = get_redis()

    # 1. Re-queue jobs saved in DB but never queued in Redis
    with get_worker_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, max_retries, COALESCE(request_id, '-') AS request_id
                FROM jobs
                WHERE status = 'pending_enqueue'
                  AND created_at <= %s
                ORDER BY created_at ASC
                LIMIT 50
                """,
                (enqueue_cutoff,),
            )
            pending_jobs = cur.fetchall()

    for row in pending_jobs:
        jid = str(row["id"])
        req_id = str(row["request_id"])
        j_tok = job_id_ctx.set(jid)
        r_tok = request_id_ctx.set(req_id)
        try:
            rq_id = enqueue_generation_job(
                job_id=jid,
                max_retries=int(row["max_retries"]),
                request_id=req_id,
            )
            with get_worker_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE jobs
                        SET status = 'queued', rq_job_id = %s, updated_at = now()
                        WHERE id = %s AND status = 'pending_enqueue'
                        """,
                        (rq_id, jid),
                    )
            requeued += 1
            RECONCILER_REQUEUED_TOTAL.inc()
            logger.info("Re-queued orphaned pending_enqueue job")
        except Exception:
            logger.exception("Failed to re-queue pending_enqueue job")
        finally:
            job_id_ctx.reset(j_tok)
            request_id_ctx.reset(r_tok)

    # 2. Release reservations for abandoned/dead jobs
    with get_worker_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, rq_job_id, status, updated_at, COALESCE(request_id, '-') AS request_id
                FROM jobs
                WHERE status IN ('queued', 'running')
                  AND updated_at <= %s
                ORDER BY updated_at ASC
                LIMIT 50
                """,
                (stale_cutoff,),
            )
            stale_candidates = cur.fetchall()

    for row in stale_candidates:
        jid = str(row["id"])
        rq_id = row["rq_job_id"] or jid
        req_id = str(row["request_id"])
        abandoned = False
        reason = "Abandoned job reservation released by reconciler"

        try:
            rq_job = RQJob.fetch(rq_id, connection=redis_conn)
            rq_status = rq_job.get_status()
            if rq_status in ("failed", "stopped", "canceled"):
                abandoned = True
                reason = f"RQ job entered terminal state '{rq_status}'"
            elif row["status"] == "running":
                # Worker likely died mid-execution without updating DB
                abandoned = True
                reason = "Running job exceeded stale timeout (possible worker crash)"
        except NoSuchJobError:
            abandoned = True
            reason = "RQ job missing from Redis past stale timeout"
        except Exception:
            logger.exception("Error inspecting RQ state for job %s", jid)
            continue

        if not abandoned:
            continue

        j_tok = job_id_ctx.set(jid)
        r_tok = request_id_ctx.set(req_id)
        try:
            with get_worker_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE jobs
                        SET status = 'failed',
                            error_message = %s,
                            finished_at = now(),
                            updated_at = now()
                        WHERE id = %s AND status IN ('queued', 'running')
                        RETURNING id
                        """,
                        (reason, jid),
                    )
                    updated = cur.fetchone()
                if updated:
                    was_released = release_credits_for_job(
                        conn,
                        job_id=jid,
                        reason=reason,
                        request_id=req_id,
                    )
                    if was_released:
                        released += 1
                        RECONCILER_RELEASED_TOTAL.inc()
                        logger.warning("Released reservation for abandoned job: %s", reason)
        finally:
            job_id_ctx.reset(j_tok)
            request_id_ctx.reset(r_tok)

    RECONCILER_RUNS_TOTAL.inc()
    RECONCILER_LAST_RUN_TS.set(time.time())
    return {"requeued": requeued, "released": released}


def main() -> None:
    settings = get_settings()
    configure_logging(service="reconciler", level=settings.log_level)

    metrics_port = int(os.environ.get("RECONCILER_METRICS_PORT", "9102"))
    start_http_server(metrics_port)
    logger.info(
        "Reconciler listening on :%d (interval=%ds)",
        metrics_port,
        settings.reconciler_interval_seconds,
    )

    while True:
        try:
            summary = reconcile_once()
            if summary["requeued"] or summary["released"]:
                logger.info("Reconciler sweep summary: %s", summary)
        except Exception:
            logger.exception("Reconciler sweep failed")
        time.sleep(settings.reconciler_interval_seconds)


if __name__ == "__main__":
    main()
