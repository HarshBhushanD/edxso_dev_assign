from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS_TOTAL = Counter(
    "edxso_http_requests_total",
    "Total HTTP requests handled by the API",
    ["method", "route", "status_code"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "edxso_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

AUTH_FAILURES_TOTAL = Counter(
    "edxso_auth_failures_total",
    "Total authentication and authorization failures (401/403)",
    ["status_code", "route"],
)

JOBS_CREATED_TOTAL = Counter(
    "edxso_jobs_created_total",
    "Total generation jobs created",
    ["style_preset", "idempotent_replay"],
)

JOBS_ENQUEUE_FAILED_TOTAL = Counter(
    "edxso_jobs_enqueue_failed_total",
    "Jobs persisted in pending_enqueue because queue enqueue failed",
)

CREDITS_OPERATIONS_TOTAL = Counter(
    "edxso_credits_operations_total",
    "Credit ledger operations performed",
    ["entry_type"],
)

QUEUE_LENGTH = Gauge(
    "edxso_queue_length",
    "Current number of jobs waiting in the generation RQ queue",
)

DB_UP = Gauge(
    "edxso_db_up",
    "Whether the API can reach PostgreSQL (1=up, 0=down)",
)

REDIS_UP = Gauge(
    "edxso_redis_up",
    "Whether the API can reach Redis (1=up, 0=down)",
)
