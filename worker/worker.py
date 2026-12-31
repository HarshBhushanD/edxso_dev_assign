import logging
import os
import shutil
import socket
import threading
import time
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler, make_server

# Ensure PROMETHEUS_MULTIPROC_DIR is set before importing prometheus_client metrics
# so forked RQ work-horse processes report job counters and histograms to :9101.
_multiproc_dir = Path(os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", "/tmp/edxso_prom_worker"))
if _multiproc_dir.exists():
    shutil.rmtree(_multiproc_dir, ignore_errors=True)
_multiproc_dir.mkdir(parents=True, exist_ok=True)

from prometheus_client import CollectorRegistry, make_wsgi_app, multiprocess
from rq import Worker

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.queue import get_redis
from worker.metrics import WORKER_HEARTBEAT_TS

logger = logging.getLogger("worker")


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


def _start_multiproc_metrics_server(port: int) -> None:
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    app = make_wsgi_app(registry)
    server = make_server("0.0.0.0", port, app, handler_class=_QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()


def _heartbeat_loop(worker_id: str, stop_event: threading.Event, interval: int = 5) -> None:
    redis_conn = get_redis()
    key = f"edxso:worker:heartbeat:{worker_id}"
    while not stop_event.is_set():
        now_ts = time.time()
        # Always update the local Prometheus heartbeat gauge so brief Redis fsync stalls
        # do not falsely mark a live worker process as missing.
        WORKER_HEARTBEAT_TS.labels(worker_id=worker_id).set(now_ts)
        try:
            redis_conn.set(key, str(now_ts), ex=30)
        except Exception:
            logger.exception("Failed to emit worker heartbeat to Redis")
        stop_event.wait(interval)


def main() -> None:
    settings = get_settings()
    configure_logging(service="worker", level=settings.log_level)

    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    metrics_port = int(os.environ.get("WORKER_METRICS_PORT", "9101"))
    _start_multiproc_metrics_server(metrics_port)
    logger.info("Worker multiprocess metrics server listening on :%d (worker_id=%s)", metrics_port, worker_id)

    stop_event = threading.Event()
    hb_thread = threading.Thread(
        target=_heartbeat_loop,
        args=(worker_id, stop_event),
        daemon=True,
    )
    hb_thread.start()

    try:
        redis_conn = get_redis()
        worker = Worker([settings.rq_queue_name], connection=redis_conn, name=worker_id)
        logger.info("Starting RQ worker on queue '%s'", settings.rq_queue_name)
        worker.work(with_scheduler=True)
    finally:
        stop_event.set()
        hb_thread.join(timeout=3)


if __name__ == "__main__":
    main()
