from prometheus_client import Counter, Gauge, Histogram

WORKER_HEARTBEAT_TS = Gauge(
    "edxso_worker_heartbeat_timestamp_seconds",
    "Unix timestamp of the most recent worker heartbeat",
    ["worker_id"],
    multiprocess_mode="mostrecent",
)

WORKER_JOBS_COMPLETED_TOTAL = Counter(
    "edxso_worker_jobs_completed_total",
    "Total jobs processed by worker grouped by final outcome",
    ["outcome"],
)

WORKER_JOB_DURATION_SECONDS = Histogram(
    "edxso_worker_job_duration_seconds",
    "Duration of generation job execution in seconds",
    buckets=(0.5, 1, 5, 15, 30, 45, 60, 75, 90, 120, 180),
)

RECONCILER_RUNS_TOTAL = Counter(
    "edxso_reconciler_runs_total",
    "Total reconciler sweeps completed",
)

RECONCILER_REQUEUED_TOTAL = Counter(
    "edxso_reconciler_requeued_total",
    "Jobs re-queued by the reconciler after staying in pending_enqueue",
)

RECONCILER_RELEASED_TOTAL = Counter(
    "edxso_reconciler_released_total",
    "Abandoned jobs marked failed and released by the reconciler",
)

RECONCILER_LAST_RUN_TS = Gauge(
    "edxso_reconciler_last_run_timestamp_seconds",
    "Unix timestamp of the last completed reconciler sweep",
    multiprocess_mode="mostrecent",
)
