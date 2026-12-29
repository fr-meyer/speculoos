"""Durable role/model/session contracts for runtime-bound work."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

CURSOR_COMPOSER_25 = {
    "family": "composer-2.5",
    "variant": "standard",
    "fast": False,
}
ROLES = ("code_model", "fix_model", "review_model")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_EVIDENCE_BYTES = 65_536
MAX_CURSOR_STREAM_BYTES = 4 * 1024 * 1024
MAX_CURSOR_STREAM_LINE_BYTES = 65_536
GENERIC_CURSOR_SELECTORS = {"auto", "default", "normal", "standard", "composer"}
COMPOSER_25_STANDARD_SELECTOR_RE = re.compile(r"^composer-2[._-]?5(?:[-_/]standard)?$")
CURSOR_CLI_VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}-[A-Za-z0-9._-]+$")
MAX_CATALOG_EVIDENCE_AGE = timedelta(days=7)
CURSOR_CATALOG_EVIDENCE_FIELDS = frozenset(
    {
        "kind",
        "status",
        "catalog_verified",
        "captured_at",
        "cli_version",
        "source_command",
        "catalog_sha256",
        "entry_sha256",
        "selector",
        "catalog_entry",
        "catalog_entries",
    }
)
CURSOR_CATALOG_ENTRY_FIELDS = frozenset(
    {"selector", "display_name", "family", "variant", "fast"}
)


@dataclass(frozen=True)
class RoleBinding:
    role: str
    model: dict[str, Any]
    session_backend: str
    policy_ref: str | None = None


def canonical_role_bindings(session_backend: str = "tmux") -> dict[str, RoleBinding]:
    """Return the explicit role intent; review remains Mergeguez-owned."""
    return {
        "code_model": RoleBinding("code_model", dict(CURSOR_COMPOSER_25), session_backend),
        "fix_model": RoleBinding("fix_model", dict(CURSOR_COMPOSER_25), session_backend),
        "review_model": RoleBinding(
            "review_model",
            {"route": "mergeguez_review"},
            "mergeguez",
            "manifest.review_policy.mergeguez_review",
        ),
    }


def sanitize_binding(binding: RoleBinding) -> dict[str, Any]:
    """Return metadata-safe binding data without commands, prompts, or credentials."""
    record: dict[str, Any] = {
        "role": binding.role,
        "model": dict(binding.model),
        "session_backend": binding.session_backend,
    }
    if binding.policy_ref:
        record["policy_ref"] = binding.policy_ref
    return record


def binding_sha256(binding: RoleBinding) -> str:
    raw = json.dumps(sanitize_binding(binding), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def reject_mismatch(requested: RoleBinding, actual: RoleBinding) -> None:
    if sanitize_binding(requested) != sanitize_binding(actual):
        raise ValueError("runtime role/model/session binding mismatch")


def validate_role_binding(binding: RoleBinding) -> list[str]:
    errors: list[str] = []
    if binding.role not in ROLES:
        errors.append("unknown role")
    if binding.role in {"code_model", "fix_model"}:
        if binding.model != CURSOR_COMPOSER_25:
            errors.append("code/fix model must be Cursor Composer 2.5 STANDARD/NORMAL (fast=false)")
        if binding.session_backend != "tmux":
            errors.append("code/fix session backend must be tmux")
    elif binding.role == "review_model":
        if binding.model != {"route": "mergeguez_review"}:
            errors.append("review_model must bind to existing Mergeguez review policy")
        if binding.session_backend != "mergeguez":
            errors.append("review_model session backend must be mergeguez")
        if binding.policy_ref != "manifest.review_policy.mergeguez_review":
            errors.append("review_model policy_ref must use manifest.review_policy.mergeguez_review")
    return errors


def load_cursor_catalog_evidence(repo_root: Path, raw_path: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Load a repo-contained sanitized Cursor model-catalog evidence object."""
    errors: list[str] = []
    if not raw_path:
        return None, ["Cursor CLI model-catalog evidence is required; execution remains blocked"]
    relative = Path(raw_path)
    if relative.is_absolute() or ".." in relative.parts:
        return None, ["--model-evidence must be a repo-contained relative JSON path"]
    path = (repo_root / relative).resolve()
    root = repo_root.resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None, ["--model-evidence must remain inside the repository"]
    if not path.is_file():
        return None, ["Cursor CLI model-catalog evidence file is missing"]
    if path.stat().st_size > MAX_EVIDENCE_BYTES:
        return None, ["Cursor CLI model-catalog evidence exceeds 64 KiB"]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, ["Cursor CLI model-catalog evidence must be readable UTF-8 JSON"]
    if not isinstance(payload, dict):
        return None, ["Cursor CLI model-catalog evidence must contain a JSON object"]
    return payload, errors


