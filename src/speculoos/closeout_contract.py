"""Pre-merge closeout contracts and post-merge readback helpers."""

from __future__ import annotations

import io
import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from . import github_pr_state
from .task_metadata import load_task_metadata

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
HEAD_SHA_SENTINELS = {"merge-plan-exact-head", "merge_plan_exact_head", "live-pr-head", "live_pr_head"}
COAUTHOR_RE = re.compile(
    r"co_authored_by:.*?name:\s*(?P<name>[^\n]+).*?email:\s*(?P<email>[^\n]+)",
    re.DOTALL,
)


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _clean(value: object) -> str:
    text = _safe_text(value)
    return "" if text.lower() in {"", "null", "~", "none"} else text


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _contract_value(payload: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload:
            return payload[key]
    return None


def _positive_pr(value: object) -> str:
    text = _clean(value).removeprefix("#")
    return text if text.isdigit() and int(text) > 0 else ""


def _bool_value(value: object) -> tuple[bool | None, str]:
    if isinstance(value, bool):
        return value, "true" if value else "false"
    text = _clean(value).lower()
    if text in {"true", "yes", "1", "delete", "deleted"}:
        return True, text
    if text in {"false", "no", "0", "keep", "kept"}:
        return False, text
    return None, text


def _task_id_is_safe(value: str) -> bool:
    return bool(TASK_ID_RE.fullmatch(value)) and ".." not in value


def _branch_matches_task(task: dict[str, Any], expected_head_branch: str) -> bool:
    if not expected_head_branch:
        return False
    return _clean(task.get("branch")) == expected_head_branch


def _discover_task_id(repo: Path, task_arg: object, expected_head_branch: str) -> tuple[str, str]:
    explicit = _clean(task_arg)
    if explicit:
        return explicit, "argument"

    manifest = _read_yaml_mapping(repo / ".speculoos" / "manifest.yaml")
    github_surface = _read_yaml_mapping(repo / ".speculoos" / "surfaces" / "github.yaml")
    manifest_repo = _as_mapping(manifest.get("repository"))
    github_current = _as_mapping(github_surface.get("current_task"))

    github_id = _clean(github_current.get("id"))
    if github_id and _clean(github_current.get("branch")) == expected_head_branch:
        return github_id, "github_surface.current_task"

    manifest_id = _clean(manifest.get("canonical_task"))
    if manifest_id and _clean(manifest_repo.get("working_branch")) == expected_head_branch:
        return manifest_id, "manifest.canonical_task"

    tasks_dir = repo / ".speculoos" / "tasks"
    if expected_head_branch and tasks_dir.exists():
        for path in sorted(tasks_dir.glob("*.yaml")):
            task = _read_yaml_mapping(path)
            if _branch_matches_task(task, expected_head_branch):
                return _clean(task.get("id")) or path.stem, "task.branch"

    return "", "not-found"


def _github_metadata_checks(
    task_payload: dict[str, Any],
    *,
    pr_number: str | None,
    expected_base: str,
    expected_head_branch: str,
) -> tuple[list[str], list[dict[str, str]]]:
    github = _as_mapping(task_payload.get("github"))
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    recorded_pr = _positive_pr(github.get("pull_request"))
    recorded_base = _clean(task_payload.get("base_branch"))
    recorded_branch = _clean(task_payload.get("branch"))

    if recorded_pr and pr_number and recorded_pr != pr_number:
        blockers.append(f"task github.pull_request mismatch: expected {pr_number}, got {recorded_pr}")
        checks.append(_check("post_merge_contract_github_pr", "blocked", recorded_pr))
    elif recorded_pr:
        checks.append(_check("post_merge_contract_github_pr", "passed", recorded_pr))

    if recorded_base and recorded_base != expected_base:
        blockers.append(f"task base_branch mismatch: expected {expected_base}, got {recorded_base}")
        checks.append(_check("post_merge_contract_task_base", "blocked", recorded_base))
    elif recorded_base:
        checks.append(_check("post_merge_contract_task_base", "passed", recorded_base))

    if expected_head_branch and recorded_branch and recorded_branch != expected_head_branch:
        blockers.append(f"task branch mismatch: expected {expected_head_branch}, got {recorded_branch}")
        checks.append(_check("post_merge_contract_task_branch", "blocked", recorded_branch))
    elif recorded_branch:
        checks.append(_check("post_merge_contract_task_branch", "passed", recorded_branch))
    return blockers, checks


def collect_post_merge_contract(
    *,
    repo: Path,
    task: object,
    pr_number: str | None,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str | None,
    merge_actor: str,
    delete_branch_after_merge: bool,
) -> dict[str, Any]:
    """Validate the original PR's committed post-merge expectation block."""

    facts: dict[str, str] = {
        "post_merge_contract": "not-found",
        "post_merge_contract_task": "none",
        "post_merge_delete_branch_after_merge": "true" if delete_branch_after_merge else "false",
    }
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    task_id, task_source = _discover_task_id(repo, task, expected_head_branch)

    if not task_id:
        warnings.append("no matching task metadata found for post_merge_expected contract")
        checks.append(_check("post_merge_contract", "skipped", "no matching task metadata"))
        return {
            "status": "skipped",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "task": None,
            "contract": {},
        }

    facts["post_merge_contract_task"] = task_id
    facts["post_merge_contract_task_source"] = task_source
    if not _task_id_is_safe(task_id):
        blockers.append("post_merge_expected task id is unsafe")
        checks.append(_check("post_merge_contract_task", "blocked", task_id))
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "task": task_id,
            "contract": {},
        }

    task_metadata = load_task_metadata(repo, task_id)
    task_payload = task_metadata.payload
    if task_metadata.errors or not task_metadata.exists:
        detail = "; ".join(task_metadata.errors) or f"missing task metadata: {task_metadata.relative_path}"
        blockers.append(detail)
        checks.append(_check("post_merge_contract_task", "blocked", detail[:300]))
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "task": task_id,
            "contract": {},
        }

    checks.append(_check("post_merge_contract_task", "passed", task_metadata.relative_path or "loaded"))
    contract = task_payload.get("post_merge_expected")
    if not isinstance(contract, dict):
        facts["post_merge_contract"] = "blocked"
        blockers.append("task metadata needs a post_merge_expected mapping before merge")
        checks.append(_check("post_merge_contract", "blocked", "missing post_merge_expected"))
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "task": task_id,
            "contract": {},
        }

    facts["post_merge_contract"] = "present"
    checks.append(_check("post_merge_contract", "passed", "post_merge_expected"))
    metadata_blockers, metadata_checks = _github_metadata_checks(
        task_payload,
        pr_number=pr_number,
        expected_base=expected_base,
        expected_head_branch=expected_head_branch,
    )
    blockers.extend(metadata_blockers)
    checks.extend(metadata_checks)

    expected_pr = _positive_pr(_contract_value(contract, "pull_request", "pr", "expected_pr_number"))
    if not expected_pr:
        blockers.append("post_merge_expected.pull_request must be a positive PR number")
        checks.append(_check("post_merge_contract_pr", "blocked", "missing"))
    elif pr_number and expected_pr != pr_number:
        blockers.append(f"post_merge_expected.pull_request mismatch: expected {pr_number}, got {expected_pr}")
        checks.append(_check("post_merge_contract_pr", "blocked", expected_pr))
    else:
        checks.append(_check("post_merge_contract_pr", "passed", expected_pr))

    base = _clean(_contract_value(contract, "base_branch", "base", "expected_base"))
    if base != expected_base:
        blockers.append(f"post_merge_expected.base_branch mismatch: expected {expected_base}, got {base or 'missing'}")
        checks.append(_check("post_merge_contract_base", "blocked", base or "missing"))
    else:
        checks.append(_check("post_merge_contract_base", "passed", base))

    head_branch = _clean(_contract_value(contract, "head_branch", "head_ref", "expected_head_branch"))
    if expected_head_branch and head_branch != expected_head_branch:
        blockers.append(
            f"post_merge_expected.head_branch mismatch: expected {expected_head_branch}, got {head_branch or 'missing'}"
        )
        checks.append(_check("post_merge_contract_head_branch", "blocked", head_branch or "missing"))
    elif head_branch:
        checks.append(_check("post_merge_contract_head_branch", "passed", head_branch))

    head_sha = _clean(_contract_value(contract, "head_sha", "expected_head_sha")).lower()
    if head_sha in HEAD_SHA_SENTINELS:
        checks.append(_check("post_merge_contract_head_sha", "passed", "merge-plan-exact-head"))
    elif not SHA_RE.fullmatch(head_sha):
        blockers.append("post_merge_expected.head_sha must be a 40-character SHA or merge-plan-exact-head")
        checks.append(_check("post_merge_contract_head_sha", "blocked", head_sha or "missing"))
    elif expected_head_sha and head_sha != expected_head_sha:
        blockers.append(f"post_merge_expected.head_sha mismatch: expected {expected_head_sha}, got {head_sha}")
        checks.append(_check("post_merge_contract_head_sha", "blocked", head_sha))
    else:
        checks.append(_check("post_merge_contract_head_sha", "passed", head_sha))

    actor = _clean(_contract_value(contract, "merge_actor", "actor"))
    if actor != merge_actor:
        blockers.append(f"post_merge_expected.merge_actor mismatch: expected {merge_actor}, got {actor or 'missing'}")
        checks.append(_check("post_merge_contract_merge_actor", "blocked", actor or "missing"))
    else:
        checks.append(_check("post_merge_contract_merge_actor", "passed", actor))

    delete_value, raw_delete = _bool_value(
        _contract_value(contract, "delete_branch_after_merge", "delete_branch", "delete_branch_policy")
    )
    if delete_value is None:
        blockers.append("post_merge_expected.delete_branch_after_merge must be true or false")
        checks.append(_check("post_merge_contract_delete_branch", "blocked", raw_delete or "missing"))
    elif delete_value != delete_branch_after_merge:
        blockers.append(
            "post_merge_expected.delete_branch_after_merge mismatch: "
            f"expected {str(delete_branch_after_merge).lower()}, got {str(delete_value).lower()}"
        )
        checks.append(_check("post_merge_contract_delete_branch", "blocked", str(delete_value).lower()))
    else:
        checks.append(_check("post_merge_contract_delete_branch", "passed", str(delete_value).lower()))

    facts["post_merge_contract"] = "blocked" if blockers else "ready"
    return {
        "status": "blocked" if blockers else "ready",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task_id,
        "contract": dict(contract),
    }


