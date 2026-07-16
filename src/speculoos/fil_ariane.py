"""Sanitized Fil d'Ariane writers for private execution evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

from .artifacts import HEX64_RE, ID_RE, SAFE_ALIAS_RE, validate_artifact
from .executors import RESUMABLE_STATUSES, RUN_ID_RE
from .status import collect_status

COCKPIT_RUN_STATUSES = {"failed", "not_started", "out_of_scope", "succeeded", "timed_out"}
PRIVATE_REF_RE = re.compile(r"^openclaw-private://[A-Za-z0-9][A-Za-z0-9._/-]{0,477}$")
MAX_RUN_EVIDENCE_BYTES = 1_048_576


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _private_ref(value: object) -> bool:
    text = _text(value)
    return PRIVATE_REF_RE.fullmatch(text) is not None and ".." not in text


def _artifact_path(repo: Path, args: Namespace, task: str, blockers: list[str]) -> Path:
    file_value = _text(getattr(args, "artifact_file", None))
    requested = Path(file_value) if file_value else Path(".speculoos") / "fil-ariane" / f"{task}.yaml"
    candidate = requested if requested.is_absolute() else repo / requested
    try:
        path = candidate.resolve(strict=False)
        repo_root = repo.resolve(strict=False)
        artifact_root = (repo / ".speculoos" / "fil-ariane").resolve(strict=False)
    except OSError:
        blockers.append("Fil d'Ariane artifact path could not be resolved")
        return repo / ".speculoos" / "fil-ariane" / "invalid.yaml"
    if (
        not artifact_root.is_relative_to(repo_root)
        or not path.is_relative_to(artifact_root)
        or path.suffix != ".yaml"
    ):
        blockers.append("--file must be a .yaml path under .speculoos/fil-ariane")
    return path


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError(f"duplicate JSON key: {key}")
        payload[key] = value
    return payload


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"unsupported JSON constant: {value}")


def _read_json(path: Path, blockers: list[str]) -> tuple[dict[str, Any] | None, bytes]:
    if not path.is_file():
        blockers.append("cockpit-run evidence file is missing")
        return None, b""
    try:
        if path.stat().st_size > MAX_RUN_EVIDENCE_BYTES:
            blockers.append("cockpit-run evidence exceeds the 1 MiB input limit")
            return None, b""
        raw = path.read_bytes()
    except OSError:
        blockers.append("cockpit-run evidence file could not be read")
        return None, b""
    if len(raw) > MAX_RUN_EVIDENCE_BYTES:
        blockers.append("cockpit-run evidence exceeds the 1 MiB input limit")
        return None, b""
    try:
        payload = json.loads(
            raw,
            object_pairs_hook=_json_object,
            parse_constant=_invalid_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        blockers.append("cockpit-run evidence must be valid UTF-8 JSON")
        return None, raw
    if not isinstance(payload, dict):
        blockers.append("cockpit-run evidence must contain a JSON object")
        return None, raw
    return payload, raw


def _validate_run_evidence(payload: dict[str, Any], task: str, blockers: list[str]) -> dict[str, Any]:
    starting_blockers = len(blockers)
    if payload.get("schema_version") != "0.2":
        blockers.append("cockpit-run evidence schema_version must be 0.2")
    if payload.get("kind") != "speculoos.cockpit-run":
        blockers.append("cockpit-run evidence kind must be speculoos.cockpit-run")

    evidence_task = _text(payload.get("task"))
    if evidence_task != task:
        blockers.append("cockpit-run evidence task does not match --task")
    run_id = _text(payload.get("run_id"))
    if not RUN_ID_RE.fullmatch(run_id):
        blockers.append("cockpit-run evidence run_id is invalid")
    attempt = _positive_int(payload.get("attempt"))
    if attempt is None:
        blockers.append("cockpit-run evidence attempt must be a positive integer")
    run_status = _text(payload.get("status"))
    if run_status not in COCKPIT_RUN_STATUSES:
        blockers.append("cockpit-run evidence status is unsupported")
    resumable = payload.get("resumable")
    if not isinstance(resumable, bool):
        blockers.append("cockpit-run evidence resumable must be boolean")
    elif resumable != (run_status in RESUMABLE_STATUSES):
        blockers.append("cockpit-run evidence resumable conflicts with status")

    executor = _text(payload.get("executor"))
    if not executor or not SAFE_ALIAS_RE.fullmatch(executor) or "://" in executor:
        blockers.append("cockpit-run evidence executor must be a safe alias")
    if payload.get("worker_may_merge") is not False:
        blockers.append("cockpit-run evidence must deny worker merge authority")
    if payload.get("worker_may_publish") is not False:
        blockers.append("cockpit-run evidence must deny worker publish authority")
    if payload.get("worker_output_role") != "evidence":
        blockers.append("cockpit-run worker_output_role must be evidence")

    for field in ("command", "allowed_paths", "changed_files", "out_of_scope_files"):
        value = payload.get(field)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            blockers.append(f"cockpit-run evidence {field} must be a list")
    if _positive_int(payload.get("timeout_seconds")) is None:
        blockers.append("cockpit-run evidence timeout_seconds must be a positive integer")
    duration_ms = payload.get("duration_ms")
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms < 0:
        blockers.append("cockpit-run evidence duration_ms must be a non-negative integer")

    timed_out = payload.get("timed_out")
    if not isinstance(timed_out, bool) or timed_out != (run_status == "timed_out"):
        blockers.append("cockpit-run evidence timed_out conflicts with status")
    exit_code = payload.get("exit_code")
    if isinstance(exit_code, bool) or (exit_code is not None and not isinstance(exit_code, int)):
        blockers.append("cockpit-run evidence exit_code must be an integer or null")
    elif run_status == "succeeded" and exit_code != 0:
        blockers.append("cockpit-run succeeded evidence must have exit_code 0")
    elif run_status == "failed" and (exit_code is None or exit_code == 0):
        blockers.append("cockpit-run failed evidence must have a non-zero exit_code")
    elif run_status in {"not_started", "timed_out"} and exit_code is not None:
        blockers.append(f"cockpit-run {run_status} evidence must have a null exit_code")

    resume_from_run: str | None = None
    resume = payload.get("resume")
    if resume is not None:
        if not isinstance(resume, dict):
            blockers.append("cockpit-run evidence resume must be an object")
        else:
            resume_from_run = _text(resume.get("from_run_id"))
            if not RUN_ID_RE.fullmatch(resume_from_run):
                blockers.append("cockpit-run evidence resume.from_run_id is invalid")
            if resume.get("mode") != "fresh-rerun":
                blockers.append("cockpit-run evidence resume.mode must be fresh-rerun")
            if resume.get("restores_process_state") is not False:
                blockers.append("cockpit-run evidence must not claim process-state restoration")
            if resume_from_run == run_id:
                blockers.append("cockpit-run evidence cannot resume from its own run_id")
            if attempt is not None and attempt < 2:
                blockers.append("cockpit-run resume evidence attempt must be at least 2")
    elif attempt is not None and attempt != 1:
        blockers.append("cockpit-run evidence without resume lineage must use attempt 1")

    return {
        "valid": len(blockers) == starting_blockers,
        "run_id": run_id,
        "attempt": attempt,
        "run_status": run_status,
        "resumable": resumable,
        "executor": executor,
        "resume_from_run": resume_from_run,
    }


def _new_artifact(task: str) -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "kind": "fil_ariane",
        "id": f"{task}-trail",
        "task_id": task,
        "status": "current",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": "openclaw",
            "agent_adapter": "cli",
            "model_profile": "boussole/verification",
        },
        "trail": [],
        "ready_state": {"status": "not_evaluated"},
    }


def _load_artifact(path: Path, task: str, blockers: list[str]) -> dict[str, Any]:
    if not path.exists():
        return _new_artifact(task)
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        blockers.append("existing Fil d'Ariane artifact could not be read as YAML")
        return {}
    if not isinstance(payload, dict):
        blockers.append("existing Fil d'Ariane artifact must contain a mapping")
        return {}
    validation = validate_artifact(payload, "fil_ariane")
    blockers.extend(validation["blockers"])
    if _text(payload.get("task_id")) != task:
        blockers.append("existing Fil d'Ariane artifact task_id does not match --task")
    return payload


def _atomic_yaml_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def collect_record_run(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks = list(status["checks"])

    task = _text(getattr(args, "task", None))
    evidence_value = _text(getattr(args, "run_evidence", None))
    private_ref = _text(getattr(args, "private_ref", None))
    expected_sha256 = _text(getattr(args, "expected_sha256", None))
    confirm = bool(getattr(args, "confirm_record", False))
    if not task or not ID_RE.fullmatch(task):
        blockers.append("--task must be a slug-safe id")
    if not evidence_value:
        blockers.append("missing --run-evidence")
    if not _private_ref(private_ref):
        blockers.append("--private-ref must use openclaw-private://")
    if expected_sha256 and not HEX64_RE.fullmatch(expected_sha256):
        blockers.append("--expected-sha256 must be a 64-character lowercase hex digest")
    if confirm and not expected_sha256:
        blockers.append("--expected-sha256 is required with --confirm-record")
    if facts.get("worktree") != "clean":
        blockers.append("worktree must be clean before recording Fil d'Ariane evidence")

    evidence_path = Path(evidence_value) if evidence_value else Path("missing")
    if evidence_value and not evidence_path.is_absolute():
        evidence_path = repo / evidence_path
    payload, raw = _read_json(evidence_path, blockers) if evidence_value else (None, b"")
    run = _validate_run_evidence(payload, task, blockers) if payload is not None else {
        "run_id": "",
        "attempt": None,
        "run_status": "",
        "resumable": False,
        "executor": "",
        "resume_from_run": None,
    }
    digest = hashlib.sha256(raw).hexdigest() if raw else ""
    if expected_sha256 and digest and digest != expected_sha256:
        blockers.append("cockpit-run evidence SHA-256 does not match --expected-sha256")

    entry_id = _text(getattr(args, "entry_id", None)) or f"cockpit-run-{run['run_id']}"
    if not ID_RE.fullmatch(entry_id) or len(entry_id) > 128:
        blockers.append("--entry-id must be a slug-safe id of at most 128 characters")
    artifact_path = (
        _artifact_path(repo, args, task, blockers)
        if task
        else repo / ".speculoos" / "fil-ariane" / "invalid.yaml"
    )
    try:
        same_input_and_output = evidence_path.resolve(strict=False) == artifact_path.resolve(strict=False)
    except OSError:
        same_input_and_output = False
    if evidence_value and same_input_and_output:
        blockers.append("--run-evidence and --file must refer to different files")
    artifact = _load_artifact(artifact_path, task, blockers) if task else {}

    trail = artifact.get("trail") if isinstance(artifact, dict) else None
    if not isinstance(trail, list):
        blockers.append("Fil d'Ariane artifact trail must be a list")
        trail = []
    duplicates = [
        entry
        for entry in trail
        if isinstance(entry, dict)
        and (
            _text(entry.get("id")) == entry_id
            or _text(entry.get("run_id")) == _text(run["run_id"])
            or (digest and _text(entry.get("sha256")) == digest)
        )
    ]
    if duplicates:
        blockers.append("Fil d'Ariane already contains this cockpit-run evidence")

    entry: dict[str, Any] = {
        "id": entry_id,
        "kind": "run",
        "ref": private_ref,
        "summary": (
            f"Cockpit run {run['run_id']} attempt {run['attempt']} finished with status {run['run_status']}."
        ),
        "status": "current" if run["run_status"] == "succeeded" else "failed",
        "sha256": digest,
        "source_kind": "speculoos.cockpit-run",
        "source_schema_version": "0.2",
        "run_id": run["run_id"],
        "attempt": run["attempt"],
        "run_status": run["run_status"],
        "resumable": run["resumable"],
        "executor": run["executor"],
    }
    if run["resume_from_run"]:
        entry["resume_from_run"] = run["resume_from_run"]

    proposed = dict(artifact) if isinstance(artifact, dict) else {}
    proposed["trail"] = [*trail, entry]
    validation = validate_artifact(proposed, "fil_ariane") if proposed else {
        "blockers": ["proposed Fil d'Ariane artifact is missing"],
        "checks": [],
    }
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    checks.extend(
        [
            _check("cockpit_run_evidence", "passed" if payload is not None and not blockers else "blocked", run["run_id"] or "missing"),
            _check("private_reference", "passed" if _private_ref(private_ref) else "blocked", "opaque private reference"),
            _check("evidence_digest", "passed" if digest else "blocked", digest or "missing"),
            _check("write_boundary", "passed", "confirmed artifact write only; private evidence remains read-only"),
        ]
    )

    applied = False
    if not blockers and confirm:
        try:
            _atomic_yaml_write(artifact_path, proposed)
        except OSError:
            blockers.append("Fil d'Ariane artifact could not be written")
        else:
            applied = True

    facts.update(
        {
            "task": task or "missing",
            "artifact_file": str(artifact_path.relative_to(repo)) if artifact_path.is_relative_to(repo) else "external",
            "run_id": _text(run["run_id"]) or "missing",
            "run_status": _text(run["run_status"]) or "missing",
            "attempt": str(run["attempt"] or "missing"),
            "evidence_sha256": digest or "missing",
            "source_evidence": "read-only private input",
            "private_ref": "opaque-openclaw-private-ref" if _private_ref(private_ref) else "invalid",
            "confirm_record": "true" if confirm else "false",
            "applied": "true" if applied else "false",
        }
    )
    if not confirm:
        checks.append(_check("dry_run_boundary", "passed", "no artifact write performed"))

    return {
        "command": "fil-ariane record-run",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": task or None,
        "status": "blocked" if blockers else "recorded" if applied else "planned",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "proposed_entry": entry,
        "applied": applied,
    }
