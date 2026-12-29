"""Read-only validation for committed Speculoos artifacts."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .reporting import emit_report
from .status import collect_status
from .task_contracts import PARALLEL_CLAIM_FIELDS, validate_task_contract_claims

SUPPORTED_KINDS = (
    "fresque",
    "croquis",
    "embranchements",
    "feuilleton",
    "ritournelle",
    "loupe",
    "epingles",
    "fil_ariane",
    "moulinette",
)
SUPPORTED_SCHEMA_VERSIONS = {"0.1"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
OWNER_SESSION_RE = re.compile(r"^openclaw-session:[A-Za-z0-9._-]+$")
SAFE_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]*$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
PRIVATE_REF_RE = re.compile(
    r"^openclaw-private://[A-Za-z0-9][A-Za-z0-9._-]*"
    r"(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*$"
)
WINDOWS_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")
SECRET_RE = re.compile(
    r"(BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY|"
    r"\bsk-[A-Za-z0-9_-]{8,}|"
    r"\bgh[pousr]_[A-Za-z0-9_]{8,}|"
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|"
    r"\bAIza[0-9A-Za-z_-]{35}\b|"
    r"\bxox[baprs]-[A-Za-z0-9-]{8,}|"
    r"\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret)\s*[:=]|"
    r"\bSecretRef\b)",
    re.IGNORECASE,
)

QUESTION_STATUSES = {"open", "answered", "deferred", "obsolete"}
READY_STATUSES = {"blocked", "ready", "not_evaluated"}
SAFE_CONVERSATION_OWNERS = {"openclaw", "cli", "plancha-ui"}
UNSAFE_KEYS = {
    "access_token",
    "api_key",
    "authorization",
    "client_secret",
    "db_path",
    "executor_log",
    "executor_logs",
    "host_path",
    "local_path",
    "model_output",
    "passphrase",
    "password",
    "private_key",
    "prompt",
    "prompts",
    "raw_model_output",
    "raw_prompt",
    "raw_transcript",
    "refresh_token",
    "secret",
    "secret_ref",
    "secretref",
    "sqlite_path",
    "stderr",
    "stdout",
    "token",
    "tokens",
    "transcript",
}
SAFE_KEY_EXCEPTIONS = {"private_transcript_ref", "transcript_ref", "transcript_sha256"}
FRESQUE_FIELDS = (
    "objective",
    "context",
    "assumptions",
    "questions",
    "answers",
    "decisions",
    "risks",
    "acceptance_criteria",
    "allowed_paths",
    "blocked_paths",
    "validation",
    "artifacts_to_create",
    "tasks",
    "ready_state",
)
CROQUIS_FIELDS = (
    "objective",
    "target_paths",
    "read_paths",
    "acceptance_criteria",
    "implementation_steps",
    "validation",
    "risk_notes",
    "ready_state",
)
EMBRANCHEMENTS_FIELDS = (
    "strategy",
    "base_branch",
    "target_branch",
    "worktree_policy",
    "carry_uncommitted",
    "cleanup_policy",
    "release_flow",
)
LOUPE_FIELDS = (
    "objective",
    "review_target",
    "categories",
    "severity_levels",
    "findings",
    "selected_epingles",
    "fix_handoff",
    "verification",
    "verification_state",
    "ready_state",
)
EPINGLES_FIELDS = (
    "source_loupe",
    "findings",
    "verification",
    "ready_state",
)
FIL_ARIANE_FIELDS = (
    "trail",
    "ready_state",
)
MOULINETTE_FIELDS = (
    "objective",
    "source_artifacts",
    "fix_targets",
    "allowed_paths",
    "validation",
    "shell_policy",
    "limits",
    "stop_conditions",
    "profiles",
    "ready_state",
)
FEUILLETON_FIELDS = (
    "objective",
    "episodes",
    "carry_forward",
    "adaptation_history",
    "artifacts_to_create",
    "ready_state",
)
RITOURNELLE_FIELDS = (
    "source",
    "task_contracts",
    "journal",
    "ready_state",
)
LOUPE_TARGET_KINDS = {"diff", "branch", "pull_request", "commit_range", "paths"}
LOUPE_FINDING_CATEGORIES = {"bug", "performance", "security", "clarity", "maintainability"}
LOUPE_FINDING_SEVERITIES = {"blocker", "high", "medium", "low", "info"}
LOUPE_FINDING_STATUSES = {"open", "selected", "resolved", "outdated", "accepted-risk", "still-failing"}
LOUPE_HANDOFF_STATUSES = {"not_selected", "selected", "handoff_ready", "handoff_blocked"}
LOUPE_VERIFICATION_STATUSES = {"not_evaluated", "blocked", "passed", "failed"}
EPINGLE_STATUSES = LOUPE_FINDING_STATUSES | {"selected-for-fix", "fixed-pending-verify"}
EPINGLE_SOURCE_KINDS = {"loupe", "review", "mergeguez_review", "manual"}
FIL_ARIANE_ENTRY_KINDS = {"artifact", "pull_request", "review", "validation", "decision", "private_ref", "run"}
FIL_ARIANE_ENTRY_STATUSES = {"current", "superseded", "resolved", "failed", "pending"}
FIL_ARIANE_RUN_STATUSES = {"failed", "not_started", "out_of_scope", "succeeded", "timed_out"}
FIL_ARIANE_RESUMABLE_RUN_STATUSES = {"failed", "not_started", "out_of_scope", "timed_out"}
FIL_ARIANE_RUN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
FIL_ARIANE_WORKFLOW_TRANSITIONS = {"reprise-verify"}
FIL_ARIANE_REPRISE_VERIFY_OUTCOMES = {
    "fixed-pending-verify",
    "resolved",
    "accepted-risk",
    "still-failing",
}
FIL_ARIANE_REPRISE_VERIFY_FIELDS = {
    "workflow_transition",
    "finding_ids",
    "requested_outcome",
    "target_head_sha",
    "compagnon",
    "mode",
    "validation_sha256",
    "evidence_ref",
}
MOULINETTE_SOURCE_KINDS = {"fresque", "croquis", "feuilleton", "loupe"}
MOULINETTE_SHELL_POLICIES = {"argv_only_no_shell", "no_shell", "manual_only"}
RUNTIME_GATE_STEPS = {
    "orchestration",
    "planning",
    "critique",
    "review",
    "verification",
    "summarization",
    "implementation_handoff",
    "fallback",
}
RUNTIME_GATE_MODES = {
    "review",
    "planning",
    "implementation_handoff",
    "validation",
    "review_fix",
    "fallback",
}
FEUILLETON_EPISODE_STATUSES = {"planned", "in_progress", "blocked", "completed", "skipped"}
FEUILLETON_EXECUTABLE_STATUSES = {"planned", "in_progress"}
FEUILLETON_TERMINAL_STATUSES = {"completed", "skipped"}
FEUILLETON_FEATURE_STRATEGIES = {"feature_branch", "new-worktree"}
RITOURNELLE_STATUSES = {"initialized"}
RITOURNELLE_JOURNAL_KIND = "ritournelle_private_journal"


def is_safe_branch_alias(value: object) -> bool:
    """Return whether a branch name satisfies bounded Git branch-ref rules."""

    text = _text(value)
    components = text.split("/") if text else []
    return bool(
        text
        and SAFE_ALIAS_RE.fullmatch(text)
        and text != "@"
        and not text.startswith(("-", ".", "/"))
        and not text.endswith((".", "/"))
        and not any(token in text for token in ("..", "@{", "//", ":"))
        and all(
            component
            and not component.startswith(".")
            and not component.endswith(".lock")
            for component in components
        )
    )


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _key_name(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def _is_url(value: str) -> bool:
    return value.startswith(("http://", "https://"))


def is_private_ref(value: object) -> bool:
    """Accept only bounded, opaque private-reference aliases without traversal."""

    if not isinstance(value, str):
        return False
    text = value.strip()
    return (
        len(text) <= 500
        and ".." not in text
        and PRIVATE_REF_RE.fullmatch(text) is not None
    )


def _is_private_ref(value: str) -> bool:
    return is_private_ref(value)


def _is_host_path(value: str) -> bool:
    text = value.strip()
    if not text or _is_url(text) or _is_private_ref(text):
        return False
    if text.startswith(("/", "~/", "\\\\")):
        return True
    return bool(WINDOWS_ABSOLUTE_RE.match(text))


def _is_local_sqlite(value: str) -> bool:
    text = value.strip().lower()
    return text.startswith("sqlite:///") or text.endswith((".sqlite", ".sqlite3"))


def _looks_like_path_field(key: object) -> bool:
    name = _key_name(key)
    return name in {
        "allowed_paths",
        "artifact_paths",
        "artifacts_to_create",
        "blocked_paths",
        "file",
        "files",
        "path",
        "paths",
    } or name.endswith(("_file", "_files", "_path", "_paths"))


def _validate_repo_path(value: object, label: str, blockers: list[str]) -> None:
    text = _text(value)
    if not text or _is_url(text) or _is_private_ref(text):
        return
    if text.lower().startswith("openclaw-private:"):
        blockers.append(f"{label} must be a sanitized openclaw-private reference")
        return
    if _is_host_path(text):
        blockers.append(f"{label} must be a relative repo path, not a host path")
        return
    path = PurePosixPath(text)
    if path.is_absolute() or text == ".." or text.startswith("../") or "/../" in text:
        blockers.append(f"{label} must stay inside the repository")


def _validate_path_value(value: object, label: str, blockers: list[str]) -> None:
    if isinstance(value, str):
        _validate_repo_path(value, label, blockers)
        return
    if isinstance(value, list):
        for index, item in enumerate(value, start=1):
            _validate_path_value(item, f"{label}[{index}]", blockers)
        return
    if isinstance(value, dict):
        for key in ("path", "file"):
            if key in value:
                _validate_repo_path(value[key], f"{label}.{key}", blockers)


def _scan_safety(value: object, path: str, blockers: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_name = _key_name(key)
            child_path = f"{path}.{key}" if path else str(key)
            if key_name not in SAFE_KEY_EXCEPTIONS:
                if key_name in UNSAFE_KEYS or key_name.endswith(("_token", "_secret", "_api_key")):
                    blockers.append(f"{child_path} must not embed raw private content or credentials")
            if _looks_like_path_field(key):
                _validate_path_value(item, child_path, blockers)
            _scan_safety(item, child_path, blockers)
        return
    if isinstance(value, list):
        for index, item in enumerate(value, start=1):
            _scan_safety(item, f"{path}[{index}]", blockers)
        return
    if isinstance(value, str):
        if SECRET_RE.search(value):
            blockers.append(f"{path} contains secret-like content")
        if _is_host_path(value):
            blockers.append(f"{path} contains a host-local path")
        if _is_local_sqlite(value):
            blockers.append(f"{path} contains a local SQLite path")


def _load_yaml(path: Path) -> tuple[dict[str, Any] | None, list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    if not path.exists():
        message = f"missing artifact file: {path}"
        return None, [message], [_check("artifact_file", "blocked", message)]
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        message = f"cannot read artifact file {path}: {exc}"
        return None, [message], [_check("artifact_file", "blocked", message)]
    except yaml.YAMLError as exc:
        message = f"invalid artifact YAML: {exc}"
        return None, [message], [_check("artifact_yaml", "blocked", str(exc))]
    if not isinstance(payload, dict):
        message = "artifact YAML must contain a mapping"
        return None, [message], [_check("artifact_mapping", "blocked", message)]
    checks.append(_check("artifact_file", "passed", str(path)))
    checks.append(_check("artifact_mapping", "passed", "mapping"))
    return payload, blockers, checks


def _validate_required_fields(
    data: dict[str, Any],
    fields: tuple[str, ...],
    context: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    missing = [field for field in fields if field not in data]
    status = "passed" if not missing else "blocked"
    detail = " ".join(missing) if missing else "all required fields present"
    checks.append(_check(f"{context}_required_fields", status, detail))
    for field in missing:
        blockers.append(f"{context} artifact is missing required field {field}")


def _validate_slug(value: object, label: str, blockers: list[str], checks: list[dict[str, str]]) -> None:
    text = _text(value)
    if ID_RE.fullmatch(text):
        checks.append(_check(label, "passed", text))
    else:
        blockers.append(f"{label} must be a non-empty slug-safe id")
        checks.append(_check(label, "blocked", text or "missing"))


def _validate_orchestration(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        blockers.append("orchestration must be an object")
        checks.append(_check("artifact_orchestration", "blocked", "not object"))
        return
    checks.append(_check("artifact_orchestration", "passed", "present"))
    workflow_owner = _text(value.get("workflow_owner"))
    if workflow_owner != "speculoos":
        blockers.append("orchestration.workflow_owner must be speculoos")
        checks.append(_check("artifact_workflow_owner", "blocked", workflow_owner or "missing"))
    else:
        checks.append(_check("artifact_workflow_owner", "passed", workflow_owner))

    owner_value: object | None = None
    owner_count = 0
    if "conversation_owner" in value:
        raw_owner = value.get("conversation_owner")
        if isinstance(raw_owner, list):
            owner_count += len(raw_owner)
            owner_value = raw_owner[0] if len(raw_owner) == 1 else None
        else:
            owner_count += 1
            owner_value = raw_owner
    if "conversation_owners" in value:
        raw_owners = value.get("conversation_owners")
        if isinstance(raw_owners, list):
            owner_count += len(raw_owners)
            owner_value = raw_owners[0] if len(raw_owners) == 1 and owner_value is None else owner_value
        else:
            owner_count += 1
            owner_value = raw_owners if owner_value is None else owner_value
    owner_text = _text(owner_value)
    owner_is_safe = owner_text in SAFE_CONVERSATION_OWNERS or bool(OWNER_SESSION_RE.fullmatch(owner_text))
    if owner_count != 1 or not owner_is_safe:
        blockers.append("orchestration must declare exactly one safe conversation_owner")
        checks.append(_check("artifact_conversation_owner", "blocked", owner_text or "missing"))
    else:
        checks.append(_check("artifact_conversation_owner", "passed", owner_text))

    adapter = _text(value.get("agent_adapter"))
    if adapter and not SAFE_ALIAS_RE.fullmatch(adapter):
        blockers.append("orchestration.agent_adapter must be a safe adapter alias")
        checks.append(_check("artifact_agent_adapter", "blocked", adapter))
    elif adapter:
        checks.append(_check("artifact_agent_adapter", "passed", adapter))

    model_profile = _text(value.get("model_profile"))
    if model_profile:
        if "://" in model_profile or "@" in model_profile or not SAFE_ALIAS_RE.fullmatch(model_profile):
            blockers.append("orchestration.model_profile must be a safe route/profile alias")
            checks.append(_check("artifact_model_profile", "blocked", model_profile))
        else:
            checks.append(_check("artifact_model_profile", "passed", model_profile))


def _iter_fil_ariane_refs(value: object, blockers: list[str]) -> list[object]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        refs = value.get("refs")
        if refs is None:
            return [value]
        if isinstance(refs, list):
            return refs
    blockers.append("fil_ariane must be a ref object, refs object, or list")
    return []


def _validate_ref_string(value: object, label: str, blockers: list[str]) -> None:
    text = _text(value)
    if not text:
        blockers.append(f"{label} must not be empty")
        return
    if _is_url(text) or _is_private_ref(text):
        return
    if text.lower().startswith("openclaw-private:"):
        blockers.append(f"{label} must be a sanitized openclaw-private reference")
        return
    _validate_repo_path(text, label, blockers)


def _validate_fil_ariane(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    refs = _iter_fil_ariane_refs(value, blockers)
    for index, ref in enumerate(refs, start=1):
        label = f"fil_ariane[{index}]"
        if isinstance(ref, str):
            _validate_ref_string(ref, label, blockers)
            continue
        if not isinstance(ref, dict):
            blockers.append(f"{label} must be a string or object")
            continue
        if "private_transcript_ref" in ref and not _is_private_ref(_text(ref.get("private_transcript_ref"))):
            blockers.append(f"{label}.private_transcript_ref must use openclaw-private://")
        for key in ("ref", "path", "url"):
            if key in ref:
                _validate_ref_string(ref[key], f"{label}.{key}", blockers)
        if "transcript_sha256" in ref and not HEX64_RE.fullmatch(_text(ref.get("transcript_sha256"))):
            blockers.append(f"{label}.transcript_sha256 must be a 64-character lowercase hex digest")
    if value is not None:
        status = "passed" if len(blockers) == starting_blockers else "blocked"
        checks.append(_check("artifact_fil_ariane", status, str(len(refs))))


def _validate_questions(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    questions = data.get("questions")
    answers = data.get("answers")
    question_ids: set[str] = set()
    if not isinstance(questions, list):
        blockers.append("questions must be a list")
        checks.append(_check("artifact_questions", "blocked", "not list"))
    else:
        for index, question in enumerate(questions, start=1):
            if not isinstance(question, dict):
                blockers.append(f"questions[{index}] must be an object")
                continue
            qid = _text(question.get("id"))
            if not ID_RE.fullmatch(qid):
                blockers.append(f"questions[{index}].id must be a slug-safe id")
            elif qid in question_ids:
                blockers.append(f"questions[{index}].id duplicates {qid}")
            else:
                question_ids.add(qid)
            for field in ("field", "reason", "required_for_ready", "status"):
                if field not in question:
                    blockers.append(f"questions[{index}] is missing {field}")
            if "required_for_ready" in question and not isinstance(question.get("required_for_ready"), bool):
                blockers.append(f"questions[{index}].required_for_ready must be boolean")
            status = _text(question.get("status"))
            if status and status not in QUESTION_STATUSES:
                blockers.append(f"questions[{index}].status must be one of {sorted(QUESTION_STATUSES)}")
        checks.append(_check("artifact_questions", "passed" if question_ids else "blocked", str(len(question_ids))))

    if not isinstance(answers, dict):
        blockers.append("answers must be an object keyed by question id")
        checks.append(_check("artifact_answers", "blocked", "not object"))
        return
    for key, answer in answers.items():
        if str(key) not in question_ids:
            blockers.append(f"answers.{key} does not match a declared question id")
        if not isinstance(answer, dict):
            blockers.append(f"answers.{key} must be an object")
    checks.append(_check("artifact_answers", "passed" if isinstance(answers, dict) else "blocked", str(len(answers))))


def _validate_ready_state(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if not isinstance(value, dict):
        blockers.append("ready_state must be an object")
        checks.append(_check("artifact_ready_state", "blocked", "not object"))
        return
    status = _text(value.get("status"))
    if status not in READY_STATUSES:
        blockers.append("ready_state.status must be blocked, ready, or not_evaluated")
        checks.append(_check("artifact_ready_state", "blocked", status or "missing"))
        return
    if status == "blocked" and not isinstance(value.get("missing"), list):
        blockers.append("ready_state.missing must be a list when ready_state.status is blocked")
        checks.append(_check("artifact_ready_state_missing", "blocked", "missing"))
    checks.append(_check("artifact_ready_state", "passed", status))


def _validate_fresque(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, FRESQUE_FIELDS, "fresque", blockers, checks)
    _validate_questions(data, blockers, checks)
    _validate_ready_state(data.get("ready_state"), blockers, checks)
    for key in ("allowed_paths", "blocked_paths", "artifacts_to_create"):
        _validate_path_value(data.get(key), key, blockers)


def _validate_croquis(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, CROQUIS_FIELDS, "croquis", blockers, checks)
    _validate_ready_state(data.get("ready_state"), blockers, checks)
    ready_state = data.get("ready_state")
    ready_status = _text(ready_state.get("status")) if isinstance(ready_state, dict) else ""
    for key in ("target_paths", "read_paths", "allowed_paths", "blocked_paths"):
        _validate_path_value(data.get(key), key, blockers)
    for key in ("acceptance_criteria", "implementation_steps", "validation"):
        value = data.get(key)
        if not isinstance(value, list):
            blockers.append(f"croquis.{key} must be a list")
            checks.append(_check(f"croquis_{key}", "blocked", "not list"))
        elif not value and ready_status != "blocked":
            blockers.append(f"croquis.{key} must be a non-empty list unless ready_state.status is blocked")
            checks.append(_check(f"croquis_{key}", "blocked", "missing"))
        else:
            checks.append(_check(f"croquis_{key}", "passed", str(len(value))))


def _release_value(flow: dict[str, Any], *keys: str) -> str:
    for key in keys:
        text = _text(flow.get(key))
        if text:
            return text
    return ""


def _validate_release_flow(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append("release_flow must be an object")
        checks.append(_check("artifact_release_flow", "blocked", "not object"))
        return
    feature_target = _release_value(value, "feature_pr_target", "feature_prs_target")
    release_target = _release_value(value, "release_pr_target", "release_prs_target", "promotion_pr_target")
    tag_source = _release_value(value, "tag_source", "tags_from", "release_tag_source")
    review_unit = _release_value(value, "review_unit", "code_review_unit")
    if feature_target != "dev":
        blockers.append("release_flow.feature_pr_target must be dev")
    if release_target != "main":
        blockers.append("release_flow.release_pr_target must be main")
    if tag_source != "main":
        blockers.append("release_flow.tag_source must be main")
    if review_unit not in {"pull_request", "pr", "github_pr"}:
        blockers.append("release_flow.review_unit must be pull_request")
    if value.get("worktree_review_unit") is True:
        blockers.append("release_flow.worktree_review_unit must not be true")
    detail = f"feature={feature_target or 'missing'} release={release_target or 'missing'} tags={tag_source or 'missing'}"
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("artifact_release_flow", status, detail))


def _validate_embranchements(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, EMBRANCHEMENTS_FIELDS, "embranchements", blockers, checks)
    _validate_release_flow(data.get("release_flow"), blockers, checks)


def _validate_loupe_review_target(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if not isinstance(value, dict):
        blockers.append("loupe.review_target must be an object")
        checks.append(_check("loupe_review_target", "blocked", "not object"))
        return
    target_kind = _text(value.get("kind"))
    if target_kind not in LOUPE_TARGET_KINDS:
        blockers.append(f"loupe.review_target.kind must be one of {sorted(LOUPE_TARGET_KINDS)}")
        checks.append(_check("loupe_review_target_kind", "blocked", target_kind or "missing"))
    else:
        checks.append(_check("loupe_review_target_kind", "passed", target_kind))
    paths = value.get("paths")
    if paths is not None:
        _validate_path_value(paths, "loupe.review_target.paths", blockers)
    evidence_refs = value.get("evidence_refs")
    if evidence_refs is not None:
        if not isinstance(evidence_refs, list):
            blockers.append("loupe.review_target.evidence_refs must be a list")
        else:
            for index, evidence_ref in enumerate(evidence_refs, start=1):
                _validate_ref_string(evidence_ref, f"loupe.review_target.evidence_refs[{index}]", blockers)
    has_ref = bool(_text(value.get("ref")) or _text(value.get("base_ref")) or _text(value.get("head_ref")))
    has_paths = isinstance(paths, list) and bool(paths)
    if not has_ref and not has_paths:
        blockers.append("loupe.review_target needs ref, base_ref/head_ref, or paths")
    checks.append(_check("loupe_review_target", "passed" if has_ref or has_paths else "blocked", target_kind or "missing"))


def _validate_allowed_values(
    values: object,
    allowed: set[str],
    label: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if not isinstance(values, list):
        blockers.append(f"{label} must be a list")
        checks.append(_check(label.replace(".", "_"), "blocked", "not list"))
        return
    invalid = [str(value) for value in values if _text(value) not in allowed]
    if invalid:
        blockers.append(f"{label} contains unsupported values: {', '.join(invalid)}")
        checks.append(_check(label.replace(".", "_"), "blocked", ", ".join(invalid)))
    else:
        checks.append(_check(label.replace(".", "_"), "passed", str(len(values))))


def _validate_loupe_findings(
    findings: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(findings, list):
        blockers.append("loupe.findings must be a list")
        checks.append(_check("loupe_findings", "blocked", "not list"))
        return
    finding_ids: set[str] = set()
    for index, finding in enumerate(findings, start=1):
        label = f"loupe.findings[{index}]"
        if not isinstance(finding, dict):
            blockers.append(f"{label} must be an object")
            continue
        finding_id = _text(finding.get("id"))
        if not ID_RE.fullmatch(finding_id):
            blockers.append(f"{label}.id must be a slug-safe id")
        elif finding_id in finding_ids:
            blockers.append(f"{label}.id duplicates {finding_id}")
        else:
            finding_ids.add(finding_id)
        category = _text(finding.get("category"))
        if category not in LOUPE_FINDING_CATEGORIES:
            blockers.append(f"{label}.category must be one of {sorted(LOUPE_FINDING_CATEGORIES)}")
        severity = _text(finding.get("severity"))
        if severity not in LOUPE_FINDING_SEVERITIES:
            blockers.append(f"{label}.severity must be one of {sorted(LOUPE_FINDING_SEVERITIES)}")
        status = _text(finding.get("status"))
        if status not in LOUPE_FINDING_STATUSES:
            blockers.append(f"{label}.status must be one of {sorted(LOUPE_FINDING_STATUSES)}")
        if not _text(finding.get("summary")):
            blockers.append(f"{label}.summary must not be empty")
        if "affected_paths" in finding:
            _validate_path_value(finding.get("affected_paths"), f"{label}.affected_paths", blockers)
        if "evidence_ref" in finding and finding.get("evidence_ref") is not None:
            _validate_ref_string(finding.get("evidence_ref"), f"{label}.evidence_ref", blockers)
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("loupe_findings", status, str(len(findings))))


def _validate_loupe_handoff(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if not isinstance(value, dict):
        blockers.append("loupe.fix_handoff must be an object")
        checks.append(_check("loupe_fix_handoff", "blocked", "not object"))
        return
    status = _text(value.get("status"))
    if status not in LOUPE_HANDOFF_STATUSES:
        blockers.append(f"loupe.fix_handoff.status must be one of {sorted(LOUPE_HANDOFF_STATUSES)}")
        checks.append(_check("loupe_fix_handoff", "blocked", status or "missing"))
    else:
        checks.append(_check("loupe_fix_handoff", "passed", status))
    selected = value.get("selected_findings")
    if selected is not None and not isinstance(selected, list):
        blockers.append("loupe.fix_handoff.selected_findings must be a list")


def _validate_loupe_verification_state(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if not isinstance(value, dict):
        blockers.append("loupe.verification_state must be an object")
        checks.append(_check("loupe_verification_state", "blocked", "not object"))
        return
    status = _text(value.get("status"))
    if status not in LOUPE_VERIFICATION_STATUSES:
        blockers.append(f"loupe.verification_state.status must be one of {sorted(LOUPE_VERIFICATION_STATUSES)}")
        checks.append(_check("loupe_verification_state", "blocked", status or "missing"))
    else:
        checks.append(_check("loupe_verification_state", "passed", status))
    if "findings" in value and not isinstance(value.get("findings"), list):
        blockers.append("loupe.verification_state.findings must be a list")


def _validate_loupe(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, LOUPE_FIELDS, "loupe", blockers, checks)
    _validate_loupe_review_target(data.get("review_target"), blockers, checks)
    _validate_allowed_values(data.get("categories"), LOUPE_FINDING_CATEGORIES, "loupe.categories", blockers, checks)
    _validate_allowed_values(
        data.get("severity_levels"),
        LOUPE_FINDING_SEVERITIES,
        "loupe.severity_levels",
        blockers,
        checks,
    )
    _validate_loupe_findings(data.get("findings"), blockers, checks)
    if not isinstance(data.get("selected_epingles"), list):
        blockers.append("loupe.selected_epingles must be a list")
        checks.append(_check("loupe_selected_epingles", "blocked", "not list"))
    else:
        checks.append(_check("loupe_selected_epingles", "passed", str(len(data.get("selected_epingles", [])))))
    _validate_loupe_handoff(data.get("fix_handoff"), blockers, checks)
    if not isinstance(data.get("verification"), list):
        blockers.append("loupe.verification must be a list")
        checks.append(_check("loupe_verification", "blocked", "not list"))
    else:
        checks.append(_check("loupe_verification", "passed", str(len(data.get("verification", [])))))
    _validate_loupe_verification_state(data.get("verification_state"), blockers, checks)
    _validate_ready_state(data.get("ready_state"), blockers, checks)


def _validate_epingles_source_loupe(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append("epingles.source_loupe must be an object")
        checks.append(_check("epingles_source_loupe", "blocked", "not object"))
        return
    source_kind = _text(value.get("kind")) or "loupe"
    if source_kind not in EPINGLE_SOURCE_KINDS:
        blockers.append(f"epingles.source_loupe.kind must be one of {sorted(EPINGLE_SOURCE_KINDS)}")
    for key in ("artifact", "ref", "review_target"):
        if key in value and value.get(key) is not None:
            _validate_ref_string(value.get(key), f"epingles.source_loupe.{key}", blockers)
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("epingles_source_loupe", status, source_kind))


def _validate_epingles_findings(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, list):
        blockers.append("epingles.findings must be a list")
        checks.append(_check("epingles_findings", "blocked", "not list"))
        return
    finding_ids: set[str] = set()
    for index, finding in enumerate(value, start=1):
        label = f"epingles.findings[{index}]"
        if not isinstance(finding, dict):
            blockers.append(f"{label} must be an object")
            continue
        for field in ("id", "source_finding_id", "category", "severity", "status", "summary"):
            if field not in finding:
                blockers.append(f"{label} is missing {field}")
        finding_id = _text(finding.get("id"))
        if not ID_RE.fullmatch(finding_id):
            blockers.append(f"{label}.id must be a slug-safe id")
        elif finding_id in finding_ids:
            blockers.append(f"{label}.id duplicates {finding_id}")
        else:
            finding_ids.add(finding_id)
        source_finding_id = _text(finding.get("source_finding_id"))
        if not ID_RE.fullmatch(source_finding_id):
            blockers.append(f"{label}.source_finding_id must be a slug-safe id")
        category = _text(finding.get("category"))
        if category not in LOUPE_FINDING_CATEGORIES:
            blockers.append(f"{label}.category must be one of {sorted(LOUPE_FINDING_CATEGORIES)}")
        severity = _text(finding.get("severity"))
        if severity not in LOUPE_FINDING_SEVERITIES:
            blockers.append(f"{label}.severity must be one of {sorted(LOUPE_FINDING_SEVERITIES)}")
        status = _text(finding.get("status"))
        if status not in EPINGLE_STATUSES:
            blockers.append(f"{label}.status must be one of {sorted(EPINGLE_STATUSES)}")
        if not _text(finding.get("summary")):
            blockers.append(f"{label}.summary must not be empty")
        if "selected_for_reprise" in finding and not isinstance(finding.get("selected_for_reprise"), bool):
            blockers.append(f"{label}.selected_for_reprise must be boolean")
        if "affected_paths" in finding:
            _validate_path_value(finding.get("affected_paths"), f"{label}.affected_paths", blockers)
        if "evidence_ref" in finding and finding.get("evidence_ref") is not None:
            _validate_ref_string(finding.get("evidence_ref"), f"{label}.evidence_ref", blockers)
        evidence_refs = finding.get("evidence_refs")
        if evidence_refs is not None:
            if not isinstance(evidence_refs, list):
                blockers.append(f"{label}.evidence_refs must be a list")
            else:
                for ref_index, evidence_ref in enumerate(evidence_refs, start=1):
                    _validate_ref_string(evidence_ref, f"{label}.evidence_refs[{ref_index}]", blockers)
        fil_ariane_refs = finding.get("fil_ariane_refs")
        if fil_ariane_refs is not None:
            if not isinstance(fil_ariane_refs, list):
                blockers.append(f"{label}.fil_ariane_refs must be a list")
            else:
                for ref_index, fil_ariane_ref in enumerate(fil_ariane_refs, start=1):
                    _validate_ref_string(fil_ariane_ref, f"{label}.fil_ariane_refs[{ref_index}]", blockers)
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("epingles_findings", status, str(len(value))))


def _validate_epingles(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, EPINGLES_FIELDS, "epingles", blockers, checks)
    _validate_epingles_source_loupe(data.get("source_loupe"), blockers, checks)
    _validate_epingles_findings(data.get("findings"), blockers, checks)
    if not isinstance(data.get("verification"), list):
        blockers.append("epingles.verification must be a list")
        checks.append(_check("epingles_verification", "blocked", "not list"))
    else:
        checks.append(_check("epingles_verification", "passed", str(len(data.get("verification", [])))))
    _validate_ready_state(data.get("ready_state"), blockers, checks)


def _validate_reprise_verify_metadata(
    value: object,
    label: str,
    run_status: str,
    entry_ref: str,
    blockers: list[str],
    *,
    require_binding: bool,
) -> None:
    if not isinstance(value, dict):
        blockers.append(f"{label} must be an object")
        return
    required_fields = set(FIL_ARIANE_REPRISE_VERIFY_FIELDS)
    if not require_binding:
        required_fields.difference_update({"validation_sha256", "evidence_ref"})
    missing_fields = sorted(required_fields.difference(value))
    if missing_fields:
        blockers.append(
            f"{label} is missing {', '.join(missing_fields)}"
        )
    unsupported_fields = sorted(set(value).difference(FIL_ARIANE_REPRISE_VERIFY_FIELDS))
    if unsupported_fields:
        blockers.append(
            f"{label} has unsupported fields: {', '.join(unsupported_fields)}"
        )

    workflow_transition = _text(value.get("workflow_transition"))
    if workflow_transition != "reprise-verify":
        blockers.append(f"{label}.workflow_transition must be reprise-verify")
    finding_ids = value.get("finding_ids")
    if (
        not isinstance(finding_ids, list)
        or not finding_ids
        or not all(isinstance(finding_id, str) for finding_id in finding_ids)
    ):
        blockers.append(f"{label}.finding_ids must be a non-empty list")
    else:
        normalized_finding_ids = [finding_id.strip() for finding_id in finding_ids]
        if any(not ID_RE.fullmatch(finding_id) for finding_id in normalized_finding_ids):
            blockers.append(f"{label}.finding_ids must contain only slug-safe ids")
        if len(set(normalized_finding_ids)) != len(normalized_finding_ids):
            blockers.append(f"{label}.finding_ids must not contain duplicates")

    requested_outcome = _text(value.get("requested_outcome"))
    if requested_outcome not in FIL_ARIANE_REPRISE_VERIFY_OUTCOMES:
        blockers.append(
            f"{label}.requested_outcome must be one of "
            f"{sorted(FIL_ARIANE_REPRISE_VERIFY_OUTCOMES)}"
        )
    if not HEX40_RE.fullmatch(_text(value.get("target_head_sha"))):
        blockers.append(f"{label}.target_head_sha must be a 40-character lowercase hex SHA")
    compagnon_value = value.get("compagnon")
    compagnon = compagnon_value.strip() if isinstance(compagnon_value, str) else ""
    if not compagnon or not SAFE_ALIAS_RE.fullmatch(compagnon) or "://" in compagnon:
        blockers.append(f"{label}.compagnon must be a safe alias")
    if value.get("mode") != "validation":
        blockers.append(f"{label}.mode must be validation")

    validation_sha256 = value.get("validation_sha256")
    validate_digest = require_binding or "validation_sha256" in value
    if validate_digest and not HEX64_RE.fullmatch(_text(validation_sha256)):
        blockers.append(
            f"{label}.validation_sha256 must be a 64-character lowercase hex digest"
        )
    evidence_ref = value.get("evidence_ref")
    validate_evidence_ref = require_binding or "evidence_ref" in value
    if validate_evidence_ref and not _is_private_ref(_text(evidence_ref)):
        blockers.append(f"{label}.evidence_ref must use openclaw-private://")
    elif validate_evidence_ref and _text(evidence_ref) != entry_ref:
        blockers.append(f"{label}.evidence_ref must match the run entry ref")

    allowed_statuses = {
        "resolved": {"succeeded"},
        "fixed-pending-verify": {"succeeded"},
        "still-failing": {"failed"},
        "accepted-risk": {"succeeded", "failed"},
    }.get(requested_outcome, set())
    if run_status and run_status not in allowed_statuses:
        blockers.append(
            f"{label} run_status {run_status} conflicts with requested_outcome "
            f"{requested_outcome or 'missing'}"
        )


def _validate_fil_ariane_trail(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, list):
        blockers.append("fil_ariane.trail must be a list")
        checks.append(_check("fil_ariane_trail", "blocked", "not list"))
        return
    entry_ids: set[str] = set()
    for index, entry in enumerate(value, start=1):
        label = f"fil_ariane.trail[{index}]"
        if not isinstance(entry, dict):
            blockers.append(f"{label} must be an object")
            continue
        for field in ("id", "kind", "ref", "summary", "status"):
            if field not in entry:
                blockers.append(f"{label} is missing {field}")
        entry_id = _text(entry.get("id"))
        if not ID_RE.fullmatch(entry_id):
            blockers.append(f"{label}.id must be a slug-safe id")
        elif entry_id in entry_ids:
            blockers.append(f"{label}.id duplicates {entry_id}")
        else:
            entry_ids.add(entry_id)
        kind = _text(entry.get("kind"))
        if kind not in FIL_ARIANE_ENTRY_KINDS:
            blockers.append(f"{label}.kind must be one of {sorted(FIL_ARIANE_ENTRY_KINDS)}")
        ref = _text(entry.get("ref"))
        if kind in {"private_ref", "run"} and not _is_private_ref(ref):
            blockers.append(f"{label}.ref must use openclaw-private:// when kind is {kind}")
        else:
            _validate_ref_string(ref, f"{label}.ref", blockers)
        if not _text(entry.get("summary")):
            blockers.append(f"{label}.summary must not be empty")
        status = _text(entry.get("status"))
        if status not in FIL_ARIANE_ENTRY_STATUSES:
            blockers.append(f"{label}.status must be one of {sorted(FIL_ARIANE_ENTRY_STATUSES)}")
        if "sha256" in entry and not HEX64_RE.fullmatch(_text(entry.get("sha256"))):
            blockers.append(f"{label}.sha256 must be a 64-character lowercase hex digest")
        if kind == "run":
            if not HEX64_RE.fullmatch(_text(entry.get("sha256"))):
                blockers.append(f"{label}.sha256 is required for run entries")
            if entry.get("source_kind") != "speculoos.cockpit-run":
                blockers.append(f"{label}.source_kind must be speculoos.cockpit-run")
            if entry.get("source_schema_version") != "0.2":
                blockers.append(f"{label}.source_schema_version must be 0.2")
            run_id = _text(entry.get("run_id"))
            if not FIL_ARIANE_RUN_ID_RE.fullmatch(run_id):
                blockers.append(f"{label}.run_id must be a lowercase run-id slug")
            attempt = entry.get("attempt")
            _validate_positive_int(attempt, f"{label}.attempt", blockers)
            run_status = _text(entry.get("run_status"))
            if run_status not in FIL_ARIANE_RUN_STATUSES:
                blockers.append(f"{label}.run_status must be one of {sorted(FIL_ARIANE_RUN_STATUSES)}")
            resumable = entry.get("resumable")
            if not isinstance(resumable, bool):
                blockers.append(f"{label}.resumable must be boolean")
            elif run_status in FIL_ARIANE_RUN_STATUSES and resumable != (
                run_status in FIL_ARIANE_RESUMABLE_RUN_STATUSES
            ):
                blockers.append(f"{label}.resumable conflicts with run_status")
            expected_entry_status = "current" if run_status == "succeeded" else "failed"
            if run_status in FIL_ARIANE_RUN_STATUSES and status != expected_entry_status:
                blockers.append(f"{label}.status conflicts with run_status")
            executor = _text(entry.get("executor"))
            if not executor or not SAFE_ALIAS_RE.fullmatch(executor) or "://" in executor:
                blockers.append(f"{label}.executor must be a safe alias")
            resume_from_run = entry.get("resume_from_run")
            if resume_from_run is not None:
                resume_id = _text(resume_from_run)
                if not FIL_ARIANE_RUN_ID_RE.fullmatch(resume_id):
                    blockers.append(f"{label}.resume_from_run must be a lowercase run-id slug")
                if resume_id == run_id:
                    blockers.append(f"{label}.resume_from_run must differ from run_id")
                if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt < 2:
                    blockers.append(f"{label}.attempt must be at least 2 when resume_from_run is set")
            elif isinstance(attempt, int) and not isinstance(attempt, bool) and attempt != 1:
                blockers.append(f"{label}.attempt must be 1 without resume_from_run")

            has_reprise_verify = "reprise_verify" in entry
            reprise_verify = entry.get("reprise_verify")
            if has_reprise_verify:
                _validate_reprise_verify_metadata(
                    reprise_verify,
                    f"{label}.reprise_verify",
                    run_status,
                    ref,
                    blockers,
                    require_binding=True,
                )

            # Backward compatibility for already emitted schema-0.1 transition entries:
            # the explicit workflow discriminator alone activates the legacy shape.
            legacy_field_names = FIL_ARIANE_REPRISE_VERIFY_FIELDS.intersection(entry)
            if has_reprise_verify and legacy_field_names:
                blockers.append(
                    f"{label} must not combine nested reprise_verify with "
                    "legacy top-level Reprise metadata"
                )
            elif "workflow_transition" in entry:
                legacy_fields = {
                    field: entry.get(field)
                    for field in legacy_field_names
                }
                _validate_reprise_verify_metadata(
                    legacy_fields,
                    label,
                    run_status,
                    ref,
                    blockers,
                    require_binding=False,
                )
            elif {
                "finding_ids",
                "requested_outcome",
                "target_head_sha",
            }.intersection(entry):
                blockers.append(
                    f"{label} has Reprise metadata without workflow_transition"
                )
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("fil_ariane_trail", status, str(len(value))))


def _validate_fil_ariane_artifact(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, FIL_ARIANE_FIELDS, "fil_ariane", blockers, checks)
    _validate_fil_ariane_trail(data.get("trail"), blockers, checks)
    _validate_ready_state(data.get("ready_state"), blockers, checks)


def _validate_positive_int(value: object, label: str, blockers: list[str]) -> None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        blockers.append(f"{label} must be a positive integer")
        return
    if parsed <= 0:
        blockers.append(f"{label} must be a positive integer")


def _validate_moulinette_source_artifacts(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if not isinstance(value, list):
        blockers.append("moulinette.source_artifacts must be a list")
        checks.append(_check("moulinette_source_artifacts", "blocked", "not list"))
        return
    seen_source = False
    for index, item in enumerate(value, start=1):
        label = f"moulinette.source_artifacts[{index}]"
        if not isinstance(item, dict):
            blockers.append(f"{label} must be an object")
            continue
        kind = _text(item.get("kind"))
        if kind not in MOULINETTE_SOURCE_KINDS:
            blockers.append(f"{label}.kind must be one of {sorted(MOULINETTE_SOURCE_KINDS)}")
        else:
            seen_source = True
        if "path" in item:
            _validate_repo_path(item.get("path"), f"{label}.path", blockers)
        elif "ref" in item:
            _validate_ref_string(item.get("ref"), f"{label}.ref", blockers)
        else:
            blockers.append(f"{label} needs path or ref")
        ready_state = item.get("ready_state")
        if ready_state is not None and _text(ready_state) != "ready":
            blockers.append(f"{label}.ready_state must be ready when present")
    if not seen_source:
        blockers.append("moulinette.source_artifacts needs at least one Fresque, Croquis, Feuilleton, or Loupe source")
    checks.append(_check("moulinette_source_artifacts", "passed" if value else "blocked", str(len(value))))


def _validate_runtime_gate(
    value: object,
    label: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    if value is None:
        return
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append(f"{label} must be an object")
        checks.append(_check("runtime_gate", "blocked", "not object"))
        return
    required = value.get("required")
    if required is not None and not isinstance(required, bool):
        blockers.append(f"{label}.required must be boolean when present")
    if required is True:
        for key in ("task", "step", "mode", "boussole_profile", "compagnon", "boussole_evidence"):
            if not _text(value.get(key)):
                blockers.append(f"{label}.{key} is required when {label}.required is true")

    task = _text(value.get("task"))
    if task and not ID_RE.fullmatch(task):
        blockers.append(f"{label}.task must be a slug-safe id")

    step = _text(value.get("step"))
    if step and step not in RUNTIME_GATE_STEPS:
        blockers.append(f"{label}.step must be one of {sorted(RUNTIME_GATE_STEPS)}")

    mode = _text(value.get("mode"))
    if mode and mode not in RUNTIME_GATE_MODES:
        blockers.append(f"{label}.mode must be one of {sorted(RUNTIME_GATE_MODES)}")

    for key in ("boussole_profile", "compagnon"):
        alias = _text(value.get(key))
        if alias and (not SAFE_ALIAS_RE.fullmatch(alias) or "://" in alias or "@" in alias):
            blockers.append(f"{label}.{key} must be a safe alias")

    for key in ("boussole_evidence", "boussole_file", "compagnonnage_file"):
        if key in value and value.get(key) is not None:
            _validate_ref_string(value.get(key), f"{label}.{key}", blockers)

    advisory_fields = (
        "boussole_evidence_sha256",
        "boussole_advisory_selection",
        "boussole_advisory_context_digest",
        "boussole_advisory_request_digest",
    )
    advisory_values: dict[str, str] = {}
    advisory_present = {key: key in value for key in advisory_fields}
    for key in advisory_fields:
        if not advisory_present[key]:
            advisory_values[key] = ""
            continue
        raw = value.get(key)
        if not isinstance(raw, str):
            blockers.append(f"{label}.{key} must be a string")
            advisory_values[key] = ""
        elif not raw:
            blockers.append(f"{label}.{key} must not be empty")
            advisory_values[key] = ""
        else:
            advisory_values[key] = raw
    if any(advisory_present.values()) and not all(advisory_values.values()):
        blockers.append(f"{label} advisory bundle correlation fields must be supplied together")
    for key in (
        "boussole_evidence_sha256",
        "boussole_advisory_context_digest",
        "boussole_advisory_request_digest",
    ):
        digest = advisory_values[key]
        if digest and not HEX64_RE.fullmatch(digest):
            blockers.append(f"{label}.{key} must be a 64-character lowercase hex digest")
    selection = advisory_values["boussole_advisory_selection"]
    if selection and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", selection):
        blockers.append(f"{label}.boussole_advisory_selection must be a safe selection id")

    if "require_executor_available" in value and not isinstance(value.get("require_executor_available"), bool):
        blockers.append(f"{label}.require_executor_available must be boolean")

    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("runtime_gate", status, "present"))


def _validate_moulinette_artifact(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, MOULINETTE_FIELDS, "moulinette", blockers, checks)
    _validate_ready_state(data.get("ready_state"), blockers, checks)
    _validate_moulinette_source_artifacts(data.get("source_artifacts"), blockers, checks)

    objective = _text(data.get("objective"))
    fix_targets = data.get("fix_targets")
    if not objective and not isinstance(fix_targets, list):
        blockers.append("moulinette needs objective or fix_targets")
    elif isinstance(fix_targets, list):
        for index, target in enumerate(fix_targets, start=1):
            if not _text(target):
                blockers.append(f"moulinette.fix_targets[{index}] must not be empty")

    allowed_paths = data.get("allowed_paths")
    if not isinstance(allowed_paths, list) or not allowed_paths:
        blockers.append("moulinette.allowed_paths must be a non-empty list")
    _validate_path_value(allowed_paths, "moulinette.allowed_paths", blockers)

    validation = data.get("validation")
    if not isinstance(validation, list) or not validation:
        blockers.append("moulinette.validation must be a non-empty list")

    stop_conditions = data.get("stop_conditions")
    if not isinstance(stop_conditions, list) or not stop_conditions:
        blockers.append("moulinette.stop_conditions must be a non-empty list")

    shell_policy = _text(data.get("shell_policy"))
    if shell_policy not in MOULINETTE_SHELL_POLICIES:
        blockers.append(f"moulinette.shell_policy must be one of {sorted(MOULINETTE_SHELL_POLICIES)}")

    limits = data.get("limits")
    if not isinstance(limits, dict):
        blockers.append("moulinette.limits must be an object")
    else:
        _validate_positive_int(limits.get("max_iterations"), "moulinette.limits.max_iterations", blockers)
        _validate_positive_int(limits.get("max_parallelism"), "moulinette.limits.max_parallelism", blockers)

    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        blockers.append("moulinette.profiles must be an object")
    else:
        for key in ("embranchements_strategy", "boussole_profile", "compagnon"):
            value = _text(profiles.get(key))
            if not value or not SAFE_ALIAS_RE.fullmatch(value) or "://" in value or "@" in value:
                blockers.append(f"moulinette.profiles.{key} must be a safe alias")

    _validate_runtime_gate(data.get("runtime_gate"), "moulinette.runtime_gate", blockers, checks)


def _validate_feuilleton_run_location(
    value: object,
    label: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append(f"{label}.run_location must be an object")
        checks.append(_check("feuilleton_run_location", "blocked", "not object"))
        return
    strategy = _text(value.get("strategy"))
    if strategy not in FEUILLETON_FEATURE_STRATEGIES:
        blockers.append(
            f"{label}.run_location.strategy must be one of: "
            f"{', '.join(sorted(FEUILLETON_FEATURE_STRATEGIES))}"
        )
    branch = _text(value.get("branch"))
    if branch and not is_safe_branch_alias(branch):
        blockers.append(f"{label}.run_location.branch must be a safe branch alias")
    if "worktree_path" in value:
        _validate_repo_path(value.get("worktree_path"), f"{label}.run_location.worktree_path", blockers)
    if "evidence_ref" in value and value.get("evidence_ref") is not None:
        _validate_ref_string(value.get("evidence_ref"), f"{label}.run_location.evidence_ref", blockers)
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("feuilleton_run_location", status, strategy or "missing"))


def _validate_feuilleton_episodes(
    episodes: object,
    require_identity: bool,
    warnings: list[str],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(episodes, list):
        blockers.append("feuilleton.episodes must be a list")
        checks.append(_check("feuilleton_episodes", "blocked", "not list"))
        return
    if not episodes:
        blockers.append("feuilleton.episodes must contain at least one episode")
        checks.append(_check("feuilleton_episodes", "blocked", "empty"))
        return

    seen_ids: set[str] = set()
    seen_task_ids: set[str] = set()
    seen_head_branches: set[str] = set()
    in_progress_ids: list[str] = []
    statuses_by_id: dict[str, str] = {}
    terminal_dependency_records: list[tuple[str, str, list[str]]] = []
    for index, episode in enumerate(episodes, start=1):
        label = f"feuilleton.episodes[{index}]"
        if not isinstance(episode, dict):
            blockers.append(f"{label} must be an object")
            continue

        episode_id = _text(episode.get("id"))
        if not ID_RE.fullmatch(episode_id):
            blockers.append(f"{label}.id must be a slug-safe id")
        elif episode_id in seen_ids:
            blockers.append(f"{label}.id duplicates {episode_id}")

        status = _text(episode.get("status"))
        if status not in FEUILLETON_EPISODE_STATUSES:
            blockers.append(f"{label}.status must be one of {sorted(FEUILLETON_EPISODE_STATUSES)}")
        elif status == "in_progress":
            in_progress_ids.append(episode_id or str(index))

        if not _text(episode.get("objective")):
            blockers.append(f"{label}.objective must not be empty")

        # Feuilleton remains schema 0.1; explicit task claims describe the
        # schema 0.2 contract that project-init will materialize.
        claim_markers = tuple(field for field in PARALLEL_CLAIM_FIELDS if field != "dependencies")
        if any(field in episode for field in claim_markers):
            claim_source = {
                **episode, "schema_version": "0.2", "dependencies": [],
                "scope": {"allowed_paths": episode.get("allowed_paths")},
            }
            for claim_error in validate_task_contract_claims(claim_source):
                blockers.append(f"{label}.{claim_error}")

        dependencies = episode.get("dependencies")
        if not isinstance(dependencies, list):
            blockers.append(f"{label}.dependencies must be a list")
        else:
            for dependency in dependencies:
                dependency_id = _text(dependency)
                if not ID_RE.fullmatch(dependency_id):
                    blockers.append(f"{label}.dependencies contains a non slug-safe id")
                elif dependency_id not in seen_ids:
                    blockers.append(f"{label}.dependencies must reference earlier episode ids: {dependency_id}")
            if status in {"in_progress", "completed"}:
                terminal_dependency_records.append(
                    (label, status, [_text(dependency) for dependency in dependencies if _text(dependency)])
                )

        for key in ("acceptance_criteria", "allowed_paths", "validation"):
            value = episode.get(key)
            if not isinstance(value, list):
                blockers.append(f"{label}.{key} must be a list")
            elif not value and status not in {"blocked", "skipped"}:
                blockers.append(f"{label}.{key} must be non-empty unless the episode is blocked or skipped")

        _validate_path_value(episode.get("allowed_paths"), f"{label}.allowed_paths", blockers)
        _validate_feuilleton_run_location(episode.get("run_location"), label, blockers, checks)
        identity_binding_status = status in FEUILLETON_EXECUTABLE_STATUSES or status == "completed"
        # A completed episode retains the binding it used for execution even in
        # a historical draft.  Only planned draft episodes may use the narrow
        # omission compatibility boundary.
        identity_required = identity_binding_status and (
            require_identity or status in {"in_progress", "completed"}
        )
        task_id = _text(episode.get("task_id"))
        base_branch = _text(episode.get("base_branch"))
        if identity_required:
            if not ID_RE.fullmatch(task_id):
                blockers.append(f"{label}.task_id must be an explicit slug-safe id for an executable or completed episode")
            if not is_safe_branch_alias(base_branch):
                blockers.append(f"{label}.base_branch must be an explicit safe branch alias for an executable or completed episode")
        elif identity_binding_status:
            if not task_id or not base_branch:
                warnings.append(
                    f"{label} uses the historical draft compatibility boundary; add explicit task_id and base_branch before ready or execution"
                )
                checks.append(_check("feuilleton_episode_identity", "warning", episode_id or str(index)))
            # Compatibility permits an omitted binding only.  Never let it mask
            # an explicitly supplied malformed task or base identifier.
            if task_id and not ID_RE.fullmatch(task_id):
                blockers.append(f"{label}.task_id must be a slug-safe id")
            if base_branch and not is_safe_branch_alias(base_branch):
                blockers.append(f"{label}.base_branch must be a safe branch alias")
        else:
            if task_id and not ID_RE.fullmatch(task_id):
                blockers.append(f"{label}.task_id must be a slug-safe id")
            if base_branch and not is_safe_branch_alias(base_branch):
                blockers.append(f"{label}.base_branch must be a safe branch alias")

        if task_id and identity_binding_status:
            if task_id in seen_task_ids:
                blockers.append(f"{label}.task_id must be unique across executable or completed Feuilleton episodes")
            seen_task_ids.add(task_id)

        run_location = episode.get("run_location")
        head_branch = _text(run_location.get("branch")) if isinstance(run_location, dict) else ""
        if identity_required and not head_branch:
            blockers.append(f"{label}.run_location.branch must be explicit for an executable or completed episode")
        if identity_binding_status and base_branch and base_branch != "dev":
            blockers.append(f"{label}.base_branch must be dev for feature execution")
        if identity_binding_status and head_branch and head_branch == base_branch:
            blockers.append(f"{label}.run_location.branch must differ from base_branch")
        if head_branch and identity_binding_status:
            if head_branch in seen_head_branches:
                blockers.append(
                    f"{label}.run_location.branch must be unique across executable or completed Feuilleton episodes"
                )
            seen_head_branches.add(head_branch)
        if "evidence_refs" in episode:
            evidence_refs = episode.get("evidence_refs")
            if not isinstance(evidence_refs, list):
                blockers.append(f"{label}.evidence_refs must be a list")
            else:
                for ref_index, evidence_ref in enumerate(evidence_refs, start=1):
                    _validate_ref_string(evidence_ref, f"{label}.evidence_refs[{ref_index}]", blockers)
        evidence_refs = episode.get("evidence_refs")
        if status == "completed" and (
            not isinstance(evidence_refs, list) or not any(_text(ref) for ref in evidence_refs)
        ):
            blockers.append(f"{label}.evidence_refs must be non-empty when status is completed")
        if status == "skipped" and isinstance(evidence_refs, list) and any(_text(ref) for ref in evidence_refs):
            blockers.append(f"{label}.evidence_refs must be empty when status is skipped")

        if ID_RE.fullmatch(episode_id):
            seen_ids.add(episode_id)
            statuses_by_id.setdefault(episode_id, status)

    for label, status, dependency_ids in terminal_dependency_records:
        unfinished = [
            dependency_id
            for dependency_id in dependency_ids
            if statuses_by_id.get(dependency_id) not in FEUILLETON_TERMINAL_STATUSES
        ]
        if unfinished:
            blockers.append(
                f"{label}.dependencies must be terminal before status {status}: "
                + ", ".join(unfinished)
            )

    if len(in_progress_ids) > 1:
        blockers.append(
            "feuilleton.episodes must contain at most one in_progress episode: "
            + ", ".join(in_progress_ids)
        )

    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("feuilleton_episodes", status, str(len(episodes))))


def _validate_feuilleton_history(
    value: object,
    label: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, list):
        blockers.append(f"feuilleton.{label} must be a list")
        checks.append(_check(f"feuilleton_{label}", "blocked", "not list"))
        return
    for index, item in enumerate(value, start=1):
        if isinstance(item, str):
            if not item.strip():
                blockers.append(f"feuilleton.{label}[{index}] must not be empty")
            continue
        if not isinstance(item, dict):
            blockers.append(f"feuilleton.{label}[{index}] must be a string or object")
            continue
        if not (_text(item.get("summary")) or _text(item.get("decision"))):
            blockers.append(f"feuilleton.{label}[{index}] needs summary or decision")
        if "evidence_ref" in item and item.get("evidence_ref") is not None:
            _validate_ref_string(item.get("evidence_ref"), f"feuilleton.{label}[{index}].evidence_ref", blockers)
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check(f"feuilleton_{label}", status, str(len(value))))


def _validate_feuilleton(
    data: dict[str, Any],
    warnings: list[str],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, FEUILLETON_FIELDS, "feuilleton", blockers, checks)
    if not _text(data.get("objective")):
        blockers.append("feuilleton.objective must not be empty")
    ready_state = data.get("ready_state")
    require_identity = _text(data.get("status")) == "ready" or (
        isinstance(ready_state, dict) and _text(ready_state.get("status")) == "ready"
    )
    _validate_feuilleton_episodes(data.get("episodes"), require_identity, warnings, blockers, checks)
    _validate_feuilleton_history(data.get("carry_forward"), "carry_forward", blockers, checks)
    _validate_feuilleton_history(data.get("adaptation_history"), "adaptation_history", blockers, checks)
    _validate_path_value(data.get("artifacts_to_create"), "artifacts_to_create", blockers)
    _validate_ready_state(data.get("ready_state"), blockers, checks)


def _is_git_oid(value: object) -> bool:
    text = _text(value)
    return bool(HEX40_RE.fullmatch(text) or HEX64_RE.fullmatch(text))


def _validate_ritournelle_source(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append("ritournelle.source must be an object")
        checks.append(_check("ritournelle_source", "blocked", "not object"))
        return
    if not _is_git_oid(value.get("head_sha")):
        blockers.append("ritournelle.source.head_sha must be a full Git object id")
    for kind in ("fresque", "feuilleton"):
        binding = value.get(kind)
        label = f"ritournelle.source.{kind}"
        if not isinstance(binding, dict):
            blockers.append(f"{label} must be an object")
            continue
        path = _text(binding.get("path"))
        _validate_repo_path(path, f"{label}.path", blockers)
        expected_prefix = f".speculoos/{kind}s/"
        if not path.startswith(expected_prefix) or not path.endswith((".yaml", ".yml")):
            blockers.append(f"{label}.path must name a committed {kind} artifact")
        if not _is_git_oid(binding.get("blob_sha")):
            blockers.append(f"{label}.blob_sha must be a full Git blob object id")
        if not HEX64_RE.fullmatch(_text(binding.get("sha256"))):
            blockers.append(f"{label}.sha256 must be a lowercase SHA-256 digest")
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("ritournelle_source", status, _text(value.get("head_sha")) or "missing"))


def _validate_ritournelle_task_contracts(
    value: object,
    project_id: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, list) or not value:
        blockers.append("ritournelle.task_contracts must be a non-empty list")
        checks.append(_check("ritournelle_task_contracts", "blocked", "missing"))
        return
    task_ids: set[str] = set()
    episode_ids: set[str] = set()
    paths: set[str] = set()
    for index, contract in enumerate(value, start=1):
        label = f"ritournelle.task_contracts[{index}]"
        if not isinstance(contract, dict):
            blockers.append(f"{label} must be an object")
            continue
        for claim_error in validate_task_contract_claims(contract):
            blockers.append(f"{label}.{claim_error}")
        task_id = _text(contract.get("task_id"))
        episode_id = _text(contract.get("episode_id"))
        path = _text(contract.get("path"))
        if not ID_RE.fullmatch(task_id):
            blockers.append(f"{label}.task_id must be a slug-safe id")
        elif task_id in task_ids:
            blockers.append(f"{label}.task_id duplicates {task_id}")
        if not ID_RE.fullmatch(episode_id):
            blockers.append(f"{label}.episode_id must be a slug-safe id")
        elif episode_id in episode_ids:
            blockers.append(f"{label}.episode_id duplicates {episode_id}")
        _validate_repo_path(path, f"{label}.path", blockers)
        expected_path = f".speculoos/task-contracts/{project_id}/{task_id}.yaml"
        if project_id and task_id and path != expected_path:
            blockers.append(f"{label}.path must be {expected_path}")
        if path in paths:
            blockers.append(f"{label}.path duplicates {path}")
        if not HEX64_RE.fullmatch(_text(contract.get("sha256"))):
            blockers.append(f"{label}.sha256 must be a lowercase SHA-256 digest")
        task_ids.add(task_id)
        episode_ids.add(episode_id)
        paths.add(path)
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("ritournelle_task_contracts", status, str(len(value))))


def _validate_ritournelle_journal(
    value: object,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    starting_blockers = len(blockers)
    if not isinstance(value, dict):
        blockers.append("ritournelle.journal must be an object")
        checks.append(_check("ritournelle_journal", "blocked", "not object"))
        return
    if _text(value.get("schema_version")) != "0.1":
        blockers.append("ritournelle.journal.schema_version must be 0.1")
    if _text(value.get("kind")) != RITOURNELLE_JOURNAL_KIND:
        blockers.append(f"ritournelle.journal.kind must be {RITOURNELLE_JOURNAL_KIND}")
    events = value.get("events")
    if not isinstance(events, list) or not events:
        blockers.append("ritournelle.journal.events must be a non-empty list")
    else:
        for index, event in enumerate(events, start=1):
            label = f"ritournelle.journal.events[{index}]"
            if not isinstance(event, dict):
                blockers.append(f"{label} must be an object")
                continue
            if event.get("sequence") != index:
                blockers.append(f"{label}.sequence must be {index}")
            if _text(event.get("event")) != "project_initialized":
                blockers.append(f"{label}.event must be project_initialized")
            if not HEX64_RE.fullmatch(_text(event.get("plan_sha256"))):
                blockers.append(f"{label}.plan_sha256 must be a lowercase SHA-256 digest")
    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("ritournelle_journal", status, str(len(events) if isinstance(events, list) else 0)))


def _validate_ritournelle(
    data: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    _validate_required_fields(data, RITOURNELLE_FIELDS, "ritournelle", blockers, checks)
    status = _text(data.get("status"))
    if status not in RITOURNELLE_STATUSES:
        blockers.append(f"ritournelle.status must be one of {sorted(RITOURNELLE_STATUSES)}")
    _validate_ritournelle_source(data.get("source"), blockers, checks)
    _validate_ritournelle_task_contracts(
        data.get("task_contracts"),
        _text(data.get("id")),
        blockers,
        checks,
    )
    _validate_ritournelle_journal(data.get("journal"), blockers, checks)
    _validate_ready_state(data.get("ready_state"), blockers, checks)


def validate_artifact(data: dict[str, Any], requested_kind: str) -> dict[str, Any]:
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    facts: dict[str, str] = {"artifact_kind": requested_kind}

    _scan_safety(data, "artifact", blockers)
    _validate_required_fields(data, ("schema_version", "kind", "id", "task_id", "status"), "artifact", blockers, checks)
    schema_version = _text(data.get("schema_version"))
    facts["artifact_schema_version"] = schema_version or "missing"
    if schema_version and schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        warnings.append(f"artifact schema_version {schema_version} is not explicitly supported")
        checks.append(_check("artifact_schema_version", "warning", schema_version))
    elif schema_version:
        checks.append(_check("artifact_schema_version", "passed", schema_version))

    kind = _text(data.get("kind"))
    facts["artifact_declared_kind"] = kind or "missing"
    if kind != requested_kind:
        blockers.append("artifact kind does not match --kind")
        checks.append(_check("artifact_kind", "blocked", kind or "missing"))
    else:
        checks.append(_check("artifact_kind", "passed", kind))

    facts["artifact_id"] = _text(data.get("id")) or "missing"
    facts["artifact_task_id"] = _text(data.get("task_id")) or "missing"
    _validate_slug(data.get("id"), "artifact_id", blockers, checks)
    _validate_slug(data.get("task_id"), "artifact_task_id", blockers, checks)

    status = _text(data.get("status"))
    facts["artifact_status"] = status or "missing"
    if not status:
        blockers.append("artifact status must be non-empty")
        checks.append(_check("artifact_status", "blocked", "missing"))
    else:
        checks.append(_check("artifact_status", "passed", status))

    _validate_orchestration(data.get("orchestration"), blockers, checks)
    _validate_fil_ariane(data.get("fil_ariane"), blockers, checks)
    if requested_kind == "fresque":
        _validate_fresque(data, blockers, checks)
    elif requested_kind == "croquis":
        _validate_croquis(data, blockers, checks)
    elif requested_kind == "embranchements":
        _validate_embranchements(data, blockers, checks)
    elif requested_kind == "feuilleton":
        _validate_feuilleton(data, warnings, blockers, checks)
    elif requested_kind == "ritournelle":
        _validate_ritournelle(data, blockers, checks)
    elif requested_kind == "loupe":
        _validate_loupe(data, blockers, checks)
    elif requested_kind == "epingles":
        _validate_epingles(data, blockers, checks)
    elif requested_kind == "fil_ariane":
        _validate_fil_ariane_artifact(data, blockers, checks)
    elif requested_kind == "moulinette":
        _validate_moulinette_artifact(data, blockers, checks)
    else:
        blockers.append(f"unsupported artifact kind: {requested_kind}")
        checks.append(_check("artifact_supported_kind", "blocked", requested_kind or "missing"))

    return {"warnings": warnings, "blockers": blockers, "checks": checks, "facts": facts}


def collect_artifact_validation(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    requested_kind = _text(getattr(args, "kind", None))
    artifact_file = _text(getattr(args, "artifact_file", None))
    facts.update(
        {
            "artifact_kind": requested_kind or "missing",
            "artifact_file": artifact_file or "missing",
        }
    )

    if requested_kind not in SUPPORTED_KINDS:
        blockers.append(f"--kind must be one of {', '.join(SUPPORTED_KINDS)}")
        checks.append(_check("artifact_requested_kind", "blocked", requested_kind or "missing"))
    else:
        checks.append(_check("artifact_requested_kind", "passed", requested_kind))

    data: dict[str, Any] | None = None
    if not artifact_file:
        blockers.append("artifact validate needs --file")
        checks.append(_check("artifact_file", "blocked", "missing"))
    else:
        path = Path(artifact_file)
        if not path.is_absolute():
            path = repo / path
        data, load_blockers, load_checks = _load_yaml(path)
        blockers.extend(load_blockers)
        checks.extend(load_checks)

    if data is not None and requested_kind in SUPPORTED_KINDS:
        validation = validate_artifact(data, requested_kind)
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])

    return {
        "command": "artifact validate",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }


def artifact_command(args: Namespace) -> int:
    if getattr(args, "artifact_command", None) != "validate":
        report = {
            "command": "artifact",
            "repo": str(Path(getattr(args, "repo", ".")).resolve()),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["artifact command needs a subcommand such as validate"],
            "checks": [_check("artifact_subcommand", "blocked", "missing")],
        }
        emit_report(report, bool(getattr(args, "json", False)))
        return 1
    report = collect_artifact_validation(args)
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["blockers"] else 0
