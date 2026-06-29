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
    facts.update(
        {
            "release_tag": tag or "missing",
            "expected_target_sha": expected_target or "missing",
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

    if expected_target and not re.fullmatch(r"[0-9a-f]{40}", expected_target):
        blockers.append("--expected-target must be a full lowercase 40-character commit SHA")
        checks.append(_check("expected_target", "blocked", expected_target))

    tag_object_sha = ""
    tag_target_sha = ""
    if tag_is_valid:
        tag_object_sha, tag_error = _git(repo, "rev-parse", "--verify", f"{tag}^{{tag}}")
        if tag_error:
            blockers.append(f"release tag {tag} is missing or is not annotated: {tag_error}")
            checks.append(_check("annotated_tag_object", "blocked", tag_error[:300]))
        else:
            facts["tag_object_sha"] = tag_object_sha
            checks.append(_check("annotated_tag_object", "passed", tag_object_sha))

        tag_target_sha, target_error = _git(repo, "rev-parse", "--verify", f"{tag}^{{}}")
        if target_error:
            blockers.append(f"release tag {tag} target could not be resolved: {target_error}")
            checks.append(_check("tag_target", "blocked", target_error[:300]))
        else:
            facts["tag_target_sha"] = tag_target_sha
            checks.append(_check("tag_target", "passed", tag_target_sha))

    if expected_target and tag_target_sha and expected_target != tag_target_sha:
        blockers.append(f"release tag target {tag_target_sha} does not match expected {expected_target}")
        checks.append(_check("expected_target", "blocked", f"{tag_target_sha} != {expected_target}"))
    elif expected_target and tag_target_sha:
        checks.append(_check("expected_target", "passed", expected_target))

    release_evidence = {
        "tag": tag or None,
        "annotated": bool(tag_object_sha),
        "tag_object_sha": tag_object_sha or None,
        "tag_target_sha": tag_target_sha or None,
        "expected_target_sha": expected_target or None,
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
