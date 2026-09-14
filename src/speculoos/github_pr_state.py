"""Live read-only GitHub PR state checks through a broker."""

from __future__ import annotations

import json
import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any


REPOSITORY_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _checks_ready(checks_payload: dict[str, Any]) -> bool:
    if checks_payload.get("ready") is True:
        return True

    errors = checks_payload.get("errors")
    if isinstance(errors, list) and errors:
        return False

    raw_check_runs = checks_payload.get("check_runs")
    check_runs = raw_check_runs if isinstance(raw_check_runs, list) else []
    passing_conclusions = {"success", "skipped", "neutral"}
    for run in check_runs:
        if not isinstance(run, dict):
            return False
        if run.get("status") != "completed" or run.get("conclusion") not in passing_conclusions:
            return False

    combined_status = checks_payload.get("combined_status")
    if not isinstance(combined_status, dict):
        return not check_runs

    status_state = str(combined_status.get("state") or "").strip().lower()
    statuses = combined_status.get("statuses")
    status_count = combined_status.get("total_count")
    no_statuses = (
        status_count == 0
        or (isinstance(statuses, list) and not statuses)
    )
    if no_statuses and status_state in {"", "pending"}:
        return True
    return status_state in {"", "success"}


def _broker_repo_alias(args: Namespace) -> str:
    explicit = getattr(args, "broker_repo", None)
    if explicit:
        return str(explicit)
    repo_slug = getattr(args, "repo_slug", None)
    if repo_slug and "/" in str(repo_slug):
        return str(repo_slug).rsplit("/", 1)[1].lower()
    repo = getattr(args, "repo", ".")
    return Path(str(repo)).resolve().name.lower()


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _repository_identity(value: object) -> tuple[str, bool]:
    """Return (canonical owner/name, malformed).

    Absent or blank values are ("", False). A present non-canonical value is
    ("", True) so callers can fail closed instead of falling back.
    """

    if isinstance(value, dict):
        if not any(key in value for key in ("full_name", "repo", "name")):
            return "", False
        value = value.get("full_name") or value.get("repo") or value.get("name")
    if value is None:
        return "", False
    repository = _safe_text(value).strip("/")
    if not repository:
        return "", False
    if not REPOSITORY_RE.fullmatch(repository):
        return "", True
    owner, name = repository.split("/", 1)
    return f"{owner}/{name}", False


def _first_repository(*values: object) -> tuple[str, bool]:
    for value in values:
        canonical, malformed = _repository_identity(value)
        if malformed:
            return "", True
        if canonical:
            return canonical, False
    return "", False


def _optional_repository(value: object, *, fallback: str = "") -> tuple[str, bool]:
    canonical, malformed = _repository_identity(value)
    if malformed:
        return "", True
    return canonical or fallback, False


def _explicit_target_repository(args: Namespace) -> tuple[str, bool]:
    canonical, malformed = _repository_identity(getattr(args, "expected_target_repository", None))
    if malformed or canonical:
        return canonical, malformed
    return _repository_identity(getattr(args, "expected_target_repo", None))


def _repository_matches(left: str, right: str) -> bool:
    return bool(left and right and left.lower() == right.lower())


def _project_token_broker_error(args: Namespace) -> str | None:
    if not getattr(args, "broker_with_project_token", False):
        return None
    source, source_malformed = _repository_identity(getattr(args, "repo_slug", None))
    target, target_malformed = _explicit_target_repository(args)
    if source_malformed or target_malformed or not source or not target:
        return "project-scoped token lane requires a canonical target repository that matches the source"
    if not _repository_matches(source, target):
        return "cross-repository PR readback cannot use the project-scoped token lane"
    return None


def _author_payload(payload: dict[str, Any]) -> dict[str, Any]:
    author = payload.get("author")
    if isinstance(author, dict):
        return author
    user = payload.get("user")
    if isinstance(user, dict):
        return user
    return {}


