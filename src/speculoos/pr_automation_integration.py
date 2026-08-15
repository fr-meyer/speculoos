"""Provider-free composition boundary for the PR automation lane contracts.

The composer consumes already-sanitized lane receipts and emits one small,
JSON-serializable integration receipt. It never invokes a provider, broker,
worker, GitHub, or external notification and never authorizes publication.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

INTEGRATION_SCHEMA = "speculoos.pr-automation-integration/v1"
LANE_ENVELOPE_SCHEMA = "speculoos.pr-automation-lane/v1"
REQUIRED_LANES = (
    "event_idempotency",
    "mergeguez_readback",
    "composer_attestation",
    "repair_scope_validation",
    "publish_rereview",
    "cycle_ledger",
    "dogfood",
)
_PRODUCER_BLOCKERS_REQUIRED = frozenset(
    {
        "mergeguez_readback",
        "composer_attestation",
        "repair_scope_validation",
        "publish_rereview",
    }
)
_MANUAL_PUBLICATION_BLOCKER = (
    "manual publication approval is required before any publish/re-review action"
)
_SUCCESS_STATUSES_BY_LANE = {
    "event_idempotency": frozenset({"accepted", "admitted", "passed"}),
    "mergeguez_readback": frozenset({"ok", "passed"}),
    "composer_attestation": frozenset({"accepted", "attested", "passed"}),
    "repair_scope_validation": frozenset({"manual_gate_required", "passed"}),
    "publish_rereview": frozenset({"completed", "passed"}),
    "cycle_ledger": frozenset({"completed", "passed"}),
    "dogfood": frozenset({"awaiting_manual_publication", "completed", "manual_gate_required", "passed"}),
}
_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _safe_code(value: object) -> str:
    candidate = re.sub(r"[^a-z0-9_]+", "_", _text(value).lower()).strip("_")
    return candidate if _CODE_RE.fullmatch(candidate) else "unspecified"


def _safe_sha(value: object) -> str:
    candidate = _text(value).lower()
    return candidate if _SHA_RE.fullmatch(candidate) else ""


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    candidate = _text(value)
    return int(candidate) if re.fullmatch(r"[1-9][0-9]*", candidate) else None


def _status(record: Mapping[str, Any]) -> str:
    return _safe_code(record.get("status") or record.get("state") or record.get("result"))


def _contains_enabled_flag(value: object, flags: set[str]) -> bool:
    if isinstance(value, Mapping):
        return any(
            (key in flags and nested is True)
            or _contains_enabled_flag(nested, flags)
            for key, nested in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_enabled_flag(nested, flags) for nested in value)
    return False


def _adapt_lane_receipt(
    lane: str,
    record: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Adapt a real lane producer receipt into the common identity envelope."""

    if _text(record.get("lane") or record.get("lane_id")):
        adapter_blockers = []
        if _text(record.get("schema")) != LANE_ENVELOPE_SCHEMA:
            adapter_blockers.append("unsupported_common_envelope_schema")
        common_blockers = record.get("blockers")
        if not isinstance(common_blockers, list):
            adapter_blockers.append("common_envelope_blockers_malformed")
        elif common_blockers:
            adapter_blockers.append("common_envelope_has_blockers")
        return dict(record), adapter_blockers

    adapted: dict[str, Any] = {"lane": lane}
    adapter_blockers: list[str] = []
    if lane == "event_idempotency":
        event = _mapping(record.get("event"))
        if not event and _text(record.get("schema")) == "speculoos.changes-requested/v1":
            event = record
        if _text(event.get("schema")) != "speculoos.changes-requested/v1":
            adapter_blockers.append("unsupported_producer_schema")
        if _text(event.get("status")) != "accepted":
            adapter_blockers.append("producer_contract_not_passed")
        adapted.update(
            status=_status(record),
            repository=_text(event.get("repository")),
            pull_request=event.get("pull_request"),
            head_sha=_text(event.get("head_sha")),
            correlation_key=_text(event.get("correlation_key")),
        )
    elif lane == "mergeguez_readback":
        facts = _mapping(record.get("facts"))
        if _text(record.get("schema")) != "speculoos.mergeguez-readback/v1":
            adapter_blockers.append("unsupported_producer_schema")
        adapted.update(
            status=_status(record),
            repository=_text(facts.get("repository")),
            pull_request=facts.get("pull_request"),
            head_sha=_text(facts.get("head_sha")),
        )
    elif lane == "composer_attestation":
        if _text(record.get("schema")) != "speculoos.composer-worker/v1":
            adapter_blockers.append("unsupported_producer_schema")
        adapted.update(
            status=_status(record),
            repository=_text(record.get("repository")),
            pull_request=record.get("pull_request"),
            head_sha=_text(record.get("head_sha")),
            scope_digest=_text(record.get("scope_digest")),
        )
    elif lane == "repair_scope_validation":
        if _text(record.get("schema")) != "speculoos.repair-validation/v1":
            adapter_blockers.append("unsupported_producer_schema")
        adapted.update(
            status=_status(record),
            repository=_text(record.get("repository")),
            pull_request=record.get("pull_request"),
            head_sha=_text(record.get("head_sha")),
            scope_digest=_text(record.get("scope_digest")),
        )
    elif lane == "publish_rereview":
        facts = _mapping(record.get("facts"))
        if _text(record.get("schema")) != "speculoos.publish-rereview-plan/v1":
            adapter_blockers.append("unsupported_producer_schema")
        adapted.update(
            status=_status(record),
            repository=_text(record.get("repo_slug")),
            pull_request=_positive_int(facts.get("pr")),
            head_sha=_text(facts.get("old_head_sha")),
        )
    elif lane == "cycle_ledger":
        if (
            _text(record.get("kind")) != "speculoos.cycle-ledger"
            or _text(record.get("schema_version")) != "0.1"
        ):
            adapter_blockers.append("unsupported_producer_schema")
        adapted.update(
            status=_status(record),
            repository=_text(record.get("repository")),
            pull_request=record.get("pull_request"),
            head_sha=_text(record.get("head_sha")),
        )
    elif lane == "dogfood":
        identity = _mapping(record.get("identity"))
        summary = _mapping(record.get("summary"))
        policy = _mapping(record.get("policy"))
        if _text(record.get("schema_version")) != "pr-automation.dogfood.v1":
            adapter_blockers.append("unsupported_producer_schema")
        dogfood_passed = (
            _text(record.get("mode")) == "provider_free_non_merge"
            and summary.get("all_passed") is True
            and policy.get("merge_allowed") is False
            and policy.get("live_writes_allowed") is False
        )
        if not dogfood_passed:
            adapter_blockers.append("producer_contract_not_passed")
        adapted.update(
            status="passed" if dogfood_passed else "blocked",
            all_passed=dogfood_passed,
            repository=_text(identity.get("repository")),
            pull_request=identity.get("pr_number"),
            head_sha=_text(identity.get("initial_head_sha")),
        )
    else:
        adapter_blockers.append("unsupported_lane")
    producer_blockers = record.get("blockers")
    if lane in _PRODUCER_BLOCKERS_REQUIRED and "blockers" not in record:
        adapter_blockers.append("producer_blockers_missing")
    elif "blockers" in record:
        if not isinstance(producer_blockers, list):
            adapter_blockers.append("producer_blockers_malformed")
        elif producer_blockers and not (
            lane == "repair_scope_validation"
            and _status(record) == "manual_gate_required"
            and producer_blockers == [_MANUAL_PUBLICATION_BLOCKER]
            and _mapping(record.get("manual_gate")).get("status") == "required"
            and _mapping(record.get("manual_gate")).get("approved") is False
            and _mapping(record.get("manual_gate")).get("publication_allowed") is False
            and _mapping(record.get("publication")).get("allowed") is False
            and _mapping(record.get("publication")).get("merge") is False
            and _mapping(record.get("publication")).get("review_request") is False
        ):
            adapter_blockers.append("producer_has_blockers")
    return adapted, adapter_blockers