def validate_cursor_catalog_evidence(
    binding: RoleBinding,
    evidence: dict[str, Any] | None,
) -> list[str]:
    """Fail closed unless evidence identifies an exact non-Fast Composer 2.5 entry."""
    errors = validate_role_binding(binding)
    if binding.role not in {"code_model", "fix_model"}:
        return errors
    if evidence is None:
        return errors + ["Cursor CLI model-catalog evidence is required; execution remains blocked"]
    if set(evidence) != CURSOR_CATALOG_EVIDENCE_FIELDS:
        errors.append("model evidence must use only the declared sanitized fields")
    if evidence.get("kind") != "cursor_cli_model_catalog_evidence":
        errors.append("model evidence kind must be cursor_cli_model_catalog_evidence")
    if evidence.get("status") != "verified":
        errors.append("model evidence status must be verified")
    if evidence.get("catalog_verified") is not True:
        errors.append("model evidence must affirm catalog_verified true")
    for field in ("captured_at", "cli_version", "source_command"):
        if not isinstance(evidence.get(field), str) or not str(evidence.get(field)).strip():
            errors.append(f"model evidence needs {field}")
    if evidence.get("source_command") != "agent --list-models":
        errors.append("model evidence source_command must be agent --list-models")
    if not CURSOR_CLI_VERSION_RE.fullmatch(str(evidence.get("cli_version", ""))):
        errors.append("model evidence cli_version must be an exact dated Cursor CLI build id")
    captured_at = str(evidence.get("captured_at", ""))
    try:
        captured = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
        if captured.tzinfo is None:
            raise ValueError
    except ValueError:
        errors.append("model evidence captured_at must be a timezone-aware ISO-8601 timestamp")
    else:
        now = datetime.now(UTC)
        age = now - captured.astimezone(UTC)
        if age < -timedelta(minutes=5):
            errors.append("model evidence captured_at cannot be in the future")
        elif age > MAX_CATALOG_EVIDENCE_AGE:
            errors.append("model evidence is stale; capture the current Cursor CLI catalog again")
    for field in ("catalog_sha256", "entry_sha256"):
        if not HEX64_RE.fullmatch(str(evidence.get(field, ""))):
            errors.append(f"model evidence {field} must be a lowercase SHA-256 digest")

    selector = str(evidence.get("selector", "")).strip()
    lowered = selector.lower()
    if not selector:
        errors.append("model evidence needs an exact selector")
    elif lowered in GENERIC_CURSOR_SELECTORS or "fast" in lowered:
        errors.append("model evidence selector must be exact and must not select Fast or a generic/default route")
    elif not COMPOSER_25_STANDARD_SELECTOR_RE.fullmatch(lowered):
        errors.append("model evidence selector must be an exact Composer 2.5 standard selector from the current CLI catalog")

    entry = evidence.get("catalog_entry")
    if not isinstance(entry, dict):
        errors.append("model evidence needs catalog_entry mapping")
    else:
        if set(entry) != CURSOR_CATALOG_ENTRY_FIELDS:
            errors.append("catalog_entry must use only the declared sanitized fields")
        if entry.get("selector") != selector:
            errors.append("model evidence selector must match catalog_entry.selector")
        expected = {
            "family": "composer-2.5",
            "variant": "standard",
            "fast": False,
        }
        actual = {key: entry.get(key) for key in expected}
        if actual != expected:
            errors.append("catalog entry must prove Composer 2.5 STANDARD/NORMAL with fast=false")
        display_name = str(entry.get("display_name", "")).strip().lower()
        if display_name not in {"composer 2.5", "composer 2.5 standard"}:
            errors.append("catalog entry display_name must identify only Composer 2.5 standard")
        if evidence.get("entry_sha256") != _canonical_sha256(entry):
            errors.append("model evidence entry_sha256 must match the selected catalog entry")

    catalog_entries = evidence.get("catalog_entries")
    if not isinstance(catalog_entries, list) or not catalog_entries:
        errors.append("model evidence needs the sanitized current CLI catalog_entries list")
    else:
        for item in catalog_entries:
            if not isinstance(item, dict) or set(item) != CURSOR_CATALOG_ENTRY_FIELDS:
                errors.append("every catalog_entries item must use only the declared sanitized fields")
                break
            for field in ("selector", "display_name", "family", "variant"):
                value = item.get(field)
                if not isinstance(value, str) or not value or len(value) > 200 or "\x00" in value:
                    errors.append("catalog_entries text values must be bounded non-NUL strings")
                    break
            if not isinstance(item.get("fast"), bool):
                errors.append("catalog_entries fast values must be booleans")
                break
        if evidence.get("catalog_sha256") != _canonical_sha256(catalog_entries):
            errors.append("model evidence catalog_sha256 must match catalog_entries")
        matches = [item for item in catalog_entries if isinstance(item, dict) and item.get("selector") == selector]
        if len(matches) != 1 or not isinstance(entry, dict) or matches[0] != entry:
            errors.append("selected catalog entry must occur exactly once in catalog_entries")
    return errors


