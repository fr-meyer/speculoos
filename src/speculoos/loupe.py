"""No-write Loupe review-task commands."""

from __future__ import annotations

from argparse import Namespace
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import (
    LOUPE_FINDING_CATEGORIES,
    LOUPE_FINDING_SEVERITIES,
    LOUPE_FINDING_STATUSES,
    validate_artifact,
)
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _safe_slug(value: str) -> str:
    slug = "".join(char.lower() if char.isalnum() else "-" for char in value.strip())
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")


def _default_artifact_id(task: str, objective: str) -> str:
    if task:
        return task
    objective_slug = _safe_slug(objective)[:64].strip("-")
    return objective_slug or "loupe-draft"


def _default_artifact_path(artifact_id: str) -> str:
    return f".speculoos/loupes/{artifact_id}.yaml"


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / _default_artifact_path(task)
    return None


def _validate_relative_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
        return
    path = PurePosixPath(value)
    if path.is_absolute() or value == ".." or value.startswith("../") or "/../" in value:
        blockers.append(f"{label} must stay inside the repository")


def _default_categories(values: list[str]) -> list[str]:
    return values or sorted(LOUPE_FINDING_CATEGORIES)


def _default_severities(values: list[str]) -> list[str]:
    return values or ["blocker", "high", "medium", "low", "info"]


