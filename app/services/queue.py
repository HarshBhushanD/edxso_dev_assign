import logging

from redis import Redis
from rq import Queue, Retry

from app.core.config import get_settings

logger = logging.getLogger("queue")


def get_redis() -> Redis:
    settings = get_settings()
    return Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=3)


def get_queue() -> Queue:
    settings = get_settings()
    return Queue(name=settings.rq_queue_name, connection=get_redis())


def enqueue_generation_job(job_id: str, max_retries: int, request_id: str) -> str:
    """Enqueue a generation job in RQ using the DB job_id as the RQ job ID."""
    q = get_queue()
    rq_job = q.enqueue(
        "worker.tasks.process_generation_job",
        kwargs={"job_id": job_id, "request_id": request_id},
        job_id=job_id,
        retry=Retry(max=max_retries, interval=[2, 5]),
        job_timeout=300,
        result_ttl=3600,
        failure_ttl=86400,
    )
    logger.info("Enqueued job to RQ", extra={"job_id": job_id, "request_id": request_id})
    return str(rq_job.id)


def get_queue_length() -> int:
    q = get_queue()
    return int(q.count)
