"""Canonical fail-closed publish + Mergeguez review request orchestration."""

from __future__ import annotations

import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .github_pr_state import _broker_repo_alias, _mergeguez_evidence, _run_broker
from .publish_check import collect_publish_check
from .reporting import emit_report
from .role_models import canonical_role_bindings, validate_mergeguez_review_policy
from .request_review import collect_request_review
from .surfaces import default_broker_command

SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
PR_URL_RE = re.compile(r"/pull/(\d+)(?:\b|$)")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _dependency_report_blockers(
    report: dict[str, Any],
    *,
    stage: str,
    accepted_statuses: set[str],
) -> list[str]:
    if not isinstance(report, dict):
        return [f"{stage} returned a malformed dependency report"]
    if not isinstance(report.get("status"), str):
        return [f"{stage} returned a dependency report with missing or invalid status"]
    raw_blockers = report.get("blockers")
    if not isinstance(raw_blockers, list):
        return [f"{stage} returned a dependency report with missing or invalid blockers"]
    blockers = [str(blocker) for blocker in raw_blockers if str(blocker).strip()]
    status = _safe_text(report.get("status")).lower()
    if status not in accepted_statuses and not blockers:
        blockers.append(f"{stage} returned non-success status without blocker details: {status or 'missing'}")
    return blockers


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _dependency_exception_blocker(stage: str, exc: Exception) -> str:
    try:
        detail = str(exc).strip()
    except Exception:
        detail = ""
    suffix = f": {detail[:500]}" if detail else ""
    return f"{stage} dependency raised {type(exc).__name__}{suffix}"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _git_stdout(repo: Path, *args: str) -> tuple[str, str | None]:
    result = _git(repo, *args)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return "", detail[:500] or f"git {' '.join(args)} failed"
    return result.stdout.strip(), None


def _parse_pr_number(value: object) -> str:
    text = _safe_text(value)
    if text.isdigit() and int(text) > 0:
        return text
    match = PR_URL_RE.search(text)
    if match:
        return match.group(1)
    return ""


def _pr_scope_blockers(
    payload: object,
    *,
    args: Namespace,
    pr_number: str,
    branch: str,
    stage: str,
    expected_head_sha: str | None = None,
) -> list[str]:
    if not isinstance(payload, dict):
        return [f"{stage} returned a malformed PR state payload"]
    expected_repo = _safe_text(getattr(args, "repo_slug", None))
    actual_repo = _safe_text(payload.get("repo"))
    blockers: list[str] = []
    if expected_repo and actual_repo != expected_repo:
        blockers.append(f"{stage} repository mismatch: expected {expected_repo}, got {actual_repo or 'missing'}")
    actual_number = _parse_pr_number(payload.get("number"))
    if actual_number != pr_number:
        blockers.append(f"{stage} PR number mismatch: expected {pr_number}, got {actual_number or 'missing'}")
    if _safe_text(payload.get("state")).lower() != "open":
        blockers.append(f"{stage} PR is not open: {_safe_text(payload.get('state')) or 'missing'}")
    if payload.get("draft") is not False:
        blockers.append(f"{stage} PR draft state is not explicitly false")

    base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
    for label, ref_payload in (("base", base), ("head", head)):
        if expected_repo and _safe_text(ref_payload.get("repo")) != expected_repo:
            blockers.append(
                f"{stage} {label} repository mismatch: expected {expected_repo}, "
                f"got {_safe_text(ref_payload.get('repo')) or 'missing'}"
            )
    if _safe_text(base.get("ref")) != _safe_text(getattr(args, "base", None)):
        blockers.append(
            f"{stage} PR base mismatch: expected {_safe_text(getattr(args, 'base', None))}, "
            f"got {_safe_text(base.get('ref')) or 'missing'}"
        )
    if _safe_text(head.get("ref")) != branch:
        blockers.append(f"{stage} PR head branch mismatch: expected {branch}, got {_safe_text(head.get('ref')) or 'missing'}")
    if expected_head_sha and _safe_text(head.get("sha")).lower() != expected_head_sha.lower():
        blockers.append(
            f"{stage} PR head SHA mismatch: expected {expected_head_sha.lower()}, "
            f"got {_safe_text(head.get('sha')).lower() or 'missing'}"
        )
    return blockers


def _read_body(repo: Path, pr_body: str | None, blockers: list[str]) -> str:
    if not pr_body:
        blockers.append("publish-review needs --pr-body for publish-check and PR creation")
        return ""
    path = Path(pr_body)
    if not path.is_absolute():
        path = repo / path
    try:
        body = path.read_text(encoding="utf-8")
    except OSError as exc:
        blockers.append(f"could not read --pr-body: {exc}")
        return ""
    if not body.strip():
        blockers.append("PR body is empty")
    return body


