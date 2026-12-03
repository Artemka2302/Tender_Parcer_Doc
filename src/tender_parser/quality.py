from __future__ import annotations

import re
from dataclasses import dataclass

from .docling_adapter import ParsedTable


@dataclass(frozen=True)
class QualityAssessment:
    accepted: bool
    meaningful_characters: int
    words: int
    nonempty_tables: int
    error_code: str | None = None
    error: str | None = None


_PROTECTION_PHRASES = (
    "access denied",
    "enable javascript and cookies",
    "checking your browser",
    "just a moment",
    "captcha",
    "доступ ограничен",
    "проверка безопасности",
    "подтвердите что вы не робот",
)


def assess_extraction(markdown: str, tables: list[ParsedTable]) -> QualityAssessment:
    normalized = markdown.lower().replace("ё", "е")
    nonempty_tables = sum(table.rows > 0 and table.columns > 0 for table in tables)

    if any(phrase in normalized for phrase in _PROTECTION_PHRASES):
        return QualityAssessment(
            accepted=False,
            meaningful_characters=0,
            words=0,
            nonempty_tables=nonempty_tables,
            error_code="protection_page_detected",
            error="extracted content is a protection or anti-bot page",
        )

    visible = re.sub(r"<!--.*?-->", " ", markdown, flags=re.DOTALL)
    visible = re.sub(r"!\[[^]]*]\([^)]*\)", " ", visible)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"[`#*_>|~\[\](){}-]+", " ", visible)
    words = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", visible)
    meaningful_characters = sum(character.isalnum() for character in visible)

    if meaningful_characters < 10 and len(words) < 2 and nonempty_tables == 0:
        return QualityAssessment(
            accepted=False,
            meaningful_characters=meaningful_characters,
            words=len(words),
            nonempty_tables=nonempty_tables,
            error_code="empty_extraction_result",
            error="parser produced no meaningful text or tables",
        )
    return QualityAssessment(
        accepted=True,
        meaningful_characters=meaningful_characters,
        words=len(words),
        nonempty_tables=nonempty_tables,
    )
