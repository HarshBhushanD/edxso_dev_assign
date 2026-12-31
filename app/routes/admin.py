from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.db import get_app_conn
from app.core.logging import request_id_ctx
from app.core.metrics import CREDITS_OPERATIONS_TOTAL
from app.routes.deps import AuthenticatedUser, require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])


class CreditAdjustmentRequest(BaseModel):
    user_id: UUID
    amount: int = Field(..., ge=1, le=10000)
    note: str = Field(..., min_length=3, max_length=256)


@router.get("/overview")
def admin_overview(admin: AuthenticatedUser = Depends(require_admin)) -> dict:
    with get_app_conn(user_id=admin.id, role=admin.role) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS count FROM users")
            user_count = int(cur.fetchone()["count"])
            cur.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM jobs
                GROUP BY status
                """
            )
            status_counts = {r["status"]: int(r["count"]) for r in cur.fetchall()}
            cur.execute(
                """
                SELECT COALESCE(SUM(credits_balance), 0) AS total_balance,
                       COALESCE(SUM(credits_reserved), 0) AS total_reserved
                FROM users
                """
            )
            totals = cur.fetchone()
    return {
        "users": user_count,
        "jobs_by_status": status_counts,
        "total_credits_balance": int(totals["total_balance"]),
        "total_credits_reserved": int(totals["total_reserved"]),
    }


@router.get("/jobs")
def admin_list_jobs(
    limit: int = Query(default=100, ge=1, le=500),
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict:
    with get_app_conn(user_id=admin.id, role=admin.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT j.id, j.user_id, u.email, j.status, j.style_preset, j.cost_credits,
                       j.attempts, j.error_message, j.created_at, j.finished_at
                FROM jobs j
                JOIN users u ON u.id = j.user_id
                ORDER BY j.created_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return {
        "jobs": [
            {
                "job_id": str(r["id"]),
                "user_id": str(r["user_id"]),
                "email": r["email"],
                "status": r["status"],
                "style_preset": r["style_preset"],
                "cost_credits": int(r["cost_credits"]),
                "attempts": int(r["attempts"]),
                "error_message": r["error_message"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                "finished_at": r["finished_at"].isoformat() if r["finished_at"] else None,
            }
            for r in rows
        ]
    }


@router.get("/refund-preview")
def refund_preview(
    start_ts: datetime,
    end_ts: datetime,
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict:
    if end_ts <= start_ts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="end_ts must be after start_ts")
    with get_app_conn(user_id=admin.id, role=admin.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT j.id AS job_id, j.user_id, j.cost_credits, j.status, j.finished_at
                FROM jobs j
                WHERE j.status = 'failed'
                  AND j.created_at >= %s
                  AND j.created_at <= %s
                  AND EXISTS (
                      SELECT 1 FROM credit_ledger cl
                      WHERE cl.job_id = j.id AND cl.entry_type = 'capture'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM credit_ledger cl
                      WHERE cl.job_id = j.id AND cl.entry_type IN ('release', 'refund')
                  )
                ORDER BY j.created_at ASC
                """,
                (start_ts, end_ts),
            )
            rows = cur.fetchall()
    return {
        "window": {"start": start_ts.isoformat(), "end": end_ts.isoformat()},
        "eligible_count": len(rows),
        "total_credits_to_refund": sum(int(r["cost_credits"]) for r in rows),
        "jobs": [
            {
                "job_id": str(r["job_id"]),
                "user_id": str(r["user_id"]),
                "cost_credits": int(r["cost_credits"]),
            }
            for r in rows
        ],
    }


@router.post("/credits/adjust")
def adjust_credits(
    payload: CreditAdjustmentRequest,
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict:
    req_id = request_id_ctx.get()
    with get_app_conn(user_id=admin.id, role=admin.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM users WHERE id = %s FOR UPDATE",
                (str(payload.user_id),),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
            cur.execute(
                """
                UPDATE users
                SET credits_balance = credits_balance + %s, updated_at = now()
                WHERE id = %s
                RETURNING credits_balance, credits_reserved
                """,
                (payload.amount, str(payload.user_id)),
            )
            updated = cur.fetchone()
            cur.execute(
                """
                INSERT INTO credit_ledger (
                    user_id, job_id, entry_type, amount, balance_delta, reserved_delta, note, request_id
                )
                VALUES (%s, NULL, 'adjustment', %s, %s, 0, %s, %s)
                """,
                (str(payload.user_id), payload.amount, payload.amount, payload.note, req_id),
            )
            cur.execute(
                """
                INSERT INTO audit_logs (actor_user_id, event_type, resource_type, resource_id, request_id, details)
                VALUES (%s, 'credit_adjustment', 'user', %s, %s, jsonb_build_object('amount', %s::int, 'note', %s::text))
                """,
                (admin.id, str(payload.user_id), req_id, payload.amount, payload.note),
            )
    CREDITS_OPERATIONS_TOTAL.labels(entry_type="adjustment").inc()
    return {
        "user_id": str(payload.user_id),
        "credits_balance": int(updated["credits_balance"]),
        "credits_reserved": int(updated["credits_reserved"]),
    }
