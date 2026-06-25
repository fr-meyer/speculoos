"""Ponytail-style simplicity evidence."""

from __future__ import annotations

import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status

LEAN_TEXT = "Lean already. Ship."
NET_RE = re.compile(r"\bnet:\s*-?(?P<count>\d+)\s+lines?\s+possible\b", re.IGNORECASE)
PONYTAIL_FINDING_RE = re.compile(
    r"^(?P<location>(?:(?P<file>[^:\s][^:\n]*):)?L(?P<line>\d+(?:-\d+)?)):\s*"
    r"(?P<tag>delete|native|shrink|stdlib|yagni):\s*(?P<message>.+)$",
    re.IGNORECASE,
)


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _git_ref_exists(repo: Path, ref: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0


def _diff(repo: Path, base: str) -> str:
    parts: list[str] = []
    if base and _git_ref_exists(repo, base):
        result = _git(repo, "diff", "--unified=0", "--no-ext-diff", f"{base}...HEAD")
        if result.returncode == 0:
            parts.append(result.stdout)
    parts.append(_git(repo, "diff", "--cached", "--unified=0", "--no-ext-diff").stdout)
    parts.append(_git(repo, "diff", "--unified=0", "--no-ext-diff").stdout)
    return "\n".join(parts)


def _git_lines(repo: Path, *args: str) -> list[str]:
    result = _git(repo, *args)
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line]


def parse_ponytail_review(text: str, evidence_ref: str) -> dict[str, Any]:
    """Parse the portable /ponytail-review output format."""

    findings: list[dict[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        match = PONYTAIL_FINDING_RE.match(line)
        if not match:
            continue
        tag = match.group("tag").lower()
        findings.append(
            {
                "location": match.group("location"),
                "tag": tag,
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


def _added_lines(diff_text: str) -> list[dict[str, Any]]:
    current_file = ""
    new_line = 0
    added: list[dict[str, Any]] = []
    for raw in diff_text.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw.removeprefix("+++ b/")
            continue
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)(?:,(\d+))?", raw)
            new_line = int(match.group(1)) if match else 0
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            added.append({"file": current_file, "line": new_line, "text": raw[1:]})
            new_line += 1
            continue
        if not raw.startswith("-"):
            new_line += 1
    return added


def _untracked_added_lines(repo: Path) -> list[dict[str, Any]]:
    added: list[dict[str, Any]] = []
    for relative in _git_lines(repo, "ls-files", "--others", "--exclude-standard"):
        path = repo / relative
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for index, text in enumerate(lines, start=1):
            added.append({"file": relative, "line": index, "text": text})
    return added


def _fallback_finding(relative: str, line: int, tag: str, message: str) -> dict[str, str]:
    return {"location": f"{relative}:L{line}", "tag": tag, "message": message}


def fallback_simplicity_review(repo: Path, base: str) -> dict[str, Any]:
    """Run a conservative built-in diff scan when Ponytail is unavailable."""

    findings: list[dict[str, str]] = []
    added = _added_lines(_diff(repo, base)) + _untracked_added_lines(repo)
    added_by_file: dict[str, int] = {}
    for item in added:
        relative = str(item.get("file", ""))
        line_number = int(item.get("line", 0) or 0)
        text = str(item.get("text", "")).strip()
        added_by_file[relative] = added_by_file.get(relative, 0) + 1
        if relative.startswith("tests/"):
            continue
        if (
            text.startswith("from abc import")
            or text.startswith("import abc")
            or text.startswith("@abstractmethod")
            or re.match(r"class\s+\w+\((?:ABC|abc\.ABC)\)", text)
        ):
            findings.append(
                _fallback_finding(relative, line_number, "yagni", "abstract base layer added; keep one concrete path until a second implementation exists")
            )
        elif (
            ("Protocol" in text and text.startswith("from typing import"))
            or re.match(r"class\s+\w+\(Protocol\)", text)
        ):
            findings.append(
                _fallback_finding(relative, line_number, "yagni", "protocol/interface layer added; inline until another implementation needs it")
            )
        elif re.match(r"(class|def)\s+\w*(Factory|Provider|Adapter|Manager)\w*\b", text):
            findings.append(
                _fallback_finding(relative, line_number, "yagni", "generic indirection added; prefer the direct call path first")
            )
        elif relative.endswith(("package.json", "pyproject.toml", "requirements.txt")) and re.search(
            r"\b(flatpickr|lodash|moment|date-fns)\b", text, re.IGNORECASE
        ):
            findings.append(
                _fallback_finding(relative, line_number, "native", "new dependency overlaps common platform/stdlib capability")
            )

    for relative, count in sorted(added_by_file.items()):
        if count >= 300:
            findings.append(
                {
                    "location": f"{relative}:L1",
                    "tag": "shrink",
                    "message": f"{count} added line(s) in one file; run native Ponytail review before merging",
                }
            )

    status = "advisory" if findings else "passed"
    summary = (
        f"Built-in simplicity fallback found {len(findings)} advisory finding(s)"
        if findings
        else "Built-in simplicity fallback found no obvious over-engineering"
    )
    return {
        "kind": "ponytail",
        "status": status,
        "summary": summary,
        "evidence_ref": "built-in simplicity fallback",
        "finding_count": len(findings),
        "net_lines_possible": 0,
        "findings": findings,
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
            blockers.append(f"missing Ponytail review file: {review_file}")
            checks.append(_check("ponytail_interface", "blocked", review_file))
            source = {
                "kind": "ponytail",
                "status": "missing",
                "summary": "Ponytail review file was not found",
                "evidence_ref": review_file,
                "finding_count": 0,
                "net_lines_possible": 0,
                "findings": [],
            }
    else:
        source = fallback_simplicity_review(repo, args.base)
        facts["ponytail_source"] = "fallback"
        warnings.append("native Ponytail review not supplied; used built-in simplicity fallback")
        checks.append(_check("ponytail_interface", "warning", "fallback"))

    facts["ponytail_status"] = str(source.get("status", "missing"))
    facts["ponytail_finding_count"] = str(source.get("finding_count", 0))
    facts["ponytail_net_lines_possible"] = str(source.get("net_lines_possible", 0))
    review_check_status = "warning" if source.get("status") == "advisory" else "passed"
    if source.get("status") == "missing":
        review_check_status = "blocked"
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
