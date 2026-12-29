"""No-write platform/admin planning commands for Speculoos."""

from __future__ import annotations

import os
import re
from argparse import Namespace
from pathlib import PurePosixPath
from typing import Any

from .artifacts import SECRET_RE
from .reporting import emit_report
from .status import collect_status
from .tourniquet_runtime import (
    DEFAULT_QUEUE_ROOT,
    DEFAULT_SECRET_ENV,
    DEFAULT_SECRET_FILE_ENV,
    receiver_command,
    worker_command,
)
from .webhooks import GITHUB_SIGNATURE_HEADER, GITHUB_SIGNATURE_PREFIX

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,120}$")
SAFE_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SECRET_REF_RE = re.compile(r"^secretref:[A-Za-z0-9][A-Za-z0-9._:/-]{1,180}$")
HTTPS_URL_RE = re.compile(r"^https://[A-Za-z0-9][A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{3,300}$")

TOURNIQUET_EVENTS = (
    "issue_comment",
    "pull_request",
    "pull_request_review_comment",
    "check_suite",
    "installation",
)
TOURNIQUET_TRIGGER_MODES = ("maintainer-comment", "maintainer-label", "app-command")
TOURNIQUET_ACTOR_ROLES = ("maintainer", "collaborator", "member", "outside-contributor")
RULESET_ENFORCEMENTS = ("evaluate", "active")
DEFAULT_LE_COMMIS_PERMISSIONS = (
    "metadata:read",
    "contents:write",
    "pull_requests:write",
    "issues:write",
    "checks:read",
)
DEFAULT_LE_COMMIS_EVENTS = (
    "issue_comment",
    "pull_request",
    "pull_request_review_comment",
    "check_suite",
)
DEFAULT_LE_COMMIS_SECRET_REFS = {
    "app_id": "secretref:example/speculoos/le-commis/app-id",
    "installation_id": "secretref:example/speculoos/le-commis/installation-id",
    "private_key_pem": "secretref:example/speculoos/le-commis/private-key-pem",
    "webhook_secret": "secretref:example/speculoos/le-commis/webhook-secret",
}
SECRET_REF_SOURCES = {
    "app_id": ("app_id_secret_ref", "SPECULOOS_LE_COMMIS_APP_ID_SECRET_REF"),
    "installation_id": ("installation_id_secret_ref", "SPECULOOS_LE_COMMIS_INSTALLATION_ID_SECRET_REF"),
    "private_key_pem": ("private_key_secret_ref", "SPECULOOS_LE_COMMIS_PRIVATE_KEY_SECRET_REF"),
    "webhook_secret": ("webhook_secret_ref", "SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_REF"),
}
PLACEHOLDER_WEBHOOK_URL = "https://example.invalid/speculoos/tourniquet/github/webhook"
PLACEHOLDER_CALLBACK_URL = "https://example.invalid/speculoos/le-commis/manifest/callback"

