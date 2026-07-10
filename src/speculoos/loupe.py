"""No-write Loupe review-task draft commands."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import LOUPE_FINDING_CATEGORIES, LOUPE_FINDING_SEVERITIES, validate_artifact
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
            "run Loupe only after a later run-capable command lands",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }


def loupe_command(args: Namespace) -> int:
    command = getattr(args, "loupe_command", None)
    if command == "draft":
        report = collect_loupe_draft(args)
    else:
        report = {
            "command": "loupe",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["loupe needs a subcommand such as draft"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
