from __future__ import annotations

import logging

from rq import Queue, Worker

from .config import get_settings
from .models import JobState
from .processor import PackageProcessor
from .queueing import redis_connection
from .storage import LocalStorage

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def process_job(job_id: str) -> None:
    settings = get_settings()
    storage = LocalStorage(settings.data_dir)
    status = storage.read_status(job_id)
    status.state = JobState.PROCESSING
    storage.write_status(status)

    inputs = sorted(path for path in storage.input_dir(job_id).iterdir() if path.is_file())
    status.progress_total = len(inputs)
    storage.write_status(status)
    try:

        def update_progress(current: int, total: int) -> None:
            status.progress_current = current
            status.progress_total = total
            storage.write_status(status)

        result = PackageProcessor(settings).process(
            job_id,
            inputs,
            storage.output_dir(job_id),
            logical_names=status.original_filenames,
            ocr_mode=status.ocr_mode,
            progress_callback=update_progress,
        )
        storage.write_result(job_id, result.model_dump(mode="json"))
        if result.summary.failed or result.summary.unsupported:
            status.state = JobState.PARTIAL if result.summary.completed else JobState.FAILED
        else:
            status.state = JobState.COMPLETED
        status.progress_current = status.progress_total
        storage.write_status(status)
    except Exception as error:
        logger.exception("Job %s failed", job_id)
        status.state = JobState.FAILED
        status.error = f"{type(error).__name__}: {error}"
        storage.write_status(status)
        raise


def main() -> None:
    settings = get_settings()
    connection = redis_connection(settings)
    worker = Worker([Queue(settings.queue_name, connection=connection)], connection=connection)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