def _payload_branch(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    return value if isinstance(value, dict) else {}


def _merged_by_login(payload: dict[str, Any]) -> str:
    merged_by = payload.get("merged_by")
    if isinstance(merged_by, dict):
        return _safe_text(merged_by.get("login"))
    return ""


def _branch_deleted(payload: dict[str, Any], merge_result: dict[str, Any]) -> bool | None:
    for source in (merge_result, payload):
        for key in ("deleted_branch", "branch_deleted", "head_branch_deleted"):
            value = source.get(key)
            if isinstance(value, bool):
                return value
    exists = payload.get("remote_branch_exists")
    if isinstance(exists, bool):
        return not exists
    return None


def collect_post_merge_readback(
    args: Namespace,
    *,
    pr_number: str,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str,
    expected_actor_login: str,
    expected_delete_branch_after_merge: bool,
    merge_result: dict[str, Any],
) -> dict[str, Any]:
    """Read broker PR state after merge and verify the authoritative result."""

    facts: dict[str, str] = {"post_merge_readback": "requested"}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    payload, error = github_pr_state._run_broker(args, pr_number)
    if error:
        blockers.append(error)
        checks.append(_check("post_merge_readback", "blocked", error))
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "state": {},
            "evidence": {},
        }
    payload = payload or {}
    base = _payload_branch(payload, "base")
    head = _payload_branch(payload, "head")
    number = _safe_text(payload.get("number"))
    base_ref = _safe_text(base.get("ref"))
    head_ref = _safe_text(head.get("ref"))
    head_sha = _safe_text(head.get("sha")).lower()
    merge_commit = _safe_text(payload.get("merge_commit_sha") or merge_result.get("sha")).lower()
    merged_by = _merged_by_login(payload) or _safe_text(merge_result.get("merged_by", {}).get("login") if isinstance(merge_result.get("merged_by"), dict) else "")
    branch_deleted = _branch_deleted(payload, merge_result)

    facts.update(
        {
            "post_merge_readback": "read",
            "post_merge_pr_number": number or "unknown",
            "post_merge_state": _safe_text(payload.get("state")) or "unknown",
            "post_merge_merged": str(payload.get("merged")).lower(),
            "post_merge_merge_commit": merge_commit or "unknown",
            "post_merge_merged_by": merged_by or "unknown",
            "post_merge_branch_deleted": "unknown" if branch_deleted is None else str(branch_deleted).lower(),
        }
    )

    if number != pr_number:
        blockers.append(f"post-merge PR number mismatch: expected {pr_number}, got {number or 'unknown'}")
        checks.append(_check("post_merge_pr_number", "blocked", number or "unknown"))
    else:
        checks.append(_check("post_merge_pr_number", "passed", f"PR #{number}"))

    if payload.get("state") != "closed" or payload.get("merged") is not True:
        blockers.append(f"post-merge PR is not closed+merged: state={payload.get('state')} merged={payload.get('merged')}")
        checks.append(_check("post_merge_closed_merged", "blocked", f"state={payload.get('state')} merged={payload.get('merged')}"))
    else:
        checks.append(_check("post_merge_closed_merged", "passed", "closed and merged"))

    if base_ref != expected_base:
        blockers.append(f"post-merge base mismatch: expected {expected_base}, got {base_ref or 'unknown'}")
        checks.append(_check("post_merge_base", "blocked", base_ref or "unknown"))
    else:
        checks.append(_check("post_merge_base", "passed", base_ref))

    if head_ref != expected_head_branch:
        blockers.append(f"post-merge head branch mismatch: expected {expected_head_branch}, got {head_ref or 'unknown'}")
        checks.append(_check("post_merge_head_branch", "blocked", head_ref or "unknown"))
    else:
        checks.append(_check("post_merge_head_branch", "passed", head_ref))

    if head_sha != expected_head_sha:
        blockers.append(f"post-merge head SHA mismatch: expected {expected_head_sha}, got {head_sha or 'unknown'}")
        checks.append(_check("post_merge_head_sha", "blocked", head_sha or "unknown"))
    else:
        checks.append(_check("post_merge_head_sha", "passed", head_sha))

    if not SHA_RE.fullmatch(merge_commit):
        blockers.append("post-merge readback needs a full merge commit SHA")
        checks.append(_check("post_merge_commit", "blocked", merge_commit or "missing"))
    else:
        checks.append(_check("post_merge_commit", "passed", merge_commit))

    if merged_by != expected_actor_login:
        blockers.append(f"post-merge actor mismatch: expected {expected_actor_login}, got {merged_by or 'unknown'}")
        checks.append(_check("post_merge_actor", "blocked", merged_by or "unknown"))
    else:
        checks.append(_check("post_merge_actor", "passed", merged_by))

    if expected_delete_branch_after_merge and branch_deleted is not True:
        blockers.append("post-merge branch deletion was expected but not verified")
        checks.append(_check("post_merge_branch_deleted", "blocked", facts["post_merge_branch_deleted"]))
    elif branch_deleted is True and not expected_delete_branch_after_merge:
        blockers.append("post-merge branch deletion occurred but contract expected the branch to remain")
        checks.append(_check("post_merge_branch_deleted", "blocked", "true"))
    else:
        checks.append(_check("post_merge_branch_deleted", "passed", facts["post_merge_branch_deleted"]))

    evidence = {
        "pull_request": pr_number,
        "base_branch": expected_base,
        "head_branch": expected_head_branch,
        "head_sha": expected_head_sha,
        "merge_commit": merge_commit,
        "merged_by": merged_by,
        "branch_deleted": branch_deleted,
    }
    return {
        "status": "blocked" if blockers else "verified",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "state": payload,
        "evidence": evidence,
    }


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _round_trip_yaml() -> YAML:
    def represent_none(representer: Any, data: object) -> Any:
        return representer.represent_scalar("tag:yaml.org,2002:null", "null")

    yaml_rt = YAML()
    yaml_rt.preserve_quotes = True
    yaml_rt.width = 4096
    yaml_rt.indent(mapping=2, sequence=4, offset=2)
    yaml_rt.representer.add_representer(type(None), represent_none)
    return yaml_rt


