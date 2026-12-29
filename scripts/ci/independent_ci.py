#!/usr/bin/env python3
"""Trusted-policy CI planner/aggregate; candidate artifacts never grant authority.

Execute this file from a qualified immutable controller ref, never the candidate.
Only the trusted workflow may construct context and GitHub needs conclusions.
This module does not run providers, publish, dispatch, or accept model verdicts.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

SCHEMA = "independent-ci-registry/v1"
PLAN_SCHEMA = "independent-ci-plan/v1"
RECEIPT_SCHEMA = "independent-ci-receipt/v1"
SHA = re.compile(r"[0-9a-f]{40}")
IDENTIFIER = re.compile(r"[a-z][a-z0-9-]{0,63}")
CONTEXT_KEYS = ("repository", "run_id", "run_attempt", "base_sha", "head_sha", "integration_sha", "policy_sha")


class PolicyError(ValueError):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PolicyError(message)


def canonical_digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def validate_context(context: dict[str, Any]) -> dict[str, Any]:
    _require(isinstance(context, dict), "context must be a mapping")
    _require(set(context) == set(CONTEXT_KEYS), "context fields must be exact")
    _require(isinstance(context["repository"], str) and bool(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", context["repository"])), "invalid repository")
    for key in ("run_id", "run_attempt"):
        _require(type(context[key]) is int and context[key] > 0, f"invalid {key}")
    for key in ("base_sha", "head_sha", "integration_sha", "policy_sha"):
        _require(isinstance(context[key], str) and bool(SHA.fullmatch(context[key])), f"invalid {key}")
    _require(context["integration_sha"] not in (context["base_sha"], context["head_sha"]),
             "integration must be distinct from both parent revisions")
    return dict(context)


def _safe_path(path: str) -> str:
    _require(isinstance(path, str) and path and not path.startswith("/"), "invalid changed path")
    _require(chr(92) not in path and chr(0) not in path and all(x not in {"", ".", ".."} for x in path.split("/")), "unsafe changed path")
    _require(not PurePosixPath(path).is_absolute(), "absolute changed path")
    return path


def validate_registry(registry: dict[str, Any]) -> dict[str, Any]:
    _require(isinstance(registry, dict) and set(registry) == {"schema_version", "policy_id", "semantics", "suites", "runtime_profiles"}, "registry fields must be exact")
    _require(registry["schema_version"] == SCHEMA, "unsupported registry version")
    _require(isinstance(registry["policy_id"], str) and bool(IDENTIFIER.fullmatch(registry["policy_id"])), "invalid policy id")
    _require(registry["semantics"] == ["head", "integration"], "both head and integration semantics are mandatory")
    _require(isinstance(registry["suites"], list) and registry["suites"], "empty suite registry")
    profiles = registry["runtime_profiles"]
    _require(isinstance(profiles, dict), "runtime profiles must be a trusted mapping")
    for platform, profile in profiles.items():
        _require(isinstance(platform, str) and bool(IDENTIFIER.fullmatch(platform)), "invalid runtime platform")
        _require(isinstance(profile, dict) and set(profile) == {"qualification_sha256", "image"}, "runtime profile fields must be exact")
        _require(isinstance(profile["qualification_sha256"], str) and bool(re.fullmatch(r"[0-9a-f]{64}", profile["qualification_sha256"])), "missing runtime qualification digest")
        _require(isinstance(profile["image"], str) and bool(re.fullmatch(r"[a-z0-9./:_-]+@sha256:[0-9a-f]{64}", profile["image"])), "runtime image must be digest-pinned")
    seen: set[str] = set()
    for suite in registry["suites"]:
        _require(isinstance(suite, dict) and set(suite) == {"id", "kind", "platform", "required", "paths", "command", "minimum_tests"}, "suite fields must be exact")
        sid = suite["id"]
        _require(isinstance(sid, str) and bool(IDENTIFIER.fullmatch(sid)) and sid not in seen, "invalid or duplicate suite")
        seen.add(sid)
        _require(suite["kind"] in {"unit", "integration", "e2e", "platform", "security"}, "invalid suite kind")
        _require(isinstance(suite["platform"], str) and bool(IDENTIFIER.fullmatch(suite["platform"])), "invalid platform")
        _require(suite["required"] in {"always", "when_paths_match"}, "invalid requirement")
        _require(isinstance(suite["paths"], list) and suite["paths"] and all(isinstance(x, str) and x and not x.startswith("/") and ".." not in x.split("/") for x in suite["paths"]), "invalid selection patterns")
        command = suite["command"]
        _require(command is None or (isinstance(command, list) and command and all(isinstance(x, str) and x and chr(0) not in x for x in command)), "command must be argv, not shell text")
        _require(type(suite["minimum_tests"]) is int and suite["minimum_tests"] > 0, "zero-test success forbidden")
    return registry


def build_plan(registry: dict[str, Any], context: dict[str, Any], changed_paths: list[str]) -> dict[str, Any]:
    """Paths/context must come from trusted metadata, not candidate-supplied flags."""
    validate_registry(registry)
    bound = validate_context(context)
    _require(isinstance(changed_paths, list) and changed_paths, "missing/empty changed-path inventory")
    _require(len(changed_paths) <= 3000, "changed-path inventory exceeds qualified API limit")
    paths = sorted({_safe_path(p) for p in changed_paths})
    selected, not_applicable = [], []
    for suite in registry["suites"]:
        matched = sorted(p for p in paths if any(fnmatch.fnmatchcase(p, pattern) for pattern in suite["paths"]))
        if suite["required"] == "always" or matched:
            for semantic in registry["semantics"]:
                selected.append({"key": f"{semantic}:{suite['id']}", "semantic": semantic, "candidate_sha": bound["head_sha"] if semantic == "head" else bound["integration_sha"], "suite": suite, "matched_paths": matched})
        else:
            not_applicable.append({"suite_id": suite["id"], "rationale": "trusted path selector found no matching change", "patterns": suite["paths"]})
    _require(selected, "empty required plan")
    plan = {"schema_version": PLAN_SCHEMA, "context": bound, "registry_digest": canonical_digest(registry), "changed_paths": paths, "selected": selected, "not_applicable": not_applicable}
    platforms = {x["suite"]["platform"] for x in selected}
    plan["runtime_qualifications"] = {p: registry["runtime_profiles"].get(p, {}).get("qualification_sha256") for p in sorted(platforms)}
    ready = all(plan["runtime_qualifications"].values()) and all(x["suite"]["command"] is not None for x in selected)
    plan["status"] = "ready" if ready else "blocked"
    plan["plan_digest"] = canonical_digest(plan)
    return plan


def aggregate(registry: dict[str, Any], context: dict[str, Any], changed_paths: list[str], plan: dict[str, Any], trusted_jobs: dict[str, Any]) -> dict[str, Any]:
    """Recompute requirements. Never trust a candidate plan, result file or review.

    trusted_jobs must be constructed by the trusted aggregate job from GitHub's
    needs conclusions and trusted supervisor measurements, not downloaded artifacts.
    """
    expected = build_plan(registry, context, changed_paths)
    blockers: list[str] = []
    if expected["status"] != "ready":
        blockers.append("required CI runtime/driver lacks trusted C04 qualification; no candidate execution")
    try:
        plan_matches = canonical_digest(plan) == canonical_digest(expected)
    except (ValueError, TypeError):
        plan_matches = False
    if not plan_matches:
        blockers.append("plan mismatch against trusted policy/context/path inventory")
    if not isinstance(trusted_jobs, dict) or set(trusted_jobs) != {"source", "context", "plan_digest", "jobs"}:
        trusted_jobs = {}
        blockers.append("missing or malformed trusted workflow conclusions")
    if trusted_jobs.get("source") != "github-needs-supervisor/v1":
        blockers.append("candidate artifacts/model verdicts are not CI authority")
    try:
        observed_context = validate_context(trusted_jobs.get("context"))
    except (PolicyError, TypeError, KeyError):
        observed_context = None
    if observed_context != expected["context"] or trusted_jobs.get("plan_digest") != expected["plan_digest"]:
        blockers.append("stale/mismatched workflow context or attempt")
    jobs = trusted_jobs.get("jobs", {})
    if not isinstance(jobs, dict):
        jobs = {}
        blockers.append("jobs must be a mapping")
    keys = {x["key"] for x in expected["selected"]}
    if set(jobs) != keys:
        blockers.append("missing or unexpected required suite conclusions")
    for item in expected["selected"]:
        key, suite = item["key"], item["suite"]
        result = jobs.get(key)
        if suite["command"] is None:
            blockers.append(f"{key}: native/external driver not qualified; cannot substitute a skip")
        if not isinstance(result, dict) or set(result) != {"conclusion", "candidate_sha", "tests_executed", "runtime_profile"}:
            blockers.append(f"{key}: missing/malformed result")
            continue
        if result["conclusion"] != "success":
            blockers.append(f"{key}: required suite is {result['conclusion']}, not success")
        if result["candidate_sha"] != item["candidate_sha"]:
            blockers.append(f"{key}: wrong execution semantics/SHA")
        count = result["tests_executed"]
        if type(count) is not int or count < suite["minimum_tests"]:
            blockers.append(f"{key}: missing/insufficient executed tests")
        profile = result["runtime_profile"]
        expected_profile = {"qualified": True, "secrets": False, "candidate_can_write_policy": False, "platform": suite["platform"], "qualification_sha256": expected["runtime_qualifications"].get(suite["platform"])}
        typed_profile = isinstance(profile, dict) and all(type(profile.get(k)) is bool for k in ("qualified", "secrets", "candidate_can_write_policy"))
        if not typed_profile or profile != expected_profile:
            blockers.append(f"{key}: unqualified or secret-bearing candidate runtime")
    return {"schema_version": RECEIPT_SCHEMA, "status": "passed" if not blockers else "blocked", "context": expected["context"], "registry_digest": expected["registry_digest"], "plan_digest": expected["plan_digest"], "required_suites": sorted(keys), "not_applicable": expected["not_applicable"], "blockers": blockers, "evidence_kind": "ci_policy_evaluation", "authenticated_hosted_evidence": False, "review_verdict_is_ci": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "aggregate"))
    for name in ("registry", "context", "paths", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--plan")
    parser.add_argument("--jobs")
    args = parser.parse_args()

    def load(path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    try:
        registry, context, paths = load(args.registry), load(args.context), load(args.paths)
        if args.action == "plan":
            result = build_plan(registry, context, paths)
        else:
            _require(bool(args.plan and args.jobs), "aggregate requires plan and trusted jobs")
            result = aggregate(registry, context, paths, load(args.plan), load(args.jobs))
    except (ValueError, OSError, TypeError, KeyError) as error:
        result = {"schema_version": RECEIPT_SCHEMA, "status": "blocked", "blockers": [str(error)]}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2) + chr(10), encoding="utf-8")
    return 0 if result.get("status") != "blocked" else 1


if __name__ == "__main__":
    raise SystemExit(main())
