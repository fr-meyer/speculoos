"""Read committed YAML through a verified regular-file snapshot."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import yaml

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _path_is_regular_without_symlinks(path: Path) -> bool:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    try:
        for part in absolute.parts[1:]:
            current /= part
            mode = os.lstat(current).st_mode
            if stat.S_ISLNK(mode):
                return False
        return stat.S_ISREG(os.lstat(absolute).st_mode)
    except OSError:
        return False


def _repo_relative_path(repo: Path, path: Path) -> Path | None:
    try:
        return Path(os.path.abspath(path)).relative_to(repo.resolve())
    except (OSError, ValueError):
        return None


def read_artifact_snapshot(
    path: Path,
) -> tuple[bytes | None, os.stat_result | None, str]:
    """Read one regular, non-symlink artifact through a verified descriptor."""

    absolute = Path(os.path.abspath(path))
    if not _path_is_regular_without_symlinks(absolute):
        return None, None, "not regular or symlinked"
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        file_descriptor = os.open(absolute, flags)
    except OSError:
        return None, None, "unreadable"
    try:
        opened_metadata = os.fstat(file_descriptor)
        if not stat.S_ISREG(opened_metadata.st_mode):
            return None, None, "not regular or symlinked"
        try:
            current_metadata = os.lstat(absolute)
        except OSError:
            return None, None, "unreadable"
        if (
            not _path_is_regular_without_symlinks(absolute)
            or not os.path.samestat(opened_metadata, current_metadata)
        ):
            return None, None, "not regular or symlinked"
        chunks: list[bytes] = []
        while True:
            chunk = os.read(file_descriptor, 65_536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks), opened_metadata, "ok"
    except OSError:
        return None, None, "unreadable"
    finally:
        os.close(file_descriptor)


def load_committed_mapping(
    repo: Path,
    path: Path,
    blockers: list[str],
    checks: list[dict[str, str]],
    *,
    owner: str,
    noun: str,
    check_name: str,
    head_sha: str | None = None,
) -> dict[str, Any] | None:
    relative = _repo_relative_path(repo, path)
    if relative is None or not _path_is_regular_without_symlinks(path):
        blockers.append(
            f"{owner} requires a regular artifact file inside the repository with no symlink components"
        )
        detail = "outside repository" if relative is None else "not regular or symlinked"
        checks.append(_check(check_name, "blocked", detail))
        return None

    if head_sha is None:
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD^{commit}"],
            check=False,
            capture_output=True,
            text=True,
        )
        head_sha = head.stdout.strip() if head.returncode == 0 else ""
    if not HEX40_RE.fullmatch(head_sha):
        blockers.append(f"{owner} could not capture exact repository HEAD")
        checks.append(_check(check_name, "blocked", "HEAD unavailable"))
        return None

    tree_entry = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-z", head_sha, "--", relative.as_posix()],
        check=False,
        capture_output=True,
    )
    entry = tree_entry.stdout.rstrip(b"\0") if tree_entry.returncode == 0 else b""
    metadata = entry.split(b"\t", 1)[0].split() if entry else []
    if len(metadata) != 3 or metadata[0] not in {b"100644", b"100755"} or metadata[1] != b"blob":
        blockers.append(
            f"{owner} requires an artifact committed as a regular file "
            "at exact repository HEAD"
        )
        checks.append(_check(check_name, "blocked", "not a regular HEAD blob"))
        return None

    committed = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", metadata[2].decode("ascii")],
        check=False,
        capture_output=True,
    )
    if committed.returncode != 0:
        blockers.append(f"{owner} could not read the artifact blob from exact repository HEAD")
        checks.append(_check(check_name, "blocked", "HEAD blob unavailable"))
        return None
    current, worktree_metadata, read_status = read_artifact_snapshot(path)
    if read_status == "not regular or symlinked":
        blockers.append(
            f"{owner} requires a regular artifact file inside the repository with no symlink components"
        )
        checks.append(_check(check_name, "blocked", read_status))
        return None
    if read_status != "ok" or current is None or worktree_metadata is None:
        blockers.append(f"{owner} could not read the artifact worktree file")
        checks.append(_check(check_name, "blocked", "worktree file unreadable"))
        return None

    expected_executable = metadata[0] == b"100755"
    worktree_executable = bool(worktree_metadata.st_mode & stat.S_IXUSR)
    if worktree_executable != expected_executable:
        blockers.append(f"{owner} requires artifact executable mode matching exact repository HEAD")
        checks.append(_check(check_name, "blocked", "worktree mode differs"))
        return None
    if current != committed.stdout:
        blockers.append(f"{owner} requires artifact bytes matching the tracked blob at exact repository HEAD")
        checks.append(_check(check_name, "blocked", "worktree bytes differ"))
        return None

    try:
        loaded = yaml.safe_load(committed.stdout.decode("utf-8"))
    except UnicodeDecodeError:
        blockers.append(f"{noun} must be UTF-8 YAML")
        checks.append(_check(check_name, "blocked", "invalid UTF-8"))
        return None
    except yaml.YAMLError:
        blockers.append(f"invalid {noun} YAML")
        checks.append(_check(check_name, "blocked", "invalid YAML"))
        return None
    if not isinstance(loaded, dict):
        blockers.append(f"{noun} must contain a mapping")
        checks.append(_check(check_name, "blocked", "not mapping"))
        return None
    checks.append(_check(check_name, "passed", relative.as_posix()))
    return loaded


