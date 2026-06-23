"""Review evidence normalization."""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status

REVIEW_EVIDENCE_FILE = ".speculoos/review-evidence.json"
READY_STATUSES = {"approved", "not_required", "passed", "skipped", "success"}
FAILED_STATUSES = {"blocked", "error", "failed", "failure"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _source_summary(key: str, source: dict[str, Any], required: bool) -> dict[str, Any]:
    return {
        "name": key,
        "kind": str(source.get("kind", key)),
        "required": required,
        "status": str(source.get("status", "missing")),
        "summary": str(source.get("summary", "")),
        "evidence_ref": str(source.get("evidence_ref", "")),
        "updated_at": str(source.get("updated_at", "")),
    }


def collect_review_evidence(
    repo: str | Path = ".",
    status_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    root = Path(repo)
    path = root / REVIEW_EVIDENCE_FILE
    facts: dict[str, str] = {"review_evidence_file": REVIEW_EVIDENCE_FILE}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    summaries: list[dict[str, Any]] = []

    if not path.exists():
        message = f"missing {REVIEW_EVIDENCE_FILE}"
        blockers.append(message)
        checks.append(_check("review_evidence_file", "blocked", message))
        facts.update(
            {
                "review_evidence_status": "blocked",
                "review_evidence_required_count": "0",
                "review_evidence_optional_count": "0",
            }
        )
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "sources": summaries,
        }

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        message = f"invalid {REVIEW_EVIDENCE_FILE}: {exc}"
        blockers.append(message)
        checks.append(_check("review_evidence_file", "blocked", message))
        data = {}

    if not isinstance(data, dict):
        message = f"{REVIEW_EVIDENCE_FILE} must contain an object"
        blockers.append(message)
        checks.append(_check("review_evidence_file", "blocked", message))
        data = {}
    elif not blockers:
        checks.append(_check("review_evidence_file", "passed", REVIEW_EVIDENCE_FILE))

    requirements = data.get("requirements", {})
    if not isinstance(requirements, dict):
        requirements = {}
        warnings.append("review evidence requirements should be an object")
    required_sources = _string_list(requirements.get("required_sources"))
    optional_sources = _string_list(requirements.get("optional_sources"))
    sources = data.get("sources", {})
    if not isinstance(sources, dict):
        sources = {}
        blockers.append("review evidence sources must be an object")

    required_set = set(required_sources)
    optional_set = set(optional_sources)
    source_names = list(dict.fromkeys(required_sources + optional_sources + sorted(sources.keys())))

    for name in source_names:
        source = sources.get(name)
        required = name in required_set
        if not isinstance(source, dict):
            detail = f"missing source {name}" if source is None else f"source {name} must be an object"
            if required:
                blockers.append(f"missing required review evidence source: {name}")
                checks.append(_check(f"review_evidence:{name}", "blocked", detail))
            else:
                warnings.append(f"optional review evidence source not recorded: {name}")
                checks.append(_check(f"review_evidence:{name}", "warning", detail))
            continue

        source_for_summary = dict(source)
        if status_overrides and name in status_overrides:
            source_for_summary["status"] = status_overrides[name]
        status = str(source_for_summary.get("status", "missing")).strip().lower()
        summary = _source_summary(name, source_for_summary, required)
        summaries.append(summary)
        if required and status not in READY_STATUSES:
            blockers.append(f"required review evidence source {name} is {status}")
            checks.append(_check(f"review_evidence:{name}", "blocked", summary["summary"] or status))
        elif status in FAILED_STATUSES:
            warnings.append(f"optional review evidence source {name} is {status}")
            checks.append(_check(f"review_evidence:{name}", "warning", summary["summary"] or status))
        elif required:
            checks.append(_check(f"review_evidence:{name}", "passed", summary["summary"] or status))
        else:
            checks.append(_check(f"review_evidence:{name}", "passed", summary["summary"] or status))

    if not required_sources:
        warnings.append("review evidence has no required_sources")
    facts.update(
        {
            "review_evidence_status": "blocked" if blockers else "ready",
            "review_evidence_required_count": str(len(required_sources)),
            "review_evidence_optional_count": str(len(optional_sources)),
            "review_evidence_source_count": str(len(summaries)),
        }
    )
    return {
        "status": "blocked" if blockers else "ready",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "sources": summaries,
    }


def review_evidence_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    evidence = collect_review_evidence(status["repo"])
    facts = dict(status["facts"])
    facts.update(evidence["facts"])
    report = {
        "command": "review-evidence",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if status["blockers"] or evidence["blockers"] else evidence["status"],
        "facts": facts,
        "warnings": list(status["warnings"]) + evidence["warnings"],
        "blockers": list(status["blockers"]) + evidence["blockers"],
        "checks": list(status["checks"]) + evidence["checks"],
        "sources": evidence["sources"],
    }
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
