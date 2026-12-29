"""Execute a trusted local Ritournelle worker in a new, isolated feature worktree.

Only the supervisor knows the current reservation, approval and dependency state.
Its authorization callback must re-read those facts, including the exact approved
worker argv, before each effect. A lane receipt is never a grant of authority.
"""

from __future__ import annotations

import os
import re
import shlex
import signal
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

from .git_safety import discover_git_context, reject_context_overrides, scrubbed_git_environment
from .parallel_reservation_journal import _project_context
from .ritournelle import (
    JOURNAL_PRIVATE_ROOT,
    _load_project_envelope,
    _open_output_parent,
    _output_parent_matches_path,
    _serialize_json,
)
from .task_metadata import (
    GIT_OID_RE,
    HEX_SHA256_RE,
    canonical_payload_sha256,
    validate_task_contract,
)


class LaneError(ValueError):
    """A local lane failed closed. Its worktree and spent receipt are retained."""

    def __init__(self, message: str, *, reason: str = "verification_failed", stage: str = "dispatch"):
        super().__init__(message)
        self.stage = stage
        self.reason = reason


_STAGES = {
    "dispatch", "contract", "source", "location", "prepare_lane", "verify_worktree",
    "receipt", "execute_worker", "snapshot", "validate", "recheck_source", "commit",
}
_REASONS = {
    "verification_failed", "git_failed", "workspace_conflict", "attempt_spent", "receipt_changed",
    "deadline", "authorization_denied", "stop_unavailable", "cancelled", "process_failed",
    "observation_failed", "descendants_running", "io_failed", "unverified_stop",
}


def valid_lane_failure(value: Any) -> bool:
    return (
        isinstance(value, dict) and set(value) == {"stage", "reason"}
        and type(value["stage"]) is str and value["stage"] in _STAGES
        and type(value["reason"]) is str and value["reason"] in _REASONS
    )


def lane_failure(error: Exception) -> dict[str, str]:
    """Only known codes may enter a journal. Never include an exception message."""
    reason = "verification_failed"
    if isinstance(error, LaneError):
        diagnostic = {"stage": error.stage, "reason": error.reason}
        if valid_lane_failure(diagnostic):
            return diagnostic
    elif isinstance(error, subprocess.TimeoutExpired):
        reason = "deadline"
    elif isinstance(error, OSError):
        reason = "io_failed"
    elif isinstance(error, subprocess.SubprocessError):
        reason = "process_failed"
    return {"stage": "dispatch", "reason": reason}


def _git(root: Path, *args: str, index: Path | None = None) -> bytes:
    env = scrubbed_git_environment()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(
        ["git", "--no-replace-objects", "--literal-pathspecs",
         "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
         "-c", "submodule.recurse=false", "-C", str(root), *args],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=30, check=False,
    )
    if result.returncode:
        raise LaneError(f"lane git {args[0]} failed", reason="git_failed")
    return result.stdout


def _head(root: Path, branch: str, expected: str) -> None:
    if (
        _git(root, "rev-parse", "--symbolic-full-name", "HEAD").strip() != f"refs/heads/{branch}".encode()
        or _git(root, "rev-parse", "HEAD").strip() != expected.encode()
    ):
        raise LaneError("lane branch or HEAD drifted")


def _project(repo: Path, task: dict[str, Any]) -> str:
    """Rebuild the ready source plan and check every materialized contract."""
    _head(repo, "dev", task["source"]["head_sha"])
    blockers: list[str] = []
    loaded = _load_project_envelope(repo, task["project_id"], blockers)
    if not loaded or blockers:
        raise LaneError("lane requires a valid private project journal")
    envelope, _ = loaded
    _, contracts = _project_context(repo, envelope, envelope["journal"]["events"])
    if task["id"] not in contracts or contracts[task["id"]][0] != task:
        raise LaneError("lane contract differs from the immutable project")
    generated = {b"?? " + item["path"].encode() for item in envelope["task_contracts"]}
    changes = _git(repo, "status", "--porcelain=v1", "-z", "-uall", "--no-renames")
    if any(entry and entry not in generated for entry in changes.split(b"\0")):
        raise LaneError("source checkout is dirty")
    return contracts[task["id"]][1]


