"""Read-only Boussole model-profile metadata commands."""

from __future__ import annotations

import json
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from .reporting import emit_report
from .status import collect_status

BOUSSOLE_STEPS = (
    "orchestration",
    "planning",
    "critique",
    "review",
    "verification",
    "summarization",
    "implementation_handoff",
    "fallback",
)

DEFAULT_BOUSSOLE_FILE = ".speculoos/boussole.yaml"
PROFILE_MODES = {"profile", "custom-profile", "single-model", "advisory"}
EVIDENCE_KIND = "boussole_runtime_evidence"
EVIDENCE_SCHEMA_VERSION = "0.1"
EVIDENCE_SOURCE_KIND = "boussole-runtime-evidence.v1"
EVIDENCE_SUMMARY_FIELDS = (
    "schema_version",
    "kind",
    "source",
    "task",
    "step",
    "profile",
    "route_class",
    "capability",
    "executor",
    "model_id",
)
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
    raw = _text(value) or DEFAULT_BOUSSOLE_FILE
    path = Path(raw)
    return path if path.is_absolute() else repo / path


def _evidence_path(repo: Path, value: object) -> Path | None:
    raw = _text(value)
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else repo / path


def _display_path(repo: Path, path: Path) -> str:
    try:
        return str(path.relative_to(repo))
    except ValueError:
        return str(path)


def _secretish_key_findings(value: object, path: str = "boussole") -> list[str]:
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


def _strict_contract(profile_name: str, policy: dict[str, Any]) -> dict[str, Any]:
    raw_contract = policy.get("strict_contract")
    if not isinstance(raw_contract, dict):
        raw_contract = {}
    required_route_class = (
        _text(raw_contract.get("required_route_class"))
        or _text(raw_contract.get("route_class"))
        or _text(policy.get("route_class"))
        or _text(policy.get("route_policy"))
    )
    allowed_sources = _list(raw_contract.get("allowed_evidence_sources"))
    if not allowed_sources and raw_contract:
        allowed_sources = [EVIDENCE_SOURCE_KIND]
    return {
        "evidence_required": raw_contract.get("evidence_required") is True,
        "required_profile": _text(raw_contract.get("required_profile")) or profile_name,
        "required_route_class": required_route_class or None,
        "required_capability": _text(raw_contract.get("required_capability")) or None,
        "required_executor": _text(raw_contract.get("required_executor")) or None,
        "allowed_evidence_sources": allowed_sources,
        "source": "policy.strict_contract" if raw_contract else "default",
    }


