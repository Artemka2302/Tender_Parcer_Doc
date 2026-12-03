from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import Settings
from .image_processing import ImagePreprocessUnavailable, enhance_image

logger = logging.getLogger(__name__)


class ParserUnavailable(RuntimeError):
    pass


class UnsupportedFormat(RuntimeError):
    pass


@dataclass
class ParsedTable:
    index: int
    rows: int
    columns: int
    csv_content: str


@dataclass
class ParsedDocument:
    markdown: str
    structured: dict[str, Any]
    tables: list[ParsedTable]
    parser: str = "docling"
    ocr_metadata: dict[str, Any] | None = None
    warnings: list[str] | None = None


SUPPORTED_SUFFIXES = {
    ".pdf",
    ".doc",
    ".docx",
    ".rtf",
    ".odt",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".ods",
    ".html",
    ".htm",
    ".mhtml",
    ".mht",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".bmp",
    ".webp",
    ".txt",
    ".md",
    ".csv",
}


def supports(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_SUFFIXES


class DoclingParser:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._converters: dict[str, Any] = {}

    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        if not supports(path):
            raise UnsupportedFormat(f"unsupported extension: {path.suffix or '<none>'}")
        if path.suffix.lower() not in IMAGE_SUFFIXES | {".pdf"}:
            parsed = self._convert(path, self.settings.ocr_engine)
            parsed.parser = "docling"
            parsed.ocr_metadata = {"mode": "not_applicable"}
            parsed.warnings = []
            return parsed
        source, preprocess_metadata, warnings = self._preprocess(path, work_dir)
        primary_engine = self.settings.ocr_engine
        active_scale = (
            self.settings.image_ocr_scale
            if path.suffix.lower() in IMAGE_SUFFIXES
            else self.settings.ocr_scale
        )
        primary = self._convert(source, primary_engine)
        primary_score = score_text_quality(primary.markdown)
        selected_source = source
        compare_original = (
            source != path
            and path.suffix.lower() in IMAGE_SUFFIXES
            and (
                bool(warnings)
                or bool(preprocess_metadata.get("perspective_corrected"))
                or abs(float(preprocess_metadata.get("deskew_angle", 0.0))) >= 0.2
            )
        )
        if compare_original:
            try:
                original = self._convert(path, primary_engine)
                original_score = score_text_quality(original.markdown)
                preprocess_metadata["enhanced_score"] = round(primary_score, 4)
                preprocess_metadata["original_score"] = round(original_score, 4)
                if original_score > primary_score + 0.03:
                    primary = original
                    primary_score = original_score
                    selected_source = path
                    preprocess_metadata["selected_variant"] = "original"
                    warnings.append("original_image_selected_after_comparison")
                else:
                    preprocess_metadata["selected_variant"] = "enhanced"
            except Exception as error:
                warnings.append(f"original_image_comparison_failed:{type(error).__name__}")
        primary.ocr_metadata = {
            "mode": "printed",
            "engine": primary_engine,
            "scale": active_scale,
            "quality_score": round(primary_score, 4),
            "needs_review": primary_score < 0.65,
            "fallback_used": False,
            "preprocess": preprocess_metadata,
        }
        primary.warnings = warnings

        fallback_engine = self.settings.ocr_fallback_engine
        should_retry = (
            fallback_engine != "none"
            and fallback_engine != primary_engine
            and primary_score < self.settings.ocr_fallback_min_score
            and path.suffix.lower() in IMAGE_SUFFIXES | {".pdf"}
        )
        if not should_retry:
            return primary
        try:
            fallback = self._convert(selected_source, fallback_engine)
        except Exception as error:
            primary.warnings = (primary.warnings or []) + [
                f"ocr_fallback_failed:{fallback_engine}:{type(error).__name__}"
            ]
            return primary
        fallback_score = score_text_quality(fallback.markdown)
        if fallback_score <= primary_score + 0.03:
            primary.ocr_metadata["fallback_score"] = round(fallback_score, 4)
            return primary
        fallback.ocr_metadata = {
            "mode": "printed",
            "engine": fallback_engine,
            "primary_engine": primary_engine,
            "scale": active_scale,
            "quality_score": round(fallback_score, 4),
            "needs_review": fallback_score < 0.65,
            "primary_score": round(primary_score, 4),
            "fallback_used": True,
            "preprocess": preprocess_metadata,
        }
        fallback.warnings = warnings + [f"ocr_fallback_selected:{fallback_engine}"]
        return fallback

    def _convert(self, source: Path, engine: str) -> ParsedDocument:
        converter = self._get_converter(engine)
        result = converter.convert(source, raises_on_error=True)
        try:
            document = result.document
            markdown = document.export_to_markdown()
            structured = document.export_to_dict()
            tables: list[ParsedTable] = []
            for index, table in enumerate(document.tables, start=1):
                frame = table.export_to_dataframe(doc=document)
                tables.append(
                    ParsedTable(
                        index=index,
                        rows=int(frame.shape[0]),
                        columns=int(frame.shape[1]),
                        csv_content=frame.to_csv(index=False),
                    )
                )
            json.dumps(structured, ensure_ascii=False)
            return ParsedDocument(
                markdown=markdown,
                structured=structured,
                tables=tables,
                parser=f"docling:{engine}",
            )
        finally:
            input_resource = getattr(result, "input", None)
            if input_resource is not None and hasattr(input_resource, "release"):
                input_resource.release()

    def _get_converter(self, engine: str) -> Any:
        if engine in self._converters:
            return self._converters[engine]
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import (
                PdfPipelineOptions,
                RapidOcrOptions,
                TesseractCliOcrOptions,
            )
            from docling.document_converter import (
                DocumentConverter,
                ImageFormatOption,
                PdfFormatOption,
            )
        except ImportError as error:
            raise ParserUnavailable(
                "Docling is not installed; install the project with the 'full' extra"
            ) from error

        def options(force_full_page: bool, scale: float) -> Any:
            common = {
                "scale": scale,
                "replace_broken_text_layer": True,
                "force_full_page_ocr": force_full_page,
            }
            if engine == "rapidocr":
                return RapidOcrOptions(
                    lang=[f"iso:{self.settings.ocr_language_list[0]}"],
                    **common,
                )
            return TesseractCliOcrOptions(
                lang=[f"iso:{language}" for language in self.settings.ocr_language_list],
                psm=self.settings.ocr_psm,
                **common,
            )

        pdf_pipeline = PdfPipelineOptions()
        pdf_pipeline.do_ocr = engine != "none"
        pdf_pipeline.do_table_structure = True
        if engine != "none":
            pdf_pipeline.ocr_options = options(False, self.settings.ocr_scale)
        image_pipeline = PdfPipelineOptions()
        image_pipeline.do_ocr = engine != "none"
        image_pipeline.do_table_structure = True
        if engine != "none":
            image_pipeline.ocr_options = options(True, self.settings.image_ocr_scale)
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_pipeline),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=image_pipeline),
            }
        )
        self._converters[engine] = converter
        return converter

    def _preprocess(self, source: Path, work_dir: Path) -> tuple[Path, dict[str, Any], list[str]]:
        suffix = source.suffix.lower()
        if suffix == ".pdf":
            return self._preprocess_pdf(source, work_dir)
        if suffix in IMAGE_SUFFIXES and self.settings.image_preprocess:
            try:
                enhanced = enhance_image(
                    source,
                    work_dir,
                    min_short_side=self.settings.image_min_short_side,
                    max_long_side=self.settings.image_max_long_side,
                    max_upscale=self.settings.image_max_upscale,
                )
                return enhanced.path, enhanced.metadata, enhanced.warnings
            except ImagePreprocessUnavailable:
                logger.warning("Image preprocessing is unavailable; using original image")
                return source, {"preprocessed": False}, ["image_preprocess_unavailable"]
            except Exception as error:
                logger.warning("Image preprocessing failed; using original image", exc_info=True)
                return (
                    source,
                    {"preprocessed": False},
                    [f"image_preprocess_failed:{type(error).__name__}"],
                )
        return source, {"preprocessed": False}, []

    def _preprocess_pdf(
        self, source: Path, work_dir: Path
    ) -> tuple[Path, dict[str, Any], list[str]]:
        if not self.settings.pdf_preprocess:
            return source, {"preprocessed": False}, []
        executable = shutil.which("ocrmypdf")
        if executable is None:
            logger.warning("PDF preprocessing requested, but OCRmyPDF is unavailable")
            return source, {"preprocessed": False}, ["pdf_preprocess_unavailable"]
        target = work_dir / f"prepared-{uuid4().hex}.pdf"
        command = [
            executable,
            "--mode",
            "skip",
            "--rotate-pages",
            "--deskew",
            "--clean",
            "--oversample",
            "300",
            "--optimize",
            "1",
            "--output-type",
            "pdf",
            "--language",
            "rus+eng",
            str(source),
            str(target),
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=self.settings.processing_timeout_seconds,
            check=False,
        )
        if completed.returncode == 0 and target.is_file():
            return (
                target,
                {
                    "preprocessed": True,
                    "tool": "ocrmypdf",
                    "rotate_pages": True,
                    "deskew": True,
                    "clean": True,
                    "oversample_dpi": 300,
                },
                [],
            )
        logger.warning("OCRmyPDF preprocessing failed; falling back to original PDF")
        return source, {"preprocessed": False}, ["pdf_preprocess_failed"]


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


def score_text_quality(markdown: str) -> float:
    visible = re.sub(r"<!--.*?-->", " ", markdown, flags=re.DOTALL)
    visible = re.sub(r"<[^>]+>|[`#*_>|~\[\](){}]", " ", visible)
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", visible)
    if not tokens:
        return 0.0
    characters = "".join(tokens)
    enough_text = min(1.0, len(characters) / 120)
    normal_tokens = sum(len(token) >= 2 for token in tokens) / len(tokens)
    letter_or_digit = sum(character.isalnum() for character in visible) / max(1, len(visible))
    replacement_penalty = min(0.4, visible.count("�") / max(1, len(visible)) * 5)
    score = 0.45 * enough_text + 0.35 * normal_tokens + 0.2 * min(1.0, letter_or_digit * 3)
    return max(0.0, min(1.0, score - replacement_penalty))
