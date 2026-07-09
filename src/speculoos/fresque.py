"""No-write Fresque planning commands."""

from __future__ import annotations

from argparse import Namespace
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
    return objective_slug or "fresque-draft"


def _default_artifact_path(artifact_id: str) -> str:
    return f".speculoos/fresques/{artifact_id}.yaml"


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


def build_fresque_draft(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    objective = _text(getattr(args, "objective", None))
    task = _text(getattr(args, "task", None))
    artifact_id = _text(getattr(args, "artifact_id", None)) or _default_artifact_id(task, objective)
    artifact_path = _text(getattr(args, "artifact_path", None)) or _default_artifact_path(artifact_id)
    context = _list(getattr(args, "context", []))
    assumptions = _list(getattr(args, "assumptions", []))
    acceptance = _list(getattr(args, "acceptance", []))
    allowed_paths = _list(getattr(args, "allowed_paths", []))
    blocked_paths = _list(getattr(args, "blocked_paths", []))
    validations = _list(getattr(args, "validations", []))
    tasks = _list(getattr(args, "candidate_tasks", []))

    if not objective:
        blockers.append("fresque draft needs --objective")
    if not task:
        blockers.append("fresque draft needs --task")
    _validate_relative_path(artifact_path, "artifact_path", blockers)

    missing: list[str] = []
    if not context:
        missing.append("context")
    if not acceptance:
        missing.append("acceptance_criteria")
    if not allowed_paths:
        missing.append("allowed_paths")
    if not validations:
        missing.append("validation")

    question_fields = {
        "context": "What context files or prior decisions should constrain this objective?",
        "acceptance_criteria": "What concrete result proves this Fresque is ready to split?",
        "allowed_paths": "Which repo paths may future implementation tasks touch?",
        "validation": "Which validation commands must future tasks run?",
    }
    questions = [
        {
            "id": field.replace("_", "-"),
            "field": field,
            "reason": question_fields[field],
            "required_for_ready": True,
            "status": "open",
        }
        for field in missing
    ]

    artifact = {
        "schema_version": "0.1",
        "kind": "fresque",
        "id": artifact_id,
        "task_id": task or artifact_id,
        "status": "draft",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": _text(getattr(args, "conversation_owner", None)) or "openclaw",
            "agent_adapter": _text(getattr(args, "agent_adapter", None)) or "codex",
            "model_profile": _text(getattr(args, "model_profile", None)) or "boussole/planning",
        },
        "objective": objective,
        "context": context,
        "assumptions": assumptions,
        "questions": questions,
        "answers": {},
        "decisions": [],
        "risks": _list(getattr(args, "risks", [])),
        "acceptance_criteria": acceptance,
        "allowed_paths": allowed_paths,
        "blocked_paths": blocked_paths,
        "validation": validations,
        "artifacts_to_create": [artifact_path],
        "tasks": [{"id": _safe_slug(task), "summary": item} for item in tasks] if tasks else [],
        "ready_state": {
            "status": "blocked" if missing else "not_evaluated",
            "missing": missing,
        },
    }
    return artifact


def collect_fresque_draft(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact = build_fresque_draft(args, repo, blockers)
    validation = validate_artifact(artifact, "fresque")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    facts.update(validation["facts"])
    facts["artifact_path"] = artifact["artifacts_to_create"][0]
    facts["fresque_ready_state"] = str(artifact.get("ready_state", {}).get("status", "missing"))
    facts["fresque_questions"] = str(len(artifact.get("questions", [])))

    report = {
        "command": "fresque draft",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "draft command emitted artifact only")],
        "planned_actions": [
            f"review proposed Fresque artifact for {artifact['id']}",
            f"commit {artifact['artifacts_to_create'][0]} only in a later explicit artifact-writing slice",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }
    return report


def collect_fresque_status(args: Namespace) -> dict[str, Any]:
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
        blockers.append("fresque status needs --file or --task")
        checks.append(_check("fresque_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Fresque artifact file: {path}")
        checks.append(_check("fresque_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Fresque artifact file {path}: {exc}")
            checks.append(_check("fresque_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Fresque artifact YAML: {exc}")
            checks.append(_check("fresque_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Fresque artifact YAML must contain a mapping")
                checks.append(_check("fresque_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("fresque_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "fresque")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        ready_state = artifact.get("ready_state")
        if isinstance(ready_state, dict):
            facts["fresque_ready_state"] = _text(ready_state.get("status")) or "missing"
            missing = ready_state.get("missing")
            facts["fresque_missing"] = str(len(missing)) if isinstance(missing, list) else "0"
        facts["fresque_questions"] = str(len(artifact.get("questions", []))) if isinstance(artifact.get("questions"), list) else "missing"

    return {
        "command": "fresque status",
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


def fresque_command(args: Namespace) -> int:
    action = getattr(args, "fresque_command", None)
    if action == "draft":
        report = collect_fresque_draft(args)
    elif action == "status":
        report = collect_fresque_status(args)
    else:
        report = {
            "command": "fresque",
            "repo": str(Path(getattr(args, "repo", ".")).resolve()),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["fresque command needs a subcommand such as draft or status"],
            "checks": [_check("fresque_subcommand", "blocked", "missing")],
        }
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["blockers"] else 0
