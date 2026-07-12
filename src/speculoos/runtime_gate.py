"""Runtime evidence gate wiring for Boussole and Compagnonnage."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from typing import Any

from .boussole import BOUSSOLE_STEPS, collect_boussole_evidence_check
from .compagnonnage import COMPAGNONNAGE_MODES, collect_compagnonnage_detect, collect_compagnonnage_resolve
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _display_path(repo: Path, raw: object) -> str:
    text = _text(raw)
    if not text:
        return "missing"
    path = Path(text)
    if not path.is_absolute():
        return text
    try:
        return str(path.relative_to(repo))
    except ValueError:
        return str(path)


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
    require_executor_available = bool(getattr(args, "require_executor_available", False))

    facts.update(
        {
            "runtime_gate_task": task or "missing",
            "runtime_gate_step": step or "missing",
            "runtime_gate_mode": mode or "missing",
            "runtime_gate_boussole_profile": boussole_profile or "missing",
            "runtime_gate_compagnon": compagnon or "missing",
            "runtime_gate_boussole_evidence": _display_path(repo, boussole_evidence),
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

        compagnonnage_report = collect_compagnonnage_resolve(
            _collector_args(
                args,
                compagnonnage_command="resolve",
                config_file=getattr(args, "compagnonnage_config_file", None),
                compagnon=compagnon,
                mode=mode,
                task=task,
                boussole_profile=boussole_profile,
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

        availability_report = collect_compagnonnage_detect(
            _collector_args(
                args,
                compagnonnage_command="detect",
                config_file=getattr(args, "compagnonnage_config_file", None),
                compagnon=compagnon,
                mode=mode,
                task=task,
                boussole_profile=boussole_profile,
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