def _lower_contains_mergeguez(value: object) -> bool:
    return "mergeguez" in _safe_text(value).lower()


def _status_from_check_run(run: dict[str, Any]) -> str:
    status = _safe_text(run.get("status")).lower()
    conclusion = _safe_text(run.get("conclusion")).lower()
    if status and status != "completed":
        return "pending"
    if conclusion == "success":
        return "approved"
    if conclusion in {"failure", "timed_out", "cancelled", "action_required"}:
        return "failed"
    if conclusion in {"skipped", "neutral"}:
        return "skipped"
    return "pending"


def _status_from_commit_status(status: dict[str, Any]) -> str:
    state = _safe_text(status.get("state")).lower()
    if state == "success":
        return "approved"
    if state in {"failure", "error"}:
        return "failed"
    if state == "pending":
        return "pending"
    return "missing"


def _status_from_review(review: dict[str, Any]) -> str:
    state = _safe_text(review.get("state")).upper()
    body = _safe_text(review.get("body")).lower()
    if state == "APPROVED":
        return "approved"
    if state == "CHANGES_REQUESTED":
        return "failed"
    clean_review_phrases = (
        "no issues",
        "no new issues",
        "no findings",
        "no blocking findings",
        "no blocking issues",
        "looks good",
    )
    if state == "COMMENTED" and any(phrase in body for phrase in clean_review_phrases):
        return "approved"
    if state == "COMMENTED":
        return "commented"
    if state == "DISMISSED":
        return "skipped"
    return "pending"


def _reviewer_summary_evidence(
    payload: dict[str, Any],
    names: tuple[str, ...],
    label: str,
    head_sha: str = "",
) -> dict[str, str] | None:
    reviewers = payload.get("reviewers")
    if not isinstance(reviewers, dict):
        return None
    selected: dict[str, Any] | None = None
    for name in names:
        candidate = reviewers.get(name)
        if isinstance(candidate, dict):
            selected = candidate
            break
    if not selected:
        return None
    status = _safe_text(selected.get("status")) or "missing"
    reviewed_head = (
        _safe_text(selected.get("reviewed_head_sha"))
        or _safe_text(selected.get("commit_id"))
        or _safe_text(selected.get("head_sha"))
    ).lower()
    evidence_refs = (
        _safe_text(selected.get("evidence_ref")),
        _safe_text(selected.get("html_url")),
        _safe_text(selected.get("review_url")),
        _safe_text(selected.get("check_run_url")),
    )
    if status in {"missing", "pending", "pending-live-read"} and not reviewed_head and not any(evidence_refs):
        return None
    current_head = _safe_text(head_sha).lower()
    summary = _safe_text(selected.get("summary")) or f"{label} evidence read through broker PR state."
    if status in {"approved", "passed", "success"} and current_head:
        if not reviewed_head:
            status = "stale"
            summary = f"{label} broker summary did not include a reviewed head SHA."
        elif reviewed_head != current_head:
            status = "stale"
            summary = f"{label} broker summary does not match the current PR head."
    evidence = {
        "status": status,
        "summary": summary,
        "evidence_ref": _safe_text(selected.get("evidence_ref")) or _safe_text(selected.get("html_url")),
        "updated_at": _safe_text(selected.get("updated_at")),
        "reviewed_head_sha": reviewed_head,
    }
    for key in (
        "blocking_finding_count",
        "blocking_findings_count",
        "finding_count",
        "findings_count",
        "command_comment_url",
        "review_url",
        "check_run_url",
        "run_id",
    ):
        if key in selected:
            evidence[key] = _safe_text(selected.get(key))
    return evidence


