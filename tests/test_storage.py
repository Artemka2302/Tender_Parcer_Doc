from pathlib import Path

import pytest

from tender_parser.models import JobState, OcrMode
from tender_parser.storage import LocalStorage, safe_filename


def test_job_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    job = storage.new_job(["договор.docx"])
    loaded = storage.read_status(job.job_id)
    assert loaded.state == JobState.QUEUED
    assert loaded.original_filenames == ["договор.docx"]


def test_artifact_cannot_escape_output(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    job = storage.new_job(["a.pdf"])
    with pytest.raises(ValueError):
        storage.resolve_artifact(job.job_id, "../../status.json")


def test_safe_filename_removes_path() -> None:
    assert safe_filename("../../договор?.docx") == "договор_.docx"


def test_job_keeps_ocr_mode(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    job = storage.new_job(["note.jpg"], ocr_mode=OcrMode.HANDWRITTEN)

    loaded = storage.read_status(job.job_id)

    assert loaded.ocr_mode == OcrMode.HANDWRITTEN
