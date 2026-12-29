"""Correlate a producer-admitted node turn and its physical journal owner.

Only observations enter the private project journal. Neither a terminal turn
nor an owner's terminal label proves process/container extinction. The node
supervisor retains exclusive control of stop and capacity release.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from typing import Any, Mapping, Protocol

from .task_metadata import HEX_SHA256_RE, canonical_payload_sha256
from .workboard_gateway_reader import AuthenticatedGatewayRead, _AUTH_METHODS, _IMAGE_RE
from .workboard_readback import WorkboardLaunchReadback, _positive_text
from .workboard_receipt import DispatchIntentReceipt, _unique_json_object

_TERMINAL = ("completed", "cancelled", "failed", "interrupted")
_MODES = ("owned-anchor", "process-group", "linux-subreaper", "windows-job")
_OWNER_KEYS = {
    "linked_attempt_id", "original_launch_id", "rearm_index", "turn_id",
    "owner_launch_id", "lineage_sha256", "physical_identity_sha256",
}


@dataclass(frozen=True)
class WorkerAdmission:
    """Read from the dispatch producer, before its terminal SpawnResult projection.

    The Workboard run/session and the node run/session are different identifiers.
    Each predecessor must be an actual admission-deadline receipt, in order.
    """

    receipt_sha256: str
    launch_key: str
    claim_owner: str
    claim_generation: int
    accepted_run_id: str
    accepted_session_key: str
    linked_attempt_id: str
    gateway_boot_id: str
    worker_namespace: str
    original_launch_id: str
    owner_launch_id: str
    admitted: Mapping[str, Any]
    predecessors: tuple[Mapping[str, Any], ...] = ()


class WorkerOwnerReader(Protocol):
    """Injected producer lookup and one atomic, read-only PR #10 snapshot.

    Implementations must use the actual admitted receipt and retained producer
    lineage. Neither supervisor.status nor turn.get is a read-only operation.
    """

    def read_admission(self, launch_key: str) -> WorkerAdmission | None: ...

    def read_snapshot(
        self, *, turn_id: str, owner_launch_id: str,
    ) -> Mapping[str, Any] | None: ...


def _number(value: object, *, limit: int = 2**53 - 1) -> int:
    if type(value) is not int or not 0 <= value <= limit:
        raise ValueError("worker owner integer is invalid")
    return value


def _digest(value: object) -> str:
    if not isinstance(value, str) or not HEX_SHA256_RE.fullmatch(value):
        raise ValueError("worker owner digest is invalid")
    return value


def _object(value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("worker owner evidence is missing or malformed")
    return value


def _process(value: object) -> dict[str, int]:
    row = _object(value)
    pid = _number(row.get("pid"), limit=2**31 - 1)
    if not pid:
        raise ValueError("worker owner process is missing")
    return {"pid": pid, "startTime": _number(row.get("startTime"))}


def _turn_id(original: str, index: int) -> str:
    # Consistency check on a producer receipt, never a way to infer admission.
    if not index:
        return original
    return hashlib.sha256(f"{original}:admission-rearm:{index}".encode()).hexdigest()


def _node_identity(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "launchId": _positive_text(row.get("launchId"), "node launch"),
        "planHash": _digest(row.get("planHash")),
        "runId": _positive_text(row.get("runId"), "node run"),
        "environmentId": _positive_text(row.get("environmentId"), "environment"),
        "sessionId": _positive_text(row.get("sessionId"), "node session"),
        "ownerEpoch": _number(row.get("ownerEpoch")),
        "placementGeneration": _number(row.get("placementGeneration")),
    }


def _lineage(admission: WorkerAdmission) -> list[dict[str, Any]]:
    original = _positive_text(admission.original_launch_id, "original launch")
    if not isinstance(admission.predecessors, tuple) or len(admission.predecessors) > 4:
        raise ValueError("worker owner admission has too many predecessors")
    history = []
    for index, raw in enumerate((*admission.predecessors, admission.admitted)):
        row = _object(raw)
        identity = _node_identity(row)
        if identity["launchId"] != _turn_id(original, index) or (
            history and any(
                identity[key] != history[0][key] for key in identity
                if key not in ("launchId", "planHash")
            )
        ):
            raise ValueError("worker owner admission lineage changed")
        history.append(identity)
        if index == len(admission.predecessors):
            break
        result = row.get("resultJson")
        if row.get("state") != "completed" or not isinstance(result, str) or len(result) > 65536:
            raise ValueError("worker owner rearm requires an actual predecessor receipt")
        try:
            reason = json.loads(result, object_pairs_hook=_unique_json_object)
        except (ValueError, RecursionError):
            raise ValueError("worker owner predecessor result is invalid") from None
        if (
            not isinstance(reason, dict) or set(reason) != {"status", "reason", "errorText"}
            or reason["status"] != "not-started" or reason["reason"] != "admission-deadline"
            or not isinstance(reason["errorText"], str)
            or not 0 < len(reason["errorText"].encode()) <= 4096
            or re.search(r"[\r\n\x00]", reason["errorText"])
        ):
            raise ValueError("worker owner predecessor does not prove an admission deadline")
        identity["deadline_sha256"] = canonical_payload_sha256(reason)
    return history


def validate_observation(observation: object, *, phase: str) -> None:
    """Validate the bounded, metadata-only representation on journal replay."""
    data = _object(observation)
    if set(data) != {"gateway", "worker"}:
        raise ValueError("worker observation shape is invalid")
    gateway = _object(data["gateway"])
    if (
        set(gateway) != set(AuthenticatedGatewayRead.__dataclass_fields__)
        or not _IMAGE_RE.fullmatch(_positive_text(gateway["image_id"], "image"))
        or _positive_text(gateway["auth_method"], "auth") not in _AUTH_METHODS
        or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}",
            _positive_text(gateway["worker_namespace"], "worker namespace"),
        )
    ):
        raise ValueError("worker observation transport is invalid")
    _positive_text(gateway["boot_id"], "Gateway boot")
    _positive_text(gateway["started_at"], "container start")
    if data["worker"] is None:
        return
    worker = _object(data["worker"])
    if phase != "accepted" or set(worker) != _OWNER_KEYS:
        raise ValueError("worker observation requires an accepted launch")
    for key in ("linked_attempt_id", "original_launch_id", "turn_id", "owner_launch_id"):
        _positive_text(worker[key], key)
    index = _number(worker["rearm_index"], limit=4)
    if worker["turn_id"] != _turn_id(worker["original_launch_id"], index):
        raise ValueError("worker observation rearm identity changed")
    _digest(worker["lineage_sha256"])
    _digest(worker["physical_identity_sha256"])


def observe_worker_owner(
    receipt: DispatchIntentReceipt,
    launch: WorkboardLaunchReadback,
    transport: AuthenticatedGatewayRead,
    reader: WorkerOwnerReader | None,
) -> dict[str, Any]:
    """Return a stable identity projection. Never store worker output or errors."""
    result: dict[str, Any] = {"gateway": asdict(transport), "worker": None}
    validate_observation(result, phase=launch.phase)
    if reader is None:
        return result
    if (
        launch.phase != "accepted" or launch.linked_attempt_id is None
        or launch.launch_claim_generation is None
        or (launch.claim_owner_id is not None and (
            launch.claim_owner_id != launch.launch_claim_owner_id
            or launch.claim_claimed_at != launch.launch_claim_generation
        ))
    ):
        raise ValueError("worker owner requires an accepted attempt and unchanged launch claim")
    admission = reader.read_admission(launch.provisional_run_id)
    if not isinstance(admission, WorkerAdmission) or (
        admission.receipt_sha256 != receipt.sha256
        or admission.launch_key != launch.provisional_run_id
        or admission.claim_owner != launch.launch_claim_owner_id
        or _number(admission.claim_generation) != launch.launch_claim_generation
        or admission.accepted_run_id != (launch.accepted_run_id or launch.provisional_run_id)
        or admission.accepted_session_key != launch.accepted_session_key
        or admission.linked_attempt_id != launch.linked_attempt_id
        or admission.gateway_boot_id != transport.boot_id
        or admission.worker_namespace != transport.worker_namespace
    ):
        raise ValueError("worker owner admission is missing or does not match Workboard")
    history = _lineage(admission)
    admitted = history[-1]
    owner_id = _positive_text(admission.owner_launch_id, "physical owner launch")
    snapshot = _object(reader.read_snapshot(
        turn_id=admitted["launchId"], owner_launch_id=owner_id,
    ))
    turn = _object(snapshot.get("turn"))
    owner = _object(snapshot.get("owner"))
    physical = _node_identity(owner)
    if (
        turn.get("turnId") != admitted["launchId"]
        or turn.get("ownerLaunchId") != owner_id or physical["launchId"] != owner_id
        or turn.get("runId") != admitted["runId"] or turn.get("planHash") != admitted["planHash"]
        or owner.get("gatewayNamespace") != transport.worker_namespace
        or any(physical[key] != admitted[key] for key in (
            "environmentId", "sessionId", "ownerEpoch", "placementGeneration",
        ))
        or (owner_id == admitted["launchId"] and physical != admitted)
    ):
        raise ValueError("worker turn and physical owner do not match admission")
    state = admission.admitted.get("state")
    if (
        state not in ("pending", "running", *_TERMINAL)
        or turn.get("state") not in ("running", *_TERMINAL)
        or owner.get("state") not in ("pending", "running", *_TERMINAL)
        or (state in _TERMINAL and state != turn["state"])
        or owner.get("workerCleanupMode") not in _MODES
        or type(owner.get("workerLineageSettled")) is not bool
        or (owner["workerCleanupMode"] == "linux-subreaper"
            and type(owner.get("workerDescendantsReaped")) is not bool)
    ):
        raise ValueError("worker owner state or cleanup evidence is invalid")
    physical.update({
        "namespace": transport.worker_namespace,
        "supervisor": _process(owner.get("supervisor")), "worker": _process(owner.get("worker")),
        "cleanupMode": owner["workerCleanupMode"],
        # This is the node OS boot, distinct from the Gateway's service incarnation.
        "nodeBootId": _positive_text(owner["bootId"], "node boot") if "bootId" in owner else None,
    })
    if "container" in owner:
        container = _object(owner["container"])
        if set(container) != {"engine", "containerId", "engineTarget"} or (
            container["engine"] not in ("docker", "podman")
        ):
            raise ValueError("worker owner container identity is invalid")
        physical["container"] = {
            "engine": container["engine"], "containerId": _digest(container["containerId"]),
            "engineTarget": _digest(container["engineTarget"]),
        }
    result["worker"] = {
        "linked_attempt_id": launch.linked_attempt_id,
        "original_launch_id": admission.original_launch_id, "rearm_index": len(history) - 1,
        "turn_id": admitted["launchId"], "owner_launch_id": owner_id,
        "lineage_sha256": canonical_payload_sha256(history),
        "physical_identity_sha256": canonical_payload_sha256(physical),
    }
    validate_observation(result, phase=launch.phase)
    return result