def _load_evidence(
    path: Path,
    repo: Path | None = None,
) -> tuple[dict[str, Any] | None, list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        blockers.append(f"cannot read Boussole evidence file {path}: {exc}")
        checks.append(_check("boussole_evidence_file", "blocked", str(exc)))
        return None, blockers, checks
    except json.JSONDecodeError as exc:
        blockers.append(f"invalid Boussole evidence JSON: {exc}")
        checks.append(_check("boussole_evidence_json", "blocked", str(exc)))
        return None, blockers, checks
    if not isinstance(payload, dict):
        blockers.append("Boussole evidence JSON must contain a mapping")
        checks.append(_check("boussole_evidence_mapping", "blocked", "not mapping"))
        return None, blockers, checks
    checks.append(_check("boussole_evidence_file", "passed", _display_path(repo, path) if repo else str(path)))
    return payload, blockers, checks


def _evidence_summary(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    if evidence is None:
        return None
    return {field: evidence.get(field) for field in EVIDENCE_SUMMARY_FIELDS if field in evidence}


def _merge_step_maps(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            step = dict(merged[key])
            step.update(value)
            merged[key] = step
        else:
            merged[key] = deepcopy(value)
    return merged


def _profile_name(args: Namespace, config: dict[str, Any]) -> str:
    return _text(getattr(args, "profile", None)) or _text(config.get("default_profile")) or "balanced"


def _resolve_profile(
    config: dict[str, Any],
    name: str,
    blockers: list[str],
    stack: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    profiles = config.get("profiles")
    if not isinstance(profiles, dict):
        blockers.append("boussole config needs a profiles mapping")
        return None
    if name not in profiles:
        blockers.append(f"missing Boussole profile: {name}")
        return None
    if name in stack:
        blockers.append(f"Boussole profile inheritance cycle: {' -> '.join((*stack, name))}")
        return None

    raw_profile = profiles[name]
    if not isinstance(raw_profile, dict):
        blockers.append(f"Boussole profile {name} must be a mapping")
        return None

    mode = _text(raw_profile.get("mode")) or "profile"
    if mode not in PROFILE_MODES:
        blockers.append(f"Boussole profile {name} has unsupported mode: {mode}")
        return None

    source_profiles = [name]
    steps: dict[str, Any] = {}
    inherited_name = _text(raw_profile.get("inherits"))
    if inherited_name:
        inherited = _resolve_profile(config, inherited_name, blockers, (*stack, name))
        if inherited is None:
            return None
        steps = deepcopy(inherited.get("steps", {}))
        source_profiles = list(inherited.get("source_profiles", [])) + [name]

    if mode == "single-model":
        single_model = raw_profile.get("single_model")
        if not isinstance(single_model, dict):
            blockers.append(f"Boussole single-model profile {name} needs single_model mapping")
            single_model = {}
        steps = {step: deepcopy(single_model) for step in BOUSSOLE_STEPS}

    raw_steps = raw_profile.get("steps")
    if isinstance(raw_steps, dict):
        steps = _merge_step_maps(steps, raw_steps)
    elif raw_steps is not None:
        blockers.append(f"Boussole profile {name} steps must be a mapping")

    overrides = raw_profile.get("overrides")
    if isinstance(overrides, dict):
        steps = _merge_step_maps(steps, overrides)
    elif overrides is not None:
        blockers.append(f"Boussole profile {name} overrides must be a mapping")

    if mode == "advisory":
        for step in BOUSSOLE_STEPS:
            policy = steps.get(step)
            if isinstance(policy, dict):
                policy = dict(policy)
            else:
                policy = {}
            policy.setdefault("advisory", True)
            policy.setdefault("advisory_provider", "model-a-la-carte")
            steps[step] = policy

    missing_steps = [step for step in BOUSSOLE_STEPS if step not in steps]
    if missing_steps:
        blockers.append(f"Boussole profile {name} missing step policies: {', '.join(missing_steps)}")

    return {
        "name": name,
        "mode": mode,
        "inherits": inherited_name or None,
        "description": _text(raw_profile.get("description")),
        "steps": steps,
        "source_profiles": source_profiles,
    }


def _validate_config(config: object) -> tuple[dict[str, str], list[str], list[str], list[dict[str, str]]]:
    facts: dict[str, str] = {}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []

    if not isinstance(config, dict):
        blockers.append("Boussole config must contain a mapping")
        checks.append(_check("boussole_config_mapping", "blocked", "not mapping"))
        return facts, warnings, blockers, checks
    checks.append(_check("boussole_config_mapping", "passed", "mapping"))

    schema_version = _text(config.get("schema_version"))
    facts["boussole_schema_version"] = schema_version or "missing"
    if schema_version != "0.1":
        blockers.append("Boussole config schema_version must be 0.1")
        checks.append(_check("boussole_schema_version", "blocked", schema_version or "missing"))
    else:
        checks.append(_check("boussole_schema_version", "passed", schema_version))

    kind = _text(config.get("kind"))
    facts["boussole_kind"] = kind or "missing"
    if kind != "boussole":
        blockers.append("Boussole config kind must be boussole")
        checks.append(_check("boussole_kind", "blocked", kind or "missing"))
    else:
        checks.append(_check("boussole_kind", "passed", kind))

    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        blockers.append("Boussole config needs at least one profile")
        checks.append(_check("boussole_profiles", "blocked", "missing"))
    else:
        facts["boussole_profile_count"] = str(len(profiles))
        checks.append(_check("boussole_profiles", "passed", str(len(profiles))))

    default_profile = _text(config.get("default_profile"))
    facts["boussole_default_profile"] = default_profile or "missing"
    if isinstance(profiles, dict) and default_profile not in profiles:
        blockers.append(f"Boussole default_profile is not declared: {default_profile or 'missing'}")
        checks.append(_check("boussole_default_profile", "blocked", default_profile or "missing"))
    elif default_profile:
        checks.append(_check("boussole_default_profile", "passed", default_profile))

    configured_steps = _list(config.get("required_steps"))
    facts["boussole_required_step_count"] = str(len(configured_steps)) if configured_steps else "missing"
    missing_required = [step for step in BOUSSOLE_STEPS if step not in configured_steps]
    if missing_required:
        blockers.append(f"Boussole required_steps missing: {', '.join(missing_required)}")
        checks.append(_check("boussole_required_steps", "blocked", ", ".join(missing_required)))
    else:
        checks.append(_check("boussole_required_steps", "passed", str(len(configured_steps))))

    secretish = _secretish_key_findings(config)
    if secretish:
        blockers.append(f"Boussole config contains secret-bearing keys: {', '.join(secretish)}")
        checks.append(_check("boussole_secret_boundary", "blocked", ", ".join(secretish)))
    else:
        checks.append(_check("boussole_secret_boundary", "passed", "no secret-bearing keys"))

    bridge = config.get("advisory_bridge")
    bridge_blockers: list[str] = []
    if not isinstance(bridge, dict):
        bridge_blockers.append("Boussole config needs advisory_bridge mapping")
    else:
        facts["boussole_advisory_provider"] = _text(bridge.get("provider")) or "missing"
        facts["boussole_advisory_mode"] = _text(bridge.get("mode")) or "missing"
        if _text(bridge.get("provider")) != "model-a-la-carte":
            bridge_blockers.append("Boussole advisory_bridge.provider must be model-a-la-carte")
        if _text(bridge.get("mode")) != "no-secret-advisory":
            bridge_blockers.append("Boussole advisory_bridge.mode must be no-secret-advisory")
        if bridge.get("writes") is not False:
            bridge_blockers.append("Boussole advisory_bridge.writes must be false")
    blockers.extend(bridge_blockers)
    checks.append(
        _check(
            "boussole_advisory_bridge",
            "blocked" if bridge_blockers else "passed",
            "invalid bridge" if bridge_blockers else "model-a-la-carte shape only",
        )
    )

    if isinstance(profiles, dict):
        for name in sorted(str(key) for key in profiles):
            profile_blockers: list[str] = []
            resolved = _resolve_profile(config, name, profile_blockers)
            if resolved is not None:
                for step, policy in resolved.get("steps", {}).items():
                    if not isinstance(policy, dict):
                        continue
                    contract = policy.get("strict_contract")
                    if contract is None:
                        continue
                    if not isinstance(contract, dict):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} strict_contract must be a mapping"
                        )
                        continue
                    if "evidence_required" in contract and not isinstance(contract.get("evidence_required"), bool):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} strict_contract.evidence_required must be boolean"
                        )
                    if "allowed_evidence_sources" in contract and not _list(contract.get("allowed_evidence_sources")):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} strict_contract.allowed_evidence_sources must be a non-empty list"
                        )
            blockers.extend(profile_blockers)
            checks.append(
                _check(
                    f"boussole_profile:{name}",
                    "passed" if not profile_blockers else "blocked",
                    "resolved" if resolved else "invalid",
                )
            )

    return facts, warnings, blockers, checks


