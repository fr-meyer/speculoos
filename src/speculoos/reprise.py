"""No-write Reprise fixer-lane planning commands."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import validate_artifact
from .reporting import emit_report
from .status import collect_status

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]*$")
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / ".speculoos" / "epingles" / f"{task}.yaml"
    return None


def _relative_or_absolute(path: Path | None, repo: Path) -> str:
    if path is None:
        return "missing"
    return str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path)


def _safe_branch(value: str) -> bool:
    return (
        bool(SAFE_BRANCH_RE.fullmatch(value))
        and ".." not in value
        and "//" not in value
        and not value.endswith(("/", ".lock"))
        and not value.startswith(("-", "/"))
    )


def _validate_repo_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} must not be empty")
        return
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or value == ".."
        or value.startswith("../")
        or "/../" in value
        or "://" in value
        or "\\" in value
        or re.match(r"^[A-Za-z]:", value)
    ):
        blockers.append(f"{label} must stay inside the repository")


def _extend_unique(target: list[str], values: list[str]) -> None:
    existing = set(target)
    for value in values:
        if value not in existing:
            target.append(value)
            existing.add(value)


def _load_epingles_artifact(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task)
    facts["epingles_file"] = _relative_or_absolute(path, repo)

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append("reprise plan needs --file or --task")
        checks.append(_check("reprise_epingles_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Epingles artifact file: {path}")
        checks.append(_check("reprise_epingles_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Epingles artifact file {path}: {exc}")
            checks.append(_check("reprise_epingles_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Epingles artifact YAML: {exc}")
            checks.append(_check("reprise_epingles_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Epingles artifact YAML must contain a mapping")
                checks.append(_check("reprise_epingles_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("reprise_epingles_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "epingles")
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


def _selected_findings(
    artifact: dict[str, Any],
    selected_ids: list[str],
    blockers: list[str],
) -> list[dict[str, Any]]:
    findings = _items(artifact.get("findings"))
    by_id = {_text(finding.get("id")): finding for finding in findings if _text(finding.get("id"))}
    selected: list[dict[str, Any]] = []
    for finding_id in selected_ids:
        finding = by_id.get(finding_id)
        if finding is None:
            blockers.append(f"selected Epingles finding is missing: {finding_id}")
        else:
            selected.append(finding)
    if len(set(selected_ids)) != len(selected_ids):
        blockers.append("selected finding ids must be unique")
    return selected


def _build_plan(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise plan needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise plan needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise plan needs --target-head-sha as a 40-character lowercase hex SHA")

    allowed_paths = _list(getattr(args, "allowed_paths", []))
    for finding in selected:
        _extend_unique(allowed_paths, _list(finding.get("affected_paths")))
    for index, path in enumerate(allowed_paths, start=1):
        _validate_repo_path(path, f"allowed_paths[{index}]", blockers)
    if not allowed_paths:
        blockers.append("reprise plan needs allowed paths from --allowed-path or selected findings")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise plan needs at least one --validation")

    stop_conditions = _list(getattr(args, "stop_conditions", []))
    if not stop_conditions:
        blockers.append("reprise plan needs at least one --stop-condition")

    boussole_profile = _text(getattr(args, "boussole_profile", None)) or "balanced"
    compagnon = _text(getattr(args, "compagnon", None)) or "codex-handoff"
    for label, value in (("boussole_profile", boussole_profile), ("compagnon", compagnon)):
        if not SAFE_ALIAS_RE.fullmatch(value) or "://" in value or "@" in value:
            blockers.append(f"reprise plan {label} must be a safe alias")

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(_check("reprise_selected_findings", "passed" if selected else "blocked", str(len(selected))))

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "scope": {
            "allowed_paths": allowed_paths,
            "validation": validations,
            "stop_conditions": stop_conditions,
        },
        "policy": {
            "boussole_profile": boussole_profile,
            "compagnon": compagnon,
            "no_write": True,
            "apply_requires_future_explicit_command": True,
            "fresh_exact_head_review_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def collect_reprise_plan(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    plan: dict[str, Any] | None = None

    if artifact is not None:
        plan = _build_plan(artifact, args, blockers, checks)
        facts["reprise_selected_findings"] = str(len(plan["selected_findings"]))
        facts["reprise_allowed_paths"] = str(len(plan["scope"]["allowed_paths"]))
        facts["reprise_validation_commands"] = str(len(plan["scope"]["validation"]))
        facts["reprise_stop_conditions"] = str(len(plan["scope"]["stop_conditions"]))

    return {
        "command": "reprise plan",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "plan command emitted Reprise plan only")],
        "planned_actions": [
            "review reprise_plan before any future apply-capable command exists",
            "run fixes only through a later explicit Reprise apply command",
            "request fresh exact-head review after any future fix commit",
        ],
        "reprise_plan": plan,
    }


def reprise_command(args: Namespace) -> int:
    command = getattr(args, "reprise_command", None)
    if command == "plan":
        report = collect_reprise_plan(args)
    else:
        report = {
            "command": "reprise",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["reprise needs a subcommand such as plan"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