def _location(repo: Path, workspace: Path) -> Path:
    if not workspace.is_absolute() or ".." in workspace.parts or os.path.lexists(workspace):
        raise LaneError("lane requires a new absolute worktree path", reason="workspace_conflict")
    target = workspace.parent.resolve(strict=True) / workspace.name
    for entry in _git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if entry.startswith(b"worktree "):
            existing = Path(os.fsdecode(entry[9:])).resolve()
            if target.is_relative_to(existing) or existing.is_relative_to(target):
                raise LaneError("lane path overlaps another worktree", reason="workspace_conflict")
    return target


def _add_worktree(repo: Path, target: Path, base: str, *, branch: str | None = None) -> os.stat_result:
    # Git accepts a pre-existing empty directory. Claim this one exclusively
    # after authorization, before allowing Git to create even a branch.
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        raise LaneError("lane worktree path already claimed", reason="workspace_conflict") from None
    location = target.lstat()
    if not stat.S_ISDIR(location.st_mode) or target.resolve(strict=True) != target:
        raise LaneError("lane workspace changed", reason="workspace_conflict")
    mode = ("--detach",) if branch is None else ("--no-track", "-b", branch)
    _git(repo, "worktree", "add", *mode, str(target), base)
    if not os.path.samestat(location, target.lstat()):
        raise LaneError("lane workspace changed", reason="workspace_conflict")
    return location


def _in_scope(path: str, allowed: tuple[str, ...]) -> bool:
    return any(path == item or path.startswith(item + "/") for item in allowed)


def _snapshot(lane: Path, base: str, allowed: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    """Build a candidate tree independently of the worker's real Git index."""
    _git(lane, "diff", "--cached", "--quiet", "--no-ext-diff", base)
    with tempfile.TemporaryDirectory() as private:
        index = Path(private) / "index"
        _git(lane, "read-tree", base, index=index)
        # Reject undeclared files before adding any of their bytes to the object store.
        tracked = _git(lane, "diff", "--name-only", "-z", "--no-renames",
                       "--no-ext-diff", base, index=index)
        new = _git(lane, "ls-files", "--others", "--exclude-standard", "-z", index=index)
        candidates = tuple(name.decode() for name in (tracked + new).split(b"\0") if name)
        if not candidates:
            raise LaneError("worker produced no scoped changes")
        if any(not _in_scope(path, allowed) for path in candidates):
            raise LaneError("lane change is outside reserved scope")
        _git(lane, "add", "-A", "--", *candidates, index=index)
        raw = _git(lane, "diff", "--cached", "--raw", "-z", "--no-renames",
                   "--no-ext-diff", base, index=index)
        files = raw.split(b"\0")[:-1]
        paths: list[str] = []
        for metadata, name in zip(files[::2], files[1::2], strict=True):
            path = name.decode()
            modes = metadata.lstrip(b":").split()[:2]
            if (
                not _in_scope(path, allowed) or not path.isprintable() or "\\" in path
                or any(mode not in (b"000000", b"100644", b"100755") for mode in modes)
            ):
                raise LaneError("lane change is unsafe or outside reserved scope")
            paths.append(path)
        if not paths:
            raise LaneError("worker produced no scoped changes")
        return _git(lane, "write-tree", index=index).decode().strip(), tuple(paths)


def _command(argv: tuple[str, ...]) -> tuple[str, ...]:
    if (
        not isinstance(argv, tuple) or not argv or not argv[0]
        or any(not isinstance(item, str) or "\x00" in item for item in argv)
        or Path(argv[0]).name in {"sh", "bash", "dash", "zsh", "ksh", "fish", "csh", "env"}
    ):
        raise LaneError("expected explicit command argv without a shell")
    return argv


def _check_stop(should_stop: Callable[[], bool] | None, label: str) -> None:
    if should_stop is None:
        return
    try:
        stopped = should_stop()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        raise LaneError(f"{label} stop state unavailable", reason="stop_unavailable") from None
    if stopped is not False:
        raise LaneError(f"{label} cancelled", reason="cancelled")


def _run(
    lane: Path, argv: tuple[str, ...], seconds: float, label: str, task_id: str,
    on_started: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> None:
    # A cancellation may arrive after authorization, while verifying the
    # receipt or worktree. Do not spawn a process to observe a pending stop.
    deadline = time.monotonic() + seconds
    _check_stop(should_stop, label)
    if time.monotonic() >= deadline:
        raise LaneError(f"{label} timed out", reason="deadline")
    # No user/provider environment, command text, process output or prompts in evidence.
    with subprocess.Popen(
        argv, cwd=lane, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C",
             "PYTHONDONTWRITEBYTECODE": "1", "SPECULOOS_TASK_ID": task_id},
    ) as child:
        try:
            if on_started is not None:
                on_started(task_id)
            while True:
                _check_stop(should_stop, label)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, seconds)
                try:
                    code = child.wait(timeout=min(remaining, 0.5) if should_stop else remaining)
                    break
                except subprocess.TimeoutExpired:
                    if should_stop is None:
                        raise
        except BaseException as error:
            # The direct child remains unreaped, so its process group cannot be reused.
            if child.returncode is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            child.wait()
            if isinstance(error, subprocess.TimeoutExpired):
                raise LaneError(f"{label} timed out", reason="deadline") from None
            if isinstance(error, LaneError):
                raise
            if isinstance(error, Exception):
                raise LaneError(f"{label} start observation failed", reason="observation_failed") from None
            raise
        if code:
            raise LaneError(f"{label} failed", reason="process_failed")
        try:
            os.killpg(child.pid, 0)
        except ProcessLookupError:
            return
        raise LaneError(f"{label} left descendants running", reason="descendants_running")