def _broker_command(args: Namespace) -> str:
    return _safe_text(getattr(args, "broker_command", None)) or default_broker_command()


def _run_text_command(command: list[str], *, stdin: str | None = None) -> tuple[str, str | None]:
    try:
        result = subprocess.run(
            command,
            input=stdin,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as exc:
        return "", f"broker command failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return "", f"broker command failed: {detail[:500]}"
    return result.stdout.strip(), None


def _run_push_branch(args: Namespace, branch: str, expected_head_sha: str) -> tuple[dict[str, str], str | None]:
    broker = _broker_command(args)
    repo_alias = _broker_repo_alias(args)
    command = [
        broker,
        "push-branch",
        repo_alias,
        branch,
        "--base",
        args.base,
        "--expected-sha",
        expected_head_sha,
    ]
    if getattr(args, "force_with_lease", False):
        command.append("--force-with-lease")
    output, error = _run_text_command(command)
    if error:
        return {}, error
    return {"output": output, "repo_alias": repo_alias, "branch": branch, "base": args.base}, None


def _run_create_pr(args: Namespace, branch: str, body: str) -> tuple[dict[str, str], str | None]:
    broker = _broker_command(args)
    repo_alias = _broker_repo_alias(args)
    title = _safe_text(getattr(args, "title", None))
    command = [broker, "create-pr", repo_alias, branch, "--base", args.base, "--title", title]
    if getattr(args, "as_user", False):
        command.append("--as-user")
        expected_user_login = _safe_text(getattr(args, "expected_user_login", None))
        if expected_user_login:
            command.extend(["--expected-user-login", expected_user_login])
    output, error = _run_text_command(command, stdin=body)
    if error:
        return {}, error
    pr_number = _parse_pr_number(output)
    return {"output": output, "pr_number": pr_number, "url": output if output.startswith("http") else ""}, None


def _post_request_state(args: Namespace, pr_number: str, branch: str, expected_head_sha: str) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[str]]:
    facts: dict[str, Any] = {}
    checks: list[dict[str, str]] = []
    warnings: list[str] = []
    blockers: list[str] = []
    payload, error = _run_broker(args, pr_number)
    if error:
        blockers.append(error)
        checks.append(_check("post_request_pr_state", "blocked", error))
        return facts, checks, warnings, blockers
    if not payload:
        blockers.append("post-request broker pr-state returned no payload")
        checks.append(_check("post_request_pr_state", "blocked", "missing payload"))
        return facts, checks, warnings, blockers

    checks_payload = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
    base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
    base_ref = _safe_text(base.get("ref"))
    head_ref = _safe_text(head.get("ref"))
    head_sha = _safe_text(head.get("sha")).lower()
    evidence = _mergeguez_evidence(payload, checks_payload, head_sha)
    evidence_status = _safe_text(evidence.get("status")).lower() or "missing"
    facts.update(
        {
            "post_request_pr_number": _safe_text(payload.get("number")),
            "post_request_pr_state": _safe_text(payload.get("state")),
            "post_request_pr_url": _safe_text(payload.get("html_url")),
            "post_request_base_branch": base_ref,
            "post_request_head_branch": head_ref,
            "post_request_head_sha": head_sha,
            "post_request_mergeguez_review_status": evidence_status,
            "post_request_mergeguez_reviewed_head_sha": _safe_text(evidence.get("reviewed_head_sha")),
            "post_request_mergeguez_evidence_ref": _safe_text(evidence.get("evidence_ref")),
        }
    )
    checks.append(_check("post_request_pr_state", "passed", "broker pr-state read"))
    scope_blockers = _pr_scope_blockers(
        payload,
        args=args,
        pr_number=pr_number,
        branch=branch,
        stage="post-request",
        expected_head_sha=expected_head_sha,
    )
    if scope_blockers:
        blockers.extend(scope_blockers)
        checks.append(_check("post_request_pr_scope", "blocked", f"{len(scope_blockers)} blocker(s)"))
    else:
        checks.extend(
            [
                _check("post_request_base", "passed", base_ref),
                _check("post_request_head_branch", "passed", head_ref),
                _check("post_request_head_sha", "passed", head_sha),
                _check("post_request_pr_scope", "passed", "repo/open/non-draft/number/base/head verified"),
            ]
        )
    if evidence_status in {"approved", "passed", "success"}:
        checks.append(_check("mergeguez_review_completion", "passed", evidence_status))
    else:
        warnings.append(f"Mergeguez review is not complete yet after request: {evidence_status}")
        checks.append(_check("mergeguez_review_completion", "warning", evidence_status))
    return facts, checks, warnings, blockers


