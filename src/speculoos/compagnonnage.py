"""Read-only Compagnonnage executor-profile metadata commands."""

from __future__ import annotations

import hashlib
import re
import shutil
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from .artifacts import HEX64_RE, ID_RE
from .cockpit_evidence import read_cockpit_run_evidence, validate_cockpit_run_evidence
from .reporting import emit_report
from .status import collect_status

REQUIRED_MODES = (
    "planning",
    "implementation_handoff",
    "validation",
    "review_fix",
    "fallback",
)

COMPAGNONNAGE_MODES = (*REQUIRED_MODES, "review")

DEFAULT_COMPAGNONNAGE_FILE = ".speculoos/compagnonnage.yaml"
PERMISSION_TIERS = {"read_only", "local_command", "agent_handoff", "manual"}
SHELL_POLICIES = {"argv_only_no_shell", "no_direct_shell_from_profile", "not_applicable"}
TIMEOUT_POLICIES = {"bounded_required", "operator_managed", "not_applicable"}
AVAILABILITY_STRATEGIES = {"path_lookup", "manual", "not_applicable"}
SECRETISH_KEYS = {
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "token",
    "secret",
    "secret_ref",
    "secretref",
    "credential",
    "credentials",
    "env",
    "environment",
    "command",
    "raw_command",
    "shell_command",
    "prompt",
    "raw_prompt",
    "raw_model_output",
    "model_output",
    "host_path",
    "local_path",
}
HANDOFF_DEFAULTS = {
    "writes": False,
    "runs_commands": False,
    "stores_private_commands": False,
    "worker_output_role": "evidence",
    "merge_authority": "none",
    "publish_authority": "none",
}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _config_path(repo: Path, value: object) -> Path:
    raw = _text(value) or DEFAULT_COMPAGNONNAGE_FILE
    path = Path(raw)
    return path if path.is_absolute() else repo / path


def _display_path(repo: Path, path: Path) -> str:
    try:
        return str(path.relative_to(repo))
    except ValueError:
        return str(path)


