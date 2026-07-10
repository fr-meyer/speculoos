"""No-write Feuilleton multi-episode planning commands."""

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
    return objective_slug or "feuilleton-draft"


def _default_artifact_path(artifact_id: str) -> str:
    return f".speculoos/feuilletons/{artifact_id}.yaml"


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


def _split_many(values: list[str], separator: str = ",") -> list[str]:
    result: list[str] = []
    for value in values:
        result.extend(part.strip() for part in value.split(separator) if part.strip())
    return result


def _parse_key_values(raw: str, index: int, blockers: list[str]) -> dict[str, list[str]]:
    payload: dict[str, list[str]] = {}
    for part in raw.split(";"):
        text = part.strip()
        if not text:
            continue
        if "=" not in text:
            blockers.append(f"feuilleton episode {index} segment must use key=value: {text}")
            continue
        key, value = text.split("=", 1)
        normalized_key = key.strip().replace("-", "_")
        if not normalized_key:
            blockers.append(f"feuilleton episode {index} has an empty key")
            continue
        payload.setdefault(normalized_key, []).append(value.strip())
    if not payload:
        blockers.append(f"feuilleton episode {index} is empty")
    return payload


def _first(payload: dict[str, list[str]], *keys: str) -> str:
    for key in keys:
        values = payload.get(key)
        if values:
            return _text(values[0])
    return ""


def _values(payload: dict[str, list[str]], *keys: str) -> list[str]:
    values: list[str] = []
    for key in keys:
        values.extend(_list(payload.get(key, [])))
    return values


def _episode_from_input(raw: str, index: int, blockers: list[str]) -> dict[str, Any]:
    payload = _parse_key_values(raw, index, blockers)
    objective = _first(payload, "objective", "summary")
    episode_id = _safe_slug(_first(payload, "id") or objective) or f"episode-{index}"
    allowed_paths = _split_many(_values(payload, "path", "paths", "allowed_path", "allowed_paths"))
    for path in allowed_paths:
        _validate_relative_path(path, f"feuilleton episode {index} allowed path", blockers)
    dependencies = _split_many(_values(payload, "depends", "dependency", "dependencies"))
    acceptance = _split_many(_values(payload, "acceptance", "acceptance_criteria"), "|")
    validations = _values(payload, "validation", "validations")
    evidence_refs = _split_many(_values(payload, "evidence_ref", "evidence_refs"))
    run_strategy = _first(payload, "run_location", "strategy") or "feature_branch"
    branch = _first(payload, "branch")
    status = _first(payload, "status") or "planned"

    episode: dict[str, Any] = {
        "id": episode_id,
        "status": status,
        "objective": objective,
        "dependencies": dependencies,
        "acceptance_criteria": acceptance,
        "allowed_paths": allowed_paths,
        "validation": validations,
        "run_location": {
            "strategy": run_strategy,
            "branch": branch or None,
        },
    }
    title = _first(payload, "title")
    if title:
        episode["title"] = title
    if evidence_refs:
        episode["evidence_refs"] = evidence_refs
    return episode


def _ready_state(objective: str, episodes: list[dict[str, Any]]) -> dict[str, Any]:
    missing: list[str] = []
    if not objective:
        missing.append("objective")
    if not episodes:
        missing.append("episodes")
    if missing:
        return {"status": "blocked", "missing": missing}
    return {"status": "not_evaluated"}


def build_feuilleton_draft(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    objective = _text(getattr(args, "objective", None))
    task = _text(getattr(args, "task", None))
    artifact_id = _text(getattr(args, "artifact_id", None)) or _default_artifact_id(task, objective)
    artifact_path = _text(getattr(args, "artifact_path", None)) or _default_artifact_path(artifact_id)

    if not objective:
        blockers.append("feuilleton draft needs --objective")
    if not task:
        blockers.append("feuilleton draft needs --task")
    _validate_relative_path(artifact_path, "artifact_path", blockers)

    raw_episodes = _list(getattr(args, "episodes", []))
    if not raw_episodes:
        blockers.append("feuilleton draft needs at least one --episode")
    episodes = [_episode_from_input(raw, index, blockers) for index, raw in enumerate(raw_episodes, start=1)]

    artifact = {
        "schema_version": "0.1",
        "kind": "feuilleton",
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
        "episodes": episodes,
        "carry_forward": _list(getattr(args, "carry_forward", [])),
        "adaptation_history": _list(getattr(args, "adaptation_history", [])),
        "artifacts_to_create": [artifact_path],
        "ready_state": _ready_state(objective, episodes),
    }
    return artifact


def _read_feuilleton_artifact(args: Namespace) -> dict[str, Any]:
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
        blockers.append("feuilleton status needs --file or --task")
        checks.append(_check("feuilleton_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Feuilleton artifact file: {path}")
        checks.append(_check("feuilleton_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Feuilleton artifact file {path}: {exc}")
            checks.append(_check("feuilleton_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Feuilleton artifact YAML: {exc}")
            checks.append(_check("feuilleton_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Feuilleton artifact YAML must contain a mapping")
                checks.append(_check("feuilleton_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("feuilleton_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "feuilleton")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        episodes = artifact.get("episodes")
        facts["feuilleton_episodes"] = str(len(episodes)) if isinstance(episodes, list) else "missing"
        ready_state = artifact.get("ready_state") if isinstance(artifact.get("ready_state"), dict) else {}
        facts["feuilleton_ready_state"] = _text(ready_state.get("status")) or "missing"
        if isinstance(episodes, list):
            for episode in episodes:
                if isinstance(episode, dict) and _text(episode.get("status")) not in {"completed", "skipped"}:
                    facts["feuilleton_next_episode"] = _text(episode.get("id")) or "missing"
                    break
            else:
                facts["feuilleton_next_episode"] = "none"

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
    }


def collect_feuilleton_draft(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact = build_feuilleton_draft(args, repo, blockers)
    validation = validate_artifact(artifact, "feuilleton")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    facts.update(validation["facts"])
    facts["artifact_path"] = artifact["artifacts_to_create"][0]
    facts["feuilleton_ready_state"] = str(artifact.get("ready_state", {}).get("status", "missing"))
    facts["feuilleton_episodes"] = str(len(artifact.get("episodes", [])))

    return {
        "command": "feuilleton draft",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "draft command emitted artifact only")],
        "planned_actions": [
            f"review proposed Feuilleton artifact for {artifact['id']}",
            f"commit {artifact['artifacts_to_create'][0]} only in a later explicit artifact-writing slice",
            "run feuilleton status against a committed artifact before advancing episodes",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }


def collect_feuilleton_status(args: Namespace) -> dict[str, Any]:
    loaded = _read_feuilleton_artifact(args)
    return {
        "command": "feuilleton status",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"] + [_check("no_write_boundary", "passed", "status command inspected artifact only")],
        "planned_actions": [
            "use a later feuilleton critique/revise/ready slice before declaring the sequence ready",
            "use a later feuilleton advance slice before moving between episodes",
        ],
        "artifact": loaded["artifact"],
    }


def feuilleton_command(args: Namespace) -> int:
    command = getattr(args, "feuilleton_command", None)
    if command == "draft":
        report = collect_feuilleton_draft(args)
    elif command == "status":
        report = collect_feuilleton_status(args)
    else:
        report = {
            "command": "feuilleton",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["feuilleton needs a subcommand such as draft or status"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
