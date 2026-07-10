"""No-write Croquis single-PR planning commands."""

from __future__ import annotations

from argparse import Namespace
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import validate_artifact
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
    return objective_slug or "croquis-draft"


def _default_artifact_path(artifact_id: str) -> str:
    return f".speculoos/croquis/{artifact_id}.yaml"


def _validate_relative_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
        return
    path = PurePosixPath(value)
    if path.is_absolute() or value == ".." or value.startswith("../") or "/../" in value:
        blockers.append(f"{label} must stay inside the repository")


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / _default_artifact_path(task)
    return None


def _read_croquis_artifact(args: Namespace) -> dict[str, Any]:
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
        blockers.append("croquis command needs --file or --task")
        checks.append(_check("croquis_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Croquis artifact file: {path}")
        checks.append(_check("croquis_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Croquis artifact file {path}: {exc}")
            checks.append(_check("croquis_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Croquis artifact YAML: {exc}")
            checks.append(_check("croquis_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Croquis artifact YAML must contain a mapping")
                checks.append(_check("croquis_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("croquis_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "croquis")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        ready_state = artifact.get("ready_state")
        if isinstance(ready_state, dict):
            facts["croquis_ready_state"] = _text(ready_state.get("status")) or "missing"
            missing = ready_state.get("missing")
            facts["croquis_missing"] = str(len(missing)) if isinstance(missing, list) else "0"
        facts["croquis_target_paths"] = str(len(artifact.get("target_paths", []))) if isinstance(artifact.get("target_paths"), list) else "missing"

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
    }


def _has_content(value: object) -> bool:
    if isinstance(value, list):
        return any(_text(item) for item in value)
    if isinstance(value, dict):
        return bool(value)
    return bool(_text(value))


CROQUIS_READY_FIELDS = (
    "objective",
    "target_paths",
    "allowed_paths",
    "acceptance_criteria",
    "implementation_steps",
    "validation",
)


def _readiness(artifact: dict[str, Any]) -> dict[str, Any]:
    missing = [field for field in CROQUIS_READY_FIELDS if not _has_content(artifact.get(field))]
    if missing:
        return {"status": "blocked", "missing": missing}
    return {"status": "ready"}


def _critique(artifact: dict[str, Any]) -> dict[str, Any]:
    weak_points: list[dict[str, Any]] = []
    readiness = _readiness(artifact)
    field_reasons = {
        "objective": "The single-PR objective is required before Croquis can guide implementation.",
        "target_paths": "Target paths bound which files or modules the PR intends to change.",
        "allowed_paths": "Allowed paths define the implementation write boundary.",
        "acceptance_criteria": "Acceptance criteria define when the single PR is complete.",
        "implementation_steps": "Implementation steps make the handoff executable.",
        "validation": "Validation commands define the verification contract.",
    }
    for field in readiness.get("missing", []):
        reason = field_reasons.get(str(field), f"{field} is required for readiness.")
        weak_points.append(
            {
                "id": _safe_slug(f"missing-{field}"),
                "field": field,
                "severity": "blocker",
                "reason": reason,
                "required_for_ready": True,
            }
        )

    if not _has_content(artifact.get("read_paths")):
        weak_points.append(
            {
                "id": "missing-read-paths",
                "field": "read_paths",
                "severity": "warning",
                "reason": "No read paths are recorded; implementers may miss relevant context.",
                "required_for_ready": False,
            }
        )

    if not _has_content(artifact.get("risk_notes")):
        weak_points.append(
            {
                "id": "missing-risk-notes",
                "field": "risk_notes",
                "severity": "warning",
                "reason": "No risk notes are recorded; implementation may miss expected failure modes.",
                "required_for_ready": False,
            }
        )

    return {
        "status": "clear" if not weak_points else "needs_revision",
        "weak_points": weak_points,
        "ready_state": readiness,
    }


def _extend_unique(target: list[Any], values: list[str]) -> None:
    existing = {_text(item) for item in target}
    for value in values:
        if value not in existing:
            target.append(value)
            existing.add(value)


def _revise_artifact(artifact: dict[str, Any], args: Namespace) -> dict[str, Any]:
    revised = deepcopy(artifact)
    for key, argument_name in (
        ("target_paths", "target_paths"),
        ("read_paths", "read_paths"),
        ("allowed_paths", "allowed_paths"),
        ("blocked_paths", "blocked_paths"),
        ("acceptance_criteria", "acceptance"),
        ("implementation_steps", "implementation_steps"),
        ("validation", "validations"),
        ("risk_notes", "risks"),
    ):
        current = revised.get(key)
        if not isinstance(current, list):
            current = []
            revised[key] = current
        _extend_unique(current, _list(getattr(args, argument_name, [])))

    objective = _text(getattr(args, "objective", None))
    if objective:
        revised["objective"] = objective

    revised["ready_state"] = _readiness(revised)
    revised["status"] = "ready" if revised["ready_state"]["status"] == "ready" else "draft"
    return revised


def build_croquis_draft(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    objective = _text(getattr(args, "objective", None))
    task = _text(getattr(args, "task", None))
    artifact_id = _text(getattr(args, "artifact_id", None)) or _default_artifact_id(task, objective)
    artifact_path = _text(getattr(args, "artifact_path", None)) or _default_artifact_path(artifact_id)
    target_paths = _list(getattr(args, "target_paths", []))
    read_paths = _list(getattr(args, "read_paths", []))
    acceptance = _list(getattr(args, "acceptance", []))
    steps = _list(getattr(args, "implementation_steps", []))
    validations = _list(getattr(args, "validations", []))

    if not objective:
        blockers.append("croquis draft needs --objective")
    if not task:
        blockers.append("croquis draft needs --task")
    _validate_relative_path(artifact_path, "artifact_path", blockers)

    missing: list[str] = []
    for field, values in (
        ("target_paths", target_paths),
        ("acceptance_criteria", acceptance),
        ("implementation_steps", steps),
        ("validation", validations),
    ):
        if not values:
            missing.append(field)

    artifact = {
        "schema_version": "0.1",
        "kind": "croquis",
        "id": artifact_id,
        "task_id": task or artifact_id,
        "status": "draft",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": _text(getattr(args, "conversation_owner", None)) or "openclaw",
            "agent_adapter": _text(getattr(args, "agent_adapter", None)) or "codex",
            "model_profile": _text(getattr(args, "model_profile", None)) or "boussole/implementation_handoff",
        },
        "objective": objective,
        "target_paths": target_paths,
        "read_paths": read_paths,
        "allowed_paths": _list(getattr(args, "allowed_paths", [])) or target_paths,
        "blocked_paths": _list(getattr(args, "blocked_paths", [])),
        "acceptance_criteria": acceptance,
        "implementation_steps": steps,
        "validation": validations,
        "risk_notes": _list(getattr(args, "risks", [])),
        "artifacts_to_create": [artifact_path],
        "ready_state": {
            "status": "blocked" if missing else "not_evaluated",
            "missing": missing,
        },
    }
    return artifact


def collect_croquis_draft(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact = build_croquis_draft(args, repo, blockers)
    validation = validate_artifact(artifact, "croquis")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    facts.update(validation["facts"])
    facts["artifact_path"] = artifact["artifacts_to_create"][0]
    facts["croquis_ready_state"] = str(artifact.get("ready_state", {}).get("status", "missing"))
    facts["croquis_target_paths"] = str(len(artifact.get("target_paths", [])))

    return {
        "command": "croquis draft",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "draft command emitted artifact only")],
        "planned_actions": [
            f"review proposed Croquis artifact for {artifact['id']}",
            f"commit {artifact['artifacts_to_create'][0]} only in a later explicit artifact-writing slice",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }


def collect_croquis_status(args: Namespace) -> dict[str, Any]:
    loaded = _read_croquis_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    task = loaded["task"]
    artifact = loaded["artifact"]

    return {
        "command": "croquis status",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": task or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "status command performed no writes")],
        "artifact": artifact,
    }


def collect_croquis_critique(args: Namespace) -> dict[str, Any]:
    loaded = _read_croquis_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    critique: dict[str, Any] | None = None
    if artifact is not None:
        critique = _critique(artifact)
        facts["croquis_weak_points"] = str(len(critique["weak_points"]))
        facts["pret_a_coder"] = critique["ready_state"]["status"]

    return {
        "command": "croquis critique",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "critique command performed no writes")],
        "planned_actions": [
            "apply missing fields with croquis revise",
            "run croquis ready before handing the artifact to an implementation lane",
        ],
        "artifact": artifact,
        "critique": critique,
    }


def collect_croquis_revise(args: Namespace) -> dict[str, Any]:
    loaded = _read_croquis_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    revised: dict[str, Any] | None = None
    artifact_yaml: str | None = None
    if artifact is not None and not blockers:
        revised = _revise_artifact(artifact, args)
        validation = validate_artifact(revised, "croquis")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update({f"revised_{key}": value for key, value in validation["facts"].items()})
        facts["croquis_revised_ready_state"] = revised["ready_state"]["status"]
        facts["croquis_revised_missing"] = str(len(revised["ready_state"].get("missing", [])))
        artifact_yaml = yaml.safe_dump(revised, sort_keys=False)

    return {
        "command": "croquis revise",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "revise command emitted artifact only")],
        "planned_actions": [
            "review revised artifact_yaml",
            "commit the revised Croquis artifact only in a later explicit artifact-writing slice",
        ],
        "artifact": revised,
        "artifact_yaml": artifact_yaml,
    }


