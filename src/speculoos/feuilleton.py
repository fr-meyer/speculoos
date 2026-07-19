"""No-write Feuilleton multi-episode planning commands."""

from __future__ import annotations

from argparse import Namespace
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import (
    FEUILLETON_EPISODE_STATUSES,
    FEUILLETON_EXECUTABLE_STATUSES,
    FEUILLETON_FEATURE_STRATEGIES,
    FEUILLETON_TERMINAL_STATUSES,
    ID_RE,
    is_safe_branch_alias,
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


def _has_content(value: object) -> bool:
    if isinstance(value, list):
        return any(_text(item) for item in value)
    if isinstance(value, dict):
        return bool(value)
    return bool(_text(value))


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
    task_id = _first(payload, "task_id", "task")
    base_branch = _first(payload, "base_branch", "base")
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
        "task_id": task_id or None,
        "base_branch": base_branch or None,
    }
    title = _first(payload, "title")
    if title:
        episode["title"] = title
    if evidence_refs:
        episode["evidence_refs"] = evidence_refs
    return episode


def _episode_patch_from_input(raw: str, index: int, blockers: list[str]) -> dict[str, Any]:
    payload = _parse_key_values(raw, index, blockers)
    episode_id = _safe_slug(_first(payload, "id"))
    if not episode_id:
        blockers.append(f"feuilleton revise episode {index} needs id=<episode-id>")

    patch: dict[str, Any] = {"id": episode_id}
    objective = _first(payload, "objective", "summary")
    if objective:
        patch["objective"] = objective
    status = _first(payload, "status")
    if status:
        patch["status"] = status
    task_id = _first(payload, "task_id", "task")
    if task_id:
        patch["task_id"] = task_id
    base_branch = _first(payload, "base_branch", "base")
    if base_branch:
        patch["base_branch"] = base_branch
    dependencies = _split_many(_values(payload, "depends", "dependency", "dependencies"))
    if dependencies:
        patch["dependencies"] = dependencies
    acceptance = _split_many(_values(payload, "acceptance", "acceptance_criteria"), "|")
    if acceptance:
        patch["acceptance_criteria"] = acceptance
    allowed_paths = _split_many(_values(payload, "path", "paths", "allowed_path", "allowed_paths"))
    if allowed_paths:
        for path in allowed_paths:
            _validate_relative_path(path, f"feuilleton revise episode {index} allowed path", blockers)
        patch["allowed_paths"] = allowed_paths
    validations = _values(payload, "validation", "validations")
    if validations:
        patch["validation"] = validations
    run_location: dict[str, Any] = {}
    strategy = _first(payload, "run_location", "strategy")
    branch = _first(payload, "branch")
    if strategy:
        run_location["strategy"] = strategy
    if branch:
        run_location["branch"] = branch
    if run_location:
        patch["run_location"] = run_location
    title = _first(payload, "title")
    if title:
        patch["title"] = title
    evidence_refs = _split_many(_values(payload, "evidence_ref", "evidence_refs"))
    if evidence_refs:
        patch["evidence_refs"] = evidence_refs
    return patch


def _extend_unique(target: list[Any], values: list[str]) -> None:
    existing = {_text(item) for item in target}
    for value in values:
        if value not in existing:
            target.append(value)
            existing.add(value)


def _merge_run_location(current: object, patch: object) -> dict[str, Any]:
    merged = dict(current) if isinstance(current, dict) else {}
    if isinstance(patch, dict):
        merged.update(patch)
    if "strategy" not in merged or not _text(merged.get("strategy")):
        merged["strategy"] = "feature_branch"
    if "branch" not in merged:
        merged["branch"] = None
    return merged


def _merge_episode_patch(episodes: list[Any], patch: dict[str, Any]) -> None:
    episode_id = _text(patch.get("id"))
    for episode in episodes:
        if isinstance(episode, dict) and _text(episode.get("id")) == episode_id:
            for key in ("objective", "status", "title", "task_id", "base_branch"):
                if key in patch:
                    episode[key] = patch[key]
            for key in ("dependencies", "acceptance_criteria", "allowed_paths", "validation", "evidence_refs"):
                if key in patch:
                    current = episode.get(key)
                    if not isinstance(current, list):
                        current = []
                        episode[key] = current
                    _extend_unique(current, _list(patch.get(key)))
            if "run_location" in patch:
                episode["run_location"] = _merge_run_location(episode.get("run_location"), patch["run_location"])
            return

    episodes.append(
        {
            "id": episode_id,
            "status": _text(patch.get("status")) or "planned",
            "objective": _text(patch.get("objective")),
            "dependencies": _list(patch.get("dependencies")),
            "acceptance_criteria": _list(patch.get("acceptance_criteria")),
            "allowed_paths": _list(patch.get("allowed_paths")),
            "validation": _list(patch.get("validation")),
            "run_location": _merge_run_location({}, patch.get("run_location")),
            "task_id": _text(patch.get("task_id")) or None,
            "base_branch": _text(patch.get("base_branch")) or None,
        }
    )


