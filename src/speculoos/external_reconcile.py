"""Pure crash-safe reconciliation for Ritournelle external actions.

The planner in this module is deliberately provider-free. It replays a private
append-only action journal, compares caller-supplied observations, and emits a
fail-closed plan. It never invokes Git, GitHub, Workboard, or another remote
service and never mutates the journal or a repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .task_metadata import canonical_payload_sha256

EXTERNAL_RECONCILE_INTERFACE_VERSION = "1"

ACTION_KINDS = frozenset({"push", "pr", "review", "merge", "advancement", "cleanup"})
_ACTION_KIND_ALIASES = {
    "pr_create": "pr",
    "pull_request": "pr",
    "review_request": "review",
    "advance": "advancement",
    "integration": "advancement",
    "delete": "cleanup",
}
JOURNAL_STATUSES = frozenset(
    {"planned", "started", "pending", "completed", "failed", "stale", "indeterminate"}
)
_JOURNAL_SAME_ATTEMPT_TRANSITIONS = {
    "planned": JOURNAL_STATUSES,
    "started": frozenset({"started", "pending", "completed", "failed", "stale", "indeterminate"}),
    "pending": frozenset({"pending", "completed", "failed", "stale", "indeterminate"}),
    "completed": frozenset({"completed"}),
    "failed": frozenset({"failed"}),
    "stale": frozenset({"stale"}),
    "indeterminate": frozenset({"indeterminate", "completed", "failed", "stale"}),
}
_RETRYABLE_JOURNAL_STATUSES = frozenset({"failed", "stale"})
_NEW_ATTEMPT_INITIAL_STATUSES = frozenset({"planned", "started", "pending"})

OBSERVATION_STATUSES = frozenset(
    {"absent", "pending", "completed", "failed", "stale", "indeterminate"}
)
REMOTE_OBJECT_STATUSES = OBSERVATION_STATUSES - {"absent"}
OUTCOME_STATUSES = frozenset(
    {"not_started", "pending", "completed", "failed", "stale", "indeterminate"}
)

_HEX = frozenset("0123456789abcdef")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe(value: object, *, field: str, max_length: int = 512) -> str:
    text = _text(value)
    if (
        not text
        or len(text) > max_length
        or any(ord(char) < 32 or char.isspace() for char in text)
        or "//" in text
        or ".." in text
    ):
        raise ValueError(f"external reconciliation {field} is unsafe")
    return text


def _kind(value: object, *, field: str = "kind") -> str:
    raw = _text(value).lower()
    normalized = _ACTION_KIND_ALIASES.get(raw, raw)
    if normalized not in ACTION_KINDS:
        raise ValueError(f"external reconciliation {field} is unsupported: {raw}")
    return normalized


def _digest(value: object, *, field: str, allow_empty: bool = False) -> str:
    text = _text(value).lower()
    if not text and allow_empty:
        return ""
    if len(text) != 64 or any(char not in _HEX for char in text):
        raise ValueError(f"external reconciliation {field} must be a lowercase SHA-256 digest")
    return text


def _head(value: object, *, field: str, allow_empty: bool = True) -> str:
    text = _text(value).lower()
    if not text and allow_empty:
        return ""
    if len(text) not in {40, 64} or any(char not in _HEX for char in text):
        raise ValueError(f"external reconciliation {field} must be a Git object id")
    return text


def _non_negative(value: object, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"external reconciliation {field} must be a non-negative integer")
    return value


def _status(value: object, *, field: str, accepted: frozenset[str]) -> str:
    text = _text(value).lower()
    if text not in accepted:
        raise ValueError(f"external reconciliation {field} is unsupported: {text}")
    return text


def make_idempotency_key(
    repository: str,
    project_id: str,
    task_id: str,
    kind: str,
    expected_head_sha: str = "",
    payload_sha256: str = "",
) -> str:
    """Return a stable identity for one intended external action.

    The key is derived only from immutable action identity and exact payload
    digests. It intentionally excludes attempts, timestamps, worker names, and
    provider-generated IDs so a restart cannot create a second action key.
    """

    normalized_kind = _kind(kind)
    normalized_repository = _safe(repository, field="repository")
    normalized_project = _safe(project_id, field="project_id")
    normalized_task = _safe(task_id, field="task_id")
    normalized_head = _head(expected_head_sha, field="expected_head_sha")
    normalized_payload = _digest(payload_sha256, field="payload_sha256", allow_empty=True)
    material = {
        "repository": normalized_repository,
        "project_id": normalized_project,
        "task_id": normalized_task,
        "kind": normalized_kind,
        "expected_head_sha": normalized_head,
        "payload_sha256": normalized_payload,
    }
    return f"speculoos:{EXTERNAL_RECONCILE_INTERFACE_VERSION}:{canonical_payload_sha256(material)}"


# Readable aliases used by callers that prefer action-oriented naming.
idempotency_key_for_action = make_idempotency_key
stable_idempotency_key = make_idempotency_key


@dataclass(frozen=True)
class ExternalAction:
    """Immutable description of one external operation intent."""

    action_id: str
    kind: str
    idempotency_key: str
    repository: str
    project_id: str
    task_id: str
    expected_head_sha: str = ""
    payload_sha256: str = ""
    attempts: int = 0

    @classmethod
    def create(
        cls,
        *,
        repository: str,
        project_id: str,
        task_id: str,
        kind: str,
        payload: object | None = None,
        payload_sha256: str | None = None,
        expected_head_sha: str = "",
        action_id: str | None = None,
        idempotency_key: str | None = None,
        attempts: int = 0,
    ) -> "ExternalAction":
        normalized_kind = _kind(kind)
        normalized_repository = _safe(repository, field="repository")
        normalized_project = _safe(project_id, field="project_id")
        normalized_task = _safe(task_id, field="task_id")
        normalized_head = _head(expected_head_sha, field="expected_head_sha")
        supplied_digest = None if payload_sha256 is None else _text(payload_sha256)
        if not supplied_digest:
            normalized_payload = canonical_payload_sha256(
                payload if payload is not None else {}
            )
        else:
            normalized_payload = _digest(
                supplied_digest,
                field="payload_sha256",
                allow_empty=False,
            )
            if payload is not None:
                actual_payload = canonical_payload_sha256(payload)
                if actual_payload != normalized_payload:
                    raise ValueError(
                        "external reconciliation payload_sha256 does not match payload"
                    )
        derived_key = make_idempotency_key(
            normalized_repository,
            normalized_project,
            normalized_task,
            normalized_kind,
            normalized_head,
            normalized_payload,
        )
        if idempotency_key is not None and _text(idempotency_key) != derived_key:
            raise ValueError("external reconciliation idempotency key is not bound to immutable action fields")
        key = derived_key
        identifier = _safe(action_id or key, field="action_id")
        return cls(
            action_id=identifier,
            kind=normalized_kind,
            idempotency_key=key,
            repository=normalized_repository,
            project_id=normalized_project,
            task_id=normalized_task,
            expected_head_sha=normalized_head,
            payload_sha256=normalized_payload,
            attempts=_non_negative(attempts, field="attempts"),
        )

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ExternalAction":
        if not isinstance(value, Mapping):
            raise ValueError("external reconciliation action must be a mapping")
        payload_digest = value.get("payload_sha256")
        payload = value.get("payload")
        return cls.create(
            repository=_text(value.get("repository")),
            project_id=_text(value.get("project_id") or value.get("project")),
            task_id=_text(value.get("task_id") or value.get("task")),
            kind=_text(value.get("kind") or value.get("action_kind")),
            payload=payload,
            payload_sha256=payload_digest,
            expected_head_sha=_text(value.get("expected_head_sha") or value.get("head_sha")),
            action_id=_text(value.get("action_id") or value.get("intent_id") or value.get("id")) or None,
            idempotency_key=_text(value.get("idempotency_key")) or None,
            attempts=_non_negative(value.get("attempts"), field="attempts"),
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "kind": self.kind,
            "idempotency_key": self.idempotency_key,
            "repository": self.repository,
            "project_id": self.project_id,
            "task_id": self.task_id,
            "expected_head_sha": self.expected_head_sha,
            "payload_sha256": self.payload_sha256,
            "attempts": self.attempts,
        }


@dataclass(frozen=True)
class ExternalJournalEvent:
    """One append-only private journal record."""

    sequence: int
    event_id: str
    action_id: str
    idempotency_key: str
    status: str
    kind: str = ""
    attempt: int = 0
    remote_id: str = ""
    expected_head_sha: str = ""
    payload_sha256: str = ""

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ExternalJournalEvent":
        sequence = value.get("sequence")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise ValueError("external reconciliation journal sequence must be positive")
        status = _text(value.get("status") or value.get("phase")) or "planned"
        status = _status(status, field="journal status", accepted=JOURNAL_STATUSES)
        return cls(
            sequence=sequence,
            event_id=_safe(value.get("event_id") or value.get("id"), field="event_id"),
            action_id=_safe(value.get("action_id") or value.get("intent_id"), field="action_id"),
            idempotency_key=_safe(value.get("idempotency_key"), field="idempotency_key", max_length=1024),
            status=status,
            kind=_kind(value.get("kind"), field="journal kind") if _text(value.get("kind")) else "",
            attempt=_non_negative(value.get("attempt"), field="attempt"),
            remote_id=_safe(value.get("remote_id"), field="remote_id") if _text(value.get("remote_id")) else "",
            expected_head_sha=_head(value.get("expected_head_sha"), field="expected_head_sha"),
            payload_sha256=_digest(value.get("payload_sha256"), field="payload_sha256", allow_empty=True),
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "event_id": self.event_id,
            "action_id": self.action_id,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "kind": self.kind,
            "attempt": self.attempt,
            "remote_id": self.remote_id,
            "expected_head_sha": self.expected_head_sha,
            "payload_sha256": self.payload_sha256,
        }


# Compatibility name for journal-oriented callers.
JournalEvent = ExternalJournalEvent


def _outcome_for_journal(status: str) -> str:
    if status == "planned":
        return "not_started"
    if status in {"started", "pending"}:
        return "pending"
    return status


@dataclass(frozen=True)
class ReplayedAction:
    action_id: str
    idempotency_key: str
    status: str
    attempts: int
    sequence: int
    kind: str = ""
    remote_id: str = ""
    expected_head_sha: str = ""
    payload_sha256: str = ""

    @property
    def outcome(self) -> str:
        return _outcome_for_journal(self.status)

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "outcome": self.outcome,
            "attempts": self.attempts,
            "sequence": self.sequence,
            "kind": self.kind,
            "remote_id": self.remote_id,
            "expected_head_sha": self.expected_head_sha,
            "payload_sha256": self.payload_sha256,
        }


@dataclass(frozen=True)
class ReplayCheckpoint:
    """Deterministic resume point reconstructed from the private journal."""

    last_sequence: int
    event_count: int
    journal_sha256: str
    actions: tuple[ReplayedAction, ...]

    @property
    def latest_by_key(self) -> dict[str, ReplayedAction]:
        return {item.idempotency_key: item for item in self.actions}

    @property
    def latest_by_action_id(self) -> dict[str, ReplayedAction]:
        return {item.action_id: item for item in self.actions}

    @property
    def latest_phases(self) -> tuple[tuple[str, str], ...]:
        return tuple((item.idempotency_key, item.status) for item in self.actions)

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "last_sequence": self.last_sequence,
            "event_count": self.event_count,
            "journal_sha256": self.journal_sha256,
            "actions": [item.canonical_payload for item in self.actions],
        }


def replay_journal(events: Iterable[ExternalJournalEvent | Mapping[str, Any]]) -> ReplayCheckpoint:
    """Replay and strictly validate a journal without performing I/O."""

    parsed = tuple(item if isinstance(item, ExternalJournalEvent) else ExternalJournalEvent.from_mapping(item) for item in events)
    seen_sequences: set[int] = set()
    seen_event_ids: set[str] = set()
    latest: dict[str, ReplayedAction] = {}
    action_for_key: dict[str, str] = {}
    key_for_action: dict[str, str] = {}
    for expected_sequence, event in enumerate(parsed, start=1):
        if event.sequence != expected_sequence:
            raise ValueError("external reconciliation journal sequence must be contiguous in supplied order")
        if event.sequence in seen_sequences or event.event_id in seen_event_ids:
            raise ValueError("external reconciliation journal sequence and event ids must be unique")
        seen_sequences.add(event.sequence)
        seen_event_ids.add(event.event_id)
        prior_action = action_for_key.get(event.idempotency_key)
        if prior_action is not None and prior_action != event.action_id:
            raise ValueError("external reconciliation idempotency key changed action identity")
        action_for_key[event.idempotency_key] = event.action_id
        prior_key = key_for_action.get(event.action_id)
        if prior_key is not None and prior_key != event.idempotency_key:
            raise ValueError("external reconciliation action identity changed idempotency key")
        key_for_action[event.action_id] = event.idempotency_key
        previous = latest.get(event.idempotency_key)
        if previous is not None:
            if previous.status == "completed" and event.status != "completed":
                raise ValueError("external reconciliation completed action cannot regress")
            if event.attempt < previous.attempts:
                raise ValueError("external reconciliation journal attempt cannot decrease")
            if event.attempt == previous.attempts:
                allowed_statuses = _JOURNAL_SAME_ATTEMPT_TRANSITIONS[previous.status]
                if event.status not in allowed_statuses:
                    raise ValueError(
                        "external reconciliation journal status transition is invalid within an attempt"
                    )
            else:
                if event.attempt != previous.attempts + 1:
                    raise ValueError(
                        "external reconciliation journal attempts must advance contiguously"
                    )
                if previous.status not in _RETRYABLE_JOURNAL_STATUSES:
                    raise ValueError(
                        "external reconciliation new attempt requires a failed or stale prior attempt"
                    )
                if event.status not in _NEW_ATTEMPT_INITIAL_STATUSES:
                    raise ValueError(
                        "external reconciliation new attempt must begin in a non-terminal status"
                    )
            if previous.kind and event.kind and previous.kind != event.kind:
                raise ValueError("external reconciliation journal kind drift")
            if (
                previous.payload_sha256
                and event.payload_sha256
                and previous.payload_sha256 != event.payload_sha256
            ):
                raise ValueError("external reconciliation journal payload drift")
            if (
                previous.expected_head_sha
                and event.expected_head_sha
                and previous.expected_head_sha != event.expected_head_sha
            ):
                raise ValueError("external reconciliation journal head drift")
        latest[event.idempotency_key] = ReplayedAction(
            action_id=event.action_id,
            idempotency_key=event.idempotency_key,
            status=event.status,
            attempts=event.attempt,
            sequence=event.sequence,
            kind=event.kind or (previous.kind if previous is not None else ""),
            remote_id=event.remote_id or (previous.remote_id if previous is not None else ""),
            expected_head_sha=event.expected_head_sha or (previous.expected_head_sha if previous is not None else ""),
            payload_sha256=event.payload_sha256 or (previous.payload_sha256 if previous is not None else ""),
        )
    actions = tuple(sorted(latest.values(), key=lambda item: (item.idempotency_key, item.action_id)))
    digest = canonical_payload_sha256([item.canonical_payload for item in parsed])
    return ReplayCheckpoint(
        last_sequence=parsed[-1].sequence if parsed else 0,
        event_count=len(parsed),
        journal_sha256=digest,
        actions=actions,
    )


@dataclass(frozen=True)
class RemoteObservation:
    """Provider-neutral observation returned by a separate read adapter."""

    idempotency_key: str
    kind: str
    status: str
    remote_id: str = ""
    head_sha: str = ""
    payload_sha256: str = ""

    def __post_init__(self) -> None:
        if self.status == "absent" and any((self.remote_id, self.head_sha, self.payload_sha256)):
            raise ValueError(
                "external reconciliation absent remote observation cannot include object evidence"
            )

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RemoteObservation":
        raw_status = _text(value.get("status") or value.get("state")) or "absent"
        aliases = {
            "present": "completed",
            "acknowledged": "completed",
            "queued": "pending",
            "started": "pending",
            "waiting": "pending",
            "old": "stale",
            "expired": "stale",
            "unknown": "indeterminate",
            "timeout": "indeterminate",
        }
        normalized_status = aliases.get(raw_status.lower(), raw_status.lower())
        return cls(
            idempotency_key=_safe(value.get("idempotency_key"), field="remote idempotency_key", max_length=1024),
            kind=_kind(value.get("kind") or value.get("action_kind"), field="remote kind"),
            status=_status(normalized_status, field="remote status", accepted=OBSERVATION_STATUSES),
            remote_id=_safe(value.get("remote_id") or value.get("id"), field="remote_id")
            if _text(value.get("remote_id") or value.get("id"))
            else "",
            head_sha=_head(value.get("head_sha"), field="remote head_sha"),
            payload_sha256=_digest(value.get("payload_sha256"), field="remote payload_sha256", allow_empty=True),
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "idempotency_key": self.idempotency_key,
            "kind": self.kind,
            "status": self.status,
            "remote_id": self.remote_id,
            "head_sha": self.head_sha,
            "payload_sha256": self.payload_sha256,
        }


@dataclass(frozen=True)
class ReconciliationPolicy:
    """Fail-closed retry and manual-gate policy."""

    max_retry_attempts: int = 2
    require_exact_head: bool = True
    inspect_before_retry: bool = True
    manual_gate_kinds: tuple[str, ...] = ("merge", "cleanup")

    def __post_init__(self) -> None:
        if isinstance(self.max_retry_attempts, bool) or not isinstance(self.max_retry_attempts, int) or self.max_retry_attempts < 0:
            raise ValueError("external reconciliation max_retry_attempts must be non-negative")
        if not isinstance(self.require_exact_head, bool) or not isinstance(self.inspect_before_retry, bool):
            raise ValueError("external reconciliation policy booleans must be bool")
        normalized = tuple(sorted({_kind(item, field="manual_gate_kind") for item in self.manual_gate_kinds}))
        object.__setattr__(self, "manual_gate_kinds", normalized)

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "max_retry_attempts": self.max_retry_attempts,
            "require_exact_head": self.require_exact_head,
            "inspect_before_retry": self.inspect_before_retry,
            "manual_gate_kinds": list(self.manual_gate_kinds),
        }


@dataclass(frozen=True)
class ReconciliationDecision:
    action_id: str
    idempotency_key: str
    kind: str
    action: str
    outcome: str
    reason: str
    blockers: tuple[str, ...] = ()
    attempt: int = 0
    remote_ids: tuple[str, ...] = ()
    observed_status: str = "absent"
    expected_head_sha: str = ""
    observed_head_sha: str = ""

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "idempotency_key": self.idempotency_key,
            "kind": self.kind,
            "action": self.action,
            "outcome": self.outcome,
            "reason": self.reason,
            "blockers": list(self.blockers),
            "attempt": self.attempt,
            "remote_ids": list(self.remote_ids),
            "observed_status": self.observed_status,
            "expected_head_sha": self.expected_head_sha,
            "observed_head_sha": self.observed_head_sha,
        }


@dataclass(frozen=True)
class ReconciliationPlan:
    decisions: tuple[ReconciliationDecision, ...]
    checkpoint: ReplayCheckpoint
    plan_sha256: str
    mutation_performed: bool = False
    external_call_performed: bool = False

    @property
    def blocked(self) -> tuple[ReconciliationDecision, ...]:
        return tuple(item for item in self.decisions if item.action == "blocked")

    @property
    def retry_proposals(self) -> tuple[ReconciliationDecision, ...]:
        return tuple(item for item in self.decisions if item.action == "retry_proposed")

    @property
    def inspections(self) -> tuple[ReconciliationDecision, ...]:
        return tuple(item for item in self.decisions if item.action == "inspect")

    @property
    def waits(self) -> tuple[ReconciliationDecision, ...]:
        return tuple(item for item in self.decisions if item.action == "wait")

    def decision_for(self, action_id: str) -> ReconciliationDecision:
        for item in self.decisions:
            if item.action_id == action_id:
                return item
        raise KeyError(action_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface_version": EXTERNAL_RECONCILE_INTERFACE_VERSION,
            "decisions": [item.canonical_payload for item in self.decisions],
            "checkpoint": self.checkpoint.canonical_payload,
            "plan_sha256": self.plan_sha256,
            "mutation_performed": self.mutation_performed,
            "external_call_performed": self.external_call_performed,
        }


def _parse_actions(actions: Iterable[ExternalAction | Mapping[str, Any]]) -> tuple[ExternalAction, ...]:
    parsed = tuple(item if isinstance(item, ExternalAction) else ExternalAction.from_mapping(item) for item in actions)
    for item in parsed:
        expected_key = make_idempotency_key(
            item.repository,
            item.project_id,
            item.task_id,
            item.kind,
            item.expected_head_sha,
            item.payload_sha256,
        )
        if item.idempotency_key != expected_key:
            raise ValueError("external reconciliation idempotency key is not bound to immutable action fields")
    if len({item.action_id for item in parsed}) != len(parsed):
        raise ValueError("external reconciliation actions must have unique action_id values")
    if len({item.idempotency_key for item in parsed}) != len(parsed):
        raise ValueError("external reconciliation actions must have unique idempotency keys")
    return parsed


def _parse_heads(current_heads: Mapping[str, str] | None) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for repository, head in (current_heads or {}).items():
        canonical_repository = _safe(repository, field="current repository")
        if canonical_repository in normalized:
            raise ValueError(
                f"external reconciliation current_heads contain duplicate normalized repository: {canonical_repository}"
            )
        normalized[canonical_repository] = _head(head, field="current head_sha", allow_empty=False)
    return normalized


def plan_reconciliation(
    actions: Iterable[ExternalAction | Mapping[str, Any]],
    *,
    journal_events: Iterable[ExternalJournalEvent | Mapping[str, Any]] = (),
    observations: Iterable[RemoteObservation | Mapping[str, Any]] = (),
    current_heads: Mapping[str, str] | None = None,
    policy: ReconciliationPolicy = ReconciliationPolicy(),
) -> ReconciliationPlan:
    """Return a restart/retry plan without making any external call or write."""

    action_items = _parse_actions(actions)
    checkpoint = replay_journal(journal_events)
    observation_items = tuple(
        item if isinstance(item, RemoteObservation) else RemoteObservation.from_mapping(item)
        for item in observations
    )
    heads = _parse_heads(current_heads)
    by_key: dict[str, list[RemoteObservation]] = {}
    for item in observation_items:
        by_key.setdefault(item.idempotency_key, []).append(item)
    action_by_key = {item.idempotency_key: item for item in action_items}
    decisions: list[ReconciliationDecision] = []

    for action in sorted(action_items, key=lambda item: (item.idempotency_key, item.action_id)):
        blockers: list[str] = []
        checkpoint_item = checkpoint.latest_by_key.get(action.idempotency_key)
        remote_items = sorted(by_key.get(action.idempotency_key, []), key=lambda item: item.remote_id)
        remote_ids = tuple(item.remote_id for item in remote_items if item.remote_id)
        remote = remote_items[0] if len(remote_items) == 1 else None
        observed_status = remote.status if remote is not None else "absent"
        observed_head = remote.head_sha if remote is not None else ""
        attempts = max(action.attempts, checkpoint_item.attempts if checkpoint_item else 0)

        if checkpoint_item is not None:
            if checkpoint_item.action_id != action.action_id:
                blockers.append("journal_action_identity_drift")
            if checkpoint_item.expected_head_sha and action.expected_head_sha and checkpoint_item.expected_head_sha != action.expected_head_sha:
                blockers.append("journal_head_drift")
            if checkpoint_item.payload_sha256 and action.payload_sha256 and checkpoint_item.payload_sha256 != action.payload_sha256:
                blockers.append("journal_payload_drift")
        if policy.require_exact_head:
            if not action.expected_head_sha:
                blockers.append("expected_head_missing")
            else:
                current_head = heads.get(action.repository)
                if current_head is None:
                    blockers.append("local_head_missing")
                elif current_head != action.expected_head_sha:
                    blockers.append(f"local_head:{current_head}!={action.expected_head_sha}")
        if len(remote_items) > 1:
            blockers.append("duplicate_remote_state")
            blockers.extend(f"remote:{remote_id}" for remote_id in remote_ids)
        if remote is not None:
            if remote.kind != action.kind:
                blockers.append(f"remote_kind:{remote.kind}!={action.kind}")
            if (
                policy.require_exact_head
                and action.expected_head_sha
                and remote.status in REMOTE_OBJECT_STATUSES
            ):
                if not remote.head_sha:
                    blockers.append("remote_head_missing")
                elif remote.head_sha != action.expected_head_sha:
                    blockers.append(f"remote_head:{remote.head_sha}!={action.expected_head_sha}")
            if action.payload_sha256 and remote.status in REMOTE_OBJECT_STATUSES:
                if not remote.payload_sha256:
                    blockers.append("remote_payload_missing")
                elif remote.payload_sha256 != action.payload_sha256:
                    blockers.append("remote_payload_drift")

        if blockers:
            decisions.append(
                ReconciliationDecision(
                    action_id=action.action_id,
                    idempotency_key=action.idempotency_key,
                    kind=action.kind,
                    action="blocked",
                    outcome="stale" if any("head" in item for item in blockers) else "indeterminate",
                    reason="reconciliation_drift" if len(remote_items) <= 1 else "duplicate_remote_state",
                    blockers=tuple(sorted(set(blockers))),
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=observed_status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=observed_head,
                )
            )
            continue

        if remote is not None and remote.status == "completed":
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "noop",
                    "completed",
                    "remote_acknowledged",
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=remote.status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=remote.head_sha,
                )
            )
            continue

        journal_outcome = checkpoint_item.outcome if checkpoint_item is not None else "not_started"
        effective_outcome = remote.status if remote is not None and remote.status != "absent" else journal_outcome
        remote_absent = remote is None or remote.status == "absent"

        if checkpoint_item is not None and checkpoint_item.status == "completed":
            conflict_blockers = ["inspect_remote_before_retry"]
            if not remote_absent:
                conflict_blockers.append(
                    f"remote_status_conflicts_with_completed_journal:{observed_status}"
                )
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "inspect",
                    "indeterminate",
                    (
                        "journal_completed_without_remote_ack"
                        if remote_absent
                        else "journal_completed_remote_conflict"
                    ),
                    blockers=tuple(conflict_blockers),
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=observed_status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=observed_head,
                )
            )
            continue

        if remote is not None and remote.status == "pending":
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "wait",
                    "pending",
                    "remote_pending",
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=remote.status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=remote.head_sha,
                )
            )
            continue

        if remote is not None and remote.status == "indeterminate":
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "inspect",
                    "indeterminate",
                    "inspect_before_retry",
                    blockers=("remote_outcome_indeterminate",),
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=remote.status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=remote.head_sha,
                )
            )
            continue

        if checkpoint_item is not None and checkpoint_item.status in {"started", "pending"} and remote_absent:
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "inspect",
                    "indeterminate",
                    "journal_pending_without_remote_observation",
                    blockers=("inspect_remote_before_retry",),
                    attempt=attempts,
                    observed_status="absent",
                    expected_head_sha=action.expected_head_sha,
                )
            )
            continue

        retry_reason = {
            "not_started": "not_started",
            "failed": "remote_failed" if remote is not None else "journal_failed",
            "stale": "stale_action",
        }.get(effective_outcome, "remote_absent")
        if attempts >= policy.max_retry_attempts:
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "blocked",
                    effective_outcome if effective_outcome in OUTCOME_STATUSES else "failed",
                    "retry_budget_exhausted",
                    blockers=(f"attempts:{attempts}", f"max_retry_attempts:{policy.max_retry_attempts}"),
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=observed_status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=observed_head,
                )
            )
            continue
        if action.kind in policy.manual_gate_kinds:
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "blocked",
                    effective_outcome if effective_outcome in OUTCOME_STATUSES else "failed",
                    "manual_gate_required",
                    blockers=(f"manual_gate:{action.kind}",),
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=observed_status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=observed_head,
                )
            )
            continue

        if policy.inspect_before_retry and effective_outcome in {"failed", "stale"}:
            decisions.append(
                ReconciliationDecision(
                    action.action_id,
                    action.idempotency_key,
                    action.kind,
                    "inspect",
                    effective_outcome,
                    "inspect_before_retry",
                    blockers=(f"retry_candidate:{retry_reason}",),
                    attempt=attempts,
                    remote_ids=remote_ids,
                    observed_status=observed_status,
                    expected_head_sha=action.expected_head_sha,
                    observed_head_sha=observed_head,
                )
            )
            continue

        decisions.append(
            ReconciliationDecision(
                action.action_id,
                action.idempotency_key,
                action.kind,
                "retry_proposed",
                effective_outcome if effective_outcome in OUTCOME_STATUSES else "not_started",
                retry_reason,
                attempt=attempts + 1,
                remote_ids=remote_ids,
                observed_status=observed_status,
                expected_head_sha=action.expected_head_sha,
                observed_head_sha=observed_head,
            )
        )

    for remote_key, remote_items in sorted(by_key.items()):
        if remote_key in action_by_key:
            continue
        for remote in sorted(remote_items, key=lambda item: item.remote_id):
            orphan_id = f"orphan:{remote_key}:{remote.remote_id or 'unknown'}"
            decisions.append(
                ReconciliationDecision(
                    action_id=orphan_id,
                    idempotency_key=remote_key,
                    kind=remote.kind,
                    action="blocked",
                    outcome="indeterminate",
                    reason="orphan_remote_state",
                    blockers=("no_matching_local_intent",),
                    remote_ids=(remote.remote_id,) if remote.remote_id else (),
                    observed_status=remote.status,
                    observed_head_sha=remote.head_sha,
                )
            )

    ordered_decisions = tuple(sorted(decisions, key=lambda item: (item.idempotency_key, item.action_id)))
    digest = canonical_payload_sha256(
        {
            "interface_version": EXTERNAL_RECONCILE_INTERFACE_VERSION,
            "checkpoint": checkpoint.canonical_payload,
            "decisions": [item.canonical_payload for item in ordered_decisions],
            "policy": policy.canonical_payload,
        }
    )
    return ReconciliationPlan(
        decisions=ordered_decisions,
        checkpoint=checkpoint,
        plan_sha256=digest,
        mutation_performed=False,
        external_call_performed=False,
    )


# Descriptive aliases for callers and future CLI adapters.
plan_external_reconciliation = plan_reconciliation
reconcile_external_actions = plan_reconciliation
reconcile_restart = plan_reconciliation


__all__ = [
    "ACTION_KINDS",
    "EXTERNAL_RECONCILE_INTERFACE_VERSION",
    "ExternalAction",
    "ExternalJournalEvent",
    "JournalEvent",
    "ReconciliationDecision",
    "ReconciliationPlan",
    "ReconciliationPolicy",
    "RemoteObservation",
    "ReplayCheckpoint",
    "ReplayedAction",
    "idempotency_key_for_action",
    "make_idempotency_key",
    "plan_external_reconciliation",
    "plan_reconciliation",
    "reconcile_external_actions",
    "reconcile_restart",
    "replay_journal",
    "stable_idempotency_key",
]
