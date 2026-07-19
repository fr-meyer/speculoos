"""Strict schema parsing for task delivery policy."""

from __future__ import annotations

from typing import Any

INHERIT_MODE = "inherit_branch_policy"
STOP_AFTER_REVIEW_MODE = "stop_after_review"
DELIVERY_MODES = {INHERIT_MODE, STOP_AFTER_REVIEW_MODE}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def parse_delivery_policy(task: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    explicit = "delivery_policy" in task
    raw = task.get("delivery_policy")
    config = raw if isinstance(raw, dict) else {}
    if explicit and not isinstance(raw, dict):
        blockers.append("task delivery_policy must be a mapping")
    unknown = sorted(set(config) - {"mode", "reason"})
    if unknown:
        blockers.append(f"task delivery_policy has unsupported keys: {', '.join(unknown)}")
    mode = _text(config.get("mode")) or INHERIT_MODE
    reason_value = config.get("reason")
    reason = reason_value.strip() if isinstance(reason_value, str) else ""
    if mode not in DELIVERY_MODES:
        blockers.append(f"unsupported task delivery_policy.mode: {mode}")
    if mode == STOP_AFTER_REVIEW_MODE and not reason:
        blockers.append("delivery_policy.mode stop_after_review requires a non-empty reason string")
    return {
        "explicit": explicit,
        "mode": mode,
        "reason": reason,
        "blockers": blockers,
    }