LE_COMMIS_TOURNIQUET_CONFIG_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Speculoos Le Commis + Tourniquet bootstrap config",
    "type": "object",
    "additionalProperties": False,
    "required": ["github_app", "tourniquet", "secret_refs", "policy"],
    "properties": {
        "github_app": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "owner", "installation_scope", "permissions", "events"],
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "owner": {"type": "string", "minLength": 1},
                "installation_scope": {"enum": ["selected-repos", "all-repos"]},
                "repositories": {"type": "array", "items": {"type": "string", "pattern": "^[^/]+/[^/]+$"}},
                "permissions": {"type": "array", "items": {"type": "string", "pattern": "^[a-z_]+:(read|write)$"}},
                "events": {"type": "array", "items": {"type": "string"}},
            },
        },
        "tourniquet": {
            "type": "object",
            "additionalProperties": False,
            "required": ["webhook_url", "queue_root", "worker_mode"],
            "properties": {
                "webhook_url": {"type": "string", "pattern": "^https://"},
                "queue_root": {"type": "string", "minLength": 1},
                "worker_mode": {"enum": ["dry-run", "disabled", "live"]},
                "signature_header": {"const": GITHUB_SIGNATURE_HEADER},
            },
        },
        "secret_refs": {
            "type": "object",
            "additionalProperties": False,
            "required": ["app_id", "installation_id", "private_key_pem", "webhook_secret"],
            "properties": {
                "app_id": {"type": "string", "pattern": "^secretref:"},
                "installation_id": {"type": "string", "pattern": "^secretref:"},
                "private_key_pem": {"type": "string", "pattern": "^secretref:"},
                "webhook_secret": {"type": "string", "pattern": "^secretref:"},
            },
        },
        "policy": {
            "type": "object",
            "additionalProperties": False,
            "required": ["allowed_repositories", "allowed_base_branches", "default_worker_mode"],
            "properties": {
                "allowed_repositories": {"type": "array", "items": {"type": "string", "pattern": "^[^/]+/[^/]+$"}},
                "allowed_base_branches": {"type": "array", "items": {"type": "string"}},
                "default_worker_mode": {"enum": ["dry-run", "disabled", "live"]},
                "global_kill_switch": {"type": "boolean"},
            },
        },
    },
}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _positive_int(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _safe_id(value: str) -> bool:
    return bool(SAFE_ID_RE.fullmatch(value)) and ".." not in value and not value.startswith("-")


def _validate_safe_id(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
    elif not _safe_id(value):
        blockers.append(f"{label} must be a safe identifier")


def _validate_repo_slug(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
    elif not SAFE_REPO_RE.fullmatch(value):
        blockers.append(f"{label} must use owner/repo")


def _validate_relative_path(value: str, label: str, blockers: list[str]) -> None:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or value == ".."
        or value.startswith("../")
        or "/../" in value
        or "\\" in value
        or "://" in value
        or re.match(r"^[A-Za-z]:", value)
    ):
        blockers.append(f"{label} must stay relative and repo-safe")


def _bootstrap_secret_refs(
    args: Namespace, blockers: list[str], *, webhook_only: bool = False,
) -> dict[str, str]:
    """Select reference names only. Invalid overrides must never enter a report."""
    refs = DEFAULT_LE_COMMIS_SECRET_REFS.copy()
    for key, (dest, env_name) in SECRET_REF_SOURCES.items():
        if webhook_only and key != "webhook_secret":
            continue
        value = getattr(args, dest, None)
        source = "--" + dest.replace("_", "-")
        if value is None:
            source = env_name
            value = os.environ.get(env_name, refs[key])
        if (
            not isinstance(value, str)
            or not SECRET_REF_RE.fullmatch(value)
            or ".." in value
            or value.endswith("/")
            or SECRET_RE.search(value.removeprefix("secretref:"))
            or "github_pat_" in value.lower()
        ):
            blockers.append(f"{source} must be a safe secretref:... name, not a secret value")
            refs[key] = ""
        else:
            refs[key] = value
    return refs


def _validate_https_url(value: str, label: str, blockers: list[str], *, allow_placeholder: bool = False) -> None:
    if not value:
        blockers.append(f"{label} is required")
        return
    if not HTTPS_URL_RE.fullmatch(value):
        blockers.append(f"{label} must be an https URL")
        return
    if "example.invalid" in value and not allow_placeholder:
        blockers.append(f"{label} still points at example.invalid and must be replaced before live setup")


def _manifest_permissions(permission_specs: list[str]) -> dict[str, str]:
    permissions: dict[str, str] = {}
    for spec in permission_specs:
        if ":" not in spec:
            continue
        name, level = spec.split(":", 1)
        permissions[name] = level
    return permissions


def _github_app_manifest(
    *,
    app_name: str,
    homepage_url: str,
    callback_url: str,
    webhook_url: str,
    permissions: list[str],
    events: list[str],
    webhook_active: bool,
) -> dict[str, Any]:
    return {
        "name": app_name,
        "url": homepage_url,
        "redirect_url": callback_url,
        "hook_attributes": {"url": webhook_url, "active": webhook_active},
        "public": False,
        "default_permissions": _manifest_permissions(permissions),
        "default_events": events,
    }


def _service_templates(*, service_user: str, config_path: str, secret_refs: dict[str, str]) -> dict[str, str]:
    receiver_exec = (
        "ExecStart=/usr/bin/env speculoos tourniquet receiver "
        f"--config {config_path} "
        f"--queue-root {DEFAULT_QUEUE_ROOT} "
        f"--webhook-secret-env {DEFAULT_SECRET_ENV} "
        f"--webhook-secret-file-env {DEFAULT_SECRET_FILE_ENV} "
        "--host 127.0.0.1 --port 8765 --path /hooks/github"
    )
    worker_exec = (
        "ExecStart=/usr/bin/env speculoos tourniquet worker "
        f"--config {config_path} "
        f"--queue-root {DEFAULT_QUEUE_ROOT} "
        "--mode dry-run --poll-interval-seconds 15"
    )
    webhook_service = f"""[Unit]
Description=Speculoos Tourniquet GitHub webhook receiver
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User={service_user}
EnvironmentFile=-/etc/speculoos/le-commis-tourniquet.env
{receiver_exec}
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/var/lib/speculoos-tourniquet

[Install]
WantedBy=multi-user.target
"""
    worker_service = f"""[Unit]
Description=Speculoos Tourniquet dry-run worker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User={service_user}
EnvironmentFile=-/etc/speculoos/le-commis-tourniquet.env
{worker_exec}
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/var/lib/speculoos-tourniquet

[Install]
WantedBy=multi-user.target
"""
    ref_lines = "\n".join(f"{name}={secret_refs[key]}" for key, (_, name) in SECRET_REF_SOURCES.items())
    env_template = f"""# Speculoos Le Commis + Tourniquet environment template.
# Store secret VALUES in the approved host secret store only.
# Replace example names before deployment. Keep configured references private.
{ref_lines}
# Runtime secret injection. Prefer file-backed SecretRef material over env
# values; do not commit the target file or secret value.
SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_FILE=/run/secrets/speculoos-tourniquet-webhook-secret
"""
    return {
        "le-commis-tourniquet-webhook.service": webhook_service,
        "le-commis-tourniquet-worker.service": worker_service,
        "le-commis-tourniquet.env.example": env_template,
    }


def _dry_run_worker_plan(*, queue_root: str, budget_profile: str) -> dict[str, Any]:
    return {
        "mode": "dry-run",
        "queue_root": queue_root,
        "claim_strategy": {
            "job_lock": "one-worker-per-job-id",
            "pr_head_lock": "one-active-job-per-installation-repo-pr-head",
            "recheck_before_publish": True,
        },
        "states": ["queued", "claimed", "policy_checked", "dry_run_completed", "blocked", "failed"],
        "policy_checks": [
            "verify GitHub webhook signature before enqueue",
            "dedupe idempotency key before enqueue",
            "reject stale PR heads before any model call",
            "require maintainer opt-in for public outside-contributor events",
            "enforce global kill switch before queue claim",
        ],
        "budget": {
            "profile": budget_profile,
            "counters": ["installation", "repository", "actor", "job"],
            "dry_run_spend": 0,
            "live_spend_requires_explicit_enable": True,
        },
        "outputs": ["sanitized event envelope", "policy decision", "budget decision", "manual actions still required"],
    }


def _le_commis_bootstrap(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "le-commis bootstrap")

    app_name = _text(getattr(args, "app_name", None)) or "Le Commis"
    owner = _text(getattr(args, "owner", None)) or "fr-meyer"
    github_repo = _text(getattr(args, "github_repo", None)) or (_text(getattr(args, "repo_slug", None)) or "")
    dogfood_repo = _text(getattr(args, "dogfood_repo", None)) or github_repo
    install_scope = _text(getattr(args, "install_scope", None)) or "selected-repos"
    permissions = _list(getattr(args, "permission", [])) or list(DEFAULT_LE_COMMIS_PERMISSIONS)
    events = _list(getattr(args, "event", [])) or list(DEFAULT_LE_COMMIS_EVENTS)
    webhook_url = _text(getattr(args, "webhook_url", None)) or PLACEHOLDER_WEBHOOK_URL
    callback_url = _text(getattr(args, "callback_url", None)) or PLACEHOLDER_CALLBACK_URL
    homepage_url = _text(getattr(args, "homepage_url", None)) or "https://github.com/fr-meyer/speculoos"
    service_user = _text(getattr(args, "service_user", None)) or "openclaw"
    config_path = _text(getattr(args, "config_path", None)) or "/etc/speculoos/le-commis-tourniquet.yaml"
    queue_root = _text(getattr(args, "queue_root", None)) or "state:speculoos-tourniquet/queue"
    budget_profile = _text(getattr(args, "budget_profile", None)) or "private-low"
    secret_refs = _bootstrap_secret_refs(args, blockers)

    if github_repo:
        _validate_repo_slug(github_repo, "--github-repo", blockers)
    if dogfood_repo:
        _validate_repo_slug(dogfood_repo, "--dogfood-repo", blockers)
    _validate_safe_id(app_name.replace(" ", "-"), "--app-name", blockers)
    _validate_safe_id(owner, "--owner", blockers)
    _validate_safe_id(service_user, "--service-user", blockers)
    _validate_safe_id(budget_profile, "--budget-profile", blockers)
    _validate_https_url(homepage_url, "--homepage-url", blockers)
    _validate_https_url(webhook_url, "--webhook-url", blockers)
    _validate_https_url(callback_url, "--callback-url", blockers)
    for permission in permissions:
        _validate_safe_id(permission, "--permission", blockers)
    for event in events:
        _validate_safe_id(event, "--event", blockers)

    manual_actions = [
        "choose the final public webhook URL and manifest callback URL",
        "register or create the Le Commis GitHub App from the manifest draft or GitHub UI",
        "install the App on the selected repository scope",
        "store App ID, installation ID, private key PEM, and webhook secret in approved SecretRef-backed storage",
        "deploy the systemd units only after the receiver host and SecretRefs exist",
        "dogfood a Le Commis-authored PR and verify native Mergeguez review accepts the distinct author/reviewer split",
    ]
    blockers.extend([f"manual action required: {action}" for action in manual_actions])

    manifest = _github_app_manifest(
        app_name=app_name,
        homepage_url=homepage_url,
        callback_url=callback_url,
        webhook_url=webhook_url,
        permissions=permissions,
        events=events,
        webhook_active=bool(getattr(args, "webhook_active", False)),
    )
    config_template = {
        "github_app": {
            "name": app_name,
            "owner": owner,
            "installation_scope": install_scope,
            "repositories": [github_repo] if github_repo else [],
            "permissions": permissions,
            "events": events,
        },
        "tourniquet": {
            "webhook_url": webhook_url,
            "queue_root": queue_root,
            "worker_mode": "dry-run",
            "signature_header": GITHUB_SIGNATURE_HEADER,
        },
        "secret_refs": secret_refs,
        "policy": {
            "allowed_repositories": [github_repo] if github_repo else [],
            "allowed_base_branches": ["dev"],
            "default_worker_mode": "dry-run",
            "global_kill_switch": True,
        },
    }
    forced_bridge_contracts = {
        "le-commis pr-create": {
            "purpose": "create a user-requested Le Commis-authored PR from an already-pushed branch",
            "requires": ["allowed repo", "allowed base branch", "exact head SHA", "distinct Mergeguez reviewer"],
            "forbidden": ["merge", "tag", "ruleset", "secret readback"],
        },
        "le-commis pr-update": {
            "purpose": "update Le Commis-authored PR title/body/metadata without changing branch contents",
            "requires": ["existing PR", "allowed repo", "no secret material in body"],
            "forbidden": ["force-push", "merge", "ruleset"],
        },
        "tourniquet enqueue-review": {
            "purpose": "enqueue a dry-run review job after signature, idempotency, policy, and budget checks",
            "requires": ["verified webhook signature", "idempotency key", "policy pass", "budget pass"],
            "forbidden": ["model call in dry-run mode", "review publication before exact-head recheck"],
        },
    }

    checks.extend(
        [
            _check("le_commis_manifest_draft", "passed", "manifest emitted; no registration performed"),
            _check("le_commis_secret_ref_names", "passed" if all(secret_refs.values()) else "blocked", "SecretRef names only"),
            _check("tourniquet_webhook_signature_contract", "passed", f"{GITHUB_SIGNATURE_HEADER}/{GITHUB_SIGNATURE_PREFIX}"),
            _check("tourniquet_worker_mode", "passed", "dry-run"),
            _check("systemd_templates", "passed", "templates emitted; not installed"),
        ]
    )

    facts["le_commis_app_name"] = app_name
    facts["le_commis_install_scope"] = install_scope
    facts["tourniquet_worker_mode"] = "dry-run"
    report.update(
        {
            "status": "blocked",
            "write_boundary": {"writes": False, "external_calls": False, "secrets": False, "live_service": False},
            "manual_actions_required": manual_actions,
            "config_schema": LE_COMMIS_TOURNIQUET_CONFIG_SCHEMA,
            "config_template": config_template,
            "github_app_manifest": manifest,
            "forced_bridge_contracts": forced_bridge_contracts,
            "systemd_templates": _service_templates(service_user=service_user, config_path=config_path, secret_refs=secret_refs),
            "dry_run_worker_plan": _dry_run_worker_plan(queue_root=queue_root, budget_profile=budget_profile),
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1


def _tourniquet_bootstrap(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "tourniquet bootstrap")

    webhook_url = _text(getattr(args, "webhook_url", None)) or PLACEHOLDER_WEBHOOK_URL
    queue_root = _text(getattr(args, "queue_root", None)) or "state:speculoos-tourniquet/queue"
    budget_profile = _text(getattr(args, "budget_profile", None)) or "private-low"
    service_user = _text(getattr(args, "service_user", None)) or "openclaw"
    config_path = _text(getattr(args, "config_path", None)) or "/etc/speculoos/le-commis-tourniquet.yaml"
    secret_refs = _bootstrap_secret_refs(args, blockers, webhook_only=True)

    _validate_https_url(webhook_url, "--webhook-url", blockers)
    _validate_safe_id(budget_profile, "--budget-profile", blockers)
    _validate_safe_id(service_user, "--service-user", blockers)
    if not queue_root or ".." in queue_root or queue_root.startswith("/"):
        blockers.append("--queue-root must be a non-absolute logical/state path")

    manual_actions = [
        "choose and expose the final webhook endpoint",
        "store the webhook secret in approved SecretRef-backed storage",
        "install systemd units only after the endpoint and SecretRefs exist",
        "run the worker in dry-run mode before enabling model calls or PR review publication",
    ]
    blockers.extend([f"manual action required: {action}" for action in manual_actions])
    checks.extend(
        [
            _check("tourniquet_signature_algorithm", "passed", f"{GITHUB_SIGNATURE_HEADER} with HMAC-SHA256"),
            _check("tourniquet_webhook_secret_ref", "passed" if secret_refs["webhook_secret"] else "blocked", "SecretRef name only"),
            _check("tourniquet_queue_plan", "passed", queue_root),
            _check("tourniquet_worker_mode", "passed", "dry-run"),
            _check("systemd_templates", "passed", "templates emitted; not installed"),
        ]
    )
    facts["tourniquet_webhook_url"] = webhook_url
    facts["tourniquet_worker_mode"] = "dry-run"

    report.update(
        {
            "status": "blocked",
            "write_boundary": {"writes": False, "external_calls": False, "secrets": False, "live_service": False},
            "manual_actions_required": manual_actions,
            "webhook_verification": {
                "header": GITHUB_SIGNATURE_HEADER,
                "algorithm": "HMAC-SHA256",
                "signature_prefix": GITHUB_SIGNATURE_PREFIX,
                "verify_before_enqueue": True,
            },
            "dry_run_worker_plan": _dry_run_worker_plan(queue_root=queue_root, budget_profile=budget_profile),
            "systemd_templates": _service_templates(service_user=service_user, config_path=config_path, secret_refs=secret_refs),
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1


def _base_report(args: Namespace, command: str) -> tuple[dict[str, Any], dict[str, str], list[str], list[str], list[dict[str, str]]]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks = list(status["checks"])
    report = {
        "command": command,
        "repo": status["repo"],
        "repo_slug": status["repo_slug"],
        "task": _text(getattr(args, "task", None)) or None,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }
    return report, facts, warnings, blockers, checks


def _tourniquet_idempotency(args: Namespace, blockers: list[str], checks: list[dict[str, str]]) -> dict[str, str]:
    installation_id = _text(getattr(args, "installation_id", None))
    repository_id = _text(getattr(args, "repository_id", None))
    trigger_id = _text(getattr(args, "trigger_id", None))
    pr_number = _text(getattr(args, "pr", None))
    head_sha = _text(getattr(args, "head_sha", None))

    for label, value in (
        ("--installation-id", installation_id),
        ("--repository-id", repository_id),
        ("--trigger-id", trigger_id),
    ):
        _validate_safe_id(value, label, blockers)

    if _positive_int(pr_number) is None:
        blockers.append("tourniquet plan needs positive --pr")
    if not HEX40_RE.fullmatch(head_sha):
        blockers.append("tourniquet plan needs --head-sha as a 40-character lowercase hex SHA")

    ready = not any(
        blocker
        for blocker in blockers
        if any(token in blocker for token in ("--installation-id", "--repository-id", "--trigger-id", "--pr", "--head-sha"))
    )
    checks.append(_check("tourniquet_idempotency_key", "passed" if ready else "blocked", "installation/repo/pr/head/trigger"))

    if ready:
        idempotency_key = f"{installation_id}/{repository_id}/{pr_number}/{head_sha}/{trigger_id}"
        pr_head_key = f"{installation_id}/{repository_id}/{pr_number}/{head_sha}"
    else:
        idempotency_key = "blocked"
        pr_head_key = "blocked"

    return {
        "installation_id": installation_id,
        "repository_id": repository_id,
        "pr_number": pr_number,
        "head_sha": head_sha,
        "trigger_id": trigger_id,
        "idempotency_key": idempotency_key,
        "pr_head_key": pr_head_key,
    }


def _tourniquet_plan(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "tourniquet plan")

    event = _text(getattr(args, "event", None)) or "issue_comment"
    trigger_mode = _text(getattr(args, "trigger_mode", None)) or "maintainer-comment"
    actor_role = _text(getattr(args, "actor_role", None)) or "maintainer"
    budget_profile = _text(getattr(args, "budget_profile", None)) or "private-low"
    repo_alias = _text(getattr(args, "repo_alias", None)) or (_text(getattr(args, "repo_slug", None)) or "local")
    public_repo = bool(getattr(args, "public_repo", False))
    fork = bool(getattr(args, "fork", False))
    allow_forks = bool(getattr(args, "allow_forks", False))
    maintainer_opt_in = bool(getattr(args, "maintainer_opt_in", False))

    facts["tourniquet_event"] = event
    facts["tourniquet_trigger_mode"] = trigger_mode
    facts["tourniquet_budget_profile"] = budget_profile

    identity = _tourniquet_idempotency(args, blockers, checks)

    for label, value in (
        ("--repo-alias", repo_alias),
        ("--budget-profile", budget_profile),
    ):
        _validate_safe_id(value.replace("/", ":"), label, blockers)

    max_files = _positive_int(getattr(args, "max_files", None))
    max_patch_bytes = _positive_int(getattr(args, "max_patch_bytes", None))
    max_prompt_tokens = _positive_int(getattr(args, "max_prompt_tokens", None))
    max_completion_tokens = _positive_int(getattr(args, "max_completion_tokens", None))
    if max_files is None:
        blockers.append("tourniquet plan needs positive --max-files")
    if max_patch_bytes is None:
        blockers.append("tourniquet plan needs positive --max-patch-bytes")
    if max_prompt_tokens is None:
        blockers.append("tourniquet plan needs positive --max-prompt-tokens")
    if max_completion_tokens is None:
        blockers.append("tourniquet plan needs positive --max-completion-tokens")

    if bool(getattr(args, "global_kill_switch", False)):
        blockers.append("global kill switch is enabled; no review job may be queued")
    if public_repo and actor_role == "outside-contributor" and not maintainer_opt_in:
        blockers.append("public outside-contributor events require maintainer opt-in before paid review")
    if fork and not allow_forks:
        blockers.append("fork PR review is disabled unless --allow-forks is explicitly set")

    checks.append(_check("tourniquet_policy_event", "passed", f"{event}/{trigger_mode}"))
    checks.append(_check("tourniquet_policy_public_repo", "blocked" if public_repo and actor_role == "outside-contributor" and not maintainer_opt_in else "passed", actor_role))
    checks.append(_check("tourniquet_policy_fork", "blocked" if fork and not allow_forks else "passed", "fork" if fork else "same-repo"))
    checks.append(_check("tourniquet_budget_limits", "passed" if not any(value is None for value in (max_files, max_patch_bytes, max_prompt_tokens, max_completion_tokens)) else "blocked", budget_profile))

    event_schema = {
        "schema_version": "0.1",
        "kind": "tourniquet_event",
        "event": event,
        "trigger_mode": trigger_mode,
        "repo_alias": repo_alias,
        "actor_role": actor_role,
        "public_repo": public_repo,
        "fork": fork,
        "identity_fields": {
            "installation_id": identity["installation_id"],
            "repository_id": identity["repository_id"],
            "pr_number": identity["pr_number"],
            "head_sha": identity["head_sha"],
            "trigger_id": identity["trigger_id"],
        },
    }
    job_schema = {
        "schema_version": "0.1",
        "kind": "tourniquet_review_job",
        "idempotency_key": identity["idempotency_key"],
        "pr_head_key": identity["pr_head_key"],
        "states": ["queued", "running", "succeeded", "failed", "cancelled", "superseded", "skipped"],
        "duplicate_run_policy": {
            "dedupe_before_queue": True,
            "one_active_job_per_pr_head": True,
            "recheck_before_model_call": True,
            "recheck_before_publish": True,
            "supersede_on_head_change": True,
        },
        "policy": {
            "decision": "blocked" if blockers else "queue_review",
            "public_repo_requires_maintainer_opt_in": public_repo,
            "fork_review_allowed": allow_forks,
            "review_only": True,
        },
        "budget": {
            "profile": budget_profile,
            "max_files": max_files,
            "max_patch_bytes": max_patch_bytes,
            "max_prompt_tokens": max_prompt_tokens,
            "max_completion_tokens": max_completion_tokens,
            "ledger_counters": ["installation", "repository", "actor", "job"],
            "spend_before_policy": False,
        },
        "non_goals": [
            "no live webhook deployment",
            "no GitHub App administration",
            "no model call",
            "no PR review publication",
            "no push, merge, release, project, credential, or ruleset mutation",
        ],
    }

    report.update(
        {
            "status": "blocked" if blockers else "ok",
            "write_boundary": {"writes": False, "external_calls": False, "live_webhook": False},
            "event_schema": event_schema,
            "job_schema": job_schema,
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _le_commis_plan(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "le-commis plan")

    app_name = _text(getattr(args, "app_name", None)) or "Le Commis"
    owner = _text(getattr(args, "owner", None)) or "fr-meyer"
    github_repo = _text(getattr(args, "github_repo", None)) or (_text(getattr(args, "repo_slug", None)) or "")
    install_scope = _text(getattr(args, "install_scope", None)) or "selected-repos"
    dogfood_repo = _text(getattr(args, "dogfood_repo", None)) or github_repo
    permissions = _list(getattr(args, "permission", [])) or list(DEFAULT_LE_COMMIS_PERMISSIONS)

    if github_repo:
        _validate_repo_slug(github_repo, "--github-repo", blockers)
    if dogfood_repo:
        _validate_repo_slug(dogfood_repo, "--dogfood-repo", blockers)
    for permission in permissions:
        _validate_safe_id(permission, "--permission", blockers)

    blockers.extend(
        [
            "Le Commis setup is approval-gated; no GitHub App is created by this command",
            "host-held GitHub App private key SecretRef is required before apply",
            "host-held webhook secret SecretRef is required before webhook enablement",
            "forced-bridge commands and dogfood proof are required before routine use",
        ]
    )
    checks.append(_check("le_commis_approval_gate", "blocked", "manual GitHub App setup required"))

    proposal = {
        "schema_version": "0.1",
        "kind": "le_commis_setup_proposal",
        "app_identity": {"name": app_name, "owner": owner, "install_scope": install_scope},
        "installation_scope": {"repositories": [github_repo] if github_repo else [], "all_repositories": install_scope == "all-repos"},
        "permissions": permissions,
        "secret_refs_required": [
            "github_app_private_key_secret_ref",
            "github_app_webhook_secret_ref",
        ],
        "host_config_required": [
            "app_id",
            "installation_id",
            "private_key_secret_ref",
            "webhook_secret_ref",
            "allowed_repositories",
            "allowed_branch_policies",
        ],
        "forced_bridge_commands": [
            "le-commis pr-create",
            "le-commis pr-update",
            "mergeguez review-listener",
            "mergeguez pr-state",
        ],
        "dogfood": {
            "repo": dogfood_repo or None,
            "required_evidence": [
                "Le Commis-authored PR targeting dev",
                "Mergeguez native review accepts Le Commis PR author as distinct actor",
                "exact-head merge-plan remains gated by review evidence",
                "branch cleanup and post-merge readback remain separate from review authority",
            ],
        },
        "non_goals": [
            "no app creation",
            "no installation",
            "no private key generation or storage",
            "no webhook endpoint deployment",
            "no PR creation",
        ],
    }

    facts["le_commis_app_name"] = app_name
    facts["le_commis_install_scope"] = install_scope
    report.update(
        {
            "status": "blocked",
            "write_boundary": {"writes": False, "external_calls": False, "secrets": False},
            "proposal": proposal,
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1


def _ruleset_plan(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "ruleset plan")

    branch = _text(getattr(args, "branch", None)) or "dev"
    enforcement = _text(getattr(args, "enforcement", None)) or "evaluate"
    required_checks = _list(getattr(args, "required_check", [])) or ["Mergeguez review"]
    require_conversation_resolution = bool(getattr(args, "require_conversation_resolution", False))
    require_pr_review = bool(getattr(args, "require_pr_review", False))

    _validate_safe_id(branch.replace("/", ":"), "--branch", blockers)
    for check in required_checks:
        if not check or len(check) > 120:
            blockers.append("--required-check entries must be short non-empty names")

    checks.append(_check("ruleset_no_write_boundary", "passed", "proposal only"))
    checks.append(_check("ruleset_required_checks", "passed" if required_checks else "blocked", str(len(required_checks))))
    if enforcement == "active":
        warnings.append("active enforcement is a proposal only; applying it needs explicit maintainer approval")

    proposal = {
        "schema_version": "0.1",
        "kind": "github_ruleset_proposal",
        "target": {"branch": branch, "repository": _text(getattr(args, "repo_slug", None)) or None},
        "enforcement": enforcement,
        "required_status_checks": required_checks,
        "require_pull_request": True,
        "require_pr_review": require_pr_review,
        "require_conversation_resolution": require_conversation_resolution,
        "mergeguez_review_gate": {
            "required": True,
            "reviewed_head_must_match": True,
            "blocking_findings_must_be_zero": True,
            "fallback_only_review_rejected": True,
        },
        "approval_required_before_apply": True,
        "rollback_plan": [
            "switch ruleset enforcement to evaluate",
            "remove newly required checks only after maintainer approval",
            "verify merge-plan still blocks without exact-head review evidence",
        ],
        "non_goals": [
            "no GitHub ruleset write",
            "no branch protection write",
            "no repository admin mutation",
        ],
    }

    facts["ruleset_branch"] = branch
    facts["ruleset_enforcement"] = enforcement
    report.update(
        {
            "status": "blocked" if blockers else "ok",
            "write_boundary": {"writes": False, "external_calls": False, "admin": False},
            "proposal": proposal,
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def tourniquet_command(args: Namespace) -> int:
    if getattr(args, "tourniquet_command", None) == "receiver":
        return receiver_command(args)
    if getattr(args, "tourniquet_command", None) == "worker":
        return worker_command(args)
    if getattr(args, "tourniquet_command", None) == "bootstrap":
        return _tourniquet_bootstrap(args)
    if getattr(args, "tourniquet_command", None) == "plan":
        return _tourniquet_plan(args)
    return _tourniquet_plan(args)


def le_commis_command(args: Namespace) -> int:
    if getattr(args, "le_commis_command", None) == "bootstrap":
        return _le_commis_bootstrap(args)
    if getattr(args, "le_commis_command", None) == "plan":
        return _le_commis_plan(args)
    return _le_commis_plan(args)


def ruleset_command(args: Namespace) -> int:
    if getattr(args, "ruleset_command", None) == "plan":
        return _ruleset_plan(args)
    return _ruleset_plan(args)
