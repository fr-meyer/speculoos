"""Sanitized Fil d'Ariane writers for private execution evidence."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import re
import secrets
import select
import signal
import stat
import subprocess
import sys
import threading
import time
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

try:
    import fcntl
except ImportError:  # pragma: no cover - exercised through a fresh import subprocess
    fcntl = None  # type: ignore[assignment]

from .artifacts import (
    FIL_ARIANE_REPRISE_VERIFY_OUTCOMES,
    HEX40_RE,
    HEX64_RE,
    ID_RE,
    SAFE_ALIAS_RE,
    is_private_ref,
    validate_artifact,
)
from .cockpit_evidence import read_cockpit_run_evidence, validate_cockpit_run_evidence
from .git_safety import discover_git_context, popen_git, run_git
from .status import collect_status

MAX_FIL_ARIANE_ARTIFACT_BYTES = 1_048_576
MAX_GIT_PROTOCOL_BYTES = 4_096
GIT_TRANSACTION_TIMEOUT_SECONDS = 5.0
GIT_PROCESS_CLEANUP_GRACE_SECONDS = 0.25
RENAME_NOREPLACE = 0x00000001
RENAME_EXCHANGE = 0x00000002
DARWIN_RENAME_SWAP = 0x00000002
DARWIN_RENAME_EXCL = 0x00000004
TEMP_RESIDUE_STATES = {"none", "preserved", "unknown", "displaced_preserved"}
_ENTRY_SNAPSHOT_UNSET = object()
REPRISE_VERIFY_CONTEXT_FIELDS = {
    "workflow_transition",
    "finding_ids",
    "requested_outcome",
    "target_head_sha",
    "compagnon",
    "mode",
    "validation_sha256",
    "evidence_ref",
}


class _RepositoryHeadChangedDuringWrite(OSError):
    """Raised when an exact-HEAD-bound write loses its final repository gate."""


class _RepositoryLockCleanupUncertain(OSError):
    """Raised when a bounded Git cleanup needs asynchronous final reaping."""


class _ArtifactWriteIndeterminate(OSError):
    """Raised after replacement when durability or destination identity is uncertain."""


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _private_ref(value: object) -> bool:
    return is_private_ref(_text(value))


def _normalize_reprise_verify_context(
    value: object,
    blockers: list[str],
) -> dict[str, Any] | None:
    if value is None:
        return None
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append("Fil d'Ariane Reprise verify context must be a mapping")
        return None
    unknown_fields = sorted(set(value).difference(REPRISE_VERIFY_CONTEXT_FIELDS))
    if unknown_fields:
        blockers.append(
            "Fil d'Ariane Reprise verify context has unsupported fields: "
            + ", ".join(unknown_fields)
        )

    workflow_transition = _text(value.get("workflow_transition"))
    if workflow_transition != "reprise-verify":
        blockers.append("Fil d'Ariane workflow_transition must be reprise-verify")
    finding_ids_value = value.get("finding_ids")
    finding_ids = (
        [finding_id.strip() for finding_id in finding_ids_value]
        if isinstance(finding_ids_value, list)
        and all(isinstance(finding_id, str) for finding_id in finding_ids_value)
        else []
    )
    if not finding_ids or any(not ID_RE.fullmatch(finding_id) for finding_id in finding_ids):
        blockers.append("Fil d'Ariane finding_ids must be a non-empty list of slug-safe ids")
    elif len(set(finding_ids)) != len(finding_ids):
        blockers.append("Fil d'Ariane finding_ids must not contain duplicates")
    requested_outcome = _text(value.get("requested_outcome"))
    if requested_outcome not in FIL_ARIANE_REPRISE_VERIFY_OUTCOMES:
        blockers.append("Fil d'Ariane requested_outcome is unsupported")
    target_head_sha = _text(value.get("target_head_sha"))
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("Fil d'Ariane target_head_sha must be a 40-character lowercase hex SHA")
    compagnon_value = value.get("compagnon")
    compagnon = compagnon_value.strip() if isinstance(compagnon_value, str) else ""
    if not compagnon or not SAFE_ALIAS_RE.fullmatch(compagnon) or "://" in compagnon:
        blockers.append("Fil d'Ariane compagnon must be a safe alias")
    mode = _text(value.get("mode"))
    if mode != "validation":
        blockers.append("Fil d'Ariane Reprise verify mode must be validation")
    validation_sha256 = _text(value.get("validation_sha256"))
    if not HEX64_RE.fullmatch(validation_sha256):
        blockers.append(
            "Fil d'Ariane validation_sha256 must be a 64-character lowercase hex digest"
        )
    evidence_ref = _text(value.get("evidence_ref"))
    if not _private_ref(evidence_ref):
        blockers.append("Fil d'Ariane evidence_ref must use openclaw-private://")
    if len(blockers) != starting_blockers:
        return None

    return {
        "workflow_transition": workflow_transition,
        "finding_ids": finding_ids,
        "requested_outcome": requested_outcome,
        "target_head_sha": target_head_sha,
        "compagnon": compagnon,
        "mode": mode,
        "validation_sha256": validation_sha256,
        "evidence_ref": evidence_ref,
    }


def _has_existing_symlink_component(repo: Path, path: Path) -> bool:
    try:
        relative = path.relative_to(repo)
    except ValueError:
        return True
    current = repo
    for part in relative.parts:
        current /= part
        try:
            metadata = os.lstat(current)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if stat.S_ISLNK(metadata.st_mode):
            return True
    return False


def _artifact_path(repo: Path, args: Namespace, task: str, blockers: list[str]) -> Path:
    file_value = _text(getattr(args, "artifact_file", None))
    requested = Path(file_value) if file_value else Path(".speculoos") / "fil-ariane" / f"{task}.yaml"
    repo_root = Path(os.path.abspath(repo))
    artifact_root = repo_root / ".speculoos" / "fil-ariane"
    candidate = requested if requested.is_absolute() else repo_root / requested
    path = Path(os.path.abspath(candidate))
    try:
        relative = path.relative_to(artifact_root)
    except ValueError:
        relative = None
    if (
        relative is None
        or not relative.parts
        or path.suffix != ".yaml"
        or _has_existing_symlink_component(repo_root, path)
    ):
        blockers.append("--file must be a .yaml path under .speculoos/fil-ariane")
    return path


def _new_artifact(task: str) -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "kind": "fil_ariane",
        "id": f"{task}-trail",
        "task_id": task,
        "status": "current",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": "openclaw",
            "agent_adapter": "cli",
            "model_profile": "boussole/verification",
        },
        "trail": [],
        "ready_state": {"status": "not_evaluated"},
    }


def _open_artifact_parent(
    repo: Path,
    path: Path,
    *,
    create: bool,
) -> tuple[int | None, str]:
    """Open the artifact parent through no-follow directory descriptors."""

    repo_root = Path(os.path.abspath(repo))
    try:
        relative = path.relative_to(repo_root)
    except ValueError:
        return None, "unsafe"
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        return None, "unsafe"

    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        current = os.open(repo_root, directory_flags)
    except OSError:
        return None, "unsafe"
    try:
        for part in relative.parts[:-1]:
            try:
                child = os.open(part, directory_flags, dir_fd=current)
            except FileNotFoundError:
                if not create:
                    os.close(current)
                    return None, "missing"
                created = False
                try:
                    os.mkdir(part, 0o755, dir_fd=current)
                    created = True
                except FileExistsError:
                    pass
                if created:
                    os.fsync(current)
                child = os.open(part, directory_flags, dir_fd=current)
            os.close(current)
            current = child
    except OSError:
        os.close(current)
        return None, "unsafe"
    return current, "ok"


def _artifact_parent_matches_path(repo: Path, path: Path, parent: int) -> bool:
    """Confirm a held directory descriptor is still the artifact's live parent."""

    current, status = _open_artifact_parent(repo, path, create=False)
    if current is None or status != "ok":
        return False
    try:
        return os.path.samestat(os.fstat(parent), os.fstat(current))
    except OSError:
        return False
    finally:
        os.close(current)


