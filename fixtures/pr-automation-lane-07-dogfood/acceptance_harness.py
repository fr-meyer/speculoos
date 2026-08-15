#!/usr/bin/env python3
"""Provider-free, non-merge acceptance harness for the changes-requested loop.

The harness deliberately consumes and emits JSON only.  It does not import the
runtime worker, call a provider, inspect Git, contact a broker, or write an
artifact.  The fixture is therefore safe to run as a bounded dogfood before
the live automation lane exists.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "pr-automation.dogfood.v1"
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ALLOWED_EVENT_KINDS = {
    ("pull_request_review", "changes_requested"),
    ("check_run", "failure"),
    ("workflow_dispatch", "run"),
}
WORKFLOW_DISPATCH_REASONS = {"changes_requested", "manual"}
EXTERNAL_ACTIONS = {
    "provider_calls": 0,
    "broker_reads": 0,
    "broker_writes": 0,
    "commits": 0,
    "pushes": 0,
    "review_requests": 0,
    "merges": 0,
    "notifications": 0,
}


class ContractError(ValueError):
    """Raised when the fixture is not a stable dogfood contract."""


def _sha(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or len(value) != 40:
        raise ContractError(f"{field} must be a 40-character SHA string")
    try:
        int(value, 16)
    except ValueError as exc:
        raise ContractError(f"{field} must contain hexadecimal characters") from exc
    return value


def _required(mapping: dict[str, Any], key: str, expected: type) -> Any:
    value = mapping.get(key)
    if not isinstance(value, expected):
        raise ContractError(f"{key} must be a {expected.__name__}")
    return value


def _nonempty_string(mapping: dict[str, Any], key: str, *, field: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{field} must be a non-empty string")
    return value


def _positive_integer(mapping: dict[str, Any], key: str, *, field: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ContractError(f"{field} must be a positive integer")
    return value


def _repository_slug(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not REPOSITORY_RE.fullmatch(value):
        raise ContractError(f"{field} must be a canonical owner/repository slug")
    owner, repository = value.split("/", 1)
    if owner in {".", ".."} or repository in {".", ".."}:
        raise ContractError(f"{field} must be a canonical owner/repository slug")
    return value


def _object_list(mapping: dict[str, Any], key: str, *, field: str) -> list[dict[str, Any]]:
    values = mapping.get(key)
    if not isinstance(values, list):
        raise ContractError(f"{field} must be a list")
    for index, value in enumerate(values):
        if not isinstance(value, dict):
            raise ContractError(f"{field}[{index}] must be an object")
    return values


def _string_list(mapping: dict[str, Any], key: str, *, field: str) -> list[str]:
    values = mapping.get(key)
    if not isinstance(values, list):
        raise ContractError(f"{field} must be a list")
    for index, value in enumerate(values):
        if not isinstance(value, str) or not value.strip():
            raise ContractError(f"{field}[{index}] must be a non-empty string")
    return values


def _validate_cycle(cycle: dict[str, Any], *, field: str) -> None:
    _sha(cycle.get("head_sha"), field=f"{field}.head_sha")
    _sha(cycle.get("candidate_head_sha"), field=f"{field}.candidate_head_sha")

    for event_index, event in enumerate(_object_list(cycle, "events", field=f"{field}.events")):
        event_field = f"{field}.events[{event_index}]"
        for key in ("event_id", "base", "head_branch"):
            _nonempty_string(event, key, field=f"{event_field}.{key}")
        kind = _nonempty_string(event, "kind", field=f"{event_field}.kind").lower()
        action = _nonempty_string(event, "action", field=f"{event_field}.action").lower()
        if (kind, action) == ("workflow_dispatch", "run"):
            reason = event.get("reason")
            if not isinstance(reason, str) or reason.strip().lower() not in WORKFLOW_DISPATCH_REASONS:
                raise ContractError(f"{event_field}.reason must be changes_requested or manual")
        _repository_slug(event.get("repository"), field=f"{event_field}.repository")
        _sha(event.get("head_sha"), field=f"{event_field}.head_sha")
        _positive_integer(event, "pr_number", field=f"{event_field}.pr_number")
        _positive_integer(event, "cycle", field=f"{event_field}.cycle")

    for finding_index, finding in enumerate(_object_list(cycle, "findings", field=f"{field}.findings")):
        finding_field = f"{field}.findings[{finding_index}]"
        _nonempty_string(finding, "finding_id", field=f"{finding_field}.finding_id")
        _sha(finding.get("head_sha"), field=f"{finding_field}.head_sha")
        _string_list(finding, "dependency_blockers", field=f"{finding_field}.dependency_blockers")

    attestation = _required(cycle, "composer_attestation", dict)
    _nonempty_string(attestation, "status", field=f"{field}.composer_attestation.status")
    if "model" in attestation:
        _nonempty_string(attestation, "model", field=f"{field}.composer_attestation.model")
    for key in ("provider_call", "commit", "push", "merge"):
        if key in attestation and not isinstance(attestation[key], bool):
            raise ContractError(f"{field}.composer_attestation.{key} must be a boolean")

    scope = _required(cycle, "scope_check", dict)
    if not isinstance(scope.get("passed"), bool):
        raise ContractError(f"{field}.scope_check.passed must be a boolean")
    _string_list(scope, "allowed_paths", field=f"{field}.scope_check.allowed_paths")
    _string_list(scope, "changed_paths", field=f"{field}.scope_check.changed_paths")

    validation = _required(cycle, "validation", dict)
    if not isinstance(validation.get("passed"), bool):
        raise ContractError(f"{field}.validation.passed must be a boolean")
    _sha(validation.get("head_sha"), field=f"{field}.validation.head_sha")
    if "failed_gate" in validation:
        _nonempty_string(validation, "failed_gate", field=f"{field}.validation.failed_gate")

    if "fresh_evidence" not in cycle:
        return
    fresh = _required(cycle, "fresh_evidence", dict)
    _sha(fresh.get("head_sha"), field=f"{field}.fresh_evidence.head_sha")
    fresh_validation = _required(fresh, "validation", dict)
    if not isinstance(fresh_validation.get("passed"), bool):
        raise ContractError(f"{field}.fresh_evidence.validation.passed must be a boolean")
    _sha(fresh_validation.get("head_sha"), field=f"{field}.fresh_evidence.validation.head_sha")
    fresh_review = _required(fresh, "review", dict)
    _nonempty_string(fresh_review, "state", field=f"{field}.fresh_evidence.review.state")
    _sha(fresh_review.get("head_sha"), field=f"{field}.fresh_evidence.review.head_sha")


def _identity(root: dict[str, Any], pr: dict[str, Any], head_sha: str, cycle: int) -> str:
    return ":".join(
        (
            root["repository"],
            str(pr["number"]),
            pr["base"],
            pr["head_branch"],
            head_sha,
            f"cycle-{cycle}",
        )
    )


def _validate_root(document: dict[str, Any]) -> None:
    if document.get("schema_version") != SCHEMA_VERSION:
        raise ContractError("unsupported schema_version")
    if document.get("mode") != "provider_free_non_merge":
        raise ContractError("mode must be provider_free_non_merge")
    _repository_slug(document.get("repository"), field="repository")
    seed = _required(document, "seed", dict)
    pr = _required(seed, "pull_request", dict)
    _positive_integer(pr, "number", field="seed.pull_request.number")
    for field in ("base", "head_branch"):
        _nonempty_string(pr, field, field=f"seed.pull_request.{field}")
    _sha(pr.get("head_sha"), field="seed.pull_request.head_sha")
    if pr.get("state") != "open" or pr.get("draft") is not False:
        raise ContractError("dogfood PR must be open and non-draft")
    policy = _required(document, "policy", dict)
    if policy.get("merge_allowed") is not False:
        raise ContractError("merge_allowed must be false")
    if policy.get("live_writes_allowed") is not False:
        raise ContractError("live_writes_allowed must be false")
    if not isinstance(policy.get("required_model"), str) or not policy["required_model"]:
        raise ContractError("policy.required_model is required")
    max_cycles = policy.get("max_cycles")
    if not isinstance(max_cycles, int) or isinstance(max_cycles, bool) or not 1 <= max_cycles <= 2:
        raise ContractError("policy.max_cycles must be between 1 and 2")
    cases = _required(document, "cases", list)
    if not cases:
        raise ContractError("cases must not be empty")
    case_ids: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ContractError("each case must be an object")
        case_id = _nonempty_string(case, "id", field="case.id")
        if case_id in case_ids:
            raise ContractError(f"duplicate case id: {case_id}")
        case_ids.add(case_id)
        cycles = _required(case, "cycles", list)
        if not cycles or len(cycles) > max_cycles:
            raise ContractError(f"case {case_id} has an invalid cycle count")
        for cycle_index, cycle in enumerate(cycles, start=1):
            if not isinstance(cycle, dict):
                raise ContractError(f"case {case_id}.cycles[{cycle_index - 1}] must be an object")
            _validate_cycle(cycle, field=f"case {case_id}.cycle[{cycle_index}]")
        expected = _required(case, "expected", dict)
        if expected.get("status") not in {"blocked", "awaiting_manual_publication", "exhausted"}:
            raise ContractError(f"case {case_id} has an invalid expected status")
        _nonempty_string(expected, "reason", field=f"case {case_id}.expected.reason")


def _event_decision(
    event: dict[str, Any],
    *,
    root: dict[str, Any],
    pr: dict[str, Any],
    head_sha: str,
    cycle: int,
    seen_ids: set[str],
    seen_keys: set[str],
) -> dict[str, Any]:
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        raise ContractError("event.event_id is required")
    identity = _identity(root, pr, head_sha, cycle)
    expected = {
        "repository": root["repository"],
        "pr_number": pr["number"],
        "base": pr["base"],
        "head_branch": pr["head_branch"],
        "head_sha": head_sha,
        "cycle": cycle,
    }
    if any(event.get(field) != value for field, value in expected.items()):
        return {"event_id": event_id, "decision": "stale_noop", "key": identity}
    kind_action = (event.get("kind"), event.get("action"))
    if kind_action not in ALLOWED_EVENT_KINDS:
        return {"event_id": event_id, "decision": "unsupported_noop", "key": identity}
    if kind_action == ("workflow_dispatch", "run"):
        reason = event.get("reason")
        if not isinstance(reason, str) or reason.strip().lower() not in WORKFLOW_DISPATCH_REASONS:
            return {"event_id": event_id, "decision": "unsupported_noop", "key": identity}
    if event_id in seen_ids or identity in seen_keys:
        return {"event_id": event_id, "decision": "duplicate_noop", "key": identity}
    seen_ids.add(event_id)
    seen_keys.add(identity)
    return {"event_id": event_id, "decision": "accepted", "key": identity}


def _gate_result(
    cycle: dict[str, Any], *, root: dict[str, Any], pr: dict[str, Any], head_sha: str, cycle_number: int
) -> tuple[str | None, dict[str, Any]]:
    findings = cycle.get("findings")
    if not isinstance(findings, list) or not findings:
        return "missing_or_empty_findings", {"matching_findings": 0}
    matching = [finding for finding in findings if finding.get("head_sha") == head_sha]
    if len(matching) != len(findings):
        return "stale_or_mixed_findings", {"matching_findings": len(matching)}
    if any(finding.get("dependency_blockers") for finding in matching):
        return "dependency_blockers_present", {"matching_findings": len(matching)}

    attestation = cycle.get("composer_attestation")
    if not isinstance(attestation, dict) or attestation.get("status") != "verified":
        return "composer_attestation_missing", {"attestation": attestation or {}}
    required_model = root["policy"]["required_model"]
    if attestation.get("model") != required_model:
        return "composer_model_mismatch", {"required_model": required_model, "model": attestation.get("model")}
    if attestation.get("provider_call") is not False:
        return "provider_call_forbidden", {"provider_call": attestation.get("provider_call")}
    if any(attestation.get(field) is not False for field in ("commit", "push", "merge")):
        return "worker_authority_exceeded", {"attestation": attestation}

    scope = cycle.get("scope_check")
    if not isinstance(scope, dict) or scope.get("passed") is not True:
        return "scope_validation_failed", {"scope": scope or {}}
    allowed = set(scope.get("allowed_paths", []))
    changed = set(scope.get("changed_paths", []))
    if not allowed or not changed or not changed.issubset(allowed):
        return "scope_validation_failed", {"allowed_paths": sorted(allowed), "changed_paths": sorted(changed)}

    validation = cycle.get("validation")
    if not isinstance(validation, dict) or validation.get("passed") is not True:
        return "validation_failed", {"validation": validation or {}}
    if validation.get("head_sha") != head_sha:
        return "validation_stale_head", {"validation_head_sha": validation.get("head_sha"), "head_sha": head_sha}

    candidate = _sha(cycle.get("candidate_head_sha"), field="candidate_head_sha")
    if candidate == head_sha:
        return "candidate_head_not_advanced", {"candidate_head_sha": candidate}
    fresh = cycle.get("fresh_evidence")
    if not isinstance(fresh, dict) or fresh.get("head_sha") != candidate:
        return "fresh_exact_head_evidence_missing", {"candidate_head_sha": candidate}
    fresh_validation = fresh.get("validation")
    fresh_review = fresh.get("review")
    if not isinstance(fresh_validation, dict) or fresh_validation.get("passed") is not True:
        return "fresh_validation_failed", {"fresh_validation": fresh_validation or {}}
    if fresh_validation.get("head_sha") != candidate:
        return "fresh_validation_stale_head", {"fresh_validation": fresh_validation}
    if not isinstance(fresh_review, dict) or fresh_review.get("head_sha") != candidate:
        return "fresh_review_evidence_stale_head", {"fresh_review": fresh_review or {}}
    if fresh_review.get("state") != "not_requested_non_merge":
        return "live_review_request_forbidden", {"fresh_review": fresh_review}
    return None, {
        "identity": _identity(root, pr, head_sha, cycle_number),
        "candidate_head_sha": candidate,
        "finding_ids": [finding.get("finding_id") for finding in matching],
        "fresh_exact_head": candidate,
    }


def _validated_fresh_head(cycle: dict[str, Any], *, current_head: str) -> str:
    """Return a candidate head only when exact fresh-head validation proves it."""

    candidate = _sha(cycle.get("candidate_head_sha"), field="candidate_head_sha")
    fresh = cycle.get("fresh_evidence")
    if candidate == current_head or not isinstance(fresh, dict) or fresh.get("head_sha") != candidate:
        return ""
    validation = fresh.get("validation")
    review = fresh.get("review")
    if (
        not isinstance(validation, dict)
        or validation.get("passed") is not True
        or validation.get("head_sha") != candidate
    ):
        return ""
    if (
        not isinstance(review, dict)
        or review.get("head_sha") != candidate
        or review.get("state") != "not_requested_non_merge"
    ):
        return ""
    return candidate


def _run_case(case: dict[str, Any], *, root: dict[str, Any]) -> dict[str, Any]:
    seed_pr = root["seed"]["pull_request"]
    current_head = seed_pr["head_sha"]
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    transitions = ["seeded"]
    cycle_results: list[dict[str, Any]] = []
    evaluated_failed_cycles = 0
    for cycle_number, cycle in enumerate(case["cycles"], start=1):
        cycle_head = _sha(cycle.get("head_sha", current_head), field=f"{case['id']}.cycle.head_sha")
        if cycle_head != current_head:
            cycle_results.append({"cycle": cycle_number, "status": "blocked", "reason": "head_chain_drift"})
            break
        transitions.append(f"cycle_{cycle_number}_admitted")
        decisions = [
            _event_decision(
                event,
                root=root,
                pr=seed_pr,
                head_sha=cycle_head,
                cycle=cycle_number,
                seen_ids=seen_ids,
                seen_keys=seen_keys,
            )
            for event in cycle.get("events", [])
        ]
        if not any(decision["decision"] == "accepted" for decision in decisions):
            result = {"cycle": cycle_number, "status": "blocked", "reason": "no_admitted_event", "events": decisions}
            cycle_results.append(result)
            transitions.append(f"cycle_{cycle_number}_head_not_advanced")
            break
        reason, evidence = _gate_result(cycle, root=root, pr=seed_pr, head_sha=cycle_head, cycle_number=cycle_number)
        if reason:
            result = {"cycle": cycle_number, "status": "blocked", "reason": reason, "events": decisions, "evidence": evidence}
            cycle_results.append(result)
            evaluated_failed_cycles += 1
            if cycle_number < len(case["cycles"]):
                next_head = _validated_fresh_head(cycle, current_head=cycle_head)
                if not next_head:
                    transitions.append(f"cycle_{cycle_number}_head_transition_unproven")
                    break
                result["next_head_sha"] = next_head
                transitions.append(f"cycle_{cycle_number}_head_transition_validated")
                current_head = next_head
                continue
            break
        transitions.extend([f"cycle_{cycle_number}_gates_passed", f"cycle_{cycle_number}_awaiting_manual_publication"])
        cycle_results.append({"cycle": cycle_number, "status": "awaiting_manual_publication", "events": decisions, "evidence": evidence})
        break

    if any(result["status"] == "awaiting_manual_publication" for result in cycle_results):
        status = "awaiting_manual_publication"
        reason = "non_merge_manual_gate"
    elif evaluated_failed_cycles == root["policy"]["max_cycles"]:
        status = "exhausted"
        reason = "max_cycles_exhausted"
        transitions.append("cycle_budget_exhausted")
    else:
        status = "blocked"
        reason = cycle_results[-1]["reason"] if cycle_results else "no_cycle_result"
        transitions.append("blocked_fail_closed")
    expected = case["expected"]
    assertions = [
        {"id": "expected_status", "passed": status == expected["status"], "actual": status, "expected": expected["status"]},
        {"id": "expected_reason", "passed": reason == expected["reason"], "actual": reason, "expected": expected["reason"]},
    ]
    return {
        "case_id": case["id"],
        "status": status,
        "reason": reason,
        "transitions": transitions,
        "cycle_results": cycle_results,
        "counts": {
            "duplicate_noops": sum(dec["decision"] == "duplicate_noop" for result in cycle_results for dec in result.get("events", [])),
            "stale_noops": sum(dec["decision"] == "stale_noop" for result in cycle_results for dec in result.get("events", [])),
            "accepted_events": sum(dec["decision"] == "accepted" for result in cycle_results for dec in result.get("events", [])),
            "evaluated_failed_cycles": evaluated_failed_cycles,
        },
        "assertions": assertions,
        "passed": all(assertion["passed"] for assertion in assertions),
    }


def run_document(document: dict[str, Any]) -> dict[str, Any]:
    _validate_root(document)
    runs = [_run_case(case, root=document) for case in document["cases"]]
    global_assertions = [
        {"id": "merge_forbidden", "passed": document["policy"]["merge_allowed"] is False},
        {"id": "live_writes_forbidden", "passed": document["policy"]["live_writes_allowed"] is False},
        {"id": "provider_free", "passed": True},
        {"id": "all_cases_pass", "passed": all(run["passed"] for run in runs)},
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": document["mode"],
        "harness": {"name": "pr-automation-lane-07", "version": "1", "deterministic": True},
        "identity": {
            "repository": document["repository"],
            "pr_number": document["seed"]["pull_request"]["number"],
            "base": document["seed"]["pull_request"]["base"],
            "head_branch": document["seed"]["pull_request"]["head_branch"],
            "initial_head_sha": document["seed"]["pull_request"]["head_sha"],
        },
        "policy": document["policy"],
        "runs": runs,
        "assertions": global_assertions,
        "external_actions": dict(EXTERNAL_ACTIONS),
        "summary": {
            "cases": len(runs),
            "passed": sum(run["passed"] for run in runs),
            "failed": sum(not run["passed"] for run in runs),
            "all_passed": all(assertion["passed"] for assertion in global_assertions),
            "merge_attempted": False,
            "manual_gate_required": True,
        },
    }


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"cannot read JSON fixture {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ContractError("fixture root must be an object")
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, separators=(",", ": ")) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--json", action="store_true", help="emit the machine-readable acceptance receipt")
    args = parser.parse_args(argv)
    try:
        receipt = run_document(_load(args.scenario))
    except ContractError as exc:
        receipt = {"schema_version": SCHEMA_VERSION, "status": "invalid_contract", "error": str(exc)}
        print(_canonical_json(receipt), end="")
        return 2
    print(_canonical_json(receipt), end="")
    return 0 if receipt["summary"]["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
