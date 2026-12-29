"""Bounded executor adapters."""

from __future__ import annotations

import json
import shlex
import subprocess
import time
import uuid
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .planners import _check, _missing, _positive_int
from .cockpit_evidence import RESUMABLE_STATUSES, RUN_ID_RE, cockpit_model_evidence
from .reporting import emit_report
from .runtime_gate import collect_task_runtime_gate, recheck_task_runtime_gate_head
from .status import collect_status
from .validation import changed_files




def _normalize_relative(path: str) -> str:
    raw = path.replace("\\", "/").strip()
    if not raw or raw.startswith("/") or raw.startswith("../") or raw == "..":
        return ""
    while raw.startswith("./"):
        raw = raw[2:]
    parts: list[str] = []
    for part in raw.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            return ""
        parts.append(part)
    return "/".join(parts)


def _path_is_allowed(path: str, allowed_paths: list[str]) -> bool:
    normalized = _normalize_relative(path)
    for allowed in allowed_paths:
        allowed_normalized = _normalize_relative(allowed)
        if not allowed_normalized:
            continue
        if normalized == allowed_normalized or normalized.startswith(f"{allowed_normalized}/"):
            return True
    return False


def _invalid_allowed_paths(allowed_paths: list[str]) -> list[str]:
    return [path for path in allowed_paths if not _normalize_relative(path)]


def _write_text(path: Path, text: str | None) -> None:
    path.write_text(text or "", encoding="utf-8")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_run_id() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"run-{timestamp}-{uuid.uuid4().hex[:8]}"


