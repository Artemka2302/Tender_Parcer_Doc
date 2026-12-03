from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TENDER_",
        env_file=".env",
        extra="ignore",
    )

    service_name: str = "Tender Document Parser"
    data_dir: Path = Path("./data")
    redis_url: str = "redis://localhost:6379/0"
    queue_name: str = "tender-parser"
    queue_mode: str = "rq"

    max_upload_bytes: int = 500 * 1024 * 1024
    max_files_per_request: int = 100
    max_archive_depth: int = 3
    max_archive_files: int = 500
    max_archive_unpacked_bytes: int = 1024 * 1024 * 1024
    processing_timeout_seconds: int = 30 * 60

    ocr_languages: str = "ru,en"
    ocr_engine: str = "tesseract"
    ocr_fallback_engine: str = "rapidocr"
    ocr_scale: float = 4.2
    image_ocr_scale: float = 1.0
    ocr_psm: int = 3
    ocr_fallback_min_score: float = 0.52
    image_preprocess: bool = True
    image_min_short_side: int = 1800
    image_max_long_side: int = 6000
    image_max_upscale: float = 4.0
    pdf_preprocess: bool = True
    handwriting_model: str = "cyrillic-trocr/trocr-handwritten-cyrillic"
    handwriting_max_pages: int = 50
    handwriting_max_lines_per_page: int = 120
    handwriting_num_beams: int = 4
    handwriting_auto_enabled: bool = True
    handwriting_auto_printed_score_threshold: float = 0.58
    handwriting_auto_min_confidence: float = 0.55
    handwriting_auto_min_quality_gain: float = 0.08

    @field_validator("queue_mode")
    @classmethod
    def validate_queue_mode(cls, value: str) -> str:
        value = value.lower().strip()
        if value not in {"rq", "inline"}:
            raise ValueError("queue_mode must be 'rq' or 'inline'")
        return value

    @field_validator("ocr_languages")
    @classmethod
    def validate_languages(cls, value: str) -> str:
        languages = [item.strip() for item in value.split(",") if item.strip()]
        if not languages:
            raise ValueError("at least one OCR language is required")
        return ",".join(languages)

    @field_validator("ocr_engine", "ocr_fallback_engine")
    @classmethod
    def validate_ocr_engine(cls, value: str) -> str:
        value = value.lower().strip()
        if value not in {"tesseract", "rapidocr", "none"}:
            raise ValueError("OCR engine must be 'tesseract', 'rapidocr', or 'none'")
        return value

    @field_validator("ocr_scale", "image_ocr_scale")
    @classmethod
    def validate_ocr_scale(cls, value: float) -> float:
        if not 1.0 <= value <= 8.0:
            raise ValueError("ocr_scale must be between 1.0 and 8.0")
        return value

    @field_validator("ocr_psm")
    @classmethod
    def validate_ocr_psm(cls, value: int) -> int:
        if not 0 <= value <= 13:
            raise ValueError("ocr_psm must be between 0 and 13")
        return value

    @field_validator(
        "ocr_fallback_min_score",
        "handwriting_auto_printed_score_threshold",
        "handwriting_auto_min_confidence",
        "handwriting_auto_min_quality_gain",
    )
    @classmethod
    def validate_fallback_score(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("ocr_fallback_min_score must be between 0 and 1")
        return value

    @property
    def ocr_language_list(self) -> list[str]:
        return self.ocr_languages.split(",")


@lru_cache
def get_settings() -> Settings:
    return Settings()
