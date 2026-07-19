"""Task-delivery prose checks kept separate from structured policy."""

from __future__ import annotations

import re
from typing import Any, Iterable

AUTO_MERGE_TERM = r"(?:auto(?:matic(?:ally)?)?[-\s]*)?merge"
AMBIGUOUS_DELIVERY_RE = re.compile(
    r"\b(?:stop|stops|stopped|stopping)\s+before\s+(?:the\s+)?(?:merge|merging)\b|"
    rf"\b(?:do\s+not|don['’]?t|hold|pause|skip|block|disable)\s+(?:the\s+)?"
    rf"{AUTO_MERGE_TERM}\b|"
    rf"\b{AUTO_MERGE_TERM}(?:\s+execution|\s+and\s+(?:branch\s+)?cleanup)?\s+"
    r"(?:(?:remain|remains|is|are|must\s+remain)\s+)?"
    r"(?:disabled|excluded|paused|blocked)\b|"
    rf"\breview[-\s]*only\b[^\n.!?;]{{0,40}}\bno\s+{AUTO_MERGE_TERM}\b|"
    r"\bno\s+(?:auto(?:matic(?:ally)?)?[-\s]*merge|integration\s+merge)\b|"
    r"\bstop_before_(?:dev|integration)_merge\b",
    re.IGNORECASE,
)
REVIEW_ONLY_NO_MERGE_RE = re.compile(
    rf"\breview[-\s]*only\b[\s\S]{{0,40}}\bno\s+{AUTO_MERGE_TERM}\b",
    re.IGNORECASE,
)
STABLE_TARGET_AFTER_RE = re.compile(
    r"^\s+(?:(?:dev|integration)\s+)?(?:into|to|→)\s+"
    r"(?:main|master|stable|production)\b",
    re.IGNORECASE,
)
DELIVERY_TEXT_FIELDS = (
    "summary",
    "scope",
    "acceptance",
    "non_goals",
    "branch_plan",
    "publish_authority",
)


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
    for match in REVIEW_ONLY_NO_MERGE_RE.finditer(corpus):
        if STABLE_TARGET_AFTER_RE.search(corpus[match.end() :]):
            continue
        hits.add(match.group(0))
    for segment in re.split(r"[\n.!?;]+", corpus):
        for match in AMBIGUOUS_DELIVERY_RE.finditer(segment):
            if STABLE_TARGET_AFTER_RE.search(segment[match.end() :]):
                continue
            hits.add(match.group(0))
    return sorted(hits)
