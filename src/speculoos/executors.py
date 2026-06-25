"""Bounded executor adapters."""

from __future__ import annotations

import json
import shlex
import subprocess
import time
from argparse import Namespace
from pathlib import Path
from typing import Any

from .planners import _check, _missing, _positive_int
from .reporting import emit_report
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


def _write_evidence(evidence_dir: Path, evidence: dict[str, Any], stdout: str | None, stderr: str | None) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    _write_text(evidence_dir / "stdout.txt", stdout)
    _write_text(evidence_dir / "stderr.txt", stderr)
    (evidence_dir / "run.json").write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")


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

    facts.update(
        {
            "task": task,
            "executor": executor,
            "allowed_path_count": str(len(allowed_paths)),
            "evidence_dir": evidence_dir_text or "missing",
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

    command_argv: list[str] = []
    if command_text:
        try:
            command_argv = shlex.split(command_text)
        except ValueError as exc:
            blockers.append(f"invalid --command: {exc}")
    if command_text and not command_argv:
        blockers.append("empty --command")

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
            _check("timeout_limit", "passed" if timeout is not None else "blocked", str(timeout or "missing")),
            _check("executor_authority", "passed", "worker output is evidence, not truth"),
            _check("merge_authority", "passed", "worker cannot merge"),
            _check("publish_authority", "passed", "worker cannot publish"),
        ]
    )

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
        emit_report(report, args.json)
        return 1

    evidence_dir = Path(evidence_dir_text)
    if not evidence_dir.is_absolute():
        evidence_dir = repo / evidence_dir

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

    files = changed_files(repo)
    out_of_scope = [path for path in files if not _path_is_allowed(path, allowed_paths)]

    facts.update(
        {
            "duration_ms": str(duration_ms),
            "start_error": start_error or "none",
            "timed_out": "true" if timed_out else "false",
            "exit_code": "not-started" if start_error else "timeout" if exit_code is None else str(exit_code),
            "changed_file_count": str(len(files)),
            "out_of_scope_file_count": str(len(out_of_scope)),
            "evidence_file": str(evidence_dir / "run.json"),
            "stdout_file": str(evidence_dir / "stdout.txt"),
            "stderr_file": str(evidence_dir / "stderr.txt"),
        }
    )

    if timed_out:
        blockers.append("worker timed out")
    elif start_error:
        blockers.append("worker command could not start")
    elif exit_code != 0:
        blockers.append("worker command failed")
    if out_of_scope:
        blockers.append("worker changed files outside allowed paths")

    checks.extend(
        [
            _check(
                "worker_exit",
                "blocked" if timed_out or start_error or exit_code != 0 else "passed",
                facts["exit_code"],
            ),
            _check("path_scope", "blocked" if out_of_scope else "passed", " ".join(out_of_scope)[:300]),
            _check("evidence_capture", "passed", str(evidence_dir / "run.json")),
        ]
    )

    evidence = {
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
    _write_evidence(evidence_dir, evidence, stdout, stderr)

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
            "timeout_seconds": timeout,
            "worker_may_merge": False,
            "worker_may_publish": False,
            "worker_output_role": "evidence",
        },
    }
    emit_report(report, args.json)
    return 1 if blockers else 0
