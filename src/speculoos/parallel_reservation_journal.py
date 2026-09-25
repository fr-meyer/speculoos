"""Persist replay-safe parallel reservations in the one Ritournelle private journal.

This boundary records ownership only. It cannot release a hold until an
operational adapter verifies that the worker stopped.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import hashlib
from pathlib import Path
from typing import Any

import yaml

from .artifacts import ID_RE
from .conflict_reservations import ConflictGraph, build_conflict_graph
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
from .task_metadata import canonical_payload_sha256

_PARALLEL_KEYS = frozenset({
    "schema_version", "graph_sha256", "policy", "policy_sha256",
    "events", "state_sha256",
})
_EVENT_KEYS = frozenset(ReservationEvent.__dataclass_fields__)


def _fail_if_blocked(blockers: list[str]) -> None:
    if blockers:
        raise ValueError("; ".join(blockers))


def _project_graph(repo: Path, envelope: dict[str, Any], events: list[Any]) -> ConflictGraph:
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
    return build_conflict_graph(contracts)


def _policy_payload(policy: ReservationPolicy) -> dict[str, Any]:
    return {
        "max_ttl_seconds": policy.max_ttl_seconds,
        "resource_limits": [list(item) for item in sorted(policy.resource_limits)],
    }


def _load_ledger(
    journal: dict[str, Any],
    graph: ConflictGraph,
    policy: ReservationPolicy,
) -> tuple[ReservationLedger, list[dict[str, Any]]]:
    if "parallel_reservations" not in journal:
        return new_reservation_ledger(graph, policy), []
    saved = journal["parallel_reservations"]
    if not isinstance(saved, dict) or set(saved) != _PARALLEL_KEYS:
        raise ValueError("parallel reservation journal shape is invalid")
    if (
        saved["schema_version"] != "1"
        or saved["graph_sha256"] != graph.graph_sha256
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
    return ledger, raw_events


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
    blockers: list[str] = []
    loaded = _load_project_envelope(repo, project_id, blockers)
    _fail_if_blocked(blockers)
    if loaded is None:
        raise ValueError("parallel reservation project journal is unavailable")
    envelope, expected_content = loaded
    journal = envelope["journal"]
    if not isinstance(journal, dict) or not isinstance(journal.get("events"), list):
        raise ValueError("parallel reservation project journal is malformed")
    graph = _project_graph(repo, envelope, journal["events"])
    ledger, events = _load_ledger(journal, graph, policy)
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


__all__ = ["collect_parallel_reservation_step"]
