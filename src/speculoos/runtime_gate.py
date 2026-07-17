"""Runtime evidence gate wiring for Boussole and Compagnonnage."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from typing import Any

from .boussole import (
    BOUSSOLE_STEPS,
    SAFE_SELECTION_RE,
    SHA256_RE,
    SENSITIVE_VALUE_RE,
    collect_boussole_evidence_check,
)
from .compagnonnage import COMPAGNONNAGE_MODES, collect_compagnonnage_detect, collect_compagnonnage_resolve
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _exact_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _safe_digest_fact(value: object) -> str:
    if value is None:
        return "none"
    if not isinstance(value, str) or not value:
        return "invalid"
    return "provided" if SHA256_RE.fullmatch(value) else "invalid"


def _safe_selection_fact(value: object) -> str:
    if value is None:
        return "none"
    if not isinstance(value, str) or not value:
        return "invalid"
    if SAFE_SELECTION_RE.fullmatch(value) and not SENSITIVE_VALUE_RE.search(value):
        return "provided"
    return "invalid"


def _display_path(repo: Path, raw: object) -> str:
    text = _text(raw)
    if not text:
        return "missing"
    path = Path(text)
    if not path.is_absolute():
        path = repo / path
    try:
        return str(path.resolve().relative_to(repo.resolve()))
    except (OSError, ValueError):
        return "<external-path>"


def _collector_args(args: Namespace, **overrides: object) -> Namespace:
    values: dict[str, object] = {
        "repo": getattr(args, "repo", "."),
        "base": getattr(args, "base", "dev"),
        "repo_slug": getattr(args, "repo_slug", None),
        "config_file": None,
        "task": getattr(args, "task", None),
        "json": True,
    }
    values.update(overrides)
    return Namespace(**values)


def collect_runtime_gate_check(args: Namespace) -> dict[str, Any]:
    status = collect_status(getattr(args, "repo", "."), getattr(args, "base", "dev"), getattr(args, "repo_slug", None))
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    task = _text(getattr(args, "task", None))
    step = _text(getattr(args, "step", None))
    mode = _text(getattr(args, "mode", None))
    boussole_profile = _text(getattr(args, "boussole_profile", None))
    compagnon = _text(getattr(args, "compagnon", None))
    boussole_evidence = _text(getattr(args, "boussole_evidence_file", None))
    boussole_evidence_sha256_raw = getattr(args, "boussole_evidence_sha256", None)
    boussole_advisory_selection_raw = getattr(args, "boussole_advisory_selection", None)
    boussole_advisory_context_digest_raw = getattr(
        args, "boussole_advisory_context_digest", None
    )
    boussole_advisory_request_digest_raw = getattr(
        args, "boussole_advisory_request_digest", None
    )
    boussole_evidence_sha256 = _exact_text(boussole_evidence_sha256_raw)
    boussole_advisory_selection = _exact_text(boussole_advisory_selection_raw)
    boussole_advisory_context_digest = _exact_text(
        boussole_advisory_context_digest_raw
    )
    boussole_advisory_request_digest = _exact_text(
        boussole_advisory_request_digest_raw
    )
    require_executor_available = bool(getattr(args, "require_executor_available", False))

    facts.update(
        {
            "runtime_gate_task": task or "missing",
            "runtime_gate_step": step or "missing",
            "runtime_gate_mode": mode or "missing",
            "runtime_gate_boussole_profile": boussole_profile or "missing",
            "runtime_gate_compagnon": compagnon or "missing",
            "runtime_gate_boussole_evidence": _display_path(repo, boussole_evidence),
            "runtime_gate_boussole_evidence_sha256": _safe_digest_fact(
                boussole_evidence_sha256_raw
            ),
            "runtime_gate_boussole_advisory_selection": _safe_selection_fact(
                boussole_advisory_selection_raw
            ),
            "runtime_gate_boussole_advisory_context_digest": _safe_digest_fact(
                boussole_advisory_context_digest_raw
            ),
            "runtime_gate_boussole_advisory_request_digest": _safe_digest_fact(
                boussole_advisory_request_digest_raw
            ),
            "runtime_gate_require_executor_available": "true" if require_executor_available else "false",
        }
    )

    for label, value in (
        ("task", task),
        ("step", step),
        ("mode", mode),
        ("boussole-profile", boussole_profile),
        ("compagnon", compagnon),
        ("boussole-evidence", boussole_evidence),
    ):
        if not value:
            blockers.append(f"runtime-gate check needs --{label}")

    for label, raw_value, valid in (
        (
            "boussole-evidence-sha256",
            boussole_evidence_sha256_raw,
            isinstance(boussole_evidence_sha256_raw, str)
            and bool(boussole_evidence_sha256_raw)
            and bool(SHA256_RE.fullmatch(boussole_evidence_sha256_raw)),
        ),
        (
            "boussole-advisory-selection",
            boussole_advisory_selection_raw,
            isinstance(boussole_advisory_selection_raw, str)
            and bool(boussole_advisory_selection_raw)
            and bool(SAFE_SELECTION_RE.fullmatch(boussole_advisory_selection_raw))
            and not bool(SENSITIVE_VALUE_RE.search(boussole_advisory_selection_raw)),
        ),
        (
            "boussole-advisory-context-digest",
            boussole_advisory_context_digest_raw,
            isinstance(boussole_advisory_context_digest_raw, str)
            and bool(boussole_advisory_context_digest_raw)
            and bool(SHA256_RE.fullmatch(boussole_advisory_context_digest_raw)),
        ),
        (
            "boussole-advisory-request-digest",
            boussole_advisory_request_digest_raw,
            isinstance(boussole_advisory_request_digest_raw, str)
            and bool(boussole_advisory_request_digest_raw)
            and bool(SHA256_RE.fullmatch(boussole_advisory_request_digest_raw)),
        ),
    ):
        if raw_value is not None and not valid:
            blockers.append(
                f"runtime-gate check needs a non-empty, correctly formatted --{label} when supplied"
            )

    if step and step not in BOUSSOLE_STEPS:
        blockers.append(f"runtime-gate check needs --step one of {', '.join(BOUSSOLE_STEPS)}")
    if mode and mode not in COMPAGNONNAGE_MODES:
        blockers.append(f"runtime-gate check needs --mode one of {', '.join(COMPAGNONNAGE_MODES)}")

    boussole_report: dict[str, Any] | None = None
    compagnonnage_report: dict[str, Any] | None = None
    availability_report: dict[str, Any] | None = None

    if not blockers:
        boussole_report = collect_boussole_evidence_check(
            _collector_args(
                args,
                boussole_command="evidence-check",
                config_file=getattr(args, "boussole_config_file", None),
                profile=boussole_profile,
                step=step,
                task=task,
                evidence_file=boussole_evidence,
                expected_evidence_sha256=boussole_evidence_sha256 or None,
                advisory_selection=boussole_advisory_selection or None,
                advisory_context_digest=boussole_advisory_context_digest or None,
                advisory_request_digest=boussole_advisory_request_digest or None,
                context=[],
                advisory=False,
                include_steps=False,
            )
        )
        boussole_blockers = list(boussole_report.get("blockers", []))
        blockers.extend(f"Boussole gate blocked: {blocker}" for blocker in boussole_blockers)
        checks.append(
            _check(
                "runtime_gate_boussole",
                "blocked" if boussole_blockers else "passed",
                boussole_report.get("status", "unknown"),
            )
        )
        boussole_evidence_report = (
            boussole_report.get("evidence")
            if isinstance(boussole_report.get("evidence"), dict)
            else {}
        )
        selected_profile = _text(boussole_evidence_report.get("profile"))
        selected_executor = _text(boussole_evidence_report.get("executor"))
        evidence_mode = _text(boussole_evidence_report.get("evidence_mode"))
        effective_boussole_profile = selected_profile or boussole_profile
        facts["runtime_gate_selected_boussole_profile"] = effective_boussole_profile or "missing"
        facts["runtime_gate_selected_executor"] = selected_executor or "none"

        compagnonnage_report = collect_compagnonnage_resolve(
            _collector_args(
                args,
                compagnonnage_command="resolve",
                config_file=getattr(args, "compagnonnage_config_file", None),
                compagnon=compagnon,
                mode=mode,
                task=task,
                boussole_profile=effective_boussole_profile,
                context=[],
                include_modes=False,
                dry_run=False,
            )
        )
        compagnonnage_blockers = list(compagnonnage_report.get("blockers", []))
        blockers.extend(f"Compagnonnage gate blocked: {blocker}" for blocker in compagnonnage_blockers)
        checks.append(
            _check(
                "runtime_gate_compagnonnage_resolve",
                "blocked" if compagnonnage_blockers else "passed",
                compagnonnage_report.get("status", "unknown"),
            )
        )
        resolution = (
            compagnonnage_report.get("resolution")
            if isinstance(compagnonnage_report.get("resolution"), dict)
            else {}
        )
        adapter_key = _text(resolution.get("adapter_key"))
        facts["runtime_gate_compagnon_adapter"] = adapter_key or "missing"
        if evidence_mode == "advisory_bundle" and not selected_executor:
            blockers.append("Boussole advisory evidence must select an executor adapter")
            checks.append(_check("runtime_gate_executor_binding", "blocked", "missing"))
        elif evidence_mode == "advisory_bundle" and selected_executor != adapter_key:
            blockers.append(
                "Boussole advisory executor does not match the selected Compagnon adapter"
            )
            checks.append(_check("runtime_gate_executor_binding", "blocked", "mismatched"))
        else:
            detail = adapter_key or "not declared"
            if evidence_mode != "advisory_bundle":
                detail = "not applicable to direct evidence"
            checks.append(_check("runtime_gate_executor_binding", "passed", detail))

        availability_report = collect_compagnonnage_detect(
            _collector_args(
                args,
                compagnonnage_command="detect",
                config_file=getattr(args, "compagnonnage_config_file", None),
                compagnon=compagnon,
                mode=mode,
                task=task,
                boussole_profile=effective_boussole_profile,
                context=[],
                include_modes=False,
                dry_run=not require_executor_available,
            )
        )
        availability_blockers = list(availability_report.get("blockers", []))
        blockers.extend(f"Compagnonnage availability gate blocked: {blocker}" for blocker in availability_blockers)
        detection = availability_report.get("detection") if isinstance(availability_report.get("detection"), dict) else {}
        availability_status = _text(detection.get("status")) or "missing"
        facts["runtime_gate_executor_availability"] = availability_status
        if require_executor_available and availability_status not in {"available", "manual", "not_applicable"}:
            blockers.append(f"executor availability is {availability_status}, not available")
        checks.append(
            _check(
                "runtime_gate_compagnonnage_detect",
                "blocked" if availability_blockers or (require_executor_available and availability_status == "unavailable") else "passed",
                availability_status,
            )
        )

    checks.append(_check("runtime_gate_no_write_boundary", "passed", "no model call, executor run, route write, PR, merge, or publish"))

    return {
        "command": "runtime-gate check",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": task or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "boussole": boussole_report,
        "compagnonnage": compagnonnage_report,
        "availability": availability_report,
    }


def runtime_gate_command(args: Namespace) -> int:
    action = getattr(args, "runtime_gate_command", None)
    if action == "check":
        report = collect_runtime_gate_check(args)
    else:
        report = {
            "command": "runtime-gate",
            "repo": ".",
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["runtime-gate command needs a subcommand such as check"],
            "checks": [_check("runtime_gate_subcommand", "blocked", "missing")],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
