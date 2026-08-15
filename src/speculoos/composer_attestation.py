"""Provider-free Composer 2.5 attestation and constrained worker boundary."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

SCHEMA = "speculoos.composer-worker/v1"
REQUIRED_SELECTOR = "composer-2.5"
REQUIRED_PROFILE = "composer-2.5"
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
FINDING_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
SECRET_RE = re.compile(r"(?:BEGIN .*PRIVATE KEY|(?:api[_-]?key|token|password|secret)\s*[:=]|gh[pousr]_[A-Za-z0-9_]{8,})", re.I)
SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9_.-][A-Za-z0-9_./-]{0,240}$")
FORBIDDEN_CAPABILITIES = {"commit", "push", "merge", "delete_branch", "request_review", "scope_expand"}
REQUIRED_CAPABILITIES = {"read", "edit"}
KNOWN_CAPABILITIES = REQUIRED_CAPABILITIES | FORBIDDEN_CAPABILITIES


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
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _paths(value: object) -> tuple[list[str], bool]:
    if not isinstance(value, list):
        return [], value is not None
    result: list[str] = []
    invalid = False
    for item in value:
        path = _text(item).replace("\\", "/")
        if SAFE_PATH_RE.fullmatch(path) and not path.startswith(("/", "../")) and ".." not in path.split("/"):
            result.append(path)
        else:
            invalid = True
    return sorted(set(result)), invalid


def _capabilities(value: object, *, prefix: str) -> tuple[set[str], list[str]]:
    blockers: list[str] = []
    if not isinstance(value, list):
        return set(), [f"{prefix}_capabilities_malformed"]
    capabilities: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            blockers.append(f"{prefix}_capabilities_malformed")
            continue
        capability = item.strip().lower()
        if capability not in KNOWN_CAPABILITIES:
            blockers.append(f"{prefix}_capability_unknown")
            continue
        capabilities.add(capability)
    if not REQUIRED_CAPABILITIES.issubset(capabilities):
        blockers.append(f"{prefix}_required_capabilities_missing")
    return capabilities, blockers


def _scope_finding_ids(value: object, *, head_sha: str) -> tuple[set[str], list[str]]:
    if not isinstance(value, list) or not value:
        return set(), ["worker_scope_findings_missing"]
    blockers: list[str] = []
    finding_ids: set[str] = set()
    for finding in value:
        if not isinstance(finding, Mapping):
            blockers.append("worker_scope_findings_malformed")
            continue
        finding_id = _text(finding.get("id"))
        if not FINDING_ID_RE.fullmatch(finding_id):
            blockers.append("worker_scope_findings_malformed")
            continue
        if finding_id in finding_ids:
            blockers.append("worker_scope_finding_ids_ambiguous")
            continue
        finding_ids.add(finding_id)
        if _sha(finding.get("head_sha")) != head_sha:
            blockers.append("worker_scope_finding_head_mismatch")
    return finding_ids, blockers


def _digest(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_attestation(attestation: Mapping[str, Any], *, head_sha: str, scope_digest: str) -> dict[str, Any]:
    """Validate exact runtime/model evidence without exposing raw runtime data."""

    blockers: list[str] = []
    record = _mapping(attestation)
    if not record:
        blockers.append("attestation_missing")
    if record.get("attested") is not True:
        blockers.append("attestation_not_confirmed")
    if _text(record.get("selector")) != REQUIRED_SELECTOR:
        blockers.append("selector_mismatch")
    if _text(record.get("profile")) != REQUIRED_PROFILE:
        blockers.append("profile_mismatch")
    if _text(record.get("model")) != REQUIRED_SELECTOR:
        blockers.append("model_mismatch")
    if _sha(record.get("head_sha")) != _sha(head_sha):
        blockers.append("attestation_head_stale_or_missing")
    if _text(record.get("scope_digest")) != _text(scope_digest):
        blockers.append("attestation_scope_mismatch")
    if not _text(record.get("runtime_id")):
        blockers.append("runtime_identity_missing")
    capabilities, capability_blockers = _capabilities(record.get("capabilities"), prefix="attestation")
    blockers.extend(capability_blockers)
    forbidden = sorted(capabilities & FORBIDDEN_CAPABILITIES)
    if forbidden:
        blockers.append(f"forbidden_capabilities:{','.join(forbidden)}")
    return {
        "schema": SCHEMA,
        "status": "attested" if not blockers else "blocked",
        "selector": REQUIRED_SELECTOR if not blockers else _text(record.get("selector")),
        "profile": REQUIRED_PROFILE if not blockers else _text(record.get("profile")),
        "head_sha": _sha(head_sha),
        "scope_digest": _text(scope_digest),
        "blockers": sorted(set(blockers)),
        "capabilities": {"read": True, "edit": True, "commit": False, "push": False, "merge": False, "delete_branch": False, "scope_expand": False},
    }


def build_worker_envelope(
    *,
    scope: Mapping[str, Any],
    finding_ids: list[str],
    prompt: str,
    attestation: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a bounded worker input or a fail-closed refusal."""

    head_sha = _sha(scope.get("head_sha"))
    repository = _repository_slug(scope.get("repository"))
    pull_request = _positive_int(scope.get("pull_request"))
    scope_digest = _text(scope.get("scope_digest"))
    evidence = validate_attestation(attestation, head_sha=head_sha, scope_digest=scope_digest)
    blockers = list(evidence["blockers"])
    if not repository:
        blockers.append("repair_scope_repository_missing_or_invalid")
    if pull_request is None:
        blockers.append("repair_scope_pull_request_missing_or_invalid")
    if _text(scope.get("status")) != "scoped":
        blockers.append("repair_scope_not_scoped")
    if not isinstance(scope.get("blockers"), list) or scope.get("blockers"):
        blockers.append("repair_scope_blockers_present_or_malformed")
    text = _text(prompt)
    if not text or len(text) > 4000:
        blockers.append("prompt_missing_or_too_large")
    if SECRET_RE.search(text):
        blockers.append("prompt_contains_secret_like_material")
    allowed_paths, invalid_allowed_paths = _paths(scope.get("allowed_paths"))
    if invalid_allowed_paths:
        blockers.append("allowed_scope_contains_invalid_path")
    if not allowed_paths:
        blockers.append("allowed_scope_missing")
    requested_ids: list[str] = []
    if not isinstance(finding_ids, list):
        blockers.append("finding_ids_malformed")
    else:
        for item in finding_ids:
            finding_id = _text(item)
            if not FINDING_ID_RE.fullmatch(finding_id):
                blockers.append("finding_ids_malformed")
            else:
                requested_ids.append(finding_id)
    if not requested_ids:
        blockers.append("finding_ids_missing")
    if len(requested_ids) != len(set(requested_ids)):
        blockers.append("finding_ids_duplicate")
    scope_finding_ids, scope_finding_blockers = _scope_finding_ids(
        scope.get("findings"), head_sha=head_sha
    )
    blockers.extend(scope_finding_blockers)
    if set(requested_ids) != scope_finding_ids:
        blockers.append("finding_ids_do_not_match_repair_scope")
    ids = sorted(set(requested_ids))
    payload = {
        "schema": SCHEMA,
        "status": "ready" if not blockers else "blocked",
        "selector": REQUIRED_SELECTOR,
        "repository": repository,
        "pull_request": pull_request,
        "profile": REQUIRED_PROFILE,
        "head_sha": head_sha,
        "scope_digest": scope_digest,
        "finding_ids": ids,
        "allowed_paths": allowed_paths,
        "prompt": text if not blockers else "",
        "capabilities": {"read": True, "edit": True, "commit": False, "push": False, "merge": False, "delete_branch": False, "scope_expand": False},
        "blockers": sorted(set(blockers)),
    }
    payload["envelope_digest"] = _digest({key: value for key, value in payload.items() if key not in {"status", "blockers", "envelope_digest"}})
    return payload


