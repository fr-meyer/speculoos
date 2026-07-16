"""Local release tag evidence capture."""

from __future__ import annotations

import json
import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status
from .surfaces import broker_repo_alias

STABLE_RELEASE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _clean(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _git(repo: Path, *args: str) -> tuple[str, str | None]:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return "", detail or f"git {' '.join(args)} failed"
    return result.stdout.strip(), None


def _write_output(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _broker_release_readback(
    *,
    broker_command: str,
    broker_repo: str,
    tag: str,
    expected_target: str,
) -> tuple[dict[str, Any], str | None]:
    command = [
        broker_command,
        "release",
        broker_repo,
        "--tag",
        tag,
        "--target",
        expected_target,
        "--dry-run",
        "--json",
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
    except OSError as exc:
        return {}, f"broker release readback failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return {}, f"broker release readback failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"broker release readback returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "broker release readback JSON must be an object"

    allowed = {
        "repo",
        "tag",
        "target_sha",
        "release_branch",
        "release_branch_sha",
        "tag_exists",
        "tag_target_sha",
        "release_exists",
        "release_url",
        "dry_run",
        "would_create_tag",
        "would_create_release",
    }
    return {key: payload.get(key) for key in allowed if key in payload}, None


def _broker_evidence_errors(
    payload: dict[str, Any],
    *,
    tag: str,
    expected_target: str,
    expected_repo_slug: str,
) -> list[str]:
    errors: list[str] = []
    if payload.get("dry_run") is not True:
        errors.append("broker release readback did not prove its dry-run boundary")
    if _clean(payload.get("tag")) != tag:
        errors.append(f"broker release tag {_clean(payload.get('tag')) or 'missing'} does not match {tag}")
    if expected_repo_slug and _clean(payload.get("repo")) != expected_repo_slug:
        errors.append(
            f"broker repository {_clean(payload.get('repo')) or 'missing'} does not match {expected_repo_slug}"
        )
    if payload.get("tag_exists") is not True:
        errors.append(f"broker release readback did not find tag {tag}")
    if payload.get("release_exists") is not True:
        errors.append(f"broker release readback did not find GitHub Release {tag}")

    broker_target = _clean(payload.get("tag_target_sha")).lower()
    if not re.fullmatch(r"[0-9a-f]{40}", broker_target):
        errors.append("broker release readback returned an invalid or missing tag target SHA")
    elif broker_target != expected_target:
        errors.append(f"broker tag target {broker_target} does not match expected {expected_target}")

    for key, label in (("target_sha", "requested target"), ("release_branch_sha", "release branch")):
        value = _clean(payload.get(key)).lower()
        if value != expected_target:
            errors.append(f"broker {label} SHA {value or 'missing'} does not match expected {expected_target}")

    release_url = _clean(payload.get("release_url"))
    if not release_url.startswith("https://") or f"/releases/tag/{tag}" not in release_url:
        errors.append("broker release readback returned an invalid or missing GitHub Release URL")
    return errors


def release_evidence_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    tag = _clean(getattr(args, "release_tag", None))
    expected_target = _clean(getattr(args, "expected_target", None)).lower()
    output = _clean(getattr(args, "output", None))
    broker_command = _clean(getattr(args, "broker_command", None))
    explicit_broker_repo = _clean(getattr(args, "broker_repo", None))
    broker_requested = bool(broker_command)
    resolved_broker_repo = broker_repo_alias(repo, args.repo_slug, explicit_broker_repo) if broker_requested else ""
    facts.update(
        {
            "release_tag": tag or "missing",
            "expected_target_sha": expected_target or "missing",
            "broker_readback": "enabled" if broker_requested else "disabled",
            "broker_repo": resolved_broker_repo or "not-requested",
            "write_mode": "output-file" if output else "read-only",
        }
    )

    tag_is_valid = False
    if not tag:
        blockers.append("release-evidence needs --release-tag")
        checks.append(_check("release_tag", "blocked", "missing"))
    elif not STABLE_RELEASE_TAG.fullmatch(tag):
        blockers.append("release-evidence --release-tag must be a stable SemVer tag like v0.5.10")
        checks.append(_check("release_tag", "blocked", tag))
    else:
        tag_is_valid = True
        checks.append(_check("release_tag", "passed", tag))

    expected_target_valid = bool(expected_target and re.fullmatch(r"[0-9a-f]{40}", expected_target))
    if expected_target and not expected_target_valid:
        blockers.append("--expected-target must be a full lowercase 40-character commit SHA")
        checks.append(_check("expected_target", "blocked", expected_target))
    elif broker_requested and not expected_target:
        blockers.append("broker-aware release-evidence needs --expected-target")
        checks.append(_check("expected_target", "blocked", "missing for broker readback"))
    if explicit_broker_repo and not broker_requested:
        blockers.append("--broker-repo needs --broker-command")
        checks.append(_check("broker_readback", "blocked", "broker command missing"))

    tag_object_sha = ""
    tag_target_sha = ""
    tag_error: str | None = None
    target_error: str | None = None
    if tag_is_valid:
        tag_object_sha, tag_error = _git(repo, "rev-parse", "--verify", f"{tag}^{{tag}}")
        if not tag_error:
            facts["tag_object_sha"] = tag_object_sha

        tag_target_sha, target_error = _git(repo, "rev-parse", "--verify", f"{tag}^{{}}")
        if not target_error:
            facts["tag_target_sha"] = tag_target_sha

    broker_payload: dict[str, Any] = {}
    broker_errors: list[str] = []
    if broker_requested and tag_is_valid and expected_target_valid:
        broker_payload, broker_error = _broker_release_readback(
            broker_command=broker_command,
            broker_repo=resolved_broker_repo,
            tag=tag,
            expected_target=expected_target,
        )
        if broker_error:
            broker_errors.append(broker_error)
        else:
            broker_errors.extend(
                _broker_evidence_errors(
                    broker_payload,
                    tag=tag,
                    expected_target=expected_target,
                    expected_repo_slug=_clean(args.repo_slug),
                )
            )
        if broker_errors:
            blockers.extend(broker_errors)
            checks.append(_check("broker_release_readback", "blocked", broker_errors[0][:300]))
        else:
            checks.extend(
                [
                    _check("broker_release_readback", "passed", _clean(broker_payload.get("release_url"))),
                    _check("broker_tag_target", "passed", _clean(broker_payload.get("tag_target_sha"))),
                    _check("broker_dry_run_boundary", "passed", "no tag or release writes performed"),
                ]
            )
    broker_verified = broker_requested and bool(broker_payload) and not broker_errors

    if tag_error:
        detail = tag_error[:300]
        if broker_verified:
            warnings.append(f"local release tag object unavailable; verified broker evidence used: {detail}")
            checks.append(_check("annotated_tag_object", "warning", detail))
        else:
            blockers.append(f"release tag {tag} is missing or is not annotated: {tag_error}")
            checks.append(_check("annotated_tag_object", "blocked", detail))
    elif tag_object_sha:
        checks.append(_check("annotated_tag_object", "passed", tag_object_sha))

    if target_error:
        detail = target_error[:300]
        if broker_verified:
            warnings.append(f"local release tag target unavailable; verified broker evidence used: {detail}")
            checks.append(_check("tag_target", "warning", detail))
        else:
            blockers.append(f"release tag {tag} target could not be resolved: {target_error}")
            checks.append(_check("tag_target", "blocked", detail))
    elif tag_target_sha:
        checks.append(_check("tag_target", "passed", tag_target_sha))

    local_target_matches = bool(expected_target and tag_target_sha and expected_target == tag_target_sha)
    if expected_target and tag_target_sha and not local_target_matches:
        detail = f"{tag_target_sha} != {expected_target}"
        if broker_verified:
            warnings.append(f"local release tag target is stale; verified broker evidence used: {detail}")
            checks.append(_check("expected_target", "warning", detail))
        else:
            blockers.append(f"release tag target {tag_target_sha} does not match expected {expected_target}")
            checks.append(_check("expected_target", "blocked", detail))
    elif local_target_matches:
        checks.append(_check("expected_target", "passed", expected_target))

    evidence_source = "local"
    final_target_sha = tag_target_sha
    if broker_verified:
        evidence_source = "local+broker" if tag_object_sha and local_target_matches else "broker"
        final_target_sha = _clean(broker_payload.get("tag_target_sha"))
    facts["evidence_source"] = evidence_source
    canonical_tag_object_sha = tag_object_sha if evidence_source != "broker" else ""

    release_evidence = {
        "source": evidence_source,
        "tag": tag or None,
        "annotated": True if canonical_tag_object_sha else None,
        "tag_object_sha": canonical_tag_object_sha or None,
        "tag_target_sha": final_target_sha or None,
        "expected_target_sha": expected_target or None,
        "release_exists": broker_payload.get("release_exists") if broker_verified else None,
        "release_url": broker_payload.get("release_url") if broker_verified else None,
        "broker": broker_payload if broker_verified else None,
    }
    report = {
        "command": "release-evidence",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "release_evidence": release_evidence,
    }
    if output and not blockers:
        output_path = Path(output)
        if not output_path.is_absolute():
            output_path = repo / output_path
        report["output"] = str(output_path)
        report["facts"]["output"] = str(output_path)
        _write_output(output_path, report)

    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
