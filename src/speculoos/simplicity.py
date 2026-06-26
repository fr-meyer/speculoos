"""Ponytail-style simplicity evidence."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status

LEAN_TEXT = "Lean already. Ship."
PONYTAIL_UNAVAILABLE_SUMMARY = "Native Ponytail review evidence missing; install/run Ponytail to populate this source."
NET_RE = re.compile(r"\bnet:\s*-?(?P<count>\d+)\s+lines?\s+possible\b", re.IGNORECASE)
PONYTAIL_FINDING_RE = re.compile(
    r"^(?P<location>(?:(?P<file>[^:\s][^:\n]*):)?L(?P<line>\d+(?:-\d+)?)):\s*"
    r"(?P<tag>delete|native|shrink|stdlib|yagni):\s*(?P<message>.+)$",
    re.IGNORECASE,
)


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def parse_ponytail_review(text: str, evidence_ref: str) -> dict[str, Any]:
    """Parse the portable /ponytail-review output format."""

    findings: list[dict[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        match = PONYTAIL_FINDING_RE.match(line)
        if not match:
            continue
        findings.append(
            {
                "location": match.group("location"),
                "tag": match.group("tag").lower(),
                "message": match.group("message").strip(),
            }
        )

    net_match = NET_RE.search(text)
    net_lines = int(net_match.group("count")) if net_match else 0
    lean = LEAN_TEXT.lower() in text.lower()
    status = "advisory" if findings else "passed"
    if findings:
        summary = f"{len(findings)} Ponytail finding(s)"
        if net_lines:
            summary += f"; {net_lines} line(s) possibly removable"
        summary += " (advisory)"
    elif lean:
        summary = LEAN_TEXT
    else:
        summary = "Ponytail review contained no parseable findings"

    return {
        "kind": "ponytail",
        "status": status,
        "summary": summary,
        "evidence_ref": evidence_ref,
        "finding_count": len(findings),
        "net_lines_possible": net_lines,
        "findings": findings,
    }


def unavailable_ponytail_review(evidence_ref: str = "") -> dict[str, Any]:
    return {
        "kind": "ponytail",
        "status": "unavailable",
        "summary": PONYTAIL_UNAVAILABLE_SUMMARY,
        "evidence_ref": evidence_ref,
        "finding_count": 0,
        "net_lines_possible": 0,
        "findings": [],
    }


def collect_simplicity(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    review_file = str(getattr(args, "ponytail_review_file", "") or "").strip()
    if review_file:
        path = Path(review_file)
        if not path.is_absolute():
            path = repo / path
        if path.exists():
            evidence_ref = str(path.relative_to(repo) if path.is_relative_to(repo) else path)
            source = parse_ponytail_review(path.read_text(encoding="utf-8"), evidence_ref)
            facts["ponytail_source"] = "native-review-file"
            checks.append(_check("ponytail_interface", "passed", source["evidence_ref"]))
        else:
            source = unavailable_ponytail_review(review_file)
            facts["ponytail_source"] = "native-review-file-missing"
            warnings.append(PONYTAIL_UNAVAILABLE_SUMMARY)
            checks.append(_check("ponytail_interface", "warning", review_file))
    else:
        source = unavailable_ponytail_review()
        facts["ponytail_source"] = "native-review-missing"
        warnings.append(PONYTAIL_UNAVAILABLE_SUMMARY)
        checks.append(_check("ponytail_interface", "warning", "native Ponytail review not supplied"))

    facts["ponytail_status"] = str(source.get("status", "missing"))
    facts["ponytail_finding_count"] = str(source.get("finding_count", 0))
    facts["ponytail_net_lines_possible"] = str(source.get("net_lines_possible", 0))
    review_check_status = "warning" if source.get("status") in {"advisory", "unavailable"} else "passed"
    checks.append(_check("ponytail_review", review_check_status, str(source.get("summary", ""))))

    report = {
        "command": "simplicity-check",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": list(status["checks"]) + checks,
        "source": {
            "name": "ponytail",
            "kind": "ponytail",
            "required": False,
            "policy": "optional",
            "status": source.get("status", "missing"),
            "summary": source.get("summary", ""),
            "evidence_ref": source.get("evidence_ref", ""),
        },
        "findings": source.get("findings", []),
    }
    return report


def simplicity_check_command(args: Namespace) -> int:
    report = collect_simplicity(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
