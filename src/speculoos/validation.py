"""Validation checks for Speculoos repositories."""

from __future__ import annotations

import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

from .delivery_policy_repo import collect_repo_delivery_policy
from .documentation_sync import classify_documentation_sync_paths, parse_documentation_impact
from .reporting import emit_report
from .status import collect_status
from .surfaces import broker_available, default_broker_command, load_github_surface, needs_project_sync
from .task_metadata import load_task_metadata, task_validation_commands

SECRET_RE = re.compile(
    r"BEGIN (RSA |OPENSSH |EC |DSA )?PRIVATE KEY|"
    r"gh[pousr]_[A-Za-z0-9_]+|"
    r"sk-[A-Za-z0-9]{20,}|"
    r"\bapi[_-]?key\b\s*[:=]\s*[^\s<]+|"
    r"\bsecret\b\s*[:=]\s*[^\s<]+|"
    r"(?<!id-)\btoken\b\s*[:=]\s*[^\s<]+",
    re.IGNORECASE,
)
FORBIDDEN_PATH_RE = re.compile(
    r"(^|/)(\.env|\.openclaw|\.agents|tmp|logs?|sessions?)(/|$)|"
    r"\.(pem|key|p12|pfx|faiss|index)$"
)
ORDINARY_CLOSEOUT_RESIDUE_STATUSES = {
    "implementation",
    "local-implementation",
    "in_progress",
    "in-progress",
    "inprogress",
}
SELF_FINALIZING_CLOSEOUT_STATUSES = {"self_finalizing_closeout", "metadata_closeout"}
TERMINAL_PROJECT_STATUSES = {"done", "closed"}
YAML_NULLS = {"", "null", "~"}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _git_lines(repo: Path, *args: str) -> list[str]:
    result = _git(repo, *args)
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line]


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _clean_metadata_scalar(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    cleaned = str(value).strip()
    if cleaned.lower() in YAML_NULLS:
        return None
    return cleaned


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _pull_request_number(value: Any) -> int | None:
    cleaned = _clean_metadata_scalar(value)
    if not cleaned:
        return None
    if cleaned.isdigit():
        return int(cleaned)
    match = re.search(r"/pull/(\d+)(?:\D|$)", cleaned)
    if match:
        return int(match.group(1))
    return None


def _is_closeout_task(task_id: str, title: str | None) -> bool:
    task_key = task_id.lower()
    task_title = str(title or "").lower()
    text = f"{task_key} {task_title}"
    return (
        "closeout-metadata" in text
        or "metadata closeout" in text
        or "closeout metadata" in text
        or task_key.endswith("-release-closeout")
        or "release closeout" in task_title
    )


def _merge_commit_for_pr(repo: Path, pr_number: int | None) -> str | None:
    if pr_number is None:
        return None
    result = _git(repo, "log", "--first-parent", f"--grep=Merge pull request #{pr_number}", "--format=%H", "-1")
    return result.stdout.strip() or None


def metadata_closeout_residue(repo: Path) -> list[dict[str, str]]:
    tasks_dir = repo / ".speculoos" / "tasks"
    if not tasks_dir.exists():
        return []

    residue: list[dict[str, str]] = []
    for path in sorted(tasks_dir.glob("*.yaml")):
        payload = _read_yaml_mapping(path)
        task_id = _clean_metadata_scalar(payload.get("id")) or path.stem
        title = _clean_metadata_scalar(payload.get("title"))
        if not _is_closeout_task(task_id, title):
            continue
        status = (_clean_metadata_scalar(payload.get("status")) or "").lower()
        if status not in ORDINARY_CLOSEOUT_RESIDUE_STATUSES:
            continue
        github = _as_mapping(payload.get("github"))
        project_status = (_clean_metadata_scalar(github.get("project_status")) or "").lower()
        pull_request = _pull_request_number(github.get("pull_request"))
        merge_commit = _clean_metadata_scalar(github.get("merge_commit")) or _merge_commit_for_pr(repo, pull_request)
        if not merge_commit and project_status not in TERMINAL_PROJECT_STATUSES:
            continue
        residue.append(
            {
                "task": task_id,
                "status": status,
                "pull_request": str(pull_request or "unknown"),
                "merge_commit": merge_commit or "project-status-terminal",
            }
        )
    return residue


def metadata_closeout_residue_gate(repo: Path) -> tuple[dict[str, str], list[str]]:
    residue = metadata_closeout_residue(repo)
    if not residue:
        return _check("metadata_closeout_residue", "passed", "no merged ordinary closeout residue"), []

    detail = ", ".join(f"{item['task']}#{item['pull_request']}={item['status']}" for item in residue)
    return (
        _check("metadata_closeout_residue", "failed", detail[:300]),
        [
            "merged closeout PR task files still use ordinary implementation status; "
            "mark them self_finalizing_closeout or metadata_closeout before release/promotion"
        ],
    )


def run_shell_validation(repo: Path, index: int, command: str) -> tuple[dict[str, str], str | None]:
    result = subprocess.run(
        command,
        cwd=repo,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if result.returncode == 0:
        return _check(f"custom_validation_{index}", "passed"), None
    detail = " ".join(result.stdout.splitlines()[-5:])[:300]
    return _check(f"custom_validation_{index}", "failed", detail), f"custom_validation_{index} failed"


def changed_files(repo: Path) -> list[str]:
    names = set(_git_lines(repo, "diff", "--name-only"))
    names.update(_git_lines(repo, "diff", "--cached", "--name-only"))
    names.update(_git_lines(repo, "ls-files", "--others", "--exclude-standard"))
    return sorted(names)


def documentation_sync_gate(
    repo: Path,
    task_payload: dict[str, Any],
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    files = changed_files(repo)
    public_surface_files, user_facing_docs = classify_documentation_sync_paths(files)
    facts = {
        "public_surface_count": str(len(public_surface_files)),
        "user_facing_doc_count": str(len(user_facing_docs)),
    }
    if not public_surface_files:
        return _check("documentation_sync", "passed", "no public Speculoos surface changes"), [], facts

    impact_status, rationale, errors = parse_documentation_impact(task_payload)
    if errors:
        detail = "; ".join(errors)[:300]
        return _check("documentation_sync", "failed", detail), errors, facts

    if user_facing_docs:
        detail = f"public={len(public_surface_files)} docs={len(user_facing_docs)}"
        return _check("documentation_sync", "passed", detail), [], facts

    if impact_status == "none" and rationale:
        facts["documentation_impact_override"] = "none"
        return _check("documentation_sync", "passed", rationale[:300]), [], facts

    detail = ", ".join(public_surface_files[:5])
    blockers = [
        "public Speculoos surface changes require README.md or docs/ updates, "
        "or task metadata documentation_impact.status: none with a rationale"
    ]
    return _check("documentation_sync", "failed", detail[:300]), blockers, facts


def private_data_scan(repo: Path) -> tuple[dict[str, str], str | None]:
    files = changed_files(repo)
    if not files:
        return _check("private_data_scan", "passed", "no changed files"), None

    forbidden = [path for path in files if FORBIDDEN_PATH_RE.search(path)]
    if forbidden:
        return _check("private_data_scan", "failed", " ".join(forbidden)[:300]), "forbidden private/generated path changed"

    diff = _git(repo, "diff", "--unified=0", "--no-ext-diff").stdout
    staged = _git(repo, "diff", "--cached", "--unified=0", "--no-ext-diff").stdout
    added_lines = [
        line[1:]
        for line in (diff + "\n" + staged).splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    hits = [line[:120] for line in added_lines if SECRET_RE.search(line)]

    for relative in files:
        path = repo / relative
        if not path.is_file():
            continue
        tracked = _git(repo, "ls-files", "--error-unmatch", relative).returncode == 0
        if tracked:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if SECRET_RE.search(text):
            hits.append(relative)

    if hits:
        return _check("private_data_scan", "failed", " ".join(hits)[:300]), "potential secret/token pattern in changed files"
    return _check("private_data_scan", "passed", "changed files scanned"), None


def _manifest_identity(repo: Path) -> tuple[str | None, str | None]:
    path = repo / ".speculoos" / "manifest.yaml"
    if not path.exists():
        return None, None
    text = path.read_text(encoding="utf-8")
    human = re.search(r"human_author:.*?email:\s*([^\s]+)", text, re.DOTALL)
    coauthor = re.search(r"co_authored_by:.*?email:\s*([^\s]+)", text, re.DOTALL)
    return (human.group(1) if human else None, coauthor.group(1) if coauthor else None)


def commit_identity(repo: Path, base: str) -> tuple[list[dict[str, str]], list[str]]:
    checks: list[dict[str, str]] = []
    blockers: list[str] = []
    human_email, coauthor_email = _manifest_identity(repo)
    configured = _git(repo, "config", "user.email").stdout.strip()

    if human_email and configured == human_email:
        checks.append(_check("commit_identity_git_config", "passed", configured))
    elif human_email:
        checks.append(_check("commit_identity_git_config", "failed", configured or "missing"))
        blockers.append("git user.email does not match manifest human_author email")
    else:
        checks.append(_check("commit_identity_git_config", "skipped", "manifest identity missing"))

    base_present = _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{base}").returncode == 0
    if not base_present:
        base_present = _git(repo, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{base}").returncode == 0
    if not base_present:
        checks.append(_check("commit_identity_history", "skipped", f"base {base} missing"))
        return checks, blockers

    commits = _git_lines(repo, "rev-list", "--first-parent", f"{base}..HEAD")
    bad: list[str] = []
    for commit in commits:
        author = _git(repo, "show", "-s", "--format=%ae", commit).stdout.strip()
        body = _git(repo, "show", "-s", "--format=%B", commit).stdout
        if human_email and author != human_email:
            bad.append(f"{commit[:7]} author {author}")
        if coauthor_email and f"<{coauthor_email}>" not in body:
            bad.append(f"{commit[:7]} missing co-author")
    if bad:
        checks.append(_check("commit_identity_history", "failed", "; ".join(bad)[:300]))
        blockers.append("commit identity history check failed")
    else:
        checks.append(_check("commit_identity_history", "passed", f"checked {len(commits)} commit(s)"))
    return checks, blockers


def collect_validate(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    if args.task:
        facts["task"] = args.task
    else:
        warnings.append("missing --task; validation will run repo-level checks only")
    task_metadata = load_task_metadata(repo, args.task)
    task_payload = task_metadata.payload if not task_metadata.errors else {}
    if task_metadata.relative_path:
        facts["task_file"] = task_metadata.relative_path
    if task_metadata.errors:
        blockers.extend(task_metadata.errors)
        checks.append(_check("task_metadata", "failed", "; ".join(task_metadata.errors)[:300]))
    elif task_metadata.exists:
        checks.append(_check("task_metadata", "passed", task_metadata.relative_path or "loaded"))
    elif args.task:
        warnings.append(
            f"task metadata not found for validation hydration or documentation-sync lint: "
            f"{task_metadata.relative_path}"
        )
        checks.append(_check("task_metadata", "skipped", "task file not found"))

    if task_payload:
        delivery = collect_repo_delivery_policy(repo, task_payload)
        blockers.extend(delivery["blockers"])
        warnings.extend(delivery["warnings"])
        checks.extend(delivery["checks"])
        facts.update(delivery["facts"])

    github_surface = load_github_surface(repo)
    github_metadata = github_surface.get("metadata", {})
    broker_command = default_broker_command()
    if github_surface.get("exists") and needs_project_sync(github_metadata) and broker_available(broker_command):
        task_detail = github_metadata.get("current_task_id") or args.task or "current task"
        content = github_metadata.get("issue") or github_metadata.get("pull_request") or "issue/PR"
        warnings.append(
            f"GitHub Project item appears unsynced for {task_detail} ({content}); "
            f"run speculoos surface-sync --sync-github-project --broker-command {broker_command}"
        )
        checks.append(_check("github_project_sync_lint", "warning", "broker available"))
    elif github_surface.get("exists"):
        checks.append(_check("github_project_sync_lint", "passed", "no actionable pending ProjectV2 sync"))

    explicit_validations = list(args.validations)
    validations = explicit_validations or task_validation_commands(task_payload)
    facts["validation_count"] = str(len(validations))
    facts["validation_source"] = "cli" if explicit_validations else ("task_metadata" if validations else "missing")
    if not validations:
        blockers.append("no --validation commands supplied or recorded in task metadata")
    for index, command in enumerate(validations, start=1):
        check, blocker = run_shell_validation(repo, index, command)
        checks.append(check)
        if blocker:
            blockers.append(blocker)

    check, blocker = private_data_scan(repo)
    checks.append(check)
    if blocker:
        blockers.append(blocker)

    check, doc_blockers, doc_facts = documentation_sync_gate(repo, task_payload)
    checks.append(check)
    blockers.extend(doc_blockers)
    for key, value in doc_facts.items():
        facts[f"documentation_sync.{key}"] = value

    check, residue_blockers = metadata_closeout_residue_gate(repo)
    checks.append(check)
    blockers.extend(residue_blockers)

    identity_checks, identity_blockers = commit_identity(repo, args.base)
    checks.extend(identity_checks)
    blockers.extend(identity_blockers)

    return {
        "command": "validate",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "task": args.task,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }


def validate_command(args: Namespace) -> int:
    report = collect_validate(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
