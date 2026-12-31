import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.db import get_app_conn
from app.core.logging import job_id_ctx, request_id_ctx
from app.core.metrics import JOBS_CREATED_TOTAL, JOBS_ENQUEUE_FAILED_TOTAL
from app.routes.deps import AuthenticatedUser, get_current_user
from app.services.billing import InsufficientCreditsError, reserve_job_and_credits
from app.services.catalog import get_style_preset, list_public_presets
from app.services.queue import enqueue_generation_job

logger = logging.getLogger("jobs")
router = APIRouter(prefix="/api", tags=["jobs"])


class GenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000)
    style_preset: str = Field(default="standard", min_length=1, max_length=32)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    simulate_failure: bool = Field(default=False)


def _serialize_job(row: dict) -> dict:
    return {
        "job_id": str(row["id"]),
        "status": row["status"],
        "style_preset": row["style_preset"],
        "cost_credits": int(row["cost_credits"]),
        "idempotency_key": row["idempotency_key"],
        "attempts": int(row["attempts"]),
        "has_result": bool(row.get("result_path")),
        "result_url": f"/api/jobs/{row['id']}/result" if row.get("result_path") else None,
        "error_message": row.get("error_message"),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        "finished_at": row["finished_at"].isoformat() if row.get("finished_at") else None,
    }


@router.get("/presets")
def get_presets() -> dict:
    return {"presets": list_public_presets()}


@router.post("/generate")
def generate(
    payload: GenerateRequest,
    request: Request,
    response: Response,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    settings = get_settings()
    req_id = request_id_ctx.get()

    idem_key = (idempotency_key_header or payload.idempotency_key or "").strip()
    if not idem_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header (or idempotency_key field) is required",
        )
    if len(idem_key) > 128:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key must be 128 characters or fewer",
        )

    if payload.simulate_failure and not settings.test_failure_switch_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Test failure switch is disabled",
        )

    preset = get_style_preset(payload.style_preset)
    if not preset:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unknown style preset",
        )

    try:
        with get_app_conn(user_id=user.id, role=user.role) as conn:
            job_row, is_replay = reserve_job_and_credits(
                conn,
                user_id=user.id,
                idempotency_key=idem_key,
                style_preset=preset.key,
                prompt_text=payload.prompt.strip(),
                cost_credits=preset.cost_credits,
                max_retries=settings.job_max_retries,
                simulate_failure=payload.simulate_failure,
                request_id=req_id,
            )
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=f"Insufficient credits: available={exc.available}, required={exc.required}",
        )

    job_id = str(job_row["id"])
    job_id_ctx.set(job_id)
    request.state.job_id = job_id
    JOBS_CREATED_TOTAL.labels(
        style_preset=preset.key,
        idempotent_replay=str(is_replay).lower(),
    ).inc()

    if is_replay:
        response.status_code = status.HTTP_200_OK
        logger.info("Idempotent replay returned existing job", extra={"job_id": job_id, "event": "job_replay"})
        result = _serialize_job(job_row)
        result["idempotent_replay"] = True
        result["credits_balance"] = int(job_row["credits_balance"])
        result["credits_reserved"] = int(job_row["credits_reserved"])
        return result

    # Enqueue after the DB transaction commits so workers never observe an uncommitted job.
    try:
        rq_id = enqueue_generation_job(
            job_id=job_id,
            max_retries=settings.job_max_retries,
            request_id=req_id,
        )
        with get_app_conn(user_id=user.id, role=user.role) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE jobs
                    SET status = 'queued', rq_job_id = %s, updated_at = now()
                    WHERE id = %s AND status = 'pending_enqueue'
                    """,
                    (rq_id, job_id),
                )
        job_row["status"] = "queued"
        job_row["rq_job_id"] = rq_id
    except Exception:
        # Leave in pending_enqueue with reserved credits; the reconciler will re-queue it.
        JOBS_ENQUEUE_FAILED_TOTAL.inc()
        logger.exception("Failed to enqueue job; reconciler will retry", extra={"job_id": job_id})

    response.status_code = status.HTTP_202_ACCEPTED
    logger.info("Job created and reserved credits", extra={"job_id": job_id, "event": "job_created"})
    result = _serialize_job(job_row)
    result["idempotent_replay"] = False
    result["credits_balance"] = int(job_row["credits_balance"])
    result["credits_reserved"] = int(job_row["credits_reserved"])
    return result


@router.get("/jobs")
def list_my_jobs(user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    # RLS enforces user_id scoping even without WHERE clause; explicit filter adds clarity.
    with get_app_conn(user_id=user.id, role=user.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM jobs
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 100
                """,
                (user.id,),
            )
            rows = cur.fetchall()
    return {"jobs": [_serialize_job(dict(r)) for r in rows]}


@router.get("/jobs/{job_id}")
def get_job(job_id: UUID, request: Request, user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    job_id_ctx.set(str(job_id))
    request.state.job_id = str(job_id)
    with get_app_conn(user_id=user.id, role=user.role) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM jobs WHERE id = %s", (str(job_id),))
            row = cur.fetchone()

    # Non-owners receive 404 to prevent leaking job existence across tenants.
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if str(row["user_id"]) != user.id and user.role != "admin":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return _serialize_job(dict(row))


@router.get("/jobs/{job_id}/result")
def download_job_result(job_id: UUID, request: Request, user: AuthenticatedUser = Depends(get_current_user)) -> FileResponse:
    settings = get_settings()
    job_id_ctx.set(str(job_id))
    request.state.job_id = str(job_id)

    with get_app_conn(user_id=user.id, role=user.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, user_id, status, result_path FROM jobs WHERE id = %s",
                (str(job_id),),
            )
            row = cur.fetchone()

    if not row or (str(row["user_id"]) != user.id and user.role != "admin"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Result file not found")

    if row["status"] != "succeeded" or not row["result_path"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Result is not available yet")

    base_dir = Path(settings.result_storage_dir).resolve()
    candidate = (base_dir / Path(row["result_path"]).name).resolve()
    if not str(candidate).startswith(str(base_dir)) or not candidate.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Result file missing")

    return FileResponse(
        path=candidate,
        media_type="application/json",
        filename=f"job-{job_id}-result.json",
    )