def _episode_label(episode: dict[str, Any], index: int) -> str:
    return _text(episode.get("id")) or f"episode-{index}"


def _episode_status(episode: dict[str, Any]) -> str:
    return _text(episode.get("status"))


def _episode_summary(episode: dict[str, Any], index: int) -> dict[str, Any]:
    run_location = episode.get("run_location")
    summary: dict[str, Any] = {
        "id": _episode_label(episode, index),
        "status": _episode_status(episode),
        "objective": _text(episode.get("objective")),
        "dependencies": _list(episode.get("dependencies")),
        "acceptance_criteria": _list(episode.get("acceptance_criteria")),
        "allowed_paths": _list(episode.get("allowed_paths")),
        "validation": _list(episode.get("validation")),
        "run_location": run_location if isinstance(run_location, dict) else {},
        "task_id": _text(episode.get("task_id")) or None,
        "base_branch": _text(episode.get("base_branch")) or None,
        "head_branch": _text(run_location.get("branch")) if isinstance(run_location, dict) else "",
        "evidence_refs": _list(episode.get("evidence_refs")),
    }
    title = _text(episode.get("title"))
    if title:
        summary["title"] = title
    return summary


def _ready_state(objective: str, episodes: list[dict[str, Any]]) -> dict[str, Any]:
    missing: list[str] = []
    if not objective:
        missing.append("objective")
    if not episodes:
        missing.append("episodes")
    if missing:
        return {"status": "blocked", "missing": missing}
    return {"status": "not_evaluated"}


def _readiness(artifact: dict[str, Any]) -> dict[str, Any]:
    missing: list[str] = []
    if not _text(artifact.get("objective")):
        missing.append("objective")

    episodes = artifact.get("episodes")
    if not isinstance(episodes, list) or not episodes:
        missing.append("episodes")
        return {"status": "blocked", "missing": missing}

    seen_ids: set[str] = set()
    seen_task_ids: set[str] = set()
    seen_head_branches: set[str] = set()
    statuses_by_id: dict[str, str] = {}
    terminal_dependency_records: list[tuple[str, str, list[str]]] = []
    for index, episode in enumerate(episodes, start=1):
        if not isinstance(episode, dict):
            missing.append(f"episode:{index}:mapping")
            continue
        label = _episode_label(episode, index)
        episode_id = _text(episode.get("id"))
        status = _text(episode.get("status"))
        if not episode_id:
            missing.append(f"episode:{label}:id")
        elif episode_id in seen_ids:
            missing.append(f"episode:{label}:duplicate_id")
        if status not in FEUILLETON_EPISODE_STATUSES:
            missing.append(f"episode:{label}:status")
        if status == "blocked":
            missing.append(f"episode:{label}:status")
        if episode_id:
            statuses_by_id.setdefault(episode_id, status)

        # A skipped episode was never executed, so it remains a terminal
        # dependency target but releases any tentative task/head binding for a
        # later planned episode. Evidence would instead establish that it ran,
        # and must be rejected before releasing that identity.
        if status == "skipped":
            if _has_content(episode.get("evidence_refs")):
                missing.append(f"episode:{label}:skipped_evidence_refs")
            if episode_id:
                seen_ids.add(episode_id)
            continue
        for field in ("objective", "acceptance_criteria", "allowed_paths", "validation"):
            if not _has_content(episode.get(field)):
                missing.append(f"episode:{label}:{field}")
        if status == "completed" and not _has_content(episode.get("evidence_refs")):
            missing.append(f"episode:{label}:evidence_refs")
        task_id = _text(episode.get("task_id"))
        identity_binding_status = status in FEUILLETON_EXECUTABLE_STATUSES or status == "completed"
        if task_id and identity_binding_status:
            if task_id in seen_task_ids:
                missing.append(f"episode:{label}:duplicate_task_id")
            seen_task_ids.add(task_id)
        if identity_binding_status:
            base_branch = _text(episode.get("base_branch"))
            if not ID_RE.fullmatch(task_id):
                missing.append(f"episode:{label}:task_id")
            if not is_safe_branch_alias(base_branch):
                missing.append(f"episode:{label}:base_branch")
        dependencies = episode.get("dependencies")
        if isinstance(dependencies, list):
            dependency_ids = [_text(dependency) for dependency in dependencies if _text(dependency)]
            for dependency_id in dependency_ids:
                if dependency_id not in seen_ids:
                    missing.append(f"episode:{label}:dependencies")
                    break
            if status in {"in_progress", "completed"}:
                terminal_dependency_records.append((label, status, dependency_ids))
        run_location = episode.get("run_location")
        head_branch = _text(run_location.get("branch")) if isinstance(run_location, dict) else ""
        if head_branch and identity_binding_status:
            if head_branch in seen_head_branches:
                missing.append(f"episode:{label}:duplicate_head_branch")
            seen_head_branches.add(head_branch)
        if not isinstance(run_location, dict) or not _text(run_location.get("strategy")):
            missing.append(f"episode:{label}:run_location")
        elif identity_binding_status:
            strategy = _text(run_location.get("strategy"))
            if strategy not in FEUILLETON_FEATURE_STRATEGIES:
                missing.append(f"episode:{label}:strategy")
            if not is_safe_branch_alias(head_branch):
                missing.append(f"episode:{label}:head_branch")
            base_branch = _text(episode.get("base_branch"))
            if base_branch != "dev":
                missing.append(f"episode:{label}:base_branch")
            if head_branch and head_branch == base_branch:
                missing.append(f"episode:{label}:head_matches_base")
        if episode_id:
            seen_ids.add(episode_id)

    for label, status, dependency_ids in terminal_dependency_records:
        unfinished = [
            dependency_id
            for dependency_id in dependency_ids
            if statuses_by_id.get(dependency_id) not in FEUILLETON_TERMINAL_STATUSES
        ]
        if unfinished:
            missing.append(f"episode:{label}:terminal_dependencies")

    missing = list(dict.fromkeys(missing))
    if missing:
        return {"status": "blocked", "missing": missing}
    return {"status": "ready"}


