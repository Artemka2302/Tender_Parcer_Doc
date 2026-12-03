from tender_parser.classifier import classify_document


def test_filename_has_high_weight() -> None:
    assert classify_document("Проект контракта.docx", "Общие положения") == "contract"


def test_body_detects_technical_specification() -> None:
    text = "# Техническое задание\nОписание объекта закупки и требования к поставке."
    assert classify_document("Приложение 1.docx", text) == "technical_specification"


def test_heading_alone_is_enough() -> None:
    assert classify_document("Приложение.docx", "# Проект контракта\n\nУсловия") == "contract"


def test_unknown_document() -> None:
    assert classify_document("Приложение.docx", "Текст без характерных признаков") == "unknown"


def test_nmcd_is_price_calculation() -> None:
    assert (
        classify_document("НМЦД строй материалы.xlsx", "Расчёт начальной цены договора")
        == "price_calculation"
    )
