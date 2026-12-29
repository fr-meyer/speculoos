"""Replacement-independent Git execution helpers."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO


@dataclass(frozen=True)
class GitContext:
    """One resolved worktree/git-directory pair."""

    root: Path
    git_dir: Path

    def __post_init__(self) -> None:
        """Freeze both declared paths as absolute paths at context creation."""

        object.__setattr__(self, "root", self.root.resolve())
        object.__setattr__(self, "git_dir", self.git_dir.resolve())


def reject_context_overrides() -> None:
    """Reject redirected checkouts. Git subprocesses must still use scrubbed_git_environment."""
    if any(key.upper().startswith((
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY", "GIT_REPLACE_", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    )) for key in os.environ):
        raise ValueError("Git context overrides are not permitted")
    # Isolated runners can disable global configuration and supply HTTP or
    # credential helpers. Never read helper values or forward these settings.
    config = {key for key in os.environ if key.upper().startswith("GIT_CONFIG_")}
    for name, disabled in (
        ("GIT_CONFIG_GLOBAL", os.devnull), ("GIT_CONFIG_SYSTEM", os.devnull),
        ("GIT_CONFIG_NOSYSTEM", "1"),
    ):
        if os.environ.get(name) == disabled:
            config.discard(name)
    if not config:
        return
    count = sum(key.startswith("GIT_CONFIG_KEY_") for key in config)
    if os.environ.get("GIT_CONFIG_COUNT") != str(count) or len(config) != 1 + 2 * count:
        raise ValueError("Git context overrides are not permitted")
    for index in range(count):
        key, value = f"GIT_CONFIG_KEY_{index}", f"GIT_CONFIG_VALUE_{index}"
        if value not in config or not os.environ.get(key, "").lower().startswith(("http.", "credential.")):
            raise ValueError("Git context overrides are not permitted")


def scrubbed_git_environment(
    context: GitContext | None = None,
    *,
    flush: bool = False,
) -> dict[str, str]:
    """Drop ambient Git overrides and external configuration injection."""

    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
    )
    if flush:
        environment["GIT_FLUSH"] = "1"
    if context is not None:
        environment["GIT_DIR"] = str(context.git_dir)
        environment["GIT_WORK_TREE"] = str(context.root)
    return environment


def discover_git_context(repo: str | Path) -> tuple[GitContext | None, str | None]:
    """Resolve one exact repository root and Git directory without ambient overrides."""

    requested = Path(repo).resolve()
    try:
        result = subprocess.run(
            [
                "git",
                "--no-replace-objects",
                "-c",
                "core.fsmonitor=false",
                "-C",
                str(requested),
                "rev-parse",
                "--show-toplevel",
                "--absolute-git-dir",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=scrubbed_git_environment(),
        )
    except OSError:
        return None, "could not launch Git for repository context discovery"
    if result.returncode != 0:
        return None, "could not resolve repository root and Git directory"

    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) != 2:
        return None, "Git context discovery returned malformed output"

    resolved_root = Path(lines[0])
    resolved_git_dir = Path(lines[1])
    if not resolved_root.is_absolute() or not resolved_git_dir.is_absolute():
        return None, "Git context discovery did not return absolute paths"
    resolved_root = resolved_root.resolve()
    resolved_git_dir = resolved_git_dir.resolve()
    if resolved_root != requested:
        return None, "requested repository path resolved to a different repository root"
    if not resolved_root.is_dir() or not resolved_git_dir.is_dir():
        return None, "resolved repository root or Git directory is unavailable"
    return GitContext(root=resolved_root, git_dir=resolved_git_dir), None


_CONTEXT_OVERRIDE_ARGUMENTS = {
    "--bare",
    "--config-env",
    "--exec-path",
    "--git-dir",
    "--namespace",
    "--replace-objects",
    "--super-prefix",
    "--work-tree",
    "-C",
    "-c",
}
_CONTEXT_OVERRIDE_PREFIXES = tuple(f"{option}=" for option in _CONTEXT_OVERRIDE_ARGUMENTS if option.startswith("--")) + ("-C", "-c")


def git_command(context: GitContext, *arguments: str) -> list[str]:
    """Build an exact-context Git command that ignores replacement objects."""

    for argument in arguments:
        if argument in _CONTEXT_OVERRIDE_ARGUMENTS or argument.startswith(_CONTEXT_OVERRIDE_PREFIXES):
            raise ValueError(f"Git context override argument is not allowed: {argument}")

    return [
        "git",
        "--no-replace-objects",
        "--git-dir",
        str(context.git_dir),
        "--work-tree",
        str(context.root),
        "-c",
        "core.fsmonitor=false",
        "-C",
        str(context.root),
        *arguments,
    ]


_SUBPROCESS_BOUNDARY_KWARGS = frozenset({"cwd", "env", "executable", "preexec_fn", "shell"})


def _validate_subprocess_kwargs(kwargs: dict[str, Any]) -> None:
    overrides = sorted(_SUBPROCESS_BOUNDARY_KWARGS.intersection(kwargs))
    if overrides:
        raise ValueError(f"Git subprocess boundary kwargs are not allowed: {', '.join(overrides)}")


def run_git(
    context: GitContext,
    *arguments: str,
    check: bool = False,
    **kwargs: Any,
) -> subprocess.CompletedProcess[Any]:
    """Run Git through one exact context and sanitized environment."""

    _validate_subprocess_kwargs(kwargs)
    return subprocess.run(
        git_command(context, *arguments),
        check=check,
        env=scrubbed_git_environment(context),
        **kwargs,
    )


def popen_git(
    context: GitContext,
    *arguments: str,
    flush: bool = False,
    **kwargs: Any,
) -> subprocess.Popen[BinaryIO]:
    """Start Git through one exact context and sanitized environment."""

    _validate_subprocess_kwargs(kwargs)
    return subprocess.Popen(
        git_command(context, *arguments),
        env=scrubbed_git_environment(context, flush=flush),
        **kwargs,
    )