def collect_publish_review(args: Namespace) -> dict[str, Any]:
    repo = Path(_safe_text(getattr(args, "repo", ".")) or ".").resolve()
    facts: dict[str, str] = {
        "broker_command": _broker_command(args),
        "broker_repo": _broker_repo_alias(args),
        "base": args.base,
        "dry_run": "true" if getattr(args, "dry_run", False) else "false",
        "confirm_publish": "true" if getattr(args, "confirm_publish", False) else "false",
        "confirm_request_review": "true" if getattr(args, "confirm_request_review", False) else "false",
    }
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    push_result: dict[str, Any] = {}
    create_pr_result: dict[str, Any] = {}
    request_review_report: dict[str, Any] = {}
    post_request_facts: dict[str, Any] = {}

    # This combined command can only invoke the legacy reviewer. Check its
    # policy before any branch push or PR creation, including in dry-run.
    blockers.extend(validate_mergeguez_review_policy(repo, canonical_role_bindings()["review_model"]))
    if any(getattr(args, key, None) is not None for key in (
        "boussole_evidence_file", "boussole_evidence_sha256", "boussole_advisory_selection",
        "boussole_advisory_context_digest", "boussole_advisory_request_digest",
    )):
        blockers.append("legacy publish-review cannot honor task evidence options")


    try:
        publish_check_report = collect_publish_check(args)
    except Exception as exc:
        publish_check_report = {
            "status": "blocked",
            "blockers": [_dependency_exception_blocker("publish-check", exc)],
            "checks": [],
        }
    publish_blockers = _dependency_report_blockers(
        publish_check_report,
        stage="publish-check",
        accepted_statuses={"ok"},
    )
    if publish_blockers:
        blockers.extend(publish_blockers)
        checks.append(_check("publish_check", "blocked", f"{len(publish_blockers)} blocker(s)"))
    else:
        checks.append(_check("publish_check", "passed", "publish packet accepted"))

    branch = _safe_text(getattr(args, "branch", None))
    if not branch:
        current_branch, error = _git_stdout(repo, "branch", "--show-current")
        if error:
            blockers.append(f"could not resolve current branch: {error}")
            checks.append(_check("branch", "blocked", "missing --branch"))
        else:
            branch = current_branch
    if not branch:
        blockers.append("publish-review needs --branch or a checked-out branch")
        checks.append(_check("branch", "blocked", "missing"))
    else:
        facts["branch"] = branch
        checks.append(_check("branch", "passed", branch))

    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()
    if branch:
        local_head_sha, error = _git_stdout(repo, "rev-parse", "--verify", branch)
        if error:
            blockers.append(f"could not resolve branch head: {error}")
            checks.append(_check("local_head_sha", "blocked", branch))
        elif not SHA_RE.fullmatch(local_head_sha):
            blockers.append(f"local branch head is not a 40-character SHA: {local_head_sha}")
            checks.append(_check("local_head_sha", "blocked", local_head_sha))
        else:
            facts["local_head_sha"] = local_head_sha.lower()
            checks.append(_check("local_head_sha", "passed", local_head_sha.lower()))
            if expected_head_sha and expected_head_sha != local_head_sha.lower():
                blockers.append(
                    f"--expected-head-sha mismatch: expected {expected_head_sha}, local {branch} is {local_head_sha.lower()}"
                )
                checks.append(_check("expected_head_sha", "blocked", expected_head_sha))
            else:
                expected_head_sha = local_head_sha.lower()
                checks.append(_check("expected_head_sha", "passed", expected_head_sha))
    if not expected_head_sha or not SHA_RE.fullmatch(expected_head_sha):
        blockers.append("publish-review needs a resolvable 40-character expected head SHA")
        checks.append(_check("expected_head_sha", "blocked", expected_head_sha or "missing"))
    facts["expected_head_sha"] = expected_head_sha

    body = _read_body(repo, getattr(args, "pr_body", None), blockers)
    title = _safe_text(getattr(args, "title", None))
    pr_number = _parse_pr_number(getattr(args, "pr", None))
    if not pr_number and not title:
        blockers.append("creating a PR needs --title")
        checks.append(_check("title", "blocked", "missing"))
    elif title:
        checks.append(_check("title", "passed", title[:120]))

    if getattr(args, "dry_run", False):
        status = "blocked" if blockers else "planned"
        checks.append(_check("write_boundary", "passed", "dry-run; no branch push, PR creation, or review request"))
        return {
            "command": "publish-review",
            "repo": str(repo),
            "repo_slug": getattr(args, "repo_slug", None),
            "status": status,
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "publish_check": publish_check_report,
            "push_result": push_result,
            "create_pr_result": create_pr_result,
            "request_review": request_review_report,
            "post_request_state": post_request_facts,
        }

    if not getattr(args, "confirm_publish", False):
        blockers.append("live publish needs --confirm-publish")
        checks.append(_check("confirm_publish", "blocked", "missing --confirm-publish"))
    if not getattr(args, "confirm_request_review", False):
        blockers.append("live Mergeguez request needs --confirm-request-review")
        checks.append(_check("confirm_request_review", "blocked", "missing --confirm-request-review"))
    if blockers:
        return {
            "command": "publish-review",
            "repo": str(repo),
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "publish_check": publish_check_report,
            "push_result": push_result,
            "create_pr_result": create_pr_result,
            "request_review": request_review_report,
            "post_request_state": post_request_facts,
        }

    if pr_number:
        pre_publish_payload, pre_publish_error = _run_broker(args, pr_number)
        if pre_publish_error:
            blockers.append(pre_publish_error)
            checks.append(_check("pre_publish_pr_state", "blocked", pre_publish_error))
        else:
            pre_publish_blockers = _pr_scope_blockers(
                pre_publish_payload,
                args=args,
                pr_number=pr_number,
                branch=branch,
                stage="pre-publish",
            )
            if pre_publish_blockers:
                blockers.extend(pre_publish_blockers)
                checks.append(_check("pre_publish_pr_scope", "blocked", f"{len(pre_publish_blockers)} blocker(s)"))
            else:
                checks.append(_check("pre_publish_pr_scope", "passed", "repo/open/non-draft/number/base/head verified"))
    if blockers:
        return {
            "command": "publish-review",
            "repo": str(repo),
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "publish_check": publish_check_report,
            "push_result": push_result,
            "create_pr_result": create_pr_result,
            "request_review": request_review_report,
            "post_request_state": post_request_facts,
        }

    push_result, error = _run_push_branch(args, branch, expected_head_sha)
    if error:
        blockers.append(error)
        checks.append(_check("broker_push_branch", "blocked", error))
    else:
        checks.append(_check("broker_push_branch", "passed", push_result.get("output", "pushed")))

    if not blockers:
        if pr_number:
            checks.append(_check("pr_selection", "passed", f"existing PR #{pr_number}"))
        else:
            create_pr_result, error = _run_create_pr(args, branch, body)
            if error:
                blockers.append(error)
                checks.append(_check("broker_create_pr", "blocked", error))
            else:
                pr_number = _parse_pr_number(create_pr_result.get("pr_number") or create_pr_result.get("url") or create_pr_result.get("output"))
                checks.append(_check("broker_create_pr", "passed", create_pr_result.get("url") or create_pr_result.get("output", "created")))
                if not pr_number:
                    blockers.append("broker create-pr did not return a parseable PR URL/number")
                    checks.append(_check("pr_number", "blocked", create_pr_result.get("output", "missing")))
    if pr_number:
        facts["pr_number"] = pr_number

    if not blockers:
        # publish-check already validated the publication task. The legacy
        # adapter cannot accept a separate exact-head task binding.
        review_args = Namespace(**{key: value for key, value in vars(args).items() if key != "task"})
        review_args.reviewer = "mergeguez"
        review_args.pr = pr_number
        review_args.expected_base = args.base
        review_args.expected_head_branch = branch
        review_args.expected_head_sha = expected_head_sha
        review_args.force = getattr(args, "force_review_request", False)
        review_args.confirm_request = True
        review_args.dry_run = False
        try:
            request_review_report = collect_request_review(review_args)
        except Exception as exc:
            request_review_report = {
                "status": "blocked",
                "blockers": [_dependency_exception_blocker("request-review", exc)],
                "checks": [],
            }
        request_status = _safe_text(request_review_report.get("status"))
        request_blockers = _dependency_report_blockers(
            request_review_report,
            stage="request-review",
            accepted_statuses={"requested", "ok"},
        )
        if request_blockers:
            blockers.extend(request_blockers)
            checks.append(_check("request_review", "blocked", request_status or "unknown"))
        else:
            checks.append(_check("request_review", "passed", request_status))

    if not blockers:
        post_request_facts, post_checks, post_warnings, post_blockers = _post_request_state(
            args,
            pr_number,
            branch,
            expected_head_sha,
        )
        facts.update({key: str(value) for key, value in post_request_facts.items()})
        checks.extend(post_checks)
        warnings.extend(post_warnings)
        blockers.extend(post_blockers)

    if blockers:
        status = "blocked"
    elif facts.get("post_request_mergeguez_review_status") in {"approved", "passed", "success"}:
        status = "review-current"
    else:
        status = "requested"

    return {
        "command": "publish-review",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "publish_check": publish_check_report,
        "push_result": push_result,
        "create_pr_result": create_pr_result,
        "request_review": request_review_report,
        "post_request_state": post_request_facts,
    }


def publish_review_command(args: Namespace) -> int:
    report = collect_publish_review(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"planned", "requested", "review-current"} else 1