def _read_existing_artifact(
    repo: Path,
    path: Path,
    *,
    parent: int | None = None,
) -> tuple[bytes | None, str]:
    owns_parent = parent is None
    if parent is None:
        parent, parent_status = _open_artifact_parent(repo, path, create=False)
        if parent is None:
            return None, parent_status
    descriptor: int | None = None
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        try:
            descriptor = os.open(path.name, flags, dir_fd=parent)
        except FileNotFoundError:
            return None, "missing"
        opened = os.fstat(descriptor)
        current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(opened, current):
            return None, "unsafe"
        if opened.st_size > MAX_FIL_ARIANE_ARTIFACT_BYTES:
            return None, "too large"
        chunks: list[bytes] = []
        total = 0
        while total <= MAX_FIL_ARIANE_ARTIFACT_BYTES:
            chunk = os.read(
                descriptor,
                min(65_536, MAX_FIL_ARIANE_ARTIFACT_BYTES + 1 - total),
            )
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > MAX_FIL_ARIANE_ARTIFACT_BYTES:
            return None, "too large"
        return b"".join(chunks), "ok"
    except OSError:
        return None, "unsafe"
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if owns_parent:
            os.close(parent)


def _load_artifact(
    repo: Path,
    path: Path,
    task: str,
    blockers: list[str],
    *,
    parent: int | None = None,
) -> dict[str, Any]:
    raw, read_status = _read_existing_artifact(repo, path, parent=parent)
    if read_status == "missing":
        return _new_artifact(task)
    if read_status != "ok" or raw is None:
        blockers.append("existing Fil d'Ariane artifact must be a bounded regular file under non-symlink directories")
        return {}
    try:
        payload = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        blockers.append("existing Fil d'Ariane artifact could not be read as YAML")
        return {}
    if not isinstance(payload, dict):
        blockers.append("existing Fil d'Ariane artifact must contain a mapping")
        return {}
    validation = validate_artifact(payload, "fil_ariane")
    blockers.extend(validation["blockers"])
    if _text(payload.get("task_id")) != task:
        blockers.append("existing Fil d'Ariane artifact task_id does not match --task")
    return payload


def _git_context_for_repo(repo: Path):
    context, _ = discover_git_context(repo)
    if context is None or context.root != repo.resolve():
        return None
    return context