def _mergeguez_evidence_from_reviews(payload: dict[str, Any], head_sha: str = "") -> dict[str, str] | None:
    summary = _reviewer_summary_evidence(
        payload,
        ("mergeguez_review", "mergeguez"),
        "Mergeguez review",
        head_sha,
    )
    if summary:
        summary.setdefault("kind", "mergeguez_review")
        return summary

    reviews = payload.get("reviews")
    review_items: list[dict[str, Any]] = []
    if isinstance(reviews, list):
        review_items = [item for item in reviews if isinstance(item, dict)]
    elif isinstance(reviews, dict):
        raw_items = reviews.get("pull_request_reviews", reviews.get("items", []))
        if isinstance(raw_items, list):
            review_items = [item for item in raw_items if isinstance(item, dict)]
    mergeguez_reviews = [
        review
        for review in review_items
        if _lower_contains_mergeguez(review.get("user_login"))
        or (
            isinstance(review.get("user"), dict)
            and (
                _lower_contains_mergeguez(review["user"].get("login"))
                or _lower_contains_mergeguez(review["user"].get("type"))
            )
        )
        or _lower_contains_mergeguez(review.get("body"))
        or _lower_contains_mergeguez(review.get("html_url"))
    ]
    if not mergeguez_reviews:
        return None
    latest = mergeguez_reviews[-1]
    status = _status_from_review(latest)
    review_commit = _safe_text(latest.get("commit_id")).lower()
    current_head = _safe_text(head_sha).lower()
    summary_text = "Mergeguez PR review evidence read from live PR state."
    if status == "approved" and current_head:
        if not review_commit:
            status = "stale"
            summary_text = "Mergeguez PR review did not include a reviewed head SHA."
        elif review_commit != current_head:
            status = "stale"
            summary_text = "Mergeguez PR review does not match the current PR head."
    return {
        "kind": "mergeguez_review",
        "status": status,
        "summary": summary_text,
        "evidence_ref": _safe_text(latest.get("html_url")),
        "review_url": _safe_text(latest.get("html_url")),
        "updated_at": _safe_text(latest.get("submitted_at")),
        "reviewed_head_sha": review_commit,
    }


def _mergeguez_evidence_from_checks(checks_payload: dict[str, Any], head_sha: str = "") -> dict[str, str] | None:
    raw_check_runs = checks_payload.get("check_runs")
    check_runs = raw_check_runs if isinstance(raw_check_runs, list) else []
    for run in check_runs:
        if not isinstance(run, dict):
            continue
        if (
            _lower_contains_mergeguez(run.get("name"))
            or _lower_contains_mergeguez(run.get("app_slug"))
            or _lower_contains_mergeguez(run.get("app"))
            or _lower_contains_mergeguez(run.get("html_url"))
        ):
            url = _safe_text(run.get("html_url"))
            return {
                "kind": "mergeguez_review",
                "status": _status_from_check_run(run),
                "summary": "Mergeguez check-run evidence read from live PR state.",
                "evidence_ref": url,
                "check_run_url": url,
                "updated_at": _safe_text(run.get("completed_at")) or _safe_text(run.get("started_at")),
                "reviewed_head_sha": _safe_text(head_sha).lower(),
            }

    combined_status = checks_payload.get("combined_status")
    statuses = combined_status.get("statuses") if isinstance(combined_status, dict) else []
    if not isinstance(statuses, list):
        return None
    for status in statuses:
        if not isinstance(status, dict):
            continue
        if _lower_contains_mergeguez(status.get("context")) or _lower_contains_mergeguez(status.get("target_url")):
            url = _safe_text(status.get("target_url"))
            return {
                "kind": "mergeguez_review",
                "status": _status_from_commit_status(status),
                "summary": "Mergeguez commit-status evidence read from live PR state.",
                "evidence_ref": url,
                "check_run_url": url,
                "updated_at": _safe_text(status.get("updated_at")),
                "reviewed_head_sha": _safe_text(head_sha).lower(),
            }
    return None


