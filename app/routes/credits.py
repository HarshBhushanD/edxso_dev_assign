from fastapi import APIRouter, Depends

from app.core.db import get_app_conn
from app.routes.deps import AuthenticatedUser, get_current_user

router = APIRouter(prefix="/api/credits", tags=["credits"])


@router.get("/balance")
def get_balance(user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    with get_app_conn(user_id=user.id, role=user.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT credits_balance, credits_reserved, updated_at FROM users WHERE id = %s",
                (user.id,),
            )
            row = cur.fetchone()
    return {
        "credits_balance": int(row["credits_balance"]) if row else 0,
        "credits_reserved": int(row["credits_reserved"]) if row else 0,
        "updated_at": row["updated_at"].isoformat() if row and row["updated_at"] else None,
    }


@router.get("/ledger")
def get_ledger(user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    with get_app_conn(user_id=user.id, role=user.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, job_id, entry_type, amount, balance_delta, reserved_delta, note, created_at
                FROM credit_ledger
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 100
                """,
                (user.id,),
            )
            rows = cur.fetchall()
    return {
        "entries": [
            {
                "id": str(r["id"]),
                "job_id": str(r["job_id"]) if r["job_id"] else None,
                "entry_type": r["entry_type"],
                "amount": int(r["amount"]),
                "balance_delta": int(r["balance_delta"]),
                "reserved_delta": int(r["reserved_delta"]),
                "note": r["note"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ]
    }
