"""Replacement-independent Git execution helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GitContext:
    """One resolved worktree/git-directory pair."""

    root: Path
    git_dir: Path

    def __post_init__(self) -> None:
        """Freeze both declared paths as absolute paths at context creation."""

        object.__setattr__(self, "root", self.root.resolve())
        object.__setattr__(self, "git_dir", self.git_dir.resolve())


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