def _critique(artifact: dict[str, Any]) -> dict[str, Any]:
    weak_points: list[dict[str, Any]] = []
    readiness = _readiness(artifact)
    field_reasons = {
        "objective": "The multi-episode objective is required before Feuilleton can guide long-running work.",
        "episodes": "At least one ordered episode is required before Feuilleton can guide execution.",
        "id": "Each episode needs a stable id so dependencies and future advancement can reference it.",
        "status": "Blocked episodes must be resolved or explicitly skipped before the sequence is ready.",
        "acceptance_criteria": "Each active episode needs acceptance criteria.",
        "allowed_paths": "Each active episode needs allowed paths to bound future changes.",
        "validation": "Each active episode needs validation commands.",
        "dependencies": "Episode dependencies must only reference earlier episodes.",
        "terminal_dependencies": "In-progress and completed episodes require terminal dependencies.",
        "run_location": "Each active episode needs a run strategy.",
        "strategy": "Executable episodes use only feature_branch or new-worktree strategies.",
        "task_id": "Each executable episode needs an explicit slug-safe task id.",
        "base_branch": "Each executable feature episode needs explicit base branch dev.",
        "head_branch": "Each executable episode needs an explicit head branch.",
        "head_matches_base": "Executable episode head and base branches must differ.",
        "evidence_refs": "Each completed episode needs safe completion evidence.",
        "skipped_evidence_refs": "Skipped episodes cannot contain execution evidence before releasing their tentative identity.",
        "duplicate_id": "Episode ids must be unique.",
        "duplicate_task_id": "Episode task ids, when present, must be unique across the queue.",
        "duplicate_head_branch": "Episode head branches, when present, must be unique across the queue.",
    }
    for field in readiness.get("missing", []):
        field_name = str(field).split(":")[-1]
        reason = field_reasons.get(field_name, f"{field_name} is required for Feuilleton readiness.")
        weak_points.append(
            {
                "id": _safe_slug(f"missing-{field}"),
                "field": field,
                "severity": "blocker",
                "reason": reason,
                "required_for_ready": True,
            }
        )

    if not _has_content(artifact.get("carry_forward")):
        weak_points.append(
            {
                "id": "missing-carry-forward",
                "field": "carry_forward",
                "severity": "warning",
                "reason": "No carry-forward decisions are recorded; later episodes may lose important context.",
                "required_for_ready": False,
            }
        )

    return {
        "status": "clear" if not weak_points else "needs_revision",
        "weak_points": weak_points,
        "ready_state": readiness,
    }


