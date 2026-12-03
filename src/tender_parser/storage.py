from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO
from uuid import uuid4

from .models import JobState, JobStatus, OcrMode

_SAFE_NAME = re.compile(r"[^\w.()\[\] -]+", re.UNICODE)
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def utcnow() -> datetime:
    return datetime.now(UTC)


def sanitize_unicode(value: str) -> str:
    """Repair archive names decoded through surrogateescape.

    Some Russian tender archives contain DOS/CP866 file names. 7-Zip can extract
    those files on Linux, but Python then exposes undecodable bytes as surrogate
    code points. Such strings cannot be written to UTF-8 JSON or Markdown.
    """
    if not _SURROGATE.search(value):
        return value

    parts = re.split(r"([/\\])", value)
    repaired: list[str] = []
    for part in parts:
        if not _SURROGATE.search(part):
            repaired.append(part)
            continue
        raw = part.encode("utf-8", errors="surrogateescape")
        candidates: list[str] = []
        for encoding in ("utf-8", "cp866", "cp1251"):
            try:
                candidates.append(raw.decode(encoding))
            except UnicodeDecodeError:
                continue
        if candidates:
            repaired.append(max(candidates, key=_decoded_name_score))
        else:
            repaired.append(_SURROGATE.sub("�", part))
    return "".join(repaired)


def sanitize_data(value: Any) -> Any:
    """Recursively make strings safe for UTF-8 artifacts."""
    if isinstance(value, str):
        return sanitize_unicode(value)
    if isinstance(value, dict):
        return {
            sanitize_unicode(key) if isinstance(key, str) else key: sanitize_data(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(sanitize_data(item) for item in value)
    return value


def _decoded_name_score(value: str) -> tuple[int, int, int]:
    cyrillic = sum("\u0400" <= char <= "\u04ff" for char in value)
    controls = sum(ord(char) < 32 and char not in "\t\n\r" for char in value)
    replacement = value.count("�")
    return (cyrillic, -controls, -replacement)


def safe_filename(filename: str | None, fallback: str = "document") -> str:
    name = sanitize_unicode(Path(filename or fallback).name).replace("\x00", "").strip()
    name = _SAFE_NAME.sub("_", name).strip(" .")
    return name[:240] or fallback


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.jobs_dir = self.root / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def new_job(
        self,
        original_filenames: list[str],
        ocr_mode: OcrMode = OcrMode.AUTO,
    ) -> JobStatus:
        job_id = uuid4().hex
        job_dir = self.job_dir(job_id)
        (job_dir / "input").mkdir(parents=True)
        (job_dir / "output").mkdir()
        now = utcnow()
        status = JobStatus(
            job_id=job_id,
            state=JobState.QUEUED,
            created_at=now,
            updated_at=now,
            original_filenames=original_filenames,
            ocr_mode=ocr_mode,
        )
        self.write_status(status)
        return status

    def job_dir(self, job_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise ValueError("invalid job id")
        return self.jobs_dir / job_id

    def input_dir(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "input"

    def output_dir(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "output"

    def status_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "status.json"

    def result_path(self, job_id: str) -> Path:
        return self.output_dir(job_id) / "result.json"

    def save_stream(self, job_id: str, filename: str, source: BinaryIO) -> tuple[Path, int]:
        target = self.input_dir(job_id) / safe_filename(filename)
        size = 0
        with target.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                output.write(chunk)
                size += len(chunk)
        return target, size

    def write_status(self, status: JobStatus) -> None:
        status.updated_at = utcnow()
        self.atomic_json(self.status_path(status.job_id), status.model_dump(mode="json"))

    def read_status(self, job_id: str) -> JobStatus:
        path = self.status_path(job_id)
        if not path.is_file():
            raise FileNotFoundError(job_id)
        return JobStatus.model_validate_json(path.read_text(encoding="utf-8"))

    def write_result(self, job_id: str, data: dict[str, Any]) -> None:
        self.atomic_json(self.result_path(job_id), data)

    def read_result(self, job_id: str) -> dict[str, Any]:
        path = self.result_path(job_id)
        if not path.is_file():
            raise FileNotFoundError(job_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def resolve_artifact(self, job_id: str, relative_path: str) -> Path:
        output = self.output_dir(job_id).resolve()
        candidate = (output / relative_path).resolve()
        if candidate != output and output not in candidate.parents:
            raise ValueError("artifact path escapes output directory")
        if not candidate.is_file():
            raise FileNotFoundError(relative_path)
        return candidate

    @staticmethod
    def atomic_json(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(sanitize_data(data), output, ensure_ascii=False, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