def _read_loupe_artifact(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task)
    facts["artifact_file"] = str(path.relative_to(repo)) if path and path.is_relative_to(repo) else (str(path) if path else "missing")

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append("loupe run needs --file or --task")
        checks.append(_check("loupe_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Loupe artifact file: {path}")
        checks.append(_check("loupe_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Loupe artifact file {path}: {exc}")
            checks.append(_check("loupe_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Loupe artifact YAML: {exc}")
            checks.append(_check("loupe_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Loupe artifact YAML must contain a mapping")
                checks.append(_check("loupe_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("loupe_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "loupe")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        review_target = artifact.get("review_target") if isinstance(artifact.get("review_target"), dict) else {}
        facts["loupe_target_kind"] = _text(review_target.get("kind")) or "missing"
        facts["loupe_target_paths"] = str(len(review_target.get("paths", []))) if isinstance(review_target.get("paths"), list) else "missing"
        facts["loupe_findings"] = str(len(artifact.get("findings", []))) if isinstance(artifact.get("findings"), list) else "missing"

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
    }


def _ready_state(objective: str, target_kind: str, target_ref: str, paths: list[str]) -> dict[str, Any]:
    missing: list[str] = []
    if not objective:
        missing.append("objective")
    if not target_kind:
        missing.append("review_target.kind")
    if not target_ref and not paths:
        missing.append("review_target.ref_or_paths")
    if missing:
        return {"status": "blocked", "missing": missing}
    return {"status": "not_evaluated"}


def build_loupe_draft(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    objective = _text(getattr(args, "objective", None))
    task = _text(getattr(args, "task", None))
    artifact_id = _text(getattr(args, "artifact_id", None)) or _default_artifact_id(task, objective)
    artifact_path = _text(getattr(args, "artifact_path", None)) or _default_artifact_path(artifact_id)
    target_kind = _text(getattr(args, "target_kind", None))
    target_ref = _text(getattr(args, "target_ref", None))
    paths = _list(getattr(args, "paths", []))

    if not objective:
        blockers.append("loupe draft needs --objective")
    if not task:
        blockers.append("loupe draft needs --task")
    if not target_kind:
        blockers.append("loupe draft needs --target-kind")
    if not target_ref and not paths:
        blockers.append("loupe draft needs --target-ref or --path")
    _validate_relative_path(artifact_path, "artifact_path", blockers)
    for path in paths:
        _validate_relative_path(path, "review_target.paths", blockers)

    categories = _default_categories(_list(getattr(args, "categories", [])))
    severities = _default_severities(_list(getattr(args, "severities", [])))
    ready_state = _ready_state(objective, target_kind, target_ref, paths)
    artifact = {
        "schema_version": "0.1",
        "kind": "loupe",
        "id": artifact_id,
        "task_id": task or artifact_id,
        "status": "draft",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": _text(getattr(args, "conversation_owner", None)) or "openclaw",
            "agent_adapter": _text(getattr(args, "agent_adapter", None)) or "codex",
            "model_profile": _text(getattr(args, "model_profile", None)) or "boussole/review",
        },
        "objective": objective,
        "review_target": {
            "kind": target_kind,
            "ref": target_ref or None,
            "base_ref": _text(getattr(args, "base_ref", None)) or None,
            "head_ref": _text(getattr(args, "head_ref", None)) or None,
            "paths": paths,
            "evidence_refs": _list(getattr(args, "evidence_refs", [])),
        },
        "categories": categories,
        "severity_levels": severities,
        "findings": [],
        "selected_epingles": [],
        "fix_handoff": {
            "status": "not_selected",
            "target_lane": "reprise",
            "selected_findings": [],
            "notes": [],
        },
        "verification": _list(getattr(args, "validations", [])),
        "verification_state": {
            "status": "not_evaluated",
            "findings": [],
        },
        "artifacts_to_create": [artifact_path],
        "ready_state": ready_state,
    }
    return artifact


def _parse_finding_payload(raw: str, index: int, blockers: list[str]) -> dict[str, str]:
    payload: dict[str, str] = {}
    for part in raw.split(";"):
        text = part.strip()
        if not text:
            continue
        if "=" not in text:
            blockers.append(f"loupe finding {index} segment must use key=value: {text}")
            continue
        key, value = text.split("=", 1)
        normalized_key = key.strip().replace("-", "_")
        if not normalized_key:
            blockers.append(f"loupe finding {index} has an empty key")
            continue
        payload[normalized_key] = value.strip()
    if not payload:
        blockers.append(f"loupe finding {index} is empty")
    return payload


def _finding_id(payload: dict[str, str], category: str, summary: str, index: int) -> str:
    explicit = _safe_slug(_text(payload.get("id")))
    if explicit:
        return explicit
    summary_slug = _safe_slug(summary)[:40].strip("-")
    prefix = category if category else "finding"
    return _safe_slug(f"{prefix}-{summary_slug}") or f"finding-{index}"


def _finding_paths(payload: dict[str, str], index: int, blockers: list[str]) -> list[str]:
    paths: list[str] = []
    single_path = _text(payload.get("path"))
    if single_path:
        paths.append(single_path)
    paths_value = _text(payload.get("paths"))
    if paths_value:
        paths.extend(path.strip() for path in paths_value.split(",") if path.strip())
    for path in paths:
        _validate_relative_path(path, f"loupe finding {index} path", blockers)
    return paths


def _finding_from_input(
    raw: str,
    index: int,
    allowed_categories: set[str],
    allowed_severities: set[str],
    blockers: list[str],
) -> dict[str, Any]:
    payload = _parse_finding_payload(raw, index, blockers)
    category = _text(payload.get("category"))
    severity = _text(payload.get("severity")) or "medium"
    status = _text(payload.get("status")) or "open"
    summary = _text(payload.get("summary"))
    paths = _finding_paths(payload, index, blockers)

    if category not in LOUPE_FINDING_CATEGORIES:
        blockers.append(f"loupe finding {index} category must be one of {sorted(LOUPE_FINDING_CATEGORIES)}")
    elif category not in allowed_categories:
        blockers.append(f"loupe finding {index} category is not allowed by this artifact: {category}")
    if severity not in LOUPE_FINDING_SEVERITIES:
        blockers.append(f"loupe finding {index} severity must be one of {sorted(LOUPE_FINDING_SEVERITIES)}")
    elif severity not in allowed_severities:
        blockers.append(f"loupe finding {index} severity is not allowed by this artifact: {severity}")
    if status not in LOUPE_FINDING_STATUSES:
        blockers.append(f"loupe finding {index} status must be one of {sorted(LOUPE_FINDING_STATUSES)}")
    if not summary:
        blockers.append(f"loupe finding {index} summary must not be empty")

    finding: dict[str, Any] = {
        "id": _finding_id(payload, category, summary, index),
        "category": category,
        "severity": severity,
        "status": status,
        "summary": summary,
    }
    if paths:
        finding["affected_paths"] = paths
    evidence_ref = _text(payload.get("evidence_ref"))
    if evidence_ref:
        finding["evidence_ref"] = evidence_ref
    return finding


def _count_by(values: list[dict[str, Any]], key: str, buckets: set[str]) -> dict[str, int]:
    counts = {bucket: 0 for bucket in sorted(buckets)}
    for item in values:
        value = _text(item.get(key)) if isinstance(item, dict) else ""
        if value in counts:
            counts[value] += 1
    return counts


def _target_path_checks(
    artifact: dict[str, Any],
    repo: Path,
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
) -> None:
    target = artifact.get("review_target")
    if not isinstance(target, dict):
        return
    target_kind = _text(target.get("kind"))
    paths = target.get("paths")
    if not isinstance(paths, list):
        return
    for path_value in paths:
        path = _text(path_value)
        if not path:
            continue
        candidate = repo / path
        if candidate.exists():
            checks.append(_check("loupe_target_path_exists", "passed", path))
        elif target_kind == "paths":
            blockers.append(f"loupe run target path missing: {path}")
            checks.append(_check("loupe_target_path_exists", "blocked", path))
        else:
            warnings.append(f"loupe run target path not found in current worktree: {path}")
            checks.append(_check("loupe_target_path_exists", "warning", path))


def _run_loupe_artifact(
    artifact: dict[str, Any],
    args: Namespace,
    repo: Path,
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
) -> tuple[dict[str, Any], dict[str, Any], str]:
    proposed = deepcopy(artifact)
    findings = proposed.get("findings")
    if not isinstance(findings, list):
        findings = []
    else:
        findings = list(findings)

    categories = proposed.get("categories")
    allowed_categories = {str(value) for value in categories} if isinstance(categories, list) else set(LOUPE_FINDING_CATEGORIES)
    severities = proposed.get("severity_levels")
    allowed_severities = {str(value) for value in severities} if isinstance(severities, list) else set(LOUPE_FINDING_SEVERITIES)
    new_findings = [
        _finding_from_input(raw, index, allowed_categories, allowed_severities, blockers)
        for index, raw in enumerate(_list(getattr(args, "findings", [])), start=1)
    ]
    findings.extend(new_findings)

    finding_ids: set[str] = set()
    for finding in findings:
        finding_id = _text(finding.get("id")) if isinstance(finding, dict) else ""
        if not finding_id:
            continue
        if finding_id in finding_ids:
            blockers.append(f"loupe finding id duplicates {finding_id}")
        finding_ids.add(finding_id)

    proposed["findings"] = findings
    _target_path_checks(proposed, repo, blockers, warnings, checks)
    proposed["status"] = "blocked" if blockers else "reviewed"
    proposed["ready_state"] = {
        "status": "blocked" if blockers else "ready",
        "missing": ["valid_review_run"] if blockers else [],
    }

    validation = validate_artifact(proposed, "loupe")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    proposed["status"] = "blocked" if blockers else "reviewed"
    proposed["ready_state"] = {
        "status": "blocked" if blockers else "ready",
        "missing": ["valid_review_run"] if blockers else [],
    }

    category_counts = _count_by(findings, "category", LOUPE_FINDING_CATEGORIES)
    severity_counts = _count_by(findings, "severity", LOUPE_FINDING_SEVERITIES)
    selected_count = sum(1 for finding in findings if isinstance(finding, dict) and _text(finding.get("status")) == "selected")
    review_report = {
        "status": "blocked" if blockers else "reviewed",
        "target": proposed.get("review_target"),
        "new_findings": len(new_findings),
        "total_findings": len(findings),
        "finding_counts": category_counts,
        "severity_counts": severity_counts,
        "selected_findings": selected_count,
        "no_write": True,
        "next_actions": [
            "review artifact_yaml before committing any Loupe artifact changes",
            "select findings for Reprise only after a later loupe handoff command lands",
            "do not push fixes from Loupe review output",
        ],
    }
    return proposed, review_report, yaml.safe_dump(proposed, sort_keys=False)


def _selected_epingle(finding: dict[str, Any]) -> dict[str, Any]:
    epingle = {
        "finding_id": _text(finding.get("id")),
        "category": _text(finding.get("category")),
        "severity": _text(finding.get("severity")),
        "summary": _text(finding.get("summary")),
    }
    if isinstance(finding.get("affected_paths"), list):
        epingle["affected_paths"] = list(finding["affected_paths"])
    if finding.get("evidence_ref") is not None:
        epingle["evidence_ref"] = finding.get("evidence_ref")
    return epingle


def _build_loupe_handoff(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
) -> tuple[dict[str, Any], dict[str, Any], str]:
    proposed = deepcopy(artifact)
    selected_ids = _list(getattr(args, "selected_findings", []))
    notes = _list(getattr(args, "notes", []))
    target_lane = _text(getattr(args, "target_lane", None)) or "reprise"
    if not selected_ids:
        blockers.append("loupe handoff needs --select-finding")

    findings = proposed.get("findings")
    if not isinstance(findings, list):
        findings = []
    findings_by_id = {
        _text(finding.get("id")): finding
        for finding in findings
        if isinstance(finding, dict) and _text(finding.get("id"))
    }

    missing = [finding_id for finding_id in selected_ids if finding_id not in findings_by_id]
    for finding_id in missing:
        blockers.append(f"loupe handoff selected finding is missing: {finding_id}")
    if len(set(selected_ids)) != len(selected_ids):
        blockers.append("loupe handoff selected finding ids must be unique")

    selected_set = set(selected_ids)
    updated_findings: list[Any] = []
    selected_epingles: list[dict[str, Any]] = []
    for finding in findings:
        if not isinstance(finding, dict):
            updated_findings.append(finding)
            continue
        finding_copy = dict(finding)
        finding_id = _text(finding_copy.get("id"))
        if finding_id in selected_set:
            finding_copy["status"] = "selected"
            selected_epingles.append(_selected_epingle(finding_copy))
        updated_findings.append(finding_copy)

    proposed["findings"] = updated_findings
    proposed["selected_epingles"] = selected_epingles
    proposed["fix_handoff"] = {
        "status": "handoff_blocked" if blockers else "handoff_ready",
        "target_lane": target_lane,
        "selected_findings": selected_ids,
        "notes": notes,
    }
    proposed["status"] = "blocked" if blockers else "handoff_ready"
    proposed["ready_state"] = {
        "status": "blocked" if blockers else "ready",
        "missing": ["selected_findings"] if blockers else [],
    }

    validation = validate_artifact(proposed, "loupe")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    proposed["fix_handoff"]["status"] = "handoff_blocked" if blockers else "handoff_ready"
    proposed["status"] = "blocked" if blockers else "handoff_ready"
    proposed["ready_state"] = {
        "status": "blocked" if blockers else "ready",
        "missing": ["selected_findings"] if blockers else [],
    }

    handoff_report = {
        "status": "blocked" if blockers else "handoff_ready",
        "target_lane": target_lane,
        "selected_findings": selected_ids,
        "selected_count": len(selected_epingles),
        "no_write": True,
        "next_actions": [
            "review artifact_yaml before committing any Loupe artifact changes",
            "feed selected findings to Reprise only after explicit Reprise commands land",
            "do not apply fixes from Loupe handoff output",
        ],
    }
    if missing:
        handoff_report["missing_findings"] = missing
    return proposed, handoff_report, yaml.safe_dump(proposed, sort_keys=False)


def collect_loupe_draft(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact = build_loupe_draft(args, repo, blockers)
    validation = validate_artifact(artifact, "loupe")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    facts.update(validation["facts"])
    facts["artifact_path"] = artifact["artifacts_to_create"][0]
    facts["loupe_ready_state"] = str(artifact.get("ready_state", {}).get("status", "missing"))
    facts["loupe_target_kind"] = str(artifact.get("review_target", {}).get("kind", "missing"))
    facts["loupe_target_paths"] = str(len(artifact.get("review_target", {}).get("paths", [])))

    return {
        "command": "loupe draft",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "draft command emitted artifact only")],
        "planned_actions": [
            f"review proposed Loupe artifact for {artifact['id']}",
            f"commit {artifact['artifacts_to_create'][0]} only in a later explicit artifact-writing slice",
            "run loupe run against a committed artifact when ready to produce review evidence",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }


def collect_loupe_run(args: Namespace) -> dict[str, Any]:
    loaded = _read_loupe_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    proposed: dict[str, Any] | None = None
    artifact_yaml: str | None = None
    review_report: dict[str, Any] | None = None
    if artifact is not None:
        proposed, review_report, artifact_yaml = _run_loupe_artifact(artifact, args, repo, blockers, warnings, checks)
        if review_report is not None:
            facts["loupe_run_new_findings"] = str(review_report["new_findings"])
            facts["loupe_run_total_findings"] = str(review_report["total_findings"])
            for category, count in review_report["finding_counts"].items():
                facts[f"loupe_findings.category.{category}"] = str(count)
            for severity, count in review_report["severity_counts"].items():
                facts[f"loupe_findings.severity.{severity}"] = str(count)

    return {
        "command": "loupe run",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "run command emitted review report only")],
        "planned_actions": [
            "review proposed Loupe artifact_yaml",
            "commit Loupe artifacts only in a later explicit artifact-writing slice",
            "select findings only after a later loupe handoff command lands",
        ],
        "artifact": proposed,
        "artifact_yaml": artifact_yaml,
        "review_report": review_report,
    }


def collect_loupe_handoff(args: Namespace) -> dict[str, Any]:
    loaded = _read_loupe_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    proposed: dict[str, Any] | None = None
    artifact_yaml: str | None = None
    handoff_report: dict[str, Any] | None = None
    if artifact is not None:
        proposed, handoff_report, artifact_yaml = _build_loupe_handoff(artifact, args, blockers, warnings, checks)
        if handoff_report is not None:
            facts["loupe_handoff_selected"] = str(handoff_report["selected_count"])
            facts["loupe_handoff_target_lane"] = str(handoff_report["target_lane"])

    return {
        "command": "loupe handoff",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "handoff command emitted selected-finding report only")],
        "planned_actions": [
            "review proposed Loupe artifact_yaml",
            "commit Loupe artifacts only in a later explicit artifact-writing slice",
            "apply fixes only after explicit Reprise commands and approval gates land",
        ],
        "artifact": proposed,
        "artifact_yaml": artifact_yaml,
        "handoff_report": handoff_report,
    }


def loupe_command(args: Namespace) -> int:
    command = getattr(args, "loupe_command", None)
    if command == "draft":
        report = collect_loupe_draft(args)
    elif command == "run":
        report = collect_loupe_run(args)
    elif command == "handoff":
        report = collect_loupe_handoff(args)
    else:
        report = {
            "command": "loupe",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["loupe needs a subcommand such as draft, run, or handoff"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
