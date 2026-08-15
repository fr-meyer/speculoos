"""Provider-free repair-scope and validation-gate contracts.

This module deliberately evaluates sanitized evidence only.  It never invokes a
provider, executes a worker, writes a repository, or authorizes publication.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath
from typing import Any, Mapping

RECEIPT_SCHEMA = "speculoos.repair-validation/v1"
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
ACTIVE_FINDING_STATUSES = {
    "changes_requested",
    "open",
    "selected",
    "still-failing",
    "unresolved",
}
ALLOWED_METADATA_STATUSES = {"implementation", "in_progress", "repair", "ready"}
REQUIRED_GATES = ("diff", "scope", "metadata", "compile", "tests")


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _as_mapping(value: object) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _as_list(value: object) -> list[Any] | None:
    return list(value) if isinstance(value, list) else None


def _sha(value: object) -> str:
    candidate = _text(value)
    return candidate.lower() if SHA_RE.fullmatch(candidate) else ""


def _safe_path(value: object, label: str, blockers: list[str]) -> str:
    text = _text(value).replace("\\", "/")
    if not text:
        blockers.append(f"{label} is missing")
        return ""
    if text.startswith("/") or re.match(r"^[A-Za-z]:/", text):
        blockers.append(f"{label} must be repository-relative")
        return ""
    path = PurePosixPath(text)
    if any(part in {"", ".", ".."} for part in path.parts):
        blockers.append(f"{label} contains an unsafe path component")
        return ""
    return str(path)


def _path_in_scope(path: str, allowed_paths: list[str]) -> bool:
    return any(path == allowed or path.startswith(f"{allowed.rstrip('/')}/") for allowed in allowed_paths)


def _unique_paths(values: object, label: str, blockers: list[str]) -> list[str]:
    raw = _as_list(values)
    if raw is None or not raw:
        blockers.append(f"{label} must contain at least one path")
        return []
    result: list[str] = []
    for index, value in enumerate(raw, start=1):
        path = _safe_path(value, f"{label}[{index}]", blockers)
        if path and path not in result:
            result.append(path)
        elif path:
            blockers.append(f"{label} contains duplicate path: {path}")
    return result


def _scope_digest(scope: Mapping[str, Any]) -> str:
    canonical = json.dumps(scope, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalize_findings(
    values: object,
    expected_head_sha: str,
    blockers: list[str],
) -> list[dict[str, Any]]:
    raw = _as_list(values)
    if raw is None or not raw:
        blockers.append("sanitized findings are absent; refusing repair scope")
        return []

    findings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, value in enumerate(raw, start=1):
        finding = _as_mapping(value)
        prefix = f"finding[{index}]"
        if finding is None:
            blockers.append(f"{prefix} is malformed")
            continue
        finding_id = _text(finding.get("id"))
        if not ID_RE.fullmatch(finding_id):
            blockers.append(f"{prefix} has a missing or unsafe id")
            continue
        if finding_id in seen:
            blockers.append(f"finding id is ambiguous: {finding_id}")
            continue
        seen.add(finding_id)

        status = _text(finding.get("status")).lower()
        if status not in ACTIVE_FINDING_STATUSES:
            blockers.append(f"finding {finding_id} is not actionable: {status or 'missing status'}")
        finding_head = _sha(finding.get("head_sha") or finding.get("review_head_sha"))
        if not finding_head:
            blockers.append(f"finding {finding_id} is missing an exact head SHA")
        elif finding_head != expected_head_sha:
            blockers.append(f"finding {finding_id} is stale for head {expected_head_sha}")
        path = _safe_path(finding.get("path") or finding.get("file"), f"finding {finding_id} path", blockers)
        findings.append({"id": finding_id, "status": status, "head_sha": finding_head, "path": path})
    return findings


def _normalize_acceptance(
    values: object,
    finding_ids: set[str],
    allowed_paths: list[str],
    blockers: list[str],
) -> dict[str, list[str]]:
    raw = _as_list(values)
    if raw is None or not raw:
        blockers.append("acceptance mapping is absent; every finding needs an explicit acceptance file")
        return {}
    mapped: dict[str, list[str]] = {}
    for index, value in enumerate(raw, start=1):
        item = _as_mapping(value)
        prefix = f"acceptance[{index}]"
        if item is None:
            blockers.append(f"{prefix} is malformed")
            continue
        finding_id = _text(item.get("finding_id") or item.get("finding"))
        if finding_id not in finding_ids:
            blockers.append(f"{prefix} references an unknown finding: {finding_id or 'missing'}")
            continue
        if finding_id in mapped:
            blockers.append(f"acceptance mapping is ambiguous for finding {finding_id}")
            continue
        files = item.get("files")
        if files is None:
            files = [item.get("path") or item.get("file")]
        normalized = _unique_paths(files, f"acceptance {finding_id} files", blockers)
        if not normalized:
            continue
        for path in normalized:
            if not _path_in_scope(path, allowed_paths):
                blockers.append(f"acceptance file is outside allowed scope: {path}")
        mapped[finding_id] = normalized
    missing = sorted(finding_ids - set(mapped))
    if missing:
        blockers.append(f"findings without acceptance mapping: {', '.join(missing)}")
    return mapped


def collect_repair_scope(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize sanitized findings into a bounded, digestible repair scope."""

    blockers: list[str] = []
    repository = _text(payload.get("repository"))
    repository_parts = repository.split("/")
    if not REPO_RE.fullmatch(repository) or any(part in {".", ".."} for part in repository_parts):
        blockers.append("repository must be a canonical owner/repository slug")
    pull_request = payload.get("pull_request")
    if isinstance(pull_request, bool) or not isinstance(pull_request, int) or pull_request <= 0:
        blockers.append("pull_request must be a positive integer")
    expected_head_sha = _sha(payload.get("head_sha"))
    if not expected_head_sha:
        blockers.append("head_sha must be an exact 40- or 64-character SHA")

    allowed_paths = _unique_paths(payload.get("allowed_paths"), "allowed_paths", blockers)
    changed_files = _unique_paths(payload.get("changed_files"), "changed_files", blockers)
    findings = _normalize_findings(payload.get("findings"), expected_head_sha, blockers) if expected_head_sha else []
    finding_ids = {finding["id"] for finding in findings}
    acceptance = _normalize_acceptance(payload.get("acceptance"), finding_ids, allowed_paths, blockers)

    for finding in findings:
        if finding["path"] and not _path_in_scope(finding["path"], allowed_paths):
            blockers.append(f"finding {finding['id']} is outside allowed scope: {finding['path']}")
    outside_diff = [path for path in changed_files if not _path_in_scope(path, allowed_paths)]
    blockers.extend(f"changed file is outside allowed scope: {path}" for path in outside_diff)

    metadata = _as_mapping(payload.get("metadata"))
    if metadata is None:
        blockers.append("task metadata is absent or malformed")
        metadata_summary: dict[str, str] = {}
    else:
        task_id = _text(metadata.get("task_id") or metadata.get("id"))
        status = _text(metadata.get("status")).lower()
        if not ID_RE.fullmatch(task_id):
            blockers.append("task metadata has a missing or unsafe task_id")
        if status not in ALLOWED_METADATA_STATUSES:
            blockers.append(f"task metadata status is not repairable: {status or 'missing'}")
        metadata_head = _sha(metadata.get("head_sha"))
        if metadata_head and metadata_head != expected_head_sha:
            blockers.append("task metadata head SHA is stale")
        metadata_summary = {"task_id": task_id, "status": status}
        if metadata_head:
            metadata_summary["head_sha"] = metadata_head

    scope = {
        "schema": RECEIPT_SCHEMA,
        "repository": repository,
        "pull_request": pull_request,
        "head_sha": expected_head_sha,
        "base_branch": _text(payload.get("base_branch")) or "dev",
        "allowed_paths": sorted(allowed_paths),
        "changed_files": sorted(changed_files),
        "findings": sorted(findings, key=lambda item: item["id"]),
        "acceptance": {key: sorted(value) for key, value in sorted(acceptance.items())},
        "metadata": metadata_summary,
    }
    return {
        **scope,
        "scope_digest": _scope_digest(scope),
        "status": "scoped" if not blockers else "blocked",
        "blockers": sorted(set(blockers)),
    }


