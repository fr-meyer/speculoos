"""Read-only inspection of a proposed exact-run worker-stop claim.

This module checks correlation and shape only. Neither the receipt nor a
caller-supplied owner claim authenticates the worker owner. The operational
reservation journal must continue to reject release until a trusted owner
readback and an immutable claim-generation fence are available.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .task_metadata import canonical_payload_sha256
from .workboard_readback import WorkboardLaunchReadback
from .workboard_receipt import DispatchIntentReceipt, workboard_launch_key

_STOP_FIELDS = frozenset({
    "schema_version", "project_id", "task_id", "card_id",
    "reservation_id", "lease_id", "attempt", "receipt_sha256",
    "launch_key", "run_id", "session_key", "owner_id",
    "owner_instance_id", "claim_generation", "fence_generation",
    "stopped_at", "observed_at", "session_state", "claim_state",
    "active_run_id", "active_session_key",
})
_MAX_TEXT = 240


@dataclass(frozen=True)
class WorkerStopCandidate:
    phase: str
    blockers: tuple[str, ...]
    candidate_sha256: str | None

    @property
    def release_authorized(self) -> bool:
        return False


def _text(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_TEXT
        or value != value.strip()
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError(f"worker stop {field} must be bounded safe text")
    return value


def _number(value: object, field: str, *, positive: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < int(positive):
        raise ValueError(f"worker stop {field} must be a valid integer")
    return value


def inspect_worker_stop_candidate(
    receipt: DispatchIntentReceipt,
    launch: WorkboardLaunchReadback,
    owner_claim: Mapping[str, Any] | None,
) -> WorkerStopCandidate:
    """Inspect an owner claim without granting permission to release a lease.

    An authenticated owner reader is still required. When Workboard supplies
    a saved launch claim identity, the proposed claim must match it as well as
    any current claim. This correlation never authenticates the supplied
    payload or verifies the owner's stop/fence readback.
    """

    if not isinstance(receipt, DispatchIntentReceipt):
        raise TypeError("worker stop requires a dispatch intent receipt")
    if not isinstance(launch, WorkboardLaunchReadback):
        raise TypeError("worker stop requires a Workboard launch readback")
    payload = receipt.payload
    if not isinstance(payload, dict):
        raise ValueError("worker stop receipt payload is invalid")
    unsigned = {key: value for key, value in payload.items() if key != "receipt_sha256"}
    if (
        payload.get("receipt_sha256") != receipt.sha256
        or canonical_payload_sha256(unsigned) != receipt.sha256
    ):
        raise ValueError("worker stop receipt digest does not match its payload")
    expected_key = workboard_launch_key(receipt)
    if launch.provisional_run_id != expected_key:
        raise ValueError("worker stop launch key does not match the receipt")
    if launch.phase != "accepted":
        return WorkerStopCandidate(
            "insufficient", ("accepted_launch_required",), None,
        )
    session_key = _text(launch.accepted_session_key, "accepted session")
    run_id = _text(
        launch.accepted_run_id or launch.provisional_run_id, "accepted run",
    )
    if owner_claim is None:
        return WorkerStopCandidate(
            "insufficient", ("trusted_owner_stop_readback_missing",), None,
        )
    if not isinstance(owner_claim, Mapping) or set(owner_claim) != _STOP_FIELDS:
        raise ValueError("worker stop claim fields are invalid")
    if owner_claim.get("schema_version") != "0.1":
        raise ValueError("worker stop claim schema version is unsupported")
    expected = {
        "project_id": payload.get("project_id"),
        "task_id": payload.get("task_id"),
        "card_id": payload.get("card_id"),
        "reservation_id": payload.get("reservation_id"),
        "lease_id": payload.get("lease_id"),
        "attempt": payload.get("attempt"),
        "receipt_sha256": receipt.sha256,
        "launch_key": expected_key,
        "run_id": run_id,
        "session_key": session_key,
    }
    for field, value in expected.items():
        if owner_claim.get(field) != value:
            raise ValueError(f"worker stop claim {field} does not match dispatch")
    owner_id = _text(owner_claim.get("owner_id"), "owner id")
    _text(owner_claim.get("owner_instance_id"), "owner instance id")
    if launch.claim_owner_id is not None and owner_id != launch.claim_owner_id:
        raise ValueError("worker stop owner does not match Workboard claim")
    claim_generation = _number(
        owner_claim.get("claim_generation"), "claim generation", positive=True,
    )
    fence_generation = _number(
        owner_claim.get("fence_generation"), "fence generation", positive=True,
    )
    if launch.launch_claim_generation is not None:
        if owner_id != launch.launch_claim_owner_id:
            raise ValueError("worker stop owner does not match launch claim")
        if claim_generation != launch.launch_claim_generation:
            raise ValueError("worker stop generation does not match launch claim")
        if (
            launch.claim_claimed_at is not None
            and launch.claim_claimed_at != launch.launch_claim_generation
        ):
            raise ValueError("worker stop current Workboard claim differs from launch identity")
    if fence_generation < claim_generation:
        raise ValueError("worker stop fence predates the claim generation")
    stopped_at = _number(owner_claim.get("stopped_at"), "stopped_at")
    observed_at = _number(owner_claim.get("observed_at"), "observed_at")
    if observed_at < stopped_at:
        raise ValueError("worker stop observation predates stop")
    if launch.claim_claimed_at is not None and stopped_at < launch.claim_claimed_at:
        raise ValueError("worker stop predates Workboard claim")
    if launch.launch_claim_generation is not None and stopped_at < launch.launch_claim_generation:
        raise ValueError("worker stop predates launch claim")
    if (
        owner_claim.get("session_state") != "stopped"
        or owner_claim.get("claim_state") != "released"
        or owner_claim.get("active_run_id") is not None
        or owner_claim.get("active_session_key") is not None
    ):
        return WorkerStopCandidate(
            "insufficient", ("owner_still_reports_active_work",), None,
        )
    candidate_sha256 = canonical_payload_sha256({
        "interface": "speculoos-worker-stop-candidate-v1",
        "claim": dict(owner_claim),
    })
    return WorkerStopCandidate(
        "candidate",
        (
            "trusted_owner_authentication_required",
            *(
                ("immutable_launch_claim_generation_required",)
                if launch.launch_claim_generation is None else ()
            ),
            "owner_fence_readback_required",
        ),
        candidate_sha256,
    )


__all__ = ["WorkerStopCandidate", "inspect_worker_stop_candidate"]