def attest_cursor_stream_model(
    stream_path: Path,
    evidence: dict[str, Any] | None,
    *,
    expected_session_id: str,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Extract sanitized actual-model evidence from Cursor stream-json output.

    The private stream path, prompt, cwd, API-key source, raw events, and session id
    are never returned.  Only bounded model fields and cryptographic digests cross
    the private runtime boundary.
    """
    errors: list[str] = []
    expected_session_id = expected_session_id.strip()
    if not expected_session_id or len(expected_session_id) > 200 or "\x00" in expected_session_id:
        errors.append("actual-model attestation needs one bounded non-NUL expected Cursor session id")
    if evidence is None:
        return None, ["actual-model attestation needs verified Cursor catalog evidence"]
    evidence_errors = validate_cursor_catalog_evidence(
        canonical_role_bindings()["code_model"], evidence
    )
    if evidence_errors:
        return None, [
            "actual-model attestation needs valid current Cursor catalog evidence",
            *evidence_errors,
        ]
    selector = str(evidence.get("selector", "")).strip()
    entry = evidence.get("catalog_entry")
    expected_display_name = (
        str(entry.get("display_name", "")).strip() if isinstance(entry, dict) else ""
    )
    if not selector or not expected_display_name:
        errors.append("actual-model attestation needs selector and display_name from catalog evidence")
    if not stream_path.is_file():
        return None, errors + ["private Cursor stream-json output is missing"]
    try:
        stream_size = stream_path.stat().st_size
    except OSError:
        return None, errors + ["private Cursor stream-json output is unreadable"]
    if stream_size <= 0 or stream_size > MAX_CURSOR_STREAM_BYTES:
        return None, errors + ["private Cursor stream-json output must be between 1 byte and 4 MiB"]
    try:
        raw_stream = stream_path.read_bytes()
    except OSError:
        return None, errors + ["private Cursor stream-json output is unreadable"]
    init_events: list[dict[str, Any]] = []
    for line_number, raw_line in enumerate(raw_stream.splitlines(), start=1):
        if not raw_line.strip():
            continue
        if len(raw_line) > MAX_CURSOR_STREAM_LINE_BYTES:
            errors.append(f"Cursor stream-json line {line_number} exceeds 64 KiB")
            continue
        try:
            event = json.loads(raw_line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            errors.append(f"Cursor stream-json line {line_number} must be valid UTF-8 JSON")
            continue
        if not isinstance(event, dict):
            errors.append(f"Cursor stream-json line {line_number} must contain a JSON object")
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            init_events.append(event)
    if len(init_events) != 1:
        errors.append("Cursor stream-json must contain exactly one system/init event")
        return None, errors
    init_event = init_events[0]
    actual_model = str(init_event.get("model", "")).strip()
    if not actual_model or len(actual_model) > 200 or "\x00" in actual_model:
        errors.append("Cursor system/init event needs one bounded non-NUL model value")
    elif expected_display_name and actual_model != expected_display_name:
        errors.append("actual Cursor model does not match the verified requested catalog entry")
    session_id = str(init_event.get("session_id", "")).strip()
    if not session_id or len(session_id) > 200 or "\x00" in session_id:
        errors.append("Cursor system/init event needs one bounded non-NUL session id")
    elif expected_session_id and session_id != expected_session_id:
        errors.append("Cursor system/init session id does not match the launched runtime session")
    if errors:
        return None, errors
    sanitized_init = {
        "type": "system",
        "subtype": "init",
        "model": actual_model,
        "requested_selector": selector,
        "session_correlated": True,
    }
    record = {
        "kind": "cursor_stream_model_attestation",
        "status": "verified",
        "captured_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source_format": "cursor_stream_json",
        "requested_selector": selector,
        "expected_display_name": expected_display_name,
        "actual_model": actual_model,
        "session_correlated": True,
        "catalog_entry_sha256": str(evidence.get("entry_sha256", "")),
        "sanitized_init_sha256": _canonical_sha256(sanitized_init),
    }
    return record, []


def capture_cursor_stream_invocation_session(
    stream_path: Path,
    evidence: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Capture a digest-only Cursor session binding from launched stream output."""
    if not stream_path.is_file():
        return None, ["launched private Cursor stream-json output is missing"]
    try:
        raw_stream = stream_path.read_bytes()
    except OSError:
        return None, ["launched private Cursor stream-json output is unreadable"]
    if not raw_stream or len(raw_stream) > MAX_CURSOR_STREAM_BYTES:
        return None, ["launched private Cursor stream-json output must be between 1 byte and 4 MiB"]
    session_ids: list[str] = []
    for raw_line in raw_stream.splitlines():
        if not raw_line.strip() or len(raw_line) > MAX_CURSOR_STREAM_LINE_BYTES:
            continue
        try:
            event = json.loads(raw_line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if (
            isinstance(event, dict)
            and event.get("type") == "system"
            and event.get("subtype") == "init"
        ):
            session_ids.append(str(event.get("session_id", "")).strip())
    if len(session_ids) != 1:
        return None, ["launched Cursor stream-json must contain exactly one system/init event"]
    session_id = session_ids[0]
    record, errors = attest_cursor_stream_model(
        stream_path,
        evidence,
        expected_session_id=session_id,
    )
    if errors or record is None:
        return None, errors
    record = dict(record)
    record["cursor_session_sha256"] = hashlib.sha256(session_id.encode()).hexdigest()
    record["session_captured_from_launched_stream"] = True
    return record, []


def validate_committed_role_contract(repo_root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate the committed contract against canonical fail-closed intent."""
    path = repo_root / ".speculoos" / "role-models.yaml"
    if not path.is_file():
        return None, ["committed role model contract is missing"]
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return None, ["committed role model contract must be readable YAML"]
    if not isinstance(payload, dict):
        return None, ["committed role model contract must be a mapping"]
    errors: list[str] = []
    roles = payload.get("roles")
    if not isinstance(roles, dict):
        return payload, ["committed role model contract needs roles mapping"]
    for role, expected in canonical_role_bindings("tmux").items():
        configured = roles.get(role)
        if not isinstance(configured, dict):
            errors.append(f"committed role model contract needs {role}")
            continue
        actual = RoleBinding(
            role=role,
            model=dict(configured.get("model")) if isinstance(configured.get("model"), dict) else {},
            session_backend=str(configured.get("session_backend", "")),
            policy_ref=str(configured.get("policy_ref")) if configured.get("policy_ref") else None,
        )
        try:
            reject_mismatch(expected, actual)
        except ValueError:
            errors.append(f"committed {role} binding does not match canonical policy")
    execution = payload.get("execution")
    if not isinstance(execution, dict) or execution.get("cursor_catalog_verification") != "required":
        errors.append("committed role model contract must require Cursor catalog verification")
    return payload, errors


def requires_pullfrog_review(repo_root: Path) -> bool:
    """A worktree edit or deletion cannot retire a committed Pullfrog requirement."""
    relative = ".speculoos/manifest.yaml"
    from .git_safety import scrubbed_git_environment

    path = repo_root / relative
    if path.is_symlink():
        raise ValueError("review manifest must be a regular file")
    candidates = [path.read_bytes()] if path.exists() else []
    # Legacy consumers also use this API outside a Git checkout.
    if (repo_root / ".git").exists():
        tracked = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(repo_root), "ls-tree", "-z", "HEAD", "--", relative],
            check=False, capture_output=True, env=scrubbed_git_environment(),
        )
        if tracked.returncode:
            raise ValueError("could not inspect committed review policy")
        if tracked.stdout:
            blob = subprocess.run(
                ["git", "--no-replace-objects", "-C", str(repo_root), "cat-file", "blob", tracked.stdout.split()[2].decode("ascii")],
                check=False, capture_output=True, env=scrubbed_git_environment(),
            )
            if blob.returncode or not tracked.stdout.startswith((b"100644 blob ", b"100755 blob ")):
                raise ValueError("could not read committed review policy")
            candidates.append(blob.stdout)
    for raw in candidates:
        manifest = yaml.safe_load(raw)
        if not isinstance(manifest, dict):
            raise ValueError("invalid review manifest")
        policy = manifest.get("review_policy", {})
        if not isinstance(policy, dict):
            raise ValueError("invalid review policy")
        primary = policy.get("pullfrog_review")
        group = policy.get("required_pr_review")
        actor = manifest.get("actor_policy")
        if (
            (isinstance(primary, dict) and primary.get("policy") == "primary")
            or (isinstance(group, dict) and isinstance(group.get("primary"), list)
                and "pullfrog_review" in group["primary"])
            or (isinstance(actor, dict) and actor.get("review_actor") == "pullfrog_review")
        ):
            return True
    return False


def validate_mergeguez_review_policy(repo_root: Path, binding: RoleBinding) -> list[str]:
    """Bind review_model to the existing manifest policy, never a second reviewer route."""
    try:
        pullfrog_required = requires_pullfrog_review(repo_root)
    except (OSError, ValueError, yaml.YAMLError):
        return ["manifest review policy is unreadable"]
    errors = validate_role_binding(binding)
    path = repo_root / ".speculoos" / "manifest.yaml"
    try:
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return errors + ["manifest review policy is unreadable"]
    if not isinstance(manifest, dict):
        return errors + ["manifest review policy must be a mapping"]
    review_policy = manifest.get("review_policy")
    mergeguez = review_policy.get("mergeguez_review") if isinstance(review_policy, dict) else None
    required = review_policy.get("required_pr_review") if isinstance(review_policy, dict) else None
    primary = required.get("primary") if isinstance(required, dict) else None
    if pullfrog_required or not isinstance(mergeguez, dict) or mergeguez.get("policy") != "primary":
        errors.append("legacy Mergeguez review adapter is disabled unless the manifest explicitly opts in as primary")
    if pullfrog_required or not isinstance(primary, list) or primary != ["mergeguez_review"]:
        errors.append("legacy Mergeguez request adapter cannot satisfy the current required review policy")
    return errors
