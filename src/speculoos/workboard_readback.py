"""Conservative correlation of a private intent with one Workboard runs read.

The Gateway's ``workboard.cards.runs`` result is operational evidence only.
Even a matching accepted launch does not prove a live worker, authorize a retry,
or admit its output into the Speculoos project journal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping
import unicodedata

from .workboard_receipt import DispatchIntentReceipt, workboard_launch_key


@dataclass(frozen=True)
class WorkboardLaunchReadback:
    phase: str
    provisional_run_id: str
    accepted_run_id: str | None = None
    accepted_session_key: str | None = None
    linked_attempt_id: str | None = None
    claim_owner_id: str | None = None
    claim_claimed_at: int | None = None
    launch_claim_owner_id: str | None = None
    launch_claim_generation: int | None = None
    requested_session_key: str | None = None
    prepared_at: int | None = None
    accepted_at: int | None = None

    def __post_init__(self) -> None:
        if self.launch_claim_owner_id is None and self.launch_claim_generation is None:
            return
        owner = _positive_text(self.launch_claim_owner_id, "launch claim owner")
        # Match the Gateway's JavaScript string.length bound in UTF-16 units.
        if len(owner.encode("utf-16-le")) // 2 > 120:
            raise ValueError("Workboard runs launch claim owner exceeds its bound")
        generation = self.launch_claim_generation
        if (
            isinstance(generation, bool)
            or not isinstance(generation, int)
            or not 0 < generation <= 2 ** 53 - 1
        ):
            raise ValueError("Workboard runs launch claim generation must be a positive safe integer")


def _object(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"Workboard runs {field} must be an object")
    return value


def _positive_text(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 240
        or value != value.strip()
        or any(unicodedata.category(char).startswith("C") for char in value)
    ):
        raise ValueError(f"Workboard runs {field} must be bounded safe text")
    return value


def _timestamp(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Workboard runs {field} must be a nonnegative timestamp")
    return value


def inspect_workboard_launch(
    receipt: DispatchIntentReceipt,
    runs: Mapping[str, Any] | None,
) -> WorkboardLaunchReadback:
    """Compare one exact ``cards.runs`` response to a previously read receipt.

    ``unobserved`` means the submission remains indeterminate. Other phases
    identify only Workboard's durable launch association; the task/run/session
    ledger, worker stop, and Manège admission remain separate required gates.
    """

    expected_key = workboard_launch_key(receipt)
    if runs is None:
        return WorkboardLaunchReadback("unobserved", expected_key)
    response = _object(runs, "response")
    card = _object(response.get("card"), "card")
    if card.get("id") != receipt.payload["card_id"]:
        raise ValueError("Workboard runs card does not match dispatch intent")
    attempts = response.get("attempts")
    if not isinstance(attempts, list) or len(attempts) > 200:
        raise ValueError("Workboard runs attempts must be a bounded list")
    if any(not isinstance(item, Mapping) for item in attempts):
        raise ValueError("Workboard runs attempts must contain objects")
    metadata = _object(card.get("metadata") or {}, "card metadata")
    card_attempts = metadata.get("attempts")
    if card_attempts is not None and card_attempts != attempts:
        raise ValueError("Workboard runs attempts disagree with card metadata")
    automation = _object(metadata.get("automation") or {}, "card automation")
    raw_launch = automation.get("launch")
    if raw_launch is None:
        return WorkboardLaunchReadback("unobserved", expected_key)
    launch = _object(raw_launch, "launch")
    if launch.get("provisionalRunId") != expected_key:
        raise ValueError("Workboard launch belongs to a different dispatch intent")
    phase = launch.get("phase")
    if phase not in {"prepared", "accepted", "failed"}:
        raise ValueError("Workboard launch phase is invalid")
    requested_session = _positive_text(launch.get("requestedSessionKey"), "requested session")
    prepared_at = _timestamp(launch.get("preparedAt"), "preparedAt")
    launch_claim = {}
    if "claimOwnerId" in launch or "claimGeneration" in launch:
        owner = launch.get("claimOwnerId")
        generation = launch.get("claimGeneration")
        if owner is None or generation is None:
            raise ValueError("Workboard runs launch claim identity must contain both fields")
        launch_claim = {
            "launch_claim_owner_id": owner,
            "launch_claim_generation": generation,
        }

    claim_owner: str | None = None
    claim_claimed_at: int | None = None
    raw_claim = metadata.get("claim")
    if raw_claim is not None:
        claim = _object(raw_claim, "claim")
        claim_owner = _positive_text(claim.get("ownerId"), "claim owner")
        claimed_at = _timestamp(claim.get("claimedAt"), "claim claimedAt")
        heartbeat_at = _timestamp(claim.get("lastHeartbeatAt"), "claim heartbeat")
        if heartbeat_at < claimed_at:
            raise ValueError("Workboard claim heartbeat predates its claim")
        claim_claimed_at = claimed_at

    if phase == "prepared":
        execution = _object(card.get("execution"), "prepared execution")
        if (
            card.get("runId") != expected_key
            or execution.get("runId") != expected_key
            or card.get("sessionKey") != requested_session
            or execution.get("sessionKey") != requested_session
        ):
            raise ValueError("Workboard prepared launch association is inconsistent")
        return WorkboardLaunchReadback(
            phase, expected_key, claim_owner_id=claim_owner,
            claim_claimed_at=claim_claimed_at, requested_session_key=requested_session,
            prepared_at=prepared_at, **launch_claim,
        )

    if phase == "failed":
        if _timestamp(launch.get("failedAt"), "failedAt") < prepared_at:
            raise ValueError("Workboard launch failure predates preparation")
        return WorkboardLaunchReadback(
            phase, expected_key, claim_owner_id=claim_owner,
            claim_claimed_at=claim_claimed_at, requested_session_key=requested_session,
            prepared_at=prepared_at, **launch_claim,
        )

    accepted_at = _timestamp(launch.get("acceptedAt"), "acceptedAt")
    if accepted_at < prepared_at:
        raise ValueError("Workboard launch acceptance predates preparation")
    accepted_session = _positive_text(launch.get("acceptedSessionKey"), "accepted session")
    accepted_run = launch.get("acceptedRunId")
    if accepted_run is not None:
        accepted_run = _positive_text(accepted_run, "accepted run")
    current_run = accepted_run or expected_key
    card_status = card.get("status")
    if card_status == "running":
        execution = _object(card.get("execution"), "accepted execution")
        if (
            card.get("runId") != current_run
            or execution.get("runId") != current_run
            or card.get("sessionKey") != accepted_session
            or execution.get("sessionKey") != accepted_session
        ):
            raise ValueError("Workboard accepted launch association is inconsistent")
    elif card_status in {"review", "blocked", "done"}:
        for field, expected in (("runId", current_run), ("sessionKey", accepted_session)):
            if card.get(field) is not None and card[field] != expected:
                raise ValueError("Workboard terminal launch association is inconsistent")
        raw_execution = card.get("execution")
        if raw_execution is not None:
            execution = _object(raw_execution, "terminal execution")
            for field, expected in (("runId", current_run), ("sessionKey", accepted_session)):
                if execution.get(field) is not None and execution[field] != expected:
                    raise ValueError("Workboard terminal execution association is inconsistent")
    else:
        raise ValueError("Workboard accepted launch card status is unsupported")
    linked_attempts = [
        item for item in attempts if item.get("runId") == current_run
    ]
    if len(linked_attempts) > 1:
        raise ValueError("Workboard launch has duplicate linked attempts")
    linked_id = None
    if linked_attempts:
        linked = linked_attempts[0]
        linked_id = _positive_text(linked.get("id"), "linked attempt id")
        if linked.get("sessionKey") != accepted_session:
            raise ValueError("Workboard linked attempt session is inconsistent")
    return WorkboardLaunchReadback(
        phase, expected_key, accepted_run, accepted_session, linked_id,
        claim_owner, claim_claimed_at, requested_session_key=requested_session,
        prepared_at=prepared_at, accepted_at=accepted_at, **launch_claim,
    )


__all__ = ["WorkboardLaunchReadback", "inspect_workboard_launch"]
