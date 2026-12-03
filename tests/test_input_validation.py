from pathlib import Path

import pytest

from tender_parser.input_validation import InputValidationError, inspect_input


def test_detects_pdf_signature(tmp_path: Path) -> None:
    path = tmp_path / "document.pdf"
    path.write_bytes(b"%PDF-1.7\n%%EOF")

    inspection = inspect_input(path)

    assert inspection.detected_format == "pdf"
    assert inspection.media_type == "application/pdf"


def test_rejects_html_instead_of_pdf(tmp_path: Path) -> None:
    path = tmp_path / "document.pdf"
    path.write_text("<html><body>service page</body></html>", encoding="utf-8")

    with pytest.raises(InputValidationError) as captured:
        inspect_input(path)

    assert captured.value.code == "downloaded_content_is_html"
    assert captured.value.inspection.detected_format == "html"


def test_rejects_antibot_html(tmp_path: Path) -> None:
    path = tmp_path / "document.html"
    path.write_text(
        '<html><meta name="robots" content="noindex, noarchive">'
        '<img src="data:image/gif;base64,AAAA">'
        "<script>document.cookie='__jhash_=1'; window.location.href='/'</script></html>",
        encoding="utf-8",
    )

    with pytest.raises(InputValidationError) as captured:
        inspect_input(path)

    assert captured.value.code == "downloaded_content_is_protection_page"


def test_rejects_wrong_binary_signature(tmp_path: Path) -> None:
    path = tmp_path / "document.pdf"
    path.write_bytes(b"\x89PNG\r\n\x1a\nrest")

    with pytest.raises(InputValidationError) as captured:
        inspect_input(path)

    assert captured.value.code == "content_type_mismatch"
