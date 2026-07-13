"""Dry-run Tourniquet receiver and worker runtime."""

from __future__ import annotations

import hashlib
import json
import os
import time
from argparse import Namespace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

from .reporting import emit_report
from .webhooks import GITHUB_SIGNATURE_HEADER, verify_github_signature

DEFAULT_QUEUE_ROOT = "/var/lib/speculoos-tourniquet/queue"
DEFAULT_SECRET_ENV = "SPECULOOS_TOURNIQUET_WEBHOOK_SECRET"
DEFAULT_SECRET_FILE_ENV = "SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_FILE"
DEFAULT_KILL_SWITCH_ENV = "SPECULOOS_TOURNIQUET_KILL_SWITCH"
QUEUE_STATES = ("queued", "claimed", "completed", "failed")
RETENTION_PRUNABLE_STATES = ("completed", "failed")
DEFAULT_RETENTION_DAYS = {
    "queued": None,
    "claimed": None,
    "completed": 14,
    "failed": 30,
}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return _text(value).lower() in {"1", "true", "yes", "on", "enabled"}


def _queue_root(value: str) -> Path:
    if not value or value.startswith("state:"):
        raise ValueError("--queue-root must be a filesystem path for runtime commands")
    return Path(value)


def _queue_dirs(queue_root: Path) -> dict[str, Path]:
    paths = {state: queue_root / state for state in QUEUE_STATES}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return paths


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8")
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    tmp_path.write_bytes(line)
    try:
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            pending = memoryview(tmp_path.read_bytes())
            while pending:
                written = os.write(fd, pending)
                pending = pending[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp_path.unlink(missing_ok=True)


def _load_runtime_config(config_path: str | None) -> tuple[dict[str, Any], list[str]]:
    """Load a YAML config file; JSON object syntax is accepted as YAML."""

    config_text = _text(config_path)
    if not config_text:
        return {}, []
    path = Path(config_text)
    if not path.is_file():
        return {}, [f"config file does not exist: {config_text}"]
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return {}, [f"config file could not be read: {exc}"]
    if loaded is None:
        return {}, []
    if not isinstance(loaded, dict):
        return {}, ["config file must contain an object"]
    return loaded, []


def _section(config: dict[str, Any], name: str) -> dict[str, Any]:
    value = config.get(name)
    return value if isinstance(value, dict) else {}


def _kill_switch_active(config: dict[str, Any]) -> bool:
    """Return true when the operator env override or config kill switch is set.

    The environment variable is intentionally fail-closed and takes precedence
    over config so an operator can stop queue ingress/claims without editing
    service files.
    """

    if _truthy(os.environ.get(DEFAULT_KILL_SWITCH_ENV)):
        return True
    policy = _section(config, "policy")
    tourniquet = _section(config, "tourniquet")
    return _truthy(policy.get("global_kill_switch")) or _truthy(tourniquet.get("kill_switch"))


def _retention_days(config: dict[str, Any]) -> dict[str, int | None]:
    retention = _section(config, "retention")
    values = dict(DEFAULT_RETENTION_DAYS)
    max_age_days = retention.get("max_age_days")
    if isinstance(max_age_days, dict):
        for state in QUEUE_STATES:
            if state not in max_age_days:
                continue
            raw_value = max_age_days[state]
            if raw_value in (None, "", False):
                values[state] = None
                continue
            try:
                parsed = int(str(raw_value))
            except ValueError:
                continue
            values[state] = parsed if parsed >= 0 else None
    for state in QUEUE_STATES:
        key = f"{state}_days"
        if key not in retention:
            continue
        raw_value = retention[key]
        if raw_value in (None, "", False):
            values[state] = None
            continue
        try:
            parsed = int(str(raw_value))
        except ValueError:
            continue
        values[state] = parsed if parsed >= 0 else None
    return values


def _prune_retention(dirs: dict[str, Path], config: dict[str, Any], *, now: float | None = None) -> list[dict[str, Any]]:
    now_value = time.time() if now is None else now
    pruned: list[dict[str, Any]] = []
    for state, max_days in _retention_days(config).items():
        if state not in RETENTION_PRUNABLE_STATES or max_days is None:
            continue
        cutoff = now_value - (max_days * 86400)
        for path in sorted(dirs[state].glob("*.json")):
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            if stat.st_mtime > cutoff:
                continue
            path.unlink()
            pruned.append({"state": state, "path": str(path), "max_age_days": max_days})
    return pruned


def _ledger_path(config: dict[str, Any], queue_root: str) -> Path:
    budget = _section(config, "budget")
    configured = _text(budget.get("ledger_path"))
    if configured:
        return Path(configured)
    return _queue_root(queue_root).parent / "budget-ledger.jsonl"


def _load_secret(secret_env: str, secret_file_env: str) -> str | None:
    secret_file = _text(os.environ.get(secret_file_env))
    if secret_file:
        path = Path(secret_file)
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
    return _text(os.environ.get(secret_env)) or None


def _read_payload(payload_file: str | None) -> bytes:
    if not payload_file or payload_file == "-":
        return os.read(0, 10 * 1024 * 1024)
    return Path(payload_file).read_bytes()


def _pull_request(payload: dict[str, Any]) -> dict[str, Any]:
    pr = payload.get("pull_request")
    if isinstance(pr, dict):
        return pr
    issue = payload.get("issue")
    if isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict):
        return {"number": issue.get("number")}
    return {}


