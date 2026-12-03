from __future__ import annotations

import shutil
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse

from . import __version__
from .config import Settings, get_settings
from .models import JobCreated, JobState, JobStatus, OcrMode
from .queueing import enqueue_job, redis_connection
from .storage import LocalStorage, safe_filename

app = FastAPI(
    title="Tender Document Parser",
    version=__version__,
    description="Извлечение Markdown/JSON/CSV из тендерных документов и архивов.",
)

SettingsDep = Annotated[Settings, Depends(get_settings)]


def storage_dependency(settings: SettingsDep) -> LocalStorage:
    return LocalStorage(settings.data_dir)


StorageDep = Annotated[LocalStorage, Depends(storage_dependency)]


@app.get("/health/live", tags=["health"])
def live() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/health/ready", tags=["health"])
def ready(settings: SettingsDep) -> dict[str, str]:
    if settings.queue_mode == "rq":
        try:
            redis_connection(settings).ping()
        except Exception as error:
            raise HTTPException(status_code=503, detail="Redis is unavailable") from error
    return {"status": "ready"}


@app.post(
    "/v1/documents",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["documents"],
)
async def create_document_job(
    request: Request,
    files: Annotated[list[UploadFile], File(description="Документы или архивы")],
    settings: SettingsDep,
    storage: StorageDep,
    ocr_mode: Annotated[
        OcrMode,
        Form(description="auto, printed или handwritten"),
    ] = OcrMode.AUTO,
) -> JobCreated:
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required")
    if len(files) > settings.max_files_per_request:
        raise HTTPException(
            status_code=413,
            detail=f"Too many files; limit is {settings.max_files_per_request}",
        )

    names = [safe_filename(item.filename, f"document-{index}") for index, item in enumerate(files)]
    job = storage.new_job(names, ocr_mode=ocr_mode)
    written: list[Path] = []
    try:
        total = 0
        for index, upload in enumerate(files):
            filename = names[index]
            target = storage.input_dir(job.job_id) / f"{index:04d}-{filename}"
            with target.open("wb") as output:
                while chunk := await upload.read(1024 * 1024):
                    total += len(chunk)
                    if total > settings.max_upload_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"Upload exceeds {settings.max_upload_bytes} bytes",
                        )
                    output.write(chunk)
            written.append(target)
            await upload.close()
        enqueue_job(settings, job.job_id)
    except HTTPException:
        shutil.rmtree(storage.job_dir(job.job_id), ignore_errors=True)
        raise
    except Exception as error:
        shutil.rmtree(storage.job_dir(job.job_id), ignore_errors=True)
        raise HTTPException(status_code=503, detail=f"Could not enqueue job: {error}") from error

    base = str(request.base_url).rstrip("/")
    return JobCreated(
        job_id=job.job_id,
        state=JobState.QUEUED,
        status_url=f"{base}/v1/documents/{job.job_id}",
        result_url=f"{base}/v1/documents/{job.job_id}/result",
    )


@app.get("/v1/documents/{job_id}", response_model=JobStatus, tags=["documents"])
def get_document_job(
    job_id: str,
    storage: StorageDep,
) -> JobStatus:
    try:
        return storage.read_status(job_id)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=404, detail="Job not found") from error


@app.get("/v1/documents/{job_id}/result", tags=["documents"])
def get_document_result(
    job_id: str,
    storage: StorageDep,
) -> JSONResponse:
    try:
        job = storage.read_status(job_id)
        if job.state in {JobState.QUEUED, JobState.PROCESSING}:
            raise HTTPException(status_code=409, detail=f"Job is {job.state}")
        return JSONResponse(storage.read_result(job_id))
    except HTTPException:
        raise
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=404, detail="Result not found") from error


@app.get("/v1/documents/{job_id}/result.md", tags=["documents"])
def get_document_markdown(
    job_id: str,
    storage: StorageDep,
) -> FileResponse:
    try:
        job = storage.read_status(job_id)
        if job.state in {JobState.QUEUED, JobState.PROCESSING}:
            raise HTTPException(status_code=409, detail=f"Job is {job.state}")
        path = storage.resolve_artifact(job_id, "package.md")
    except HTTPException:
        raise
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=404, detail="Markdown result not found") from error
    return FileResponse(path, media_type="text/markdown; charset=utf-8", filename="package.md")


@app.get("/v1/documents/{job_id}/artifacts/{artifact_path:path}", tags=["documents"])
def download_artifact(
    job_id: str,
    artifact_path: str,
    storage: StorageDep,
) -> FileResponse:
    try:
        path = storage.resolve_artifact(job_id, artifact_path)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=404, detail="Artifact not found") from error
    return FileResponse(path, filename=path.name)
