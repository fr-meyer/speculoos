"""Persist replay-safe parallel reservations in the one Ritournelle private journal.

This boundary records ownership only. It cannot release a hold until an
operational adapter verifies that the worker stopped.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import hashlib
from pathlib import Path
from typing import Any, Callable

import yaml

from .artifacts import ID_RE
from .conflict_reservations import ConflictGraph, build_conflict_graph
from .git_safety import reject_context_overrides
from .parallel_reservations import (
    ReservationEvent,
    ReservationLedger,
    ReservationPolicy,
    new_reservation_ledger,
    reduce_reservation_event,
    replay_reservation_events,
)
from .ritournelle import (
    _load_project_envelope,
    _load_task_contract_summary,
    _reconstruct_anchored_plan,
    _resolve_git_base_head,
    _serialize_json,
    _transactional_replace_journal,
    replay_reducer_state,
)
from .task_metadata import HEX_SHA256_RE, canonical_payload_sha256
from .worker_pool import AdmissionCandidate
from .worker_owner import validate_observation
from .workboard_readback import WorkboardLaunchReadback, _positive_text, _timestamp
from .workboard_receipt import (
    DispatchIntentReceipt, MAX_ATTEMPT, _run_id_for_attempt, workboard_launch_key,
)

_PARALLEL_KEYS = frozenset({
    "schema_version", "graph_sha256", "policy", "policy_sha256",
    "events", "state_sha256",
})
_PARALLEL_V2_KEYS = _PARALLEL_KEYS | {"launch_bindings", "launch_bindings_sha256"}
_EVENT_KEYS = frozenset(ReservationEvent.__dataclass_fields__)
_BINDING_KEYS = frozenset({
    "project_id", "task_id", "reservation_id", "reservation_lease_id",
    "admission_lease_id", "attempt", "task_contract_sha256",
    "normalized_contract_sha256", "receipt_sha256", "intent_run_id",
    "card_id", "launch_key", "phase", "requested_session_key", "prepared_at",
    "launch_claim_owner_id", "launch_claim_generation",
    "accepted_run_id", "accepted_session_key", "accepted_at", "effective_run_id",
})
_ACCEPTED_KEYS = frozenset({
    "phase", "accepted_run_id", "accepted_session_key", "accepted_at", "effective_run_id",
})


def _fail_if_blocked(blockers: list[str]) -> None:
    if blockers:
        raise ValueError("; ".join(blockers))


def _project_context(
    repo: Path, envelope: dict[str, Any], events: list[Any],
) -> tuple[ConflictGraph, dict[str, tuple[dict[str, Any], str]]]:
    blockers: list[str] = []
    state = replay_reducer_state(events, blockers)
    if len(events) != 1 or state.last_sequence != 1:
        blockers.append("parallel reservations require an unstarted serial journal")
    anchored = _reconstruct_anchored_plan(repo, envelope, blockers)
    if anchored is None:
        blockers.append("parallel reservations require an intact source plan")
    elif (
        state.plan_sha256 != canonical_payload_sha256(anchored)
        or envelope.get("source") != anchored["source"]
        or envelope.get("task_contracts") != anchored["task_contracts"]
    ):
        blockers.append("parallel reservation source plan binding changed")
    source = envelope.get("source")
    source_head = source.get("head_sha") if isinstance(source, dict) else None
    if _resolve_git_base_head(repo, "dev") != source_head:
        blockers.append("parallel reservation source dev head is stale")
    _fail_if_blocked(blockers)

    contracts: list[dict[str, Any]] = []
    source_contracts: dict[str, tuple[dict[str, Any], str]] = {}
    for summary in envelope["task_contracts"]:
        if not isinstance(summary, dict):
            raise ValueError("parallel reservation contract summary is malformed")
        _load_task_contract_summary(repo, envelope["id"], summary, blockers)
        _fail_if_blocked(blockers)
        raw = (repo / summary["path"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != summary["sha256"]:
            raise ValueError("parallel reservation contract changed during read")
        payload = yaml.safe_load(raw)
        if not isinstance(payload, dict):
            raise ValueError("parallel reservation contract must be a mapping")
        contracts.append(payload)
        source_contracts[summary["task_id"]] = (payload, summary["sha256"])
    return build_conflict_graph(contracts), source_contracts


def _policy_payload(policy: ReservationPolicy) -> dict[str, Any]:
    return {
        "max_ttl_seconds": policy.max_ttl_seconds,
        "resource_limits": [list(item) for item in sorted(policy.resource_limits)],
    }


def _load_ledger(
    journal: dict[str, Any],
    graph: ConflictGraph,
    policy: ReservationPolicy,
    project_id: str,
    source_contracts: dict[str, tuple[dict[str, Any], str]],
) -> tuple[ReservationLedger, list[dict[str, Any]], list[dict[str, Any]]]:
    if "local_execution" in journal:
        raise ValueError("local execution owns the project journal")
    if "parallel_reservations" not in journal:
        return new_reservation_ledger(graph, policy), [], []
    saved = journal["parallel_reservations"]
    if not isinstance(saved, dict) or (
        (saved.get("schema_version") == "1" and set(saved) != _PARALLEL_KEYS)
        or (saved.get("schema_version") in ("2", "3") and set(saved) != _PARALLEL_V2_KEYS)
        or saved.get("schema_version") not in ("1", "2", "3")
    ):
        raise ValueError("parallel reservation journal shape is invalid")
    if (
        saved["graph_sha256"] != graph.graph_sha256
        or saved["policy"] != _policy_payload(policy)
        or saved["policy_sha256"] != policy.digest
    ):
        raise ValueError("parallel reservation journal graph or policy changed")
    raw_events = saved["events"]
    if not isinstance(raw_events, list):
        raise ValueError("parallel reservation events must be a list")
    events: list[ReservationEvent] = []
    seen: set[str] = set()
    for raw in raw_events:
        if not isinstance(raw, dict) or set(raw) != _EVENT_KEYS:
            raise ValueError("parallel reservation event shape is invalid")
        event = ReservationEvent(**raw)
        if not isinstance(event.event_id, str):
            raise ValueError("parallel reservation event id is invalid")
        if event.kind == "release":
            raise ValueError("parallel reservation release requires a verified-stop adapter")
        if event.event_id in seen:
            raise ValueError("parallel reservation journal repeats an event id")
        seen.add(event.event_id)
        events.append(event)
    ledger = replay_reservation_events(graph, policy, events)
    if ledger.state_sha256 != saved["state_sha256"]:
        raise ValueError("parallel reservation journal state digest mismatch")
    bindings: list[dict[str, Any]] = []
    if saved["schema_version"] in ("2", "3"):
        bindings = saved["launch_bindings"]
        if not isinstance(bindings, list) or len(bindings) > len(graph.tasks):
            raise ValueError("parallel launch bindings must be a bounded list")
        if _bindings_digest(bindings) != saved["launch_bindings_sha256"]:
            raise ValueError("parallel launch binding digest mismatch")
        seen_tasks: set[str] = set()
        for binding in bindings:
            _validate_binding(binding, project_id, graph, ledger, source_contracts)
            if binding["task_id"] in seen_tasks:
                raise ValueError("parallel launch journal repeats a reservation binding")
            seen_tasks.add(binding["task_id"])
        if any("observation" in item for item in bindings) != (saved["schema_version"] == "3"):
            raise ValueError("parallel launch observation schema changed")
        if bindings != sorted(bindings, key=lambda item: item["task_id"]):
            raise ValueError("parallel launch bindings must be in task order")
    return ledger, raw_events, bindings


def collect_parallel_reservation_step(
    repo: Path,
    project_id: str,
    policy: ReservationPolicy,
    event: ReservationEvent,
    *,
    apply: bool = False,
    confirmation: str | None = None,
) -> dict[str, Any]:
    """Plan or append one ownership event with exact-content confirmation.

    Release is intentionally unavailable until the operational owner supplies
    a verified worker-stop adapter. Expired leases continue to hold claims.
    """
    if not isinstance(project_id, str) or not ID_RE.fullmatch(project_id):
        raise ValueError("parallel reservation project id must be slug-safe")
    if event.kind == "release":
        raise ValueError("parallel reservation release requires a verified-stop adapter")
    reject_context_overrides()
    blockers: list[str] = []
    loaded = _load_project_envelope(repo, project_id, blockers)
    _fail_if_blocked(blockers)
    if loaded is None:
        raise ValueError("parallel reservation project journal is unavailable")
    envelope, expected_content = loaded
    journal = envelope["journal"]
    if not isinstance(journal, dict) or not isinstance(journal.get("events"), list):
        raise ValueError("parallel reservation project journal is malformed")
    graph, source_contracts = _project_context(repo, envelope, journal["events"])
    ledger, events, bindings = _load_ledger(
        journal, graph, policy, project_id, source_contracts,
    )
    next_ledger = reduce_reservation_event(graph, policy, ledger, event)
    replay = next_ledger is ledger
    if replay:
        return {
            "status": "replayed",
            "written": False,
            "graph_sha256": graph.graph_sha256,
            "state_sha256": ledger.state_sha256,
            "confirmation": None,
        }

    revised = deepcopy(envelope)
    revised_journal = revised["journal"]
    revised_journal["parallel_reservations"] = {
        "schema_version": "1",
        "graph_sha256": graph.graph_sha256,
        "policy": _policy_payload(policy),
        "policy_sha256": policy.digest,
        "events": [*events, asdict(event)],
        "state_sha256": next_ledger.state_sha256,
    }
    version = journal.get("parallel_reservations", {}).get("schema_version")
    if version in ("2", "3"):
        revised_journal["parallel_reservations"].update({
            "schema_version": version,
            "launch_bindings": bindings,
            "launch_bindings_sha256": _bindings_digest(bindings),
        })
    new_content = _serialize_json(revised)
    plan_sha256 = hashlib.sha256(new_content).hexdigest()
    written = False
    if apply:
        if confirmation != plan_sha256:
            raise ValueError("parallel reservation apply requires the exact dry-run confirmation")
        written, blockers = _transactional_replace_journal(
            repo, project_id, expected_content, new_content,
        )
        _fail_if_blocked(blockers)
        if not written:
            raise ValueError("parallel reservation journal append did not commit")
    return {
        "status": "applied" if written else "planned",
        "written": written,
        "graph_sha256": graph.graph_sha256,
        "state_sha256": next_ledger.state_sha256,
        "lease_ids": [lease.lease_id for lease in next_ledger.leases],
        "confirmation": plan_sha256,
    }


def _bindings_digest(bindings: list[dict[str, Any]]) -> str:
    return canonical_payload_sha256({
        "interface": "parallel-launch-bindings-v1", "bindings": bindings,
    })


def _validate_binding(
    binding: object,
    project_id: str,
    graph: ConflictGraph,
    ledger: ReservationLedger,
    source_contracts: dict[str, tuple[dict[str, Any], str]],
) -> None:
    if not isinstance(binding, dict) or set(binding) not in (
        _BINDING_KEYS, _BINDING_KEYS | {"observation"},
    ):
        raise ValueError("parallel launch binding shape is invalid")
    if "observation" in binding:
        validate_observation(binding["observation"], phase=binding["phase"])
    task_id = binding["task_id"]
    if not isinstance(task_id, str) or task_id not in source_contracts:
        raise ValueError("parallel launch binding task is not in the source plan")
    task = next(item for item in graph.tasks if item.task_id == task_id)
    lease = next((item for item in ledger.leases if item.task_id == task_id), None)
    if (
        binding["project_id"] != project_id
        or binding["reservation_id"] != task.reservation_id
        or lease is None
        or lease.status not in {"held", "expired"}
        or binding["reservation_lease_id"] != lease.lease_id
    ):
        raise ValueError("parallel launch binding does not match the retained reservation lease")
    contract, raw_sha256 = source_contracts[task_id]
    normalized = AdmissionCandidate.from_contract(contract).normalized_contract_sha256
    if (
        binding["task_contract_sha256"] != raw_sha256
        or binding["normalized_contract_sha256"] != normalized
    ):
        raise ValueError("parallel launch binding source contract identity changed")
    for field in ("receipt_sha256", "admission_lease_id"):
        if not isinstance(binding[field], str) or not HEX_SHA256_RE.fullmatch(binding[field]):
            raise ValueError(f"parallel launch binding {field} must be lowercase SHA-256")
    attempt = binding["attempt"]
    if isinstance(attempt, bool) or not isinstance(attempt, int) or not 1 <= attempt <= MAX_ATTEMPT:
        raise ValueError("parallel launch binding attempt is out of bounds")
    expected_run = _run_id_for_attempt(
        project_id, task_id, binding["card_id"], binding["admission_lease_id"],
        task.reservation_id, attempt,
    )
    if binding["intent_run_id"] != expected_run:
        raise ValueError("parallel launch binding dispatch attempt identity changed")
    key_receipt = DispatchIntentReceipt(
        expected_run, binding["receipt_sha256"],
        {"card_id": binding["card_id"], "run_id": expected_run},
    )
    if binding["launch_key"] != workboard_launch_key(key_receipt):
        raise ValueError("parallel launch binding launch key changed")
    _positive_text(binding["requested_session_key"], "binding requested session")
    prepared_at = _timestamp(binding["prepared_at"], "binding preparedAt")
    if binding["launch_claim_owner_id"] is None or binding["launch_claim_generation"] is None:
        raise ValueError("parallel launch binding requires immutable launch claim identity")
    WorkboardLaunchReadback(
        binding["phase"], binding["launch_key"],
        launch_claim_owner_id=binding["launch_claim_owner_id"],
        launch_claim_generation=binding["launch_claim_generation"],
    )
    if binding["phase"] == "prepared":
        if any(binding[field] is not None for field in _ACCEPTED_KEYS - {"phase"}):
            raise ValueError("parallel prepared launch cannot contain accepted identity")
    elif binding["phase"] == "accepted":
        if _timestamp(binding["accepted_at"], "binding acceptedAt") < prepared_at:
            raise ValueError("parallel launch acceptance predates preparation")
        _positive_text(binding["accepted_session_key"], "binding accepted session")
        if binding["accepted_run_id"] is not None:
            _positive_text(binding["accepted_run_id"], "binding accepted run")
        if binding["effective_run_id"] != (binding["accepted_run_id"] or binding["launch_key"]):
            raise ValueError("parallel launch effective run identity changed")
    else:
        raise ValueError("parallel launch binding phase is unsupported")


def collect_parallel_launch_binding(
    repo: Path,
    project_id: str,
    policy: ReservationPolicy,
    *,
    receipt: DispatchIntentReceipt,
    reservation_lease_id: str,
    read_launch: Callable[[], WorkboardLaunchReadback],
    verify_receipt: Callable[[], None],
    observe: Callable[[WorkboardLaunchReadback], dict[str, Any]] | None = None,
    owner_export_sha256: str | None = None,
    apply: bool = False,
    confirmation: str | None = None,
) -> dict[str, Any]:
    """Persist fresh correlation only; never release, admit output, or redispatch.

    The operational dispatch owner supplies the live reader and private receipt
    verifier. Stored bindings are historical association, never live authority.
    """
    if not isinstance(project_id, str) or not ID_RE.fullmatch(project_id):
        raise ValueError("parallel launch project id must be slug-safe")
    reject_context_overrides()
    blockers: list[str] = []
    loaded = _load_project_envelope(repo, project_id, blockers)
    _fail_if_blocked(blockers)
    if loaded is None:
        raise ValueError("parallel launch project journal is unavailable")
    envelope, expected_content = loaded

    def context():
        journal = envelope["journal"]
        if not isinstance(journal, dict) or not isinstance(journal.get("events"), list):
            raise ValueError("parallel launch project journal is malformed")
        graph, contracts = _project_context(repo, envelope, journal["events"])
        ledger, events, bindings = _load_ledger(
            journal, graph, policy, project_id, contracts,
        )
        return graph, contracts, ledger, events, bindings

    graph, contracts, ledger, events, bindings = context()
    payload = receipt.payload
    task_id = payload["task_id"]
    if payload["project_id"] != project_id or task_id not in contracts:
        raise ValueError("parallel launch receipt does not match the source project")
    held = next((lease for lease in ledger.leases if lease.task_id == task_id), None)
    if held is None or held.lease_id != reservation_lease_id:
        raise ValueError("parallel launch receipt requires the exact retained reservation lease")
    launch = read_launch()

    def verify_current() -> None:
        reject_context_overrides()
        current = _load_project_envelope(repo, project_id, blockers)
        _fail_if_blocked(blockers)
        if current is None or current[1] != expected_content:
            raise ValueError("parallel launch journal changed during readback")
        context()  # Recheck source dev, contract bytes, and retained lease.
        verify_receipt()

    verify_current()
    safety = {
        "correlation_only": True, "release_authorized": False,
        "worker_output_admitted": False, "redispatch_performed": False,
        "authenticated_transport_implemented": False,
    }
    if launch.phase not in {"prepared", "accepted"}:
        return {
            **safety, "status": "blocked", "written": False, "confirmation": None,
            "launch_phase": launch.phase, "blockers": ["matching_launch_required"],
        }
    if launch.launch_claim_owner_id is None or launch.launch_claim_generation is None:
        return {
            **safety, "status": "blocked", "written": False, "confirmation": None,
            "launch_phase": launch.phase, "blockers": ["immutable_launch_claim_identity_required"],
        }
    binding = {
        "project_id": project_id, "task_id": task_id,
        "reservation_id": payload["reservation_id"],
        "reservation_lease_id": reservation_lease_id,
        "admission_lease_id": payload["lease_id"], "attempt": payload["attempt"],
        "task_contract_sha256": contracts[task_id][1],
        "normalized_contract_sha256": payload["contract_sha256"],
        "receipt_sha256": receipt.sha256, "intent_run_id": receipt.run_id,
        "card_id": payload["card_id"], "launch_key": launch.provisional_run_id,
        "phase": launch.phase, "requested_session_key": launch.requested_session_key,
        "prepared_at": launch.prepared_at,
        "launch_claim_owner_id": launch.launch_claim_owner_id,
        "launch_claim_generation": launch.launch_claim_generation,
        "accepted_run_id": launch.accepted_run_id,
        "accepted_session_key": launch.accepted_session_key, "accepted_at": launch.accepted_at,
        "effective_run_id": (
            launch.accepted_run_id or launch.provisional_run_id
        ) if launch.phase == "accepted" else None,
    }
    if observe is not None:
        binding["observation"] = observe(launch)
        verify_current()
    _validate_binding(binding, project_id, graph, ledger, contracts)
    prior = next((item for item in bindings if item["task_id"] == task_id), None)
    if prior is not None:
        if prior == binding:
            return {
                **safety, "status": "replayed", "written": False,
                "confirmation": None, "launch_phase": binding["phase"],
                "binding_sha256": canonical_payload_sha256(binding),
                "pending": binding["phase"] == "prepared",
            }
        # A legacy correlation may acquire a verified Gateway binding, then
        # an admitted node owner. Neither may be removed or silently replaced.
        immutable = _BINDING_KEYS
        if prior["phase"] == "prepared" and binding["phase"] == "accepted":
            immutable = immutable - _ACCEPTED_KEYS
        if any(prior[key] != binding[key] for key in immutable):
            raise ValueError("parallel launch immutable binding changed")
        if "observation" in prior:
            old = prior["observation"]
            new = binding.get("observation")
            if not new or new["gateway"] != old["gateway"] or (
                old["worker"] is not None and new["worker"] != old["worker"]
            ):
                raise ValueError("parallel launch immutable owner observation changed")
    next_bindings = sorted(
        [item for item in bindings if item["task_id"] != task_id] + [binding],
        key=lambda item: item["task_id"],
    )
    revised = deepcopy(envelope)
    revised["journal"]["parallel_reservations"] = {
        "schema_version": "3" if any("observation" in item for item in next_bindings) else "2",
        "graph_sha256": graph.graph_sha256,
        "policy": _policy_payload(policy), "policy_sha256": policy.digest,
        "events": events, "state_sha256": ledger.state_sha256,
        "launch_bindings": next_bindings,
        "launch_bindings_sha256": _bindings_digest(next_bindings),
    }
    new_content = _serialize_json(revised)
    plan_sha256 = hashlib.sha256(new_content).hexdigest()
    written = False
    if owner_export_sha256 is not None:
        if observe is None or binding["observation"]["worker"] is None:
            raise ValueError("owner export requires verified worker correlation")
        plan_sha256 = canonical_payload_sha256({
            "journal_sha256": plan_sha256, "owner_export_sha256": owner_export_sha256,
        })
    if apply:
        if confirmation != plan_sha256:
            raise ValueError("parallel launch apply requires the exact dry-run confirmation")
        if observe is not None:
            # Repeat the authenticated read immediately before entering the
            # journal transaction. Never hold its lock across an external call.
            fresh = read_launch()
            if fresh != launch or observe(fresh) != binding["observation"]:
                raise ValueError("parallel launch observation changed before commit")
        reject_context_overrides()
        written, transaction_blockers = _transactional_replace_journal(
            repo, project_id, expected_content, new_content, before_commit=verify_current,
        )
        _fail_if_blocked(transaction_blockers)
        if not written:
            raise ValueError("parallel launch binding did not commit")
    return {
        **safety, "status": "applied" if written else "planned", "written": written,
        "confirmation": plan_sha256, "launch_phase": binding["phase"],
        "binding_sha256": canonical_payload_sha256(binding),
        "pending": binding["phase"] == "prepared",
    }


__all__ = ["collect_parallel_reservation_step", "collect_parallel_launch_binding"]
