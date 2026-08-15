"""Provider-free plan for a guarded publish-and-re-review cycle.

This module deliberately consumes sanitized, broker-shaped receipts instead of
calling GitHub or Mergeguez.  It describes the writes that a later, explicitly
approved executor could perform, and fails closed when any exact-head or
readback invariant is missing.
"""

from __future__ import annotations

import json
import re
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report

SCHEMA = "speculoos.publish-rereview-plan/v1"
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PR_RE = re.compile(r"^[1-9][0-9]*$")
PUBLICATION_STATUSES = {"published", "pushed"}
REVIEW_REQUEST_STATUSES = {"completed", "succeeded", "success"}
REVIEW_STATUSES = {"approved", "passed", "pending", "queued", "requested", "running", "success"}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sha(value: object) -> str:
    candidate = _text(value).lower()
    return candidate if SHA_RE.fullmatch(candidate) else ""


def _pr_number(value: object) -> str:
    candidate = _text(value).removeprefix("#")
    return candidate if PR_RE.fullmatch(candidate) else ""


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _stage_blockers(
    payload: object,
    *,
    stage: str,
    repo_slug: str,
    base: str,
    branch: str,
    pr_number: str,
    expected_head_sha: str = "",
) -> list[str]:
    """Validate the allow-listed PR scope used by every broker readback."""

    if not isinstance(payload, dict):
        return [f"{stage} receipt is missing or malformed"]
    blockers: list[str] = []
    actual_repo = _text(payload.get("repo"))
    if actual_repo != repo_slug:
        blockers.append(f"{stage} repository mismatch: expected {repo_slug}, got {actual_repo or 'missing'}")
    actual_number = _pr_number(payload.get("number", payload.get("pr")))
    if actual_number != pr_number:
        blockers.append(f"{stage} PR number mismatch: expected {pr_number}, got {actual_number or 'missing'}")
    if _text(payload.get("state")).lower() != "open":
        blockers.append(f"{stage} PR is not explicitly open")
    if payload.get("draft") is not False:
        blockers.append(f"{stage} PR draft state is not explicitly false")
    base_payload = _mapping(payload.get("base"))
    head_payload = _mapping(payload.get("head"))
    if _text(base_payload.get("repo")) != repo_slug:
        blockers.append(f"{stage} base repository mismatch")
    if _text(head_payload.get("repo")) != repo_slug:
        blockers.append(f"{stage} head repository mismatch")
    if _text(base_payload.get("ref")) != base:
        blockers.append(f"{stage} base branch mismatch: expected {base}")
    if _text(head_payload.get("ref")) != branch:
        blockers.append(f"{stage} head branch mismatch: expected {branch}")
    actual_head_sha = _sha(head_payload.get("sha"))
    if not actual_head_sha:
        blockers.append(f"{stage} head SHA is missing or malformed")
    elif expected_head_sha and actual_head_sha != expected_head_sha:
        blockers.append(f"{stage} head SHA mismatch: expected {expected_head_sha}, got {actual_head_sha}")
    return blockers


def _receipt_sha_blockers(
    payload: dict[str, Any],
    *,
    stage: str,
    label: str,
    expected_sha: str,
    fields: tuple[str, ...],
) -> list[str]:
    supplied = [(field, payload.get(field)) for field in fields if field in payload]
    if not supplied:
        return [f"{stage} {label} mismatch: expected {expected_sha}, got missing"]

    blockers: list[str] = []
    for field, raw_value in supplied:
        actual_sha = _sha(raw_value)
        if not actual_sha:
            blockers.append(f"{stage} {label} field {field} is missing or malformed")
        elif actual_sha != expected_sha:
            blockers.append(
                f"{stage} {label} mismatch for {field}: expected {expected_sha}, got {actual_sha}"
            )
    return blockers


def _receipt_scope_blockers(
    payload: object,
    *,
    stage: str,
    repo_slug: str,
    base: str,
    branch: str,
    pr_number: str,
    expected_head_sha: str,
    success_statuses: set[str],
    head_sha_fields: tuple[str, ...],
) -> list[str]:
    if not isinstance(payload, dict):
        return [f"{stage} receipt is missing or malformed"]
    blockers: list[str] = []
    for key, expected, label in (
        ("repo", repo_slug, "repository"),
        ("base", base, "base branch"),
        ("branch", branch, "head branch"),
    ):
        actual = _text(payload.get(key))
        if actual != expected:
            blockers.append(f"{stage} {label} mismatch: expected {expected}, got {actual or 'missing'}")
    actual_number = _pr_number(payload.get("number", payload.get("pr")))
    if actual_number != pr_number:
        blockers.append(f"{stage} PR number mismatch: expected {pr_number}, got {actual_number or 'missing'}")
    blockers.extend(
        _receipt_sha_blockers(
            payload,
            stage=stage,
            label="exact head",
            expected_sha=expected_head_sha,
            fields=head_sha_fields,
        )
    )
    status = _text(payload.get("status")).lower()
    if status not in success_statuses:
        blockers.append(f"{stage} did not explicitly succeed: {status or 'missing'}")
    return blockers


