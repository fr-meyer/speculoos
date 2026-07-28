"""Closeout evidence aggregation."""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _repo_path(repo: Path, value: object) -> Path | None:
    text = _safe_text(value)
    if not text:
        return None
    path = Path(text)
    if path.is_absolute():
        return path
    return repo / path


def _load_json(path: Path | None) -> tuple[dict[str, Any], str | None]:
    if path is None:
        return {}, "missing path"
    if not path.exists():
        return {}, f"missing {path}"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return {}, f"cannot read {path}: {exc}"
    except json.JSONDecodeError as exc:
        return {}, f"invalid JSON in {path}: {exc}"
    if not isinstance(payload, dict):
        return {}, f"{path} must contain a JSON object"
    return payload, None


def _merge_result(payload: dict[str, Any]) -> dict[str, Any]:
    result = payload.get("merge_result")
    if isinstance(result, dict):
        return result
    return payload


def _review_from_merge(payload: dict[str, Any]) -> dict[str, str]:
    preflight = payload.get("preflight")
    if not isinstance(preflight, dict):
        return {}
    sources = preflight.get("review_evidence")
    if not isinstance(sources, list):
        return {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        if str(source.get("name") or source.get("kind") or "").strip() in {"mergeguez_review", "mergeguez"}:
            return {
                "reviewer": "mergeguez_review",
                "status": _safe_text(source.get("status")),
                "summary": _safe_text(source.get("summary")),
                "evidence_ref": _safe_text(source.get("evidence_ref")),
                "updated_at": _safe_text(source.get("updated_at")),
            }
    return {}


def _run_summary(
    path_text: str,
    payload: dict[str, Any],
    expected_task: str,
) -> tuple[dict[str, Any], list[dict[str, str]], list[str]]:
    checks: list[dict[str, str]] = []
    blockers: list[str] = []
    run_task = _safe_text(payload.get("task"))
    changed_files = [str(path) for path in payload.get("changed_files", []) if str(path).strip()]
    out_of_scope = [str(path) for path in payload.get("out_of_scope_files", []) if str(path).strip()]
    exit_code = payload.get("exit_code")
    timed_out = bool(payload.get("timed_out", False))
    start_error = _safe_text(payload.get("start_error"))
    worker_may_merge = bool(payload.get("worker_may_merge", True))
    worker_may_publish = bool(payload.get("worker_may_publish", True))
    worker_output_role = _safe_text(payload.get("worker_output_role"))

    if expected_task and not run_task:
        blockers.append(f"run evidence {path_text} is missing task")
    elif expected_task and run_task != expected_task:
        blockers.append(f"run evidence {path_text} task does not match --task")
    if exit_code != 0:
        blockers.append(f"run evidence {path_text} exit_code is {exit_code}")
    if timed_out:
        blockers.append(f"run evidence {path_text} timed out")
    if start_error:
        blockers.append(f"run evidence {path_text} start_error is set")
    if out_of_scope:
        blockers.append(f"run evidence {path_text} has out-of-scope files")
    if worker_may_merge:
        blockers.append(f"run evidence {path_text} allows worker merge authority")
    if worker_may_publish:
        blockers.append(f"run evidence {path_text} allows worker publish authority")
    if worker_output_role != "evidence":
        blockers.append(f"run evidence {path_text} worker output role is not evidence")

    checks.extend(
        [
            _check("run_task", "passed" if not expected_task or run_task == expected_task else "blocked", run_task),
            _check("run_exit", "passed" if exit_code == 0 else "blocked", str(exit_code)),
            _check("run_timeout", "passed" if not timed_out else "blocked", str(timed_out).lower()),
            _check("run_start_error", "passed" if not start_error else "blocked", start_error or "none"),
            _check("run_path_scope", "passed" if not out_of_scope else "blocked", " ".join(out_of_scope)[:300]),
            _check("run_merge_authority", "passed" if not worker_may_merge else "blocked", str(worker_may_merge)),
            _check("run_publish_authority", "passed" if not worker_may_publish else "blocked", str(worker_may_publish)),
            _check("run_output_role", "passed" if worker_output_role == "evidence" else "blocked", worker_output_role),
        ]
    )
    return (
        {
            "path": path_text,
            "task": run_task,
            "executor": _safe_text(payload.get("executor")),
            "command": payload.get("command", []),
            "allowed_paths": payload.get("allowed_paths", []),
            "changed_files": changed_files,
            "out_of_scope_files": out_of_scope,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "timeout_seconds": payload.get("timeout_seconds"),
            "duration_ms": payload.get("duration_ms"),
            "start_error": start_error,
            "stdout_file": _safe_text(payload.get("stdout_file")),
            "stderr_file": _safe_text(payload.get("stderr_file")),
            "worker_output_role": worker_output_role,
            "worker_may_merge": worker_may_merge,
            "worker_may_publish": worker_may_publish,
        },
        checks,
        blockers,
    )


def _write_output(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def closeout_evidence_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    task = _safe_text(getattr(args, "task", None))
    pr_number = _safe_text(getattr(args, "pr", None))
    merge_commit = _safe_text(getattr(args, "merge_commit", None)).lower()
    validations = [_safe_text(item) for item in getattr(args, "validations", []) if _safe_text(item)]
    explicit_changed_paths = [
        _safe_text(item) for item in getattr(args, "changed_paths", []) if _safe_text(item)
    ]
    metadata_only = bool(getattr(args, "metadata_only", False))
    run_files = [_safe_text(item) for item in getattr(args, "run_evidence", []) if _safe_text(item)]

    facts.update(
        {
            "task": task or "missing",
            "pr_number": pr_number or "missing",
            "merge_commit": merge_commit or "missing",
            "metadata_only": str(metadata_only).lower(),
            "run_evidence_count": str(len(run_files)),
            "validation_count": str(len(validations)),
            "changed_path_count": str(len(explicit_changed_paths)),
            "project_item": _safe_text(getattr(args, "project_item", None)) or "missing",
            "project_status": _safe_text(getattr(args, "project_status", None)) or "missing",
            "local_branch_deleted": str(bool(getattr(args, "local_branch_deleted", False))).lower(),
            "remote_branch_deleted": str(bool(getattr(args, "remote_branch_deleted", False))).lower(),
        }
    )

    required = {
        "task": task,
        "pr": pr_number,
        "merge-commit": merge_commit,
        "merge-evidence": getattr(args, "merge_evidence", None),
        "validation": validations,
        "project-item": getattr(args, "project_item", None),
        "project-status": getattr(args, "project_status", None),
    }
    if not metadata_only:
        required["run-evidence"] = run_files
    for name, value in required.items():
        if value is None or value == "" or value == []:
            blockers.append(f"missing --{name}")

    project_status = _safe_text(getattr(args, "project_status", None))
    if project_status and project_status != "Done":
        blockers.append("--project-status must be Done for closeout evidence")
    if not getattr(args, "local_branch_deleted", False):
        blockers.append("missing --local-branch-deleted")
    if not getattr(args, "remote_branch_deleted", False):
        blockers.append("missing --remote-branch-deleted")
    if not explicit_changed_paths:
        blockers.append("missing --changed-path")

    merge_path = _repo_path(repo, getattr(args, "merge_evidence", None))
    merge_payload, merge_error = _load_json(merge_path)
    merge_data: dict[str, Any] = {}
    review_data: dict[str, str] = {}
    if merge_error:
        blockers.append(merge_error)
        checks.append(_check("merge_evidence_file", "blocked", merge_error))
    else:
        checks.append(_check("merge_evidence_file", "passed", _safe_text(getattr(args, "merge_evidence", None))))
        merge_data = _merge_result(merge_payload)
        review_data = _review_from_merge(merge_payload)
        merged_by = merge_data.get("merged_by")
        merged_by_login = ""
        if isinstance(merged_by, dict):
            merged_by_login = _safe_text(merged_by.get("login"))
        expected_user_login = _safe_text(merge_data.get("expected_user_login"))
        actor_verification = _safe_text(merge_data.get("actor_verification"))
        if merge_data.get("merged") is not True:
            blockers.append("merge evidence does not report merged=true")
        if pr_number and str(merge_data.get("number", "")) != pr_number:
            blockers.append("merge evidence PR number does not match --pr")
        if merge_commit and _safe_text(merge_data.get("sha")).lower() != merge_commit:
            blockers.append("merge evidence commit does not match --merge-commit")
        if actor_verification and actor_verification != "passed":
            blockers.append("merge evidence actor verification did not pass")
        if expected_user_login and merged_by_login != expected_user_login:
            blockers.append("merge evidence merged_by login does not match expected user")
        checks.extend(
            [
                _check(
                    "merge_result",
                    "passed" if merge_data.get("merged") is True else "blocked",
                    str(merge_data.get("merged")),
                ),
                _check(
                    "merge_pr_number",
                    "passed" if not pr_number or str(merge_data.get("number", "")) == pr_number else "blocked",
                    str(merge_data.get("number", "")),
                ),
                _check(
                    "merge_commit",
                    "passed" if _safe_text(merge_data.get("sha")).lower() == merge_commit else "blocked",
                    _safe_text(merge_data.get("sha")),
                ),
                _check(
                    "merge_actor_verification",
                    "passed" if not actor_verification or actor_verification == "passed" else "blocked",
                    actor_verification or "not-reported",
                ),
                _check(
                    "merge_actor",
                    "passed" if isinstance(merged_by, dict) else "blocked",
                    merged_by_login,
                ),
                _check(
                    "merge_expected_actor",
                    "passed" if not expected_user_login or merged_by_login == expected_user_login else "blocked",
                    expected_user_login or "not-reported",
                ),
            ]
        )

    run_summaries: list[dict[str, Any]] = []
    for path_text in run_files:
        payload, error = _load_json(_repo_path(repo, path_text))
        if error:
            blockers.append(error)
            checks.append(_check("run_evidence_file", "blocked", error))
            continue
        checks.append(_check("run_evidence_file", "passed", path_text))
        summary, run_checks, run_blockers = _run_summary(path_text, payload, task)
        run_summaries.append(summary)
        checks.extend(run_checks)
        blockers.extend(run_blockers)
    if metadata_only and not run_files:
        checks.append(_check("metadata_only_closeout", "passed", "run evidence not required"))

    review_status = _safe_text(getattr(args, "review_status", None)) or review_data.get("status", "")
    review_ref = _safe_text(getattr(args, "review_evidence_ref", None)) or review_data.get("evidence_ref", "")
    review_summary = _safe_text(getattr(args, "review_summary", None)) or review_data.get("summary", "")
    if not review_status:
        blockers.append("missing review status evidence")
    elif review_status not in {"approved", "passed", "success"}:
        blockers.append(f"review status is {review_status}")
    checks.append(_check("review_state", "passed" if review_status in {"approved", "passed", "success"} else "blocked", review_status or "missing"))

    checks.extend(
        [
            _check("validation_records", "passed" if validations else "blocked", str(len(validations))),
            _check("changed_paths", "passed" if explicit_changed_paths else "blocked", str(len(explicit_changed_paths))),
            _check("project_status", "passed" if project_status == "Done" else "blocked", project_status or "missing"),
            _check(
                "local_branch_cleanup",
                "passed" if getattr(args, "local_branch_deleted", False) else "blocked",
                facts["local_branch_deleted"],
            ),
            _check(
                "remote_branch_cleanup",
                "passed" if getattr(args, "remote_branch_deleted", False) else "blocked",
                facts["remote_branch_deleted"],
            ),
            _check("credential_boundary", "passed", "no remote calls or credential lookup performed"),
        ]
    )

    closeout = {
        "task": task,
        "metadata_only": metadata_only,
        "pull_request": {
            "number": pr_number,
            "merge_commit": merge_commit,
            "merge_evidence_file": _safe_text(getattr(args, "merge_evidence", None)),
            "merge_result": merge_data,
        },
        "runs": run_summaries,
        "changed_paths": explicit_changed_paths,
        "validations": validations,
        "review": {
            "reviewer": _safe_text(getattr(args, "reviewer", None)) or review_data.get("reviewer", "mergeguez_review"),
            "status": review_status,
            "summary": review_summary,
            "evidence_ref": review_ref,
            "updated_at": review_data.get("updated_at", ""),
        },
        "project": {
            "item": _safe_text(getattr(args, "project_item", None)),
            "status": project_status,
        },
        "cleanup": {
            "local_branch_deleted": bool(getattr(args, "local_branch_deleted", False)),
            "remote_branch_deleted": bool(getattr(args, "remote_branch_deleted", False)),
        },
    }

    report = {
        "command": "closeout-evidence",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "task": task,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "closeout": closeout,
    }
    output_path = _repo_path(repo, getattr(args, "output", None))
    if output_path is not None:
        report["facts"]["output_file"] = _safe_text(getattr(args, "output", None))
        report["checks"].append(_check("output_file", "passed", _safe_text(getattr(args, "output", None))))
        _write_output(output_path, report)

    emit_report(report, args.json)
    return 1 if blockers else 0