def _secretish_key_findings(value: object, path: str = "compagnonnage") -> list[str]:
    findings: list[str] = []
    if isinstance(value, dict):
        for key, nested in value.items():
            key_text = _text(key)
            normalized = key_text.lower().replace("-", "_")
            child_path = f"{path}.{key_text}" if key_text else path
            if normalized in SECRETISH_KEYS or normalized.endswith("_token"):
                findings.append(child_path)
            findings.extend(_secretish_key_findings(nested, child_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            findings.extend(_secretish_key_findings(item, f"{path}[{index}]"))
    return findings


def _compagnon_name(args: Namespace, config: dict[str, Any]) -> str:
    return _text(getattr(args, "compagnon", None)) or _text(config.get("default_compagnon")) or "local-command"


def _validate_profile(name: str, profile: object) -> list[str]:
    blockers: list[str] = []
    if not isinstance(profile, dict):
        return [f"Compagnon {name} must be a mapping"]

    modes = _list(profile.get("modes"))
    if not modes:
        blockers.append(f"Compagnon {name} needs at least one mode")
    unsupported_modes = [mode for mode in modes if mode not in COMPAGNONNAGE_MODES]
    if unsupported_modes:
        blockers.append(f"Compagnon {name} has unsupported modes: {', '.join(unsupported_modes)}")

    boussole_profiles = _list(profile.get("compatible_boussole_profiles"))
    if not boussole_profiles:
        blockers.append(f"Compagnon {name} needs compatible_boussole_profiles")

    permission_tier = _text(profile.get("permission_tier"))
    if permission_tier not in PERMISSION_TIERS:
        blockers.append(f"Compagnon {name} has unsupported permission_tier: {permission_tier or 'missing'}")

    shell_policy = _text(profile.get("shell_policy"))
    if shell_policy not in SHELL_POLICIES:
        blockers.append(f"Compagnon {name} has unsupported shell_policy: {shell_policy or 'missing'}")

    timeout_policy = _text(profile.get("timeout_policy"))
    if timeout_policy not in TIMEOUT_POLICIES:
        blockers.append(f"Compagnon {name} has unsupported timeout_policy: {timeout_policy or 'missing'}")

    if not isinstance(profile.get("evidence"), dict):
        blockers.append(f"Compagnon {name} needs evidence mapping")

    adapter = profile.get("adapter")
    if not isinstance(adapter, dict):
        blockers.append(f"Compagnon {name} needs adapter mapping")
    else:
        if not _text(adapter.get("key")):
            blockers.append(f"Compagnon {name} adapter needs key")
        if adapter.get("committed_command_material") is not False:
            blockers.append(f"Compagnon {name} adapter committed_command_material must be false")
        availability = adapter.get("availability")
        if availability is not None:
            if not isinstance(availability, dict):
                blockers.append(f"Compagnon {name} adapter availability must be a mapping")
            else:
                strategy = _text(availability.get("strategy"))
                if strategy not in AVAILABILITY_STRATEGIES:
                    blockers.append(f"Compagnon {name} adapter availability has unsupported strategy: {strategy or 'missing'}")
                executable = _text(availability.get("executable"))
                if strategy == "path_lookup" and not executable:
                    blockers.append(f"Compagnon {name} adapter path_lookup availability needs executable")
                if executable and not re.fullmatch(r"[A-Za-z0-9._+-]+", executable):
                    blockers.append(f"Compagnon {name} adapter availability executable must be a safe program name")
                if availability.get("live_check_runs_executor") is not False:
                    blockers.append(f"Compagnon {name} adapter availability.live_check_runs_executor must be false")

    return blockers


def _validate_handoff_policy(config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    raw = config.get("handoff_policy")
    blockers: list[str] = []
    if not isinstance(raw, dict):
        return deepcopy(HANDOFF_DEFAULTS), ["Compagnonnage config needs handoff_policy mapping"]

    policy = deepcopy(HANDOFF_DEFAULTS)
    policy.update(raw)
    if policy.get("writes") is not False:
        blockers.append("Compagnonnage handoff_policy.writes must be false")
    if policy.get("runs_commands") is not False:
        blockers.append("Compagnonnage handoff_policy.runs_commands must be false")
    if policy.get("stores_private_commands") is not False:
        blockers.append("Compagnonnage handoff_policy.stores_private_commands must be false")
    if _text(policy.get("worker_output_role")) != "evidence":
        blockers.append("Compagnonnage handoff_policy.worker_output_role must be evidence")
    if _text(policy.get("merge_authority")) != "none":
        blockers.append("Compagnonnage handoff_policy.merge_authority must be none")
    if _text(policy.get("publish_authority")) != "none":
        blockers.append("Compagnonnage handoff_policy.publish_authority must be none")
    return policy, blockers


def _validate_config(config: object) -> tuple[dict[str, str], list[str], list[str], list[dict[str, str]]]:
    facts: dict[str, str] = {}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []

    if not isinstance(config, dict):
        blockers.append("Compagnonnage config must contain a mapping")
        checks.append(_check("compagnonnage_config_mapping", "blocked", "not mapping"))
        return facts, warnings, blockers, checks
    checks.append(_check("compagnonnage_config_mapping", "passed", "mapping"))

    schema_version = _text(config.get("schema_version"))
    facts["compagnonnage_schema_version"] = schema_version or "missing"
    if schema_version != "0.1":
        blockers.append("Compagnonnage config schema_version must be 0.1")
        checks.append(_check("compagnonnage_schema_version", "blocked", schema_version or "missing"))
    else:
        checks.append(_check("compagnonnage_schema_version", "passed", schema_version))

    kind = _text(config.get("kind"))
    facts["compagnonnage_kind"] = kind or "missing"
    if kind != "compagnonnage":
        blockers.append("Compagnonnage config kind must be compagnonnage")
        checks.append(_check("compagnonnage_kind", "blocked", kind or "missing"))
    else:
        checks.append(_check("compagnonnage_kind", "passed", kind))

    compagnons = config.get("compagnons")
    if not isinstance(compagnons, dict) or not compagnons:
        blockers.append("Compagnonnage config needs at least one Compagnon")
        checks.append(_check("compagnonnage_profiles", "blocked", "missing"))
    else:
        facts["compagnonnage_count"] = str(len(compagnons))
        checks.append(_check("compagnonnage_profiles", "passed", str(len(compagnons))))

    default_compagnon = _text(config.get("default_compagnon"))
    facts["compagnonnage_default"] = default_compagnon or "missing"
    if isinstance(compagnons, dict) and default_compagnon not in compagnons:
        blockers.append(f"Compagnonnage default_compagnon is not declared: {default_compagnon or 'missing'}")
        checks.append(_check("compagnonnage_default", "blocked", default_compagnon or "missing"))
    elif default_compagnon:
        checks.append(_check("compagnonnage_default", "passed", default_compagnon))

    configured_modes = _list(config.get("required_modes"))
    facts["compagnonnage_required_mode_count"] = str(len(configured_modes)) if configured_modes else "missing"
    missing_required = [mode for mode in REQUIRED_MODES if mode not in configured_modes]
    if missing_required:
        blockers.append(f"Compagnonnage required_modes missing: {', '.join(missing_required)}")
        checks.append(_check("compagnonnage_required_modes", "blocked", ", ".join(missing_required)))
    else:
        checks.append(_check("compagnonnage_required_modes", "passed", str(len(configured_modes))))

    secretish = _secretish_key_findings(config)
    if secretish:
        blockers.append(f"Compagnonnage config contains secret-bearing keys: {', '.join(secretish)}")
        checks.append(_check("compagnonnage_secret_boundary", "blocked", ", ".join(secretish)))
    else:
        checks.append(_check("compagnonnage_secret_boundary", "passed", "no secret-bearing keys"))

    _, handoff_blockers = _validate_handoff_policy(config)
    blockers.extend(handoff_blockers)
    checks.append(
        _check(
            "compagnonnage_handoff_policy",
            "blocked" if handoff_blockers else "passed",
            "no execution/write authority" if not handoff_blockers else "invalid policy",
        )
    )

    if isinstance(compagnons, dict):
        for name in sorted(str(key) for key in compagnons):
            profile_blockers = _validate_profile(name, compagnons.get(name))
            blockers.extend(profile_blockers)
            checks.append(
                _check(
                    f"compagnonnage_profile:{name}",
                    "passed" if not profile_blockers else "blocked",
                    "resolved" if not profile_blockers else "invalid",
                )
            )

    return facts, warnings, blockers, checks


def _load_compagnonnage(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    path = _config_path(repo, getattr(args, "config_file", None))
    facts["compagnonnage_file"] = _display_path(repo, path)

    config: dict[str, Any] | None = None
    if not path.exists():
        blockers.append(f"missing Compagnonnage config file: {path}")
        checks.append(_check("compagnonnage_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Compagnonnage config file {path}: {exc}")
            checks.append(_check("compagnonnage_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Compagnonnage YAML: {exc}")
            checks.append(_check("compagnonnage_yaml", "blocked", str(exc)))
        else:
            if isinstance(payload, dict):
                config = payload
                checks.append(_check("compagnonnage_file", "passed", _display_path(repo, path)))
            else:
                blockers.append("Compagnonnage config YAML must contain a mapping")
                checks.append(_check("compagnonnage_yaml_mapping", "blocked", "not mapping"))

    if config is not None:
        config_facts, config_warnings, config_blockers, config_checks = _validate_config(config)
        facts.update(config_facts)
        warnings.extend(config_warnings)
        blockers.extend(config_blockers)
        checks.extend(config_checks)

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "config": config,
    }


def _resolve_compagnon(
    config: dict[str, Any],
    name: str,
    blockers: list[str],
) -> dict[str, Any] | None:
    compagnons = config.get("compagnons")
    if not isinstance(compagnons, dict):
        blockers.append("Compagnonnage config needs a compagnons mapping")
        return None
    if name not in compagnons:
        blockers.append(f"missing Compagnon profile: {name}")
        return None

    raw_profile = compagnons[name]
    if not isinstance(raw_profile, dict):
        blockers.append(f"Compagnon profile {name} must be a mapping")
        return None

    profile = deepcopy(raw_profile)
    profile["name"] = name
    profile["description"] = _text(profile.get("description"))
    profile["modes"] = _list(profile.get("modes"))
    profile["compatible_boussole_profiles"] = _list(profile.get("compatible_boussole_profiles"))
    return profile


def collect_compagnonnage_list(args: Namespace) -> dict[str, Any]:
    loaded = _load_compagnonnage(args)
    config = loaded["config"]
    profiles: list[dict[str, Any]] = []
    if isinstance(config, dict) and isinstance(config.get("compagnons"), dict):
        for name, raw_profile in sorted(config["compagnons"].items()):
            if not isinstance(raw_profile, dict):
                continue
            profile: dict[str, Any] = {
                "name": str(name),
                "description": _text(raw_profile.get("description")),
                "permission_tier": _text(raw_profile.get("permission_tier")),
            }
            if getattr(args, "include_modes", False):
                profile["modes"] = _list(raw_profile.get("modes"))
            profiles.append(profile)

    return {
        "command": "compagnonnage list",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profiles": profiles,
        "required_modes": list(REQUIRED_MODES),
    }


def collect_compagnonnage_show(args: Namespace) -> dict[str, Any]:
    loaded = _load_compagnonnage(args)
    config = loaded["config"]
    profile = None
    if isinstance(config, dict):
        name = _compagnon_name(args, config)
        loaded["facts"]["compagnonnage_compagnon"] = name
        profile = _resolve_compagnon(config, name, loaded["blockers"])

    return {
        "command": "compagnonnage show",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profile": profile,
    }


def collect_compagnonnage_resolve(args: Namespace) -> dict[str, Any]:
    loaded = _load_compagnonnage(args)
    config = loaded["config"]
    resolution = None

    if isinstance(config, dict):
        name = _compagnon_name(args, config)
        mode = _text(getattr(args, "mode", None))
        boussole_profile = _text(getattr(args, "boussole_profile", None))
        loaded["facts"]["compagnonnage_compagnon"] = name
        loaded["facts"]["compagnonnage_mode"] = mode or "missing"
        if mode not in COMPAGNONNAGE_MODES:
            loaded["blockers"].append(
                f"Compagnonnage resolve needs one supported mode: {', '.join(COMPAGNONNAGE_MODES)}"
            )
            loaded["checks"].append(_check("compagnonnage_mode", "blocked", mode or "missing"))
        else:
            loaded["checks"].append(_check("compagnonnage_mode", "passed", mode))
            profile = _resolve_compagnon(config, name, loaded["blockers"])
            handoff_policy, handoff_blockers = _validate_handoff_policy(config)
            loaded["blockers"].extend(handoff_blockers)
            if profile is not None:
                if mode not in profile["modes"]:
                    loaded["blockers"].append(f"Compagnon {name} does not support mode {mode}")
                    loaded["checks"].append(_check("compagnonnage_mode_support", "blocked", mode))
                else:
                    loaded["checks"].append(_check("compagnonnage_mode_support", "passed", mode))

                if boussole_profile and boussole_profile not in profile["compatible_boussole_profiles"]:
                    loaded["blockers"].append(
                        f"Compagnon {name} is not compatible with Boussole profile {boussole_profile}"
                    )
                    loaded["checks"].append(_check("compagnonnage_boussole_profile", "blocked", boussole_profile))
                elif boussole_profile:
                    loaded["checks"].append(_check("compagnonnage_boussole_profile", "passed", boussole_profile))

                if not loaded["blockers"]:
                    adapter = profile.get("adapter") if isinstance(profile.get("adapter"), dict) else {}
                    resolution = {
                        "compagnon": name,
                        "mode": mode,
                        "task": _text(getattr(args, "task", None)) or None,
                        "boussole_profile": boussole_profile or None,
                        "context": _list(getattr(args, "context", [])),
                        "permission_tier": profile.get("permission_tier"),
                        "shell_policy": profile.get("shell_policy"),
                        "timeout_policy": profile.get("timeout_policy"),
                        "evidence": deepcopy(profile.get("evidence")),
                        "adapter_key": adapter.get("key"),
                        "handoff_policy": handoff_policy,
                        "execution": {
                            "writes": False,
                            "runs_commands": False,
                            "stores_private_commands": False,
                        },
                        "private_boundary": "no private command material emitted",
                    }
                    loaded["checks"].append(_check("compagnonnage_no_execution", "passed", "report only"))

    return {
        "command": "compagnonnage resolve",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "resolution": resolution,
    }


def collect_compagnonnage_detect(args: Namespace) -> dict[str, Any]:
    loaded = _load_compagnonnage(args)
    config = loaded["config"]
    detection = None

    if isinstance(config, dict):
        name = _compagnon_name(args, config)
        mode = _text(getattr(args, "mode", None))
        loaded["facts"]["compagnonnage_compagnon"] = name
        if mode:
            loaded["facts"]["compagnonnage_mode"] = mode
        profile = _resolve_compagnon(config, name, loaded["blockers"])
        if profile is not None:
            if mode and mode not in COMPAGNONNAGE_MODES:
                loaded["blockers"].append(
                    f"Compagnonnage detect needs one supported mode: {', '.join(COMPAGNONNAGE_MODES)}"
                )
                loaded["checks"].append(_check("compagnonnage_mode", "blocked", mode))
            elif mode and mode not in profile["modes"]:
                loaded["blockers"].append(f"Compagnon {name} does not support mode {mode}")
                loaded["checks"].append(_check("compagnonnage_mode_support", "blocked", mode))
            elif mode:
                loaded["checks"].append(_check("compagnonnage_mode_support", "passed", mode))

            adapter = profile.get("adapter") if isinstance(profile.get("adapter"), dict) else {}
            availability = adapter.get("availability") if isinstance(adapter.get("availability"), dict) else {}
            strategy = _text(availability.get("strategy")) or "not_applicable"
            executable = _text(availability.get("executable"))
            dry_run = bool(getattr(args, "dry_run", False))
            status = "planned" if dry_run else "unknown"
            executable_found = None

            if not loaded["blockers"]:
                if strategy == "path_lookup":
                    if not executable:
                        loaded["blockers"].append(f"Compagnon {name} path_lookup availability needs executable")
                        loaded["checks"].append(_check("compagnonnage_detect_executable", "blocked", "missing"))
                    elif dry_run:
                        loaded["checks"].append(_check("compagnonnage_detect_path_lookup", "planned", executable))
                    else:
                        executable_found = shutil.which(executable) is not None
                        status = "available" if executable_found else "unavailable"
                        loaded["checks"].append(
                            _check("compagnonnage_detect_path_lookup", "passed", f"{executable}:{status}")
                        )
                elif strategy == "manual":
                    status = "manual"
                    loaded["checks"].append(_check("compagnonnage_detect_manual", "passed", "operator supplied"))
                elif strategy == "not_applicable":
                    status = "not_applicable"
                    loaded["checks"].append(_check("compagnonnage_detect_not_applicable", "passed", name))
                else:
                    loaded["blockers"].append(f"Compagnon {name} has unsupported availability strategy: {strategy}")
                    loaded["checks"].append(_check("compagnonnage_detect_strategy", "blocked", strategy or "missing"))

            loaded["checks"].append(_check("compagnonnage_detect_no_execution", "passed", "PATH lookup only"))
            detection = {
                "compagnon": name,
                "adapter_key": adapter.get("key"),
                "mode": mode or None,
                "strategy": strategy,
                "executable": executable or None,
                "status": status,
                "executable_found": executable_found,
                "dry_run": dry_run,
                "runs_executor": False,
                "writes": False,
                "committed_command_material": False,
                "private_boundary": "no command path, prompt, transcript, or host-local details emitted",
            }
            loaded["facts"]["compagnonnage_availability_status"] = status

    return {
        "command": "compagnonnage detect",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "detection": detection,
    }


def _profiles_for_adapter(config: dict[str, Any], adapter_key: str) -> list[str]:
    compagnons = config.get("compagnons")
    if not isinstance(compagnons, dict):
        return []
    matches: list[str] = []
    for name, raw_profile in compagnons.items():
        if not isinstance(raw_profile, dict):
            continue
        adapter = raw_profile.get("adapter")
        if isinstance(adapter, dict) and _text(adapter.get("key")) == adapter_key:
            matches.append(str(name))
    return sorted(matches)


def collect_compagnonnage_verify_run(args: Namespace) -> dict[str, Any]:
    """Resolve and verify one immutable cockpit-run record without execution."""

    loaded = _load_compagnonnage(args)
    repo: Path = loaded["repo"]
    loaded["facts"].pop("repo_root", None)
    loaded["facts"]["repo"] = "."
    config = loaded["config"]
    task = _text(getattr(args, "task", None))
    mode = _text(getattr(args, "mode", None))
    evidence_value = _text(getattr(args, "run_evidence", None))
    expected_sha256 = _text(getattr(args, "expected_sha256", None))
    expected_command_sha256 = _text(getattr(args, "expected_command_sha256", None))

    if not task or not ID_RE.fullmatch(task):
        loaded["blockers"].append("--task must be a slug-safe id")
    if mode not in COMPAGNONNAGE_MODES:
        loaded["blockers"].append(
            f"Compagnonnage verify-run needs one supported mode: {', '.join(COMPAGNONNAGE_MODES)}"
        )
    if not evidence_value:
        loaded["blockers"].append("missing --run-evidence")
    if not expected_sha256 or not HEX64_RE.fullmatch(expected_sha256):
        loaded["blockers"].append("--expected-sha256 must be a 64-character lowercase hex digest")
    if expected_command_sha256 and not HEX64_RE.fullmatch(expected_command_sha256):
        loaded["blockers"].append(
            "--expected-command-sha256 must be a 64-character lowercase hex digest"
        )

    evidence_path = Path(evidence_value) if evidence_value else Path("missing")
    if evidence_value and not evidence_path.is_absolute():
        evidence_path = repo / evidence_path
    payload, raw = (
        read_cockpit_run_evidence(evidence_path, loaded["blockers"])
        if evidence_value
        else (None, b"")
    )
    run = (
        validate_cockpit_run_evidence(payload, task, loaded["blockers"])
        if payload is not None
        else {
            "valid": False,
            "run_id": "",
            "attempt": None,
            "run_status": "",
            "resumable": False,
            "executor": "",
            "resume_from_run": None,
        }
    )
    digest = hashlib.sha256(raw).hexdigest() if raw else ""
    if expected_sha256 and digest and digest != expected_sha256:
        loaded["blockers"].append("cockpit-run evidence SHA-256 does not match --expected-sha256")
    if (
        expected_command_sha256
        and run.get("command_sha256") != expected_command_sha256
    ):
        loaded["blockers"].append(
            "cockpit-run evidence command does not match declared Reprise validation"
        )

    profile: dict[str, Any] | None = None
    profile_name = ""
    adapter_matches: list[str] = []
    if isinstance(config, dict) and run["executor"]:
        requested_profile = _text(getattr(args, "compagnon", None))
        if requested_profile:
            profile_name = requested_profile
            profile = _resolve_compagnon(config, profile_name, loaded["blockers"])
        else:
            adapter_matches = _profiles_for_adapter(config, run["executor"])
            if not adapter_matches:
                loaded["blockers"].append(
                    f"no Compagnon profile matches cockpit-run executor {run['executor']}"
                )
            elif len(adapter_matches) > 1:
                loaded["blockers"].append(
                    "cockpit-run executor resolves to multiple Compagnon profiles; use --compagnon"
                )
            else:
                profile_name = adapter_matches[0]
                profile = _resolve_compagnon(config, profile_name, loaded["blockers"])

    evidence_policy: dict[str, Any] = {}
    adapter_key = ""
    if profile is not None:
        adapter = profile.get("adapter") if isinstance(profile.get("adapter"), dict) else {}
        adapter_key = _text(adapter.get("key"))
        if adapter_key != run["executor"]:
            loaded["blockers"].append(
                f"Compagnon {profile_name} adapter does not match cockpit-run executor {run['executor']}"
            )
        if mode and mode not in profile["modes"]:
            loaded["blockers"].append(f"Compagnon {profile_name} does not support mode {mode}")
        raw_evidence_policy = profile.get("evidence")
        if isinstance(raw_evidence_policy, dict):
            evidence_policy = raw_evidence_policy
        if evidence_policy.get("required") is not True:
            loaded["blockers"].append(
                f"Compagnon {profile_name} does not require structured run evidence"
            )

    verified = not loaded["blockers"]
    loaded["facts"].update(
        {
            "compagnonnage_compagnon": profile_name or "unresolved",
            "compagnonnage_mode": mode or "missing",
            "cockpit_run_id": _text(run["run_id"]) or "missing",
            "cockpit_run_executor": _text(run["executor"]) or "missing",
            "cockpit_run_status": _text(run["run_status"]) or "missing",
            "cockpit_run_evidence_sha256": digest or "missing",
            "cockpit_run_command_sha256": _text(run.get("command_sha256")) or "missing",
            "cockpit_run_source": "read-only private input",
            "cockpit_run_adapter_match_count": (
                str(len(adapter_matches))
                if not _text(getattr(args, "compagnon", None))
                else "explicit"
            ),
        }
    )
    loaded["checks"].extend(
        [
            _check(
                "cockpit_run_evidence",
                "passed" if payload is not None and run["valid"] else "blocked",
                _text(run["run_id"]) or "missing",
            ),
            _check(
                "cockpit_run_digest",
                "passed" if digest and digest == expected_sha256 else "blocked",
                digest or "missing",
            ),
            _check(
                "compagnonnage_adapter_resolution",
                "passed" if profile is not None and adapter_key == run["executor"] else "blocked",
                profile_name or "unresolved",
            ),
            _check(
                "compagnonnage_mode_support",
                "passed" if profile is not None and mode in profile["modes"] else "blocked",
                mode or "missing",
            ),
            _check("compagnonnage_verify_no_execution", "passed", "read-only evidence verification"),
            _check("private_evidence_boundary", "passed", "input path and private payload fields omitted"),
        ]
    )

    verification = {
        "verified": verified,
        "source_kind": "speculoos.cockpit-run",
        "source_schema_version": "0.2",
        "sha256": digest or None,
        "command_sha256": _text(run.get("command_sha256")) or None,
        "run_id": run["run_id"] or None,
        "attempt": run["attempt"],
        "terminal_status": run["run_status"] or None,
        "resumable": run["resumable"] if isinstance(run["resumable"], bool) else None,
        "resume_from_run": run["resume_from_run"],
        "executor": run["executor"] or None,
        "compagnon": profile_name or None,
        "mode": mode or None,
        "permission_tier": profile.get("permission_tier") if profile is not None else None,
        "evidence_policy": {
            "required": evidence_policy.get("required") is True,
            "structured_report": _text(evidence_policy.get("structured_report")) or None,
            "changed_files": _text(evidence_policy.get("changed_files")) or None,
        },
        "worker_authority": {
            "merge": False,
            "publish": False,
            "output_role": "evidence",
        },
        "execution": {
            "runs_executor": False,
            "writes": False,
        },
        "private_boundary": "argv, changed files, output, evidence path, and host details omitted",
    }

    return {
        "command": "compagnonnage verify-run",
        "repo": ".",
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "verified" if verified else "blocked",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "verification": verification,
    }


def compagnonnage_command(args: Namespace) -> int:
    action = getattr(args, "compagnonnage_command", None)
    if action == "list":
        report = collect_compagnonnage_list(args)
    elif action == "show":
        report = collect_compagnonnage_show(args)
    elif action == "resolve":
        report = collect_compagnonnage_resolve(args)
    elif action == "detect":
        report = collect_compagnonnage_detect(args)
    elif action == "verify-run":
        report = collect_compagnonnage_verify_run(args)
    else:
        report = {
            "command": "compagnonnage",
            "repo": ".",
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": [
                "compagnonnage command needs a subcommand such as list, show, resolve, detect, or verify-run"
            ],
            "checks": [_check("compagnonnage_subcommand", "blocked", "missing")],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
