"""Actor profile selection reports."""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status

ACTORS_FILE = ".speculoos/actors.json"


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def load_actor_profiles(repo: Path) -> tuple[dict[str, Any] | None, str | None]:
    path = repo / ACTORS_FILE
    if not path.exists():
        return None, f"missing {ACTORS_FILE}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return None, f"invalid {ACTORS_FILE}: {exc}"
    if not isinstance(data, dict):
        return None, f"{ACTORS_FILE} must contain an object"
    if not isinstance(data.get("defaults"), dict) or not isinstance(data.get("profiles"), dict):
        return None, f"{ACTORS_FILE} needs defaults and profiles objects"
    return data, None


def collect_actors(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    data, error = load_actor_profiles(repo)
    if error:
        blockers.append(error)
        checks.append(_check("actor_profiles_file", "blocked", error))
        data = {"defaults": {}, "profiles": {}}
    else:
        checks.append(_check("actor_profiles_file", "passed", ACTORS_FILE))

    defaults = data["defaults"]
    profiles = data["profiles"]
    action = args.action or "list"
    facts["actor_action"] = action
    facts["actor_profile_count"] = str(len(profiles))

    selected_profile: dict[str, Any] | None = None
    profile_name = args.profile
    role = args.role

    if action == "show":
        if not profile_name:
            blockers.append("show needs --profile")
        elif profile_name not in profiles:
            blockers.append(f"unknown actor profile: {profile_name}")
        else:
            selected_profile = profiles[profile_name]
            facts["actor_profile"] = profile_name

    if action == "select":
        if not role:
            blockers.append("select needs --role")
        elif role not in defaults and not profile_name:
            blockers.append(f"no default profile configured for role: {role}")
        profile_name = profile_name or (str(defaults.get(role)) if role else None)
        if profile_name and profile_name not in profiles:
            blockers.append(f"unknown actor profile: {profile_name}")
        elif profile_name:
            selected_profile = profiles[profile_name]
            profile_roles = selected_profile.get("roles", [])
            if role and role not in profile_roles:
                blockers.append(f"profile {profile_name} does not support role {role}")
            facts["actor_role"] = role or ""
            facts["actor_profile"] = profile_name
            if selected_profile.get("credential_location") == "private_host_config":
                warnings.append("live execution requires private host config; no credential setup was performed")

    return {
        "command": "actors",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "defaults": defaults,
        "profiles": profiles if action == "list" else {},
        "selection": {
            "role": role,
            "profile": profile_name,
            "details": selected_profile or {},
            "dry_run_boundary": "no writes performed",
        }
        if action in {"show", "select"}
        else {},
    }


def actors_command(args: Namespace) -> int:
    report = collect_actors(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
