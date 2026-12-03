from __future__ import annotations

import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import Settings
from .docling_adapter import ParsedDocument, ParserUnavailable
from .image_processing import enhance_image


class HandwritingRecognitionError(RuntimeError):
    pass


@dataclass(frozen=True)
class LineRegion:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def bbox(self) -> list[int]:
        return [self.left, self.top, self.right, self.bottom]


class HandwritingParser:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._processor: Any | None = None
        self._model: Any | None = None
        self._torch: Any | None = None
        self._device = "cpu"

    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        page_paths = self._render_pages(path, work_dir)
        pages: list[dict[str, Any]] = []
        markdown: list[str] = ["# Рукописный текст", ""]
        warnings: list[str] = []
        confidences: list[float] = []
        for page_number, page_path in enumerate(page_paths, start=1):
            enhanced = enhance_image(
                page_path,
                work_dir,
                min_short_side=self.settings.image_min_short_side,
                max_long_side=self.settings.image_max_long_side,
                max_upscale=self.settings.image_max_upscale,
            )
            warnings.extend(enhanced.warnings)
            regions = segment_text_lines(
                enhanced.path,
                max_lines=self.settings.handwriting_max_lines_per_page,
            )
            if not regions:
                warnings.append(f"handwriting_lines_not_found:page_{page_number}")
                continue
            page_lines: list[dict[str, Any]] = []
            markdown.extend([f"## Страница {page_number}", ""])
            for line_number, region in enumerate(regions, start=1):
                text, confidence = self._recognize_line(enhanced.path, region)
                if not text.strip():
                    continue
                confidences.append(confidence)
                page_lines.append(
                    {
                        "line": line_number,
                        "bbox": region.bbox,
                        "text": text,
                        "confidence": round(confidence, 4),
                    }
                )
                markdown.append(text)
            markdown.append("")
            pages.append(
                {
                    "page": page_number,
                    "image_quality": enhanced.metadata,
                    "lines": page_lines,
                }
            )

        line_count = sum(len(page["lines"]) for page in pages)
        if line_count == 0:
            raise HandwritingRecognitionError("no handwritten text lines were recognized")
        mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
        if mean_confidence < 0.45:
            warnings.append("handwriting_recognition_has_low_confidence")
        structured = {
            "schema_name": "TenderHandwritingDocument",
            "version": "1.0",
            "source": path.name,
            "model": self.settings.handwriting_model,
            "pages": pages,
        }
        return ParsedDocument(
            markdown="\n".join(markdown).strip() + "\n",
            structured=structured,
            tables=[],
            parser="trocr-handwriting",
            ocr_metadata={
                "mode": "handwritten",
                "engine": "trocr",
                "model": self.settings.handwriting_model,
                "pages": len(page_paths),
                "recognized_lines": line_count,
                "mean_confidence": round(mean_confidence, 4),
                "needs_review": mean_confidence < 0.65,
            },
            warnings=sorted(set(warnings)),
        )

    def _render_pages(self, path: Path, work_dir: Path) -> list[Path]:
        if path.suffix.lower() != ".pdf":
            return [path]
        executable = shutil.which("pdftoppm")
        if executable is None:
            raise ParserUnavailable("handwritten PDF recognition requires pdftoppm")
        prefix = work_dir / f"handwriting-{uuid4().hex}"
        command = [
            executable,
            "-jpeg",
            "-r",
            "300",
            "-f",
            "1",
            "-l",
            str(self.settings.handwriting_max_pages),
            str(path),
            str(prefix),
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=self.settings.processing_timeout_seconds,
            check=False,
        )
        pages = sorted(work_dir.glob(f"{prefix.name}-*.jpg"))
        if completed.returncode != 0 or not pages:
            message = completed.stderr.strip() or "pdftoppm produced no pages"
            raise HandwritingRecognitionError(message)
        return pages

    def _load_model(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from transformers import TrOCRProcessor, VisionEncoderDecoderModel
        except ImportError as error:
            raise ParserUnavailable(
                "handwriting recognition requires transformers and torch"
            ) from error
        try:
            processor = TrOCRProcessor.from_pretrained(self.settings.handwriting_model)
            model = VisionEncoderDecoderModel.from_pretrained(self.settings.handwriting_model)
        except Exception as error:
            raise ParserUnavailable(
                f"could not load handwriting model {self.settings.handwriting_model}: {error}"
            ) from error
        if torch.cuda.is_available():
            self._device = "cuda"
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            self._device = "mps"
        model.to(self._device)
        model.eval()
        self._processor = processor
        self._model = model
        self._torch = torch

    def _recognize_line(self, image_path: Path, region: LineRegion) -> tuple[str, float]:
        self._load_model()
        from PIL import Image

        with Image.open(image_path) as page:
            line = page.convert("RGB").crop((region.left, region.top, region.right, region.bottom))
        pixel_values = self._processor(images=line, return_tensors="pt").pixel_values
        pixel_values = pixel_values.to(self._device)
        with self._torch.inference_mode():
            generated = self._model.generate(
                pixel_values,
                num_beams=self.settings.handwriting_num_beams,
                max_length=128,
                no_repeat_ngram_size=0,
                return_dict_in_generate=True,
                output_scores=True,
            )
        text = self._processor.batch_decode(
            generated.sequences,
            skip_special_tokens=True,
        )[0].strip()
        sequence_scores = getattr(generated, "sequences_scores", None)
        confidence = 0.5
        if sequence_scores is not None and len(sequence_scores):
            confidence = max(0.0, min(1.0, math.exp(float(sequence_scores[0].item()))))
        return text, confidence


def segment_text_lines(image_path: Path, *, max_lines: int) -> list[LineRegion]:
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise ParserUnavailable("line segmentation requires opencv-python-headless") from error
    gray = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise HandwritingRecognitionError(f"could not read image: {image_path}")
    binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    height, width = binary.shape[:2]
    horizontal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, width // 5), 1))
    ruled_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel)
    ink = cv2.subtract(binary, ruled_lines)
    active_threshold = max(3, int(width * 0.0025))
    active_rows = np.count_nonzero(ink, axis=1) >= active_threshold
    row_groups = _group_active_rows(active_rows, max_gap=max(3, height // 250))
    padding_y = max(4, height // 300)
    padding_x = max(8, width // 150)
    regions: list[LineRegion] = []
    for start, end in row_groups:
        top = max(0, start - padding_y)
        bottom = min(height, end + padding_y + 1)
        if bottom - top < 8:
            continue
        band = ink[top:bottom]
        active_columns = np.flatnonzero(np.count_nonzero(band, axis=0) > 0)
        if not len(active_columns):
            continue
        left = max(0, int(active_columns[0]) - padding_x)
        right = min(width, int(active_columns[-1]) + padding_x + 1)
        if right - left < 30:
            continue
        density = float(np.count_nonzero(band[:, left:right])) / max(
            1, (bottom - top) * (right - left)
        )
        if density > 0.65:
            continue
        regions.append(LineRegion(left=left, top=top, right=right, bottom=bottom))
        if len(regions) >= max_lines:
            break
    return regions


def _group_active_rows(active_rows: Any, *, max_gap: int) -> list[tuple[int, int]]:
    groups: list[tuple[int, int]] = []
    start: int | None = None
    last_active: int | None = None
    for index, active in enumerate(active_rows):
        if active:
            if start is None:
                start = index
            last_active = index
        elif start is not None and last_active is not None and index - last_active > max_gap:
            groups.append((start, last_active))
            start = None
            last_active = None
    if start is not None and last_active is not None:
        groups.append((start, last_active))
    return groups
