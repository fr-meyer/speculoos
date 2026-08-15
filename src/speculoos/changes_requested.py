"""Provider-free changes-requested event envelope and admission reducer."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Mapping

EVENT_SCHEMA = "speculoos.changes-requested/v1"
MAX_CYCLES = 2
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")
REASONS = {"changes_requested", "mergeguez_check_failed", "workflow_dispatch"}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _sha(value: object) -> str:
    text = _text(value)
    return text.lower() if SHA_RE.fullmatch(text) else ""


def _repository_slug(value: object) -> str:
    text = _text(value)
    if not REPO_RE.fullmatch(text):
        return ""
    owner, repository = text.split("/", 1)
    return text if owner not in {".", ".."} and repository not in {".", ".."} else ""


def _positive_int(value: object) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _validated_reducer_state(value: object) -> tuple[dict[str, Any], list[str]]:
    normalized: dict[str, Any] = {
        "seen_keys": [],
        "active_keys": [],
        "latest_heads": {},
        "cycles": {},
    }
    if value is None:
        return normalized, []
    if not isinstance(value, Mapping):
        return normalized, ["malformed_state_root"]

    blockers: list[str] = []
    for field in ("seen_keys", "active_keys"):
        entries = value.get(field, [])
        if not isinstance(entries, list):
            blockers.append(f"malformed_state_{field}")
            continue
        sanitized: list[str] = []
        for entry in entries:
            if not isinstance(entry, str) or not entry.strip():
                blockers.append(f"malformed_state_{field}")
                continue
            sanitized.append(entry.strip())
        normalized[field] = sorted(set(sanitized))

    latest_heads = value.get("latest_heads", {})
    if not isinstance(latest_heads, Mapping):
        blockers.append("malformed_state_latest_heads")
    else:
        for raw_identity, raw_head in latest_heads.items():
            identity = raw_identity.strip() if isinstance(raw_identity, str) else ""
            head_sha = _sha(raw_head)
            if not identity or not head_sha:
                blockers.append("malformed_state_latest_heads")
                continue
            normalized["latest_heads"][identity] = head_sha

    cycles = value.get("cycles", {})
    if not isinstance(cycles, Mapping):
        blockers.append("malformed_state_cycles")
    else:
        for raw_identity, raw_cycle in cycles.items():
            identity = raw_identity.strip() if isinstance(raw_identity, str) else ""
            cycle = _positive_int(raw_cycle)
            if not identity or cycle is None or cycle > MAX_CYCLES:
                blockers.append("malformed_state_cycles")
                continue
            normalized["cycles"][identity] = cycle

    return normalized, sorted(set(blockers))


def _identity_values(
    sources: tuple[tuple[bool, object], ...],
    normalize: Callable[[object], object],
) -> tuple[list[object], bool]:
    """Normalize every supplied identity representation without precedence loss."""

    values: list[object] = []
    invalid = False
    for supplied, value in sources:
        if not supplied:
            continue
        normalized = normalize(value)
        if normalized is None or normalized == "":
            invalid = True
        else:
            values.append(normalized)
    return values, invalid


def _first(*values: object) -> object:
    for value in values:
        if value is not None and _text(value):
            return value
    return None


def _event_kind(event: Mapping[str, Any]) -> str:
    return _text(_first(event.get("kind"), event.get("event"), event.get("event_name"))).lower()


def _repo(event: Mapping[str, Any], pr: Mapping[str, Any]) -> str:
    return _text(_first(event.get("repository"), event.get("repo"), pr.get("repository")))


def _pull_request(event: Mapping[str, Any], pr: Mapping[str, Any]) -> int | None:
    return _positive_int(_first(event.get("pr_number"), event.get("number"), pr.get("number")))


def _head_sha(event: Mapping[str, Any], pr: Mapping[str, Any]) -> str:
    head = _mapping(pr.get("head"))
    return _sha(_first(event.get("head_sha"), event.get("sha"), head.get("sha")))


def _branch(event: Mapping[str, Any], pr: Mapping[str, Any]) -> tuple[str, str]:
    head = _mapping(pr.get("head"))
    base = _mapping(pr.get("base"))
    return (
        _text(_first(event.get("head_branch"), event.get("branch"), head.get("ref"))),
        _text(_first(event.get("base_branch"), base.get("ref"))),
    )


def _reason(event: Mapping[str, Any], kind: str) -> str:
    review = _mapping(event.get("review"))
    check = _mapping(event.get("check_run"))
    if kind == "pull_request_review":
        state = _text(_first(event.get("review_state"), review.get("state"))).lower()
        return "changes_requested" if state in {"changes_requested", "changes-requested"} else ""
    if kind == "check_run":
        name = _text(_first(event.get("check_name"), check.get("name"), event.get("name"))).lower()
        conclusion = _text(_first(event.get("conclusion"), check.get("conclusion"))).lower()
        return "mergeguez_check_failed" if "mergeguez" in name and conclusion == "failure" else ""
    if kind == "workflow_dispatch":
        inputs = _mapping(event.get("inputs"))
        reason = _text(_first(event.get("reason"), inputs.get("reason"))).lower()
        return "workflow_dispatch" if reason in {"changes_requested", "changes-requested", "manual"} else ""
    return ""


def _event_id(event: Mapping[str, Any]) -> str:
    supplied = _text(event.get("event_id"))
    if supplied and len(supplied) <= 200 and "\n" not in supplied:
        return supplied
    return ""


def _correlation_key(repository: str, pull_request: int, head_sha: str, cycle: int, reason: str) -> str:
    return f"{repository}#{pull_request}:{head_sha}:cycle-{cycle}:{reason}"


def normalize_changes_requested_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Build a sanitized, provider-neutral event envelope.

    The result is either ``status=accepted`` with a complete identity or a
    fail-closed ``status=rejected`` result containing reason codes only.
    """

    if not isinstance(event, Mapping):
        return {"schema": EVENT_SCHEMA, "status": "rejected", "reason_code": "malformed_event"}
    kind = _event_kind(event)
    raw_pr_payload = event.get("pull_request")
    pr_payload = _mapping(raw_pr_payload)
    head_payload = _mapping(pr_payload.get("head"))
    base_payload = _mapping(pr_payload.get("base"))
    identity_blockers: list[str] = []
    if "pull_request" in event and not isinstance(raw_pr_payload, Mapping):
        identity_blockers.append("malformed_pull_request_identity")
    if "head" in pr_payload and not isinstance(pr_payload.get("head"), Mapping):
        identity_blockers.append("malformed_head_identity")
    if "base" in pr_payload and not isinstance(pr_payload.get("base"), Mapping):
        identity_blockers.append("malformed_base_identity")

    repository_values, invalid_repository = _identity_values(
        (
            ("repository" in event, event.get("repository")),
            ("repo" in event, event.get("repo")),
            ("repository" in pr_payload, pr_payload.get("repository")),
        ),
        _repository_slug,
    )
    pull_request_values, invalid_pull_request = _identity_values(
        (
            ("pr_number" in event, event.get("pr_number")),
            ("number" in event, event.get("number")),
            ("number" in pr_payload, pr_payload.get("number")),
        ),
        _positive_int,
    )
    head_sha_values, invalid_head_sha = _identity_values(
        (
            ("head_sha" in event, event.get("head_sha")),
            ("sha" in event, event.get("sha")),
            ("sha" in head_payload, head_payload.get("sha")),
        ),
        _sha,
    )
    head_branch_values, invalid_head_branch = _identity_values(
        (
            ("head_branch" in event, event.get("head_branch")),
            ("branch" in event, event.get("branch")),
            ("ref" in head_payload, head_payload.get("ref")),
        ),
        lambda value: _text(value) if BRANCH_RE.fullmatch(_text(value)) else "",
    )
    base_branch_values, invalid_base_branch = _identity_values(
        (
            ("base_branch" in event, event.get("base_branch")),
            ("ref" in base_payload, base_payload.get("ref")),
        ),
        lambda value: _text(value) if BRANCH_RE.fullmatch(_text(value)) else "",
    )
    for label, values, invalid in (
        ("repository", repository_values, invalid_repository),
        ("pull_request", pull_request_values, invalid_pull_request),
        ("head_sha", head_sha_values, invalid_head_sha),
        ("head_branch", head_branch_values, invalid_head_branch),
        ("base_branch", base_branch_values, invalid_base_branch),
    ):
        if invalid:
            identity_blockers.append(f"invalid_supplied_{label}")
        if len(set(values)) > 1:
            identity_blockers.append(f"conflicting_{label}")

    repository = _repo(event, pr_payload)
    pull_request = _pull_request(event, pr_payload)
    head_sha = _head_sha(event, pr_payload)
    head_branch, base_branch = _branch(event, pr_payload)
    reason = _reason(event, kind)
    observed_heads: list[str] = []
    observed_head_invalid = False
    for field in ("current_head_sha", "observed_head_sha"):
        value = _text(event.get(field))
        if not value:
            continue
        normalized = _sha(value)
        if not normalized:
            observed_head_invalid = True
        else:
            observed_heads.append(normalized)
    current_head_sha = observed_heads[0] if observed_heads else ""
    inputs = _mapping(event.get("inputs"))
    cycle_value = inputs.get("cycle") if kind == "workflow_dispatch" else _first(event.get("cycle"), inputs.get("cycle"))
    cycle = _positive_int(cycle_value)
    blockers: list[str] = list(identity_blockers)

    if kind not in {"pull_request_review", "check_run", "workflow_dispatch"}:
        blockers.append("unsupported_event_kind")
    if not _repository_slug(repository):
        blockers.append("missing_or_invalid_repository")
    if pull_request is None:
        blockers.append("missing_pull_request_number")
    if not head_sha:
        blockers.append("missing_exact_head_sha")
    if not BRANCH_RE.fullmatch(head_branch):
        blockers.append("missing_or_invalid_head_branch")
    if not BRANCH_RE.fullmatch(base_branch):
        blockers.append("missing_or_invalid_base_branch")
    if not reason:
        blockers.append("event_is_not_changes_requested")
    if cycle is None:
        blockers.append("missing_or_invalid_cycle")
    elif cycle > MAX_CYCLES:
        blockers.append("cycle_budget_exhausted")
    if observed_head_invalid:
        blockers.append("invalid_observed_head")
    if len(set(observed_heads)) > 1:
        blockers.append("conflicting_observed_head")
    if current_head_sha and current_head_sha != head_sha:
        blockers.append("stale_head")

    if blockers:
        return {
            "schema": EVENT_SCHEMA,
            "status": "rejected",
            "reason_code": sorted(set(blockers))[0],
            "blockers": sorted(set(blockers)),
        }

    assert cycle is not None
    envelope = {
        "schema": EVENT_SCHEMA,
        "status": "accepted",
        "event_id": _event_id(event),
        "kind": kind,
        "reason": reason,
        "repository": repository,
        "pull_request": pull_request,
        "base_branch": base_branch,
        "head_branch": head_branch,
        "head_sha": head_sha,
        "cycle": cycle,
    }
    envelope["correlation_key"] = _correlation_key(repository, pull_request, head_sha, cycle, reason)
    if not envelope["event_id"]:
        canonical = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
        envelope["event_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return envelope


def reduce_changes_requested_event(
    state: Mapping[str, Any] | None,
    event: Mapping[str, Any],
) -> dict[str, Any]:
    """Admit at most one run per PR/head/cycle/reason.

    State is a small JSON object suitable for a durable reducer journal. The
    input state is never mutated, and duplicate/stale/exhausted events are
    explicit no-ops.
    """

    normalized = normalize_changes_requested_event(event)
    current, state_blockers = _validated_reducer_state(state)
    if state_blockers:
        return {
            "status": "blocked",
            "reason_code": "malformed_state",
            "blockers": state_blockers,
            "event": normalized,
            "state": current,
        }
    if normalized.get("status") != "accepted":
        return {
            "status": "rejected",
            "reason_code": normalized.get("reason_code"),
            "event": normalized,
            "state": dict(state or {}),
        }

    seen = set(current["seen_keys"])
    active = set(current["active_keys"])
    latest_heads = dict(current["latest_heads"])
    cycles = dict(current["cycles"])
    key = str(normalized["correlation_key"])
    identity = f"{normalized['repository']}#{normalized['pull_request']}"
    previous_cycle = cycles.get(identity, 0)

    next_state = {
        "seen_keys": sorted(seen),
        "active_keys": sorted(active),
        "latest_heads": latest_heads,
        "cycles": cycles,
    }
    if key in seen or key in active:
        return {"status": "noop", "reason_code": "duplicate_event", "event": normalized, "state": next_state}
    if normalized["cycle"] <= previous_cycle:
        return {"status": "noop", "reason_code": "stale_cycle", "event": normalized, "state": next_state}
    if normalized["cycle"] != previous_cycle + 1:
        return {"status": "noop", "reason_code": "nonsequential_cycle", "event": normalized, "state": next_state}
    previous_head = latest_heads.get(identity)
    if previous_head == normalized["head_sha"]:
        return {"status": "noop", "reason_code": "same_head_reuse", "event": normalized, "state": next_state}
    if previous_head and previous_head != normalized["head_sha"] and normalized["cycle"] <= previous_cycle:
        return {"status": "noop", "reason_code": "stale_head", "event": normalized, "state": next_state}
    if normalized["cycle"] > MAX_CYCLES:
        return {"status": "blocked", "reason_code": "cycle_budget_exhausted", "event": normalized, "state": next_state}

    seen.add(key)
    active.add(key)
    latest_heads[identity] = normalized["head_sha"]
    cycles[identity] = normalized["cycle"]
    next_state.update(
        {
            "seen_keys": sorted(seen),
            "active_keys": sorted(active),
            "latest_heads": latest_heads,
            "cycles": cycles,
        }
    )
    return {"status": "admitted", "reason_code": "new_cycle", "event": normalized, "state": next_state}
