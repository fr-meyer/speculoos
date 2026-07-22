"""Explicit, bounded tmux session backend with sanitized evidence."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Sequence

SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
TMUX_CONTROL_TIMEOUT_SECONDS = 10


def _digest_argv(argv: Sequence[str]) -> str:
    return hashlib.sha256(b"\0".join(item.encode() for item in argv)).hexdigest()


def launch_tmux(
    session: str,
    workdir: str | os.PathLike[str],
    argv: Sequence[str],
    *,
    tmux: str = "tmux",
    timeout_command: str = "timeout",
    timeout_seconds: int = 120,
    confirm: bool = False,
    environment: dict[str, str] | None = None,
    output_path: str | Path | None = None,
) -> dict[str, object]:
    """Plan or start one detached tmux session without Python shell expansion."""
    if not SESSION_RE.fullmatch(session):
        return {"status": "blocked", "error": "invalid tmux session name"}
    normalized = list(argv)
    if normalized[:1] == ["--"]:
        normalized = normalized[1:]
    if not normalized or any(
        not isinstance(item, str) or not item or "\x00" in item for item in normalized
    ):
        return {"status": "blocked", "error": "command argv must be non-empty non-NUL strings"}
    path = Path(workdir)
    if not path.is_dir():
        return {"status": "blocked", "error": "explicit workdir does not exist or is not a directory"}
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or timeout_seconds <= 0:
        return {"status": "blocked", "error": "timeout_seconds must be a positive integer"}

    evidence: dict[str, object] = {
        "status": "planned",
        "backend": "tmux",
        "session": session,
        "workdir_sha256": hashlib.sha256(str(path.resolve()).encode()).hexdigest(),
        "argv_sha256": _digest_argv(normalized),
        "timeout_seconds": timeout_seconds,
        "live_start_confirmed": confirm,
    }
    if not confirm:
        evidence["next_gate"] = "live tmux start requires explicit --confirm-start"
        return evidence

    capture_path = Path(output_path).expanduser() if output_path is not None else None
    if capture_path is not None:
        workdir_resolved = path.resolve()
        try:
            capture_parent_resolved = capture_path.parent.resolve()
            inside_workdir = os.path.commonpath((workdir_resolved, capture_parent_resolved)) == str(workdir_resolved)
        except ValueError:
            inside_workdir = False
        if not capture_path.is_absolute() or capture_path.exists() or not capture_path.parent.is_dir():
            return {
                **evidence,
                "status": "blocked",
                "error": "output path must be a new absolute file in an existing directory",
            }
        if inside_workdir:
            return {
                **evidence,
                "status": "blocked",
                "error": "private output path must be outside the runtime workdir",
            }

    executable = shutil.which(tmux)
    if not executable:
        return {
            **evidence,
            "status": "blocked",
            "error": "tmux is not installed; install it manually before selecting the tmux backend",
        }
    timeout_executable = shutil.which(timeout_command)
    if not timeout_executable:
        return {
            **evidence,
            "status": "blocked",
            "error": "timeout command is not installed; bounded tmux execution is required",
        }

    if environment is not None:
        if any(not isinstance(k, str) or not ENV_NAME_RE.fullmatch(k) for k in environment):
            return {**evidence, "status": "blocked", "error": "environment names must be safe"}
        if any(not isinstance(v, str) or "\x00" in v or "\n" in v or "\r" in v for v in environment.values()):
            return {**evidence, "status": "blocked", "error": "environment values must be non-NUL strings"}
    bounded_argv = [
        timeout_executable,
        "--foreground",
        "--signal=TERM",
        "--kill-after=5s",
        f"{timeout_seconds}s",
        *normalized,
    ]
    env_prefix = ""
    if environment:
        env_prefix = "env " + shlex.join([f"{key}={value}" for key, value in environment.items()]) + " "
    shell_command = "exec " + env_prefix + shlex.join(bounded_argv)
    if capture_path is not None:
        shell_command += " > " + shlex.quote(str(capture_path)) + " 2>&1"
    try:
        completed = subprocess.run(
            [executable, "new-session", "-d", "-s", session, "-c", str(path.resolve()), shell_command],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=TMUX_CONTROL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return {**evidence, "status": "blocked", "error": "tmux session start timed out"}
    if completed.returncode != 0:
        try:
            duplicate_probe = subprocess.run(
                [executable, "has-session", "-t", session],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=TMUX_CONTROL_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            return {**evidence, "status": "blocked", "error": "tmux session state probe timed out"}
        if duplicate_probe.returncode == 0:
            return {**evidence, "status": "blocked", "error": "tmux session already exists"}
        return {**evidence, "status": "blocked", "error": "tmux failed to start session"}
    return {**evidence, "status": "started"}