def _load_json(path_value: object, *, label: str, repo: Path, blockers: list[str]) -> dict[str, Any]:
    raw_path = _text(path_value)
    if not raw_path:
        blockers.append(f"{label} receipt path is required")
        return {}
    path = Path(raw_path)
    if not path.is_absolute():
        path = repo / path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        blockers.append(f"could not read {label} receipt: {exc}")
        return {}
    if not isinstance(data, dict):
        blockers.append(f"{label} receipt must be a JSON object")
        return {}
    return data


def _review_status(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    for key in ("mergeguez_review", "review_request", "review"):
        nested = _mapping(payload.get(key))
        if nested:
            return _text(nested.get("status")).lower(), nested
    return _text(payload.get("review_status")).lower(), payload


def collect_publish_rereview_plan(args: Namespace) -> dict[str, Any]:
    """Return a no-write plan from four sanitized/mock broker receipts."""

    repo = Path(_text(getattr(args, "repo", ".")) or ".").resolve()
    blockers: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, str]] = []
    repo_slug = _text(getattr(args, "repo_slug", None))
    base = _text(getattr(args, "base", None)) or "dev"
    branch = _text(getattr(args, "branch", None))
    requested_pr = _pr_number(getattr(args, "pr", None))

    pre_state = _load_json(getattr(args, "pre_state", None), label="pre-publish", repo=repo, blockers=blockers)
    pre_head = _sha(_mapping(pre_state.get("head")).get("sha"))
    if not repo_slug:
        repo_slug = _text(pre_state.get("repo"))
    if not branch:
        branch = _text(_mapping(pre_state.get("head")).get("ref"))
    if not requested_pr:
        requested_pr = _pr_number(pre_state.get("number", pre_state.get("pr")))
    repository_parts = repo_slug.split("/")
    if not REPO_RE.fullmatch(repo_slug) or any(part in {".", ".."} for part in repository_parts):
        blockers.append("a valid --repo-slug or pre-publish repository is required")
    if not branch:
        blockers.append("a head branch is required")
    if not requested_pr:
        blockers.append("a positive PR number is required")
    expected_old_head = _sha(getattr(args, "expected_old_head_sha", None)) or pre_head
    pre_blockers = _stage_blockers(
        pre_state,
        stage="pre-publish",
        repo_slug=repo_slug,
        base=base,
        branch=branch,
        pr_number=requested_pr,
        expected_head_sha=expected_old_head,
    )
    blockers.extend(pre_blockers)
    checks.append(_check("pre_publish_re_read", "blocked" if pre_blockers else "passed", "; ".join(pre_blockers) or "exact PR scope verified"))
    if not pre_head:
        blockers.append("pre-publish receipt has no valid current head SHA")
    if expected_old_head and pre_head and expected_old_head != pre_head:
        blockers.append(f"expected old head mismatch: expected {expected_old_head}, got {pre_head}")

    publication = _load_json(
        getattr(args, "publication_receipt", None),
        label="publication",
        repo=repo,
        blockers=blockers,
    )
    publication_status = _text(publication.get("status")).lower()
    new_head = _sha(
        publication.get("new_head_sha")
        or publication.get("head_sha")
        or publication.get("fresh_head_sha")
    )
    publication_blockers = _receipt_scope_blockers(
        publication,
        stage="publication",
        repo_slug=repo_slug,
        base=base,
        branch=branch,
        pr_number=requested_pr,
        expected_head_sha=new_head,
        success_statuses=PUBLICATION_STATUSES,
        # expected_head_sha is the pre-publication binding, never the fresh head.
        head_sha_fields=("new_head_sha", "head_sha", "fresh_head_sha"),
    ) if new_head else ["publication receipt has no valid fresh head SHA"]
    if publication_status not in PUBLICATION_STATUSES:
        publication_blockers.append(f"publication did not explicitly succeed: {publication_status or 'missing'}")
    publication_blockers.extend(
        _receipt_sha_blockers(
            publication,
            stage="publication",
            label="old head",
            expected_sha=expected_old_head,
            fields=("expected_head_sha", "old_head_sha", "previous_head_sha"),
        )
    )
    if new_head and expected_old_head and new_head == expected_old_head:
        publication_blockers.append("publication did not produce a fresh head")
    blockers.extend(publication_blockers)
    checks.append(_check("guarded_publication_receipt", "blocked" if publication_blockers else "passed", "; ".join(publication_blockers) or "completed publication receipt verified"))
    if not new_head:
        blockers.append("fresh head capture is unavailable")
    checks.append(_check("fresh_head_capture", "blocked" if not new_head else "passed", new_head or "missing"))

    request_receipt = _load_json(
        getattr(args, "review_request_receipt", None),
        label="review-request",
        repo=repo,
        blockers=blockers,
    )
    request_blockers = _receipt_scope_blockers(
        request_receipt,
        stage="review-request",
        repo_slug=repo_slug,
        base=base,
        branch=branch,
        pr_number=requested_pr,
        expected_head_sha=new_head,
        success_statuses=REVIEW_REQUEST_STATUSES,
        head_sha_fields=("expected_head_sha", "head_sha", "new_head_sha"),
    ) if new_head else ["review-request cannot bind without a fresh head"]
    reviewer = _text(request_receipt.get("reviewer")).lower()
    if reviewer != "mergeguez":
        request_blockers.append("review-request reviewer must explicitly be Mergeguez")
    if not (
        request_receipt.get("requested") is True
        or _text(request_receipt.get("request_id"))
        or _text(request_receipt.get("comment_url") or request_receipt.get("command_comment_url"))
    ):
        request_blockers.append("review-request receipt lacks explicit request evidence")
    blockers.extend(request_blockers)
    checks.append(_check("exact_head_review_request_receipt", "blocked" if request_blockers else "passed", "; ".join(request_blockers) or "completed request receipt bound to fresh head"))

    post_state = _load_json(getattr(args, "post_state", None), label="post-request", repo=repo, blockers=blockers)
    post_blockers = _stage_blockers(
        post_state,
        stage="post-request",
        repo_slug=repo_slug,
        base=base,
        branch=branch,
        pr_number=requested_pr,
        expected_head_sha=new_head,
    ) if new_head else ["post-request readback cannot bind without a fresh head"]
    post_status, review_payload = _review_status(post_state)
    if post_status not in REVIEW_STATUSES:
        post_blockers.append(f"post-request Mergeguez status is not actionable: {post_status or 'missing'}")
    reviewed_head = _sha(
        review_payload.get("reviewed_head_sha")
        or review_payload.get("head_sha")
        or post_state.get("reviewed_head_sha")
    )
    if not reviewed_head:
        post_blockers.append("post-request review evidence is missing an exact reviewed head SHA")
    elif new_head and reviewed_head != new_head:
        post_blockers.append(f"post-request reviewed head is stale: expected {new_head}, got {reviewed_head}")
    blockers.extend(post_blockers)
    checks.append(_check("post_request_readback", "blocked" if post_blockers else "passed", "; ".join(post_blockers) or f"fresh head read back; review status {post_status}"))

    transitions = [
        {"name": "pre_publish_re_read", "status": "blocked" if pre_blockers else "passed"},
        {"name": "guarded_publication_receipt", "status": "blocked" if publication_blockers else "completed"},
        {"name": "fresh_head_capture", "status": "blocked" if not new_head else "passed"},
        {"name": "exact_head_review_request_receipt", "status": "blocked" if request_blockers else "completed"},
        {"name": "post_request_readback", "status": "blocked" if post_blockers else "passed"},
    ]
    status = "blocked" if blockers else "completed"
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "command": "publish-rereview-plan",
        "status": status,
        "phase": "blocked" if blockers else "post_request_verified",
        "repo": str(repo),
        "repo_slug": repo_slug,
        "facts": {
            "pr": requested_pr,
            "base": base,
            "branch": branch,
            "old_head_sha": expected_old_head,
            "fresh_head_sha": new_head,
            "post_request_review_status": post_status,
            "writes_performed": [],
        },
        "transitions": transitions,
        "checks": checks,
        "warnings": warnings,
        "blockers": blockers,
        "execution_boundary": {
            "status": "no_action",
            "proposed_operations": [],
            "writes_performed_by_planner": [],
            "detail": "input receipts describe completed external operations; this verifier emits no executable proposal",
        },
        "publication_evidence": {
            "operation": "push-branch",
            "broker": "mergeguez",
            "repo": repo_slug,
            "branch": branch,
            "base": base,
            "expected_old_head_sha": expected_old_head,
            "observed_new_head_sha": new_head,
            "receipt_status": publication_status,
            "status": "verified_completed" if not publication_blockers else "blocked",
        },
        "review_request_evidence": {
            "operation": "user-mergeguez-review-comment",
            "broker": "mergeguez",
            "repo": repo_slug,
            "pr": requested_pr,
            "observed_head_sha": new_head,
            "reviewer": "mergeguez",
            "receipt_status": _text(request_receipt.get("status")).lower(),
            "status": "verified_completed" if not request_blockers else "blocked",
        },
        "write_boundary": {
            "status": "passed",
            "detail": "verifier only; completed operations are observed from receipts and no future write is proposed",
        },
    }
    return report


def publish_rereview_plan_command(args: Namespace) -> int:
    report = collect_publish_rereview_plan(args)
    emit_report(report, getattr(args, "json", False))
    return 0 if report["status"] == "completed" else 1
