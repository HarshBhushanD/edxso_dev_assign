from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status

from app.core.logging import user_id_ctx
from app.core.security import decode_access_token

SESSION_COOKIE_NAME = "edxso_session"


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    email: str
    role: str


def _extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token
    return None


def get_current_user(request: Request) -> AuthenticatedUser:
    token = _extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    try:
        payload = decode_access_token(token)
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    user = AuthenticatedUser(
        id=str(payload["sub"]),
        email=str(payload.get("email", "")),
        role=str(payload["role"]),
    )
    user_id_ctx.set(user.id)
    request.state.user_id = user.id
    return user


def require_admin(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return user
