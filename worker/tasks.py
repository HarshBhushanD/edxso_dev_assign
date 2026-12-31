import json
import logging
import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from rq import get_current_job

from app.core.config import get_settings
from app.core.db import get_worker_conn
from app.core.logging import job_id_ctx, request_id_ctx, user_id_ctx
from app.services.billing import capture_credits_for_job, release_credits_for_job
from app.services.catalog import get_style_preset
from worker.metrics import WORKER_JOB_DURATION_SECONDS, WORKER_JOBS_COMPLETED_TOTAL

logger = logging.getLogger("worker.tasks")


def _write_result_artifact(job_id: str, user_id: str, style_preset: str, prompt_text: str) -> str:
    """Write a safe JSON result artifact atomically and return its filename."""
    settings = get_settings()
    base_dir = Path(settings.result_storage_dir)
    base_dir.mkdir(parents=True, exist_ok=True)

    preset = get_style_preset(style_preset)
    prompt_prefix = preset.system_prompt if preset else "INTERNAL_PROMPT_DEFAULT"

    filename = f"{job_id}.json"
    target = base_dir / filename
    tmp_path = base_dir / f".{job_id}.{os.getpid()}.tmp"

    payload = {
        "job_id": job_id,
        "owner_id": user_id,
        "style_preset": style_preset,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "summary": f"Generated deliverable for preset '{style_preset}' ({len(prompt_text)} chars input).",
        "policy_applied": prompt_prefix.split(":")[0],
    }
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(target)
    return filename


def process_generation_job(job_id: str, request_id: str = "-") -> dict:
    """RQ task entry point: sleeps 30-90s, captures on success, releases after final retry."""
    settings = get_settings()
    req_tok = request_id_ctx.set(request_id)
    job_tok = job_id_ctx.set(job_id)
    user_tok = user_id_ctx.set("-")
    start = time.perf_counter()

    rq_job = get_current_job()
    retries_left = rq_job.retries_left if rq_job and rq_job.retries_left is not None else 0

    try:
        with get_worker_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, user_id, status, style_preset, prompt_text,
                           cost_credits, attempts, max_retries, simulate_failure
                    FROM jobs
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (job_id,),
                )
                job = cur.fetchone()
                if not job:
                    logger.warning("Job not found in DB; skipping")
                    return {"status": "missing"}

                user_id = str(job["user_id"])
                user_id_ctx.set(user_id)

                if job["status"] in ("succeeded", "failed"):
                    logger.info("Job already terminal (%s); skipping", job["status"])
                    return {"status": job["status"], "skipped": True}

                cur.execute(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        attempts = attempts + 1,
                        started_at = COALESCE(started_at, now()),
                        updated_at = now()
                    WHERE id = %s
                    RETURNING attempts
                    """,
                    (job_id,),
                )
                attempt_num = int(cur.fetchone()["attempts"])

        logger.info("Started processing job (attempt %d, retries_left=%d)", attempt_num, retries_left)

        low = max(0, settings.job_sleep_min_seconds)
        high = max(low, settings.job_sleep_max_seconds)
        sleep_seconds = random.uniform(low, high)
        time.sleep(sleep_seconds)

        if job["simulate_failure"] and settings.test_failure_switch_enabled:
            raise RuntimeError("Simulated failure triggered via test-only switch")

        result_filename = _write_result_artifact(
            job_id=job_id,
            user_id=user_id,
            style_preset=job["style_preset"],
            prompt_text=job["prompt_text"],
        )

        with get_worker_conn() as conn:
            with conn.cursor() as cur:
                # Only transition to succeeded if the job is still running; if the reconciler
                # already marked it failed and released its reservation, do not capture credits.
                cur.execute(
                    """
                    UPDATE jobs
                    SET status = 'succeeded',
                        result_path = %s,
                        error_message = NULL,
                        finished_at = now(),
                        updated_at = now()
                    WHERE id = %s AND status = 'running'
                    RETURNING id
                    """,
                    (result_filename, job_id),
                )
                updated_row = cur.fetchone()
            if not updated_row:
                orphan = Path(settings.result_storage_dir) / result_filename
                if orphan.exists():
                    orphan.unlink(missing_ok=True)
                logger.warning("Job is no longer running (likely released by reconciler); skipping capture")
                return {"status": "skipped_not_running", "job_id": job_id}
            captured = capture_credits_for_job(conn, job_id=job_id, request_id=request_id)
            if not captured:
                logger.warning("Job succeeded but capture was skipped (already settled)")

        duration = time.perf_counter() - start
        WORKER_JOB_DURATION_SECONDS.observe(duration)
        WORKER_JOBS_COMPLETED_TOTAL.labels(outcome="succeeded").inc()
        logger.info("Job succeeded in %.2fs", duration)
        return {"status": "succeeded", "job_id": job_id, "result_path": result_filename}

    except Exception as exc:
        duration = time.perf_counter() - start
        WORKER_JOB_DURATION_SECONDS.observe(duration)
        err_msg = str(exc)[:500]
        is_final_attempt = retries_left <= 0

        if is_final_attempt:
            with get_worker_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE jobs
                        SET status = 'failed',
                            error_message = %s,
                            finished_at = now(),
                            updated_at = now()
                        WHERE id = %s AND status != 'succeeded'
                        """,
                        (err_msg, job_id),
                    )
                release_credits_for_job(
                    conn,
                    job_id=job_id,
                    reason=f"Released after final failed retry: {err_msg[:120]}",
                    request_id=request_id,
                )
            WORKER_JOBS_COMPLETED_TOTAL.labels(outcome="failed_final").inc()
            logger.error("Job failed permanently after retries; credit released: %s", err_msg)
        else:
            with get_worker_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE jobs
                        SET status = 'queued',
                            error_message = %s,
                            updated_at = now()
                        WHERE id = %s AND status != 'succeeded'
                        """,
                        (err_msg, job_id),
                    )
            WORKER_JOBS_COMPLETED_TOTAL.labels(outcome="failed_retry").inc()
            logger.warning("Job attempt failed; will retry (%d left): %s", retries_left, err_msg)

        raise
    finally:
        request_id_ctx.reset(req_tok)
        job_id_ctx.reset(job_tok)
        user_id_ctx.reset(user_tok)
