"""No-write Reprise fixer-lane planning and verification commands."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import validate_artifact
from .reporting import emit_report
from .status import collect_status

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]*$")
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
SAFE_EVIDENCE_SCHEMES = {"http", "https", "openclaw-private"}
VERIFY_OUTCOMES = {"fixed-pending-verify", "resolved", "accepted-risk", "still-failing"}
SUPPORTED_REVIEWERS = {"mergeguez"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / ".speculoos" / "epingles" / f"{task}.yaml"
    return None


def _relative_or_absolute(path: Path | None, repo: Path) -> str:
    if path is None:
        return "missing"
    return str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path)


def _safe_branch(value: str) -> bool:
    return (
        bool(SAFE_BRANCH_RE.fullmatch(value))
        and ".." not in value
        and "//" not in value
        and not value.endswith(("/", ".lock"))
        and not value.startswith(("-", "/"))
    )


def _validate_repo_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} must not be empty")
        return
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or value == ".."
        or value.startswith("../")
        or "/../" in value
        or "://" in value
        or "\\" in value
        or re.match(r"^[A-Za-z]:", value)
    ):
        blockers.append(f"{label} must stay inside the repository")


def _extend_unique(target: list[str], values: list[str]) -> None:
    existing = set(target)
    for value in values:
        if value not in existing:
            target.append(value)
            existing.add(value)


def _validate_evidence_ref(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} must not be empty")
        return
    if any(character in value for character in "\r\n\t") or "\\" in value or re.match(r"^[A-Za-z]:", value):
        blockers.append(f"{label} must be a sanitized evidence reference")
        return
    scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://", value)
    if scheme_match:
        scheme = scheme_match.group(1).lower()
        if scheme not in SAFE_EVIDENCE_SCHEMES:
            blockers.append(f"{label} must use http, https, or openclaw-private scheme")
        return
    _validate_repo_path(value, label, blockers)


def _finding_selected_for_reprise(finding: dict[str, Any]) -> bool:
    status = _text(finding.get("status")).lower()
    return finding.get("selected_for_reprise") is True or status in {
        "selected",
        "selected-for-fix",
        "fixed-pending-verify",
        "still-failing",
    }


def _load_epingles_artifact(args: Namespace, subcommand: str) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task)
    facts["epingles_file"] = _relative_or_absolute(path, repo)

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append(f"reprise {subcommand} needs --file or --task")
        checks.append(_check("reprise_epingles_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Epingles artifact file: {path}")
        checks.append(_check("reprise_epingles_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Epingles artifact file {path}: {exc}")
            checks.append(_check("reprise_epingles_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Epingles artifact YAML: {exc}")
            checks.append(_check("reprise_epingles_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Epingles artifact YAML must contain a mapping")
                checks.append(_check("reprise_epingles_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("reprise_epingles_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "epingles")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
    }


def _selected_findings(
    artifact: dict[str, Any],
    selected_ids: list[str],
    blockers: list[str],
) -> list[dict[str, Any]]:
    findings = _items(artifact.get("findings"))
    by_id = {_text(finding.get("id")): finding for finding in findings if _text(finding.get("id"))}
    selected: list[dict[str, Any]] = []
    for finding_id in selected_ids:
        finding = by_id.get(finding_id)
        if finding is None:
            blockers.append(f"selected Epingles finding is missing: {finding_id}")
        else:
            selected.append(finding)
    if len(set(selected_ids)) != len(selected_ids):
        blockers.append("selected finding ids must be unique")
    return selected


def _build_plan(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise plan needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise plan needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise plan needs --target-head-sha as a 40-character lowercase hex SHA")

    allowed_paths = _list(getattr(args, "allowed_paths", []))
    for finding in selected:
        _extend_unique(allowed_paths, _list(finding.get("affected_paths")))
    for index, path in enumerate(allowed_paths, start=1):
        _validate_repo_path(path, f"allowed_paths[{index}]", blockers)
    if not allowed_paths:
        blockers.append("reprise plan needs allowed paths from --allowed-path or selected findings")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise plan needs at least one --validation")

    stop_conditions = _list(getattr(args, "stop_conditions", []))
    if not stop_conditions:
        blockers.append("reprise plan needs at least one --stop-condition")

    boussole_profile = _text(getattr(args, "boussole_profile", None)) or "balanced"
    compagnon = _text(getattr(args, "compagnon", None)) or "codex-handoff"
    for label, value in (("boussole_profile", boussole_profile), ("compagnon", compagnon)):
        if not SAFE_ALIAS_RE.fullmatch(value) or "://" in value or "@" in value:
            blockers.append(f"reprise plan {label} must be a safe alias")

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(_check("reprise_selected_findings", "passed" if selected else "blocked", str(len(selected))))

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "scope": {
            "allowed_paths": allowed_paths,
            "validation": validations,
            "stop_conditions": stop_conditions,
        },
        "policy": {
            "boussole_profile": boussole_profile,
            "compagnon": compagnon,
            "no_write": True,
            "apply_requires_future_explicit_command": True,
            "fresh_exact_head_review_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def _build_apply_guard(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise apply needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)
    for finding in selected:
        if not _finding_selected_for_reprise(finding):
            blockers.append(f"selected Epingles finding is not selected for Reprise: {_text(finding.get('id'))}")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise apply needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise apply needs --target-head-sha as a 40-character lowercase hex SHA")

    allowed_paths = _list(getattr(args, "allowed_paths", []))
    for finding in selected:
        _extend_unique(allowed_paths, _list(finding.get("affected_paths")))
    for index, path in enumerate(allowed_paths, start=1):
        _validate_repo_path(path, f"allowed_paths[{index}]", blockers)
    if not allowed_paths:
        blockers.append("reprise apply needs allowed paths from --allowed-path or selected findings")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise apply needs at least one --validation")

    stop_conditions = _list(getattr(args, "stop_conditions", []))
    if not stop_conditions:
        blockers.append("reprise apply needs at least one --stop-condition")

    evidence_refs = _list(getattr(args, "evidence_refs", []))
    if not evidence_refs:
        blockers.append("reprise apply needs at least one --evidence-ref from a reviewed plan")
    for index, evidence_ref in enumerate(evidence_refs, start=1):
        _validate_evidence_ref(evidence_ref, f"evidence_refs[{index}]", blockers)

    approval = _text(getattr(args, "approval", None))
    if not approval:
        blockers.append("reprise apply needs explicit --approval text")
    elif any(character in approval for character in "\r\n\t"):
        blockers.append("reprise apply --approval must be one sanitized line")

    boussole_profile = _text(getattr(args, "boussole_profile", None)) or "balanced"
    compagnon = _text(getattr(args, "compagnon", None)) or "codex-handoff"
    for label, value in (("boussole_profile", boussole_profile), ("compagnon", compagnon)):
        if not SAFE_ALIAS_RE.fullmatch(value) or "://" in value or "@" in value:
            blockers.append(f"reprise apply {label} must be a safe alias")

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "current_status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(_check("reprise_apply_selected_findings", "passed" if selected else "blocked", str(len(selected))))
    checks.append(_check("reprise_apply_execution", "passed", "no write performed; live apply is not implemented"))

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "scope": {
            "allowed_paths": allowed_paths,
            "validation": validations,
            "stop_conditions": stop_conditions,
        },
        "evidence": {
            "plan_refs": evidence_refs,
        },
        "approval": {
            "text": approval or None,
            "explicit": bool(approval),
        },
        "policy": {
            "boussole_profile": boussole_profile,
            "compagnon": compagnon,
            "no_write": True,
            "live_apply_not_implemented": True,
            "future_live_apply_requires_confirm_apply": True,
            "fresh_exact_head_review_required_after_fix": True,
            "verification_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def collect_reprise_plan(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "plan")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    plan: dict[str, Any] | None = None

    if artifact is not None:
        plan = _build_plan(artifact, args, blockers, checks)
        facts["reprise_selected_findings"] = str(len(plan["selected_findings"]))
        facts["reprise_allowed_paths"] = str(len(plan["scope"]["allowed_paths"]))
        facts["reprise_validation_commands"] = str(len(plan["scope"]["validation"]))
        facts["reprise_stop_conditions"] = str(len(plan["scope"]["stop_conditions"]))

    return {
        "command": "reprise plan",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "plan command emitted Reprise plan only")],
        "planned_actions": [
            "review reprise_plan before any future apply-capable command exists",
            "run fixes only through a later explicit Reprise apply command",
            "request fresh exact-head review after any future fix commit",
        ],
        "reprise_plan": plan,
    }


def collect_reprise_apply(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "apply")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    apply_guard: dict[str, Any] | None = None

    if artifact is not None:
        apply_guard = _build_apply_guard(artifact, args, blockers, checks)
        facts["reprise_apply_selected_findings"] = str(len(apply_guard["selected_findings"]))
        facts["reprise_apply_allowed_paths"] = str(len(apply_guard["scope"]["allowed_paths"]))
        facts["reprise_apply_validation_commands"] = str(len(apply_guard["scope"]["validation"]))
        facts["reprise_apply_stop_conditions"] = str(len(apply_guard["scope"]["stop_conditions"]))
        facts["reprise_apply_evidence_refs"] = str(len(apply_guard["evidence"]["plan_refs"]))
        facts["reprise_apply_approval"] = "present" if apply_guard["approval"]["explicit"] else "missing"

    return {
        "command": "reprise apply",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "apply command emitted Reprise apply guard only")],
        "planned_actions": [
            "review reprise_apply before any future live apply implementation",
            "run any fix pass only through a later explicit --confirm-apply capable command",
            "verify fixes with reprise verify and request fresh exact-head review after any fix commit",
        ],
        "reprise_apply": apply_guard,
    }


def _build_verification(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise verify needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)
    for finding in selected:
        if not _finding_selected_for_reprise(finding):
            blockers.append(f"selected Epingles finding is not selected for Reprise: {_text(finding.get('id'))}")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise verify needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise verify needs --target-head-sha as a 40-character lowercase hex SHA")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise verify needs at least one --validation")

    evidence_refs = _list(getattr(args, "evidence_refs", []))
    if not evidence_refs:
        blockers.append("reprise verify needs at least one --evidence-ref")
    for index, evidence_ref in enumerate(evidence_refs, start=1):
        _validate_evidence_ref(evidence_ref, f"evidence_refs[{index}]", blockers)

    outcome = _text(getattr(args, "outcome", None)).lower().replace("_", "-")
    if outcome not in VERIFY_OUTCOMES:
        blockers.append(
            "reprise verify needs --outcome fixed-pending-verify, resolved, accepted-risk, or still-failing"
        )

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "current_status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    proposed_transitions = [
        {
            "finding_id": item["id"],
            "from": item["current_status"] or "unknown",
            "to": outcome or None,
            "evidence_refs": evidence_refs,
        }
        for item in selected_payload
    ]
    checks.append(_check("reprise_verify_selected_findings", "passed" if selected else "blocked", str(len(selected))))

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "evidence": {
            "validation": validations,
            "evidence_refs": evidence_refs,
        },
        "requested_outcome": outcome or None,
        "proposed_transitions": proposed_transitions,
        "policy": {
            "no_write": True,
            "artifact_update_requires_future_explicit_command": True,
            "fresh_exact_head_review_required_after_fix": outcome in {"resolved", "fixed-pending-verify"},
            "auto_push": False,
            "auto_merge": False,
        },
    }


def collect_reprise_verify(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "verify")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    verification: dict[str, Any] | None = None

    if artifact is not None:
        verification = _build_verification(artifact, args, blockers, checks)
        facts["reprise_verify_selected_findings"] = str(len(verification["selected_findings"]))
        facts["reprise_verify_validation_commands"] = str(len(verification["evidence"]["validation"]))
        facts["reprise_verify_evidence_refs"] = str(len(verification["evidence"]["evidence_refs"]))
        facts["reprise_verify_outcome"] = str(verification["requested_outcome"] or "")

    return {
        "command": "reprise verify",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "verify command emitted Reprise verification only")],
        "planned_actions": [
            "review reprise_verification before any future artifact update command exists",
            "write Epingles state transitions only through a later explicit apply-capable command",
            "request fresh exact-head review after any future fix commit",
        ],
        "reprise_verification": verification,
    }


def _request_review_command_args(
    *,
    args: Namespace,
    pr_number: str,
    reviewer: str,
    target_branch: str,
    target_head_sha: str,
    confirm: bool,
) -> list[str]:
    command_args = [
        "--repo",
        _text(getattr(args, "repo", None)) or ".",
        "--base",
        _text(getattr(args, "base", None)) or "dev",
        "--reviewer",
        reviewer,
        "--pr",
        pr_number,
        "--expected-base",
        _text(getattr(args, "base", None)) or "dev",
        "--expected-head-branch",
        target_branch,
        "--expected-head-sha",
        target_head_sha,
        "--broker-command",
        "mergeguez",
        "--broker-with-project-token",
    ]
    repo_slug = _text(getattr(args, "repo_slug", None))
    if repo_slug:
        command_args.extend(["--repo-slug", repo_slug])
    if confirm:
        command_args.append("--confirm-request")
    else:
        command_args.append("--dry-run")
    command_args.append("--json")
    return command_args


def _build_review_request(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise request-review needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)
    for finding in selected:
        if not _finding_selected_for_reprise(finding):
            blockers.append(f"selected Epingles finding is not selected for Reprise: {_text(finding.get('id'))}")

    pr_number = _text(getattr(args, "pr", None)).removeprefix("#")
    if not pr_number or not pr_number.isdigit() or int(pr_number) < 1:
        blockers.append("reprise request-review needs a positive --pr number")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise request-review needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise request-review needs --target-head-sha as a 40-character lowercase hex SHA")

    reviewer = _text(getattr(args, "reviewer", None)) or "mergeguez"
    if reviewer not in SUPPORTED_REVIEWERS:
        blockers.append("reprise request-review supports only --reviewer mergeguez")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise request-review needs at least one --validation")

    evidence_refs = _list(getattr(args, "evidence_refs", []))
    if not evidence_refs:
        blockers.append("reprise request-review needs at least one --evidence-ref")
    for index, evidence_ref in enumerate(evidence_refs, start=1):
        _validate_evidence_ref(evidence_ref, f"evidence_refs[{index}]", blockers)

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "current_status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(
        _check("reprise_request_review_selected_findings", "passed" if selected else "blocked", str(len(selected)))
    )
    checks.append(
        _check(
            "review_request_execution",
            "passed",
            "no write performed; use top-level request-review with --confirm-request",
        )
    )

    dry_run_args = _request_review_command_args(
        args=args,
        pr_number=pr_number,
        reviewer=reviewer,
        target_branch=target_branch,
        target_head_sha=target_head_sha,
        confirm=False,
    )
    live_args = _request_review_command_args(
        args=args,
        pr_number=pr_number,
        reviewer=reviewer,
        target_branch=target_branch,
        target_head_sha=target_head_sha,
        confirm=True,
    )

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "pull_request": int(pr_number) if pr_number.isdigit() else None,
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "evidence": {
            "validation": validations,
            "evidence_refs": evidence_refs,
        },
        "reviewer": reviewer,
        "command_shape": {
            "command": "speculoos request-review",
            "dry_run_args": dry_run_args,
            "live_request_args": live_args,
        },
        "policy": {
            "no_write": True,
            "live_request_requires_top_level_request_review_confirm": True,
            "fresh_exact_head_review_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def collect_reprise_request_review(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "request-review")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    review_request: dict[str, Any] | None = None

    if artifact is not None:
        review_request = _build_review_request(artifact, args, blockers, checks)
        facts["reprise_request_review_selected_findings"] = str(len(review_request["selected_findings"]))
        facts["reprise_request_review_validation_commands"] = str(len(review_request["evidence"]["validation"]))
        facts["reprise_request_review_evidence_refs"] = str(len(review_request["evidence"]["evidence_refs"]))
        facts["reprise_request_review_pr"] = str(review_request["target"]["pull_request"] or "")
        facts["reprise_request_review_reviewer"] = str(review_request["reviewer"] or "")

    return {
        "command": "reprise request-review",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks
        + [_check("no_write_boundary", "passed", "request-review command emitted Reprise review request plan only")],
        "planned_actions": [
            "review reprise_review_request before any live review request",
            "run the emitted top-level request-review dry-run before --confirm-request",
            "request fresh exact-head Mergeguez review only through top-level request-review --confirm-request",
        ],
        "reprise_review_request": review_request,
    }


def reprise_command(args: Namespace) -> int:
    command = getattr(args, "reprise_command", None)
    if command == "plan":
        report = collect_reprise_plan(args)
    elif command == "apply":
        report = collect_reprise_apply(args)
    elif command == "verify":
        report = collect_reprise_verify(args)
    elif command == "request-review":
        report = collect_reprise_request_review(args)
    else:
        report = {
            "command": "reprise",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["reprise needs a subcommand such as plan, apply, verify, or request-review"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