def validate_worker_receipt(
    receipt: Mapping[str, Any],
    *,
    envelope: Mapping[str, Any],
) -> dict[str, Any]:
    """Admit only a sanitized receipt bound to the exact worker envelope."""

    blockers: list[str] = []
    record = _mapping(receipt)
    repository = _repository_slug(envelope.get("repository"))
    pull_request = _positive_int(envelope.get("pull_request"))
    if not repository:
        blockers.append("worker_envelope_repository_invalid")
    if pull_request is None:
        blockers.append("worker_envelope_pull_request_invalid")
    if _text(envelope.get("status")) != "ready":
        blockers.append("worker_envelope_not_ready")
    receipt_status = _text(record.get("status"))
    if receipt_status == "failed":
        blockers.append("worker_receipt_reported_failure")
    elif receipt_status != "succeeded":
        blockers.append("worker_receipt_status_invalid")
    for key in ("head_sha", "scope_digest", "envelope_digest"):
        if _text(record.get(key)) != _text(envelope.get(key)):
            blockers.append(f"worker_receipt_{key}_mismatch")
    if "repository" in record and _repository_slug(record.get("repository")) != repository:
        blockers.append("worker_receipt_repository_mismatch")
    if "pull_request" in record and _positive_int(record.get("pull_request")) != pull_request:
        blockers.append("worker_receipt_pull_request_mismatch")
    changed, invalid_changed_paths = _paths(record.get("changed_files"))
    allowed, invalid_allowed_paths = _paths(envelope.get("allowed_paths"))
    if receipt_status == "succeeded" and not changed:
        blockers.append("worker_receipt_changed_files_missing")
    if invalid_changed_paths:
        blockers.append("worker_receipt_contains_invalid_path")
    if invalid_allowed_paths:
        blockers.append("worker_envelope_contains_invalid_path")
    outside = [path for path in changed if not any(path == root or path.startswith(f"{root.rstrip('/')}/") for root in allowed)]
    if outside:
        blockers.append("worker_receipt_scope_expanded")
    capabilities, capability_blockers = _capabilities(record.get("capabilities"), prefix="worker_receipt")
    blockers.extend(capability_blockers)
    forbidden = sorted(capabilities & FORBIDDEN_CAPABILITIES)
    if forbidden:
        blockers.append(f"worker_receipt_forbidden_capability:{','.join(forbidden)}")
    return {
        "schema": SCHEMA,
        "status": "accepted" if not blockers else "blocked",
        "repository": repository,
        "pull_request": pull_request,
        "head_sha": _sha(envelope.get("head_sha")),
        "scope_digest": _text(envelope.get("scope_digest")),
        "changed_files": changed,
        "blockers": sorted(set(blockers)),
        "publication_allowed": False,
    }
