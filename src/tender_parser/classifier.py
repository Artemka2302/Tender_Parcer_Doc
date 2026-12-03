from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

_RULES: dict[str, tuple[str, ...]] = {
    "contract": (
        "договор",
        "контракт",
        "проект контракта",
        "проект договора",
        "государственный контракт",
        "contract",
    ),
    "technical_specification": (
        "техническое задание",
        "технические требования",
        "техническая спецификация",
        "описание объекта закупки",
        "техзадание",
        " тз ",
        "technical specification",
    ),
    "notice": ("извещение", "уведомление о закупке", "объявление о закупке", "notice"),
    "application_form": (
        "форма заявки",
        "заявка участника",
        "коммерческое предложение",
        "ценовое предложение",
        "commercial offer",
    ),
    "instruction": (
        "инструкция",
        "условия участия",
        "порядок подачи",
        "требования к участникам",
        "instruction",
    ),
    "price_calculation": (
        "обоснование цены",
        "обоснование нмцд",
        "расчет нмцк",
        "расчёт нмцк",
        "расчет нмцд",
        "расчёт нмцд",
        "нмцд",
        "начальная максимальная цена",
        "начальная цена договора",
        "расчет начальной цены договора",
        "расчёт начальной цены договора",
        "калькуляция",
        "смета",
        "price",
        "nmck",
    ),
}


def classify_document(filename: str, markdown: str) -> str:
    name = _normalize(Path(filename).stem)
    sample = _normalize(markdown[:30_000])
    heading_sample = _normalize(markdown[:1_000])
    scores: defaultdict[str, int] = defaultdict(int)

    for category, phrases in _RULES.items():
        for phrase in phrases:
            normalized = _normalize(phrase)
            if normalized in name:
                scores[category] += 5
            if normalized in heading_sample:
                scores[category] += 2
            occurrences = sample.count(normalized)
            scores[category] += min(occurrences, 3)

    if not scores:
        return "unknown"
    category, score = max(scores.items(), key=lambda item: item[1])
    return category if score >= 2 else "unknown"


def _normalize(value: str) -> str:
    value = value.lower().replace("ё", "е")
    return " " + re.sub(r"[^a-zа-я0-9]+", " ", value).strip() + " "
