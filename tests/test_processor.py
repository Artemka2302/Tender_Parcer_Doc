from pathlib import Path

from openpyxl import Workbook

from tender_parser.config import Settings
from tender_parser.docling_adapter import ParsedDocument, ParsedTable
from tender_parser.models import DocumentState, OcrMode
from tender_parser.processor import PackageProcessor
from tender_parser.storage import LocalStorage, sanitize_unicode


class FakeParser:
    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        return ParsedDocument(
            markdown="# Проект контракта\n\nУсловия поставки.",
            structured={"name": path.name, "texts": ["Условия поставки"]},
            tables=[ParsedTable(index=1, rows=1, columns=2, csv_content="a,b\n1,2\n")],
            parser="fake",
        )


def test_processor_writes_canonical_artifacts(tmp_path: Path) -> None:
    source = tmp_path / "Проект контракта.txt"
    source.write_text("Условия поставки", encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=FakeParser(),  # type: ignore[arg-type]
    )

    result = processor.process("a" * 32, [source], output)

    assert result.summary.completed == 1
    assert result.documents[0].state == DocumentState.COMPLETED
    assert result.documents[0].category == "contract"
    assert (output / "package.md").is_file()
    assert (output / result.documents[0].markdown_path).is_file()  # type: ignore[arg-type]
    assert (output / result.documents[0].tables[0].csv_path).is_file()
    assert result.documents[0].tables[0].likely_fragment


def test_processor_repairs_surrogateescaped_archive_name(tmp_path: Path) -> None:
    source = tmp_path / "document.txt"
    source.write_text("Условия поставки", encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=FakeParser(),  # type: ignore[arg-type]
    )

    result = processor.process(
        "a" * 32,
        [source],
        output,
        logical_names=["Документация.ZIP/\udc88\udce5\udce5.docx"],
    )

    assert result.summary.completed == 1
    assert not any("\ud800" <= char <= "\udfff" for char in result.documents[0].source_path)
    assert (output / "package.md").read_text(encoding="utf-8")
    LocalStorage.atomic_json(
        output / "result.json",
        result.model_dump(mode="json"),
    )


def test_sanitize_unicode_keeps_valid_text_unchanged() -> None:
    assert sanitize_unicode("Документация/Техзадание.docx") == "Документация/Техзадание.docx"


def test_processor_skips_office_lock_files(tmp_path: Path) -> None:
    source = tmp_path / "~$contract.docx"
    source.write_bytes(b"not a real office document")
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=UnexpectedParser(),  # type: ignore[arg-type]
    )

    result = processor.process("a" * 32, [source], output)

    assert result.summary.total == 0
    assert result.summary.failed == 0
    assert result.warnings == ["skipped_system_file:~$contract.docx"]


class EmptyParser:
    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        return ParsedDocument(markdown="<!-- image -->", structured={}, tables=[], parser="fake")


class UnexpectedParser:
    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        raise AssertionError("parser must not be called")


class FakeHandwritingParser:
    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        return ParsedDocument(
            markdown="# Рукописный текст\n\nПоставка выполнена",
            structured={"pages": [{"lines": [{"text": "Поставка выполнена"}]}]},
            tables=[],
            parser="trocr-handwriting",
            ocr_metadata={
                "mode": "handwritten",
                "engine": "trocr",
                "mean_confidence": 0.8,
                "needs_review": False,
            },
        )


class LowQualityPrintedParser:
    def parse(self, path: Path, work_dir: Path) -> ParsedDocument:
        return ParsedDocument(
            markdown="x",
            structured={},
            tables=[],
            parser="docling:tesseract",
            ocr_metadata={
                "mode": "printed",
                "engine": "tesseract",
                "quality_score": 0.1,
            },
        )


def test_processor_rejects_html_disguised_as_pdf(tmp_path: Path) -> None:
    source = tmp_path / "document.pdf"
    source.write_text("<html><body>Access denied</body></html>", encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=UnexpectedParser(),  # type: ignore[arg-type]
    )

    result = processor.process("a" * 32, [source], output)

    assert result.summary.failed == 1
    assert result.documents[0].state == DocumentState.FAILED
    assert result.documents[0].detected_format == "html"
    assert result.documents[0].media_type == "text/html"
    assert result.documents[0].error_code == "downloaded_content_is_html"
    package = (output / "package.md").read_text(encoding="utf-8")
    assert "downloaded_content_is_html" in package


def test_processor_rejects_empty_extraction(tmp_path: Path) -> None:
    source = tmp_path / "empty.txt"
    source.write_text("source", encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=EmptyParser(),  # type: ignore[arg-type]
    )

    result = processor.process("a" * 32, [source], output)

    assert result.summary.failed == 1
    assert result.documents[0].error_code == "empty_extraction_result"
    assert result.documents[0].quality["meaningful_characters"] == 0


def test_processor_writes_normalized_spreadsheet_artifact(tmp_path: Path) -> None:
    source = tmp_path / "НМЦД.xlsx"
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "Расчёт начальной цены договора"
    sheet["A2"] = 100
    sheet["B2"] = "=A2*2"
    book.save(source)
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=FakeParser(),  # type: ignore[arg-type]
    )

    result = processor.process("a" * 32, [source], output)

    document = result.documents[0]
    assert document.state == DocumentState.COMPLETED
    assert document.category == "price_calculation"
    assert document.spreadsheet_path is not None
    assert (output / document.spreadsheet_path).is_file()
    markdown = (output / document.markdown_path).read_text(encoding="utf-8")  # type: ignore[arg-type]
    assert "Расчёт начальной цены договора" in markdown


def test_processor_routes_image_to_handwriting_parser(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "note.jpg"
    Image.new("RGB", (100, 60), "white").save(source)
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=UnexpectedParser(),  # type: ignore[arg-type]
        handwriting_parser=FakeHandwritingParser(),  # type: ignore[arg-type]
    )

    result = processor.process(
        "a" * 32,
        [source],
        output,
        ocr_mode=OcrMode.HANDWRITTEN,
    )

    document = result.documents[0]
    assert document.state == DocumentState.COMPLETED
    assert document.parser == "trocr-handwriting"
    assert document.ocr["mode"] == "handwritten"
    assert result.metadata["ocr_mode"] == OcrMode.HANDWRITTEN


def test_auto_mode_selects_handwriting_when_printed_ocr_is_weak(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "note.jpg"
    Image.new("RGB", (100, 60), "white").save(source)
    output = tmp_path / "output"
    output.mkdir()
    processor = PackageProcessor(
        Settings(data_dir=tmp_path, queue_mode="inline"),
        parser=LowQualityPrintedParser(),  # type: ignore[arg-type]
        handwriting_parser=FakeHandwritingParser(),  # type: ignore[arg-type]
    )

    result = processor.process("a" * 32, [source], output, ocr_mode=OcrMode.AUTO)

    document = result.documents[0]
    assert document.state == DocumentState.COMPLETED
    assert document.parser == "trocr-handwriting"
    assert document.ocr["auto_decision"] == "handwritten"
    assert document.ocr["printed_candidate"]["quality_score"] == 0.1
    assert "handwriting_auto_selected" in document.warnings
