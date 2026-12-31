from fastapi import APIRouter, HTTPException, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.core.db import get_app_conn
from app.core.metrics import DB_UP, QUEUE_LENGTH, REDIS_UP
from app.services.queue import get_queue_length, get_redis

router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> dict:
    db_ok = False
    redis_ok = False
    try:
        with get_app_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        db_ok = True
        DB_UP.set(1)
    except Exception:
        DB_UP.set(0)

    try:
        r = get_redis()
        r.ping()
        redis_ok = True
        REDIS_UP.set(1)
    except Exception:
        REDIS_UP.set(0)

    if not (db_ok and redis_ok):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"db": db_ok, "redis": redis_ok},
        )
    return {"status": "ready", "db": db_ok, "redis": redis_ok}


@router.get("/metrics")
def metrics() -> Response:
    try:
        QUEUE_LENGTH.set(get_queue_length())
        REDIS_UP.set(1)
    except Exception:
        REDIS_UP.set(0)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