def _positive_evidence_attempt(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        attempt = int(str(value))
    except (TypeError, ValueError):
        return None
    return attempt if attempt > 0 else None


def _read_evidence(path: Path) -> tuple[dict[str, Any] | None, str]:
    if not path.is_file():
        return None, "source run evidence is missing"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return None, "source run evidence could not be read"
    except json.JSONDecodeError as exc:
        return None, f"source run evidence has invalid JSON at line {exc.lineno}"
    if not isinstance(payload, dict):
        return None, "source run evidence must contain a JSON object"
    return payload, ""


def _resume_contract_errors(
    payload: dict[str, Any],
    *,
    source_run_id: str,
    task: str,
    executor: str,
    command_argv: list[str],
    allowed_paths: list[str],
    timeout: int,
) -> list[str]:
    errors: list[str] = []
    expected = {
        "schema_version": "0.2",
        "run_id": source_run_id,
        "task": task,
        "executor": executor,
        "command": command_argv,
        "allowed_paths": allowed_paths,
        "timeout_seconds": timeout,
    }
    for key, value in expected.items():
        if payload.get(key) != value:
            errors.append(f"{key} mismatch")

    source_status = str(payload.get("status") or "").strip()
    if source_status not in RESUMABLE_STATUSES or payload.get("resumable") is not True:
        errors.append("source run is not resumable")
    if _positive_evidence_attempt(payload.get("attempt")) is None:
        errors.append("source attempt is not a positive integer")
    return errors


def _write_evidence(
    evidence_dir: Path,
    run_id: str,
    evidence: dict[str, Any],
    stdout: str | None,
    stderr: str | None,
) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    run_dir = evidence_dir / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    _write_text(run_dir / "stdout.txt", stdout)
    _write_text(run_dir / "stderr.txt", stderr)
    _write_json(run_dir / "run.json", evidence)

    # Preserve the original cockpit-run contract as a latest-run compatibility view.
    _write_text(evidence_dir / "stdout.txt", stdout)
    _write_text(evidence_dir / "stderr.txt", stderr)
    _write_json(evidence_dir / "run.json", evidence)
    _write_json(
        evidence_dir / "latest.json",
        {
            "attempt": evidence["attempt"],
            "completed_at": evidence["completed_at"],
            "kind": "speculoos.cockpit-run.latest",
            "resumable": evidence["resumable"],
            "run_evidence": f"runs/{run_id}/run.json",
            "run_id": run_id,
            "schema_version": "0.1",
            "status": evidence["status"],
            "task": evidence["task"],
        },
    )


def cockpit_run_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    task = str(args.task or "unknown").strip()
    executor = str(args.executor or "unknown").strip()
    allowed_paths = list(args.allowed_paths or [])
    evidence_dir_text = str(args.evidence_dir or "").strip()
    timeout = _positive_int(args.timeout_seconds)
    command_text = str(args.worker_command or "").strip()
    requested_run_id = str(getattr(args, "run_id", None) or "").strip()
    run_id = requested_run_id or _new_run_id()
    resume_from_run = str(getattr(args, "resume_from_run", None) or "").strip()

    facts.update(
        {
            "task": task,
            "executor": executor,
            "allowed_path_count": str(len(allowed_paths)),
            "evidence_dir": evidence_dir_text or "missing",
            "run_id": run_id,
            "resume_from_run": resume_from_run or "none",
            "timeout_seconds": str(timeout or "missing"),
            "worker_authority": "evidence-only",
            "worker_may_merge": "false",
            "worker_may_publish": "false",
        }
    )

    required = {
        "task": args.task,
        "executor": args.executor,
        "command": command_text,
        "allowed_path": allowed_paths,
        "evidence_dir": evidence_dir_text,
    }
    for name, value in required.items():
        if _missing(value):
            blockers.append(f"missing --{name.replace('_', '-')}")

    if timeout is None:
        blockers.append("missing positive --timeout-seconds")
    if executor and executor != "local-command":
        blockers.append("--executor must be local-command for the first bounded adapter")
    if facts.get("worktree") == "dirty":
        blockers.append("worktree must be clean before cockpit-run")
    invalid_allowed_paths = _invalid_allowed_paths(allowed_paths)
    for path in invalid_allowed_paths:
        blockers.append(f"invalid --allowed-path: {path}")
    if not RUN_ID_RE.fullmatch(run_id):
        blockers.append("--run-id must be a lowercase slug of at most 64 characters")
    if resume_from_run and not RUN_ID_RE.fullmatch(resume_from_run):
        blockers.append("--resume-from-run must be a lowercase run-id slug")
    if resume_from_run and resume_from_run == run_id:
        blockers.append("--resume-from-run must differ from --run-id")

    command_argv: list[str] = []
    if command_text:
        try:
            command_argv = shlex.split(command_text)
        except ValueError as exc:
            blockers.append(f"invalid --command: {exc}")
    if command_text and not command_argv:
        blockers.append("empty --command")

    evidence_dir: Path | None = None
    run_dir: Path | None = None
    if evidence_dir_text:
        evidence_dir = Path(evidence_dir_text)
        if not evidence_dir.is_absolute():
            evidence_dir = repo / evidence_dir
        if RUN_ID_RE.fullmatch(run_id):
            run_dir = evidence_dir / "runs" / run_id
            if run_dir.exists():
                blockers.append(f"run id already exists in evidence root: {run_id}")

    attempt = 1
    resume_payload: dict[str, Any] | None = None
    resume_errors: list[str] = []
    if resume_from_run and evidence_dir is not None and RUN_ID_RE.fullmatch(resume_from_run):
        resume_file = evidence_dir / "runs" / resume_from_run / "run.json"
        resume_payload, read_error = _read_evidence(resume_file)
        if read_error:
            resume_errors.append(read_error)
        elif resume_payload is not None and timeout is not None and command_argv:
            resume_errors.extend(
                _resume_contract_errors(
                    resume_payload,
                    source_run_id=resume_from_run,
                    task=task,
                    executor=executor,
                    command_argv=command_argv,
                    allowed_paths=allowed_paths,
                    timeout=timeout,
                )
            )
            source_attempt = _positive_evidence_attempt(resume_payload.get("attempt"))
            if not resume_errors and source_attempt is not None:
                attempt = source_attempt + 1
        for error in resume_errors:
            blockers.append(f"resume evidence blocked: {error}")
    facts["attempt"] = str(attempt)

    valid_run_id = RUN_ID_RE.fullmatch(run_id) is not None
    run_slot_available = run_dir is None or not run_dir.exists()
    resume_lineage_ready = not resume_from_run or (
        resume_payload is not None and not resume_errors and RUN_ID_RE.fullmatch(resume_from_run) is not None
    )
    checks.extend(
        [
            _check("executor_adapter", "passed" if executor == "local-command" else "blocked", executor),
            _check("command_boundary", "passed" if command_argv else "blocked", command_text or "missing"),
            _check(
                "allowed_paths",
                "passed" if allowed_paths and not invalid_allowed_paths else "blocked",
                str(len(allowed_paths)),
            ),
            _check("evidence_dir", "passed" if evidence_dir_text else "blocked", evidence_dir_text or "missing"),
            _check("run_id", "passed" if valid_run_id else "blocked", run_id),
            _check(
                "immutable_run_slot",
                "passed" if valid_run_id and run_slot_available else "blocked",
                f"runs/{run_id}",
            ),
            _check(
                "resume_lineage",
                "passed" if resume_lineage_ready else "blocked",
                resume_from_run or "fresh run",
            ),
            _check("timeout_limit", "passed" if timeout is not None else "blocked", str(timeout or "missing")),
            _check("executor_authority", "passed", "worker output is evidence, not truth"),
            _check("merge_authority", "passed", "worker cannot merge"),
            _check("publish_authority", "passed", "worker cannot publish"),
        ]
    )

    task_gate = collect_task_runtime_gate(args, repo, blockers, checks, warnings)
    recheck_task_runtime_gate_head(repo, task_gate, blockers, checks)
    runtime_gate_report = task_gate.report if task_gate is not None else None

    if blockers:
        report = {
            "command": "cockpit-run",
            "repo": status["repo"],
            "repo_slug": args.repo_slug,
            "task": task,
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
        }
        if runtime_gate_report is not None:
            report["runtime_gate"] = runtime_gate_report
        emit_report(report, args.json)
        return 1

    assert evidence_dir is not None
    started_at = _utc_now()
    start = time.monotonic()
    timed_out = False
    start_error = ""
    exit_code: int | None
    stdout = ""
    stderr = ""
    try:
        completed = subprocess.run(
            command_argv,
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = None
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
    except OSError as exc:
        start_error = str(exc)
        exit_code = None
        stderr = start_error
    duration_ms = int((time.monotonic() - start) * 1000)
    completed_at = _utc_now()

    files = changed_files(repo)
    out_of_scope = [path for path in files if not _path_is_allowed(path, allowed_paths)]

    if timed_out:
        blockers.append("worker timed out")
        terminal_status = "timed_out"
    elif start_error:
        blockers.append("worker command could not start")
        terminal_status = "not_started"
    elif exit_code != 0:
        blockers.append("worker command failed")
        terminal_status = "failed"
    elif out_of_scope:
        terminal_status = "out_of_scope"
    else:
        terminal_status = "succeeded"
    if out_of_scope:
        blockers.append("worker changed files outside allowed paths")
    resumable = terminal_status in RESUMABLE_STATUSES

    immutable_evidence_file = evidence_dir / "runs" / run_id / "run.json"
    facts.update(
        {
            "duration_ms": str(duration_ms),
            "start_error": start_error or "none",
            "timed_out": "true" if timed_out else "false",
            "exit_code": "not-started" if start_error else "timeout" if exit_code is None else str(exit_code),
            "changed_file_count": str(len(files)),
            "out_of_scope_file_count": str(len(out_of_scope)),
            "terminal_status": terminal_status,
            "resumable": "true" if resumable else "false",
            "evidence_file": str(immutable_evidence_file),
            "latest_evidence_file": str(evidence_dir / "latest.json"),
            "compatibility_evidence_file": str(evidence_dir / "run.json"),
            "stdout_file": str(evidence_dir / "runs" / run_id / "stdout.txt"),
            "stderr_file": str(evidence_dir / "runs" / run_id / "stderr.txt"),
        }
    )

    checks.extend(
        [
            _check(
                "worker_exit",
                "blocked" if timed_out or start_error or exit_code != 0 else "passed",
                facts["exit_code"],
            ),
            _check("path_scope", "blocked" if out_of_scope else "passed", " ".join(out_of_scope)[:300]),
            _check("retry_eligibility", "passed", "resumable" if resumable else "terminal success"),
        ]
    )

    evidence: dict[str, Any] = {
        "schema_version": "0.2",
        "kind": "speculoos.cockpit-run",
        "run_id": run_id,
        "attempt": attempt,
        "started_at": started_at,
        "completed_at": completed_at,
        "status": terminal_status,
        "resumable": resumable,
        "allowed_paths": allowed_paths,
        "changed_files": files,
        "command": command_argv,
        "duration_ms": duration_ms,
        "executor": executor,
        "exit_code": exit_code,
        "out_of_scope_files": out_of_scope,
        "start_error": start_error,
        "stderr_file": "stderr.txt",
        "stdout_file": "stdout.txt",
        "task": task,
        "timed_out": timed_out,
        "timeout_seconds": timeout,
        "worker_may_merge": False,
        "worker_may_publish": False,
        "worker_output_role": "evidence",
    }
    if runtime_gate_report is not None:
        evidence["runtime_gate"] = runtime_gate_report
        evidence["model_evidence"] = cockpit_model_evidence(evidence)
    if resume_from_run:
        evidence["resume"] = {
            "from_run_id": resume_from_run,
            "mode": "fresh-rerun",
            "restores_process_state": False,
        }

    evidence_error = ""
    try:
        _write_evidence(evidence_dir, run_id, evidence, stdout, stderr)
    except OSError:
        evidence_error = "private evidence files could not be written"
        blockers.append("evidence capture failed")
    facts["evidence_error"] = evidence_error or "none"
    checks.append(
        _check(
            "evidence_capture",
            "blocked" if evidence_error else "passed",
            evidence_error or str(immutable_evidence_file),
        )
    )

    report = {
        "command": "cockpit-run",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "task": task,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "executor_contract": {
            "executor": executor,
            "allowed_paths": allowed_paths,
            "evidence_dir": evidence_dir_text,
            "run_id": run_id,
            "attempt": attempt,
            "resume_from_run": resume_from_run or None,
            "resume_mode": "fresh-rerun" if resume_from_run else None,
            "timeout_seconds": timeout,
            "worker_may_merge": False,
            "worker_may_publish": False,
            "worker_output_role": "evidence",
        },
    }
    if runtime_gate_report is not None:
        report["runtime_gate"] = runtime_gate_report
        report["model_evidence"] = evidence["model_evidence"]
    emit_report(report, args.json)
    return 1 if blockers else 0