def _load_boussole(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    path = _config_path(repo, getattr(args, "config_file", None))
    facts["boussole_file"] = _display_path(repo, path)

    config: dict[str, Any] | None = None
    if not path.exists():
        blockers.append(f"missing Boussole config file: {path}")
        checks.append(_check("boussole_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Boussole config file {path}: {exc}")
            checks.append(_check("boussole_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Boussole YAML: {exc}")
            checks.append(_check("boussole_yaml", "blocked", str(exc)))
        else:
            if isinstance(payload, dict):
                config = payload
                checks.append(_check("boussole_file", "passed", _display_path(repo, path)))
            else:
                blockers.append("Boussole config YAML must contain a mapping")
                checks.append(_check("boussole_yaml_mapping", "blocked", "not mapping"))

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


def _advisory_request(
    config: dict[str, Any],
    profile: str,
    step: str,
    policy: dict[str, Any],
    args: Namespace,
) -> dict[str, Any]:
    bridge = config.get("advisory_bridge")
    bridge = bridge if isinstance(bridge, dict) else {}
    profiles = config.get("profiles")
    candidate_profiles = sorted(str(key) for key in profiles) if isinstance(profiles, dict) else []
    return {
        "provider": "model-a-la-carte",
        "mode": "no-secret-advisory",
        "writes": False,
        "status": "shape_only",
        "profile": profile,
        "step": step,
        "task": _text(getattr(args, "task", None)) or None,
        "context": _list(getattr(args, "context", [])),
        "candidate_profiles": candidate_profiles,
        "requested_fields": _list(bridge.get("request_fields")),
        "expected_fields": _list(bridge.get("response_fields")),
        "constraints": {
            "policy": deepcopy(policy),
            "secret_boundary": "do not include credentials or private runtime identifiers",
            "write_boundary": "advisory only; do not change committed metadata or runtime routes",
        },
    }


def collect_boussole_list(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    profiles: list[dict[str, Any]] = []
    if isinstance(config, dict) and isinstance(config.get("profiles"), dict):
        for name, raw_profile in sorted(config["profiles"].items()):
            if not isinstance(raw_profile, dict):
                continue
            profile: dict[str, Any] = {
                "name": str(name),
                "mode": _text(raw_profile.get("mode")) or "profile",
                "description": _text(raw_profile.get("description")),
            }
            if getattr(args, "include_steps", False):
                profile_blockers: list[str] = []
                resolved = _resolve_profile(config, str(name), profile_blockers)
                steps = resolved.get("steps", {}) if resolved else raw_profile.get("steps", {})
                profile["steps"] = sorted(str(step) for step in steps if str(step))
            profiles.append(profile)

    return {
        "command": "boussole list",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profiles": profiles,
        "required_steps": list(BOUSSOLE_STEPS),
    }


def collect_boussole_show(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    profile = None
    if isinstance(config, dict):
        name = _profile_name(args, config)
        loaded["facts"]["boussole_profile"] = name
        profile = _resolve_profile(config, name, loaded["blockers"])

    return {
        "command": "boussole show",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profile": profile,
    }


def collect_boussole_resolve(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    resolution = None
    advisory = None

    if isinstance(config, dict):
        name = _profile_name(args, config)
        step = _text(getattr(args, "step", None))
        loaded["facts"]["boussole_profile"] = name
        loaded["facts"]["boussole_step"] = step or "missing"
        if step not in BOUSSOLE_STEPS:
            loaded["blockers"].append(f"Boussole resolve needs one supported step: {', '.join(BOUSSOLE_STEPS)}")
            loaded["checks"].append(_check("boussole_step", "blocked", step or "missing"))
        else:
            loaded["checks"].append(_check("boussole_step", "passed", step))
            profile = _resolve_profile(config, name, loaded["blockers"])
            if profile is not None:
                policy = profile.get("steps", {}).get(step)
                if not isinstance(policy, dict):
                    loaded["blockers"].append(f"Boussole profile {name} has no mapping policy for step {step}")
                    loaded["checks"].append(_check("boussole_step_policy", "blocked", step))
                else:
                    resolution = {
                        "profile": name,
                        "mode": profile["mode"],
                        "step": step,
                        "policy": deepcopy(policy),
                        "strict_contract": _strict_contract(name, policy),
                        "source_profiles": profile.get("source_profiles", []),
                    }
                    wants_advisory = bool(getattr(args, "advisory", False)) or bool(policy.get("advisory"))
                    if wants_advisory:
                        advisory = _advisory_request(config, name, step, policy, args)
                        resolution["advisory_request"] = advisory
                    loaded["checks"].append(_check("boussole_step_policy", "passed", step))

    return {
        "command": "boussole resolve",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "resolution": resolution,
        "advisory_request": advisory,
    }


def collect_boussole_evidence_check(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    contract = None
    evidence = None
    evidence_file = None
    profile = None

    if isinstance(config, dict):
        name = _profile_name(args, config)
        step = _text(getattr(args, "step", None))
        task = _text(getattr(args, "task", None))
        loaded["facts"]["boussole_profile"] = name
        loaded["facts"]["boussole_step"] = step or "missing"
        loaded["facts"]["boussole_task"] = task or "none"
        if step not in BOUSSOLE_STEPS:
            loaded["blockers"].append(
                f"Boussole evidence-check needs one supported step: {', '.join(BOUSSOLE_STEPS)}"
            )
            loaded["checks"].append(_check("boussole_step", "blocked", step or "missing"))
        else:
            loaded["checks"].append(_check("boussole_step", "passed", step))
            profile = _resolve_profile(config, name, loaded["blockers"])
            if profile is not None:
                policy = profile.get("steps", {}).get(step)
                if not isinstance(policy, dict):
                    loaded["blockers"].append(f"Boussole profile {name} has no mapping policy for step {step}")
                    loaded["checks"].append(_check("boussole_step_policy", "blocked", step))
                else:
                    loaded["checks"].append(_check("boussole_step_policy", "passed", step))
                    contract = _strict_contract(name, policy)
                    evidence_file = _evidence_path(loaded["repo"], getattr(args, "evidence_file", None))
                    loaded["facts"]["boussole_evidence_file"] = (
                        _display_path(loaded["repo"], evidence_file) if evidence_file else "missing"
                    )
                    if evidence_file is None:
                        if contract["evidence_required"]:
                            loaded["blockers"].append(
                                f"Boussole strict contract for {name}/{step} requires runtime evidence"
                            )
                            loaded["checks"].append(_check("boussole_evidence_required", "blocked", "missing"))
                        else:
                            loaded["checks"].append(_check("boussole_evidence_required", "passed", "not required"))
                    else:
                        evidence, evidence_blockers, evidence_checks = _load_evidence(evidence_file, loaded["repo"])
                        loaded["blockers"].extend(evidence_blockers)
                        loaded["checks"].extend(evidence_checks)
                        if evidence is not None:
                            evidence_secretish = _secretish_key_findings(evidence, "boussole_evidence")
                            if evidence_secretish:
                                loaded["blockers"].append(
                                    "Boussole evidence contains secret-bearing keys: "
                                    + ", ".join(evidence_secretish)
                                )
                                loaded["checks"].append(
                                    _check("boussole_evidence_secret_boundary", "blocked", ", ".join(evidence_secretish))
                                )
                            else:
                                loaded["checks"].append(
                                    _check("boussole_evidence_secret_boundary", "passed", "no secret-bearing keys")
                                )

                            schema_version = _text(evidence.get("schema_version"))
                            kind = _text(evidence.get("kind"))
                            source = _text(evidence.get("source"))
                            evidence_profile = _text(evidence.get("profile"))
                            evidence_step = _text(evidence.get("step"))
                            evidence_route = _text(evidence.get("route_class"))
                            evidence_capability = _text(evidence.get("capability"))
                            evidence_executor = _text(evidence.get("executor"))
                            evidence_task = _text(evidence.get("task"))

                            expected_profile = _text(contract.get("required_profile"))
                            expected_route = _text(contract.get("required_route_class"))
                            expected_capability = _text(contract.get("required_capability"))
                            expected_executor = _text(contract.get("required_executor"))
                            allowed_sources = _list(contract.get("allowed_evidence_sources"))

                            if schema_version != EVIDENCE_SCHEMA_VERSION:
                                loaded["blockers"].append(
                                    f"Boussole evidence schema_version must be {EVIDENCE_SCHEMA_VERSION}"
                                )
                                loaded["checks"].append(
                                    _check("boussole_evidence_schema_version", "blocked", schema_version or "missing")
                                )
                            else:
                                loaded["checks"].append(_check("boussole_evidence_schema_version", "passed", schema_version))
                            if kind != EVIDENCE_KIND:
                                loaded["blockers"].append(f"Boussole evidence kind must be {EVIDENCE_KIND}")
                                loaded["checks"].append(_check("boussole_evidence_kind", "blocked", kind or "missing"))
                            else:
                                loaded["checks"].append(_check("boussole_evidence_kind", "passed", kind))
                            if allowed_sources and source not in allowed_sources:
                                loaded["blockers"].append(
                                    "Boussole evidence source must be one of: " + ", ".join(allowed_sources)
                                )
                                loaded["checks"].append(_check("boussole_evidence_source", "blocked", source or "missing"))
                            else:
                                loaded["checks"].append(_check("boussole_evidence_source", "passed", source or "none"))
                            if evidence_profile != expected_profile:
                                loaded["blockers"].append(
                                    f"Boussole evidence profile mismatch: expected {expected_profile}, got {evidence_profile or 'missing'}"
                                )
                                loaded["checks"].append(
                                    _check("boussole_evidence_profile", "blocked", evidence_profile or "missing")
                                )
                            else:
                                loaded["checks"].append(_check("boussole_evidence_profile", "passed", evidence_profile))
                            if evidence_step != step:
                                loaded["blockers"].append(
                                    f"Boussole evidence step mismatch: expected {step}, got {evidence_step or 'missing'}"
                                )
                                loaded["checks"].append(_check("boussole_evidence_step", "blocked", evidence_step or "missing"))
                            else:
                                loaded["checks"].append(_check("boussole_evidence_step", "passed", evidence_step))
                            if task and evidence_task != task:
                                loaded["blockers"].append(
                                    f"Boussole evidence task mismatch: expected {task}, got {evidence_task or 'missing'}"
                                )
                                loaded["checks"].append(_check("boussole_evidence_task", "blocked", evidence_task or "missing"))
                            else:
                                loaded["checks"].append(_check("boussole_evidence_task", "passed", evidence_task or "none"))
                            if expected_route and evidence_route != expected_route:
                                loaded["blockers"].append(
                                    f"Boussole evidence route_class mismatch: expected {expected_route}, got {evidence_route or 'missing'}"
                                )
                                loaded["checks"].append(
                                    _check("boussole_evidence_route_class", "blocked", evidence_route or "missing")
                                )
                            elif expected_route:
                                loaded["checks"].append(_check("boussole_evidence_route_class", "passed", evidence_route))
                            if expected_capability and evidence_capability != expected_capability:
                                loaded["blockers"].append(
                                    "Boussole evidence capability mismatch: "
                                    f"expected {expected_capability}, got {evidence_capability or 'missing'}"
                                )
                                loaded["checks"].append(
                                    _check("boussole_evidence_capability", "blocked", evidence_capability or "missing")
                                )
                            elif expected_capability:
                                loaded["checks"].append(_check("boussole_evidence_capability", "passed", evidence_capability))
                            if expected_executor and evidence_executor != expected_executor:
                                loaded["blockers"].append(
                                    f"Boussole evidence executor mismatch: expected {expected_executor}, got {evidence_executor or 'missing'}"
                                )
                                loaded["checks"].append(
                                    _check("boussole_evidence_executor", "blocked", evidence_executor or "missing")
                                )
                            elif expected_executor:
                                loaded["checks"].append(_check("boussole_evidence_executor", "passed", evidence_executor))

    return {
        "command": "boussole evidence-check",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profile": profile,
        "strict_contract": contract,
        "evidence": _evidence_summary(evidence),
    }


def boussole_command(args: Namespace) -> int:
    action = getattr(args, "boussole_command", None)
    if action == "list":
        report = collect_boussole_list(args)
    elif action == "show":
        report = collect_boussole_show(args)
    elif action == "resolve":
        report = collect_boussole_resolve(args)
    elif action == "evidence-check":
        report = collect_boussole_evidence_check(args)
    else:
        report = {
            "command": "boussole",
            "repo": ".",
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["boussole command needs a subcommand such as list, show, resolve, or evidence-check"],
            "checks": [_check("boussole_subcommand", "blocked", "missing")],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
