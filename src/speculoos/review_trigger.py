"""Disabled legacy review trigger command."""

from __future__ import annotations

from argparse import Namespace
from typing import Any

from .reporting import emit_report


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def collect_review_trigger(args: Namespace) -> dict[str, Any]:
    reviewer = _safe_text(getattr(args, "reviewer", None)) or "legacy"

    facts: dict[str, str] = {
        "reviewer": reviewer,
        "method": _safe_text(getattr(args, "method", None)) or "dispatch",
        "dry_run": "true" if getattr(args, "dry_run", False) else "false",
        "confirm_trigger": "true" if getattr(args, "confirm_trigger", False) else "false",
        "trigger_execution": "disabled",
    }
    warnings: list[str] = []
    blockers = [
        "review-trigger is disabled for active reviewers; use request-review --reviewer mergeguez"
    ]
    checks = [
        _check(
            "legacy_review_trigger",
            "blocked",
            "Pullfrog and CodeRabbit trigger paths are disabled for active Speculoos review requests.",
        )
    ]

    return {
        "command": "review-trigger",
        "repo": _safe_text(getattr(args, "repo", ".")),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "trigger_result": {},
    }


def review_trigger_command(args: Namespace) -> int:
    report = collect_review_trigger(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"ok", "triggered"} else 1
