"""Self-managed reviewer evidence validation."""

from __future__ import annotations

import json
import re
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status

SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
SUPPORTED_SCHEMA_VERSIONS = {"0.1", "0.2"}
READY_STATUSES = {"approved", "passed", "success"}
ALLOWED_STATUSES = READY_STATUSES | {
    "blocked",
    "error",
    "failed",
    "failure",
    "missing",
    "pending",
    "pending-live-read",
    "skipped",
    "stale",
    "unavailable",
    "advisory",
    "warn-only",
    "warning",
}
STATUS_ALIASES = {
    "changes_requested": "failed",
    "clean": "approved",
    "no_issues": "approved",
    "no-new-issues": "approved",
    "success": "passed",
}
BLOCKING_SEVERITIES = {"critical", "high", "medium"}
ALLOWED_SEVERITIES = BLOCKING_SEVERITIES | {"low", "info", "nit"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _nested(data: dict[str, Any], *keys: str) -> object:
    current: object = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _number_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, int | float):
        return str(value)
    return str(value).strip()


def _number_value(value: object) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text) if any(marker in text for marker in (".", "e", "E")) else int(text)
    except ValueError:
        return None


def _first_present(*values: object) -> object:
    for value in values:
        if value is not None:
            return value
    return None


def _normalize_status(value: object) -> str:
    status = _text(value).lower()
    return STATUS_ALIASES.get(status, status)


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sum_numbers(*values: object) -> str:
    numbers = [_number_value(value) for value in values]
    if any(value is None for value in numbers):
        return ""
    total = sum(value for value in numbers if value is not None)
    return str(int(total)) if float(total).is_integer() else str(total)


def _human_summary(
    *,
    status: str,
    provider: str,
    model: str,
    route: str,
    reviewed_head_sha: str,
    finding_count: int,
    blocking_count: int,
    false_positive_count: int,
    input_tokens: str,
    output_tokens: str,
    total_tokens: str,
    cost_usd: str,
    latency_ms: str,
) -> str:
    reviewer = route or "/".join(part for part in (provider, model) if part) or "self-managed reviewer"
    head = reviewed_head_sha[:7] if reviewed_head_sha else "unknown head"
    token_text = "tokens not reported"
    if input_tokens or output_tokens or total_tokens:
        token_text = "tokens in/out/total "
        token_text += f"{input_tokens or '?'}/{output_tokens or '?'}/{total_tokens or '?'}"
    cost_text = f"cost ${cost_usd}" if cost_usd else "cost not reported"
    latency_text = f"latency {latency_ms} ms" if latency_ms else "latency not reported"
    return (
        f"Self-managed review {status or 'missing'} via {reviewer} for {head}: "
        f"{finding_count} finding(s), {blocking_count} blocking, "
        f"{false_positive_count} false positive(s); {token_text}; {cost_text}; {latency_text}."
    )


def _findings(value: object, warnings: list[str], blockers: list[str]) -> tuple[int, int, int]:
    if value is None:
        return 0, 0, 0
    if not isinstance(value, list):
        blockers.append("self-managed review findings must be a list when supplied")
        return 0, 0, 0
    blocking = 0
    false_positive = 0
    for index, finding in enumerate(value, start=1):
        if not isinstance(finding, dict):
            blockers.append(f"self-managed review finding {index} must be an object")
            continue
        severity = _text(finding.get("severity")).lower() or "info"
        if severity not in ALLOWED_SEVERITIES:
            warnings.append(f"self-managed review finding {index} has unknown severity {severity}")
        is_false_positive = bool(finding.get("false_positive", False))
        if is_false_positive:
            false_positive += 1
        elif severity in BLOCKING_SEVERITIES:
            blocking += 1
    return len(value), blocking, false_positive