def _lane_summary(
    lane: str,
    record: Mapping[str, Any],
    *,
    source_record: Mapping[str, Any],
    expected_repository: str,
    expected_pull_request: int,
    expected_head_sha: str,
    blockers: list[str],
) -> dict[str, Any]:
    status = _status(record)
    all_passed = (
        record.get("all_passed") is True or _mapping(source_record.get("summary")).get("all_passed") is True
    )
    lane_identity = _text(record.get("lane") or record.get("lane_id"))
    lane_repository = _text(record.get("repository"))
    lane_pull_request = record.get("pull_request")
    if lane_identity != lane:
        blockers.append(f"{lane}:lane_identity_mismatch")
    if lane_repository != expected_repository:
        blockers.append(f"{lane}:repository_identity_mismatch")
    if (
        isinstance(lane_pull_request, bool)
        or not isinstance(lane_pull_request, int)
        or lane_pull_request != expected_pull_request
    ):
        blockers.append(f"{lane}:pull_request_identity_mismatch")
    if status in {"blocked", "rejected"}:
        blockers.append(f"{lane}:unexpected_fail_closed_status")
    elif status not in _SUCCESS_STATUSES_BY_LANE[lane]:
        blockers.append(f"{lane}:lane_receipt_not_passed")

    bound_head = ""
    for key in ("head_sha", "expected_head_sha", "fresh_head_sha", "reviewed_head_sha"):
        value = _text(record.get(key))
        if value and _safe_sha(value) != expected_head_sha:
            blockers.append(f"{lane}:stale_or_mismatched_{key}")
        if not bound_head and value:
            bound_head = _safe_sha(value)
    if not bound_head:
        blockers.append(f"{lane}:missing_exact_head_binding")

    publication = _mapping(source_record.get("publication"))
    if _contains_enabled_flag(source_record, {"publication_allowed", "write_permitted"}) or any(
        publication.get(key) is True for key in ("allowed", "merge", "review_request")
    ):
        blockers.append(f"{lane}:publication_or_write_permission_leaked")
    if _contains_enabled_flag(source_record, {"live_writes_allowed", "provider_invoked"}):
        blockers.append(f"{lane}:live_side_effect_permission_leaked")

    counters = _mapping(source_record.get("external_actions"))
    if counters and any(value not in (0, False, None) for value in counters.values()):
        blockers.append(f"{lane}:external_action_counter_nonzero")

    summary: dict[str, Any] = {"lane": lane, "status": status, "all_passed": all_passed}
    if lane_repository == expected_repository:
        summary["repository"] = lane_repository
    if not isinstance(lane_pull_request, bool) and lane_pull_request == expected_pull_request:
        summary["pull_request"] = lane_pull_request
    reason = _text(record.get("reason_code") or record.get("reason"))
    if reason:
        summary["reason_code"] = _safe_code(reason)
    if bound_head:
        summary["head_sha"] = bound_head
    for key in ("scope_digest", "correlation_key"):
        value = _text(record.get(key))
        if value and len(value) <= 128 and "\n" not in value:
            summary[key] = value
    return summary


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def compose_integration_receipt(
    lane_receipts: Mapping[str, object],
    *,
    repository: str,
    pull_request: int,
    head_sha: str,
) -> dict[str, Any]:
    """Compose sanitized lane evidence into one fail-closed receipt."""

    blockers: list[str] = []
    normalized_repo = _text(repository)
    normalized_head = _safe_sha(head_sha)
    repository_parts = normalized_repo.split("/")
    if not _REPO_RE.fullmatch(normalized_repo) or any(part in {".", ".."} for part in repository_parts):
        blockers.append("integration:invalid_repository")
    if isinstance(pull_request, bool) or not isinstance(pull_request, int) or pull_request < 1:
        blockers.append("integration:invalid_pull_request")
    if not normalized_head:
        blockers.append("integration:missing_exact_head_sha")

    lane_map = _mapping(lane_receipts)
    missing = [lane for lane in REQUIRED_LANES if lane not in lane_map]
    blockers.extend(f"integration:missing_lane:{lane}" for lane in missing)
    lanes: dict[str, Any] = {}
    for lane in REQUIRED_LANES:
        if lane not in lane_map:
            continue
        source_record = _mapping(lane_map[lane])
        if not source_record:
            blockers.append(f"{lane}:malformed_lane_receipt")
            continue
        record, adapter_blockers = _adapt_lane_receipt(lane, source_record)
        blockers.extend(f"{lane}:adapter_{blocker}" for blocker in adapter_blockers)
        lanes[lane] = _lane_summary(
            lane,
            record,
            source_record=source_record,
            expected_repository=normalized_repo,
            expected_pull_request=pull_request,
            expected_head_sha=normalized_head,
            blockers=blockers,
        )

    ledger = _mapping(lane_map.get("cycle_ledger"))
    max_cycles = ledger.get("max_cycles")
    if max_cycles is not None and (
        isinstance(max_cycles, bool) or not isinstance(max_cycles, int) or max_cycles > 2 or max_cycles < 1
    ):
        blockers.append("cycle_ledger:cycle_budget_must_be_between_one_and_two")
    requested_cycle = ledger.get("requested_cycle")
    if requested_cycle is not None:
        if isinstance(requested_cycle, bool) or not isinstance(requested_cycle, int) or requested_cycle < 1:
            blockers.append("cycle_ledger:requested_cycle_must_be_between_one_and_two")
        elif requested_cycle > 2:
            blockers.append("cycle_ledger:out_of_scope_cycle_requested")

    dogfood = _mapping(lane_map.get("dogfood"))
    dogfood_summary = _mapping(dogfood.get("summary"))
    if dogfood and dogfood.get("all_passed") is not True and dogfood_summary.get("all_passed") is not True:
        blockers.append("dogfood:combined_cases_not_all_passed")

    return {
        "schema": INTEGRATION_SCHEMA,
        "status": "passed" if not blockers else "blocked",
        "repository": normalized_repo,
        "pull_request": pull_request,
        "head_sha": normalized_head,
        "provider_invoked": False,
        "write_permitted": False,
        "publication_allowed": False,
        "parent_unblock_allowed": False,
        "external_actions": {"provider": 0, "broker": 0, "github": 0, "notifications": 0},
        "lanes": lanes,
        "required_lanes": list(REQUIRED_LANES),
        "blockers": sorted(set(blockers)),
    }


__all__ = [
    "INTEGRATION_SCHEMA",
    "LANE_ENVELOPE_SCHEMA",
    "REQUIRED_LANES",
    "compose_integration_receipt",
]
