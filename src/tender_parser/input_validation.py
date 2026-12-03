from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FileInspection:
    detected_format: str
    media_type: str | None
    is_protection_page: bool = False


class InputValidationError(RuntimeError):
    def __init__(self, code: str, message: str, inspection: FileInspection):
        super().__init__(message)
        self.code = code
        self.inspection = inspection


_HTML_SUFFIXES = {".html", ".htm"}
_EXPECTED_FORMATS: dict[str, set[str]] = {
    ".pdf": {"pdf"},
    ".doc": {"ole", "rtf"},
    ".docx": {"docx"},
    ".xls": {"ole"},
    ".xlsx": {"xlsx"},
    ".xlsm": {"xlsx"},
    ".zip": {"zip"},
    ".rar": {"rar"},
    ".7z": {"7z"},
    ".png": {"png"},
    ".jpg": {"jpeg"},
    ".jpeg": {"jpeg"},
    ".tif": {"tiff"},
    ".tiff": {"tiff"},
    ".bmp": {"bmp"},
    ".webp": {"webp"},
    ".rtf": {"rtf"},
    ".html": {"html"},
    ".htm": {"html"},
}

_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "html": "text/html",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ole": "application/x-ole-storage",
    "rtf": "application/rtf",
    "zip": "application/zip",
    "rar": "application/vnd.rar",
    "7z": "application/x-7z-compressed",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
    "webp": "image/webp",
    "text": "text/plain",
}

_PROTECTION_MARKERS = (
    b"__jhash_",
    b"__jua_",
    b"captcha",
    b"access denied",
    b"cloudflare",
    b"enable javascript and cookies",
    "доступ ограничен".encode(),
    "проверка безопасности".encode(),
)


def inspect_input(path: Path) -> FileInspection:
    head = _read_head(path)
    if not head:
        inspection = FileInspection("empty", None)
        raise InputValidationError("empty_input_file", "input file is empty", inspection)

    detected_format = detect_file_format(path, head)
    lowered = head.lower()
    protection = detected_format == "html" and _is_protection_page(lowered)
    inspection = FileInspection(
        detected_format=detected_format,
        media_type=_MEDIA_TYPES.get(detected_format),
        is_protection_page=protection,
    )
    suffix = path.suffix.lower()

    if detected_format == "html" and suffix not in _HTML_SUFFIXES:
        expected = suffix.removeprefix(".") or "document"
        raise InputValidationError(
            "downloaded_content_is_html",
            f"source returned HTML instead of {expected.upper()}",
            inspection,
        )
    if protection:
        raise InputValidationError(
            "downloaded_content_is_protection_page",
            "downloaded HTML is a protection or anti-bot page, not a tender document",
            inspection,
        )

    expected = _EXPECTED_FORMATS.get(suffix)
    if expected and detected_format not in expected:
        raise InputValidationError(
            "content_type_mismatch",
            f"file extension {suffix} does not match detected format {detected_format}",
            inspection,
        )
    return inspection


def detect_file_format(path: Path, head: bytes | None = None) -> str:
    data = head if head is not None else _read_head(path)
    stripped = data.lstrip(b"\xef\xbb\xbf\x00\t\r\n ").lower()

    if b"%pdf-" in data[:1024].lower():
        return "pdf"
    if _looks_like_html(stripped):
        return "html"
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole"
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return _inspect_zip(path)
    if data.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if data.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if data.startswith(b"BM"):
        return "bmp"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if stripped.startswith(b"{\\rtf"):
        return "rtf"
    if _looks_like_text(data):
        return "text"
    return "unknown"


def _inspect_zip(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            names = {name.lower() for name in archive.namelist()}
    except (OSError, zipfile.BadZipFile):
        return "zip"
    if any(name.startswith("word/") for name in names):
        return "docx"
    if any(name.startswith("xl/") for name in names):
        return "xlsx"
    return "zip"


def _looks_like_html(data: bytes) -> bool:
    sample = data[:8192]
    return any(
        marker in sample for marker in (b"<!doctype html", b"<html", b"<head", b"<body", b"<meta ")
    )


def _is_protection_page(data: bytes) -> bool:
    marker_hits = sum(marker in data for marker in _PROTECTION_MARKERS)
    redirect_script = b"navigator.useragent" in data and b"window.location.href" in data
    image_only_loader = b"noindex, noarchive" in data and b"data:image/gif;base64" in data
    return marker_hits > 0 or redirect_script or image_only_loader


def _looks_like_text(data: bytes) -> bool:
    if b"\x00" in data[:4096]:
        return False
    for encoding in ("utf-8", "cp1251"):
        try:
            data[:8192].decode(encoding)
        except UnicodeDecodeError:
            continue
        return True
    return False


def _read_head(path: Path) -> bytes:
    with path.open("rb") as source:
        return source.read(64 * 1024)