def _load_round_trip_mapping(path: Path) -> CommentedMap:
    yaml_rt = _round_trip_yaml()
    payload = yaml_rt.load(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, CommentedMap) else CommentedMap()


def _write_round_trip_mapping(path: Path, payload: CommentedMap) -> None:
    stream = io.StringIO()
    _round_trip_yaml().dump(payload, stream)
    path.write_text(stream.getvalue(), encoding="utf-8")


def _ensure_mapping(parent: CommentedMap, key: str) -> CommentedMap:
    value = parent.get(key)
    if isinstance(value, CommentedMap):
        return value
    mapping = CommentedMap()
    parent[key] = mapping
    return mapping


def _ensure_sequence(parent: CommentedMap, key: str) -> CommentedSeq:
    value = parent.get(key)
    if isinstance(value, CommentedSeq):
        return value
    sequence = CommentedSeq()
    parent[key] = sequence
    return sequence


def _append_once(sequence: CommentedSeq, value: str) -> None:
    if value not in [str(item) for item in sequence]:
        sequence.append(value)


def _coauthor_trailer(repo: Path) -> str:
    manifest = repo / ".speculoos" / "manifest.yaml"
    if manifest.exists():
        match = COAUTHOR_RE.search(manifest.read_text(encoding="utf-8"))
        if match:
            name = match.group("name").strip().strip("'\"")
            email = match.group("email").strip().strip("'\"")
            if name and email:
                return f"Co-authored-by: {name} <{email}>"
    return "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>"