def collect_croquis_ready(args: Namespace) -> dict[str, Any]:
    loaded = _read_croquis_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    pret_a_coder: dict[str, Any] | None = None
    if artifact is not None:
        readiness = _readiness(artifact)
        missing = readiness.get("missing", [])
        pret_a_coder = {
            "status": readiness["status"],
            "ready": readiness["status"] == "ready",
            "blockers": missing,
            "ready_state": readiness,
        }
        facts["pret_a_coder"] = readiness["status"]
        facts["pret_a_coder_blockers"] = str(len(missing))
        for item in missing:
            blockers.append(f"croquis ready missing {item}")
        checks.append(_check("pret_a_coder", "passed" if not missing else "blocked", readiness["status"]))

    return {
        "command": "croquis ready",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "ready" if not blockers and pret_a_coder and pret_a_coder["ready"] else "blocked",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "ready command performed no writes")],
        "planned_actions": [
            "hand off to implementation only after pret_a_coder is ready",
        ],
        "artifact": artifact,
        "pret_a_coder": pret_a_coder,
    }


def croquis_command(args: Namespace) -> int:
    command = getattr(args, "croquis_command", None)
    if command == "draft":
        report = collect_croquis_draft(args)
    elif command == "critique":
        report = collect_croquis_critique(args)
    elif command == "revise":
        report = collect_croquis_revise(args)
    elif command == "ready":
        report = collect_croquis_ready(args)
    elif command == "status":
        report = collect_croquis_status(args)
    else:
        report = {
            "command": "croquis",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["croquis needs a subcommand such as draft, critique, revise, ready, or status"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