def _revise_artifact(artifact: dict[str, Any], args: Namespace, blockers: list[str]) -> dict[str, Any]:
    revised = deepcopy(artifact)
    objective = _text(getattr(args, "objective", None))
    if objective:
        revised["objective"] = objective

    episodes = revised.get("episodes")
    if not isinstance(episodes, list):
        episodes = []
        revised["episodes"] = episodes
    for index, raw in enumerate(_list(getattr(args, "episodes", [])), start=1):
        patch = _episode_patch_from_input(raw, index, blockers)
        if _text(patch.get("id")):
            _merge_episode_patch(episodes, patch)

    for key, argument_name in (
        ("carry_forward", "carry_forward"),
        ("adaptation_history", "adaptation_history"),
    ):
        current = revised.get(key)
        if not isinstance(current, list):
            current = []
            revised[key] = current
        _extend_unique(current, _list(getattr(args, argument_name, [])))

    revised["ready_state"] = _readiness(revised)
    revised["status"] = "ready" if revised["ready_state"]["status"] == "ready" else "draft"
    return revised


def _collect_episode_dicts(artifact: dict[str, Any]) -> list[dict[str, Any]]:
    episodes = artifact.get("episodes")
    if not isinstance(episodes, list):
        return []
    return [episode for episode in episodes if isinstance(episode, dict)]


def _following_pending_episode(
    episodes: list[dict[str, Any]],
    current_index: int,
) -> tuple[int, dict[str, Any]] | None:
    for index, episode in enumerate(episodes[current_index + 1 :], start=current_index + 1):
        if _episode_status(episode) not in FEUILLETON_TERMINAL_STATUSES:
            return index, episode
    return None


def _next_selection(artifact: dict[str, Any]) -> dict[str, Any]:
    """Select at most one dependency-satisfied planned episode without writing."""

    episodes = _collect_episode_dicts(artifact)
    readiness = _readiness(artifact)
    declared_ready_state = artifact.get("ready_state")
    declared_ready = (
        isinstance(declared_ready_state, dict)
        and _text(declared_ready_state.get("status")) == "ready"
        and _text(artifact.get("status")) == "ready"
    )
    common: dict[str, Any] = {
        "episode": None,
        "blocked_episode_ids": [],
        "unsatisfied_dependencies": [],
    }
    invalid_statuses = [
        {
            "episode_id": _episode_label(episode, index),
            "status": _episode_status(episode) or "missing",
        }
        for index, episode in enumerate(episodes, start=1)
        if _episode_status(episode) not in FEUILLETON_EPISODE_STATUSES
    ]
    if invalid_statuses:
        return {
            **common,
            "status": "blocked",
            "reason": "invalid_episode_status",
            "details": invalid_statuses,
        }
    blocked_status_markers = {
        f"episode:{_episode_label(episode, index)}:status"
        for index, episode in enumerate(episodes, start=1)
        if _episode_status(episode) == "blocked"
    }
    readiness_missing = [
        item for item in readiness.get("missing", []) if item not in blocked_status_markers
    ]
    if readiness_missing:
        return {
            **common,
            "status": "blocked",
            "reason": "artifact_not_ready",
            "details": readiness_missing,
        }
    if not declared_ready:
        return {
            **common,
            "status": "blocked",
            "reason": "artifact_not_marked_ready",
            "details": ["set status and ready_state.status to ready after migration/readiness review"],
        }

    in_progress = [
        (index, episode)
        for index, episode in enumerate(episodes, start=1)
        if _episode_status(episode) == "in_progress"
    ]
    if in_progress:
        return {
            **common,
            "status": "blocked",
            "reason": "episode_in_progress",
            "details": [_episode_label(episode, index) for index, episode in in_progress],
        }

    blocked_ids = [
        _episode_label(episode, index)
        for index, episode in enumerate(episodes, start=1)
        if _episode_status(episode) == "blocked"
    ]
    if blocked_ids:
        return {
            **common,
            "status": "blocked",
            "reason": "blocked_episode",
            "blocked_episode_ids": blocked_ids,
            "unsatisfied_dependencies": [],
            "details": blocked_ids,
        }

    episode_by_id = {
        _episode_label(episode, index): episode
        for index, episode in enumerate(episodes, start=1)
    }
    unsatisfied: list[dict[str, Any]] = []
    for index, episode in enumerate(episodes, start=1):
        if _episode_status(episode) != "planned":
            continue
        dependencies = _list(episode.get("dependencies"))
        pending_dependencies = [
            dependency
            for dependency in dependencies
            if _episode_status(episode_by_id.get(dependency, {})) not in FEUILLETON_TERMINAL_STATUSES
        ]
        if pending_dependencies:
            unsatisfied.append({"episode_id": _episode_label(episode, index), "dependencies": pending_dependencies})
            continue
        return {
            **common,
            "status": "selected",
            "reason": "eligible_planned_episode",
            "episode": _episode_summary(episode, index),
            "details": [],
        }

    if unsatisfied:
        return {
            **common,
            "status": "blocked",
            "reason": "unsatisfied_dependencies",
            "unsatisfied_dependencies": unsatisfied,
            "details": unsatisfied,
        }
    return {
        **common,
        "status": "exhausted",
        "reason": "all_episodes_terminal",
        "details": [],
    }


