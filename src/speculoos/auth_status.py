"""Read-only auth lane status reports."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from typing import Any

from .actors import ACTORS_FILE, load_actor_profiles
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _sanitized_profile(profile: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "kind",
        "roles",
        "status",
        "credential_location",
        "requires_explicit_approval",
        "secrets_in_repo",
        "attribution",
        "live_execution_status",
        "required_live_checks",
    }
    return {key: value for key, value in profile.items() if key in allowed}


def collect_auth_status(args: Namespace) -> dict[str, Any]:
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
    role = args.role or "merge_actor"
    actor_source = "argument" if not _blank(args.actor) else f"defaults.{role}"
    actor_name = str(args.actor).strip() if not _blank(args.actor) else str(defaults.get(role, "")).strip()
    selected_profile: dict[str, Any] = {}

    facts.update(
        {
            "auth_action": args.auth_action,
            "auth_role": role,
            "auth_actor": actor_name or "unknown",
            "auth_actor_source": actor_source,
            "credential_lookup": "not-performed",
            "device_flow": "not-performed",
            "token_mint": "not-performed",
            "merge_execution": "not-performed",
            "write_boundary": "no writes performed",
            "broker_command": args.broker_command,
            "broker_repo": args.broker_repo or "not-supplied",
            "broker_probe": "not-performed",
        }
    )

    if args.auth_action != "status":
        blockers.append(f"unsupported auth action: {args.auth_action}")
        checks.append(_check("auth_action", "blocked", str(args.auth_action)))
    else:
        checks.append(_check("auth_action", "passed", "status"))

    if not actor_name:
        message = f"auth status needs --actor or defaults.{role}"
        blockers.append(message)
        checks.append(_check("auth_actor_profile", "blocked", message))
    elif actor_name not in profiles:
        message = f"unknown actor profile: {actor_name}"
        blockers.append(message)
        checks.append(_check("auth_actor_profile", "blocked", message))
    else:
        profile = profiles[actor_name]
        selected_profile = profile if isinstance(profile, dict) else {}
        profile_roles = selected_profile.get("roles", [])
        facts["auth_kind"] = str(selected_profile.get("kind", "unknown"))
        facts["auth_profile_status"] = str(selected_profile.get("status", "unknown"))
        facts["credential_location"] = str(selected_profile.get("credential_location", "unknown"))

        if role not in profile_roles:
            message = f"profile {actor_name} does not support role {role}"
            blockers.append(message)
            checks.append(_check("auth_actor_profile", "blocked", message))
        else:
            checks.append(_check("auth_actor_profile", "passed", actor_name))

        if selected_profile.get("credential_location") == "private_host_config":
            facts["auth_availability"] = "private-host-config-not-checked"
            warnings.append("private host config was not inspected")
            warnings.append("fresh approval is required before auth setup, device flow, token minting, or live merge")
        else:
            facts["auth_availability"] = str(selected_profile.get("status", "unknown"))

    checks.extend(
        [
            _check("credential_lookup_boundary", "passed", "no credential lookup performed"),
            _check("device_flow_boundary", "passed", "no device flow performed"),
            _check("token_boundary", "passed", "no token minted or read"),
            _check("merge_boundary", "passed", "no merge execution performed"),
            _check("broker_boundary", "passed", "broker status shape reported without calling broker"),
        ]
    )

    return {
        "command": "auth",
        "auth_action": args.auth_action,
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "selection": {
            "role": role,
            "actor": actor_name or None,
            "profile": _sanitized_profile(selected_profile),
        },
    }


def auth_command(args: Namespace) -> int:
    report = collect_auth_status(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