def validate_self_review_artifact(
    artifact: str | Path | None,
    expected_head_sha: str | None = None,
) -> dict[str, Any]:
    if not _text(artifact):
        message = "self-review-evidence needs --artifact"
        return {
            "status": "blocked",
            "warnings": [],
            "blockers": [message],
            "checks": [_check("self_review_artifact", "blocked", message)],
            "facts": {"self_review_artifact": "missing"},
            "source": {},
        }
    path = Path(artifact)
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []

    if not path.exists():
        message = f"missing self-managed review artifact: {path}"
        return {
            "status": "blocked",
            "warnings": warnings,
            "blockers": [message],
            "checks": [_check("self_review_artifact", "blocked", message)],
            "facts": {"self_review_artifact": str(path)},
            "source": {},
        }

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        message = f"invalid self-managed review artifact JSON: {exc}"
        return {
            "status": "blocked",
            "warnings": warnings,
            "blockers": [message],
            "checks": [_check("self_review_artifact", "blocked", message)],
            "facts": {"self_review_artifact": str(path)},
            "source": {},
        }

    if not isinstance(data, dict):
        message = "self-managed review artifact must contain an object"
        return {
            "status": "blocked",
            "warnings": warnings,
            "blockers": [message],
            "checks": [_check("self_review_artifact", "blocked", message)],
            "facts": {"self_review_artifact": str(path)},
            "source": {},
        }

    checks.append(_check("self_review_artifact", "passed", str(path)))
    schema_version = _text(data.get("schema_version"))
    if not schema_version:
        warnings.append("self-managed review artifact has no schema_version")
        checks.append(_check("self_review_schema_version", "warning", "missing"))
    elif schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        warnings.append(f"self-managed review artifact schema_version {schema_version} is not explicitly supported")
        checks.append(_check("self_review_schema_version", "warning", schema_version))
    else:
        checks.append(_check("self_review_schema_version", "passed", schema_version))

    status = _normalize_status(data.get("status"))
    if status not in ALLOWED_STATUSES:
        blockers.append("self-managed review status must be a known evidence status")
        checks.append(_check("self_review_status", "blocked", status or "missing"))
    else:
        checks.append(_check("self_review_status", "passed", status))

    provider = _text(data.get("provider"))
    model = _text(data.get("model"))
    route = _text(data.get("route"))
    if not provider:
        blockers.append("self-managed review artifact needs provider")
        checks.append(_check("self_review_provider", "blocked", "missing"))
    else:
        checks.append(_check("self_review_provider", "passed", provider))
    if not model:
        blockers.append("self-managed review artifact needs model")
        checks.append(_check("self_review_model", "blocked", "missing"))
    else:
        checks.append(_check("self_review_model", "passed", model))

    reviewed_head_sha = _text(data.get("reviewed_head_sha") or data.get("head_sha") or data.get("commit_sha")).lower()
    if not SHA_RE.fullmatch(reviewed_head_sha):
        blockers.append("self-managed review artifact needs reviewed_head_sha as a 40-character SHA")
        checks.append(_check("self_review_head_sha", "blocked", reviewed_head_sha or "missing"))
    else:
        checks.append(_check("self_review_head_sha", "passed", reviewed_head_sha))

    expected = _text(expected_head_sha).lower()
    if expected and SHA_RE.fullmatch(expected) and reviewed_head_sha and reviewed_head_sha != expected:
        blockers.append("self-managed review artifact does not match expected PR head")
        checks.append(_check("self_review_head_match", "blocked", reviewed_head_sha))
        status = "stale"
    elif expected and SHA_RE.fullmatch(expected):
        checks.append(_check("self_review_head_match", "passed", expected))

    finding_count, blocking_count, false_positive_count = _findings(data.get("findings"), warnings, blockers)
    checks.append(_check("self_review_findings", "passed", f"{finding_count} findings"))
    if status in READY_STATUSES and blocking_count:
        blockers.append("self-managed review cannot be approved with unresolved blocking findings")
        checks.append(_check("self_review_blocking_findings", "blocked", str(blocking_count)))
        status = "failed"
    else:
        checks.append(_check("self_review_blocking_findings", "passed", str(blocking_count)))

    summary = _text(data.get("summary"))
    if not summary:
        warnings.append("self-managed review artifact has no summary")
        summary = "Self-managed review evidence."

    usage = _dict(data.get("usage"))
    metrics = _dict(data.get("metrics"))
    tokens = _dict(data.get("tokens"))
    token_usage = _dict(data.get("token_usage"))
    cost_usd = _number_text(
        _first_present(
            data.get("cost_usd"),
            _nested(data, "cost", "usd"),
            metrics.get("cost_usd"),
            metrics.get("cost"),
            usage.get("cost_usd"),
        )
    )
    latency_ms = _number_text(
        _first_present(
            data.get("latency_ms"),
            data.get("duration_ms"),
            metrics.get("latency_ms"),
            metrics.get("duration_ms"),
        )
    )
    input_tokens = _number_text(
        _first_present(
            data.get("input_tokens"),
            data.get("prompt_tokens"),
            usage.get("input_tokens"),
            usage.get("prompt_tokens"),
            tokens.get("input_tokens"),
            tokens.get("prompt_tokens"),
            token_usage.get("input_tokens"),
            token_usage.get("prompt_tokens"),
        )
    )
    output_tokens = _number_text(
        _first_present(
            data.get("output_tokens"),
            data.get("completion_tokens"),
            usage.get("output_tokens"),
            usage.get("completion_tokens"),
            tokens.get("output_tokens"),
            tokens.get("completion_tokens"),
            token_usage.get("output_tokens"),
            token_usage.get("completion_tokens"),
        )
    )
    total_tokens = _number_text(
        _first_present(
            data.get("total_tokens"),
            usage.get("total_tokens"),
            tokens.get("total_tokens"),
            token_usage.get("total_tokens"),
        )
    )
    if not total_tokens:
        total_tokens = _sum_numbers(input_tokens, output_tokens)
    human_summary = _human_summary(
        status=status or "missing",
        provider=provider,
        model=model,
        route=route,
        reviewed_head_sha=reviewed_head_sha,
        finding_count=finding_count,
        blocking_count=blocking_count,
        false_positive_count=false_positive_count,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
    )

    source = {
        "kind": "self_managed",
        "status": status or "missing",
        "schema_version": schema_version,
        "summary": summary,
        "human_summary": human_summary,
        "evidence_ref": str(path),
        "updated_at": _text(data.get("updated_at")),
        "reviewed_head_sha": reviewed_head_sha,
        "provider": provider,
        "model": model,
        "route": route,
        "cost_usd": cost_usd,
        "latency_ms": latency_ms,
        "finding_count": str(finding_count),
        "blocking_finding_count": str(blocking_count),
        "false_positive_count": str(false_positive_count),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
    }
    facts = {
        "self_review_artifact": str(path),
        "self_review_status": source["status"],
        "self_review_schema_version": schema_version or "missing",
        "self_review_provider": provider or "missing",
        "self_review_model": model or "missing",
        "self_review_route": route or "not-supplied",
        "self_review_reviewed_head_sha": reviewed_head_sha or "missing",
        "self_review_cost_usd": cost_usd or "not-supplied",
        "self_review_latency_ms": latency_ms or "not-supplied",
        "self_review_input_tokens": input_tokens or "not-supplied",
        "self_review_output_tokens": output_tokens or "not-supplied",
        "self_review_total_tokens": total_tokens or "not-supplied",
        "self_review_finding_count": str(finding_count),
        "self_review_blocking_finding_count": str(blocking_count),
        "self_review_false_positive_count": str(false_positive_count),
        "self_review_human_summary": human_summary,
    }
    return {
        "status": "blocked" if blockers else "ready",
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "facts": facts,
        "source": source,
    }


def self_review_evidence_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    validation = validate_self_review_artifact(args.artifact, getattr(args, "expected_head_sha", None))
    facts = dict(status["facts"])
    facts.update(validation["facts"])
    blockers = list(status["blockers"]) + validation["blockers"]
    report = {
        "command": "self-review-evidence",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else validation["status"],
        "facts": facts,
        "warnings": list(status["warnings"]) + validation["warnings"],
        "blockers": blockers,
        "checks": list(status["checks"]) + validation["checks"],
        "source": validation["source"],
    }
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