def _advance_plan(artifact: dict[str, Any]) -> dict[str, Any]:
    readiness = _readiness(artifact)
    blockers: list[str] = []
    episodes = _collect_episode_dicts(artifact)
    selection = _next_selection(artifact)
    episode_by_id = {
        _episode_label(episode, index): episode
        for index, episode in enumerate(episodes, start=1)
    }
    completed_episode_ids: list[str] = []
    skipped_episode_ids: list[str] = []
    pending_episode_ids: list[str] = []
    current_index: int | None = None

    for index, episode in enumerate(episodes):
        label = _episode_label(episode, index + 1)
        status = _episode_status(episode)
        if status == "completed":
            completed_episode_ids.append(label)
            if not _has_content(episode.get("evidence_refs")):
                blockers.append(f"feuilleton advance needs evidence_refs for completed episode:{label}")
            continue
        if status == "skipped":
            skipped_episode_ids.append(label)
            continue
        pending_episode_ids.append(label)
        if status == "in_progress" and current_index is None:
            current_index = index

    declared_ready_state = artifact.get("ready_state")
    declared_ready = (
        _text(artifact.get("status")) == "ready"
        and isinstance(declared_ready_state, dict)
        and _text(declared_ready_state.get("status")) == "ready"
    )
    if readiness["status"] != "ready" or not declared_ready:
        blockers.append("feuilleton advance requires a ready Feuilleton artifact")
        for item in readiness.get("missing", []):
            blockers.append(f"feuilleton advance missing {item}")
        if not declared_ready:
            blockers.append(
                "feuilleton advance requires artifact status and ready_state.status to be ready"
            )

    if current_index is None and selection["status"] == "selected":
        selected_episode = selection.get("episode")
        selected_id = _text(selected_episode.get("id")) if isinstance(selected_episode, dict) else ""
        current_index = next(
            (index for index, episode in enumerate(episodes) if _text(episode.get("id")) == selected_id),
            None,
        )
    current_episode = episodes[current_index] if current_index is not None else None
    following = (
        _following_pending_episode(episodes, current_index)
        if current_index is not None
        else None
    )
    dependency_statuses: list[dict[str, str]] = []
    action = "sequence_complete" if selection["status"] == "exhausted" else "inspect_episode"
    required_before_next: list[str] = []

    if current_episode is not None:
        current_label = _episode_label(current_episode, current_index + 1)
        current_status = _episode_status(current_episode)
        action = {
            "planned": "start_episode",
            "in_progress": "continue_episode",
            "blocked": "resolve_blocked_episode",
        }.get(current_status, "inspect_episode")
        for dependency in _list(current_episode.get("dependencies")):
            dependency_episode = episode_by_id.get(dependency)
            dependency_status = _episode_status(dependency_episode) if dependency_episode else "missing"
            dependency_statuses.append({"id": dependency, "status": dependency_status})
            if dependency_status not in {"completed", "skipped"}:
                blockers.append(f"feuilleton advance dependency not complete for episode:{current_label}:{dependency}")

        if current_status in {"planned", "in_progress"}:
            required_before_next = [
                "complete episode acceptance criteria",
                "run episode validation commands",
                "record evidence_refs on the completed episode before advancing later",
            ]

    if current_episode is None and selection["status"] == "blocked":
        blockers.append(f"feuilleton advance blocked:{selection['reason']}")
        action = "blocked"
    status = "blocked" if blockers else ("complete" if current_episode is None else "ready")
    return {
        "status": status,
        "action": "blocked" if blockers else action,
        "ready_state": readiness,
        "current_episode": (
            _episode_summary(current_episode, current_index + 1)
            if current_episode is not None and current_index is not None
            else None
        ),
        "following_episode": (
            _episode_summary(following[1], following[0] + 1)
            if following is not None
            else None
        ),
        "completed_episode_ids": completed_episode_ids,
        "skipped_episode_ids": skipped_episode_ids,
        "pending_episode_ids": pending_episode_ids,
        "dependency_statuses": dependency_statuses,
        "required_before_next": required_before_next,
        "next_selection": selection,
        "blockers": blockers,
    }


