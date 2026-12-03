from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SpreadsheetExtraction:
    structured: dict[str, Any]
    markdown: str


def extract_spreadsheet(path: Path) -> SpreadsheetExtraction:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
    except ImportError as error:
        raise RuntimeError("openpyxl is not installed") from error

    formulas_book = load_workbook(path, data_only=False, read_only=False, keep_links=False)
    values_book = load_workbook(path, data_only=True, read_only=False, keep_links=False)
    sheets: list[dict[str, Any]] = []
    markdown_sections: list[str] = []
    try:
        for sheet_index, formulas_sheet in enumerate(formulas_book.worksheets, start=1):
            values_sheet = values_book[formulas_sheet.title]
            cells: list[dict[str, Any]] = []
            for row in formulas_sheet.iter_rows():
                for cell in row:
                    raw = cell.value
                    is_formula = cell.data_type == "f" or (
                        isinstance(raw, str) and raw.startswith("=")
                    )
                    cached = values_sheet[cell.coordinate].value if is_formula else raw
                    if raw is None and cached is None:
                        continue
                    cells.append(
                        {
                            "coordinate": cell.coordinate,
                            "row": cell.row,
                            "column": cell.column,
                            "value": _json_value(cached),
                            "formula": _json_value(raw) if is_formula else None,
                            "number_format": cell.number_format,
                        }
                    )

            merged_ranges = [str(item) for item in formulas_sheet.merged_cells.ranges]
            sheets.append(
                {
                    "name": formulas_sheet.title,
                    "index": sheet_index,
                    "merged_ranges": merged_ranges,
                    "cells": cells,
                }
            )
            markdown_sections.append(
                _sheet_markdown(formulas_sheet.title, cells, get_column_letter)
            )
    finally:
        formulas_book.close()
        values_book.close()

    return SpreadsheetExtraction(
        structured={"format": "tender-parser-spreadsheet-v1", "sheets": sheets},
        markdown="\n\n".join(section for section in markdown_sections if section).strip(),
    )


def _sheet_markdown(name: str, cells: list[dict[str, Any]], get_column_letter: Any) -> str:
    if not cells:
        return f"## Лист: {name}\n\n_Пустой лист_"
    min_column = min(cell["column"] for cell in cells)
    max_column = max(cell["column"] for cell in cells)
    min_row = min(cell["row"] for cell in cells)
    max_row = max(cell["row"] for cell in cells)
    by_coordinate = {(cell["row"], cell["column"]): cell for cell in cells}
    columns = list(range(min_column, max_column + 1))
    headers = ["Строка", *(get_column_letter(column) for column in columns)]
    lines = [f"## Лист: {name}", "", _markdown_row(headers)]
    lines.append(_markdown_row(["---"] * len(headers)))
    for row_number in range(min_row, max_row + 1):
        values: list[Any] = [row_number]
        for column in columns:
            cell = by_coordinate.get((row_number, column))
            if cell is None:
                values.append("")
                continue
            value = cell["value"]
            values.append(value if value is not None else cell["formula"] or "")
        lines.append(_markdown_row(values))
    return "\n".join(lines)


def _markdown_row(values: list[Any]) -> str:
    escaped = [str(value).replace("|", "\\|").replace("\n", "<br>") for value in values]
    return "| " + " | ".join(escaped) + " |"


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    return str(value)
