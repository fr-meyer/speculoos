from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.merge_plan import merge_plan_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class MergePlanTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / ".speculoos/actors.json").write_text(
            json.dumps(
                {
                    "defaults": {"merge_actor": "user_api"},
                    "profiles": {
                        "user_api": {
                            "roles": ["merge_actor"],
                            "credential_location": "private_host_config",
                        },
                    },
                    "branch_policies": [
                        {
                            "name": "feature_to_dev",
                            "base_refs": ["dev"],
                            "head_patterns": ["speculoos/pr-*"],
                            "auto_merge": {
                                "enabled": False,
                                "delete_branch_after_merge": False,
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.write_review_evidence(repo)
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def write_review_evidence(
        self,
        repo: Path,
        github_status: str = "passed",
        mergeguez_policy: str = "optional",
        mergeguez_status: str = "optional",
        reviewer_group: bool = False,
        include_self_managed: bool = False,
        self_managed_head_sha: str = "a" * 40,
    ) -> None:
        sources: dict[str, object] = {
            "local_validation": {
                "kind": "local_validation",
                "status": "passed",
                "summary": "unit tests passed",
            },
            "github_checks": {
                "kind": "github_checks",
                "status": github_status,
                "summary": "checks passed",
            },
            "mergeguez_review": {
                "kind": "mergeguez_review",
                "status": mergeguez_status,
                "summary": "Mergeguez review",
            },
        }
        requirements: dict[str, object] = {
            "required_sources": ["local_validation", "github_checks"],
            "optional_sources": [],
            "reviewers": {
                "mergeguez_review": {
                    "policy": mergeguez_policy,
                    "allow_skipped": False,
                }
            },
        }
        if include_self_managed:
            sources["self_managed"] = {
                "kind": "self_managed",
                "status": "approved",
                "summary": "Self-managed review",
                "reviewed_head_sha": self_managed_head_sha,
                "provider": "litellm",
                "model": "openkb-qwen",
            }
        if reviewer_group:
            requirements["optional_sources"] = ["mergeguez_review", "self_managed"]
            requirements["reviewers"] = {
                "mergeguez_review": {"policy": "optional", "allow_skipped": False},
                "self_managed": {"policy": "optional"},
            }
            requirements["reviewer_groups"] = {
                "required_pr_review": {
                    "policy": "required",
                    "primary": ["mergeguez_review"],
                    "fallback_any_of": ["self_managed"],
                }
            }
        (repo / ".speculoos/review-evidence.json").write_text(
            json.dumps(
                {
                    "requirements": requirements,
                    "sources": sources,
                }
            ),
            encoding="utf-8",
        )

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "pr": "17",
            "expected_head_sha": "a" * 40,
            "actor": "user_api",
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-017-merge-plan-dry-run",
            "merge_method": "merge",
            "task": None,
            "delete_branch": False,
            "live_check": False,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": False,
            "dry_run": True,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def write_post_merge_contract(
        self,
        repo: Path,
        *,
        task: str = "pr-017-merge-plan-dry-run",
        pr: str = "17",
        head_sha: str = "merge-plan-exact-head",
        merge_actor: str = "user_api",
        delete_branch_after_merge: bool = False,
        include_contract: bool = True,
    ) -> str:
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        contract = (
            f"""post_merge_expected:
  pull_request: {pr}
  base_branch: dev
  head_branch: speculoos/pr-017-merge-plan-dry-run
  head_sha: {head_sha}
  merge_actor: {merge_actor}
  delete_branch_after_merge: {str(delete_branch_after_merge).lower()}
"""
            if include_contract
            else ""
        )
        (repo / f".speculoos/tasks/{task}.yaml").write_text(
            f"""id: {task}
title: Merge plan dry run
status: implementation
branch: speculoos/pr-017-merge-plan-dry-run
base_branch: dev
github:
  pull_request: {pr}
{contract}""",
            encoding="utf-8",
        )
        return task

    def write_merged_closeout_residue(self, repo: Path, pr: str = "11") -> None:
        task = f"pr-{pr}-pr-010-closeout-metadata"
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / f".speculoos/tasks/{task}.yaml").write_text(
            f"""id: {task}
title: Close PR 010 metadata
status: implementation
branch: speculoos/{task}
base_branch: dev
github:
  pull_request: {pr}
  project_item: PVTI_closeout
  project_status: In Progress
""",
            encoding="utf-8",
        )
        git(repo, "add", ".speculoos/tasks")
        git(repo, "commit", "-m", "record stale closeout residue")
        git(repo, "commit", "--allow-empty", "-m", f"Merge pull request #{pr} from fr-meyer/speculoos/{task}")

    def run_merge_plan(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = merge_plan_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def broker_payload(
        self,
        head_sha: str = "a" * 40,
        mergeguez_status: str | None = None,
        include_mergeguez_reviewer: bool = False,
        include_mergeguez_check: bool = False,
        include_mergeguez_comment_review: bool = False,
        mergeguez_review_commit_sha: str | None = None,
    ) -> dict[str, object]:
        check_runs: list[dict[str, object]] = []
        if include_mergeguez_check:
            check_runs.append(
                {
                    "name": "Mergeguez review",
                    "status": "completed",
                    "conclusion": "success" if mergeguez_status in {None, "approved", "passed"} else mergeguez_status,
                    "html_url": "https://github.com/fr-meyer/speculoos/actions/runs/1",
                    "completed_at": "2026-06-23T11:00:00Z",
                }
            )
        payload: dict[str, object] = {
            "repo": "fr-meyer/speculoos",
            "number": 17,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/17",
            "author": {"login": "fr-meyer", "type": "User"},
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-017-merge-plan-dry-run",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": check_runs, "errors": []},
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }
        reviewers: dict[str, object] = {}
        if include_mergeguez_reviewer:
            reviewers["mergeguez_review"] = {
                "status": mergeguez_status or "approved",
                "summary": "Mergeguez completed with no findings.",
                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/17#mergeguez",
                "updated_at": "2026-06-23T11:00:00Z",
                "reviewed_head_sha": mergeguez_review_commit_sha or head_sha,
            }
        if reviewers:
            payload["reviewers"] = reviewers
        if include_mergeguez_comment_review:
            payload["reviews"] = {
                "pull_request_reviews": [
                    {
                        "state": "COMMENTED",
                        "body": "> ✅ No new issues found.",
                        "html_url": "https://github.com/fr-meyer/speculoos/pull/17#mergeguez",
                        "submitted_at": "2026-06-23T11:00:00Z",
                        "user_login": "mergeguez[bot]",
                        "commit_id": mergeguez_review_commit_sha or head_sha,
                    }
                ]
            }
        return payload

    def test_pullfrog_policy_blocks_legacy_and_self_review_even_after_manifest_deletion(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_status="approved", reviewer_group=True,
                                   include_self_managed=True)
        manifest = repo / ".speculoos/manifest.yaml"
        manifest.write_text(
            "review_policy:\n  pullfrog_review: {policy: primary}\n"
            "  required_pr_review: {primary: [pullfrog_review]}\n", encoding="utf-8",
        )
        git(repo, "add", ".speculoos/manifest.yaml")
        git(repo, "commit", "-m", "Pullfrog required")
        payload = self.broker_payload(include_mergeguez_reviewer=True, mergeguez_status="approved")
        for removed in (False, True):
            if removed:
                manifest.unlink()
            with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
                code, result = self.run_merge_plan(self.args(repo, live_check=True))
            self.assertEqual(code, 1)
            self.assertEqual(result["facts"]["review_evidence"], "blocked")
            self.assertIn("needs primary pullfrog_review", " ".join(result["blockers"]))
            self.assertFalse(result["auto_merge"]["eligible"])

    def test_plans_merge_without_writes(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "merge-plan")
        self.assertEqual(report["facts"]["merge_actor"], "user_api")
        self.assertEqual(report["facts"]["auth_setup"], "not-performed")
        self.assertEqual(report["facts"]["review_evidence"], "ready")
        self.assertIn("no credential lookup", " ".join(report["warnings"]))
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})
        self.assertEqual(report["facts"]["auto_merge_enabled"], "false")
        self.assertEqual(report["auto_merge"]["status"], "disabled")
        self.assertEqual(report["facts"]["branch_cleanup_enabled"], "false")
        self.assertEqual(report["branch_cleanup"]["status"], "disabled")
        self.assertIn("planned_actions", report)

    def test_blocks_commit_missing_required_coauthor(self) -> None:
        repo = self.make_repo()
        git(repo, "checkout", "-b", "speculoos/pr-017-merge-plan-dry-run")
        (repo / ".speculoos/manifest.yaml").write_text(
            "human_author:\n  email: 26621962+fr-meyer@users.noreply.github.com\n"
            "co_authored_by:\n  email: 285669409+mergeguez[bot]@users.noreply.github.com\n",
            encoding="utf-8",
        )
        (repo / "change.txt").write_text("change\n", encoding="utf-8")
        git(repo, "add", ".speculoos/manifest.yaml", "change.txt")
        git(repo, "commit", "-m", "feature without broker co-author")

        exit_code, report = self.run_merge_plan(self.args(repo))

        self.assertEqual(exit_code, 1)
        checks = {item["name"]: item for item in report["checks"]}
        self.assertEqual(checks["commit_identity_history"]["status"], "failed")
        self.assertIn("commit identity history check failed", " ".join(report["blockers"]))

    def test_stable_branch_merge_blocks_merged_ordinary_closeout_residue(self) -> None:
        repo = self.make_repo()
        self.write_merged_closeout_residue(repo)

        exit_code, report = self.run_merge_plan(self.args(repo, expected_base="main"))

        self.assertEqual(exit_code, 1)
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["metadata_closeout_residue"]["status"], "failed")
        self.assertTrue(any("mark them self_finalizing_closeout" in blocker for blocker in report["blockers"]))

    def test_post_merge_contract_accepts_original_pr_task_metadata(self) -> None:
        repo = self.make_repo()
        task = self.write_post_merge_contract(repo)

        exit_code, report = self.run_merge_plan(self.args(repo, task=task))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["post_merge_contract"], "ready")
        self.assertEqual(report["facts"]["post_merge_contract_task"], task)
        checks = {check["name"]: check for check in report["checks"]}
        self.assertEqual(checks["post_merge_contract_head_sha"]["status"], "passed")

    def test_delivery_policy_stop_after_review_blocks_auto_merge(self) -> None:
        repo = self.make_repo()
        task = self.write_post_merge_contract(repo, merge_actor="mergeguez_dev_merge")
        task_path = repo / f".speculoos/tasks/{task}.yaml"
        task_path.write_text(
            task_path.read_text(encoding="utf-8")
            + "delivery_policy:\n  mode: stop_after_review\n  reason: deliberate human checkpoint\n",
            encoding="utf-8",
        )
        actors_path = repo / ".speculoos/actors.json"
        data = json.loads(actors_path.read_text(encoding="utf-8"))
        data["profiles"]["mergeguez_dev_merge"] = {"roles": ["merge_actor"]}
        data["branch_policies"] = [
            {
                "name": "feature_to_dev",
                "base_refs": ["dev"],
                "head_patterns": ["speculoos/pr-*"],
                "merge_actor": "mergeguez_dev_merge",
                "auto_merge": {"enabled": True, "delete_branch_after_merge": False},
            }
        ]
        actors_path.write_text(json.dumps(data), encoding="utf-8")

        exit_code, report = self.run_merge_plan(
            self.args(repo, actor="mergeguez_dev_merge", task=task)
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["delivery_effective_boundary"], "exact_head_review")
        self.assertEqual(report["facts"]["auto_merge_eligible"], "false")
        self.assertIn("merge execution is not authorized", " ".join(report["blockers"]))

    def test_post_merge_contract_uses_canonical_task_identity_loader(self) -> None:
        repo = self.make_repo()
        task = self.write_post_merge_contract(repo)
        task_path = repo / f".speculoos/tasks/{task}.yaml"
        task_path.write_text(
            task_path.read_text(encoding="utf-8").replace(f"id: {task}", "id: pr-999-other"),
            encoding="utf-8",
        )

        exit_code, report = self.run_merge_plan(self.args(repo, task=task))

        self.assertEqual(exit_code, 1)
        self.assertIn("task metadata id mismatch", " ".join(report["blockers"]))
        checks = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(checks["post_merge_contract_task"], "blocked")
        self.assertEqual(checks["task_delivery_policy_metadata"], "blocked")

    def test_post_merge_contract_blocks_missing_block_when_task_is_supplied(self) -> None:
        repo = self.make_repo()
        task = self.write_post_merge_contract(repo, include_contract=False)

        exit_code, report = self.run_merge_plan(self.args(repo, task=task))

        self.assertEqual(exit_code, 1)
        self.assertIn("post_merge_expected mapping", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["post_merge_contract"], "blocked")

    def test_post_merge_contract_blocks_delete_branch_policy_mismatch(self) -> None:
        repo = self.make_repo()
        task = self.write_post_merge_contract(repo, delete_branch_after_merge=True)

        exit_code, report = self.run_merge_plan(self.args(repo, task=task))

        self.assertEqual(exit_code, 1)
        self.assertIn("delete_branch_after_merge mismatch", " ".join(report["blockers"]))

    def test_post_merge_contract_accepts_delete_branch_argument(self) -> None:
        repo = self.make_repo()
        task = self.write_post_merge_contract(repo, delete_branch_after_merge=True)

        exit_code, report = self.run_merge_plan(self.args(repo, task=task, delete_branch=True))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["post_merge_delete_branch_after_merge"], "true")

    def test_uses_default_merge_actor(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), actor=None))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["merge_actor"], "user_api")
        self.assertEqual(report["facts"]["merge_actor_source"], "defaults.merge_actor")

    def test_blocks_missing_expected_head_sha(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), expected_head_sha=None))
        self.assertEqual(exit_code, 1)
        self.assertIn("merge-plan needs --expected-head-sha", report["blockers"])

    def test_blocks_missing_pr_number(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), pr=None))
        self.assertEqual(exit_code, 1)
        self.assertIn("merge-plan needs --pr", report["blockers"])

    def test_blocks_missing_review_evidence_file(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/review-evidence.json").unlink()
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertIn("missing .speculoos/review-evidence.json", report["blockers"])

    def test_blocks_pending_required_review_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertIn("required review evidence source github_checks", " ".join(report["blockers"]))

    def test_blocks_pending_required_mergeguez_review_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertIn("required review evidence source mergeguez_review", " ".join(report["blockers"]))

    def test_required_mergeguez_review_needs_live_check_even_when_committed_approved(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="approved")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("required reviewer evidence needs --live-check: mergeguez_review", report["blockers"])
        self.assertEqual(report["facts"]["required_reviewers"], "mergeguez_review")

    def test_live_check_satisfies_pending_github_check_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pr_state"], "read")
        self.assertEqual(report["facts"]["live_pr_checks"], "ready")
        self.assertEqual(report["facts"]["live_pr_author_login"], "fr-meyer")
        self.assertEqual(report["facts"]["review_evidence"], "ready")
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "missing")

    def test_live_check_accepts_empty_github_check_surface(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read")
        payload = self.broker_payload()
        payload["checks"] = {
            "ready": False,
            "combined_status": {"state": "pending", "statuses": [], "total_count": 0},
            "check_runs": [],
            "errors": [],
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pr_checks"], "ready")
        self.assertEqual(report["facts"]["review_evidence"], "ready")

    def test_live_mergeguez_review_review_satisfies_required_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        payload = self.broker_payload(include_mergeguez_reviewer=True, mergeguez_status="approved")
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        self.assertEqual(report["facts"]["required_reviewers"], "mergeguez_review")
        mergeguez_sources = [source for source in report["review_evidence"] if source["name"] == "mergeguez_review"]
        self.assertEqual(mergeguez_sources[0]["status"], "approved")

    def test_live_mergeguez_review_check_run_can_satisfy_required_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        payload = self.broker_payload(include_mergeguez_check=True, mergeguez_status="approved")
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")

    def test_live_mergeguez_review_no_new_issues_comment_satisfies_required_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        payload = self.broker_payload(include_mergeguez_comment_review=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")

    def test_required_mergeguez_review_blocks_when_live_evidence_is_missing(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "missing")
        self.assertIn("required review evidence source mergeguez_review is missing", " ".join(report["blockers"]))

    def test_required_mergeguez_review_blocks_when_live_review_is_stale(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        payload = self.broker_payload(
            include_mergeguez_comment_review=True,
            mergeguez_review_commit_sha="b" * 40,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "stale")
        self.assertIn("required review evidence source mergeguez_review is stale", " ".join(report["blockers"]))

    def test_required_mergeguez_review_blocks_when_broker_summary_is_stale(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, mergeguez_policy="required", mergeguez_status="pending")
        payload = self.broker_payload(
            include_mergeguez_reviewer=True,
            mergeguez_status="approved",
            mergeguez_review_commit_sha="b" * 40,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "stale")
        self.assertIn("required review evidence source mergeguez_review is stale", " ".join(report["blockers"]))

    def test_live_check_blocks_head_sha_mismatch(self) -> None:
        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(head_sha="b" * 40), None),
        ):
            exit_code, report = self.run_merge_plan(self.args(self.make_repo(), live_check=True))
        self.assertEqual(exit_code, 1)
        self.assertIn("live PR head SHA mismatch", " ".join(report["blockers"]))

    def test_blocks_unsupported_merge_actor(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), actor="mergeguez_review"))
        self.assertEqual(exit_code, 1)
        self.assertIn("unknown merge actor profile", " ".join(report["blockers"]))

    def test_reports_matching_branch_policy_without_switching_actor(self) -> None:
        repo = self.make_repo()
        path = repo / ".speculoos/actors.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["branch_policies"] = [
            {
                "name": "feature_to_dev",
                "base_refs": ["dev"],
                "head_patterns": ["speculoos/pr-*"],
                "pr_actor": "franck_user_pr_author",
                "review_actor": "mergeguez_review",
                "merge_actor": "mergeguez_dev_merge",
            }
        ]
        data["profiles"]["mergeguez_dev_merge"] = {"roles": ["merge_actor"]}
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["branch_policy"], "feature_to_dev")
        self.assertEqual(report["facts"]["branch_policy_merge_actor"], "mergeguez_dev_merge")
        self.assertEqual(report["facts"]["merge_actor"], "user_api")

    def test_primary_reviewer_group_reports_self_managed_emergency_fallback(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True)
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["required_reviewer_groups"], "required_pr_review")
        self.assertEqual(report["facts"]["reviewer_group_required_pr_review"], "fallback")
        self.assertIn("needs primary mergeguez_review evidence", " ".join(report["blockers"]))

    def test_required_reviewer_group_can_use_live_mergeguez_review_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read", reviewer_group=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = [
            "mergeguez_review",
            "self_managed",
        ]
        data["sources"].pop("mergeguez_review", None)
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(include_mergeguez_reviewer=True), None),
        ):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        self.assertEqual(report["reviewer_groups"][0]["ready_sources"], ["mergeguez_review"])

    def test_primary_mergeguez_reviewer_group_blocks_on_emergency_fallback_for_merge(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"] = {
            "policy": "required",
            "primary": ["mergeguez_review"],
            "fallback_any_of": ["self_managed"],
            "summary": "Mergeguez is the primary reviewer.",
            "fallback_summary": "Self-managed review is an emergency fallback.",
        }
        data["sources"].pop("mergeguez_review", None)
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "missing",
            "summary": "No hosted review evidence found.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["reviewer_group_required_pr_review"], "fallback")
        self.assertEqual(report["facts"]["required_primary_reviewers"], "mergeguez_review")
        self.assertTrue(report["reviewer_groups"][0]["used_fallback"])
        self.assertIn("required reviewer evidence needs --live-check: mergeguez_review", report["blockers"])
        self.assertIn("needs primary mergeguez_review evidence before merge", " ".join(report["blockers"]))
        self.assertIn("reviewer group required_pr_review used emergency fallback: self_managed", report["warnings"])

    def test_primary_mergeguez_reviewer_group_blocks_fallback_even_with_live_check(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"] = {
            "policy": "required",
            "primary": ["mergeguez_review"],
            "fallback_any_of": ["self_managed"],
            "summary": "Mergeguez is the primary reviewer.",
            "fallback_summary": "Self-managed review is an emergency fallback.",
        }
        data["sources"].pop("mergeguez_review", None)
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "pending-live-read",
            "summary": "Mergeguez review pending.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["required_primary_reviewers"], "mergeguez_review")
        self.assertIn("needs primary mergeguez_review evidence before merge", " ".join(report["blockers"]))

    def test_required_reviewer_group_blocks_stale_self_managed_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True, self_managed_head_sha="b" * 40)
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("self_managed=stale", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