def _receipt_path(git_dir: Path, project_id: str, task_id: str, attempt: int) -> Path:
    # Keep the attempt key independent of argv, lease, profile, expiry and location.
    # Changing a field after an uncertain start must never re-enable this attempt.
    key = canonical_payload_sha256([project_id, task_id, attempt])
    return git_dir / JOURNAL_PRIVATE_ROOT / project_id / f"lane-{key}.json"


@contextmanager
def _spend(git_dir: Path, path: Path, receipt: dict[str, Any]) -> Iterator[Callable[[], None]]:
    parent, _ = _open_output_parent(git_dir, path, create=False)
    if parent is None:
        raise LaneError("private lane receipt directory is unsafe")
    try:
        try:
            fd = os.open(path.name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=parent)
        except FileExistsError:
            raise LaneError("lane attempt already consumed", reason="attempt_spent") from None
        data = _serialize_json(receipt)
        with os.fdopen(fd, "w+b") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
            os.fsync(parent)

            def verify() -> None:
                meta = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                stream.seek(0)
                if (
                    not _output_parent_matches_path(git_dir, path, parent)
                    or not os.path.samestat(meta, os.fstat(fd))
                    or meta.st_nlink != 1 or stat.S_IMODE(meta.st_mode) != 0o600
                    or stream.read(len(data) + 1) != data
                ):
                    raise LaneError("spent lane receipt drifted", reason="receipt_changed")

            verify()
            yield verify
    finally:
        os.close(parent)


