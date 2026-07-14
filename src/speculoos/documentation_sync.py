"""Documentation-sync helpers shared by validation and publish checks."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any


def _as_posix(path: str) -> str:
    return str(PurePosixPath(path.replace("\\", "/")))


def _is_user_facing_doc(path: str) -> bool:
    normalized = _as_posix(path)
    return normalized == "README.md" or normalized.startswith("docs/")


def _is_public_surface(path: str) -> bool:
    normalized = _as_posix(path)
    if _is_user_facing_doc(normalized):
        return True
    return (
        normalized.startswith("src/speculoos/")
        or normalized.startswith("tests/")
        or normalized.startswith(".speculoos/tasks/")
        or normalized
        in {
            ".speculoos/manifest.yaml",
            ".speculoos/publish-policy.yaml",
            ".speculoos/surfaces/github.yaml",
            ".speculoos/surfaces/vibe-kanban.yaml",
        }
    )


def classify_documentation_sync_paths(paths: list[str]) -> tuple[list[str], list[str]]:
    public_surface_files = sorted(path for path in {_as_posix(item) for item in paths} if _is_public_surface(path))
    user_facing_docs = sorted(path for path in public_surface_files if _is_user_facing_doc(path))
    return public_surface_files, user_facing_docs


def parse_documentation_impact(task_payload: dict[str, Any]) -> tuple[str | None, str | None, list[str]]:
    impact = task_payload.get("documentation_impact")
    if impact is None:
        return None, None, []
    if not isinstance(impact, dict):
        return None, None, ["documentation_impact must be a mapping"]

    raw_status = impact.get("status")
    status = str(raw_status).strip().lower() if raw_status is not None else None
    raw_rationale = impact.get("rationale")
    rationale = str(raw_rationale).strip() if raw_rationale is not None else None

    errors: list[str] = []
    if status == "none" and not rationale:
        errors.append("documentation_impact.status none requires documentation_impact.rationale")
    return status, rationale, errors