def _changed_files(repo: Path) -> list[str]:
    result = _git(repo, "status", "--porcelain")
    files: list[str] = []
    for line in result.stdout.splitlines():
        path = line[3:] if len(line) > 3 else ""
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path:
            files.append(path)
    return sorted(files)


def apply_post_merge_metadata_commit(
    *,
    repo: Path,
    task: object,
    expected_base: str,
    merge_commit: str,
    readback: dict[str, Any],
    commit_message: str | None = None,
) -> dict[str, Any]:
    """Create a strict local .speculoos-only metadata commit on the base branch."""

    facts: dict[str, str] = {"post_merge_metadata_commit": "not-performed"}
    blockers: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, str]] = []
    merge_commit = _safe_text(merge_commit).lower()
    evidence = readback.get("evidence") if isinstance(readback.get("evidence"), dict) else {}
    task_id = _clean(task) or _discover_task_id(repo, None, _safe_text(evidence.get("head_branch")))[0]

    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    head = _git(repo, "rev-parse", "HEAD").stdout.strip().lower()
    dirty_before = _changed_files(repo)
    facts.update(
        {
            "post_merge_metadata_task": task_id or "missing",
            "post_merge_metadata_branch": branch or "unknown",
            "post_merge_metadata_head": head or "unknown",
            "post_merge_metadata_expected_head": merge_commit or "missing",
        }
    )

    if branch != expected_base:
        blockers.append(f"post-merge metadata commit must run on {expected_base}, got {branch or 'unknown'}")
        checks.append(_check("post_merge_metadata_branch", "blocked", branch or "unknown"))
    else:
        checks.append(_check("post_merge_metadata_branch", "passed", branch))
    if head != merge_commit:
        blockers.append("post-merge metadata commit requires local HEAD to equal the merge commit")
        checks.append(_check("post_merge_metadata_head", "blocked", head or "unknown"))
    else:
        checks.append(_check("post_merge_metadata_head", "passed", head))
    if dirty_before:
        blockers.append("post-merge metadata commit requires a clean worktree before metadata writes")
        checks.append(_check("post_merge_metadata_clean_before", "blocked", ", ".join(dirty_before)[:300]))
    else:
        checks.append(_check("post_merge_metadata_clean_before", "passed", "clean"))
    if not task_id or not _task_id_is_safe(task_id):
        blockers.append("post-merge metadata commit needs a safe task id")
        checks.append(_check("post_merge_metadata_task", "blocked", task_id or "missing"))

    task_path = repo / ".speculoos" / "tasks" / f"{task_id}.yaml" if task_id else repo / ".speculoos" / "tasks" / "missing.yaml"
    if task_id and not task_path.exists():
        blockers.append(f"missing task metadata: .speculoos/tasks/{task_id}.yaml")
        checks.append(_check("post_merge_metadata_task_file", "blocked", str(task_path.relative_to(repo))))
    elif task_id:
        checks.append(_check("post_merge_metadata_task_file", "passed", str(task_path.relative_to(repo))))

    if readback.get("status") != "verified":
        blockers.append("post-merge metadata commit requires verified post-merge readback")
        checks.append(_check("post_merge_metadata_readback", "blocked", str(readback.get("status") or "missing")))
    else:
        checks.append(_check("post_merge_metadata_readback", "passed", "verified"))

    if blockers:
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "commit": {},
        }

    payload = _load_round_trip_mapping(task_path)
    payload["status"] = "merged"
    github = _ensure_mapping(payload, "github")
    github["pull_request"] = int(evidence["pull_request"]) if _positive_pr(evidence.get("pull_request")) else evidence.get("pull_request")
    github["merge_commit"] = merge_commit
    github["head_sha"] = evidence.get("head_sha")
    github["branch_deleted"] = evidence.get("branch_deleted")
    readback_block = _ensure_mapping(payload, "post_merge_readback")
    readback_block["status"] = "verified"
    readback_block["merge_commit"] = merge_commit
    readback_block["merged_by"] = evidence.get("merged_by")
    readback_block["branch_deleted"] = evidence.get("branch_deleted")
    evidence_list = _ensure_sequence(payload, "evidence")
    _append_once(evidence_list, f"post-merge readback verified PR #{evidence.get('pull_request')} at merge commit {merge_commit}")
    if evidence.get("branch_deleted") is True:
        _append_once(evidence_list, f"post-merge readback verified remote branch {evidence.get('head_branch')} deleted")
    _write_round_trip_mapping(task_path, payload)

    changed = _changed_files(repo)
    outside = [path for path in changed if not path.startswith(".speculoos/")]
    if outside:
        blockers.append("post-merge metadata commit may only touch .speculoos paths")
        checks.append(_check("post_merge_metadata_scope", "blocked", ", ".join(outside)[:300]))
    else:
        checks.append(_check("post_merge_metadata_scope", "passed", ", ".join(changed) or "no changes"))
    if blockers:
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "commit": {},
        }
    if not changed:
        facts["post_merge_metadata_commit"] = "no-op"
        checks.append(_check("post_merge_metadata_commit", "passed", "no metadata changes"))
        return {
            "status": "no-op",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "commit": {},
        }

    _git(repo, "add", "--", ".speculoos")
    staged = _git(repo, "diff", "--cached", "--name-only").stdout.splitlines()
    outside_staged = [path for path in staged if not path.startswith(".speculoos/")]
    if outside_staged:
        blockers.append("post-merge metadata commit staged non-.speculoos paths")
        checks.append(_check("post_merge_metadata_staged_scope", "blocked", ", ".join(outside_staged)[:300]))
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "commit": {},
        }
    message = commit_message or f"chore: record PR #{evidence.get('pull_request')} post-merge metadata"
    full_message = f"{message}\n\n{_coauthor_trailer(repo)}"
    result = _git(repo, "commit", "-m", full_message)
    if result.returncode != 0:
        blockers.append(f"post-merge metadata commit failed: {(result.stderr or result.stdout).strip()[:300]}")
        checks.append(_check("post_merge_metadata_commit", "blocked", "git commit failed"))
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "commit": {},
        }
    commit_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    facts["post_merge_metadata_commit"] = "committed"
    facts["post_merge_metadata_commit_sha"] = commit_sha
    checks.append(_check("post_merge_metadata_commit", "passed", commit_sha))
    return {
        "status": "committed",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "commit": {"sha": commit_sha, "message": message, "changed_files": staged},
    }
