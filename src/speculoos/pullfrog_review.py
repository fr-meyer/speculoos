"""Exact-head Pullfrog requests and independent workflow-gate readback.

Only the host broker can dispatch, authorize the repository and deduplicate a
request. A successful request is explicitly separate from a reviewed head.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from argparse import ArgumentParser, Namespace
from pathlib import Path
from typing import Any

from .artifacts import is_safe_branch_alias
from .boussole import (
    SHA_RE, SHA256_RE, _read_regular_bytes_without_symlinks, _reject_duplicate_keys,
)
from .committed_artifact import load_committed_mapping
from .github_pr_state import _broker_repo_alias, _run_broker
from .model_evidence import capture_model_evidence
from .pullfrog_threads import ThreadReadError, inspect_review_threads
from .runtime_gate import collect_task_runtime_gate, recheck_task_runtime_gate_head
from .task_metadata import canonical_payload_sha256

# Host broker user-pullfrog-rereview contract. No alternate actors or workflow.
_REVIEWER = "pullfrog[bot]"
_DISPATCHER = "fr-meyer"
_DISPATCHER_ID = 26621962
_ACTIONS_ID = 15368
_PULLFROG_ID = 1768019
_WORKFLOW = "pullfrog-exact-review.yml"
_GATE_NAME = "pullfrog-review-gate"


def add_pullfrog_options(parser: ArgumentParser) -> None:
    parser.add_argument("--reviewer", choices=("mergeguez", "pullfrog"), default="mergeguez")
    parser.add_argument("--check-review-threads", action="store_true",
                        help="Only observe review threads and exact refs via GitHub CLI. Never dispatch.")
    parser.add_argument("--expected-base-sha", help="Exact PR base commit for Pullfrog.")
    parser.add_argument("--pullfrog-receipt", help="Read back a Pullfrog workflow gate receipt without dispatch.")
    parser.add_argument("--pullfrog-receipt-sha256", help="Independently pinned digest of the receipt bytes.")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _matches(payload: dict[str, Any], **expected: Any) -> bool:
    # Comparing integers with a boolean or float must fail.
    return all(type(payload.get(key)) is type(value) and payload[key] == value
               for key, value in expected.items())


def _positive(value: Any) -> bool:
    return type(value) is int and value > 0


def _digest(value: Any) -> bool:
    return isinstance(value, str) and SHA256_RE.fullmatch(value) is not None


def _strict_json(raw: bytes) -> dict[str, Any]:
    def reject_number(_: str) -> None:
        raise ValueError("non-finite number")

    if len(raw) > 65536:
        return {}
    try:
        return _mapping(json.loads(
            raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys,
            parse_constant=reject_number,
        ))
    except (ValueError, RecursionError):
        return {}


def _check_policy(manifest: dict[str, Any], slug: str) -> bool:
    policy = _mapping(manifest.get("review_policy"))
    return (
        _mapping(manifest.get("repository")).get("fork") == slug
        and _mapping(manifest.get("actor_policy")).get("review_actor") == "pullfrog_review"
        and _mapping(policy.get("pullfrog_review")).get("policy") == "primary"
        and all(_mapping(policy.get(key)).get("policy") == "disabled"
                for key in ("mergeguez_review", "self_managed"))
        and _matches(_mapping(policy.get("required_pr_review")), policy="required",
                     primary=["pullfrog_review"], fallback_any_of=[])
    )


def _live_identity(
    payload: dict[str, Any], slug: str, number: int,
    base: str, base_sha: str, branch: str, head: str,
) -> dict[str, Any]:
    author = _mapping(payload.get("author"))
    login = author.get("login")
    if (
        not _matches(payload, repo=slug, number=number, state="open", draft=False,
                     read_only=True, mergeable=True)
        or payload.get("cross_repository", False) is not False
        or any(payload.get(k, slug) != slug for k in ("source_repository", "target_repository"))
        or not _matches(_mapping(payload.get("base")), ref=base, sha=base_sha, repo=slug)
        or not _matches(_mapping(payload.get("head")), ref=branch, sha=head, repo=slug)
        or not _positive(author.get("id"))
        or not isinstance(login, str)
        or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,94}(?:\[bot\])?", login)
        or author.get("type") != ("Bot" if login.endswith("[bot]") else "User")
        or login == _REVIEWER
    ):
        return {}
    for key, records in (("reviews", "pull_request_reviews"), ("checks", "check_runs")):
        group = _mapping(payload.get(key))
        items = group.get(records)
        if (group.get("errors") != [] or not isinstance(items, list)
                or not all(isinstance(item, dict) for item in items)):
            return {}
    return {
        "repository_slug": slug, "pr_number": number,
        "base_ref": base, "base_sha": base_sha, "head_ref": branch, "head_sha": head,
        "head_repository_slug": slug, "base_repository_slug": slug,
        "author_login": login, "author_account_id": author["id"], "author_type": author["type"],
    }


def _latest_check(payload: dict[str, Any], name: str) -> dict[str, Any]:
    runs = [r for r in payload["checks"]["check_runs"] if r.get("name") == name]
    if not runs or not all(_positive(r.get("id")) for r in runs):
        return {}
    if len({r["id"] for r in runs}) != len(runs):
        return {}
    return max(runs, key=lambda r: r["id"])


def _readback(
    payload: dict[str, Any], identity: dict[str, Any], receipt: dict[str, Any],
) -> dict[str, Any]:
    """Match a protected exact-workflow receipt to *current* broker observations.

    Do not trust a file, a comment, a successful check alone or a check
    selected by an old receipt. This is review evidence only.
    """
    authority = _mapping(receipt.get("authority"))
    contract = _mapping(receipt.get("contract"))
    decision = _mapping(receipt.get("decision"))
    gate = _mapping(receipt.get("gate"))
    slug, number, head = identity["repository_slug"], identity["pr_number"], identity["head_sha"]
    if not (
        _matches(receipt, schema="pullfrog-review-authority-gate.v1", repository=slug,
                 pr_number=number, base_sha=identity["base_sha"], head_sha=head,
                 raw_text_included=False)
        and _matches(authority, same_repository=True, trusted_author=True, mutation_authorized=True)
        and _digest(authority.get("policy_digest"))
        and _matches(contract, schema="pullfrog-review-contract.v3", evidence_profile="exact-workflow",
                     status="clean", blockers=[], finding_count=0, unresolved_pullfrog_count=0,
                     exact_review_check_app_id=_ACTIONS_ID)
        and _positive(contract.get("review_id"))
        and _positive(contract.get("exact_review_check_id"))
        and _digest(contract.get("evidence_digest"))
        and _digest(contract.get("review_freshness_digest"))
        and _matches(decision, success=True, conclusion="success", blockers=[], contract_status="clean",
                     exact_review_check_id=contract["exact_review_check_id"])
        and _positive(gate.get("check_run_id"))
    ):
        return {}
    binding = canonical_payload_sha256({
        **identity,
        "trusted_author_policy_schema": "pullfrog-trusted-author-policy.v1",
        "trusted_author_policy_digest": authority["policy_digest"],
    })
    external = f"pullfrog-review-gate:v4:{binding}:exact-workflow:{contract['review_freshness_digest']}"
    exact = _latest_check(payload, "pullfrog-exact-review")
    live_gate = _latest_check(payload, _GATE_NAME)
    common = dict(head_sha=head, app_id=_ACTIONS_ID, status="completed", conclusion="success")
    if not (
        _matches(gate, **common, app_slug="github-actions", external_id=external)
        and _matches(live_gate, **common, app="github-actions",
                     id=gate["check_run_id"], external_id=external)
        and _matches(exact, **common, app="github-actions", id=contract["exact_review_check_id"])
        and re.fullmatch(r"pullfrog-exact-review:v1:[a-f0-9]{64}", str(exact.get("external_id")))
        and exact["id"] != live_gate["id"]
    ):
        return {}

    # The broker projects the review id through the GitHub review permalink.
    by_id = {}
    prefix = f"https://github.com/{slug}/pull/{number}#pullrequestreview-"
    for review in payload["reviews"]["pull_request_reviews"]:
        if review.get("user_login") != _REVIEWER or review.get("commit_id") != head:
            continue
        url = str(review.get("html_url"))
        suffix = url.removeprefix(prefix)
        if (not url.startswith(prefix) or not re.fullmatch("[1-9][0-9]{0,19}", suffix)
                or review.get("user_type") != "Bot" or int(suffix) in by_id):
            return {}
        by_id[int(suffix)] = review
    review_id = contract["review_id"]
    if max(by_id, default=0) != review_id or by_id[review_id].get("state") != "COMMENTED":
        return {}
    return {
        "kind": "pullfrog_review", "status": "passed", "reviewed_head_sha": head,
        "base_sha": identity["base_sha"], "review_id": review_id,
        "evidence_ref": by_id[review_id]["html_url"], "gate_check_id": gate["check_run_id"],
        "exact_review_check_id": exact["id"], "blocking_finding_count": 0,
        "evidence_digest": contract["evidence_digest"],
        "review_freshness_digest": contract["review_freshness_digest"],
    }


def _request(
    args: Namespace, identity: dict[str, Any], request_id: str, default_branch: str,
) -> dict[str, Any]:
    """The protected broker owns the durable lock and exact-id request journal."""
    command = [
        args.broker_command, "user-pullfrog-rereview", _broker_repo_alias(args),
        str(identity["pr_number"]), "--expected-base", identity["base_ref"],
        "--expected-base-sha", identity["base_sha"], "--expected-head-branch", identity["head_ref"],
        "--expected-head-sha", identity["head_sha"], "--expected-author-login", identity["author_login"],
        "--expected-author-id", str(identity["author_account_id"]), "--expected-author-type", identity["author_type"],
        "--expected-user-login", _DISPATCHER, "--expected-user-id", str(_DISPATCHER_ID),
        "--expected-primary-app-id", str(_PULLFROG_ID), "--expected-gate-app-id", str(_ACTIONS_ID),
        "--expected-reviewer-login", _REVIEWER, "--request-id", request_id, "--json",
    ]
    try:
        completed = subprocess.run(command, check=False, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    response = _strict_json(completed.stdout) if completed.returncode == 0 else {}
    dispatched = response.get("dispatched")
    if (
        "dispatch_error" in response or not isinstance(dispatched, bool)
        or not _matches(
            response, repo=identity["repository_slug"], number=identity["pr_number"],
            base_ref=identity["base_ref"], base_sha=identity["base_sha"],
            head_ref=identity["head_ref"], head_sha=identity["head_sha"],
            author_login=identity["author_login"], author_id=identity["author_account_id"],
            reviewer_login=_REVIEWER, gate_app_id=_ACTIONS_ID, primary_app_id=_PULLFROG_ID,
            request_id=request_id, workflow=_WORKFLOW, workflow_ref=default_branch,
            draft=False, mergeable=True, already_requested=not dispatched,
        )
        or response.get("request_state") not in (("accepted",) if dispatched else ("accepted", "observed"))
    ):
        return {}
    return {k: response[k] for k in ("request_id", "request_state", "dispatched", "already_requested")}


def collect_pullfrog_review(args: Namespace) -> dict[str, Any]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    warnings: list[str] = []
    facts = {"reviewer": "pullfrog", "request_execution": "not-performed"}
    repo = Path(args.repo).resolve()
    report = {
        "command": "request-review", "repo": str(repo), "repo_slug": args.repo_slug,
        "status": "blocked", "blockers": blockers, "warnings": warnings, "checks": checks,
        "facts": facts, "merge_authorized": False, "request_result": {},
    }
    slug, base = args.repo_slug or "", args.expected_base or args.base
    branch, head, base_sha = args.expected_head_branch or "", args.expected_head_sha or "", args.expected_base_sha or ""
    number_text = str(args.pr or "").removeprefix("#")
    reading = args.pullfrog_receipt is not None or args.pullfrog_receipt_sha256 is not None
    if (
        not re.fullmatch(r"fr-meyer/[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", slug)
        or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,99}", _broker_repo_alias(args))
        or not re.fullmatch(r"[1-9][0-9]{0,9}", number_text)
        or not SHA_RE.fullmatch(head) or not SHA_RE.fullmatch(base_sha)
        or not all(is_safe_branch_alias(ref) and ref == ref.strip() for ref in (base, branch))
        or getattr(args, "broker_with_project_token", False) or args.force
    ):
        blockers.append("Pullfrog needs a supported repository, exact PR, base and head refs and SHAs, without force or project token")
        return report
    threads_only = getattr(args, "check_review_threads", False)
    if threads_only and (args.confirm_request or reading):
        blockers.append("--check-review-threads is a separate read-only observation")
        return report
    if reading and (args.confirm_request or not args.pullfrog_receipt or not _digest(args.pullfrog_receipt_sha256)):
        blockers.append("Pullfrog readback requires a receipt and external SHA-256 without confirmation")
        return report
    if not reading and not threads_only and bool(args.dry_run) == bool(args.confirm_request):
        blockers.append("Pullfrog request needs exactly one of --dry-run or --confirm-request")
        return report

    manifest = load_committed_mapping(
        repo, repo / ".speculoos/manifest.yaml", blockers, checks, owner="Pullfrog",
        noun="manifest", check_name="pullfrog_policy", head_sha=head,
    )
    if manifest is None or not _check_policy(manifest, slug):
        blockers.append("committed policy must require Pullfrog alone for this repository")
        return report
    default_branch = _mapping(manifest["repository"]).get("default_branch")
    if not isinstance(default_branch, str) or not is_safe_branch_alias(default_branch):
        blockers.append("Pullfrog needs the trusted default branch")
        return report
    task_gate = collect_task_runtime_gate(
        args, repo, blockers, checks, warnings, review_adapter="pullfrog", expected_head_sha=head,
    )
    if task_gate is None or blockers:
        return report
    report["task_contract"] = {"task": args.task, "head_sha": head, "path": f".speculoos/tasks/{args.task}.yaml"}
    if task_gate.report is not None:
        report["runtime_gate"] = task_gate.report

    receipt = {}
    if reading:
        path = Path(args.pullfrog_receipt)
        raw, _ = _read_regular_bytes_without_symlinks(path if path.is_absolute() else repo / path, max_bytes=65536)
        if raw and hashlib.sha256(raw).hexdigest() == args.pullfrog_receipt_sha256:
            receipt = _strict_json(raw)
        if not receipt:
            blockers.append("Pullfrog receipt is unreadable, invalid or does not match its digest")
            return report

    if reading or threads_only:
        try:
            snapshot = inspect_review_threads(slug, int(number_text), base, base_sha, branch, head)
        except ThreadReadError as exc:
            blockers.append(str(exc))
            return report
        report["review_threads"] = snapshot
        if snapshot["unresolved_pullfrog_count"]:
            blockers.append("unresolved Pullfrog review threads remain")
            return report
        if reading and snapshot["draft"]:
            blockers.append("a draft PR cannot validate a completed review receipt")
            return report
        if threads_only:
            recheck_task_runtime_gate_head(repo, task_gate, blockers, checks, label="review")
            if not blockers:
                report["status"] = "ok"
            return report

    payload, error = _run_broker(args, number_text)
    identity = _live_identity(payload or {}, slug, int(number_text), base, base_sha, branch, head)
    if error or not identity:
        blockers.append("Pullfrog cannot confirm live PR identity and complete check and review readback")
        return report
    request_id = canonical_payload_sha256({"kind": "speculoos.pullfrog-request.v1", **identity})
    facts["request_id"] = request_id
    recheck_task_runtime_gate_head(repo, task_gate, blockers, checks, label="review")
    if blockers:
        return report
    if reading:
        evidence = _readback(payload, identity, receipt)
        if not evidence:
            blockers.append("Pullfrog clean exact-workflow receipt does not match the latest live evidence")
            return report
        report["review_evidence"] = {**evidence, "receipt_sha256": args.pullfrog_receipt_sha256}
        report["status"] = "ok"
    elif any(
        r.get("name") in (_GATE_NAME, "pullfrog-exact-review")
        and r.get("head_sha") == head and (r.get("status") != "completed" or r.get("conclusion") == "success")
        for r in payload["checks"]["check_runs"]
    ):
        blockers.append("Pullfrog has active or successful exact-head checks, reconcile before another request")
        return report
    elif args.dry_run:
        report["status"] = "ok"
    else:
        result = _request(args, identity, request_id, default_branch)
        if not result:
            facts["request_execution"] = "indeterminate"
            blockers.append("Pullfrog dispatch unconfirmed, reconcile the same request id through the protected broker")
            return report
        facts["request_execution"] = "performed" if result["dispatched"] else "already-requested"
        report["request_result"] = result
        report["status"] = "requested"
    if task_gate.report is not None:
        report["model_evidence"] = capture_model_evidence(
            task_gate.report, task=args.task, executor="pullfrog", step="review",
            operation={"kind": "pullfrog-readback" if reading else "pullfrog-request",
                       "execution": facts["request_execution"], "identity": identity,
                       "request_id": request_id, "receipt_sha256": args.pullfrog_receipt_sha256},
        )
    return report