def _gate_blockers(
    gate_name: str,
    gate: object,
    expected_head_sha: str,
    scope_digest: str,
    metadata: Mapping[str, Any],
) -> list[str]:
    blockers: list[str] = []
    record = _as_mapping(gate)
    if record is None:
        return [f"{gate_name} gate evidence is absent or malformed"]
    if _text(record.get("status")).lower() != "passed":
        blockers.append(f"{gate_name} gate did not pass")
    gate_head = _sha(record.get("head_sha"))
    if gate_head != expected_head_sha:
        blockers.append(f"{gate_name} gate evidence is stale or missing its exact head SHA")
    if gate_name == "scope" and _text(record.get("scope_digest")) != scope_digest:
        blockers.append("scope gate evidence does not match the repair-scope digest")
    if gate_name == "metadata" and _text(record.get("task_id")) != _text(metadata.get("task_id")):
        blockers.append("metadata gate evidence does not match the task metadata")
    if gate_name in {"compile", "tests"} and record.get("exit_code") not in (None, 0):
        blockers.append(f"{gate_name} gate reported a non-zero exit code")
    return blockers


def collect_repair_validation(
    scope: Mapping[str, Any],
    gates: Mapping[str, Any],
    manual_gate: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate local gate receipts and expose the publication manual gate.

    A successful local validation never authorizes publication by itself.  The
    manual gate must repeat the repository, exact head, and scope digest before
    the receipt can say that publication is eligible.
    """

    blockers = list(scope.get("blockers", []))
    expected_head_sha = _sha(scope.get("head_sha"))
    scope_digest = _text(scope.get("scope_digest"))
    metadata = _as_mapping(scope.get("metadata")) or {}
    if _text(scope.get("status")) != "scoped":
        blockers.append("repair scope is not valid")
    if not expected_head_sha or not scope_digest:
        blockers.append("repair scope is missing exact-head or scope-digest evidence")
    if not isinstance(gates, Mapping):
        blockers.append("validation gates are absent or malformed")
        gates = {}

    gate_report: dict[str, dict[str, Any]] = {}
    for gate_name in REQUIRED_GATES:
        gate = gates.get(gate_name)
        gate_blockers = _gate_blockers(gate_name, gate, expected_head_sha, scope_digest, metadata)
        gate_report[gate_name] = {
            "status": "passed" if not gate_blockers else "blocked",
            "blockers": gate_blockers,
        }
        blockers.extend(gate_blockers)

    local_blockers = list(blockers)
    approval = _as_mapping(manual_gate)
    if approval is None or approval.get("approved") is not True:
        blockers.append("manual publication approval is required before any publish/re-review action")
        manual_report = {"status": "required", "approved": False, "publication_allowed": False}
    else:
        for key, expected in (
            ("repository", scope.get("repository")),
            ("head_sha", expected_head_sha),
            ("scope_digest", scope_digest),
        ):
            actual = _text(approval.get(key)).lower() if key != "repository" else _text(approval.get(key))
            expected_text = _text(expected).lower() if key != "repository" else _text(expected)
            if actual != expected_text:
                blockers.append(f"manual approval {key} does not match the validated scope")
        manual_report = {
            "status": "approved" if not blockers else "rejected",
            "approved": not blockers,
            "publication_allowed": not blockers,
        }

    local_status = "blocked" if local_blockers else "passed"
    if not blockers:
        status = "ready_for_publication"
    elif local_status == "blocked" or manual_report["status"] == "rejected":
        status = "blocked"
    else:
        status = "manual_gate_required"
    return {
        "schema": RECEIPT_SCHEMA,
        "status": status,
        "repository": scope.get("repository"),
        "pull_request": scope.get("pull_request"),
        "head_sha": expected_head_sha,
        "scope_digest": scope_digest,
        "gates": gate_report,
        "manual_gate": manual_report,
        "blockers": sorted(set(blockers)),
        "publication": {"allowed": status == "ready_for_publication", "merge": False, "review_request": False},
    }
