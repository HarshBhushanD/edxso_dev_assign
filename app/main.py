import logging
import time
import uuid

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.logging import configure_logging, job_id_ctx, request_id_ctx, user_id_ctx
from app.core.metrics import (
    AUTH_FAILURES_TOTAL,
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUESTS_TOTAL,
)
from app.routes import admin, auth, credits, health, jobs

settings = get_settings()
configure_logging(service="api", level=settings.log_level)
logger = logging.getLogger("api")

app = FastAPI(
    title="EDXSO Generation API",
    version="1.0.0",
    docs_url="/api/docs" if settings.app_env != "production" else None,
    redoc_url=None,
)

if settings.cors_allowed_origins.strip():
    origins = [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    )


def _route_label(request: Request) -> str:
    route = request.scope.get("route")
    if route and hasattr(route, "path"):
        return str(route.path)
    return request.url.path


@app.middleware("http")
async def observability_and_security_middleware(request: Request, call_next) -> Response:
    req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    req_token = request_id_ctx.set(req_id)
    job_token = job_id_ctx.set("-")
    user_token = user_id_ctx.set("-")
    start = time.perf_counter()
    status_code = 500
    try:
        response: Response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
    finally:
        duration = time.perf_counter() - start
        route_name = _route_label(request)
        if route_name != "/metrics":
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                route=route_name,
                status_code=str(status_code),
            ).inc()
            HTTP_REQUEST_DURATION_SECONDS.labels(
                method=request.method,
                route=route_name,
            ).observe(duration)
            if status_code in (401, 403):
                AUTH_FAILURES_TOTAL.labels(
                    status_code=str(status_code),
                    route=route_name,
                ).inc()
            logger.info(
                "HTTP request handled",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "latency_ms": round(duration * 1000, 2),
                    "client_ip": request.client.host if request.client else "-",
                    "user_id": getattr(request.state, "user_id", user_id_ctx.get()),
                    "job_id": getattr(request.state, "job_id", job_id_ctx.get()),
                },
            )
        request_id_ctx.reset(req_token)
        job_id_ctx.reset(job_token)
        user_id_ctx.reset(user_token)


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(jobs.router)
app.include_router(credits.router)
app.include_router(admin.router)