def _exact_repo_head(repo: Path) -> str:
    context = _git_context_for_repo(repo)
    if context is None:
        return ""
    result = run_git(
        context,
        "rev-parse",
        "--verify",
        "HEAD^{commit}",
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip().lower() if result.returncode == 0 else ""


def _worktree_is_clean_without_replacements(repo: Path) -> bool | None:
    context = _git_context_for_repo(repo)
    if context is None:
        return None
    result = run_git(
        context,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return not bool(result.stdout.strip())


class _GitProtocolReader:
    """Read bounded update-ref protocol lines without a helper thread."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        if process.stdout is None:
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD lock output is unavailable"
            )
        self._stdout = process.stdout
        self._buffer = bytearray()
        self._bytes_read = 0

    @staticmethod
    def _decode_line(raw: bytes) -> str:
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        try:
            return raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD lock returned non-ASCII protocol output"
            ) from exc

    def _read_chunk(self, deadline: float) -> bytes:
        descriptor = self._stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock response timed out"
                )
            try:
                readable, _, _ = select.select([descriptor], [], [], remaining)
            except InterruptedError:
                continue
            except (OSError, ValueError) as exc:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock output could not be monitored"
                ) from exc
            if not readable:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock response timed out"
                )
            try:
                chunk = os.read(descriptor, MAX_GIT_PROTOCOL_BYTES + 1)
            except InterruptedError:
                continue
            except OSError as exc:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock output could not be read"
                ) from exc
            self._bytes_read += len(chunk)
            if self._bytes_read > MAX_GIT_PROTOCOL_BYTES:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock protocol output exceeded its bound"
                )
            return chunk

    def read_line(self, deadline: float | None = None) -> str:
        if deadline is None:
            deadline = time.monotonic() + GIT_TRANSACTION_TIMEOUT_SECONDS
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                raw = bytes(self._buffer[:newline])
                del self._buffer[: newline + 1]
                return self._decode_line(raw)
            chunk = self._read_chunk(deadline)
            if not chunk:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock ended before completing its protocol"
                )
            self._buffer.extend(chunk)

    def finish(self, deadline: float | None = None) -> list[str]:
        """Read through exact EOF and return any unexpected complete lines."""

        if deadline is None:
            deadline = time.monotonic() + GIT_TRANSACTION_TIMEOUT_SECONDS
        lines: list[str] = []
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                raw = bytes(self._buffer[:newline])
                del self._buffer[: newline + 1]
                lines.append(self._decode_line(raw))
                continue
            chunk = self._read_chunk(deadline)
            if chunk:
                self._buffer.extend(chunk)
                continue
            if self._buffer:
                raise _RepositoryHeadChangedDuringWrite(
                    "repository HEAD lock returned a partial protocol line"
                )
            return lines


def _same_inode(left: os.stat_result, right: os.stat_result) -> bool:
    return left.st_dev == right.st_dev and left.st_ino == right.st_ino


def _same_file_payload_snapshot(left: os.stat_result, right: os.stat_result) -> bool:
    """Compare stable payload metadata while allowing rename to update ctime."""

    return (
        _same_inode(left, right)
        and left.st_mode == right.st_mode
        and left.st_uid == right.st_uid
        and left.st_gid == right.st_gid
        and left.st_size == right.st_size
        and left.st_mtime_ns == right.st_mtime_ns
    )


def _same_file_snapshot(left: os.stat_result, right: os.stat_result) -> bool:
    """Compare one closed file against a same-name post-fsync snapshot."""

    return (
        _same_file_payload_snapshot(left, right)
        and left.st_ctime_ns == right.st_ctime_ns
    )


def _artifact_entry_stat(parent: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _artifact_entry_matches(
    parent: int,
    name: str,
    expected: os.stat_result | None,
) -> bool:
    current = _artifact_entry_stat(parent, name)
    if expected is None:
        return current is None
    return (
        current is not None
        and stat.S_ISREG(current.st_mode)
        and _same_inode(current, expected)
    )


def _artifact_entry_snapshot_matches(
    parent: int,
    name: str,
    expected: os.stat_result | None,
) -> bool:
    current = _artifact_entry_stat(parent, name)
    if expected is None:
        return current is None
    return (
        current is not None
        and stat.S_ISREG(current.st_mode)
        and _same_file_snapshot(current, expected)
    )


def _atomic_artifact_rename(
    parent: int,
    temp_name: str,
    destination_name: str,
    *,
    destination_exists: bool,
) -> None:
    """Rename without overwriting an unverified pathname entry.

    Existing destinations are atomically exchanged so the displaced inode is
    preserved at ``temp_name`` for post-operation identity verification. New
    destinations use a no-replace primitive. Platforms without either safe
    primitive fail closed rather than falling back to an unconditional rename.
    """

    source = os.fsencode(temp_name)
    destination = os.fsencode(destination_name)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux"):
        function = getattr(libc, "renameat2", None)
        flags = RENAME_EXCHANGE if destination_exists else RENAME_NOREPLACE
    elif sys.platform == "darwin":
        function = getattr(libc, "renameatx_np", None)
        flags = DARWIN_RENAME_SWAP if destination_exists else DARWIN_RENAME_EXCL
    else:
        function = None
        flags = 0
    if function is None:
        raise OSError(
            errno.ENOTSUP,
            "atomic no-replace/exchange rename is unavailable",
        )
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    ctypes.set_errno(0)
    result = function(parent, source, parent, destination, flags)
    if result != 0:
        error = ctypes.get_errno() or errno.EIO
        raise OSError(error, os.strerror(error), destination_name)


def _indeterminate_write(
    message: str,
    *,
    residue: str = "unknown",
    cause: BaseException | None = None,
) -> _ArtifactWriteIndeterminate:
    error = _ArtifactWriteIndeterminate(message)
    setattr(error, "fil_ariane_temp_residue", residue)
    if cause is not None:
        error.__cause__ = cause
    return error


def _raise_pre_replace_mismatch(
    parent: int,
    temp_name: str,
    destination_name: str,
    original_destination: os.stat_result | None,
    expected_replacement: os.stat_result | None,
    message: str,
) -> None:
    """Distinguish a clean pre-replacement refusal from an observed write race."""

    if expected_replacement is None:
        raise OSError(message)
    try:
        destination = _artifact_entry_stat(parent, destination_name)
        temporary = _artifact_entry_stat(parent, temp_name)
    except OSError as exc:
        raise _indeterminate_write(
            "Fil d'Ariane pre-replacement state could not be inspected",
            residue="unknown",
            cause=exc,
        )

    destination_is_replacement = (
        destination is not None
        and stat.S_ISREG(destination.st_mode)
        and _same_file_payload_snapshot(destination, expected_replacement)
    )
    temporary_is_replacement = (
        temporary is not None
        and stat.S_ISREG(temporary.st_mode)
        and _same_file_payload_snapshot(temporary, expected_replacement)
    )
    if destination_is_replacement:
        residue = "unknown"
        if (
            original_destination is not None
            and temporary is not None
            and stat.S_ISREG(temporary.st_mode)
            and _same_file_payload_snapshot(temporary, original_destination)
        ):
            residue = "displaced_preserved"
        elif temporary_is_replacement:
            residue = "preserved"
        raise _indeterminate_write(
            "Fil d'Ariane replacement was observed before the guarded rename",
            residue=residue,
        )
    if not temporary_is_replacement:
        raise _indeterminate_write(
            "Fil d'Ariane replacement inode could not be located before rename",
            residue="unknown",
        )
    raise OSError(message)


def _replace_artifact_entry(
    parent: int,
    temp_name: str,
    destination_name: str,
    original_destination: os.stat_result | None,
    expected_replacement: os.stat_result | None = None,
) -> tuple[os.stat_result, str]:
    """Install one verified inode without destroying a raced-in destination."""

    if not _artifact_entry_snapshot_matches(
        parent,
        destination_name,
        original_destination,
    ):
        _raise_pre_replace_mismatch(
            parent,
            temp_name,
            destination_name,
            original_destination,
            expected_replacement,
            "Fil d'Ariane artifact destination changed before replacement",
        )

    replacement = _artifact_entry_stat(parent, temp_name)
    if (
        replacement is None
        or not stat.S_ISREG(replacement.st_mode)
        or (
            expected_replacement is not None
            and not _same_file_snapshot(replacement, expected_replacement)
        )
    ):
        _raise_pre_replace_mismatch(
            parent,
            temp_name,
            destination_name,
            original_destination,
            expected_replacement,
            "unsafe Fil d'Ariane temporary file",
        )

    destination_existed = original_destination is not None
    try:
        _atomic_artifact_rename(
            parent,
            temp_name,
            destination_name,
            destination_exists=destination_existed,
        )
    except OSError as exc:
        try:
            destination_is_replacement = _artifact_entry_snapshot_matches(
                parent,
                destination_name,
                replacement,
            )
            clean_no_write = (
                _artifact_entry_snapshot_matches(
                    parent,
                    temp_name,
                    replacement,
                )
                and _artifact_entry_snapshot_matches(
                    parent,
                    destination_name,
                    original_destination,
                )
            )
        except OSError as inspection_error:
            raise _indeterminate_write(
                "Fil d'Ariane replacement outcome could not be inspected",
                cause=inspection_error,
            )
        if destination_is_replacement:
            raise _indeterminate_write(
                "Fil d'Ariane replacement may have completed despite an error",
                residue=(
                    "unknown"
                    if _artifact_entry_stat(parent, temp_name) is not None
                    else "none"
                ),
                cause=exc,
            )
        if clean_no_write:
            raise
        raise _indeterminate_write(
            "Fil d'Ariane replacement outcome could not be determined",
            cause=exc,
        )

    try:
        destination_snapshot = _artifact_entry_stat(parent, destination_name)
        displaced_snapshot = _artifact_entry_stat(parent, temp_name)
    except OSError as exc:
        raise _indeterminate_write(
            "Fil d'Ariane replacement identities could not be inspected",
            cause=exc,
        )
    if (
        destination_snapshot is None
        or not stat.S_ISREG(destination_snapshot.st_mode)
        or not _same_file_payload_snapshot(destination_snapshot, replacement)
    ):
        raise _indeterminate_write(
            "Fil d'Ariane destination identity changed during replacement",
        )

    if original_destination is None:
        if displaced_snapshot is not None:
            raise _indeterminate_write(
                "Fil d'Ariane no-replace rename left an unexpected source entry",
            )
        return destination_snapshot, "none"

    if (
        displaced_snapshot is None
        or not stat.S_ISREG(displaced_snapshot.st_mode)
        or not _same_file_payload_snapshot(
            displaced_snapshot,
            original_destination,
        )
    ):
        raise _indeterminate_write(
            "Fil d'Ariane displaced destination identity changed during replacement",
        )
    return destination_snapshot, "displaced_preserved"


def _git_process_exited_without_reap(process: subprocess.Popen[bytes]) -> bool:
    """Observe leader exit while retaining its PID/PGID identity for cleanup."""

    if process.returncode is not None:
        return True
    required = ("waitid", "P_PID", "WEXITED", "WNOHANG", "WNOWAIT")
    if not all(hasattr(os, name) for name in required):
        return True
    try:
        status = os.waitid(
            os.P_PID,
            process.pid,
            os.WEXITED | os.WNOHANG | os.WNOWAIT,
        )
    except (ChildProcessError, OSError):
        return True
    return status is not None


def _signal_git_process_group(process: subprocess.Popen[bytes], sig: int) -> None:
    try:
        os.killpg(process.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _reap_git_process(process: subprocess.Popen[bytes]) -> None:
    try:
        process.wait()
    except (OSError, ValueError):
        pass


def _start_git_process_reaper(process: subprocess.Popen[bytes]) -> None:
    threading.Thread(
        target=_reap_git_process,
        args=(process,),
        name="speculoos-git-reaper",
        daemon=True,
    ).start()


def _wait_or_stop_git_process(
    process: subprocess.Popen[bytes],
    *,
    force_group_cleanup: bool,
    deadline: float,
) -> bool:
    """Bound latency without signalling a PID/PGID after its leader was reaped."""

    if force_group_cleanup:
        # A reaped leader's numeric PID may be reused for an unrelated process
        # group. If another path already waited for the leader, fail closed
        # rather than signalling that stale identifier.
        if process.returncode is not None:
            return False
        _signal_git_process_group(process, signal.SIGTERM)
        graceful_deadline = time.monotonic() + GIT_PROCESS_CLEANUP_GRACE_SECONDS
        remaining_grace = graceful_deadline - time.monotonic()
        if remaining_grace > 0:
            # Keep the group leader unreaped while descendants receive the
            # graceful signal, so its PID/PGID cannot be reused before SIGKILL.
            time.sleep(remaining_grace)
        _signal_git_process_group(process, signal.SIGKILL)
    else:
        remaining = max(0.0, deadline - time.monotonic())
        if process.returncode is None and remaining:
            try:
                process.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                pass

    if process.returncode is None:
        if not force_group_cleanup:
            try:
                process.kill()
            except OSError:
                pass
        cleanup_deadline = time.monotonic() + min(
            GIT_PROCESS_CLEANUP_GRACE_SECONDS,
            GIT_TRANSACTION_TIMEOUT_SECONDS,
        )
        try:
            process.wait(
                timeout=max(0.0, cleanup_deadline - time.monotonic())
            )
        except subprocess.TimeoutExpired:
            _start_git_process_reaper(process)
            return False
    return process.returncode is not None

def _replace_with_exact_head_lock(
    repo: Path,
    artifact_path: Path,
    parent: int,
    temp_name: str,
    destination_name: str,
    expected_repo_head_sha: str,
    expected_temp_metadata: os.stat_result | None = None,
    expected_destination_metadata: os.stat_result | None | object = _ENTRY_SNAPSHOT_UNSET,
) -> str:
    """Replace a trail only after proving exact HEAD stayed locked and durable."""

    if not HEX40_RE.fullmatch(expected_repo_head_sha):
        raise _RepositoryHeadChangedDuringWrite("invalid expected repository HEAD")
    context = _git_context_for_repo(repo)
    if context is None:
        raise _RepositoryHeadChangedDuringWrite("repository Git context is unavailable")

    original_destination = (
        _artifact_entry_stat(parent, destination_name)
        if expected_destination_metadata is _ENTRY_SNAPSHOT_UNSET
        else expected_destination_metadata
    )
    if original_destination is not None and not stat.S_ISREG(original_destination.st_mode):
        raise OSError("unsafe Fil d'Ariane artifact destination")
    if not _artifact_entry_snapshot_matches(
        parent,
        destination_name,
        original_destination,
    ):
        _raise_pre_replace_mismatch(
            parent,
            temp_name,
            destination_name,
            original_destination,
            expected_temp_metadata,
            "Fil d'Ariane artifact destination changed before HEAD lock",
        )

    transaction_deadline = time.monotonic() + GIT_TRANSACTION_TIMEOUT_SECONDS
    process: subprocess.Popen[bytes] | None = None
    protocol: _GitProtocolReader | None = None
    prepared = False
    abort_sent = False
    protocol_complete = False
    replacement_completed = False
    replacement_residue = "none"
    try:
        try:
            process = popen_git(
                context,
                "update-ref",
                "--stdin",
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=False,
                bufsize=0,
                start_new_session=True,
                flush=True,
            )
        except OSError as exc:
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD lock could not be started"
            ) from exc

        if process.stdin is None or process.stdout is None:
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD lock streams are unavailable"
            )
        protocol = _GitProtocolReader(process)
        try:
            process.stdin.write(
                f"start\nverify HEAD {expected_repo_head_sha}\nprepare\n".encode("ascii")
            )
            process.stdin.flush()
            start_response = protocol.read_line(transaction_deadline)
            prepare_response = protocol.read_line(transaction_deadline)
        except _RepositoryHeadChangedDuringWrite:
            raise
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD lock could not be prepared"
            ) from exc
        if start_response != "start: ok" or prepare_response != "prepare: ok":
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD changed before Fil d'Ariane replacement"
            )
        prepared = True
        if _git_process_exited_without_reap(process):
            raise _RepositoryHeadChangedDuringWrite(
                "repository HEAD lock ended before Fil d'Ariane replacement"
            )
        if not _artifact_parent_matches_path(repo, artifact_path, parent):
            _raise_pre_replace_mismatch(
                parent,
                temp_name,
                destination_name,
                original_destination,
                expected_temp_metadata,
                "Fil d'Ariane artifact parent changed before replacement",
            )
        if not _artifact_entry_snapshot_matches(
            parent,
            destination_name,
            original_destination,
        ):
            _raise_pre_replace_mismatch(
                parent,
                temp_name,
                destination_name,
                original_destination,
                expected_temp_metadata,
                "Fil d'Ariane artifact destination changed before replacement",
            )

        replacement, replacement_residue = _replace_artifact_entry(
            parent,
            temp_name,
            destination_name,
            original_destination,
            expected_temp_metadata,
        )
        replacement_completed = True
        if _git_process_exited_without_reap(process):
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock ended during Fil d'Ariane replacement"
            )
        if not _artifact_parent_matches_path(repo, artifact_path, parent):
            raise _ArtifactWriteIndeterminate(
                "Fil d'Ariane artifact parent changed during replacement"
            )
        if not _artifact_entry_snapshot_matches(
            parent,
            destination_name,
            replacement,
        ):
            raise _ArtifactWriteIndeterminate(
                "Fil d'Ariane destination changed during replacement"
            )
        os.fsync(parent)
        if _git_process_exited_without_reap(process):
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock ended before Fil d'Ariane durability check"
            )
        if not _artifact_parent_matches_path(repo, artifact_path, parent):
            raise _ArtifactWriteIndeterminate(
                "Fil d'Ariane artifact parent changed before durability check"
            )
        if not _artifact_entry_snapshot_matches(
            parent,
            destination_name,
            replacement,
        ):
            raise _ArtifactWriteIndeterminate(
                "Fil d'Ariane destination changed before durability check"
            )

        process.stdin.write(b"abort\n")
        process.stdin.flush()
        abort_sent = True
        try:
            abort_response = protocol.read_line(transaction_deadline)
        except _RepositoryHeadChangedDuringWrite as exc:
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock release could not be confirmed"
            ) from exc
        if abort_response != "abort: ok":
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock returned an invalid abort response"
            )
        process.stdin.close()
        try:
            remaining_output = protocol.finish(transaction_deadline)
        except _RepositoryHeadChangedDuringWrite as exc:
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock protocol completion could not be confirmed"
            ) from exc
        if remaining_output:
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock returned unexpected protocol output"
            )
        remaining_time = max(0.0, transaction_deadline - time.monotonic())
        if not remaining_time:
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock process did not finish"
            )
        try:
            return_code = process.wait(timeout=remaining_time)
        except subprocess.TimeoutExpired as exc:
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock process did not finish"
            ) from exc
        if return_code != 0:
            raise _ArtifactWriteIndeterminate(
                "repository HEAD lock process failed"
            )
        protocol_complete = True
        return replacement_residue
    except _ArtifactWriteIndeterminate as exc:
        if not hasattr(exc, "fil_ariane_temp_residue"):
            setattr(exc, "fil_ariane_temp_residue", replacement_residue)
        raise
    except (BrokenPipeError, OSError, ValueError) as exc:
        if replacement_completed:
            raise _indeterminate_write(
                "Fil d'Ariane replacement or lock release could not be confirmed",
                residue=replacement_residue,
                cause=exc,
            )
        raise
    finally:
        if process is not None and process.stdin is not None and not process.stdin.closed:
            if (
                prepared
                and not abort_sent
                and not protocol_complete
                and not _git_process_exited_without_reap(process)
            ):
                try:
                    process.stdin.write(b"abort\n")
                    process.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    pass
            try:
                process.stdin.close()
            except OSError:
                pass
        if process is not None:
            cleanup_confirmed = _wait_or_stop_git_process(
                process,
                force_group_cleanup=not protocol_complete,
                deadline=transaction_deadline,
            )
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass
            active_exception_type, active_exception, _ = sys.exc_info()
            if not cleanup_confirmed and (
                active_exception_type is None
                or issubclass(active_exception_type, Exception)
            ):
                if isinstance(active_exception, _ArtifactWriteIndeterminate):
                    if not hasattr(active_exception, "fil_ariane_temp_residue"):
                        setattr(
                            active_exception,
                            "fil_ariane_temp_residue",
                            replacement_residue,
                        )
                elif replacement_completed:
                    raise _indeterminate_write(
                        "repository HEAD lock cleanup could not be confirmed",
                        residue=replacement_residue,
                    )
                else:
                    cleanup_error = _RepositoryLockCleanupUncertain(
                        "repository HEAD lock cleanup could not be confirmed"
                    )
                    setattr(
                        cleanup_error,
                        "fil_ariane_temp_residue",
                        "preserved",
                    )
                    raise cleanup_error


def _atomic_yaml_write(
    repo: Path,
    path: Path,
    payload: dict[str, Any],
    *,
    expected_repo_head_sha: str = "",
    artifact_parent: int | None = None,
) -> str:
    """Atomically write relative to one verified, optionally pre-locked parent."""

    rendered = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True).encode("utf-8")
    if len(rendered) > MAX_FIL_ARIANE_ARTIFACT_BYTES:
        raise OSError("Fil d'Ariane artifact exceeds the 1 MiB limit")
    owns_parent = artifact_parent is None
    parent = artifact_parent
    if parent is None:
        parent, parent_status = _open_artifact_parent(repo, path, create=True)
        if parent is None or parent_status != "ok":
            raise OSError("unsafe Fil d'Ariane artifact parent")

    temp_name = ""
    temp_metadata: os.stat_result | None = None
    residue_state = "none"
    try:
        if not _artifact_parent_matches_path(repo, path, parent):
            raise OSError("Fil d'Ariane artifact parent changed before write")
        destination = _artifact_entry_stat(parent, path.name)
        if destination is not None and not stat.S_ISREG(destination.st_mode):
            raise OSError("unsafe Fil d'Ariane artifact destination")

        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        descriptor: int | None = None
        for _ in range(16):
            temp_name = f".{path.name}.{secrets.token_hex(8)}.tmp"
            try:
                descriptor = os.open(temp_name, flags, 0o600, dir_fd=parent)
            except FileExistsError:
                continue
            break
        if descriptor is None:
            raise OSError("could not allocate Fil d'Ariane temporary file")
        with os.fdopen(descriptor, "wb") as handle:
            temp_metadata = os.fstat(handle.fileno())
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
            temp_metadata = os.fstat(handle.fileno())

        if not _artifact_entry_snapshot_matches(parent, path.name, destination):
            _raise_pre_replace_mismatch(
                parent,
                temp_name,
                path.name,
                destination,
                temp_metadata,
                "Fil d'Ariane artifact destination changed before replacement",
            )
        if expected_repo_head_sha:
            residue_state = _replace_with_exact_head_lock(
                repo,
                path,
                parent,
                temp_name,
                path.name,
                expected_repo_head_sha,
                temp_metadata,
                destination,
            )
        else:
            if not _artifact_parent_matches_path(repo, path, parent):
                _raise_pre_replace_mismatch(
                    parent,
                    temp_name,
                    path.name,
                    destination,
                    temp_metadata,
                    "Fil d'Ariane artifact parent changed before replacement",
                )
            replacement, residue_state = _replace_artifact_entry(
                parent,
                temp_name,
                path.name,
                destination,
                temp_metadata,
            )
            try:
                if not _artifact_parent_matches_path(repo, path, parent):
                    raise _ArtifactWriteIndeterminate(
                        "Fil d'Ariane artifact parent changed during replacement"
                    )
                if not _artifact_entry_snapshot_matches(
                    parent,
                    path.name,
                    replacement,
                ):
                    raise _ArtifactWriteIndeterminate(
                        "Fil d'Ariane destination changed during replacement"
                    )
                os.fsync(parent)
                if not _artifact_parent_matches_path(repo, path, parent):
                    raise _ArtifactWriteIndeterminate(
                        "Fil d'Ariane artifact parent changed before durability check"
                    )
                if not _artifact_entry_snapshot_matches(
                    parent,
                    path.name,
                    replacement,
                ):
                    raise _ArtifactWriteIndeterminate(
                        "Fil d'Ariane destination changed before durability check"
                    )
            except _ArtifactWriteIndeterminate:
                raise
            except OSError as exc:
                raise _ArtifactWriteIndeterminate(
                    "Fil d'Ariane replacement durability could not be confirmed"
                ) from exc
        temp_name = ""
        return residue_state
    except OSError as exc:
        reported_residue = getattr(exc, "fil_ariane_temp_residue", "")
        if reported_residue not in TEMP_RESIDUE_STATES:
            reported_residue = "none"
            if temp_name and temp_metadata is not None:
                try:
                    reported_residue = (
                        "preserved"
                        if _artifact_entry_matches(parent, temp_name, temp_metadata)
                        else "none"
                    )
                except OSError:
                    reported_residue = "unknown"
        setattr(exc, "fil_ariane_temp_residue", reported_residue)
        raise
    finally:
        # POSIX has no atomic conditional unlink-by-inode operation. If a
        # failure leaves the randomized temporary name in place, preserve it
        # for inspection rather than risk deleting a concurrently swapped file.
        if owns_parent:
            os.close(parent)


def _open_locked_artifact_parent(repo: Path, path: Path) -> int:
    if fcntl is None:
        raise OSError("Fil d'Ariane confirmed writes require POSIX file locking")
    parent, parent_status = _open_artifact_parent(repo, path, create=True)
    if parent is None or parent_status != "ok":
        raise OSError("unsafe Fil d'Ariane artifact parent")
    try:
        fcntl.flock(parent, fcntl.LOCK_EX)
    except OSError:
        os.close(parent)
        raise
    return parent


def _collect_record_run(
    args: Namespace,
    *,
    transition_context: dict[str, Any] | None = None,
    artifact_parent: int | None = None,
    initial_blockers: list[str] | None = None,
) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    if initial_blockers:
        blockers.extend(initial_blockers)
    checks = list(status["checks"])

    task = _text(getattr(args, "task", None))
    evidence_value = _text(getattr(args, "run_evidence", None))
    private_ref = _text(getattr(args, "private_ref", None))
    private_ref_is_safe = _private_ref(private_ref)
    safe_private_ref = private_ref if private_ref_is_safe else ""
    expected_sha256 = _text(getattr(args, "expected_sha256", None))
    confirm = bool(getattr(args, "confirm_record", False))
    if not task or not ID_RE.fullmatch(task):
        blockers.append("--task must be a slug-safe id")
    if not evidence_value:
        blockers.append("missing --run-evidence")
    if not private_ref_is_safe:
        blockers.append("--private-ref must use openclaw-private://")
    if expected_sha256 and not HEX64_RE.fullmatch(expected_sha256):
        blockers.append("--expected-sha256 must be a 64-character lowercase hex digest")
    if confirm and not expected_sha256:
        blockers.append("--expected-sha256 is required with --confirm-record")
    real_worktree_clean = _worktree_is_clean_without_replacements(repo)
    facts["worktree"] = (
        "clean" if real_worktree_clean is True else "dirty" if real_worktree_clean is False else "unknown"
    )
    if real_worktree_clean is not True:
        blockers.append("worktree must be clean before recording Fil d'Ariane evidence")

    evidence_path = Path(evidence_value) if evidence_value else Path("missing")
    if evidence_value and not evidence_path.is_absolute():
        evidence_path = repo / evidence_path
    payload, raw = read_cockpit_run_evidence(evidence_path, blockers) if evidence_value else (None, b"")
    run = validate_cockpit_run_evidence(payload, task, blockers) if payload is not None else {
        "run_id": "",
        "attempt": None,
        "run_status": "",
        "resumable": False,
        "executor": "",
        "resume_from_run": None,
    }
    digest = hashlib.sha256(raw).hexdigest() if raw else ""
    if expected_sha256 and digest and digest != expected_sha256:
        blockers.append("cockpit-run evidence SHA-256 does not match --expected-sha256")

    reprise_context = _normalize_reprise_verify_context(transition_context, blockers)
    entry_prefix = "reprise-verify" if reprise_context is not None else "cockpit-run"
    entry_id = _text(getattr(args, "entry_id", None)) or f"{entry_prefix}-{run['run_id']}"
    if not ID_RE.fullmatch(entry_id) or len(entry_id) > 128:
        blockers.append("--entry-id must be a slug-safe id of at most 128 characters")
    artifact_path = (
        _artifact_path(repo, args, task, blockers)
        if task
        else repo / ".speculoos" / "fil-ariane" / "invalid.yaml"
    )
    same_input_and_output = Path(os.path.abspath(evidence_path)) == artifact_path
    if evidence_value and same_input_and_output:
        blockers.append("--run-evidence and --file must refer to different files")
    artifact = (
        _load_artifact(
            repo,
            artifact_path,
            task,
            blockers,
            parent=artifact_parent,
        )
        if task
        else {}
    )

    trail = artifact.get("trail") if isinstance(artifact, dict) else None
    if not isinstance(trail, list):
        blockers.append("Fil d'Ariane artifact trail must be a list")
        trail = []
    duplicates = [
        entry
        for entry in trail
        if isinstance(entry, dict)
        and (
            _text(entry.get("id")) == entry_id
            or _text(entry.get("run_id")) == _text(run["run_id"])
            or (digest and _text(entry.get("sha256")) == digest)
        )
    ]
    if duplicates:
        blockers.append("Fil d'Ariane already contains this cockpit-run evidence")

    summary = f"Cockpit run {run['run_id']} attempt {run['attempt']} finished with status {run['run_status']}."
    if reprise_context is not None:
        summary = (
            f"Reprise verification run {run['run_id']} attempt {run['attempt']} finished with "
            f"status {run['run_status']} for {len(reprise_context['finding_ids'])} finding(s)."
        )
    entry: dict[str, Any] = {
        "id": entry_id,
        "kind": "run",
        "ref": safe_private_ref,
        "summary": summary,
        "status": "current" if run["run_status"] == "succeeded" else "failed",
        "sha256": digest,
        "source_kind": "speculoos.cockpit-run",
        "source_schema_version": "0.2",
        "run_id": run["run_id"],
        "attempt": run["attempt"],
        "run_status": run["run_status"],
        "resumable": run["resumable"],
        "executor": run["executor"],
    }
    if run["resume_from_run"]:
        entry["resume_from_run"] = run["resume_from_run"]
    if reprise_context is not None:
        entry["reprise_verify"] = reprise_context

    proposed = dict(artifact) if isinstance(artifact, dict) else {}
    proposed["trail"] = [*trail, entry]
    validation = validate_artifact(proposed, "fil_ariane") if proposed else {
        "blockers": ["proposed Fil d'Ariane artifact is missing"],
        "checks": [],
    }
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    checks.extend(
        [
            _check("cockpit_run_evidence", "passed" if payload is not None and not blockers else "blocked", run["run_id"] or "missing"),
            _check("private_reference", "passed" if private_ref_is_safe else "blocked", "opaque private reference"),
            _check("evidence_digest", "passed" if digest else "blocked", digest or "missing"),
        ]
    )

    applied = False
    write_state = "planned" if not confirm else "not_applied"
    temporary_residue = "none"
    expected_repo_head_sha = _text(getattr(args, "expected_repo_head_sha", None))
    head_stability_pending = False
    if confirm and expected_repo_head_sha:
        current_repo_head_sha = _exact_repo_head(repo)
        if (
            not HEX40_RE.fullmatch(expected_repo_head_sha)
            or current_repo_head_sha != expected_repo_head_sha
        ):
            blockers.append("repository HEAD changed before Fil d'Ariane write")
            checks.append(_check("fil_ariane_repo_head_stable", "blocked", "HEAD changed"))
        else:
            head_stability_pending = True
    if not blockers and confirm:
        try:
            temporary_residue = _atomic_yaml_write(
                repo,
                artifact_path,
                proposed,
                expected_repo_head_sha=(
                    expected_repo_head_sha if head_stability_pending else ""
                ),
                artifact_parent=artifact_parent,
            )
        except _RepositoryHeadChangedDuringWrite as exc:
            temporary_residue = getattr(
                exc,
                "fil_ariane_temp_residue",
                "none",
            )
            blockers.append("repository HEAD changed before Fil d'Ariane write")
            checks.append(_check("fil_ariane_repo_head_stable", "blocked", "HEAD changed"))
        except _ArtifactWriteIndeterminate as exc:
            temporary_residue = getattr(
                exc,
                "fil_ariane_temp_residue",
                "none",
            )
            write_state = "indeterminate"
            blockers.append(
                "Fil d'Ariane artifact write is indeterminate after replacement"
            )
            checks.append(
                _check(
                    "fil_ariane_write_durability",
                    "blocked",
                    "replacement may have occurred; inspect the artifact before retrying",
                )
            )
        except OSError as exc:
            temporary_residue = getattr(
                exc,
                "fil_ariane_temp_residue",
                "none",
            )
            blockers.append("Fil d'Ariane artifact could not be written")
        else:
            applied = True
            write_state = "applied"
            if head_stability_pending:
                checks.append(
                    _check("fil_ariane_repo_head_stable", "passed", "exact HEAD retained")
                )

    facts.update(
        {
            "task": task or "missing",
            "artifact_file": str(artifact_path.relative_to(repo)) if artifact_path.is_relative_to(repo) else "external",
            "run_id": _text(run["run_id"]) or "missing",
            "run_status": _text(run["run_status"]) or "missing",
            "attempt": str(run["attempt"] or "missing"),
            "evidence_sha256": digest or "missing",
            "source_evidence": "read-only private input",
            "private_ref": "opaque-openclaw-private-ref" if private_ref_is_safe else "invalid",
            "confirm_record": "true" if confirm else "false",
            "applied": "true" if applied else "false",
            "write_state": write_state,
            "temporary_residue": temporary_residue,
        }
    )
    if write_state == "indeterminate":
        checks.append(
            _check(
                "write_boundary",
                "blocked",
                "artifact write outcome is indeterminate; inspect before retry",
            )
        )
    elif not applied and temporary_residue in {"preserved", "unknown"}:
        checks.append(
            _check(
                "write_boundary",
                "blocked",
                (
                    "final artifact was not confirmed; invocation temporary "
                    f"residue is {temporary_residue} and requires inspection"
                ),
            )
        )
    elif applied:
        checks.append(
            _check(
                "write_boundary",
                "passed",
                "confirmed artifact write only; private evidence remains read-only",
            )
        )
    else:
        checks.append(
            _check(
                "no_write_boundary",
                "passed",
                "no artifact write was confirmed",
            )
        )
    if temporary_residue == "displaced_preserved":
        warnings.append(
            "the superseded Fil d'Ariane artifact was preserved under a randomized sibling name"
        )
    if not confirm:
        checks.append(_check("dry_run_boundary", "passed", "no artifact write performed"))

    return {
        "command": "fil-ariane record-run",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": task or None,
        "status": "blocked" if blockers else "recorded" if applied else "planned",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "proposed_entry": entry if not blockers else None,
        "applied": applied,
        "write_state": write_state,
    }


def collect_record_run(
    args: Namespace,
    *,
    transition_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record one run with the artifact read/modify/write cycle serialized."""

    if not bool(getattr(args, "confirm_record", False)):
        return _collect_record_run(args, transition_context=transition_context)

    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    task = _text(getattr(args, "task", None))
    path_blockers = list(status["blockers"])
    if not task or not ID_RE.fullmatch(task):
        return _collect_record_run(args, transition_context=transition_context)
    artifact_path = _artifact_path(repo, args, task, path_blockers)
    if path_blockers:
        return _collect_record_run(args, transition_context=transition_context)

    try:
        parent = _open_locked_artifact_parent(repo, artifact_path)
    except OSError:
        return _collect_record_run(
            args,
            transition_context=transition_context,
            initial_blockers=["Fil d'Ariane artifact lock could not be acquired"],
        )
    try:
        return _collect_record_run(
            args,
            transition_context=transition_context,
            artifact_parent=parent,
        )
    finally:
        try:
            assert fcntl is not None
            fcntl.flock(parent, fcntl.LOCK_UN)
        finally:
            os.close(parent)
