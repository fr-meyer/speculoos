"""Prove which commits already belong to the published integration branch."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

from .actors import ACTORS_FILE, select_branch_policy
from .git_safety import GitContext, discover_git_context, run_git
from .github_pr_state import SHA_RE


def _git(context: GitContext, *args: str) -> str:
    return run_git(context, *args, check=True, capture_output=True, text=True).stdout.rstrip("\n")


def _verify_history(context: GitContext, base: str, base_sha: str, head: str) -> int:
    if _git(context, "symbolic-ref", "-q", "HEAD") != "refs/heads/dev" or _git(context, "status", "--porcelain"):
        raise ValueError("release promotion requires a clean dev checkout")
    if _git(context, "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("release promotion requires full history")
    for ref, expected in (
        ("HEAD", head),
        ("refs/remotes/origin/dev", head),
        (f"refs/remotes/origin/{base}", base_sha),
    ):
        if _git(context, "rev-parse", "--verify", ref) != expected:
            raise ValueError(f"{ref} does not match the live promotion")

    # A previous promotion may be a merge commit present only on main.
    # Its second parent must be the common ancestor and carry exactly its tree.
    common = _git(context, "merge-base", "--all", base_sha, head)
    if not SHA_RE.fullmatch(common) or common == head:
        raise ValueError("promotion needs a unique common ancestor and new integration history")
    if common != base_sha:
        parents = _git(context, "show", "-s", "--format=%P", base_sha).split()
        if (
            len(parents) != 2
            or parents[1] != common
            or _git(context, "rev-parse", f"{base_sha}^{{tree}}") != _git(context, "rev-parse", f"{common}^{{tree}}")
        ):
            raise ValueError("stable history diverged from the integration ancestry")
    count = int(_git(context, "rev-list", "--first-parent", "--count", f"{common}..{head}"))
    if count < 1:
        raise ValueError("promotion has no new integration history")
    return count


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _promotion_checks_ready(payload: object, head: str) -> bool:
    """A positive broker summary cannot override contradictory check details."""
    checks = _mapping(payload)
    if checks.get("ready") is not True or checks.get("errors") != []:
        return False
    runs = checks.get("check_runs", [])
    if not isinstance(runs, list) or any(
        not isinstance(run, dict)
        or run.get("head_sha") != head
        or run.get("status") != "completed"
        or run.get("conclusion") not in ("success", "skipped", "neutral")
        for run in runs
    ):
        return False
    if "combined_status" not in checks:
        return True
    combined = _mapping(checks["combined_status"])
    if combined.get("sha", head) != head:
        return False
    contexts = combined.get("statuses", [])
    if not isinstance(contexts, list) or any(
        not isinstance(context, dict) or context.get("state") != "success" for context in contexts
    ):
        return False
    count = combined.get("total_count", len(contexts))
    if type(count) is not int or count != len(contexts):
        return False
    # GitHub reports pending when no legacy contexts exist alongside check runs.
    if combined.get("state") == "pending":
        return count == 0 and ("statuses" in combined or "total_count" in combined)
    return combined.get("state") == "success"


def promotion_identity(
    repo: Path,
    args: Namespace,
    base: str,
    head: str | None,
    actor: str,
    policy: dict[str, Any] | None,
    live: dict[str, Any],
) -> tuple[list[dict[str, str]], list[str]]:
    """Classify historical commits only after proving there is no new branch work."""
    checks: list[dict[str, str]] = []

    def blocked(reason: str) -> tuple[list[dict[str, str]], list[str]]:
        checks.append({"name": "commit_identity_history", "status": "failed", "detail": reason})
        return checks, [f"release attribution blocked: {reason}"]

    policy = policy or {}
    auto = _mapping(policy.get("auto_merge"))
    if (
        base not in {"main", "master"}
        or args.expected_head_branch != "dev"
        or actor != "user_api"
        or policy.get("merge_actor") != actor
        or policy.get("head_refs") != ["dev"]
        or not isinstance(policy.get("base_refs"), list)
        or base not in policy["base_refs"]
        or auto.get("enabled") is not False
        or auto.get("delete_branch_after_merge") is not False
        or getattr(args, "delete_branch", False)
        or args.merge_method != "merge"
    ):
        return blocked("expected an explicit manual dev-to-stable policy with branch retention")

    state = live["state"]
    facts = live["facts"]
    base_sha = facts.get("live_pr_base_sha", "")
    if (
        live["status"] != "ok"
        or not args.repo_slug
        or not head
        or not SHA_RE.fullmatch(base_sha)
        or state.get("merged") is not False
        or state.get("draft") is not False
        or state.get("cross_repository") is not False
        or facts.get("live_pr_cross_repository") != "false"
        or facts.get("live_pr_head_branch") != "dev"
        or facts.get("live_pr_base_branch") != base
        or facts.get("live_pr_head_sha") != head
        or not _promotion_checks_ready(state.get("checks"), head)
    ):
        return blocked("need a successful same-repository live check with exact release refs and ready CI")

    context, error = discover_git_context(repo)
    if context is None:
        return blocked(error or "repository unavailable")
    try:
        count = _verify_history(context, base, base_sha, head)
        actors = _mapping(json.loads(_git(context, "show", f"{head}:{ACTORS_FILE}")))
        if select_branch_policy(actors, base_ref=base, head_ref="dev") != policy:
            return blocked("release actor policy must match the committed dev revision")
        manifest = _mapping(yaml.safe_load(_git(context, "show", f"{head}:.speculoos/manifest.yaml")))
        release = _mapping(manifest.get("release_policy"))
        if (
            release.get("integration_branch") != "dev"
            or release.get("stable_branch") != base
            or _mapping(manifest.get("repository")).get("fork") != args.repo_slug
        ):
            return blocked("committed release policy or repository does not match the promotion")
        identity = _mapping(manifest.get("commit_identity"))
        human = _mapping(identity.get("human_author")).get("email")
        coauthor = _mapping(identity.get("co_authored_by")).get("email")
        if (
            not all(isinstance(value, str) and value.strip() for value in (human, coauthor))
            or _git(context, "config", "user.email") != human
        ):
            checks.append({"name": "commit_identity_git_config", "status": "failed", "detail": "identity mismatch"})
            return blocked("git user.email or manifest commit identity is missing or inconsistent")
    except (OSError, subprocess.CalledProcessError, yaml.YAMLError, json.JSONDecodeError, UnicodeError):
        return blocked("cannot verify local promotion refs, history or manifest")
    except ValueError as exc:
        return blocked(str(exc))

    checks.append({"name": "commit_identity_git_config", "status": "passed", "detail": "matches manifest"})
    checks.append({
        "name": "commit_identity_history",
        "status": "passed",
        "detail": f"{count} first-parent commits already integrated at origin/dev {head}, no new branch commits",
    })
    return checks, []
