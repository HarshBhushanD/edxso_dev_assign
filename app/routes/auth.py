import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.db import get_app_conn
from app.core.security import create_access_token, verify_password
from app.routes.deps import AuthenticatedUser, SESSION_COOKIE_NAME, get_current_user

logger = logging.getLogger("auth")
router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict:
    settings = get_settings()
    with get_app_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, email, password_hash, role FROM auth_lookup_user(%s)",
                (payload.email.strip(),),
            )
            row = cur.fetchone()

    if not row or not verify_password(payload.password, row["password_hash"]):
        logger.warning(
            "Login failed",
            extra={"event": "auth_login_failed", "client_ip": request.client.host if request.client else "-"},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    user_id = str(row["id"])
    email = str(row["email"])
    role = str(row["role"])
    token = create_access_token(user_id=user_id, email=email, role=role)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.jwt_expire_minutes * 60,
        path="/",
    )

    logger.info(
        "Login succeeded",
        extra={"event": "auth_login_succeeded", "user_id": user_id},
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user_id, "email": email, "role": role},
    }


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me")
def me(user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    with get_app_conn(user_id=user.id, role=user.role) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, email, role, credits_balance, credits_reserved FROM users WHERE id = %s",
                (user.id,),
            )
            row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "role": row["role"],
        "credits_balance": int(row["credits_balance"]),
        "credits_reserved": int(row["credits_reserved"]),
    }
