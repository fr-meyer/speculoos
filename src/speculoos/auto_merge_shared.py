"""Shared helpers for read-only auto-merge reporting."""

from __future__ import annotations

from typing import Any

MERGE_ACTOR_ROLE = "merge_actor"
HARD_DENY_BASE_REFS = {"main", "master"}
USER_LANE_ACTORS = {"user_api", "human_web"}


def check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def bool_value(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def int_value(value: Any) -> int | None:
    try:
        text = str(value).strip()
        return int(text) if text else None
    except (TypeError, ValueError):
        return None


def auto_merge_config(policy: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    actor = str((policy or {}).get("merge_actor", ""))
    raw = (policy or {}).get("auto_merge")
    if raw is None:
        return {
            "enabled": False,
            "delete_branch": False,
            "delete_branch_after_merge": False,
            "actor": actor,
        }, []
    if isinstance(raw, bool):
        return {
            "enabled": raw,
            "delete_branch": False,
            "delete_branch_after_merge": False,
            "actor": actor,
        }, []
    if not isinstance(raw, dict):
        return {
            "enabled": False,
            "delete_branch": False,
            "delete_branch_after_merge": False,
            "actor": actor,
        }, ["branch policy auto_merge must be an object or boolean"]
    blockers: list[str] = []
    for key in ("enabled", "delete_branch", "delete_branch_after_merge"):
        if key in raw and not isinstance(raw.get(key), bool):
            blockers.append(f"branch policy auto_merge.{key} must be a boolean")
    legacy_delete = raw.get("delete_branch")
    explicit_delete = raw.get("delete_branch_after_merge")
    if isinstance(legacy_delete, bool) and isinstance(explicit_delete, bool) and legacy_delete != explicit_delete:
        blockers.append("auto_merge delete_branch and delete_branch_after_merge disagree")
    delete_branch_after_merge = bool_value(explicit_delete, bool_value(legacy_delete))
    return {
        "enabled": bool_value(raw.get("enabled")),
        "delete_branch": delete_branch_after_merge,
        "delete_branch_after_merge": delete_branch_after_merge,
        "actor": str(raw.get("actor") or actor),
    }, blockers


def stable_or_protected_ref(ref: str) -> bool:
    return ref in {"dev", "main", "master", "stable", "production"} or ref.startswith(
        ("release/", "stable/", "production/", "hotfix/")
    )


def release_like_base(base_ref: str) -> bool:
    return base_ref in HARD_DENY_BASE_REFS or base_ref.startswith("release/")


def source_named(sources: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next((item for item in sources if str(item.get("name", "")).strip() == name), {})


def blocking_finding_count(source: dict[str, Any]) -> int | None:
    return int_value(source.get("blocking_findings_count", source.get("blocking_finding_count")))