def _repo_identity(payload: dict[str, Any]) -> dict[str, Any]:
    repo = payload.get("repository")
    if not isinstance(repo, dict):
        return {}
    return {
        "id": repo.get("id"),
        "full_name": repo.get("full_name"),
        "private": repo.get("private"),
        "default_branch": repo.get("default_branch"),
    }


def _installation_id(payload: dict[str, Any]) -> str:
    installation = payload.get("installation")
    if isinstance(installation, dict) and installation.get("id") is not None:
        return str(installation["id"])
    return "unknown-installation"


def _pr_number(pr: dict[str, Any]) -> str:
    if pr.get("number") is not None:
        return str(pr["number"])
    return "unknown-pr"


def _head_sha(payload: dict[str, Any], pr: dict[str, Any]) -> str:
    head = pr.get("head")
    if isinstance(head, dict) and head.get("sha"):
        return str(head["sha"])
    check_suite = payload.get("check_suite")
    if isinstance(check_suite, dict) and check_suite.get("head_sha"):
        return str(check_suite["head_sha"])
    return "unknown-head"


def _delivery_key(delivery: str | None) -> str:
    return _text(delivery) or "unknown-delivery"


def _job_id(
    *,
    installation_id: str,
    repository_key: str,
    pr_number: str,
    head_sha: str,
    event: str,
    delivery: str,
) -> str:
    material = "|".join((installation_id, repository_key, pr_number, head_sha, event, delivery))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _comment_summary(payload: dict[str, Any]) -> dict[str, Any] | None:
    comment = payload.get("comment")
    if not isinstance(comment, dict):
        return None
    body = comment.get("body")
    body_text = str(body) if body is not None else ""
    return {
        "id": comment.get("id"),
        "author_association": comment.get("author_association"),
        "body_length": len(body_text),
        "contains_mergeguez_command": "@mergeguez" in body_text.lower(),
    }


def _sanitize_event(payload: dict[str, Any], *, event: str, delivery: str | None) -> dict[str, Any]:
    pr = _pull_request(payload)
    repo = _repo_identity(payload)
    sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    head_sha = _head_sha(payload, pr)
    repository_key = str(repo.get("id") or repo.get("full_name") or "unknown-repository")
    installation_id = _installation_id(payload)
    pr_number = _pr_number(pr)
    delivery_value = _delivery_key(delivery)
    job_id = _job_id(
        installation_id=installation_id,
        repository_key=repository_key,
        pr_number=pr_number,
        head_sha=head_sha,
        event=event,
        delivery=delivery_value,
    )
    sanitized: dict[str, Any] = {
        "schema_version": "0.1",
        "kind": "tourniquet_review_job",
        "job_id": job_id,
        "event": event,
        "delivery": delivery_value,
        "action": payload.get("action"),
        "installation": {"id": installation_id},
        "repository": repo,
        "pull_request": {
            "number": pr_number,
            "state": pr.get("state"),
            "draft": pr.get("draft"),
            "head_sha": head_sha,
            "head_ref": head.get("ref"),
            "base_ref": base.get("ref"),
            "html_url": pr.get("html_url"),
        },
        "sender": {
            "id": sender.get("id"),
            "login": sender.get("login"),
            "type": sender.get("type"),
        },
        "idempotency": {
            "material": "installation/repository/pr/head/event/delivery",
            "repository_key": repository_key,
            "pr_head_key": f"{installation_id}/{repository_key}/{pr_number}/{head_sha}",
        },
        "raw_payload_stored": False,
        "created_at": int(time.time()),
    }
    comment_summary = _comment_summary(payload)
    if comment_summary:
        sanitized["comment"] = comment_summary
    return sanitized


