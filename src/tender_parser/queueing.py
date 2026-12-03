from __future__ import annotations

from redis import Redis
from rq import Queue

from .config import Settings


def redis_connection(settings: Settings) -> Redis:
    return Redis.from_url(settings.redis_url)


def enqueue_job(settings: Settings, job_id: str) -> None:
    if settings.queue_mode == "inline":
        from .worker import process_job

        process_job(job_id)
        return
    queue = Queue(settings.queue_name, connection=redis_connection(settings))
    queue.enqueue(
        "tender_parser.worker.process_job",
        job_id,
        job_timeout=settings.processing_timeout_seconds,
        result_ttl=3600,
        failure_ttl=7 * 24 * 3600,
    )