def _transition_requested(args: Namespace) -> bool:
    return any(
        (
            _text(getattr(args, "claim_episode", None)),
            _text(getattr(args, "complete_episode", None)),
            _list(getattr(args, "evidence_refs", [])),
            _list(getattr(args, "carry_forward", [])),
            _list(getattr(args, "adaptation_history", [])),
            bool(getattr(args, "apply", False)),
        )
    )


def _advance_transition_artifact(
    artifact: dict[str, Any],
    advancement: dict[str, Any],
    args: Namespace,
    blockers: list[str],
) -> dict[str, Any] | None:
    claim_episode = _text(getattr(args, "claim_episode", None))
    complete_episode = _text(getattr(args, "complete_episode", None))
    evidence_refs = _list(getattr(args, "evidence_refs", []))
    apply = bool(getattr(args, "apply", False))

    # Apply is never a no-op success: reject it before the no-transition
    # read-only return so callers cannot mistake validation for a durable claim.
    if apply and not claim_episode and not complete_episode:
        blockers.append("feuilleton advance --apply needs --claim-episode or --complete-episode")
        return None
    if not _transition_requested(args):
        return None

    if claim_episode and complete_episode:
        blockers.append("feuilleton advance accepts exactly one of --claim-episode or --complete-episode")
        return None
    if not claim_episode and not complete_episode:
        blockers.append("feuilleton advance needs an episode transition when adding transition metadata")
        return None
    if complete_episode and not evidence_refs:
        blockers.append("feuilleton advance needs --evidence-ref when completing an episode")
        return None
    if advancement.get("blockers"):
        return None

    revised = deepcopy(artifact)
    episodes = revised.get("episodes")
    if not isinstance(episodes, list):
        blockers.append("feuilleton advance needs an episode list")
        return None

    requested_id = claim_episode or complete_episode
    requested_episode: dict[str, Any] | None = None
    for episode in episodes:
        if isinstance(episode, dict) and _text(episode.get("id")) == requested_id:
            requested_episode = episode
            break
    if requested_episode is None:
        blockers.append(f"feuilleton advance cannot find episode:{requested_id}")
        return None

    # Validation failures from the loaded artifact must never yield an
    # artifact proposal or write, even if the requested episode is present.
    if blockers:
        return None

    previous_status = _episode_status(requested_episode)
    replayed = False
    if claim_episode:
        selection = advancement.get("next_selection")
        selected_episode = selection.get("episode") if isinstance(selection, dict) else None
        selected_id = _text(selected_episode.get("id")) if isinstance(selected_episode, dict) else ""
        if previous_status == "in_progress":
            replayed = True
        elif previous_status != "planned":
            blockers.append(f"feuilleton advance can only claim a planned episode:{claim_episode}")
            return None
        elif selected_id != claim_episode:
            blockers.append(f"feuilleton advance can only claim the selected episode: {selected_id or 'none'}")
            return None
        requested_episode["status"] = "in_progress"
        transition_kind = "claim"
        next_status = "in_progress"
    else:
        if previous_status == "completed":
            replayed = True
        elif previous_status != "in_progress":
            blockers.append(f"feuilleton advance can only complete an in_progress episode:{complete_episode}")
            return None
        episodes_by_id = {
            _text(episode.get("id")): episode
            for episode in episodes
            if isinstance(episode, dict) and _text(episode.get("id"))
        }
        unfinished_dependencies = [
            dependency_id
            for dependency_id in _list(requested_episode.get("dependencies"))
            if _episode_status(episodes_by_id.get(dependency_id, {}))
            not in FEUILLETON_TERMINAL_STATUSES
        ]
        if unfinished_dependencies:
            blockers.append(
                "feuilleton advance can only complete an episode after terminal dependencies: "
                + ", ".join(unfinished_dependencies)
            )
            return None
        requested_episode["status"] = "completed"
        current_refs = requested_episode.get("evidence_refs")
        if not isinstance(current_refs, list):
            current_refs = []
            requested_episode["evidence_refs"] = current_refs
        _extend_unique(current_refs, evidence_refs)
        transition_kind = "complete"
        next_status = "completed"

    for key, argument_name in (
        ("carry_forward", "carry_forward"),
        ("adaptation_history", "adaptation_history"),
    ):
        current = revised.get(key)
        if not isinstance(current, list):
            current = []
            revised[key] = current
        _extend_unique(current, _list(getattr(args, argument_name, [])))

    revised["ready_state"] = _readiness(revised)
    revised["status"] = "ready" if revised["ready_state"]["status"] == "ready" else "draft"
    advancement["transition"] = {
        "kind": transition_kind,
        "episode_id": requested_id,
        "from_status": previous_status,
        "to_status": next_status,
        "replayed": replayed,
    }
    advancement["post_transition_selection"] = _next_selection(revised)
    return revised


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
    selection: dict[str, Any] | None = None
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
        selection = _next_selection(artifact)
        selected_episode = selection.get("episode")
        facts["feuilleton_next_episode"] = (
            _text(selected_episode.get("id")) if isinstance(selected_episode, dict) else "none"
        )
        facts["feuilleton_next_status"] = selection["status"]
        facts["feuilleton_next_reason"] = selection["reason"]

    return {
        "repo": repo,
        "artifact_path": path,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
        "selection": selection,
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
            "run feuilleton critique/revise/ready before declaring the sequence ready",
            "use a later feuilleton advance slice before moving between episodes",
        ],
        "artifact": loaded["artifact"],
        "selection": loaded["selection"],
    }


