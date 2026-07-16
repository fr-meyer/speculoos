"""Read-only Épingles and Fil d'Ariane status commands."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

from .artifacts import (
    EPINGLE_STATUSES,
    FIL_ARIANE_ENTRY_KINDS,
    FIL_ARIANE_RUN_STATUSES,
    FIL_ARIANE_ENTRY_STATUSES,
    LOUPE_FINDING_CATEGORIES,
    LOUPE_FINDING_SEVERITIES,
    validate_artifact,
)
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _artifact_file(repo: Path, file_value: str, task: str, folder: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / ".speculoos" / folder / f"{task}.yaml"
    return None


def _relative_or_absolute(path: Path | None, repo: Path) -> str:
    if path is None:
        return "missing"
    return str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path)


def _load_artifact(args: Namespace, kind: str, folder: str, command_name: str) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task, folder)
    facts["artifact_file"] = _relative_or_absolute(path, repo)

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append(f"{command_name} needs --file or --task")
        checks.append(_check(f"{kind}_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing {kind} artifact file: {path}")
        checks.append(_check(f"{kind}_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read {kind} artifact file {path}: {exc}")
            checks.append(_check(f"{kind}_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid {kind} artifact YAML: {exc}")
            checks.append(_check(f"{kind}_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append(f"{kind} artifact YAML must contain a mapping")
                checks.append(_check(f"{kind}_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check(f"{kind}_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, kind)
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
    }


def _count_by(values: list[dict[str, Any]], key: str, buckets: set[str]) -> dict[str, int]:
    counts = {bucket: 0 for bucket in sorted(buckets)}
    for item in values:
        value = _text(item.get(key))
        if value in counts:
            counts[value] += 1
    return counts


def collect_epingles_status(args: Namespace) -> dict[str, Any]:
    loaded = _load_artifact(args, "epingles", "epingles", "epingles status")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]

    findings = _items(artifact.get("findings")) if isinstance(artifact, dict) else []
    status_counts = _count_by(findings, "status", EPINGLE_STATUSES)
    severity_counts = _count_by(findings, "severity", LOUPE_FINDING_SEVERITIES)
    category_counts = _count_by(findings, "category", LOUPE_FINDING_CATEGORIES)
    selected_for_reprise = sum(
        1
        for finding in findings
        if finding.get("selected_for_reprise") is True or _text(finding.get("status")) in {"selected", "selected-for-fix"}
    )

    facts["epingles_count"] = str(len(findings))
    facts["epingles_selected"] = str(selected_for_reprise)
    facts["epingles_resolved"] = str(status_counts.get("resolved", 0))
    facts["epingles_outdated"] = str(status_counts.get("outdated", 0))
    facts["epingles_still_failing"] = str(status_counts.get("still-failing", 0))
    for status, count in status_counts.items():
        facts[f"epingles.status.{status}"] = str(count)
    for severity, count in severity_counts.items():
        facts[f"epingles.severity.{severity}"] = str(count)
    for category, count in category_counts.items():
        facts[f"epingles.category.{category}"] = str(count)

    return {
        "command": "epingles status",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "status command read committed Épingles only")],
        "epingles_report": {
            "total_findings": len(findings),
            "selected_for_reprise": selected_for_reprise,
            "finding_counts_by_status": status_counts,
            "finding_counts_by_severity": severity_counts,
            "finding_counts_by_category": category_counts,
            "no_write": True,
        },
    }


def _is_private_ref(value: object) -> bool:
    text = _text(value)
    return text.startswith("openclaw-private://") and len(text) > len("openclaw-private://")


def collect_fil_ariane_status(args: Namespace) -> dict[str, Any]:
    loaded = _load_artifact(args, "fil_ariane", "fil-ariane", "fil-ariane status")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]

    trail = _items(artifact.get("trail")) if isinstance(artifact, dict) else []
    kind_counts = _count_by(trail, "kind", FIL_ARIANE_ENTRY_KINDS)
    status_counts = _count_by(trail, "status", FIL_ARIANE_ENTRY_STATUSES)
    private_refs = sum(1 for entry in trail if _text(entry.get("kind")) == "private_ref" or _is_private_ref(entry.get("ref")))
    run_entries = [entry for entry in trail if _text(entry.get("kind")) == "run"]
    run_status_counts = _count_by(run_entries, "run_status", FIL_ARIANE_RUN_STATUSES)

    facts["fil_ariane_entries"] = str(len(trail))
    facts["fil_ariane_private_refs"] = str(private_refs)
    facts["fil_ariane_run_entries"] = str(len(run_entries))
    for kind, count in kind_counts.items():
        facts[f"fil_ariane.kind.{kind}"] = str(count)
    for status, count in status_counts.items():
        facts[f"fil_ariane.status.{status}"] = str(count)
    for run_status, count in run_status_counts.items():
        facts[f"fil_ariane.run_status.{run_status}"] = str(count)

    return {
        "command": "fil-ariane status",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "status command read committed Fil d'Ariane only")],
        "fil_ariane_report": {
            "total_entries": len(trail),
            "private_refs": private_refs,
            "entry_counts_by_kind": kind_counts,
            "entry_counts_by_status": status_counts,
            "run_counts_by_status": run_status_counts,
            "no_write": True,
        },
    }


def epingles_command(args: Namespace) -> int:
    command = getattr(args, "epingles_command", None)
    if command == "status":
        report = collect_epingles_status(args)
    else:
        report = {
            "command": "epingles",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["epingles needs a subcommand such as status"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0


def fil_ariane_command(args: Namespace) -> int:
    command = getattr(args, "fil_ariane_command", None)
    if command == "status":
        report = collect_fil_ariane_status(args)
    elif command == "record-run":
        from .fil_ariane import collect_record_run

        report = collect_record_run(args)
    else:
        report = {
            "command": "fil-ariane",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["fil-ariane needs a subcommand such as status or record-run"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
