"""Read-only auth lane status reports."""

from __future__ import annotations

import json
import subprocess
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


def _safe_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _broker_user_token_status(args: Namespace) -> tuple[dict[str, Any] | None, str | None]:
    command = [args.broker_command, "user-token-status", "--json"]
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker user-token-status failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker user-token-status failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker user-token-status returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker user-token-status JSON must be an object"
    return payload, None


def _broker_availability(payload: dict[str, Any]) -> str:
    if payload.get("authorized") is not True:
        return "not_configured"
    seconds_remaining = _safe_int(payload.get("seconds_remaining"))
    refresh_seconds_remaining = _safe_int(payload.get("refresh_seconds_remaining"))
    if seconds_remaining is not None and seconds_remaining > 0:
        return "available"
    if refresh_seconds_remaining is not None and refresh_seconds_remaining > 0:
        return "expired_refresh_available"
    return "expired"


def _sanitized_broker_status(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "authorized",
        "login",
        "user_id",
        "token_type",
        "expires_at",
        "seconds_remaining",
        "refresh_token_expires_at",
        "refresh_seconds_remaining",
    }
    return {key: value for key, value in payload.items() if key in allowed}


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
            "broker_status_check": "not-requested",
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
            if getattr(args, "broker_status_check", False):
                facts["auth_availability"] = "broker-status-requested"
                warnings.append("private host config is inspected only by broker user-token-status")
            else:
                facts["auth_availability"] = "private-host-config-not-checked"
                warnings.append("private host config was not inspected")
            warnings.append("fresh approval is required before auth setup, device flow, token minting, or live merge")
        else:
            facts["auth_availability"] = str(selected_profile.get("status", "unknown"))

    checks.extend(
        [
            _check("credential_lookup_boundary", "passed", "no credential lookup performed"),
            _check("device_flow_boundary", "passed", "no device flow performed"),
            _check("token_boundary", "passed", "no token value minted, refreshed, read, or printed"),
            _check("merge_boundary", "passed", "no merge execution performed"),
            _check(
                "broker_boundary",
                "passed",
                (
                    "broker user-token-status only"
                    if getattr(args, "broker_status_check", False)
                    else "broker status shape reported without calling broker"
                ),
            ),
        ]
    )

    broker_status: dict[str, Any] = {}
    if getattr(args, "broker_status_check", False):
        payload, broker_error = _broker_user_token_status(args)
        facts["broker_status_check"] = "requested"
        if broker_error:
            blockers.append(broker_error)
            checks.append(_check("broker_user_token_status", "blocked", broker_error))
        else:
            broker_status = _sanitized_broker_status(payload or {})
            availability = _broker_availability(payload or {})
            facts.update(
                {
                    "broker_probe": "performed",
                    "auth_availability": availability,
                    "broker_user_api_availability": availability,
                    "broker_user_api_login": str(broker_status.get("login") or "unknown"),
                    "broker_user_api_token_seconds_remaining": str(
                        broker_status.get("seconds_remaining", "unknown")
                    ),
                    "broker_user_api_refresh_seconds_remaining": str(
                        broker_status.get("refresh_seconds_remaining", "unknown")
                    ),
                }
            )
            checks.append(_check("broker_user_token_status", "passed", availability))
            checks.append(_check("broker_status_sanitization", "passed", "secret values and host paths omitted"))
            if availability == "expired_refresh_available":
                warnings.append("broker reports expired user_api access token with refresh window available")
                warnings.append("token refresh still requires a separate explicit approval gate")
            elif availability == "expired":
                warnings.append("broker reports expired user_api token and no refresh availability")
            elif availability == "not_configured":
                warnings.append("broker reports user_api token is not configured")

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
        "broker_status": broker_status,
    }


def auth_command(args: Namespace) -> int:
    report = collect_auth_status(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
