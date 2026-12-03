from __future__ import annotations

import json
import mimetypes
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .archive import (
    ArchiveError,
    ArchivePasswordRequired,
    ArchiveSecurityError,
    extract_archive,
    is_archive,
)
from .classifier import classify_document
from .config import Settings
from .docling_adapter import (
    DoclingParser,
    ParsedDocument,
    ParserUnavailable,
    UnsupportedFormat,
    score_text_quality,
    supports,
)
from .handwriting import HandwritingParser, HandwritingRecognitionError
from .input_validation import FileInspection, InputValidationError, inspect_input
from .models import (
    ArchiveResult,
    DocumentResult,
    DocumentState,
    OcrMode,
    PackageResult,
    ResultSummary,
    TableArtifact,
)
from .quality import assess_extraction
from .spreadsheet import extract_spreadsheet
from .storage import sanitize_data, sanitize_unicode, sha256_file


class PackageProcessor:
    def __init__(
        self,
        settings: Settings,
        parser: DoclingParser | None = None,
        handwriting_parser: HandwritingParser | None = None,
    ):
        self.settings = settings
        self.parser = parser or DoclingParser(settings)
        self._handwriting_parser = handwriting_parser
        self._ocr_mode = OcrMode.AUTO
        self.documents: list[DocumentResult] = []
        self.archives: list[ArchiveResult] = []
        self.warnings: list[str] = []
        self._archive_files_seen = 0
        self._archive_bytes_seen = 0

    def process(
        self,
        job_id: str,
        inputs: list[Path],
        output_dir: Path,
        logical_names: list[str] | None = None,
        ocr_mode: OcrMode | str = OcrMode.AUTO,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> PackageResult:
        started = datetime.now(UTC)
        self._ocr_mode = OcrMode(ocr_mode)
        work_dir = output_dir / ".work"
        work_dir.mkdir(parents=True, exist_ok=True)
        documents_dir = output_dir / "documents"
        documents_dir.mkdir(parents=True, exist_ok=True)

        for index, path in enumerate(inputs):
            logical_name = logical_names[index] if logical_names else path.name
            self._walk(
                path=path,
                logical_path=logical_name,
                depth=0,
                work_dir=work_dir,
                documents_dir=documents_dir,
            )
            if progress_callback:
                progress_callback(index + 1, len(inputs))

        self._write_package_markdown(output_dir)
        shutil.rmtree(work_dir, ignore_errors=True)
        completed = sum(item.state == DocumentState.COMPLETED for item in self.documents)
        unsupported = sum(item.state == DocumentState.UNSUPPORTED for item in self.documents)
        failed = sum(item.state == DocumentState.FAILED for item in self.documents)
        return PackageResult(
            job_id=job_id,
            created_at=started,
            completed_at=datetime.now(UTC),
            summary=ResultSummary(
                total=len(self.documents),
                completed=completed,
                unsupported=unsupported,
                failed=failed,
                archives=len(self.archives),
            ),
            documents=self.documents,
            archives=self.archives,
            warnings=self.warnings,
            metadata={
                "output_format_version": "1.2",
                "ocr_mode": self._ocr_mode,
            },
        )

    def _write_package_markdown(self, output_dir: Path) -> None:
        sections = ["# Пакет тендерных документов", ""]
        for item in self.documents:
            sections.extend([f"## {item.source_path}", ""])
            if item.state != DocumentState.COMPLETED or not item.markdown_path:
                reason = f"{item.error_code}: {item.error}" if item.error_code else item.error or ""
                sections.extend([f"> Статус: {item.state}. {reason}".rstrip(), ""])
                continue
            content_path = output_dir / item.markdown_path
            sections.extend([content_path.read_text(encoding="utf-8"), ""])
        (output_dir / "package.md").write_text(
            sanitize_unicode("\n".join(sections)),
            encoding="utf-8",
        )

    def _walk(
        self,
        *,
        path: Path,
        logical_path: str,
        depth: int,
        work_dir: Path,
        documents_dir: Path,
    ) -> None:
        logical_path = sanitize_unicode(logical_path)
        if _is_ignorable_system_file(path):
            self.warnings.append(f"skipped_system_file:{logical_path}")
            return
        try:
            inspection = inspect_input(path)
        except InputValidationError as error:
            self._append_failed(
                path,
                logical_path,
                str(error),
                error_code=error.code,
                inspection=error.inspection,
            )
            return
        if is_archive(path):
            self._process_archive(
                path,
                logical_path,
                depth,
                work_dir,
                documents_dir,
                inspection,
            )
            return
        self._process_document(path, logical_path, work_dir, documents_dir, inspection)

    def _process_archive(
        self,
        path: Path,
        logical_path: str,
        depth: int,
        work_dir: Path,
        documents_dir: Path,
        inspection: FileInspection,
    ) -> None:
        if depth >= self.settings.max_archive_depth:
            self._append_failed(
                path,
                logical_path,
                "maximum archive nesting depth exceeded",
                error_code="archive_depth_exceeded",
                inspection=inspection,
            )
            return
        extract_dir = work_dir / f"archive-{uuid4().hex}"
        remaining_files = self.settings.max_archive_files - self._archive_files_seen
        remaining_bytes = self.settings.max_archive_unpacked_bytes - self._archive_bytes_seen
        if remaining_files <= 0 or remaining_bytes <= 0:
            self._append_failed(
                path,
                logical_path,
                "cumulative archive limit exceeded",
                error_code="archive_limit_exceeded",
                inspection=inspection,
            )
            return
        try:
            extracted = extract_archive(
                path,
                extract_dir,
                max_files=remaining_files,
                max_unpacked_bytes=remaining_bytes,
                timeout_seconds=self.settings.processing_timeout_seconds,
            )
            self._archive_files_seen += len(extracted.files)
            self._archive_bytes_seen += extracted.total_bytes
            self.archives.append(
                ArchiveResult(
                    source_path=logical_path,
                    files_found=len(extracted.files),
                    unpacked_bytes=extracted.total_bytes,
                )
            )
            for member in extracted.files:
                relative = member.relative_to(extract_dir).as_posix()
                self._walk(
                    path=member,
                    logical_path=f"{logical_path}/{relative}",
                    depth=depth + 1,
                    work_dir=work_dir,
                    documents_dir=documents_dir,
                )
        except ArchivePasswordRequired as error:
            self._append_failed(
                path,
                logical_path,
                str(error),
                error_code="archive_password_required",
                inspection=inspection,
            )
        except ArchiveSecurityError as error:
            self._append_failed(
                path,
                logical_path,
                str(error),
                error_code="archive_security_error",
                inspection=inspection,
            )
        except ArchiveError as error:
            self._append_failed(
                path,
                logical_path,
                str(error),
                error_code="archive_error",
                inspection=inspection,
            )

    def _process_document(
        self,
        path: Path,
        logical_path: str,
        work_dir: Path,
        documents_dir: Path,
        inspection: FileInspection,
    ) -> None:
        document_id = uuid4().hex
        size = path.stat().st_size
        digest = sha256_file(path)
        media_type = _guess_media_type(path)
        base = DocumentResult(
            document_id=document_id,
            source_path=logical_path,
            filename=sanitize_unicode(path.name),
            media_type=media_type,
            size_bytes=size,
            sha256=digest,
            state=DocumentState.UNSUPPORTED,
            detected_format=inspection.detected_format,
        )
        if not supports(path):
            base.error_code = "unsupported_format"
            base.error = f"unsupported extension: {path.suffix or '<none>'}"
            self.documents.append(base)
            return

        target_dir = documents_dir / document_id
        target_dir.mkdir()
        try:
            use_handwriting = self._ocr_mode == OcrMode.HANDWRITTEN and path.suffix.lower() in {
                ".pdf",
                ".png",
                ".jpg",
                ".jpeg",
                ".tif",
                ".tiff",
                ".bmp",
                ".webp",
            }
            if use_handwriting:
                if self._handwriting_parser is None:
                    self._handwriting_parser = HandwritingParser(self.settings)
                parsed = self._handwriting_parser.parse(path, work_dir)
            else:
                parsed = self.parser.parse(path, work_dir)
                if self._ocr_mode == OcrMode.HANDWRITTEN:
                    base.warnings.append("handwriting_mode_not_applicable_to_format")
                elif self._ocr_mode == OcrMode.AUTO and path.suffix.lower() in _OCR_SUFFIXES:
                    parsed = self._auto_select_handwriting(path, work_dir, parsed)
            markdown = parsed.markdown
            spreadsheet = None
            if path.suffix.lower() in {".xlsx", ".xlsm"}:
                try:
                    spreadsheet = extract_spreadsheet(path)
                    if spreadsheet.markdown:
                        markdown = spreadsheet.markdown
                except Exception as error:
                    base.warnings.append(
                        f"spreadsheet_metadata_failed: {type(error).__name__}: {error}"
                    )

            quality = assess_extraction(markdown, parsed.tables)
            base.quality = {
                "meaningful_characters": quality.meaningful_characters,
                "words": quality.words,
                "nonempty_tables": quality.nonempty_tables,
            }
            base.ocr = parsed.ocr_metadata or {
                "mode": "not_applicable",
                "engine": parsed.parser,
            }
            base.warnings.extend(parsed.warnings or [])
            if not quality.accepted:
                base.state = DocumentState.FAILED
                base.error_code = quality.error_code
                base.error = quality.error
                shutil.rmtree(target_dir, ignore_errors=True)
                self.documents.append(base)
                return

            markdown_path = target_dir / "content.md"
            json_path = target_dir / "content.json"
            markdown_path.write_text(sanitize_unicode(markdown), encoding="utf-8")
            json_path.write_text(
                json.dumps(sanitize_data(parsed.structured), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if spreadsheet is not None:
                spreadsheet_path = target_dir / "spreadsheet.json"
                spreadsheet_path.write_text(
                    json.dumps(
                        sanitize_data(spreadsheet.structured),
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                base.spreadsheet_path = spreadsheet_path.relative_to(
                    documents_dir.parent
                ).as_posix()
            tables: list[TableArtifact] = []
            for table in parsed.tables:
                if table.rows == 0 or table.columns == 0:
                    base.warnings.append(f"skipped_empty_table:{table.index}")
                    continue
                csv_path = target_dir / f"table-{table.index}.csv"
                csv_path.write_text(
                    sanitize_unicode(table.csv_content),
                    encoding="utf-8-sig",
                )
                tables.append(
                    TableArtifact(
                        index=table.index,
                        rows=table.rows,
                        columns=table.columns,
                        csv_path=csv_path.relative_to(documents_dir.parent).as_posix(),
                        likely_fragment=table.rows <= 1 or table.columns <= 1,
                    )
                )
            base.state = DocumentState.COMPLETED
            base.parser = parsed.parser
            base.category = classify_document(Path(logical_path).name, markdown)
            base.markdown_path = markdown_path.relative_to(documents_dir.parent).as_posix()
            base.json_path = json_path.relative_to(documents_dir.parent).as_posix()
            base.tables = tables
        except UnsupportedFormat as error:
            base.state = DocumentState.UNSUPPORTED
            base.error_code = "unsupported_format"
            base.error = str(error)
        except ParserUnavailable as error:
            base.state = DocumentState.FAILED
            base.error_code = "parser_unavailable"
            base.error = str(error)
        except HandwritingRecognitionError as error:
            base.state = DocumentState.FAILED
            base.error_code = "handwriting_recognition_failed"
            base.error = str(error)
        except Exception as error:  # isolate a bad attachment from the rest of the package
            base.state = DocumentState.FAILED
            base.error_code = "parser_error"
            base.error = f"{type(error).__name__}: {error}"
        if base.state != DocumentState.COMPLETED:
            shutil.rmtree(target_dir, ignore_errors=True)
        self.documents.append(base)
    def _auto_select_handwriting(
        self,
        path: Path,
        work_dir: Path,
        printed: ParsedDocument,
    ) -> ParsedDocument:
        printed.ocr_metadata = printed.ocr_metadata or {}
        printed.ocr_metadata["auto_decision"] = "printed"
        if not self.settings.handwriting_auto_enabled:
            printed.ocr_metadata["auto_reason"] = "handwriting_auto_disabled"
            return printed
        printed_score = float(
            printed.ocr_metadata.get("quality_score", score_text_quality(printed.markdown))
        )
        if printed_score >= self.settings.handwriting_auto_printed_score_threshold:
            printed.ocr_metadata["auto_reason"] = "printed_quality_is_sufficient"
            return printed
        try:
            if self._handwriting_parser is None:
                self._handwriting_parser = HandwritingParser(self.settings)
            handwritten = self._handwriting_parser.parse(path, work_dir)
        except Exception as error:
            printed.warnings = (printed.warnings or []) + [
                f"handwriting_auto_failed:{type(error).__name__}"
            ]
            printed.ocr_metadata["auto_reason"] = "handwriting_candidate_failed"
            return printed

        handwritten_score = score_text_quality(handwritten.markdown)
        handwriting_metadata = handwritten.ocr_metadata or {}
        handwriting_confidence = float(handwriting_metadata.get("mean_confidence", 0.0))
        minimum_score = max(
            0.45,
            printed_score + self.settings.handwriting_auto_min_quality_gain,
        )
        select_handwriting = (
            handwriting_confidence >= self.settings.handwriting_auto_min_confidence
            and handwritten_score >= minimum_score
        )
        candidate_summary = {
            "quality_score": round(handwritten_score, 4),
            "mean_confidence": round(handwriting_confidence, 4),
        }
        if not select_handwriting:
            printed.ocr_metadata["auto_reason"] = "printed_candidate_kept"
            printed.ocr_metadata["handwriting_candidate"] = candidate_summary
            printed.warnings = (printed.warnings or []) + ["handwriting_auto_candidate_rejected"]
            return printed

        handwriting_metadata.update(
            {
                "auto_decision": "handwritten",
                "auto_reason": "handwriting_candidate_is_better",
                "quality_score": round(handwritten_score, 4),
                "printed_candidate": {
                    "engine": printed.ocr_metadata.get("engine"),
                    "quality_score": round(printed_score, 4),
                },
            }
        )
        handwritten.ocr_metadata = handwriting_metadata
        handwritten.warnings = sorted(
            set(
                (printed.warnings or [])
                + (handwritten.warnings or [])
                + ["handwriting_auto_selected"]
            )
        )
        return handwritten

    def _append_failed(
        self,
        path: Path,
        logical_path: str,
        error: str,
        *,
        error_code: str,
        inspection: FileInspection | None = None,
    ) -> None:
        self.documents.append(
            DocumentResult(
                document_id=uuid4().hex,
                source_path=logical_path,
                filename=sanitize_unicode(path.name),
                media_type=(inspection.media_type if inspection else None)
                or _guess_media_type(path),
                size_bytes=path.stat().st_size,
                sha256=sha256_file(path),
                state=DocumentState.FAILED,
                detected_format=inspection.detected_format if inspection else None,
                error_code=error_code,
                error=error,
            )
        )


def _is_ignorable_system_file(path: Path) -> bool:
    name = path.name
    lowered = name.lower()
    return (
        name.startswith("~$")
        or name.startswith("._")
        or lowered in {".ds_store", "thumbs.db", "desktop.ini"}
        or "__macosx" in {part.lower() for part in path.parts}
    )


_MEDIA_TYPES = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".rtf": "application/rtf",
    ".pdf": "application/pdf",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".html": "text/html",
    ".htm": "text/html",
    ".zip": "application/zip",
    ".rar": "application/vnd.rar",
    ".7z": "application/x-7z-compressed",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

_OCR_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


def _guess_media_type(path: Path) -> str | None:
    return _MEDIA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
