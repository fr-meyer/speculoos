"""Provider-free Mergeguez exact-head readback contract.

The adapter accepts a broker-shaped PR-state payload and returns a small,
allow-listed report.  It does not invoke a provider, call GitHub, or authorize
publication.  Missing, stale, ambiguous, count-only, or cross-repository
 evidence is blocked rather than inferred.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

READBACK_SCHEMA = "speculoos.mergeguez-readback/v1"
_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_PATH_RE = re.compile(r"^[^/\\][^\\]*$")
_ALLOWED_FINDING_STATUSES = {"open", "changes_requested", "unresolved", "blocking"}
_ALLOWED_SEVERITIES = {"blocker", "critical", "high", "medium", "low", "info"}
_ALLOWED_CHECK_CONCLUSIONS = {"success", "skipped", "neutral"}
_ALLOWED_FINDING_KEYS = {
    "id",
    "category",
    "severity",
    "status",
    "path",
    "line",
    "head_sha",
    "review_head_sha",
    "summary",
}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _mapping(value: object) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _sha(value: object) -> str:
    candidate = _text(value)
    return candidate.lower() if _SHA_RE.fullmatch(candidate) else ""


def _repo(value: object) -> str:
    candidate = _text(value)
    if not _REPO_RE.fullmatch(candidate):
        return ""
    owner, repository = candidate.split("/", 1)
    return candidate if owner not in {".", ".."} and repository not in {".", ".."} else ""


def _branch(value: object) -> str:
    candidate = _text(value)
    if not _BRANCH_RE.fullmatch(candidate):
        return ""
    return candidate if all(part not in {"", ".", ".."} for part in candidate.split("/")) else ""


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


def _positive_int(value: object) -> int | None:
    try:
        number = int(str(value).removeprefix("#"))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _ref(payload: object, key: str) -> Mapping[str, Any]:
    value = _mapping(payload)
    return value if value is not None else {}


def _safe_relative_path(value: object) -> str:
    candidate = _text(value).replace("\\", "/")
    if not candidate or candidate.startswith("/") or "://" in candidate:
        return ""
    parts = candidate.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return ""
    return candidate if _PATH_RE.fullmatch(candidate) else ""


def _findings(payload: Mapping[str, Any], expected_head: str, blockers: list[str]) -> list[dict[str, Any]]:
    raw = payload.get("sanitized_findings", payload.get("structured_findings", payload.get("findings")))
    if raw is None:
        if any(key in payload for key in ("findings_count", "blocking_findings_count", "total_findings")):
            blockers.append("findings evidence is count-only; structured sanitized findings are required")
        else:
            blockers.append("sanitized structured findings are missing")
        return []
    if isinstance(raw, Mapping):
        blockers.append("sanitized findings are ambiguous; expected a list, not a summary object")
        return []
    if not isinstance(raw, list) or not raw:
        blockers.append("sanitized structured findings must be a non-empty list")
        return []

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, value in enumerate(raw, start=1):
        item = _mapping(value)
        label = f"finding[{index}]"
        if item is None:
            blockers.append(f"{label} is malformed")
            continue
        finding_id = _text(item.get("id"))
        if not _ID_RE.fullmatch(finding_id):
            blockers.append(f"{label} has a missing or unsafe id")
            continue
        if finding_id in seen:
            blockers.append(f"finding id is ambiguous: {finding_id}")
            continue
        seen.add(finding_id)
        status = _text(item.get("status")).lower()
        if status not in _ALLOWED_FINDING_STATUSES:
            blockers.append(f"finding {finding_id} has a non-actionable status")
        severity = _text(item.get("severity")).lower()
        if severity not in _ALLOWED_SEVERITIES:
            blockers.append(f"finding {finding_id} has an invalid severity")
        category = _text(item.get("category"))
        if not category or len(category) > 80:
            blockers.append(f"finding {finding_id} has a missing or oversized category")
        finding_head = _sha(item.get("head_sha") or item.get("review_head_sha"))
        if not finding_head:
            blockers.append(f"finding {finding_id} is missing an exact head SHA")
        elif finding_head != expected_head:
            blockers.append(f"finding {finding_id} is stale for the expected head")
        path = _safe_relative_path(item.get("path") or item.get("file"))
        if not path:
            blockers.append(f"finding {finding_id} has an unsafe or missing repository-relative path")
        summary = _text(item.get("summary"))
        if len(summary) > 500 or any(ord(char) < 32 and char not in "\t" for char in summary):
            blockers.append(f"finding {finding_id} has an unsafe summary")
        normalized = {
            "id": finding_id,
            "category": category,
            "severity": severity,
            "status": status,
            "path": path,
            "head_sha": finding_head,
        }
        if isinstance(item.get("line"), int) and item["line"] > 0:
            normalized["line"] = item["line"]
        if summary:
            normalized["summary"] = summary
        result.append(normalized)
    return result


def _checks(payload: object, blockers: list[str]) -> dict[str, Any]:
    checks = _mapping(payload)
    if checks is None:
        blockers.append("checks evidence is missing")
        return {}
    if any(key in checks for key in ("count", "check_count")) and not any(
        key in checks for key in ("check_runs", "combined_status", "ready")
    ):
        blockers.append("checks evidence is count-only")
        return {}
    runs = checks.get("check_runs")
    if runs is not None and (not isinstance(runs, list) or any(not isinstance(run, Mapping) for run in runs)):
        blockers.append("check_runs evidence is malformed")
        return {}
    ready = checks.get("ready")
    if ready is not True:
        if ready is False:
            blockers.append("checks are not explicitly ready")
        elif not isinstance(runs, list) or not runs:
            blockers.append("checks are not explicitly ready")
        elif any(
            _text(run.get("status")).lower() != "completed"
            or _text(run.get("conclusion")).lower() not in _ALLOWED_CHECK_CONCLUSIONS
            for run in runs
        ):
            blockers.append("one or more checks are incomplete or failing")
        combined = _mapping(checks.get("combined_status"))
        if combined is not None and _text(combined.get("state")).lower() not in {"", "success"}:
            blockers.append("combined check status is not successful")
    return {"ready": ready is True or not blockers, "count": len(runs) if isinstance(runs, list) else 0}


def _reviews(payload: object, expected_head: str, blockers: list[str]) -> list[dict[str, Any]]:
    raw = payload
    if isinstance(raw, Mapping):
        if any(key in raw for key in ("count", "review_count", "total_count")) and not any(
            key in raw for key in ("pull_request_reviews", "items")
        ):
            blockers.append("reviews evidence is count-only")
            return []
        raw = raw.get("pull_request_reviews", raw.get("items", []))
    if isinstance(raw, Mapping):
        blockers.append("reviews evidence is ambiguous; expected a list")
        return []
    if not isinstance(raw, list) or not raw:
        blockers.append("reviews evidence is missing or empty")
        return []
    result: list[dict[str, Any]] = []
    for index, value in enumerate(raw, start=1):
        item = _mapping(value)
        if item is None:
            blockers.append(f"review[{index}] is malformed")
            continue
        review_head = _sha(item.get("reviewed_head_sha") or item.get("commit_id") or item.get("head_sha"))
        if not review_head:
            blockers.append(f"review[{index}] is missing an exact head SHA")
        elif review_head != expected_head:
            blockers.append(f"review[{index}] is stale for the expected head")
        status = _text(item.get("status") or item.get("state")).lower()
        if not status:
            blockers.append(f"review[{index}] is missing a status")
        result.append(
            {
                "status": status,
                "reviewed_head_sha": review_head,
                "author": _text(item.get("user_login") or _ref(item.get("user"), "login")),
                "url": _text(item.get("html_url") or item.get("review_url")),
            }
        )
    return result


def collect_mergeguez_readback(
    payload: Mapping[str, Any] | object,
    *,
    expected_repository: str,
    expected_pull_request: int,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str,
) -> dict[str, Any]:
    """Validate one broker-shaped PR-state payload without performing I/O."""

    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    report: dict[str, Any] = {
        "schema": READBACK_SCHEMA,
        "status": "blocked",
        "provider_invoked": False,
        "write_permitted": False,
        "blockers": blockers,
        "warnings": [],
        "checks": checks,
        "facts": {},
        "reviews": [],
        "findings": [],
    }
    data = _mapping(payload)
    expected_repo = _repo(expected_repository)
    expected_base_name = _branch(expected_base)
    expected_head_name = _branch(expected_head_branch)
    expected_sha = _sha(expected_head_sha)
    expected_pr = _positive_int(expected_pull_request)
    if data is None:
        blockers.append("broker PR-state payload must be an object")
        return report
    if (
        not expected_repo
        or not expected_sha
        or expected_pr is None
        or not expected_base_name
        or not expected_head_name
    ):
        blockers.append("exact repository, PR, base, branch, and head expectations are required")
        return report

    raw_base = data.get("base")
    raw_head = data.get("head")
    base = _mapping(raw_base) or {}
    head = _mapping(raw_head) or {}
    if "base" in data and not isinstance(raw_base, Mapping):
        blockers.append("base identity object is malformed")
    if "head" in data and not isinstance(raw_head, Mapping):
        blockers.append("head identity object is malformed")

    repo_values, invalid_repo = _identity_values(
        (
            ("repository" in data, data.get("repository")),
            ("repo" in data, data.get("repo")),
        ),
        _repo,
    )
    pr_values, invalid_pr = _identity_values(
        (
            ("pull_request" in data, data.get("pull_request")),
            ("number" in data, data.get("number")),
        ),
        _positive_int,
    )
    base_values, invalid_base = _identity_values(
        (
            ("ref" in base, base.get("ref")),
            ("base_branch" in data, data.get("base_branch")),
        ),
        _branch,
    )
    head_branch_values, invalid_head_branch = _identity_values(
        (
            ("ref" in head, head.get("ref")),
            ("head_branch" in data, data.get("head_branch")),
        ),
        _branch,
    )
    head_sha_values, invalid_head_sha = _identity_values(
        (
            ("sha" in head, head.get("sha")),
            ("head_sha" in data, data.get("head_sha")),
        ),
        _sha,
    )
    for label, values, invalid in (
        ("repository", repo_values, invalid_repo),
        ("pull_request", pr_values, invalid_pr),
        ("base", base_values, invalid_base),
        ("head_branch", head_branch_values, invalid_head_branch),
        ("head_sha", head_sha_values, invalid_head_sha),
    ):
        if invalid:
            blockers.append(f"{label} identity contains a malformed alias")
        if len(set(values)) > 1:
            blockers.append(f"{label} identity aliases conflict")

    actual_repo = str(repo_values[0]) if repo_values else ""
    number = pr_values[0] if pr_values else None
    actual_base = str(base_values[0]) if base_values else ""
    actual_head_branch = str(head_branch_values[0]) if head_branch_values else ""
    actual_head_sha = str(head_sha_values[0]) if head_sha_values else ""

    report["facts"] = {
        "repository": actual_repo,
        "pull_request": number,
        "base": actual_base,
        "head_branch": actual_head_branch,
        "head_sha": actual_head_sha,
        "state": _text(data.get("state")).lower(),
        "draft": data.get("draft"),
    }
    identity = [
        ("repository", actual_repo == expected_repo, f"expected {expected_repo}, got {actual_repo or 'missing'}"),
        ("pull_request", number == expected_pr, f"expected {expected_pr}, got {number or 'missing'}"),
        ("base", actual_base == expected_base_name, f"expected {expected_base_name}, got {actual_base or 'missing'}"),
        ("head_branch", actual_head_branch == expected_head_name, f"expected {expected_head_name}, got {actual_head_branch or 'missing'}"),
        ("head_sha", actual_head_sha == expected_sha, f"expected {expected_sha}, got {actual_head_sha or 'missing'}"),
    ]
    for name, passed, detail in identity:
        checks.append(_check(f"identity:{name}", "passed" if passed else "blocked", detail))
        if not passed:
            blockers.append(f"{name} mismatch: {detail}")
    for label, ref in (("base", base), ("head", head)):
        ref_repositories, invalid_ref_repository = _identity_values(
            (
                ("repo" in ref, ref.get("repo")),
                ("repository" in ref, ref.get("repository")),
            ),
            _repo,
        )
        if invalid_ref_repository:
            blockers.append(f"{label} repository identity contains a malformed alias")
        if len(set(ref_repositories)) > 1:
            blockers.append(f"{label} repository identity aliases conflict")
        mismatched_ref_repositories = [
            str(repository) for repository in ref_repositories if repository != expected_repo
        ]
        if not ref_repositories or mismatched_ref_repositories:
            observed = ",".join(mismatched_ref_repositories) or "missing"
            blockers.append(
                f"{label} repository mismatch: expected {expected_repo}, got {observed}"
            )
    if _text(data.get("state")).lower() != "open":
        blockers.append("PR is not open")
    if data.get("draft") is not False:
        blockers.append("PR draft state is not explicitly false")
    if "initial_head_sha" in data:
        initial_head_sha = _sha(data.get("initial_head_sha"))
        if not initial_head_sha:
            blockers.append("initial head SHA is malformed")
        elif initial_head_sha != actual_head_sha:
            blockers.append("head drift detected between readback observations")
    checks.append(_check("open_non_draft", "passed" if _text(data.get("state")).lower() == "open" and data.get("draft") is False else "blocked"))

    report["checks_evidence"] = _checks(data.get("checks"), blockers)
    checks.append(_check("checks", "blocked" if any("checks" in item for item in blockers) else "passed"))
    review_payload = data.get("reviews")
    report["reviews"] = _reviews(review_payload, expected_sha, blockers)
    checks.append(_check("reviews", "blocked" if any("review" in item for item in blockers) else "passed"))
    report["findings"] = _findings(data, expected_sha, blockers)
    checks.append(_check("sanitized_findings", "blocked" if any("finding" in item for item in blockers) else "passed"))
    report["status"] = "ok" if not blockers else "blocked"
    return report
