from pathlib import Path

from openpyxl import Workbook

from tender_parser.spreadsheet import extract_spreadsheet


def test_extracts_values_formulas_coordinates_and_markdown(tmp_path: Path) -> None:
    path = tmp_path / "price.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Расчёт НМЦД"
    sheet["A1"] = "Цена"
    sheet["A2"] = 100
    sheet["B2"] = "=A2*2"
    sheet.merge_cells("A3:B3")
    sheet["A3"] = "Итого"
    book.save(path)

    result = extract_spreadsheet(path)

    data = result.structured["sheets"][0]
    cells = {cell["coordinate"]: cell for cell in data["cells"]}
    assert data["name"] == "Расчёт НМЦД"
    assert data["merged_ranges"] == ["A3:B3"]
    assert cells["A2"]["value"] == 100
    assert cells["B2"]["formula"] == "=A2*2"
    assert "Расчёт НМЦД" in result.markdown
    assert result.markdown.count("Итого") == 1
