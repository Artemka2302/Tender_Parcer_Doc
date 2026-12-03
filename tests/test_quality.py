from tender_parser.docling_adapter import ParsedTable, score_text_quality
from tender_parser.quality import assess_extraction


def test_rejects_image_placeholder() -> None:
    result = assess_extraction("<!-- image -->", [])

    assert not result.accepted
    assert result.error_code == "empty_extraction_result"


def test_text_quality_distinguishes_text_from_noise() -> None:
    good = score_text_quality("Договор поставки товара на сумму 125 000 рублей")
    poor = score_text_quality("x 1 | !")

    assert good > poor
    assert good > 0.5


def test_accepts_meaningful_text() -> None:
    result = assess_extraction("Техническое задание на поставку оборудования", [])

    assert result.accepted
    assert result.words >= 5


def test_accepts_nonempty_table_without_text() -> None:
    table = ParsedTable(index=1, rows=2, columns=2, csv_content="a,b\n1,2\n")

    assert assess_extraction("", [table]).accepted


def test_rejects_protection_page_text() -> None:
    result = assess_extraction("Access denied. Checking your browser", [])

    assert not result.accepted
    assert result.error_code == "protection_page_detected"