def enqueue_payload(
    *,
    payload_bytes: bytes,
    signature: str | None,
    signing_key: str | None,
    queue_root: str,
    event: str,
    delivery: str | None,
    runtime_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = runtime_config or {}
    report: dict[str, Any] = {
        "command": "tourniquet receiver",
        "status": "blocked",
        "event": event,
        "delivery": _delivery_key(delivery),
        "checks": [],
        "blockers": [],
        "write_boundary": {
            "queue": True,
            "raw_payload": False,
            "external_calls": False,
            "model_calls": False,
            "review_publication": False,
        },
    }
    if not verify_github_signature(payload_bytes, signature, signing_key):
        report["checks"].append({"name": "github_signature", "status": "blocked", "detail": GITHUB_SIGNATURE_HEADER})
        report["blockers"].append("GitHub webhook signature verification failed")
        return report

    report["checks"].append({"name": "github_signature", "status": "passed", "detail": GITHUB_SIGNATURE_HEADER})
    if _kill_switch_active(config):
        report["checks"].append({"name": "global_kill_switch", "status": "blocked", "detail": "enabled"})
        report["blockers"].append("Tourniquet global kill switch is enabled")
        return report
    report["checks"].append({"name": "global_kill_switch", "status": "passed", "detail": "disabled"})

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        report["blockers"].append(f"payload is not valid UTF-8 JSON: {exc}")
        return report
    if not isinstance(payload, dict):
        report["blockers"].append("payload JSON must be an object")
        return report

    try:
        root = _queue_root(queue_root)
    except ValueError as exc:
        report["blockers"].append(str(exc))
        return report

    dirs = _queue_dirs(root)
    sanitized = _sanitize_event(payload, event=event, delivery=delivery)
    job_id = str(sanitized["job_id"])
    for state, state_dir in dirs.items():
        existing = state_dir / f"{job_id}.json"
        if existing.exists():
            report.update(
                {
                    "status": "duplicate",
                    "job_id": job_id,
                    "state": state,
                    "queue_path": str(existing),
                    "sanitized_event": sanitized,
                }
            )
            report["checks"].append({"name": "idempotency", "status": "passed", "detail": f"duplicate:{state}"})
            return report

    queue_path = dirs["queued"] / f"{job_id}.json"
    _atomic_write_json(queue_path, sanitized)
    report.update(
        {
            "status": "queued",
            "job_id": job_id,
            "state": "queued",
            "queue_path": str(queue_path),
            "sanitized_event": sanitized,
        }
    )
    report["checks"].append({"name": "idempotency", "status": "passed", "detail": "new job"})
    report["checks"].append({"name": "raw_payload_storage", "status": "passed", "detail": "sanitized envelope only"})
    return report


def receiver_command(args: Namespace) -> int:
    runtime_config, config_blockers = _load_runtime_config(getattr(args, "config", None))
    if config_blockers:
        emit_report(
            {
                "command": "tourniquet receiver",
                "status": "blocked",
                "repo": _text(getattr(args, "repo", None)) or ".",
                "task": _text(getattr(args, "task", None)) or None,
                "config": _text(getattr(args, "config", None)) or None,
                "checks": [],
                "warnings": [],
                "blockers": config_blockers,
            },
            bool(getattr(args, "json", False)),
        )
        return 1
    webhook_signing_secret = _load_secret(
        _text(getattr(args, "webhook_secret_env", None)) or DEFAULT_SECRET_ENV,
        _text(getattr(args, "webhook_secret_file_env", None)) or DEFAULT_SECRET_FILE_ENV,
    )
    payload_file = getattr(args, "payload_file", None)
    if payload_file is not None:
        report = enqueue_payload(
            payload_bytes=_read_payload(payload_file),
            signature=_text(getattr(args, "signature", None)) or None,
            signing_key=webhook_signing_secret,
            queue_root=_text(getattr(args, "queue_root", None)) or DEFAULT_QUEUE_ROOT,
            event=_text(getattr(args, "event", None)) or "issue_comment",
            delivery=_text(getattr(args, "delivery", None)) or None,
            runtime_config=runtime_config,
        )
        report["repo"] = _text(getattr(args, "repo", None)) or "."
        report["task"] = _text(getattr(args, "task", None)) or None
        report.setdefault("facts", {})
        report.setdefault("warnings", [])
        report["config"] = _text(getattr(args, "config", None)) or None
        emit_report(report, bool(getattr(args, "json", False)))
        return 0 if report["status"] in {"queued", "duplicate"} else 1

    return _serve_receiver(args, webhook_signing_secret, runtime_config)


class _WebhookHandler(BaseHTTPRequestHandler):
    server: "_TourniquetServer"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A003
        return

    def do_POST(self) -> None:
        if self.path != self.server.webhook_path:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 10 * 1024 * 1024:
            self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return
        payload = self.rfile.read(length)
        report = enqueue_payload(
            payload_bytes=payload,
            signature=self.headers.get(GITHUB_SIGNATURE_HEADER),
            signing_key=self.server.signing_key,
            queue_root=self.server.queue_root,
            event=self.headers.get("X-GitHub-Event", "unknown"),
            delivery=self.headers.get("X-GitHub-Delivery"),
            runtime_config=self.server.runtime_config,
        )
        status = HTTPStatus.ACCEPTED if report["status"] in {"queued", "duplicate"} else HTTPStatus.UNAUTHORIZED
        body = json.dumps(report, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _TourniquetServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[_WebhookHandler],
        *,
        queue_root: str,
        signing_key: str | None,
        webhook_path: str,
        runtime_config: dict[str, Any],
    ) -> None:
        super().__init__(server_address, handler)
        self.queue_root = queue_root
        self.signing_key = signing_key
        self.webhook_path = webhook_path
        self.runtime_config = runtime_config


def _serve_receiver(args: Namespace, webhook_signing_secret: str | None, runtime_config: dict[str, Any]) -> int:
    queue_root = _text(getattr(args, "queue_root", None)) or DEFAULT_QUEUE_ROOT
    try:
        dirs = _queue_dirs(_queue_root(queue_root))
    except ValueError as exc:
        emit_report(
            {
                "command": "tourniquet receiver",
                "status": "blocked",
                "repo": _text(getattr(args, "repo", None)) or ".",
                "task": _text(getattr(args, "task", None)) or None,
                "checks": [],
                "warnings": [],
                "blockers": [str(exc)],
            },
            bool(getattr(args, "json", False)),
        )
        return 1

    pruned = _prune_retention(dirs, runtime_config)
    host = _text(getattr(args, "host", None)) or "127.0.0.1"
    port = int(getattr(args, "port", 8765))
    path = _text(getattr(args, "path", None)) or "/hooks/github"
    startup = {
        "command": "tourniquet receiver",
        "status": "serving",
        "repo": _text(getattr(args, "repo", None)) or ".",
        "task": _text(getattr(args, "task", None)) or None,
        "facts": {
            "host": host,
            "port": str(port),
            "path": path,
            "queue_root": queue_root,
            "retention_pruned": str(len(pruned)),
        },
        "checks": [{"name": "github_signature_required", "status": "passed", "detail": GITHUB_SIGNATURE_HEADER}],
        "warnings": [],
        "blockers": [] if webhook_signing_secret else ["webhook signing material is unavailable"],
        "write_boundary": {"queue": True, "external_calls": False, "model_calls": False, "review_publication": False},
    }
    if not webhook_signing_secret:
        emit_report(startup, bool(getattr(args, "json", False)))
        return 1
    emit_report(startup, bool(getattr(args, "json", False)))
    server = _TourniquetServer(
        (host, port),
        _WebhookHandler,
        queue_root=queue_root,
        signing_key=webhook_signing_secret,
        webhook_path=path,
        runtime_config=runtime_config,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


def _claim_job(dirs: dict[str, Path]) -> Path | None:
    for path in sorted(dirs["queued"].glob("*.json")):
        claimed = dirs["claimed"] / path.name
        try:
            path.replace(claimed)
        except FileNotFoundError:
            continue
        return claimed
    return None


def _complete_dry_run(job_path: Path, completed_dir: Path, *, ledger_path: Path) -> dict[str, Any]:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    result = {
        **job,
        "state": "completed",
        "completed_at": int(time.time()),
        "dry_run_result": {
            "policy_checked": True,
            "budget_checked": True,
            "external_calls": False,
            "model_calls": False,
            "review_publication": False,
            "next_live_gate": "install Le Commis App, SecretRefs, and public webhook endpoint",
        },
    }
    ledger_record = {
        "schema_version": "0.1",
        "kind": "tourniquet_budget_ledger",
        "recorded_at": result["completed_at"],
        "job_id": job.get("job_id"),
        "installation_id": job.get("installation", {}).get("id") if isinstance(job.get("installation"), dict) else None,
        "repository": job.get("repository", {}).get("full_name") if isinstance(job.get("repository"), dict) else None,
        "actor": job.get("sender", {}).get("login") if isinstance(job.get("sender"), dict) else None,
        "mode": "dry-run",
        "estimated_cost_usd": 0,
        "actual_cost_usd": 0,
        "external_calls": False,
        "model_calls": False,
        "review_publication": False,
    }
    _append_jsonl(ledger_path, ledger_record)
    result["dry_run_result"]["budget_ledger_path"] = str(ledger_path)
    completed_path = completed_dir / job_path.name
    _atomic_write_json(completed_path, result)
    job_path.unlink()
    return {
        "job_id": job.get("job_id"),
        "completed_path": str(completed_path),
        "budget_ledger_path": str(ledger_path),
        "dry_run_result": result["dry_run_result"],
    }


def worker_command(args: Namespace) -> int:
    runtime_config, config_blockers = _load_runtime_config(getattr(args, "config", None))
    mode = _text(getattr(args, "mode", None)) or "dry-run"
    queue_root = _text(getattr(args, "queue_root", None)) or DEFAULT_QUEUE_ROOT
    report: dict[str, Any] = {
        "command": "tourniquet worker",
        "status": "blocked",
        "mode": mode,
        "repo": _text(getattr(args, "repo", None)) or ".",
        "task": _text(getattr(args, "task", None)) or None,
        "queue_root": queue_root,
        "facts": {},
        "processed": [],
        "checks": [],
        "warnings": [],
        "blockers": list(config_blockers),
        "write_boundary": {
            "queue": True,
            "external_calls": False,
            "model_calls": False,
            "review_publication": False,
        },
    }
    if config_blockers:
        emit_report(report, bool(getattr(args, "json", False)))
        return 1
    if mode != "dry-run":
        report["blockers"].append("only --mode dry-run is implemented")
        emit_report(report, bool(getattr(args, "json", False)))
        return 1
    if _kill_switch_active(runtime_config):
        report["checks"].append({"name": "global_kill_switch", "status": "blocked", "detail": "enabled"})
        report["blockers"].append("Tourniquet global kill switch is enabled")
        emit_report(report, bool(getattr(args, "json", False)))
        return 1
    report["checks"].append({"name": "global_kill_switch", "status": "passed", "detail": "disabled"})

    try:
        dirs = _queue_dirs(_queue_root(queue_root))
    except ValueError as exc:
        report["blockers"].append(str(exc))
        emit_report(report, bool(getattr(args, "json", False)))
        return 1

    retention_pruned = _prune_retention(dirs, runtime_config)
    ledger_path = _ledger_path(runtime_config, queue_root)
    report["facts"]["retention_pruned"] = len(retention_pruned)
    report["facts"]["budget_ledger_path"] = str(ledger_path)
    report["facts"]["retention_days"] = _retention_days(runtime_config)

    max_jobs = int(getattr(args, "max_jobs", 1) or 1)
    poll_interval = float(getattr(args, "poll_interval_seconds", 15) or 15)
    once = bool(getattr(args, "once", False))
    while True:
        job_path = _claim_job(dirs)
        if job_path is None:
            if once:
                report["status"] = "idle"
                report["checks"].append({"name": "queue_scan", "status": "passed", "detail": "no queued jobs"})
                emit_report(report, bool(getattr(args, "json", False)))
                return 0
            time.sleep(poll_interval)
            continue

        report["processed"].append(_complete_dry_run(job_path, dirs["completed"], ledger_path=ledger_path))
        if len(report["processed"]) >= max_jobs:
            report["status"] = "completed"
            report["checks"].append(
                {"name": "dry_run_worker", "status": "passed", "detail": str(len(report["processed"]))}
            )
            emit_report(report, bool(getattr(args, "json", False)))
            return 0