def collect_feuilleton_next(args: Namespace) -> dict[str, Any]:
    loaded = _read_feuilleton_artifact(args)
    selection = loaded["selection"]
    blockers = loaded["blockers"]
    if isinstance(selection, dict) and selection["status"] == "blocked":
        blockers.append(f"feuilleton next blocked:{selection['reason']}")
    return {
        "command": "feuilleton next",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else (selection["status"] if selection else "blocked"),
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": blockers,
        "checks": loaded["checks"] + [_check("read_only_boundary", "passed", "next command performed no writes")],
        "planned_actions": [
            "claim selection.episode through feuilleton advance --claim-episode before execution"
            if isinstance(selection, dict) and selection["status"] == "selected"
            else "inspect selection.reason before changing the queue artifact"
        ],
        "artifact": loaded["artifact"],
        "selection": selection,
    }


def collect_feuilleton_critique(args: Namespace) -> dict[str, Any]:
    loaded = _read_feuilleton_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    critique: dict[str, Any] | None = None
    if artifact is not None:
        critique = _critique(artifact)
        facts["feuilleton_weak_points"] = str(len(critique["weak_points"]))
        facts["pret_a_coder"] = critique["ready_state"]["status"]

    return {
        "command": "feuilleton critique",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "critique command performed no writes")],
        "planned_actions": [
            "apply missing episode fields with feuilleton revise",
            "run feuilleton ready before using a future advance command",
        ],
        "artifact": artifact,
        "critique": critique,
    }


def collect_feuilleton_revise(args: Namespace) -> dict[str, Any]:
    loaded = _read_feuilleton_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    revised: dict[str, Any] | None = None
    artifact_yaml: str | None = None
    if artifact is not None and not blockers:
        revised = _revise_artifact(artifact, args, blockers)
        validation = validate_artifact(revised, "feuilleton")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update({f"revised_{key}": value for key, value in validation["facts"].items()})
        facts["feuilleton_revised_ready_state"] = revised["ready_state"]["status"]
        facts["feuilleton_revised_missing"] = str(len(revised["ready_state"].get("missing", [])))
        artifact_yaml = yaml.safe_dump(revised, sort_keys=False)

    return {
        "command": "feuilleton revise",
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
            "commit the revised Feuilleton artifact only in a later explicit artifact-writing slice",
        ],
        "artifact": revised,
        "artifact_yaml": artifact_yaml,
    }


def collect_feuilleton_ready(args: Namespace) -> dict[str, Any]:
    loaded = _read_feuilleton_artifact(args)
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
            blockers.append(f"feuilleton ready missing {item}")
        checks.append(_check("pret_a_coder", "passed" if not missing else "blocked", readiness["status"]))

    return {
        "command": "feuilleton ready",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "ready" if not blockers and pret_a_coder and pret_a_coder["ready"] else "blocked",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "ready command performed no writes")],
        "planned_actions": [
            "use a later feuilleton advance command only after pret_a_coder is ready",
        ],
        "artifact": artifact,
        "pret_a_coder": pret_a_coder,
    }