def _mergeguez_evidence(payload: dict[str, Any], checks_payload: dict[str, Any], head_sha: str = "") -> dict[str, str]:
    evidence = _mergeguez_evidence_from_reviews(payload, head_sha) or _mergeguez_evidence_from_checks(
        checks_payload,
        head_sha,
    )
    if evidence:
        evidence.setdefault("kind", "mergeguez_review")
        return evidence
    return {
        "kind": "mergeguez_review",
        "status": "missing",
        "summary": "No Mergeguez review, check-run, or status evidence found in live PR state.",
        "evidence_ref": _safe_text(payload.get("html_url")),
        "updated_at": "",
    }


def _run_broker(args: Namespace, pr_number: str) -> tuple[dict[str, Any] | None, str | None]:
    token_error = _project_token_broker_error(args)
    if token_error:
        return None, token_error
    broker = getattr(args, "broker_command", None) or "mergeguez"
    command = [broker, "pr-state", _broker_repo_alias(args), pr_number]
    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()
    if expected_head_sha:
        if not SHA_RE.fullmatch(expected_head_sha):
            return None, "broker pr-state needs a valid expected head SHA"
        command.extend(["--expected-sha", expected_head_sha])
    if getattr(args, "broker_with_project_token", False):
        command.append("--with-project-token")
    command.append("--json")
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker pr-state failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker pr-state failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker pr-state returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker pr-state JSON must be an object"
    return payload, None