def execute_lane(
    repo: Path,
    contract: dict[str, Any],
    *,
    workspace: Path,
    lease_id: str,
    attempt: int,
    expires_at: int,
    worker_argv: tuple[str, ...],
    authorize: Callable[[str, tuple[str, ...]], bool],
    auto_commit: bool = False,
    timeout_seconds: int = 300,
    executor_profile: str = "local",
    model_profile: str = "local",
    policy_digest: str | None = None,
    start_head: str | None = None,
    on_started: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    repair_paths: tuple[str, ...] | None = None,
    repair_digest: str | None = None,
) -> dict[str, Any]:
    """Run one approved local attempt. Worker and validation commands must be trusted.

    The caller must bind the immutable execution plan, check current reservations
    and enforce budgets in authorize(). The callback is required even without
    auto-commit. No command grants review, publication or merge authority.
    """
    stage = "contract"
    try:
        task = deepcopy(contract)
        if (
            not isinstance(task, dict) or validate_task_contract(task)
            or task["schema_version"] != "0.2" or task["status"] != "planned"
            or task["integration_class"] == "manual_gate"
            or task["run_location"]["strategy"] != "new-worktree"
        ):
            raise LaneError("lane requires a ready, planned v0.2 new-worktree task")
        if (
            type(attempt) is not int or attempt < 1 or type(expires_at) is not int
            or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 86400
            or type(auto_commit) is not bool or not callable(authorize)
            or on_started is not None and not callable(on_started)
            or should_stop is not None and not callable(should_stop)
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", lease_id)
            or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", value)
                       for value in (executor_profile, model_profile))
            or policy_digest is not None and not HEX_SHA256_RE.fullmatch(policy_digest)
        ):
            raise LaneError("invalid local lane runtime binding")
        if not Path(_command(worker_argv)[0]).is_absolute():
            raise LaneError("worker executable must be an absolute path")
        validations = [_command(tuple(shlex.split(item))) for item in task["validation"]]
        allowed = tuple(task["scope"]["allowed_paths"])
        reserved = tuple(task["exclusive_write_paths"])
        if not all(_in_scope(path, reserved) for path in allowed):
            raise LaneError("lane write scope is not fully reserved")
        if repair_paths is not None or repair_digest is not None:
            if (
                not isinstance(repair_paths, tuple) or not repair_paths
                or not isinstance(repair_digest, str) or not HEX_SHA256_RE.fullmatch(repair_digest)
                or attempt < 2 or not start_head
                or not all(_in_scope(path, allowed) for path in repair_paths)
            ):
                raise LaneError("invalid repair scope")
            allowed = repair_paths
        reject_context_overrides()
        deadline = time.monotonic() + timeout_seconds

        def remaining() -> float:
            budget = min(deadline - time.monotonic(), expires_at - time.time())
            if budget <= 0:
                raise LaneError("lane lease or deadline expired", reason="deadline")
            return budget

        def require(action: str, paths: tuple[str, ...] = allowed) -> None:
            remaining()
            if authorize(action, paths) is not True:
                raise LaneError(f"lane authorization denied for {action}", reason="authorization_denied")
            _check_stop(should_stop, action)
            remaining()

        stage = "source"
        source, error = discover_git_context(repo)
        if source is None or error:
            raise LaneError("invalid source checkout")
        repo = source.root
        source_head, branch, task_id = task["source"]["head_sha"], task["branch"], task["id"]
        if repair_digest:
            branch += f"-reprise-{attempt - 1}"
        digest = _project(repo, task)
        base = source_head if start_head is None else start_head
        if (
            not GIT_OID_RE.fullmatch(base) or len(base) != len(source_head)
            or _git(repo, "rev-parse", "--verify", base + "^{commit}").strip() != base.encode()
        ):
            raise LaneError("requested start head must identify an exact commit")
        _git(repo, "merge-base", "--is-ancestor", source_head, base)
        receipt_path = _receipt_path(source.git_dir, task["project_id"], task_id, attempt)
        if os.path.lexists(receipt_path):
            raise LaneError("lane attempt already consumed", stage="receipt", reason="attempt_spent")
        stage = "location"
        lane = _location(repo, workspace)
        stage = "prepare_lane"
        require("prepare_lane")
        location = _add_worktree(repo, lane, base, branch=branch)
        stage = "verify_worktree"
        context, error = discover_git_context(lane)
        if context is None or error or context.root != lane:
            raise LaneError("could not resolve the prepared worktree")

        def check_lane() -> None:
            actual = _git(lane, "rev-parse", "--show-toplevel", "--absolute-git-dir",
                          "HEAD", "refs/heads/dev").splitlines()
            expected = [os.fsencode(lane), os.fsencode(context.git_dir), base.encode(), source_head.encode()]
            if not os.path.samestat(location, lane.lstat()):
                raise LaneError("lane workspace changed")
            if actual != expected or _git(lane, "rev-parse", "--symbolic-full-name", "HEAD").strip() != f"refs/heads/{branch}".encode():
                raise LaneError("lane branch or HEAD drifted")

        check_lane()
        if _git(lane, "status", "--porcelain=v1", "-z", "-uall"):
            raise LaneError("prepared worktree is dirty")
        receipt = {
            "schema_version": "1", "kind": "local_lane_attempt",
            "project_id": task["project_id"], "task_id": task_id,
            "contract_sha256": digest, "base_sha": base, "source_head": source_head, "branch": branch,
            "workspace_sha256": canonical_payload_sha256([str(lane), location.st_dev, location.st_ino]),
            "lease_id": lease_id, "attempt": attempt, "expires_at": expires_at,
            "executor_profile": executor_profile, "model_profile": model_profile,
            "policy_digest": policy_digest, "timeout_seconds": timeout_seconds,
            "auto_commit": auto_commit, "worker_argv_sha256": canonical_payload_sha256(worker_argv),
            "scope_sha256": task["identity"]["scope_sha256"],
            "validation_sha256": task["identity"]["validation_sha256"],
            "claims_sha256": canonical_payload_sha256([reserved, task["resource_claims"],
                                                       task["generated_namespaces"]]),
        }
        if repair_digest:
            receipt.update(repair_sha256=repair_digest, repair_paths_sha256=canonical_payload_sha256(allowed))
        stage = "receipt"
        with _spend(source.git_dir, receipt_path, receipt) as verify:
            stage = "execute_worker"
            require("execute_worker")
            verify()
            check_lane()
            _run(lane, worker_argv, remaining(), "worker", task_id, on_started, should_stop)
            stage = "snapshot"
            check_lane()
            tree, paths = _snapshot(lane, base, allowed)
            for command in validations:
                stage = "validate"
                require("validate", paths)
                verify()
                check_lane()
                _run(lane, command, remaining(), "validation", task_id, should_stop=should_stop)
                check_lane()
                if _snapshot(lane, base, allowed) != (tree, paths):
                    raise LaneError("validation changed the candidate tree")
            stage = "recheck_source"
            if _project(repo, task) != digest:
                raise LaneError("source contract drifted")
            verify()
            remaining()
            head = base
            if auto_commit:
                stage = "commit"
                require("commit", paths)
                check_lane()
                if _snapshot(lane, base, allowed) != (tree, paths):
                    raise LaneError("candidate tree drifted before commit")
                head = _git(lane, "commit-tree", tree, "-p", base, "-m",
                            f"Implement {task_id}").decode().strip()
                require("commit", paths)
                check_lane()
                _git(lane, "read-tree", tree)
                if _git(lane, "ls-files", "--others", "--exclude-standard", "-z"):
                    raise LaneError("untracked files appeared before commit")
                _git(lane, "diff", "--quiet", "--no-ext-diff")
                verify()
                _check_stop(should_stop, "commit")
                remaining()
                _git(lane, "update-ref", f"refs/heads/{branch}", head, base)
                _head(lane, branch, head)
            return {
                "status": "committed" if auto_commit else "validated",
                "task_id": task_id, "head_sha": head, "base_sha": base, "tree_sha": tree,
                "receipt_sha256": canonical_payload_sha256(receipt), "worker_stopped": True,
                "changed_paths": list(paths), "validation_count": len(validations),
            }
    except LaneError as error:
        if error.stage == "dispatch":
            error.stage = stage
        raise
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise LaneError(
            "local lane input, source or runtime verification failed",
            stage=stage, reason=lane_failure(error)["reason"],
        ) from None