def collect_feuilleton_advance(args: Namespace) -> dict[str, Any]:
    loaded = _read_feuilleton_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    advancement: dict[str, Any] | None = None
    revised: dict[str, Any] | None = None
    artifact_yaml: str | None = None
    applied = False
    if artifact is not None:
        advancement = _advance_plan(artifact)
        blockers.extend(advancement["blockers"])
        current_episode = advancement.get("current_episode")
        following_episode = advancement.get("following_episode")
        facts["feuilleton_advance_status"] = advancement["status"]
        facts["feuilleton_advance_action"] = advancement["action"]
        facts["feuilleton_current_episode"] = (
            current_episode["id"] if isinstance(current_episode, dict) else "none"
        )
        facts["feuilleton_following_episode"] = (
            following_episode["id"] if isinstance(following_episode, dict) else "none"
        )
        checks.append(
            _check(
                "feuilleton_advance",
                "blocked" if advancement["blockers"] else "passed",
                advancement["action"],
            )
        )
        revised = _advance_transition_artifact(artifact, advancement, args, blockers)
        if revised is not None and not blockers:
            validation = validate_artifact(revised, "feuilleton")
            warnings.extend(validation["warnings"])
            blockers.extend(validation["blockers"])
            checks.extend(validation["checks"])
            facts.update({f"advanced_{key}": value for key, value in validation["facts"].items()})
            facts["feuilleton_advanced_ready_state"] = revised["ready_state"]["status"]
            facts["feuilleton_advance_applied"] = "false"
            transition = advancement.get("transition")
            if isinstance(transition, dict):
                facts["feuilleton_advance_transition"] = transition["kind"]
                facts["feuilleton_advance_replayed"] = str(transition["replayed"]).lower()
            artifact_yaml = yaml.safe_dump(revised, sort_keys=False)

        if bool(getattr(args, "apply", False)) and revised is not None and not blockers:
            artifact_path = loaded.get("artifact_path")
            if not isinstance(artifact_path, Path):
                blockers.append("feuilleton advance --apply needs --file or --task")
            else:
                try:
                    artifact_path.write_text(artifact_yaml or "", encoding="utf-8")
                except OSError as exc:
                    blockers.append(f"cannot write Feuilleton artifact file {artifact_path}: {exc}")
                else:
                    applied = True
                    facts["feuilleton_advance_applied"] = "true"
                    facts["feuilleton_advance_artifact_write"] = (
                        str(artifact_path.relative_to(repo))
                        if artifact_path.is_relative_to(repo)
                        else str(artifact_path)
                    )
                    checks.append(_check("artifact_write_boundary", "passed", "wrote Feuilleton artifact only"))

    boundary_check = (
        _check("artifact_write_boundary", "passed", "wrote Feuilleton artifact only")
        if applied
        else _check("no_write_boundary", "passed", "advance command emitted a proposal only")
    )
    planned_actions = [
        "review advancement.current_episode before starting or continuing work",
        "record evidence_refs with --complete-episode and --evidence-ref after an episode completes",
        "use --apply only for the loaded Feuilleton artifact; never mutate branches, PRs, or external surfaces from advance",
    ]
    if applied:
        planned_actions = [
            "review the artifact-only episode status update",
            "run feuilleton status/ready before starting the following episode",
            "keep branch, PR, and external surface changes in separate Speculoos PR metadata steps",
        ]

    return {
        "command": "feuilleton advance",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else (advancement["status"] if advancement else "blocked"),
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + ([] if applied else [boundary_check]),
        "planned_actions": planned_actions,
        "artifact": revised if revised is not None else artifact,
        "artifact_yaml": artifact_yaml,
        "applied": applied,
        "advancement": advancement,
    }


def feuilleton_command(args: Namespace) -> int:
    command = getattr(args, "feuilleton_command", None)
    if command == "draft":
        report = collect_feuilleton_draft(args)
    elif command == "critique":
        report = collect_feuilleton_critique(args)
    elif command == "revise":
        report = collect_feuilleton_revise(args)
    elif command == "ready":
        report = collect_feuilleton_ready(args)
    elif command == "advance":
        report = collect_feuilleton_advance(args)
    elif command == "next":
        report = collect_feuilleton_next(args)
    elif command == "status":
        report = collect_feuilleton_status(args)
    else:
        report = {
            "command": "feuilleton",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["feuilleton needs a subcommand such as draft, critique, revise, ready, next, advance, or status"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
