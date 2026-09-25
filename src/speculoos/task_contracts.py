"""Versioned task-contract claims and deterministic normalization.

Schema 0.2 extends the existing Ritournelle task contract with dependency and
parallel-execution claims. Schema-0.1 contracts remain readable: callers can
normalize them and receive an explicit migration marker instead of silently
inventing claims.
"""

from __future__ import annotations

import posixpath
import unicodedata
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .task_metadata import TASK_ID_RE, canonical_payload_sha256

TASK_CONTRACT_INTERFACE_VERSION = "4"
TASK_CONTRACT_SCHEMA_VERSION = "0.2"
PARALLEL_CLAIM_FIELDS = (
    "dependencies",
    "read_paths",
    "exclusive_write_paths",
    "generated_namespaces",
    "resource_claims",
    "integration_class",
)
_V2_CLAIM_MARKERS = tuple(field for field in PARALLEL_CLAIM_FIELDS if field != "dependencies")
SUPPORTED_SCHEMA_VERSIONS = {"0.1", TASK_CONTRACT_SCHEMA_VERSION}
INTEGRATION_CLASSES = {"feature_to_dev", "parallel_frontier", "serial_train", "manual_gate"}
RESOURCE_CLAIM_MODES = {"exclusive", "shared"}


@dataclass(frozen=True)
class ContractNormalization:
    """Normalized contract plus an explicit legacy/migration state."""

    payload: dict[str, Any]
    legacy: bool
    migration_required: bool
    normalized_sha256: str


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _canonical_repo_path(value: object) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise ValueError("task contract repo path must be a canonical string")
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or any(unicodedata.category(char).startswith("C") for char in value)
    ):
        raise ValueError("task contract repo path contains unsafe characters")
    normalized = posixpath.normpath(value)
    if normalized != value or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("task contract repo path must use canonical repo-relative syntax")
    return normalized


def _safe_repo_path(value: object) -> bool:
    try:
        _canonical_repo_path(value)
    except ValueError:
        return False
    return True


def _safe_namespace(value: object) -> bool:
    text = _text(value)
    if not text or text.startswith("/") or "\\" in text:
        return False
    parts = text.split("/")
    return all(
        part not in {"", ".", ".."}
        and (TASK_ID_RE.fullmatch(part) or (part.startswith(".") and TASK_ID_RE.fullmatch(part[1:])))
        for part in parts
    )