def collect_github_pr_state(
    args: Namespace,
    pr_number: str | None,
    expected_head_sha: str | None,
    expected_base: str,
) -> dict[str, Any]:
    if not getattr(args, "live_check", False):
        return {
            "status": "not-read",
            "facts": {"live_pr_state": "not-read-yet"},
            "warnings": [],
            "blockers": [],
            "checks": [],
            "state": {},
            "review_evidence_overrides": {},
        }

    facts: dict[str, str] = {"live_pr_state": "requested"}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    if not pr_number:
        blockers.append("live PR state check needs a valid --pr")
    if not expected_head_sha:
        blockers.append("live PR state check needs a valid --expected-head-sha")
    if blockers:
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": [_check("live_pr_state", "blocked", "missing required live check inputs")],
            "state": {},
            "review_evidence_overrides": {},
        }

    payload, error = _run_broker(args, pr_number)
    if error:
        blockers.append(error)
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": [_check("live_pr_state", "blocked", error)],
            "state": {},
            "review_evidence_overrides": {},
        }

    number = str(payload.get("number"))
    base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
    author = _author_payload(payload)
    checks_payload = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
    base_ref = _safe_text(base.get("ref"))
    base_sha = _safe_text(base.get("sha")).lower()
    head_ref = _safe_text(head.get("ref"))
    head_sha = _safe_text(head.get("sha")).lower()
    payload_repository, payload_malformed = _repository_identity(payload.get("repo"))
    base_repository, base_malformed = _first_repository(base.get("repo"), base.get("repository"))
    head_repository, head_malformed = _first_repository(head.get("repo"), head.get("repository"))
    target_repository, target_malformed = _optional_repository(
        payload.get("target_repository"),
        fallback=payload_repository,
    )
    source_repository, source_malformed = _optional_repository(
        payload.get("source_repository"),
        fallback=head_repository,
    )
    expected_source_repository, expected_source_malformed = _repository_identity(
        getattr(args, "repo_slug", None)
    )
    explicit_target_repository, explicit_target_malformed = _explicit_target_repository(args)
    base_owner = _safe_text(base.get("owner")) or (
        base_repository.split("/", 1)[0] if base_repository else ""
    )
    head_owner = _safe_text(head.get("owner")) or (
        head_repository.split("/", 1)[0] if head_repository else ""
    )
    cross_repository = bool(
        target_repository
        and source_repository
        and not _repository_matches(target_repository, source_repository)
    )
    author_login = _safe_text(author.get("login"))
    author_type = _safe_text(author.get("type"))
    mergeguez_evidence = _mergeguez_evidence(payload, checks_payload, head_sha)
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    checks_ready = _checks_ready(checks_payload)
    mergeable = payload.get("mergeable")
    mergeable_state = _safe_text(payload.get("mergeable_state"))

    facts.update(
        {
            "live_pr_state": "read",
            "live_pr_url": _safe_text(payload.get("html_url")),
            "live_pr_number": number,
            "live_pr_merged": str(payload.get("merged")).lower(),
            "live_pr_merged_at": _safe_text(payload.get("merged_at")),
            "live_pr_merge_commit_sha": _safe_text(payload.get("merge_commit_sha")).lower(),
            "live_pr_merged_by_login": _safe_text(
                payload.get("merged_by", {}).get("login")
                if isinstance(payload.get("merged_by"), dict)
                else ""
            ),
            "live_pr_base_branch": base_ref,
            "live_pr_base_sha": base_sha,
            "live_pr_base_owner": base_owner or "unknown",
            "live_pr_base_repository": base_repository or "unknown",
            "live_pr_head_branch": head_ref,
            "live_pr_head_sha": head_sha,
            "live_pr_head_owner": head_owner or "unknown",
            "live_pr_head_repository": head_repository or "unknown",
            "live_pr_target_repository": target_repository or "unknown",
            "live_pr_source_repository": source_repository or "unknown",
            "live_pr_cross_repository": str(cross_repository).lower(),
            "live_pr_author_login": author_login or "unknown",
            "live_pr_author_type": author_type or "unknown",
            "live_pr_mergeable": str(mergeable).lower(),
            "live_pr_mergeable_state": mergeable_state or "unknown",
            "live_pr_checks": "ready" if checks_ready else "blocked",
            "live_mergeguez_review_status": mergeguez_evidence["status"],
            "live_pr_token_mode": _safe_text(payload.get("token_permission_mode")),
        }
    )

    if number != pr_number:
        blockers.append(f"live PR number mismatch: expected {pr_number}, got {number}")
        checks.append(_check("live_pr_number", "blocked", number))
    else:
        checks.append(_check("live_pr_number", "passed", f"PR #{number}"))

    if payload.get("state") != "open":
        blockers.append(f"live PR is not open: {payload.get('state')}")
        checks.append(_check("live_pr_open", "blocked", _safe_text(payload.get("state"))))
    else:
        checks.append(_check("live_pr_open", "passed", "open"))

    if payload.get("draft") is True:
        blockers.append("live PR is draft")
        checks.append(_check("live_pr_draft", "blocked", "draft"))
    else:
        checks.append(_check("live_pr_draft", "passed", "not draft"))

    identity_blockers: list[str] = []
    for label, repository, malformed in (
        ("broker repository", payload_repository, payload_malformed),
        ("target repository", target_repository, target_malformed),
        ("source repository", source_repository, source_malformed),
        ("base repository", base_repository, base_malformed),
        ("head repository", head_repository, head_malformed),
    ):
        if malformed:
            identity_blockers.append(f"live PR {label} identity is malformed")
        elif not repository:
            identity_blockers.append(f"live PR {label} is missing or not canonical owner/name")
    if expected_source_malformed:
        identity_blockers.append("live PR expected source repository identity is malformed")
    if explicit_target_malformed:
        identity_blockers.append("live PR expected target repository identity is malformed")
    if target_repository and base_repository and not _repository_matches(target_repository, base_repository):
        identity_blockers.append(
            f"live PR target/base repository mismatch: target {target_repository}, base {base_repository}"
        )
    if source_repository and head_repository and not _repository_matches(source_repository, head_repository):
        identity_blockers.append(
            f"live PR source/head repository mismatch: source {source_repository}, head {head_repository}"
        )
    if payload_repository and target_repository and not _repository_matches(payload_repository, target_repository):
        identity_blockers.append(
            f"live PR broker/target repository mismatch: repo {payload_repository}, target {target_repository}"
        )
    if expected_source_repository and source_repository and not _repository_matches(
        expected_source_repository,
        source_repository,
    ):
        identity_blockers.append(
            f"live PR source repository mismatch: expected {expected_source_repository}, got {source_repository}"
        )
    if explicit_target_repository and target_repository and not _repository_matches(
        explicit_target_repository,
        target_repository,
    ):
        identity_blockers.append(
            f"live PR target repository mismatch: expected {explicit_target_repository}, got {target_repository}"
        )
    declared_cross_repository = payload.get("cross_repository")
    if isinstance(declared_cross_repository, bool) and declared_cross_repository != cross_repository:
        identity_blockers.append(
            "live PR cross-repository marker does not match source/target repository identities"
        )
    if base_owner and base_repository and base_owner.lower() != base_repository.split("/", 1)[0].lower():
        identity_blockers.append(
            f"live PR base owner mismatch: owner {base_owner}, repository {base_repository}"
        )
    if head_owner and head_repository and head_owner.lower() != head_repository.split("/", 1)[0].lower():
        identity_blockers.append(
            f"live PR head owner mismatch: owner {head_owner}, repository {head_repository}"
        )
    if cross_repository and getattr(args, "broker_with_project_token", False):
        identity_blockers.append("cross-repository PR readback cannot use the project-scoped token lane")
    if identity_blockers:
        blockers.extend(identity_blockers)
        checks.append(_check("live_pr_repository_identity", "blocked", "; ".join(identity_blockers)))
    else:
        checks.append(
            _check(
                "live_pr_repository_identity",
                "passed",
                f"{source_repository} -> {target_repository}",
            )
        )

    if base_ref != expected_base:
        blockers.append(f"live PR base mismatch: expected {expected_base}, got {base_ref or 'unknown'}")
        checks.append(_check("live_pr_base_branch", "blocked", base_ref or "unknown"))
    else:
        checks.append(_check("live_pr_base_branch", "passed", base_ref))

    if expected_head_branch and head_ref != expected_head_branch:
        blockers.append(f"live PR head branch mismatch: expected {expected_head_branch}, got {head_ref or 'unknown'}")
        checks.append(_check("live_pr_head_branch", "blocked", head_ref or "unknown"))
    elif expected_head_branch:
        checks.append(_check("live_pr_head_branch", "passed", head_ref))
    else:
        warnings.append("no --expected-head-branch supplied for live PR state check")
        checks.append(_check("live_pr_head_branch", "warning", head_ref or "not supplied"))

    if head_sha != expected_head_sha:
        blockers.append(f"live PR head SHA mismatch: expected {expected_head_sha}, got {head_sha or 'unknown'}")
        checks.append(_check("live_pr_head_sha", "blocked", head_sha or "unknown"))
    else:
        checks.append(_check("live_pr_head_sha", "passed", head_sha))

    if mergeable is not True:
        blockers.append(f"live PR mergeability is not confirmed: {mergeable_state or mergeable}")
        checks.append(_check("live_pr_mergeability", "blocked", mergeable_state or str(mergeable)))
    else:
        checks.append(_check("live_pr_mergeability", "passed", mergeable_state or "mergeable"))

    if not checks_ready:
        blockers.append("live PR checks are not ready")
        checks.append(_check("live_pr_checks", "blocked", json.dumps(checks_payload.get("errors", []))[:300]))
    else:
        checks.append(_check("live_pr_checks", "passed", "ready"))

    if payload.get("read_only") is not True:
        blockers.append("live PR broker payload did not attest read-only execution")
        checks.append(_check("live_pr_read_only", "blocked", _safe_text(payload.get("read_only")) or "missing"))
    else:
        checks.append(_check("live_pr_read_only", "passed", "broker pr-state made no writes"))
    return {
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "state": payload,
        "review_evidence_overrides": {
            **({"github_checks": "passed"} if checks_ready else {}),
            "mergeguez_review": mergeguez_evidence,
        },
    }
