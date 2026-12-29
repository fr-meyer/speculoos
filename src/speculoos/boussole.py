"""Read-only Boussole model-profile metadata commands."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import subprocess
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from .reporting import emit_report
from .status import collect_status

BOUSSOLE_STEPS = (
    "orchestration",
    "planning",
    "critique",
    "review",
    "verification",
    "summarization",
    "implementation_handoff",
    "fallback",
)

DEFAULT_BOUSSOLE_FILE = ".speculoos/boussole.yaml"
PROFILE_MODES = {"profile", "custom-profile", "single-model", "advisory"}
EVIDENCE_KIND = "boussole_runtime_evidence"
EVIDENCE_SCHEMA_VERSION = "0.1"
EVIDENCE_SOURCE_KIND = "boussole-runtime-evidence.v1"
ADVISORY_BUNDLE_KIND = "boussole_advisory_bundle"
ADVISORY_BUNDLE_SOURCE_KIND = "model-a-la-carte-advisory.v1"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_SELECTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SAFE_TASK_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
SAFE_ADVISORY_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}$")
SAFE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}$")
SAFE_FIELD_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MAX_EVIDENCE_BYTES = 1_048_576
MAX_ADVISORY_CONTEXT_ITEMS = 20
MAX_ADVISORY_CONTEXT_CHARS = 500
MAX_STRUCTURED_DEPTH = 64
MAX_STRUCTURED_NODES = 20_000
SENSITIVE_VALUE_RE = re.compile(
    r"(BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY|"
    r"\bsk-[A-Za-z0-9_-]{8,}|"
    r"\bgh[pousr]_[A-Za-z0-9_]{8,}|"
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|"
    r"\bAIza[0-9A-Za-z_-]{35}\b|"
    r"\bBearer\s+[A-Za-z0-9._~+/-]{8,}|"
    r"\bxox[baprs]-[A-Za-z0-9-]{8,}|"
    r"\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret)\s*[:=]|"
    r"\bsecretref:|"
    r"(?:^|[\s=:(\[{'\"])/(?!/)[^/\s][^\s]*|"
    r"(?:^|[\s=:(\[{'\"])[A-Za-z]:[\\/])",
    re.IGNORECASE,
)
EVIDENCE_SUMMARY_FIELDS = (
    "schema_version",
    "kind",
    "source",
    "task",
    "step",
    "profile",
    "route_class",
    "capability",
    "executor",
    "model_id",
    "evidence_mode",
    "input_kind",
    "selection_id",
    "repo_head_sha",
    "context_digest",
    "request_digest",
    "policy_digest",
    "sha256",
)
DIRECT_EVIDENCE_SUMMARY_FIELDS = (
    "schema_version",
    "kind",
    "source",
    "task",
    "step",
    "profile",
    "route_class",
    "capability",
    "executor",
    "model_id",
)
ADVISORY_BUNDLE_FIELDS = {
    "schema_version",
    "kind",
    "source",
    "task",
    "step",
    "repo_head_sha",
    "context_digest",
    "request_digest",
    "policy_digest",
    "ranked_recommendations",
    "rationale",
    "caveats",
}
ADVISORY_RECOMMENDATION_FIELDS = {
    "id",
    "profile",
    "route_class",
    "capability",
    "executor",
    "model_id",
}


class DuplicateEvidenceKeyError(ValueError):
    """Raised when evidence JSON contains an ambiguous duplicate key."""


SECRETISH_KEYS = {
    "api_key",
    "apikey",
    "access_key",
    "access_token",
    "authorization",
    "auth",
    "bearer",
    "client_secret",
    "clientsecret",
    "cookie",
    "credential",
    "credentials",
    "env",
    "environment",
    "passphrase",
    "password",
    "private_key",
    "privatekey",
    "refresh_token",
    "secret",
    "secret_key",
    "secret_ref",
    "secretref",
    "service_account",
    "token",
}


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise DuplicateEvidenceKeyError(key)
        payload[key] = value
    return payload


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _exact_string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _canonical_digest(value: object) -> str:
    rendered = json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def _is_secretish_key(value: object) -> bool:
    text = _exact_string(value)
    normalized = text.lower().replace("-", "_")
    return (
        normalized in SECRETISH_KEYS
        or normalized.endswith("_token")
        or normalized.endswith("_secret")
        or normalized.endswith("_password")
        or normalized.endswith("_private_key")
        or normalized.endswith("_credential")
        or normalized.endswith("_credentials")
    )


def _safe_path_key(value: object) -> str:
    text = _exact_string(value)
    if (
        not SAFE_FIELD_NAME_RE.fullmatch(text)
        or _is_secretish_key(text)
        or SENSITIVE_VALUE_RE.search(text)
    ):
        return "<unsafe>"
    return text


def _structured_value_findings(value: object, path: str) -> list[str]:
    """Return safe paths for unsupported, cyclic, or excessively deep values."""

    findings: list[str] = []
    stack: list[tuple[object, str, int]] = [(value, path, 0)]
    seen: set[int] = set()
    visited = 0
    while stack:
        current, current_path, depth = stack.pop()
        visited += 1
        if visited > MAX_STRUCTURED_NODES:
            findings.append(f"{path}.<node-limit>")
            break
        if depth > MAX_STRUCTURED_DEPTH:
            findings.append(f"{current_path}.<depth-limit>")
            continue
        if isinstance(current, dict):
            identity = id(current)
            if identity in seen:
                findings.append(f"{current_path}.<cycle>")
                continue
            seen.add(identity)
            for key, nested in current.items():
                if not isinstance(key, str):
                    findings.append(f"{current_path}.<non-string-key>")
                    continue
                stack.append((nested, f"{current_path}.{_safe_path_key(key)}", depth + 1))
        elif isinstance(current, list):
            identity = id(current)
            if identity in seen:
                findings.append(f"{current_path}.<cycle>")
                continue
            seen.add(identity)
            for index, nested in enumerate(current):
                stack.append((nested, f"{current_path}[{index}]", depth + 1))
        elif current is None or isinstance(current, (bool, int, str)):
            continue
        elif isinstance(current, float):
            if not math.isfinite(current):
                findings.append(current_path)
        else:
            findings.append(current_path)
    return sorted(set(findings))


def _advisory_request_binding(
    profile: str,
    step: str,
    task: str,
    repo_head_sha: str,
    policy_digest: str,
    context_digest: str,
) -> dict[str, str]:
    """Return the non-content fields that bind an advisory request."""

    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "kind": "boussole_advisory_request",
        "profile": profile,
        "step": step,
        "task": task,
        "repo_head_sha": repo_head_sha,
        "policy_digest": policy_digest,
        "context_digest": context_digest,
    }


def _advisory_request_digest(
    profile: str,
    step: str,
    task: str,
    repo_head_sha: str,
    policy_digest: str,
    context_digest: str,
) -> str:
    return _canonical_digest(
        _advisory_request_binding(
            profile,
            step,
            task,
            repo_head_sha,
            policy_digest,
            context_digest,
        )
    )


def _git_head(repo: Path) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip().lower() if completed.returncode == 0 else ""


def _path_is_regular_without_symlinks(path: Path) -> bool:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    try:
        for part in absolute.parts[1:]:
            current /= part
            mode = os.lstat(current).st_mode
            if stat.S_ISLNK(mode):
                return False
        return stat.S_ISREG(os.lstat(absolute).st_mode)
    except OSError:
        return False


def _read_regular_bytes_without_symlinks(
    path: Path,
    *,
    max_bytes: int | None = None,
) -> tuple[bytes | None, str]:
    """Read one regular, non-symlink snapshot without blocking on special files."""

    absolute = Path(os.path.abspath(path))
    try:
        os.lstat(absolute)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"
    if not _path_is_regular_without_symlinks(absolute):
        return None, "not regular or symlinked"

    flags = (
        os.O_RDONLY
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        file_descriptor = os.open(absolute, flags)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"

    try:
        opened_metadata = os.fstat(file_descriptor)
        if not stat.S_ISREG(opened_metadata.st_mode):
            return None, "not regular or symlinked"
        if max_bytes is not None and opened_metadata.st_size > max_bytes:
            return None, "too large"
        try:
            current_metadata = os.lstat(absolute)
        except OSError:
            return None, "unreadable"
        if (
            not _path_is_regular_without_symlinks(absolute)
            or not os.path.samestat(opened_metadata, current_metadata)
        ):
            return None, "not regular or symlinked"

        chunks: list[bytes] = []
        total = 0
        while max_bytes is None or total <= max_bytes:
            chunk_size = 65_536 if max_bytes is None else min(65_536, max_bytes + 1 - total)
            chunk = os.read(file_descriptor, chunk_size)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if max_bytes is not None and total > max_bytes:
            return None, "too large"
        return b"".join(chunks), "ok"
    except OSError:
        return None, "unreadable"
    finally:
        os.close(file_descriptor)


def _read_boussole_config_bytes(path: Path) -> tuple[bytes | None, str]:
    """Read a strict config snapshot before parsing or exact-HEAD comparison."""

    return _read_regular_bytes_without_symlinks(path)


def _repo_relative_path(repo: Path, path: Path) -> Path | None:
    try:
        return Path(os.path.abspath(path)).relative_to(repo.resolve())
    except (OSError, ValueError):
        return None


def _git_path_matches_head(
    repo: Path,
    path: Path,
    *,
    loaded_bytes: bytes | None = None,
    head_sha: str | None = None,
) -> bool:
    """Return whether exact loaded bytes match one immutable HEAD snapshot.

    Advisory callers pass both ``loaded_bytes`` and ``head_sha`` so policy
    parsing, the committed blob lookup, and the request's repository pin all
    use one immutable Git object. Falling back to a fresh read is retained for
    non-advisory compatibility callers.
    """

    relative = _repo_relative_path(repo, path)
    if relative is None or not _path_is_regular_without_symlinks(path):
        return False
    resolved_head_sha = head_sha if head_sha is not None else _git_head(repo)
    if not SHA_RE.fullmatch(resolved_head_sha):
        return False
    committed = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", f"{resolved_head_sha}:{relative.as_posix()}"],
        check=False,
        capture_output=True,
    )
    if committed.returncode != 0:
        return False
    if loaded_bytes is not None:
        return loaded_bytes == committed.stdout
    try:
        return path.read_bytes() == committed.stdout
    except OSError:
        return False


def _config_path(repo: Path, value: object) -> Path:
    raw = _text(value) or DEFAULT_BOUSSOLE_FILE
    path = Path(raw)
    return path if path.is_absolute() else repo / path


def _evidence_path(repo: Path, value: object) -> tuple[Path | None, bool]:
    raw = _text(value)
    if not raw:
        return None, False
    path = Path(raw)
    if path.is_absolute():
        return path, False
    candidate = repo / path
    try:
        candidate.resolve().relative_to(repo.resolve())
    except (OSError, ValueError):
        return None, True
    return candidate, False


def _display_path(repo: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(repo.resolve()))
    except (OSError, ValueError):
        return "<external-path>"


def _secretish_key_findings(value: object, path: str = "boussole") -> list[str]:
    findings: list[str] = []
    stack: list[tuple[object, str]] = [(value, path)]
    seen: set[int] = set()
    while stack:
        current, current_path = stack.pop()
        if isinstance(current, dict):
            identity = id(current)
            if identity in seen:
                continue
            seen.add(identity)
            for key, nested in current.items():
                child_path = f"{current_path}.{_safe_path_key(key)}"
                if _is_secretish_key(key):
                    findings.append(child_path)
                stack.append((nested, child_path))
        elif isinstance(current, list):
            identity = id(current)
            if identity in seen:
                continue
            seen.add(identity)
            for index, nested in enumerate(current):
                stack.append((nested, f"{current_path}[{index}]"))
    return sorted(set(findings))


def _sensitive_value_findings(value: object, path: str = "boussole") -> list[str]:
    findings: list[str] = []
    stack: list[tuple[object, str]] = [(value, path)]
    seen: set[int] = set()
    while stack:
        current, current_path = stack.pop()
        if isinstance(current, dict):
            identity = id(current)
            if identity in seen:
                continue
            seen.add(identity)
            for key, nested in current.items():
                child_path = f"{current_path}.{_safe_path_key(key)}"
                if isinstance(key, str) and SENSITIVE_VALUE_RE.search(key):
                    findings.append(child_path)
                stack.append((nested, child_path))
        elif isinstance(current, list):
            identity = id(current)
            if identity in seen:
                continue
            seen.add(identity)
            for index, nested in enumerate(current):
                stack.append((nested, f"{current_path}[{index}]"))
        elif isinstance(current, str) and SENSITIVE_VALUE_RE.search(current):
            findings.append(current_path)
    return sorted(set(findings))


def _safe_field_names(values: list[object]) -> list[str]:
    return [_safe_path_key(value) for value in values]


def _advisory_context(value: object) -> tuple[list[str] | None, list[str]]:
    if value is None:
        return [], []
    if not isinstance(value, list):
        return None, ["Boussole advisory context must be a list of safe strings"]
    if len(value) > MAX_ADVISORY_CONTEXT_ITEMS:
        return None, [f"Boussole advisory context allows at most {MAX_ADVISORY_CONTEXT_ITEMS} entries"]

    context: list[str] = []
    blockers: list[str] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, str):
            blockers.append(f"Boussole advisory context[{index}] must be a string")
            continue
        text = item.strip()
        if not text:
            blockers.append(f"Boussole advisory context[{index}] must not be empty")
        elif len(text) > MAX_ADVISORY_CONTEXT_CHARS:
            blockers.append(
                f"Boussole advisory context[{index}] must be at most {MAX_ADVISORY_CONTEXT_CHARS} characters"
            )
        elif SENSITIVE_VALUE_RE.search(text):
            blockers.append(f"Boussole advisory context[{index}] contains secret-like or host-local material")
        else:
            context.append(text)
    return (context if not blockers else None), blockers


def _strict_contract(profile_name: str, policy: dict[str, Any]) -> dict[str, Any]:
    raw_contract = policy.get("strict_contract")
    if not isinstance(raw_contract, dict):
        raw_contract = {}
    required_route_class = (
        _text(raw_contract.get("required_route_class"))
        or _text(raw_contract.get("route_class"))
        or _text(policy.get("route_class"))
        or _text(policy.get("route_policy"))
    )
    allowed_sources = _list(raw_contract.get("allowed_evidence_sources"))
    if not allowed_sources and raw_contract:
        allowed_sources = [EVIDENCE_SOURCE_KIND]
    return {
        "evidence_required": raw_contract.get("evidence_required") is True,
        "required_profile": _text(raw_contract.get("required_profile")) or profile_name,
        "required_route_class": required_route_class or None,
        "required_capability": _text(raw_contract.get("required_capability")) or None,
        "required_executor": _text(raw_contract.get("required_executor")) or None,
        "allowed_evidence_sources": allowed_sources,
        "source": "policy.strict_contract" if raw_contract else "default",
    }


def _read_evidence_bytes(
    path: Path,
    *,
    require_no_symlinks: bool = False,
) -> tuple[bytes | None, str]:
    if require_no_symlinks:
        return _read_regular_bytes_without_symlinks(path, max_bytes=MAX_EVIDENCE_BYTES)

    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    file_descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(file_descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            return None, "not regular"
        if metadata.st_size > MAX_EVIDENCE_BYTES:
            return None, "too large"
        chunks: list[bytes] = []
        total = 0
        while total <= MAX_EVIDENCE_BYTES:
            chunk = os.read(file_descriptor, min(65_536, MAX_EVIDENCE_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > MAX_EVIDENCE_BYTES:
            return None, "too large"
        return b"".join(chunks), "ok"
    finally:
        os.close(file_descriptor)


def _load_evidence(
    path: Path,
    repo: Path | None = None,
    *,
    require_no_symlinks: bool = False,
) -> tuple[dict[str, Any] | None, str, list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    display_path = _display_path(repo, path) if repo else str(path)
    try:
        raw, read_status = _read_evidence_bytes(
            path,
            require_no_symlinks=require_no_symlinks,
        )
        if read_status == "not regular or symlinked":
            blockers.append("Boussole advisory bundle must be a regular file with no symlink components")
            checks.append(
                _check("boussole_advisory_bundle_file_type", "blocked", "not regular or symlinked")
            )
            return None, "", blockers, checks
        if read_status == "not regular":
            blockers.append("Boussole evidence path must resolve to a regular file")
            checks.append(_check("boussole_evidence_file_type", "blocked", "not regular"))
            return None, "", blockers, checks
        if read_status == "too large":
            blockers.append(f"Boussole evidence file must be at most {MAX_EVIDENCE_BYTES} bytes")
            checks.append(_check("boussole_evidence_size", "blocked", "too large"))
            return None, "", blockers, checks
        if read_status != "ok" or raw is None:
            blockers.append(f"cannot read Boussole evidence file {display_path}")
            checks.append(_check("boussole_evidence_file", "blocked", display_path))
            return None, "", blockers, checks
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except OSError:
        blockers.append(f"cannot read Boussole evidence file {display_path}")
        checks.append(_check("boussole_evidence_file", "blocked", display_path))
        return None, "", blockers, checks
    except UnicodeDecodeError:
        blockers.append("Boussole evidence file must be UTF-8 JSON")
        checks.append(_check("boussole_evidence_utf8", "blocked", "invalid UTF-8"))
        return None, "", blockers, checks
    except json.JSONDecodeError:
        blockers.append("invalid Boussole evidence JSON")
        checks.append(_check("boussole_evidence_json", "blocked", "invalid JSON"))
        return None, "", blockers, checks
    except DuplicateEvidenceKeyError:
        blockers.append("Boussole evidence JSON contains a duplicate key")
        checks.append(_check("boussole_evidence_duplicate_key", "blocked", "duplicate key"))
        return None, "", blockers, checks
    except (RecursionError, MemoryError, OverflowError, ValueError):
        blockers.append("Boussole evidence JSON is too deeply nested or complex")
        checks.append(_check("boussole_evidence_json", "blocked", "too complex"))
        return None, "", blockers, checks
    digest = hashlib.sha256(raw).hexdigest()
    if not isinstance(payload, dict):
        blockers.append("Boussole evidence JSON must contain a mapping")
        checks.append(_check("boussole_evidence_mapping", "blocked", "not mapping"))
        return None, digest, blockers, checks
    shape_findings = _structured_value_findings(payload, "boussole_evidence")
    if shape_findings:
        blockers.append(
            "Boussole evidence JSON is too deeply nested or complex, or contains unsupported values at: "
            + ", ".join(shape_findings)
        )
        checks.append(_check("boussole_evidence_shape", "blocked", ", ".join(shape_findings)))
        return None, digest, blockers, checks
    checks.append(_check("boussole_evidence_shape", "passed", "bounded JSON values"))
    checks.append(_check("boussole_evidence_file", "passed", display_path))
    return payload, digest, blockers, checks


def _evidence_summary(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    if evidence is None:
        return None
    return {field: evidence.get(field) for field in EVIDENCE_SUMMARY_FIELDS if field in evidence}


def _normalized_direct_runtime_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    """Return only direct-evidence fields plus a checker-derived mode marker."""

    normalized = {
        field: evidence.get(field)
        for field in DIRECT_EVIDENCE_SUMMARY_FIELDS
        if field in evidence
    }
    normalized["evidence_mode"] = "direct_runtime"
    return normalized


def _validate_note_field(value: object, label: str, blockers: list[str]) -> None:
    if value is None:
        return
    note_values: list[str]
    if isinstance(value, str):
        note_values = [value]
        limit = 2000
    elif isinstance(value, list) and len(value) <= 20 and all(isinstance(item, str) for item in value):
        note_values = value
        limit = 500
    else:
        blockers.append(f"{label} must be a string or at most 20 strings of 500 characters")
        return
    for item in note_values:
        if len(item) > limit:
            blockers.append(f"{label} must be at most {limit} characters")
        elif SENSITIVE_VALUE_RE.search(item):
            blockers.append(f"{label} contains secret-like or host-local material")


def _collect_advisory_bundle_evidence(
    payload: dict[str, Any],
    digest: str,
    repo: Path,
    config: dict[str, Any],
    config_bytes: bytes,
    config_path: Path,
    evidence_path: Path,
    profile_name: str,
    step: str,
    task: str,
    policy: dict[str, Any],
    contract: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    initial_blocker_count = len(blockers)
    expected_digest = _exact_string(getattr(args, "expected_evidence_sha256", None))
    selection_id = _exact_string(getattr(args, "advisory_selection", None))
    expected_context_digest = _exact_string(getattr(args, "advisory_context_digest", None))
    expected_request_digest = _exact_string(getattr(args, "advisory_request_digest", None))
    current_head_sha = _git_head(repo)

    if not _path_is_regular_without_symlinks(evidence_path):
        blockers.append("Boussole advisory bundle must be a regular file with no symlink components")
        checks.append(_check("boussole_advisory_bundle_file_type", "blocked", "not regular or symlinked"))
    else:
        checks.append(_check("boussole_advisory_bundle_file_type", "passed", "regular file"))

    if not _git_path_matches_head(
        repo,
        config_path,
        loaded_bytes=config_bytes,
        head_sha=current_head_sha,
    ):
        blockers.append("Boussole advisory bundle requires committed config matching exact repository HEAD")
        checks.append(_check("boussole_advisory_config_exact_head", "blocked", "untracked or modified"))
    else:
        checks.append(_check("boussole_advisory_config_exact_head", "passed", _display_path(repo, config_path)))

    scalar_fields = (
        "schema_version",
        "kind",
        "source",
        "task",
        "step",
        "repo_head_sha",
        "context_digest",
        "request_digest",
        "policy_digest",
    )
    for field in scalar_fields:
        if not isinstance(payload.get(field), str):
            blockers.append(f"Boussole advisory bundle {field} must be a string")

    if not expected_digest or not SHA256_RE.fullmatch(expected_digest):
        blockers.append("Boussole advisory bundle needs --expected-evidence-sha256 as lowercase SHA-256")
        checks.append(_check("boussole_advisory_bundle_sha256", "blocked", "missing or invalid"))
    elif digest != expected_digest:
        blockers.append("Boussole advisory bundle SHA-256 does not match --expected-evidence-sha256")
        checks.append(_check("boussole_advisory_bundle_sha256", "blocked", digest))
    else:
        checks.append(_check("boussole_advisory_bundle_sha256", "passed", digest))

    if (
        not selection_id
        or not SAFE_SELECTION_RE.fullmatch(selection_id)
        or SENSITIVE_VALUE_RE.search(selection_id)
    ):
        blockers.append("Boussole advisory bundle needs a safe --advisory-selection id")
        checks.append(_check("boussole_advisory_selection", "blocked", "missing or unsafe"))
    if not expected_context_digest or not SHA256_RE.fullmatch(expected_context_digest):
        blockers.append("Boussole advisory bundle needs --advisory-context-digest as lowercase SHA-256")
        checks.append(_check("boussole_advisory_context_digest_pin", "blocked", "missing or invalid"))
    if not expected_request_digest or not SHA256_RE.fullmatch(expected_request_digest):
        blockers.append("Boussole advisory bundle needs --advisory-request-digest as lowercase SHA-256")
        checks.append(_check("boussole_advisory_request_digest", "blocked", "missing or invalid"))

    unknown_fields = sorted(key for key in payload if key not in ADVISORY_BUNDLE_FIELDS)
    if unknown_fields:
        safe_unknown_fields = _safe_field_names(unknown_fields)
        blockers.append("Boussole advisory bundle has unsupported fields: " + ", ".join(safe_unknown_fields))
        checks.append(_check("boussole_advisory_bundle_fields", "blocked", ", ".join(safe_unknown_fields)))
    else:
        checks.append(_check("boussole_advisory_bundle_fields", "passed", "allowlisted"))

    schema_version = _exact_string(payload.get("schema_version"))
    kind = _exact_string(payload.get("kind"))
    source = _exact_string(payload.get("source"))
    bundle_task = _exact_string(payload.get("task"))
    bundle_step = _exact_string(payload.get("step"))
    repo_head_sha = _exact_string(payload.get("repo_head_sha"))
    context_digest = _exact_string(payload.get("context_digest"))
    request_digest = _exact_string(payload.get("request_digest"))
    policy_digest = _exact_string(payload.get("policy_digest"))
    expected_policy_digest = _policy_digest(config, profile_name, step, policy)
    current_request_digest = _advisory_request_digest(
        profile_name,
        step,
        task,
        current_head_sha,
        expected_policy_digest,
        expected_context_digest,
    )
    allowed_sources = _list(contract.get("allowed_evidence_sources"))

    for label, actual, expected in (
        ("schema_version", schema_version, EVIDENCE_SCHEMA_VERSION),
        ("kind", kind, ADVISORY_BUNDLE_KIND),
        ("source", source, ADVISORY_BUNDLE_SOURCE_KIND),
    ):
        if actual != expected:
            blockers.append(f"Boussole advisory bundle {label} must be {expected}")
            checks.append(_check(f"boussole_advisory_bundle_{label}", "blocked", "missing or invalid"))
        else:
            checks.append(_check(f"boussole_advisory_bundle_{label}", "passed", actual))

    if source not in allowed_sources:
        blockers.append("Boussole advisory bundle source is not allowed by the strict contract")
        checks.append(_check("boussole_advisory_bundle_source_allowed", "blocked", "missing or invalid"))
    else:
        checks.append(_check("boussole_advisory_bundle_source_allowed", "passed", source))

    if not task:
        blockers.append("Boussole advisory bundle checking requires --task")
        checks.append(_check("boussole_advisory_bundle_task", "blocked", "missing expected task"))
    elif not SAFE_TASK_RE.fullmatch(task) or not SAFE_TASK_RE.fullmatch(bundle_task):
        blockers.append("Boussole advisory bundle task must be a slug-safe id")
        checks.append(_check("boussole_advisory_bundle_task", "blocked", "unsafe task id"))
    elif bundle_task != task:
        blockers.append("Boussole advisory bundle task mismatch")
        checks.append(_check("boussole_advisory_bundle_task", "blocked", "mismatched"))
    else:
        checks.append(_check("boussole_advisory_bundle_task", "passed", bundle_task))

    if bundle_step != step:
        blockers.append("Boussole advisory bundle step mismatch")
        checks.append(_check("boussole_advisory_bundle_step", "blocked", "mismatched"))
    else:
        checks.append(_check("boussole_advisory_bundle_step", "passed", bundle_step))

    if not SHA_RE.fullmatch(repo_head_sha):
        blockers.append("Boussole advisory bundle repo_head_sha must be a 40-character lowercase SHA")
        checks.append(_check("boussole_advisory_bundle_repo_head", "blocked", "missing or invalid"))
    elif not current_head_sha or repo_head_sha != current_head_sha:
        blockers.append(
            "Boussole advisory bundle is stale: repo_head_sha does not match the current repository HEAD"
        )
        checks.append(_check("boussole_advisory_bundle_repo_head", "blocked", repo_head_sha))
    else:
        checks.append(_check("boussole_advisory_bundle_repo_head", "passed", repo_head_sha))

    if not SHA256_RE.fullmatch(context_digest):
        blockers.append("Boussole advisory bundle context_digest must be a lowercase SHA-256")
        checks.append(_check("boussole_advisory_context_digest", "blocked", "missing or invalid"))
    elif context_digest != expected_context_digest:
        blockers.append(
            "Boussole advisory bundle context_digest does not match --advisory-context-digest"
        )
        checks.append(_check("boussole_advisory_context_digest", "blocked", "mismatched"))
    else:
        checks.append(_check("boussole_advisory_context_digest", "passed", context_digest))

    if not SHA256_RE.fullmatch(request_digest) or request_digest != expected_request_digest:
        blockers.append("Boussole advisory bundle request_digest does not match --advisory-request-digest")
        checks.append(_check("boussole_advisory_request_digest", "blocked", "missing or mismatched"))
    elif request_digest != current_request_digest:
        blockers.append("Boussole advisory bundle request_digest does not match the current advisory request binding")
        checks.append(_check("boussole_advisory_request_digest", "blocked", "not current"))
    else:
        checks.append(_check("boussole_advisory_request_digest", "passed", request_digest))

    if not SHA256_RE.fullmatch(policy_digest) or policy_digest != expected_policy_digest:
        blockers.append("Boussole advisory bundle policy_digest does not match the current step policy")
        checks.append(_check("boussole_advisory_policy_digest", "blocked", "missing or mismatched"))
    else:
        checks.append(_check("boussole_advisory_policy_digest", "passed", policy_digest))

    _validate_note_field(payload.get("rationale"), "Boussole advisory bundle rationale", blockers)
    _validate_note_field(payload.get("caveats"), "Boussole advisory bundle caveats", blockers)

    recommendations = payload.get("ranked_recommendations")
    selected: dict[str, Any] | None = None
    seen_ids: set[str] = set()
    candidate_profiles = set(_candidate_profile_names(config))
    if not isinstance(recommendations, list) or not recommendations or len(recommendations) > 20:
        blockers.append("Boussole advisory bundle ranked_recommendations must contain 1 to 20 entries")
        checks.append(_check("boussole_advisory_recommendations", "blocked", "invalid list"))
    else:
        for index, recommendation in enumerate(recommendations, start=1):
            label = f"Boussole advisory recommendation {index}"
            if not isinstance(recommendation, dict):
                blockers.append(f"{label} must be a mapping")
                continue
            unknown = sorted(key for key in recommendation if key not in ADVISORY_RECOMMENDATION_FIELDS)
            if unknown:
                blockers.append(f"{label} has unsupported fields: {', '.join(_safe_field_names(unknown))}")
            for field in recommendation:
                if field in ADVISORY_RECOMMENDATION_FIELDS and not isinstance(recommendation.get(field), str):
                    blockers.append(f"{label}.{field} must be a string")
            recommendation_id = _exact_string(recommendation.get("id"))
            if (
                not recommendation_id
                or not SAFE_SELECTION_RE.fullmatch(recommendation_id)
                or SENSITIVE_VALUE_RE.search(recommendation_id)
            ):
                blockers.append(f"{label}.id must be a safe selection id")
            elif recommendation_id in seen_ids:
                blockers.append(f"Boussole advisory recommendation id is duplicated: {recommendation_id}")
            else:
                seen_ids.add(recommendation_id)
            recommendation_profile = _exact_string(recommendation.get("profile"))
            if not recommendation_profile:
                blockers.append(f"{label}.profile is required")
            elif (
                recommendation_profile not in candidate_profiles
                or SENSITIVE_VALUE_RE.search(recommendation_profile)
            ):
                blockers.append(f"{label}.profile must name a configured Boussole profile")
            for field in ("route_class", "capability", "executor"):
                value = _exact_string(recommendation.get(field))
                if field == "route_class" and not value:
                    blockers.append(f"{label}.route_class is required")
                if value and (
                    not SAFE_ADVISORY_VALUE_RE.fullmatch(value)
                    or "://" in value
                    or "@" in value
                    or SENSITIVE_VALUE_RE.search(value)
                ):
                    blockers.append(f"{label}.{field} must be a safe public alias")
            model_id = _exact_string(recommendation.get("model_id"))
            if model_id and (
                not SAFE_MODEL_ID_RE.fullmatch(model_id)
                or "://" in model_id
                or "@" in model_id
                or SENSITIVE_VALUE_RE.search(model_id)
            ):
                blockers.append(f"{label}.model_id must be a safe public model alias")
            if recommendation_id and recommendation_id == selection_id:
                selected = recommendation
        checks.append(
            _check(
                "boussole_advisory_recommendations",
                "passed" if selected is not None else "blocked",
                str(len(recommendations)),
            )
        )

    if selected is None:
        blockers.append("Boussole advisory selection does not match a ranked recommendation id")
        checks.append(_check("boussole_advisory_selection", "blocked", "missing or unmatched"))
        return None, contract

    evidence_profile = _exact_string(selected.get("profile"))
    evidence_route = _exact_string(selected.get("route_class"))
    evidence_capability = _exact_string(selected.get("capability"))
    evidence_executor = _exact_string(selected.get("executor"))
    if evidence_profile not in candidate_profiles:
        return None, contract

    selected_profile_blockers: list[str] = []
    selected_profile = _resolve_profile(config, evidence_profile, selected_profile_blockers)
    selected_policy = selected_profile.get("steps", {}).get(step) if selected_profile else None
    if selected_profile_blockers or not isinstance(selected_policy, dict):
        blockers.append("Boussole advisory selection profile has no valid policy for the requested step")
        checks.append(_check("boussole_advisory_selection_profile", "blocked", evidence_profile))
        return None, contract

    selected_contract = _strict_contract(evidence_profile, selected_policy)
    selected_required_profile = _string(selected_contract.get("required_profile"))
    if selected_required_profile != evidence_profile:
        blockers.append(
            "Boussole advisory selected contract required_profile must match the selected profile"
        )
        checks.append(
            _check(
                "boussole_advisory_selected_required_profile",
                "blocked",
                "mismatched",
            )
        )
    else:
        checks.append(
            _check(
                "boussole_advisory_selected_required_profile",
                "passed",
                evidence_profile,
            )
        )
    selected_allowed_sources = _list(selected_contract.get("allowed_evidence_sources"))
    if source not in selected_allowed_sources:
        blockers.append("Boussole advisory bundle source is not allowed by the selected profile contract")
        checks.append(_check("boussole_advisory_selected_source_allowed", "blocked", source or "missing"))
    else:
        checks.append(_check("boussole_advisory_selected_source_allowed", "passed", source))

    expected_route = _text(selected_contract.get("required_route_class"))
    expected_capability = (
        _text(selected_contract.get("required_capability"))
        or _text(selected_policy.get("capability"))
    )
    expected_executor = (
        _text(selected_contract.get("required_executor"))
        or _text(selected_policy.get("executor"))
    )
    checks.append(_check("boussole_advisory_selection_profile", "passed", evidence_profile))
    for field, actual, expected in (
        ("route_class", evidence_route, expected_route),
        ("capability", evidence_capability, expected_capability),
        ("executor", evidence_executor, expected_executor),
    ):
        if expected and actual != expected:
            blockers.append(
                f"Boussole advisory selection {field} mismatch: expected {expected}, got {actual or 'missing'}"
            )
            checks.append(_check(f"boussole_advisory_selection_{field}", "blocked", actual or "missing"))
        elif expected:
            checks.append(_check(f"boussole_advisory_selection_{field}", "passed", actual))

    checks.append(_check("boussole_advisory_selection", "passed", selection_id))
    checks.append(
        _check(
            "boussole_advisory_approval_boundary",
            "passed",
            "selection and exact bundle digest supplied outside bundle",
        )
    )
    if len(blockers) > initial_blocker_count:
        return None, selected_contract
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "kind": EVIDENCE_KIND,
        "source": source,
        "task": bundle_task,
        "step": bundle_step,
        "profile": evidence_profile,
        "route_class": evidence_route,
        "capability": evidence_capability or None,
        "executor": evidence_executor or None,
        "model_id": _exact_string(selected.get("model_id")) or None,
        "evidence_mode": "advisory_bundle",
        "input_kind": kind,
        "selection_id": selection_id,
        "repo_head_sha": repo_head_sha,
        "context_digest": context_digest,
        "request_digest": request_digest,
        "policy_digest": policy_digest,
        "sha256": digest,
    }, selected_contract


def _check_direct_runtime_evidence(
    evidence: dict[str, Any],
    step: str,
    task: str,
    contract: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    advisory_inputs = (
        getattr(args, "expected_evidence_sha256", None),
        getattr(args, "advisory_selection", None),
        getattr(args, "advisory_context_digest", None),
        getattr(args, "advisory_request_digest", None),
    )
    if any(value is not None for value in advisory_inputs):
        blockers.append(
            "Boussole advisory correlation inputs require a boussole_advisory_bundle evidence kind"
        )
        checks.append(_check("boussole_evidence_advisory_inputs", "blocked", "direct evidence"))

    model_id = evidence.get("model_id")
    if model_id is not None and (
        not isinstance(model_id, str) or not SAFE_MODEL_ID_RE.fullmatch(model_id)
        or "://" in model_id or SENSITIVE_VALUE_RE.search(model_id)
    ):
        blockers.append("Boussole direct evidence model_id must be a safe public model alias")

    schema_version = _string(evidence.get("schema_version"))
    kind = _string(evidence.get("kind"))
    source = _string(evidence.get("source"))
    evidence_profile = _string(evidence.get("profile"))
    evidence_step = _string(evidence.get("step"))
    evidence_route = _string(evidence.get("route_class"))
    evidence_capability = _string(evidence.get("capability"))
    evidence_executor = _string(evidence.get("executor"))
    evidence_task = _string(evidence.get("task"))

    expected_profile = _text(contract.get("required_profile"))
    expected_route = _text(contract.get("required_route_class"))
    expected_capability = _text(contract.get("required_capability"))
    expected_executor = _text(contract.get("required_executor"))
    allowed_sources = _list(contract.get("allowed_evidence_sources"))

    if schema_version != EVIDENCE_SCHEMA_VERSION:
        blockers.append(f"Boussole evidence schema_version must be {EVIDENCE_SCHEMA_VERSION}")
        checks.append(_check("boussole_evidence_schema_version", "blocked", schema_version or "missing"))
    else:
        checks.append(_check("boussole_evidence_schema_version", "passed", schema_version))
    if kind != EVIDENCE_KIND:
        blockers.append(f"Boussole evidence kind must be {EVIDENCE_KIND}")
        checks.append(_check("boussole_evidence_kind", "blocked", kind or "missing"))
    else:
        checks.append(_check("boussole_evidence_kind", "passed", kind))
    if source == ADVISORY_BUNDLE_SOURCE_KIND:
        blockers.append(
            "Boussole advisory evidence source must use the boussole_advisory_bundle kind"
        )
        checks.append(_check("boussole_evidence_source_kind", "blocked", "reserved advisory source"))
    if allowed_sources and source not in allowed_sources:
        blockers.append("Boussole evidence source must be one of: " + ", ".join(allowed_sources))
        checks.append(_check("boussole_evidence_source", "blocked", source or "missing"))
    else:
        checks.append(_check("boussole_evidence_source", "passed", source or "none"))
    if evidence_profile != expected_profile:
        blockers.append(
            f"Boussole evidence profile mismatch: expected {expected_profile}, got {evidence_profile or 'missing'}"
        )
        checks.append(_check("boussole_evidence_profile", "blocked", evidence_profile or "missing"))
    else:
        checks.append(_check("boussole_evidence_profile", "passed", evidence_profile))
    if evidence_step != step:
        blockers.append(f"Boussole evidence step mismatch: expected {step}, got {evidence_step or 'missing'}")
        checks.append(_check("boussole_evidence_step", "blocked", evidence_step or "missing"))
    else:
        checks.append(_check("boussole_evidence_step", "passed", evidence_step))
    if task and evidence_task != task:
        blockers.append(f"Boussole evidence task mismatch: expected {task}, got {evidence_task or 'missing'}")
        checks.append(_check("boussole_evidence_task", "blocked", evidence_task or "missing"))
    else:
        checks.append(_check("boussole_evidence_task", "passed", evidence_task or "none"))
    if expected_route and evidence_route != expected_route:
        blockers.append(
            f"Boussole evidence route_class mismatch: expected {expected_route}, got {evidence_route or 'missing'}"
        )
        checks.append(_check("boussole_evidence_route_class", "blocked", evidence_route or "missing"))
    elif expected_route:
        checks.append(_check("boussole_evidence_route_class", "passed", evidence_route))
    if expected_capability and evidence_capability != expected_capability:
        blockers.append(
            "Boussole evidence capability mismatch: "
            f"expected {expected_capability}, got {evidence_capability or 'missing'}"
        )
        checks.append(_check("boussole_evidence_capability", "blocked", evidence_capability or "missing"))
    elif expected_capability:
        checks.append(_check("boussole_evidence_capability", "passed", evidence_capability))
    if expected_executor and evidence_executor != expected_executor:
        blockers.append(
            f"Boussole evidence executor mismatch: expected {expected_executor}, got {evidence_executor or 'missing'}"
        )
        checks.append(_check("boussole_evidence_executor", "blocked", evidence_executor or "missing"))
    elif expected_executor:
        checks.append(_check("boussole_evidence_executor", "passed", evidence_executor))


def _merge_step_maps(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            step = dict(merged[key])
            step.update(value)
            merged[key] = step
        else:
            merged[key] = deepcopy(value)
    return merged


def _profile_name(args: Namespace, config: dict[str, Any]) -> str:
    return _text(getattr(args, "profile", None)) or _text(config.get("default_profile")) or "balanced"


def _resolve_profile(
    config: dict[str, Any],
    name: str,
    blockers: list[str],
    stack: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    profiles = config.get("profiles")
    if not isinstance(profiles, dict):
        blockers.append("boussole config needs a profiles mapping")
        return None
    if name not in profiles:
        blockers.append(f"missing Boussole profile: {name}")
        return None
    if name in stack:
        blockers.append(f"Boussole profile inheritance cycle: {' -> '.join((*stack, name))}")
        return None

    raw_profile = profiles[name]
    if not isinstance(raw_profile, dict):
        blockers.append(f"Boussole profile {name} must be a mapping")
        return None

    mode = _text(raw_profile.get("mode")) or "profile"
    if mode not in PROFILE_MODES:
        blockers.append(f"Boussole profile {name} has unsupported mode: {mode}")
        return None

    source_profiles = [name]
    steps: dict[str, Any] = {}
    inherited_name = _text(raw_profile.get("inherits"))
    if inherited_name:
        inherited = _resolve_profile(config, inherited_name, blockers, (*stack, name))
        if inherited is None:
            return None
        steps = deepcopy(inherited.get("steps", {}))
        source_profiles = list(inherited.get("source_profiles", [])) + [name]

    if mode == "single-model":
        single_model = raw_profile.get("single_model")
        if not isinstance(single_model, dict):
            blockers.append(f"Boussole single-model profile {name} needs single_model mapping")
            single_model = {}
        steps = {step: deepcopy(single_model) for step in BOUSSOLE_STEPS}

    raw_steps = raw_profile.get("steps")
    if isinstance(raw_steps, dict):
        steps = _merge_step_maps(steps, raw_steps)
    elif raw_steps is not None:
        blockers.append(f"Boussole profile {name} steps must be a mapping")

    overrides = raw_profile.get("overrides")
    if isinstance(overrides, dict):
        steps = _merge_step_maps(steps, overrides)
    elif overrides is not None:
        blockers.append(f"Boussole profile {name} overrides must be a mapping")

    if mode == "advisory":
        for step in BOUSSOLE_STEPS:
            policy = steps.get(step)
            if isinstance(policy, dict):
                policy = dict(policy)
            else:
                policy = {}
            policy.setdefault("advisory", True)
            policy.setdefault("advisory_provider", "model-a-la-carte")
            steps[step] = policy

    missing_steps = [step for step in BOUSSOLE_STEPS if step not in steps]
    if missing_steps:
        blockers.append(f"Boussole profile {name} missing step policies: {', '.join(missing_steps)}")

    return {
        "name": name,
        "mode": mode,
        "inherits": inherited_name or None,
        "description": _text(raw_profile.get("description")),
        "steps": steps,
        "source_profiles": source_profiles,
    }


def _candidate_profile_names(config: dict[str, Any]) -> list[str]:
    profiles = config.get("profiles")
    if not isinstance(profiles, dict):
        return []
    names: list[str] = []
    for name, raw_profile in profiles.items():
        if not isinstance(name, str) or not isinstance(raw_profile, dict):
            continue
        if (_string(raw_profile.get("mode")) or "profile") != "advisory":
            names.append(name)
    return sorted(names)


def _advisory_policy_constraints(
    config: dict[str, Any],
    profile: str,
    step: str,
    policy: dict[str, Any],
) -> dict[str, Any] | None:
    candidates: dict[str, Any] = {}
    for candidate in _candidate_profile_names(config):
        candidate_blockers: list[str] = []
        resolved = _resolve_profile(config, candidate, candidate_blockers)
        candidate_policy = resolved.get("steps", {}).get(step) if resolved else None
        if candidate_blockers or not isinstance(candidate_policy, dict):
            return None
        candidates[candidate] = {
            "policy": deepcopy(candidate_policy),
            "strict_contract": _strict_contract(candidate, candidate_policy),
        }
    return {
        "requested_profile": profile,
        "requested_policy": deepcopy(policy),
        "requested_strict_contract": _strict_contract(profile, policy),
        "candidate_profiles": candidates,
    }


def _policy_digest(
    config: dict[str, Any],
    profile: str,
    step: str,
    policy: dict[str, Any],
) -> str:
    constraints = _advisory_policy_constraints(config, profile, step, policy)
    return _canonical_digest(constraints) if constraints is not None else ""


def _validate_config(config: object) -> tuple[dict[str, str], list[str], list[str], list[dict[str, str]]]:
    facts: dict[str, str] = {}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []

    if not isinstance(config, dict):
        blockers.append("Boussole config must contain a mapping")
        checks.append(_check("boussole_config_mapping", "blocked", "not mapping"))
        return facts, warnings, blockers, checks
    checks.append(_check("boussole_config_mapping", "passed", "mapping"))

    shape_findings = _structured_value_findings(config, "boussole")
    if shape_findings:
        blockers.append(
            "Boussole config contains unsupported, cyclic, or overly nested values at: "
            + ", ".join(shape_findings)
        )
        checks.append(_check("boussole_config_shape", "blocked", ", ".join(shape_findings)))
        return facts, warnings, blockers, checks
    checks.append(_check("boussole_config_shape", "passed", "bounded JSON-compatible values"))

    secretish = _secretish_key_findings(config)
    sensitive_values = _sensitive_value_findings(config)
    if secretish or sensitive_values:
        findings = sorted(set(secretish + sensitive_values))
        blockers.append(
            "Boussole config contains secret-bearing keys or host-local material at: "
            + ", ".join(findings)
        )
        checks.append(_check("boussole_secret_boundary", "blocked", ", ".join(findings)))
        return facts, warnings, blockers, checks
    checks.append(
        _check(
            "boussole_secret_boundary",
            "passed",
            "no secret-bearing or host-local material",
        )
    )

    schema_version = _text(config.get("schema_version"))
    facts["boussole_schema_version"] = schema_version or "missing"
    if schema_version != "0.1":
        blockers.append("Boussole config schema_version must be 0.1")
        checks.append(_check("boussole_schema_version", "blocked", schema_version or "missing"))
    else:
        checks.append(_check("boussole_schema_version", "passed", schema_version))

    kind = _text(config.get("kind"))
    facts["boussole_kind"] = kind or "missing"
    if kind != "boussole":
        blockers.append("Boussole config kind must be boussole")
        checks.append(_check("boussole_kind", "blocked", kind or "missing"))
    else:
        checks.append(_check("boussole_kind", "passed", kind))

    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        blockers.append("Boussole config needs at least one profile")
        checks.append(_check("boussole_profiles", "blocked", "missing"))
    else:
        facts["boussole_profile_count"] = str(len(profiles))
        checks.append(_check("boussole_profiles", "passed", str(len(profiles))))

    default_profile = _text(config.get("default_profile"))
    facts["boussole_default_profile"] = default_profile or "missing"
    if isinstance(profiles, dict) and default_profile not in profiles:
        blockers.append(f"Boussole default_profile is not declared: {default_profile or 'missing'}")
        checks.append(_check("boussole_default_profile", "blocked", default_profile or "missing"))
    elif default_profile:
        checks.append(_check("boussole_default_profile", "passed", default_profile))

    configured_steps = _list(config.get("required_steps"))
    facts["boussole_required_step_count"] = str(len(configured_steps)) if configured_steps else "missing"
    missing_required = [step for step in BOUSSOLE_STEPS if step not in configured_steps]
    if missing_required:
        blockers.append(f"Boussole required_steps missing: {', '.join(missing_required)}")
        checks.append(_check("boussole_required_steps", "blocked", ", ".join(missing_required)))
    else:
        checks.append(_check("boussole_required_steps", "passed", str(len(configured_steps))))

    bridge = config.get("advisory_bridge")
    bridge_blockers: list[str] = []
    if not isinstance(bridge, dict):
        bridge_blockers.append("Boussole config needs advisory_bridge mapping")
    else:
        facts["boussole_advisory_provider"] = _text(bridge.get("provider")) or "missing"
        facts["boussole_advisory_mode"] = _text(bridge.get("mode")) or "missing"
        if _text(bridge.get("provider")) != "model-a-la-carte":
            bridge_blockers.append("Boussole advisory_bridge.provider must be model-a-la-carte")
        if _text(bridge.get("mode")) != "no-secret-advisory":
            bridge_blockers.append("Boussole advisory_bridge.mode must be no-secret-advisory")
        if bridge.get("writes") is not False:
            bridge_blockers.append("Boussole advisory_bridge.writes must be false")
    blockers.extend(bridge_blockers)
    checks.append(
        _check(
            "boussole_advisory_bridge",
            "blocked" if bridge_blockers else "passed",
            "invalid bridge" if bridge_blockers else "model-a-la-carte shape only",
        )
    )

    if isinstance(profiles, dict):
        for name in sorted(str(key) for key in profiles):
            profile_blockers: list[str] = []
            resolved = _resolve_profile(config, name, profile_blockers)
            if resolved is not None:
                for step, policy in resolved.get("steps", {}).items():
                    if not isinstance(policy, dict):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} policy must be a mapping"
                        )
                        continue
                    contract = policy.get("strict_contract")
                    if contract is None:
                        continue
                    if not isinstance(contract, dict):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} strict_contract must be a mapping"
                        )
                        continue
                    if "evidence_required" in contract and not isinstance(contract.get("evidence_required"), bool):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} strict_contract.evidence_required must be boolean"
                        )
                    if "allowed_evidence_sources" in contract and not _list(contract.get("allowed_evidence_sources")):
                        profile_blockers.append(
                            f"Boussole profile {name} step {step} strict_contract.allowed_evidence_sources must be a non-empty list"
                        )
            blockers.extend(profile_blockers)
            checks.append(
                _check(
                    f"boussole_profile:{name}",
                    "passed" if not profile_blockers else "blocked",
                    "resolved" if resolved else "invalid",
                )
            )

    return facts, warnings, blockers, checks


def _load_boussole(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    path = _config_path(repo, getattr(args, "config_file", None))
    display_path = _display_path(repo, path)
    facts["boussole_file"] = display_path

    config: dict[str, Any] | None = None
    config_bytes, read_status = _read_boussole_config_bytes(path)
    config_valid = False
    if read_status == "missing":
        blockers.append(f"missing Boussole config file: {display_path}")
        checks.append(_check("boussole_file", "blocked", display_path))
    elif read_status == "not regular or symlinked":
        blockers.append("Boussole config file must be a regular file with no symlink components")
        checks.append(_check("boussole_file_type", "blocked", "not regular or symlinked"))
    elif read_status != "ok" or config_bytes is None:
        blockers.append(f"cannot read Boussole config file: {display_path}")
        checks.append(_check("boussole_file", "blocked", display_path))
    else:
        try:
            payload = yaml.safe_load(config_bytes)
        except yaml.YAMLError:
            blockers.append("invalid Boussole YAML")
            checks.append(_check("boussole_yaml", "blocked", "invalid YAML"))
        except (RecursionError, MemoryError, OverflowError, ValueError):
            blockers.append("Boussole config YAML is too deeply nested or complex")
            checks.append(_check("boussole_yaml", "blocked", "too complex"))
        else:
            if isinstance(payload, dict):
                config = payload
                checks.append(_check("boussole_file", "passed", display_path))
            else:
                blockers.append("Boussole config YAML must contain a mapping")
                checks.append(_check("boussole_yaml_mapping", "blocked", "not mapping"))

    if config is not None:
        config_facts, config_warnings, config_blockers, config_checks = _validate_config(config)
        facts.update(config_facts)
        warnings.extend(config_warnings)
        blockers.extend(config_blockers)
        checks.extend(config_checks)
        config_valid = not config_blockers

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "config": config,
        "config_bytes": config_bytes,
        "config_path": path,
        "config_valid": config_valid,
    }


def _advisory_request(
    config: dict[str, Any],
    profile: str,
    step: str,
    policy: dict[str, Any],
    task: str,
    context: list[str],
    repo: Path,
    repo_head_sha: str,
) -> dict[str, Any] | None:
    bridge = config.get("advisory_bridge")
    bridge = bridge if isinstance(bridge, dict) else {}
    candidate_profiles = _candidate_profile_names(config)
    policy_constraints = _advisory_policy_constraints(config, profile, step, policy)
    if policy_constraints is None:
        return None
    policy_digest = _canonical_digest(policy_constraints)
    context_digest = _canonical_digest(context)
    binding = _advisory_request_binding(
        profile,
        step,
        task,
        repo_head_sha,
        policy_digest,
        context_digest,
    )
    request = {
        "provider": "model-a-la-carte",
        "mode": "no-secret-advisory",
        "writes": False,
        "status": "shape_only",
        "profile": profile,
        "step": step,
        "task": task,
        "repo_head_sha": repo_head_sha,
        "policy_digest": policy_digest,
        "context_digest": context_digest,
        "request_binding": binding,
        "context": context,
        "candidate_profiles": candidate_profiles,
        "requested_fields": _list(bridge.get("request_fields")),
        "expected_fields": _list(bridge.get("response_fields")),
        "constraints": {
            "policy": policy_constraints,
            "secret_boundary": "do not include credentials or private runtime identifiers",
            "write_boundary": "advisory only; do not change committed metadata or runtime routes",
        },
    }
    request["request_digest"] = _canonical_digest(binding)
    return request


def collect_boussole_list(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    profiles: list[dict[str, Any]] = []
    if loaded["config_valid"] and isinstance(config, dict) and isinstance(config.get("profiles"), dict):
        for name, raw_profile in sorted(config["profiles"].items()):
            if not isinstance(raw_profile, dict):
                continue
            profile: dict[str, Any] = {
                "name": str(name),
                "mode": _text(raw_profile.get("mode")) or "profile",
                "description": _text(raw_profile.get("description")),
            }
            if getattr(args, "include_steps", False):
                profile_blockers: list[str] = []
                resolved = _resolve_profile(config, str(name), profile_blockers)
                steps = resolved.get("steps", {}) if resolved else raw_profile.get("steps", {})
                profile["steps"] = sorted(str(step) for step in steps if str(step))
            profiles.append(profile)

    return {
        "command": "boussole list",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profiles": profiles,
        "required_steps": list(BOUSSOLE_STEPS),
    }


def collect_boussole_show(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    profile = None
    if loaded["config_valid"] and isinstance(config, dict):
        name = _profile_name(args, config)
        loaded["facts"]["boussole_profile"] = name
        profile = _resolve_profile(config, name, loaded["blockers"])

    return {
        "command": "boussole show",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profile": profile,
    }


def collect_boussole_resolve(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    resolution = None
    advisory = None

    if loaded["config_valid"] and isinstance(config, dict):
        name = _profile_name(args, config)
        step = _text(getattr(args, "step", None))
        loaded["facts"]["boussole_profile"] = name
        loaded["facts"]["boussole_step"] = step or "missing"
        if step not in BOUSSOLE_STEPS:
            loaded["blockers"].append(f"Boussole resolve needs one supported step: {', '.join(BOUSSOLE_STEPS)}")
            loaded["checks"].append(_check("boussole_step", "blocked", step or "missing"))
        else:
            loaded["checks"].append(_check("boussole_step", "passed", step))
            profile = _resolve_profile(config, name, loaded["blockers"])
            if profile is not None:
                policy = profile.get("steps", {}).get(step)
                if not isinstance(policy, dict):
                    loaded["blockers"].append(f"Boussole profile {name} has no mapping policy for step {step}")
                    loaded["checks"].append(_check("boussole_step_policy", "blocked", step))
                else:
                    resolution = {
                        "profile": name,
                        "mode": profile["mode"],
                        "step": step,
                        "policy": deepcopy(policy),
                        "strict_contract": _strict_contract(name, policy),
                        "source_profiles": profile.get("source_profiles", []),
                    }
                    wants_advisory = bool(getattr(args, "advisory", False)) or bool(policy.get("advisory"))
                    if wants_advisory:
                        task = _string(getattr(args, "task", None))
                        context, context_blockers = _advisory_context(getattr(args, "context", None))
                        if not task or not SAFE_TASK_RE.fullmatch(task):
                            loaded["blockers"].append(
                                "Boussole advisory resolve requires --task as a slug-safe id"
                            )
                            loaded["checks"].append(_check("boussole_advisory_task", "blocked", "missing or unsafe"))
                        else:
                            loaded["checks"].append(_check("boussole_advisory_task", "passed", task))
                        if context_blockers:
                            loaded["blockers"].extend(context_blockers)
                            loaded["checks"].append(_check("boussole_advisory_context", "blocked", "unsafe"))
                        else:
                            loaded["checks"].append(
                                _check("boussole_advisory_context", "passed", str(len(context or [])))
                            )
                        repo_head_sha = _git_head(loaded["repo"])
                        if not SHA_RE.fullmatch(repo_head_sha):
                            loaded["blockers"].append(
                                "Boussole advisory resolve requires a repository with an exact HEAD"
                            )
                            loaded["checks"].append(_check("boussole_advisory_repo_head", "blocked", "missing"))
                        else:
                            loaded["checks"].append(_check("boussole_advisory_repo_head", "passed", repo_head_sha))
                        if not _git_path_matches_head(
                            loaded["repo"],
                            loaded["config_path"],
                            loaded_bytes=loaded["config_bytes"],
                            head_sha=repo_head_sha,
                        ):
                            loaded["blockers"].append(
                                "Boussole advisory resolve requires committed config matching exact repository HEAD"
                            )
                            loaded["checks"].append(
                                _check("boussole_advisory_config_exact_head", "blocked", "untracked or modified")
                            )
                        else:
                            loaded["checks"].append(
                                _check(
                                    "boussole_advisory_config_exact_head",
                                    "passed",
                                    _display_path(loaded["repo"], loaded["config_path"]),
                                )
                            )
                        if not loaded["blockers"] and context is not None:
                            advisory = _advisory_request(
                                config,
                                name,
                                step,
                                policy,
                                task,
                                context,
                                loaded["repo"],
                                repo_head_sha,
                            )
                            if advisory is None:
                                loaded["blockers"].append(
                                    "Boussole advisory request cannot resolve candidate profile policies"
                                )
                                loaded["checks"].append(
                                    _check("boussole_advisory_candidates", "blocked", "invalid")
                                )
                            else:
                                resolution["advisory_request"] = advisory
                    loaded["checks"].append(_check("boussole_step_policy", "passed", step))

    return {
        "command": "boussole resolve",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "resolution": resolution,
        "advisory_request": advisory,
    }


def collect_boussole_evidence_check(args: Namespace) -> dict[str, Any]:
    loaded = _load_boussole(args)
    config = loaded["config"]
    contract = None
    evidence = None
    evidence_file = None
    profile = None

    if loaded["config_valid"] and isinstance(config, dict):
        name = _profile_name(args, config)
        step = _text(getattr(args, "step", None))
        task = _text(getattr(args, "task", None))
        loaded["facts"]["boussole_profile"] = name
        loaded["facts"]["boussole_step"] = step or "missing"
        loaded["facts"]["boussole_task"] = task or "none"
        if step not in BOUSSOLE_STEPS:
            loaded["blockers"].append(
                f"Boussole evidence-check needs one supported step: {', '.join(BOUSSOLE_STEPS)}"
            )
            loaded["checks"].append(_check("boussole_step", "blocked", step or "missing"))
        else:
            loaded["checks"].append(_check("boussole_step", "passed", step))
            profile = _resolve_profile(config, name, loaded["blockers"])
            if profile is not None:
                policy = profile.get("steps", {}).get(step)
                if not isinstance(policy, dict):
                    loaded["blockers"].append(f"Boussole profile {name} has no mapping policy for step {step}")
                    loaded["checks"].append(_check("boussole_step_policy", "blocked", step))
                else:
                    loaded["checks"].append(_check("boussole_step_policy", "passed", step))
                    contract = _strict_contract(name, policy)
                    evidence_file, relative_evidence_escaped = _evidence_path(
                        loaded["repo"], getattr(args, "evidence_file", None)
                    )
                    loaded["facts"]["boussole_evidence_file"] = (
                        "invalid"
                        if relative_evidence_escaped
                        else _display_path(loaded["repo"], evidence_file)
                        if evidence_file
                        else "missing"
                    )
                    if relative_evidence_escaped:
                        loaded["blockers"].append(
                            "relative Boussole evidence path must stay inside the repository"
                        )
                        loaded["checks"].append(
                            _check("boussole_evidence_path", "blocked", "outside repository")
                        )
                    elif evidence_file is None:
                        if contract["evidence_required"]:
                            loaded["blockers"].append(
                                f"Boussole strict contract for {name}/{step} requires runtime evidence"
                            )
                            loaded["checks"].append(_check("boussole_evidence_required", "blocked", "missing"))
                        else:
                            loaded["checks"].append(_check("boussole_evidence_required", "passed", "not required"))
                    else:
                        advisory_inputs = (
                            getattr(args, "expected_evidence_sha256", None),
                            getattr(args, "advisory_selection", None),
                            getattr(args, "advisory_context_digest", None),
                            getattr(args, "advisory_request_digest", None),
                        )
                        raw_evidence, evidence_digest, evidence_blockers, evidence_checks = _load_evidence(
                            evidence_file,
                            loaded["repo"],
                            require_no_symlinks=any(
                                value is not None for value in advisory_inputs
                            ),
                        )
                        loaded["facts"]["boussole_evidence_sha256"] = evidence_digest or "missing"
                        loaded["blockers"].extend(evidence_blockers)
                        loaded["checks"].extend(evidence_checks)
                        if raw_evidence is not None:
                            evidence_secretish = _secretish_key_findings(raw_evidence, "boussole_evidence")
                            evidence_sensitive = _sensitive_value_findings(raw_evidence, "boussole_evidence")
                            if evidence_secretish or evidence_sensitive:
                                findings = sorted(set(evidence_secretish + evidence_sensitive))
                                category = (
                                    "secret-bearing keys or host-local material"
                                    if evidence_secretish
                                    else "secret-like or host-local material"
                                )
                                loaded["blockers"].append(
                                    f"Boussole evidence contains {category} at: " + ", ".join(findings)
                                )
                                loaded["checks"].append(
                                    _check(
                                        "boussole_evidence_secret_boundary",
                                        "blocked",
                                        ", ".join(findings),
                                    )
                                )
                            else:
                                loaded["checks"].append(
                                    _check(
                                        "boussole_evidence_secret_boundary",
                                        "passed",
                                        "no secret-bearing or host-local material",
                                    )
                                )
                                if _text(raw_evidence.get("kind")) == ADVISORY_BUNDLE_KIND:
                                    evidence, contract = _collect_advisory_bundle_evidence(
                                        raw_evidence,
                                        evidence_digest,
                                        loaded["repo"],
                                        config,
                                        loaded["config_bytes"],
                                        loaded["config_path"],
                                        evidence_file,
                                        name,
                                        step,
                                        task,
                                        policy,
                                        contract,
                                        args,
                                        loaded["blockers"],
                                        loaded["checks"],
                                    )
                                else:
                                    direct_blocker_count = len(loaded["blockers"])
                                    _check_direct_runtime_evidence(
                                        raw_evidence,
                                        step,
                                        task,
                                        contract,
                                        args,
                                        loaded["blockers"],
                                        loaded["checks"],
                                    )
                                    if len(loaded["blockers"]) == direct_blocker_count:
                                        evidence = _normalized_direct_runtime_evidence(raw_evidence)

    return {
        "command": "boussole evidence-check",
        "repo": str(loaded["repo"]),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if loaded["blockers"] else "ok",
        "facts": loaded["facts"],
        "warnings": loaded["warnings"],
        "blockers": loaded["blockers"],
        "checks": loaded["checks"],
        "profile": profile,
        "strict_contract": contract,
        "evidence": _evidence_summary(evidence),
    }


def boussole_command(args: Namespace) -> int:
    action = getattr(args, "boussole_command", None)
    if action == "list":
        report = collect_boussole_list(args)
    elif action == "show":
        report = collect_boussole_show(args)
    elif action == "resolve":
        report = collect_boussole_resolve(args)
    elif action == "evidence-check":
        report = collect_boussole_evidence_check(args)
    else:
        report = {
            "command": "boussole",
            "repo": ".",
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["boussole command needs a subcommand such as list, show, resolve, or evidence-check"],
            "checks": [_check("boussole_subcommand", "blocked", "missing")],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
