"""Gate helpers for read-only auto-merge reporting."""

from __future__ import annotations

from typing import Any

from .auto_merge_shared import (
    MERGE_ACTOR_ROLE,
    USER_LANE_ACTORS,
    blocking_finding_count,
    check,
    source_named,
)


def actor_gate(actor: str, profiles: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[dict[str, str]]]:
    profile = profiles.get(actor)
    if not actor:
        return {}, ["auto_merge needs a merge actor"], [check("auto_merge_actor", "blocked", "missing")]
    if actor in USER_LANE_ACTORS:
        return (
            profile if isinstance(profile, dict) else {},
            [f"auto_merge actor must not use the user/manual promotion lane: {actor}"],
            [check("auto_merge_actor", "blocked", actor)],
        )
    if not isinstance(profile, dict):
        return {}, [f"unknown auto_merge actor profile: {actor}"], [check("auto_merge_actor", "blocked", actor)]
    if MERGE_ACTOR_ROLE not in profile.get("roles", []):
        return profile, [f"auto_merge actor profile {actor} does not support {MERGE_ACTOR_ROLE}"], [
            check("auto_merge_actor", "blocked", actor)
        ]
    return profile, [], [check("auto_merge_actor", "passed", actor)]


def live_gate(live_state: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    facts = live_state.get("facts", {}) if isinstance(live_state.get("facts"), dict) else {}
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    if facts.get("live_pr_state") != "read" or live_state.get("status") != "ok":
        blockers.append("auto_merge needs clean exact-head live PR state")
        checks.append(check("auto_merge_live_pr_state", "blocked", str(facts.get("live_pr_state", "missing"))))
    else:
        checks.append(check("auto_merge_live_pr_state", "passed", "exact-head live PR state is clean"))
    if facts.get("live_pr_checks") != "ready":
        blockers.append("auto_merge needs ready live PR checks")
        checks.append(check("auto_merge_required_checks", "blocked", str(facts.get("live_pr_checks", "missing"))))
    else:
        checks.append(check("auto_merge_required_checks", "passed", "ready"))
    return blockers, checks


def evidence_gate(evidence: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    status = str(evidence["facts"].get("review_evidence_status"))
    if status != "ready":
        blockers.append("auto_merge needs ready review evidence")
        checks.append(check("auto_merge_review_evidence", "blocked", status))
    else:
        checks.append(check("auto_merge_review_evidence", "passed", "ready"))
    if evidence["facts"].get("required_review_backend") == "pullfrog_review":
        blockers.append("legacy auto_merge does not support Pullfrog review authority")
        checks.append(check("auto_merge_reviewer", "blocked", "pullfrog_review"))
        return blockers, checks
    mergeguez = source_named(evidence["sources"], "mergeguez_review")
    count = blocking_finding_count(mergeguez)
    if not mergeguez or count is None:
        blockers.append("auto_merge needs explicit Mergeguez blocking finding count")
        checks.append(check("auto_merge_blocking_findings", "blocked", "missing count"))
    elif count != 0:
        blockers.append(f"auto_merge blocked by Mergeguez blocking findings: {count}")
        checks.append(check("auto_merge_blocking_findings", "blocked", str(count)))
    else:
        checks.append(check("auto_merge_blocking_findings", "passed", "0"))
    return blockers, checks
