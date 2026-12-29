"""Shared validation for immutable private cockpit-run evidence."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .artifacts import SAFE_ALIAS_RE
from .model_evidence import capture_model_evidence

RUN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
RESUMABLE_STATUSES = {"failed", "not_started", "out_of_scope", "timed_out"}

COCKPIT_RUN_STATUSES = {"failed", "not_started", "out_of_scope", "succeeded", "timed_out"}
MAX_RUN_EVIDENCE_BYTES = 1_048_576


def command_argv_sha256(value: object) -> str:
    """Return a domain-separated digest for one exact non-empty argv vector."""

    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item for item in value)
    ):
        return ""
    canonical = json.dumps(
        {"kind": "speculoos.validation-argv", "argv": value},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError(f"duplicate JSON key: {key}")
        payload[key] = value
    return payload


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"unsupported JSON constant: {value}")


def read_cockpit_run_evidence(
    path: Path,
    blockers: list[str],
) -> tuple[dict[str, Any] | None, bytes]:
    """Read one bounded, duplicate-key-safe UTF-8 JSON evidence object."""

    if not path.is_file():
        blockers.append("cockpit-run evidence file is missing")
        return None, b""
    try:
        if path.stat().st_size > MAX_RUN_EVIDENCE_BYTES:
            blockers.append("cockpit-run evidence exceeds the 1 MiB input limit")
            return None, b""
        raw = path.read_bytes()
    except OSError:
        blockers.append("cockpit-run evidence file could not be read")
        return None, b""
    if len(raw) > MAX_RUN_EVIDENCE_BYTES:
        blockers.append("cockpit-run evidence exceeds the 1 MiB input limit")
        return None, b""
    try:
        payload = json.loads(
            raw,
            object_pairs_hook=_json_object,
            parse_constant=_invalid_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        blockers.append("cockpit-run evidence must be valid UTF-8 JSON")
        return None, raw
    if not isinstance(payload, dict):
        blockers.append("cockpit-run evidence must contain a JSON object")
        return None, raw
    return payload, raw


def cockpit_model_evidence(payload: dict[str, Any]) -> dict[str, Any]:
    """Only bind a checked selection to the operation actually recorded."""
    return capture_model_evidence(
        payload["runtime_gate"],
        task=payload["task"],
        executor=payload["executor"],
        step="implementation_handoff",
        operation={
            "kind": "cockpit-run",
            "run_id": payload["run_id"],
            "attempt": payload["attempt"],
            "status": payload["status"],
            "command_sha256": command_argv_sha256(payload["command"]),
        },
    )


def validate_cockpit_run_evidence(
    payload: dict[str, Any],
    task: str,
    blockers: list[str],
) -> dict[str, Any]:
    """Validate cockpit-run 0.2 and return only its bounded public summary."""

    starting_blockers = len(blockers)
    if payload.get("schema_version") != "0.2":
        blockers.append("cockpit-run evidence schema_version must be 0.2")
    if payload.get("kind") != "speculoos.cockpit-run":
        blockers.append("cockpit-run evidence kind must be speculoos.cockpit-run")

    evidence_task = _text(payload.get("task"))
    if evidence_task != task:
        blockers.append("cockpit-run evidence task does not match --task")
    run_id_value = payload.get("run_id")
    run_id = run_id_value.strip() if isinstance(run_id_value, str) else ""
    if not RUN_ID_RE.fullmatch(run_id):
        blockers.append("cockpit-run evidence run_id is invalid")
        run_id = ""
    attempt = _positive_int(payload.get("attempt"))
    if attempt is None:
        blockers.append("cockpit-run evidence attempt must be a positive integer")
    status_value = payload.get("status")
    run_status = status_value.strip() if isinstance(status_value, str) else ""
    if run_status not in COCKPIT_RUN_STATUSES:
        blockers.append("cockpit-run evidence status is unsupported")
        run_status = ""
    resumable = payload.get("resumable")
    if not isinstance(resumable, bool):
        blockers.append("cockpit-run evidence resumable must be boolean")
    elif resumable != (run_status in RESUMABLE_STATUSES):
        blockers.append("cockpit-run evidence resumable conflicts with status")

    executor_value = payload.get("executor")
    executor = executor_value.strip() if isinstance(executor_value, str) else ""
    if (
        not executor
        or not SAFE_ALIAS_RE.fullmatch(executor)
        or any(character in executor for character in "/\\:@")
    ):
        blockers.append("cockpit-run evidence executor must be a safe alias")
        executor = ""
    if payload.get("worker_may_merge") is not False:
        blockers.append("cockpit-run evidence must deny worker merge authority")
    if payload.get("worker_may_publish") is not False:
        blockers.append("cockpit-run evidence must deny worker publish authority")
    if payload.get("worker_output_role") != "evidence":
        blockers.append("cockpit-run worker_output_role must be evidence")

    command_sha256 = command_argv_sha256(payload.get("command"))
    if not command_sha256:
        blockers.append("cockpit-run evidence command must be a non-empty string list")
    for field in ("allowed_paths", "changed_files", "out_of_scope_files"):
        value = payload.get(field)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            blockers.append(f"cockpit-run evidence {field} must be a list")
    if _positive_int(payload.get("timeout_seconds")) is None:
        blockers.append("cockpit-run evidence timeout_seconds must be a positive integer")
    duration_ms = payload.get("duration_ms")
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms < 0:
        blockers.append("cockpit-run evidence duration_ms must be a non-negative integer")

    timed_out = payload.get("timed_out")
    if not isinstance(timed_out, bool) or timed_out != (run_status == "timed_out"):
        blockers.append("cockpit-run evidence timed_out conflicts with status")
    exit_code = payload.get("exit_code")
    if isinstance(exit_code, bool) or (exit_code is not None and not isinstance(exit_code, int)):
        blockers.append("cockpit-run evidence exit_code must be an integer or null")
    elif run_status == "succeeded" and exit_code != 0:
        blockers.append("cockpit-run succeeded evidence must have exit_code 0")
    elif run_status == "failed" and (exit_code is None or exit_code == 0):
        blockers.append("cockpit-run failed evidence must have a non-zero exit_code")
    elif run_status in {"not_started", "timed_out"} and exit_code is not None:
        blockers.append(f"cockpit-run {run_status} evidence must have a null exit_code")

    resume_from_run: str | None = None
    resume = payload.get("resume")
    if resume is not None:
        if not isinstance(resume, dict):
            blockers.append("cockpit-run evidence resume must be an object")
        else:
            resume_value = resume.get("from_run_id")
            resume_from_run = resume_value.strip() if isinstance(resume_value, str) else ""
            if not RUN_ID_RE.fullmatch(resume_from_run):
                blockers.append("cockpit-run evidence resume.from_run_id is invalid")
                resume_from_run = None
            if resume.get("mode") != "fresh-rerun":
                blockers.append("cockpit-run evidence resume.mode must be fresh-rerun")
            if resume.get("restores_process_state") is not False:
                blockers.append("cockpit-run evidence must not claim process-state restoration")
            if resume_from_run == run_id:
                blockers.append("cockpit-run evidence cannot resume from its own run_id")
            if attempt is not None and attempt < 2:
                blockers.append("cockpit-run resume evidence attempt must be at least 2")
    elif attempt is not None and attempt != 1:
        blockers.append("cockpit-run evidence without resume lineage must use attempt 1")

    if "model_evidence" in payload:
        try:
            if cockpit_model_evidence(payload) != payload["model_evidence"]:
                blockers.append("cockpit-run model evidence does not match the checked operation")
        except (AttributeError, KeyError, TypeError, ValueError):
            blockers.append("cockpit-run model evidence lacks a valid runtime gate")

    return {
        "valid": len(blockers) == starting_blockers,
        "run_id": run_id,
        "attempt": attempt,
        "run_status": run_status,
        "resumable": resumable,
        "executor": executor,
        "resume_from_run": resume_from_run,
        "command_sha256": command_sha256,
    }