def _normalized_paths(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted({_canonical_repo_path(item) for item in value})


def _normalized_dependencies(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    normalized: set[tuple[str, str]] = set()
    for item in value:
        if isinstance(item, dict):
            task_id = _text(item.get("task_id"))
            episode_id = _text(item.get("episode_id"))
        elif isinstance(item, str):
            task_id = item.strip()
            episode_id = item.strip()
        else:
            continue
        if task_id or episode_id:
            normalized.add((episode_id, task_id))
    return [{"episode_id": episode_id, "task_id": task_id} for episode_id, task_id in sorted(normalized)]


def _normalized_resources(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    normalized: set[tuple[str, str]] = set()
    for item in value:
        if isinstance(item, str):
            name, mode = item.strip(), "exclusive"
        elif isinstance(item, dict):
            name, mode = _text(item.get("name")), _text(item.get("mode")) or "exclusive"
        else:
            continue
        if name:
            normalized.add((name, mode))
    return [{"name": name, "mode": mode} for name, mode in sorted(normalized)]


def normalize_task_contract(payload: dict[str, Any]) -> ContractNormalization:
    """Normalize v0.2 claims without mutating the caller's payload.

    Legacy contracts receive empty claims and ``feature_to_dev`` as the safe
    historical integration default, but ``migration_required`` stays true so a
    ready/executable gate can require an explicit v0.2 declaration later.
    """

    normalized = deepcopy(payload)
    legacy = not any(field in payload for field in _V2_CLAIM_MARKERS)
    scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    normalized["schema_version"] = TASK_CONTRACT_SCHEMA_VERSION
    normalized["dependencies"] = _normalized_dependencies(payload.get("dependencies", []))
    normalized["read_paths"] = _normalized_paths(payload.get("read_paths", []))
    normalized["exclusive_write_paths"] = _normalized_paths(
        payload.get("exclusive_write_paths", scope.get("allowed_paths", []))
    )
    normalized["generated_namespaces"] = _normalized_paths(payload.get("generated_namespaces", []))
    normalized["resource_claims"] = _normalized_resources(payload.get("resource_claims", []))
    normalized["integration_class"] = _text(payload.get("integration_class")) or "feature_to_dev"
    migration_required = legacy or any(field not in payload for field in PARALLEL_CLAIM_FIELDS)
    return ContractNormalization(
        payload=normalized,
        legacy=legacy,
        migration_required=migration_required,
        normalized_sha256=canonical_payload_sha256(normalized),
    )


def normalize_parallel_task_contract(payload: dict[str, Any]) -> ContractNormalization:
    """Normalize only contracts with explicit parallel-execution claims."""

    errors = validate_task_contract_claims(payload)
    if errors:
        raise ValueError("task contract parallel claims are invalid: " + "; ".join(errors))
    normalization = normalize_task_contract(payload)
    if normalization.migration_required:
        raise ValueError(
            "task contract requires explicit schema 0.2 claims before parallel planning"
        )
    return normalization


def validate_task_contract_claims(payload: dict[str, Any]) -> tuple[str, ...]:
    """Validate v0.2 claims while keeping unversioned legacy payloads readable."""

    errors: list[str] = []
    if not isinstance(payload, dict):
        return ("task contract must be an object",)
    schema_version = _text(payload.get("schema_version"))
    present = [field for field in _V2_CLAIM_MARKERS if field in payload]
    if schema_version and schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        return (f"task contract schema_version is unsupported: {schema_version}",)
    if schema_version == "0.1" and present:
        return ("task contract schema 0.1 cannot declare v0.2 parallel claims",)
    if not present and schema_version != TASK_CONTRACT_SCHEMA_VERSION:
        return ()
    missing = [field for field in PARALLEL_CLAIM_FIELDS if field not in payload]
    if missing:
        errors.append("task contract v0.2 claims are incomplete; missing " + ", ".join(missing))
        return tuple(errors)

    dependencies = payload["dependencies"]
    if not isinstance(dependencies, list):
        errors.append("task contract dependencies must be a list")
    else:
        seen: set[tuple[str, str]] = set()
        for index, item in enumerate(dependencies):
            label = f"task contract dependencies[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{label} must be an object")
                continue
            task_id, episode_id = item.get("task_id"), item.get("episode_id")
            if not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id):
                errors.append(f"{label}.task_id must be a path-safe id")
            if not isinstance(episode_id, str) or not TASK_ID_RE.fullmatch(episode_id):
                errors.append(f"{label}.episode_id must be a path-safe id")
            pair = (str(episode_id), str(task_id))
            if pair in seen:
                errors.append(f"{label} duplicates a dependency binding")
            seen.add(pair)

    for field in ("read_paths", "exclusive_write_paths"):
        value = payload[field]
        if not isinstance(value, list) or not all(_safe_repo_path(item) for item in value):
            errors.append(f"task contract {field} must contain only repo-relative paths")
    namespaces = payload["generated_namespaces"]
    if not isinstance(namespaces, list) or not all(_safe_namespace(item) for item in namespaces):
        errors.append("task contract generated_namespaces must contain safe namespace ids")
    resources = payload["resource_claims"]
    if not isinstance(resources, list):
        errors.append("task contract resource_claims must be a list")
    else:
        seen_resource_names: set[str] = set()
        for index, item in enumerate(resources):
            if not isinstance(item, dict) or not _safe_namespace(item.get("name")):
                errors.append(f"task contract resource_claims[{index}].name must be a safe namespace id")
                continue
            name = item["name"]
            if name in seen_resource_names:
                errors.append(
                    "task contract resource_claims must have unique resource names; "
                    f"resource_claims[{index}] duplicates resource name: {name}"
                )
            seen_resource_names.add(name)
            if item.get("mode") not in RESOURCE_CLAIM_MODES:
                errors.append(f"task contract resource_claims[{index}].mode must be exclusive or shared")
    if payload["integration_class"] not in INTEGRATION_CLASSES:
        errors.append("task contract integration_class is not supported")

    # A materialized task may write any path in its execution scope. Every
    # permitted path must therefore be held by a write or generated claim.
    scope = payload.get("scope")
    allowed_paths = scope.get("allowed_paths") if isinstance(scope, dict) else None
    writes = payload["exclusive_write_paths"]
    generated = payload["generated_namespaces"]
    if (
        isinstance(allowed_paths, list)
        and all(_safe_repo_path(path) for path in allowed_paths)
        and isinstance(writes, list)
        and isinstance(generated, list)
        and all(_safe_repo_path(path) for path in writes)
        and all(_safe_namespace(path) for path in generated)
    ):
        claims = [*writes, *generated]
        for path in allowed_paths:
            if not any(path == claim or path.startswith(claim + "/") for claim in claims):
                errors.append(f"task contract allowed write path lacks a reservation claim: {path}")
    return tuple(errors)


__all__ = [
    "INTEGRATION_CLASSES",
    "PARALLEL_CLAIM_FIELDS",
    "RESOURCE_CLAIM_MODES",
    "TASK_CONTRACT_INTERFACE_VERSION",
    "TASK_CONTRACT_SCHEMA_VERSION",
    "ContractNormalization",
    "normalize_task_contract",
    "normalize_parallel_task_contract",
    "validate_task_contract_claims",
]
