"""Task-delivery prose checks kept separate from structured policy."""

from __future__ import annotations

import re
from typing import Any, Iterable

AMBIGUOUS_DELIVERY_RE = re.compile(
    r"\b(?:stop|stops|stopped|stopping)\s+before\s+(?:the\s+)?(?:merge|merging)\b|"
    r"\bmerge(?:\s+execution|\s+and\s+(?:branch\s+)?cleanup)?\s+"
    r"(?:(?:remain|remains|is|are)\s+)?excluded\b",
    re.IGNORECASE,
)
STABLE_BOUNDARY_RE = re.compile(
    r"\b(?:main|master|stable|promotion|dev[-\s]*(?:to|→)[-\s]*main)\b",
    re.IGNORECASE,
)
DELIVERY_TEXT_FIELDS = ("summary", "scope", "acceptance", "non_goals", "branch_plan", "publish_authority")


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        if value.strip():
            yield value.strip()
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def ambiguous_delivery_phrases(task: dict[str, Any], extra_text: str = "") -> list[str]:
    corpus = "\n".join(
        [text for field in DELIVERY_TEXT_FIELDS for text in _strings(task.get(field))]
        + list(_strings(extra_text))
    )
    hits: set[str] = set()
    for segment in re.split(r"[\n.!?;]+", corpus):
        if STABLE_BOUNDARY_RE.search(segment):
            continue
        hits.update(match.group(0) for match in AMBIGUOUS_DELIVERY_RE.finditer(segment))
    return sorted(hits)
