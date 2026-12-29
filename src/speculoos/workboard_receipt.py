"""Private, durable Workboard dispatch intents for crash-safe reconciliation.

A receipt is written before crossing the external Workboard writer boundary. It
records content identity, not permission or proof that a worker started. A
replayed intent always requires ledger readback before another dispatch.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from typing import Any, Mapping

from .task_metadata import HEX_SHA256_RE, TASK_ID_RE, canonical_payload_sha256

RECEIPT_KIND = "speculoos_workboard_dispatch_intent"
RECEIPT_VERSION = "1"
MAX_LAUNCH_BYTES = 65_536
MAX_RECEIPT_BYTES = 8_192
MAX_ATTEMPT = 10_000
_SAFE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_GIT_SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
_RUN_ID_RE = re.compile(r"wb-[0-9a-f]{40}\Z")
_RECEIPT_FIELDS = frozenset(
    {
        "kind", "schema_version", "project_id", "task_id", "card_id",
        "contract_sha256", "lease_id", "reservation_id", "attempt",
        "launch_id", "launch_head_sha", "launch_sha256",
        "runtime_profile_sha256", "allowed_paths_sha256",
        "workspace_path_sha256", "workspace_device", "workspace_inode",
        "run_id", "idempotency_key", "operation_sha256", "plan_sha256",
        "policy_digest", "dispatch_state", "receipt_sha256",
    }
)


def _safe_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID_RE.fullmatch(value):
        raise ValueError(f"Workboard receipt {field} must be a bounded safe id")
    return value


def _task_id(value: object, field: str) -> str:
    if not isinstance(value, str) or len(value) > 128 or not TASK_ID_RE.fullmatch(value):
        raise ValueError(f"Workboard receipt {field} must be a bounded task id")
    return value


def _sha256(value: object, field: str) -> str:
    if not isinstance(value, str) or not HEX_SHA256_RE.fullmatch(value):
        raise ValueError(f"Workboard receipt {field} must be a lowercase SHA-256")
    return value


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode("utf-8")


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant: {value}")


@dataclass(frozen=True)
class DispatchReceiptContext:
    """Speculoos-owned facts and an already-open canonical Manège launch file."""

    project_id: str
    reservation_id: str
    launch_evidence_fd: int

    def __post_init__(self) -> None:
        _task_id(self.project_id, "project_id")
        _safe_id(self.reservation_id, "reservation_id")
        if (
            isinstance(self.launch_evidence_fd, bool)
            or not isinstance(self.launch_evidence_fd, int)
            or self.launch_evidence_fd < 0
        ):
            raise ValueError("Workboard receipt launch_evidence_fd must be an open file descriptor")


@dataclass(frozen=True)
class DispatchIntentReceipt:
    run_id: str
    sha256: str
    payload: dict[str, Any]


class WorkboardDispatchReplay(RuntimeError):
    """A prior intent exists; reconcile Workboard before any new dispatch."""


def _run_id_for_attempt(
    project_id: str, task_id: str, card_id: str, lease_id: str,
    reservation_id: str, attempt: int,
) -> str:
    return "wb-" + canonical_payload_sha256(
        {
            "project_id": project_id,
            "task_id": task_id,
            "card_id": card_id,
            "lease_id": lease_id,
            "reservation_id": reservation_id,
            "attempt": attempt,
        }
    )[:40]


def _require_private_directory(directory_fd: int) -> None:
    if isinstance(directory_fd, bool) or not isinstance(directory_fd, int) or directory_fd < 0:
        raise PermissionError("Workboard receipt requires a private directory descriptor")
    directory = os.fstat(directory_fd)
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.geteuid()
        or directory.st_mode & 0o077
    ):
        raise PermissionError("Workboard receipt directory must be private and owned")


def _file_identity(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev, metadata.st_ino, metadata.st_mode, metadata.st_nlink,
        metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns,
    )


def _launch_facts(fd: int, *, task_id: str) -> dict[str, str]:
    before = os.fstat(fd)
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.geteuid()
        or before.st_mode & 0o022
        or before.st_nlink != 1
        or before.st_size < 1
        or before.st_size > MAX_LAUNCH_BYTES
    ):
        raise PermissionError("Workboard receipt launch evidence must be an owned bounded regular file")
    raw = os.pread(fd, MAX_LAUNCH_BYTES + 1, 0)
    after = os.fstat(fd)
    if (
        len(raw) != before.st_size
        or (before.st_dev, before.st_ino, before.st_mode, before.st_nlink, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        != (after.st_dev, after.st_ino, after.st_mode, after.st_nlink, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    ):
        raise PermissionError("Workboard receipt launch evidence changed during read")
    try:
        launch = json.loads(
            raw,
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("Workboard receipt launch evidence is invalid JSON") from exc
    if not isinstance(launch, dict):
        raise ValueError("Workboard receipt launch evidence must be an object")
    if (
        launch.get("schema_version") != "0.1"
        or launch.get("kind") != "manege_compagnon_launch_evidence"
        or launch.get("status") != "launch_ready"
    ):
        raise ValueError("Workboard receipt requires ready canonical Manège launch evidence")
    lane = launch.get("lane")
    if not isinstance(lane, dict) or lane.get("task") != task_id:
        raise ValueError("Workboard receipt launch task does not match dispatch task")
    launch_id = _safe_id(launch.get("launch_id"), "launch_id")
    head = launch.get("head_sha")
    if not isinstance(head, str) or not _GIT_SHA_RE.fullmatch(head):
        raise ValueError("Workboard receipt launch head_sha is invalid")
    if launch.get("current_head_sha") != head:
        raise ValueError("Workboard receipt launch head changed before dispatch")
    policy = launch.get("launch_policy")
    profile = launch.get("executor_profile")
    if (
        not isinstance(policy, dict)
        or policy.get("launch_authorized") is not True
        or policy.get("runtime_backend") != "cursor-composer"
        or policy.get("operator_action_required") is not True
        or policy.get("external_worker_output_expected") != "private_ref_only"
        or not isinstance(profile, dict)
        or profile.get("adapter_key") != "cursor-composer"
    ):
        raise ValueError("Workboard receipt requires an authorized Cursor Manège launch")
    safety = launch.get("safety_boundary")
    if not isinstance(safety, dict) or safety.get("launch_evidence_written") is not True:
        raise ValueError("Workboard receipt launch safety evidence is missing")
    for key in (
        "branch_pushed", "provider_call_performed", "pull_request_opened",
        "merge_performed", "executor_spawned", "host_session_spawned",
        "shell_command_executed",
    ):
        if safety.get(key) is not False:
            raise ValueError(f"Workboard receipt launch safety {key} must be false")
    private_boundary = launch.get("private_boundary")
    if (
        not isinstance(private_boundary, dict)
        or private_boundary.get("committed_command_material") is not False
        or private_boundary.get("transcript") != "private_ref_only"
    ):
        raise ValueError("Workboard receipt launch private boundary is invalid")
    request = launch.get("request")
    allowed_paths = request.get("allowed_paths") if isinstance(request, dict) else None
    if (
        not isinstance(allowed_paths, list)
        or not allowed_paths
        or len(allowed_paths) > 30
        or any(
            not isinstance(path, str)
            or not path
            or len(path) > 256
            or path.startswith("/")
            or path != path.strip()
            or "\\" in path
            or any(unicodedata.category(char).startswith("C") for char in path)
            or any(part in {"", ".", ".."} for part in path.split("/"))
            for path in allowed_paths
        )
        or len(set(allowed_paths)) != len(allowed_paths)
    ):
        raise ValueError("Workboard receipt launch allowed_paths are unsafe")
    return {
        "launch_id": launch_id,
        "launch_head_sha": head,
        "launch_sha256": hashlib.sha256(raw).hexdigest(),
        "runtime_profile_sha256": canonical_payload_sha256(profile),
        "allowed_paths_sha256": canonical_payload_sha256(allowed_paths),
    }


def build_dispatch_intent(
    *,
    plan_sha256: str,
    policy_digest: str,
    operation: Mapping[str, Any],
    workspace: Mapping[str, Any],
    context: DispatchReceiptContext,
) -> DispatchIntentReceipt:
    """Bind one authorized operation, live workspace, and Manège launch."""

    _sha256(plan_sha256, "plan_sha256")
    _sha256(policy_digest, "policy_digest")
    if operation.get("action") != "dispatch" or not isinstance(operation.get("payload"), dict):
        raise ValueError("Workboard receipt requires one dispatch operation")
    payload = operation["payload"]
    expected_fields = {
        "task_id", "card_id", "workspace", "attempt", "lease_id",
        "workspace_owner", "contract_sha256", "idempotency_key",
    }
    if set(payload) != expected_fields:
        raise ValueError("Workboard receipt dispatch payload schema is not closed")
    task_id = _task_id(payload["task_id"], "task_id")
    card_id = _safe_id(payload["card_id"], "card_id")
    lease_id = _safe_id(payload["lease_id"], "lease_id")
    _sha256(payload["contract_sha256"], "contract_sha256")
    _safe_id(payload["idempotency_key"], "idempotency_key")
    attempt = payload["attempt"]
    if isinstance(attempt, bool) or not isinstance(attempt, int) or not 1 <= attempt <= MAX_ATTEMPT:
        raise ValueError("Workboard receipt attempt is out of bounds")
    if (
        payload["workspace_owner"] != "speculoos"
        or operation.get("task_id") != task_id
        or operation.get("card_id") != card_id
        or operation.get("idempotency_key") != payload["idempotency_key"]
    ):
        raise ValueError("Workboard receipt operation identity mismatch")
    if (
        not isinstance(workspace.get("requested_path"), str)
        or workspace["requested_path"] != payload["workspace"]
        or any(
            isinstance(workspace.get(key), bool)
            or not isinstance(workspace.get(key), int)
            or workspace[key] < 0
            for key in ("device", "inode", "root_device", "root_inode")
        )
    ):
        raise ValueError("Workboard receipt live workspace identity mismatch")
    launch = _launch_facts(context.launch_evidence_fd, task_id=task_id)
    identity = {
        "project_id": context.project_id,
        "task_id": task_id,
        "card_id": card_id,
        "contract_sha256": payload["contract_sha256"],
        "lease_id": lease_id,
        "reservation_id": context.reservation_id,
        "attempt": attempt,
        "launch_id": launch["launch_id"],
        "launch_head_sha": launch["launch_head_sha"],
        "launch_sha256": launch["launch_sha256"],
        "runtime_profile_sha256": launch["runtime_profile_sha256"],
        "allowed_paths_sha256": launch["allowed_paths_sha256"],
        "workspace_path_sha256": canonical_payload_sha256(payload["workspace"]),
        "workspace_device": workspace["device"],
        "workspace_inode": workspace["inode"],
    }
    # The filename must remain stable when mutable launch/workspace facts drift.
    # A changed receipt then conflicts with the existing file instead of
    # creating a second run identity for the same reserved attempt.
    run_id = _run_id_for_attempt(
        context.project_id, task_id, card_id, lease_id, context.reservation_id, attempt
    )
    receipt_payload = {
        "kind": RECEIPT_KIND,
        "schema_version": RECEIPT_VERSION,
        **identity,
        "run_id": run_id,
        "idempotency_key": payload["idempotency_key"],
        "operation_sha256": canonical_payload_sha256(operation),
        "plan_sha256": plan_sha256,
        "policy_digest": policy_digest,
        "dispatch_state": "intent_recorded_submission_unknown",
    }
    receipt_sha256 = canonical_payload_sha256(receipt_payload)
    return DispatchIntentReceipt(run_id, receipt_sha256, {**receipt_payload, "receipt_sha256": receipt_sha256})


def persist_dispatch_intent(
    *,
    directory_fd: int,
    plan_sha256: str,
    policy_digest: str,
    operation: Mapping[str, Any],
    workspace: Mapping[str, Any],
    context: DispatchReceiptContext,
    actual_head_sha: str,
) -> DispatchIntentReceipt:
    """Create once and fsync before writer submission; replay never submits."""

    _require_private_directory(directory_fd)
    receipt = build_dispatch_intent(
        plan_sha256=plan_sha256,
        policy_digest=policy_digest,
        operation=operation,
        workspace=workspace,
        context=context,
    )
    if actual_head_sha != receipt.payload["launch_head_sha"]:
        raise PermissionError("Workboard receipt launch head differs from live workspace HEAD")
    raw = _canonical_bytes(receipt.payload)
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("Workboard receipt exceeds the bounded file size")
    name = f"{receipt.run_id}.json"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(name, flags, 0o600, dir_fd=directory_fd)
    except FileExistsError as exc:
        read_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
        existing_fd = os.open(name, read_flags, dir_fd=directory_fd)
        try:
            existing_stat = os.fstat(existing_fd)
            if (
                not stat.S_ISREG(existing_stat.st_mode)
                or existing_stat.st_uid != os.geteuid()
                or existing_stat.st_nlink != 1
                or existing_stat.st_mode & 0o077
            ):
                raise PermissionError("Workboard receipt replay file is unsafe")
            existing = os.read(existing_fd, MAX_RECEIPT_BYTES + 1)
        finally:
            os.close(existing_fd)
        if existing != raw:
            raise PermissionError("Workboard receipt replay conflicts with recorded intent") from exc
        raise WorkboardDispatchReplay(
            f"Workboard dispatch intent {receipt.run_id} already exists; reconcile task ledger before retry"
        ) from exc
    try:
        remaining = memoryview(raw)
        while remaining:
            count = os.write(fd, remaining)
            if count < 1:
                raise OSError("Workboard receipt write made no progress")
            remaining = remaining[count:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(directory_fd)
    return receipt


def _read_private_record(directory_fd: int, run_id: str, *, owner_export: bool = False) -> bytes:
    """Read a single bounded record relative to the held receipt directory."""

    _require_private_directory(directory_fd)
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError("Workboard receipt run_id is invalid")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    filename = f"{run_id}.owner.json" if owner_export else f"{run_id}.json"
    limit = 512 * 1024 if owner_export else MAX_RECEIPT_BYTES
    fd = os.open(filename, flags, dir_fd=directory_fd)
    try:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or before.st_mode & 0o077
            or not 1 <= before.st_size <= limit
        ):
            raise PermissionError("Workboard receipt file is unsafe")
        raw = os.pread(fd, limit + 1, 0)
        after = os.fstat(fd)
        if len(raw) != before.st_size or _file_identity(before) != _file_identity(after):
            raise PermissionError("Workboard receipt changed during read")
    finally:
        os.close(fd)
    return raw


def read_dispatch_intent(*, directory_fd: int, run_id: str) -> DispatchIntentReceipt:
    """Read an exact private intent for ledger reconciliation, without dispatching."""

    raw = _read_private_record(directory_fd, run_id)
    try:
        payload = json.loads(
            raw, object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("Workboard receipt is invalid JSON") from exc
    if not isinstance(payload, dict) or set(payload) != _RECEIPT_FIELDS:
        raise ValueError("Workboard receipt schema is not closed")
    if (
        payload["kind"] != RECEIPT_KIND
        or payload["schema_version"] != RECEIPT_VERSION
        or payload["dispatch_state"] != "intent_recorded_submission_unknown"
        or payload["run_id"] != run_id
        or raw != _canonical_bytes(payload)
    ):
        raise ValueError("Workboard receipt content is not canonical")
    project_id = _task_id(payload["project_id"], "project_id")
    task_id = _task_id(payload["task_id"], "task_id")
    card_id = _safe_id(payload["card_id"], "card_id")
    lease_id = _safe_id(payload["lease_id"], "lease_id")
    reservation_id = _safe_id(payload["reservation_id"], "reservation_id")
    _safe_id(payload["launch_id"], "launch_id")
    _safe_id(payload["idempotency_key"], "idempotency_key")
    if not isinstance(payload["launch_head_sha"], str) or not _GIT_SHA_RE.fullmatch(
        payload["launch_head_sha"]
    ):
        raise ValueError("Workboard receipt launch_head_sha is invalid")
    for key in (
        "contract_sha256", "launch_sha256", "runtime_profile_sha256",
        "allowed_paths_sha256", "workspace_path_sha256", "operation_sha256",
        "plan_sha256", "policy_digest", "receipt_sha256",
    ):
        _sha256(payload[key], key)
    attempt = payload["attempt"]
    if isinstance(attempt, bool) or not isinstance(attempt, int) or not 1 <= attempt <= MAX_ATTEMPT:
        raise ValueError("Workboard receipt attempt is out of bounds")
    for key in ("workspace_device", "workspace_inode"):
        value = payload[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"Workboard receipt {key} is invalid")
    if run_id != _run_id_for_attempt(
        project_id, task_id, card_id, lease_id, reservation_id, attempt
    ):
        raise ValueError("Workboard receipt run identity mismatch")
    digest = payload["receipt_sha256"]
    unsigned = {key: value for key, value in payload.items() if key != "receipt_sha256"}
    if canonical_payload_sha256(unsigned) != digest:
        raise ValueError("Workboard receipt digest mismatch")
    return DispatchIntentReceipt(run_id, digest, payload)


def workboard_launch_key(receipt: DispatchIntentReceipt) -> str:
    """Derive OpenClaw's prepared-launch key from a verified dispatch intent."""

    if not isinstance(receipt, DispatchIntentReceipt):
        raise TypeError("Workboard launch key requires a dispatch intent receipt")
    card_id = _safe_id(receipt.payload.get("card_id"), "card_id")
    if (
        not isinstance(receipt.run_id, str)
        or not _RUN_ID_RE.fullmatch(receipt.run_id)
        or receipt.payload.get("run_id") != receipt.run_id
    ):
        raise ValueError("Workboard launch key requires a matching dispatch run id")
    digest = hashlib.sha256(
        card_id.encode("utf-8") + b"\0" + receipt.run_id.encode("utf-8")
    ).hexdigest()
    return f"workboard:intent:{digest}"


__all__ = [
    "DispatchIntentReceipt", "DispatchReceiptContext", "WorkboardDispatchReplay",
    "build_dispatch_intent", "persist_dispatch_intent", "read_dispatch_intent",
    "workboard_launch_key",
]
