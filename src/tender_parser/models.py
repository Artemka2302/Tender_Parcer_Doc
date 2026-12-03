from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class JobState(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class DocumentState(StrEnum):
    COMPLETED = "completed"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"


class OcrMode(StrEnum):
    AUTO = "auto"
    PRINTED = "printed"
    HANDWRITTEN = "handwritten"


class JobStatus(BaseModel):
    job_id: str
    state: JobState
    created_at: datetime
    updated_at: datetime
    original_filenames: list[str] = Field(default_factory=list)
    ocr_mode: OcrMode = OcrMode.AUTO
    progress_current: int = 0
    progress_total: int = 0
    error: str | None = None


class JobCreated(BaseModel):
    job_id: str
    state: JobState
    status_url: str
    result_url: str


class TableArtifact(BaseModel):
    index: int
    rows: int
    columns: int
    csv_path: str
    likely_fragment: bool = False


class DocumentResult(BaseModel):
    document_id: str
    source_path: str
    filename: str
    media_type: str | None = None
    size_bytes: int
    sha256: str
    state: DocumentState
    detected_format: str | None = None
    parser: str | None = None
    category: str = "unknown"
    markdown_path: str | None = None
    json_path: str | None = None
    spreadsheet_path: str | None = None
    tables: list[TableArtifact] = Field(default_factory=list)
    quality: dict[str, Any] = Field(default_factory=dict)
    ocr: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error: str | None = None


class ArchiveResult(BaseModel):
    source_path: str
    files_found: int
    unpacked_bytes: int


class ResultSummary(BaseModel):
    total: int
    completed: int
    unsupported: int
    failed: int
    archives: int


class PackageResult(BaseModel):
    job_id: str
    created_at: datetime
    completed_at: datetime
    markdown_path: str = "package.md"
    summary: ResultSummary
    documents: list[DocumentResult]
    archives: list[ArchiveResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
