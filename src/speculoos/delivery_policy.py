"""Structured task delivery-policy resolution."""

from __future__ import annotations

from typing import Any

from .auto_merge_shared import auto_merge_config
from .delivery_policy_schema import INHERIT_MODE, STOP_AFTER_REVIEW_MODE, parse_delivery_policy
from .delivery_wording import ambiguous_delivery_phrases


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def collect_delivery_policy(
    *,
    task: dict[str, Any],
    branch_policy: dict[str, Any] | None,
    extra_text: str = "",
) -> dict[str, Any]:
    """Resolve structured task intent against one selected branch policy."""

    blockers: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, str]] = []
    parsed = parse_delivery_policy(task)
    explicit = parsed["explicit"]
    mode = parsed["mode"]
    blockers.extend(parsed["blockers"])
    checks.append(_check("task_delivery_policy_schema", "blocked" if blockers else "passed", mode))

    ambiguous = ambiguous_delivery_phrases(task, extra_text)
    policy_name = _text((branch_policy or {}).get("name")) or "none"
    auto, auto_blockers = auto_merge_config(branch_policy)
    blockers.extend(auto_blockers)
    auto_enabled = auto["enabled"]
    cleanup_enabled = auto["delete_branch_after_merge"]
    if branch_policy is None:
        warnings.append("no branch policy matched task base_branch and branch")
        if explicit:
            blockers.append("explicit task delivery_policy requires a matching valid branch policy")
        elif mode == INHERIT_MODE and ambiguous:
            blockers.append(
                "ambiguous inherited delivery wording requires a matching valid branch policy"
            )
        elif mode == INHERIT_MODE:
            blockers.append(
                "implicit task delivery_policy requires a matching valid branch policy"
            )
        boundary = "manual_policy_resolution"
    elif mode == STOP_AFTER_REVIEW_MODE:
        boundary = "exact_head_review"
    elif auto_enabled and cleanup_enabled:
        boundary = "integration_closeout"
    elif auto_enabled:
        boundary = "integration_merge"
    else:
        boundary = "manual_merge_gate"

    if mode == INHERIT_MODE and auto_enabled and ambiguous:
        blockers.append(
            "ambiguous stop-before-merge wording conflicts with enabled branch-policy auto-merge; "
            "say stop before stable promotion or use delivery_policy.mode stop_after_review with a reason"
        )
        checks.append(_check("task_delivery_policy_wording", "blocked", ", ".join(ambiguous)[:300]))
    else:
        checks.append(_check("task_delivery_policy_wording", "passed", "explicit or unambiguous"))

    continue_after_review = mode == INHERIT_MODE and auto_enabled and not blockers
    checks.append(
        _check(
            "task_delivery_policy_alignment",
            "blocked" if blockers else "passed",
            f"policy={policy_name} boundary={boundary}",
        )
    )
    return {
        "status": "blocked" if blockers else "ok",
        "facts": {
            "delivery_policy_mode": mode,
            "delivery_policy_explicit": "true" if explicit else "false",
            "delivery_branch_policy": policy_name,
            "delivery_effective_boundary": boundary,
            "delivery_continue_after_review": "true" if continue_after_review else "false",
        },
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }
