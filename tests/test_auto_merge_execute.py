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

from speculoos.auto_merge_execute import auto_merge_execute_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class AutoMergeExecuteTests(unittest.TestCase):
    def make_repo(
        self,
        *,
        enabled: bool = True,
        delete_branch: bool = False,
        merge_actor: str = "mergeguez_dev_merge",
        mergeguez_bot_login: str | None = "mergeguez[bot]",
    ) -> Path:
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
                    "branch_policies": [
                        {
                            "name": "feature_to_dev",
                            "base_refs": ["dev"],
                            "head_patterns": ["speculoos/pr-*"],
                            "review_actor": "mergeguez_review",
                            "merge_actor": merge_actor,
                            "auto_merge": {"enabled": enabled, "delete_branch": delete_branch},
                        }
                    ],
                    "profiles": {
                        "user_api": {"roles": ["merge_actor"]},
                        "mergeguez_review": {"roles": ["review_actor"], "bot_login": "mergeguez[bot]"},
                        "mergeguez_dev_merge": {
                            "roles": ["merge_actor"],
                            **({"bot_login": mergeguez_bot_login} if mergeguez_bot_login else {}),
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        (repo / ".speculoos/review-evidence.json").write_text(
            json.dumps(
                {
                    "requirements": {
                        "required_sources": ["local_validation", "github_checks"],
                        "optional_sources": ["mergeguez_review"],
                        "reviewers": {"mergeguez_review": {"policy": "optional"}},
                        "reviewer_groups": {
                            "required_pr_review": {
                                "policy": "required",
                                "primary": ["mergeguez_review"],
                                "fallback_any_of": [],
                            }
                        },
                    },
                    "sources": {
                        "local_validation": {"kind": "local_validation", "status": "passed"},
                        "github_checks": {"kind": "github_checks", "status": "pending-live-read"},
                        "mergeguez_review": {"kind": "mergeguez_review", "status": "pending-live-read"},
                    },
                }
            ),
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "pr": "158",
            "expected_base": "dev",
            "expected_head_branch": "speculoos/pr-158-auto-merge-execution-local",
            "expected_head_sha": "a" * 40,
            "actor": "mergeguez_dev_merge",
            "expected_actor_login": None,
            "merge_method": "merge",
            "self_review_artifact": [],
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": True,
            "evidence_file": None,
            "confirm_auto_merge": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def broker_payload(self) -> dict[str, object]:
        head_sha = "a" * 40
        return {
            "repo": "fr-meyer/speculoos",
            "number": 158,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/158",
            "author": {"login": "fr-meyer", "type": "User"},
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-158-auto-merge-execution-local",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": [], "errors": []},
            "reviewers": {
                "mergeguez_review": {
                    "status": "approved",
                    "summary": "Mergeguez approved.",
                    "reviewed_head_sha": head_sha,
                    "blocking_findings_count": "0",
                }
            },
            "reviews": {
                "pull_request_reviews": [
                    {"state": "APPROVED", "user_login": "mergeguez[bot]", "commit_id": head_sha}
                ]
            },
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }

    def run_auto_merge_execute(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = auto_merge_execute_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_ready_dry_run_does_not_merge(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge") as merge:
                exit_code, report = self.run_auto_merge_execute(self.args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        merge.assert_not_called()
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["auto_merge"]["eligible"])
        self.assertEqual(report["facts"]["auto_merge_execution"], "not-performed")

    def test_confirm_blocks_commit_missing_required_coauthor(self) -> None:
        repo = self.make_repo()
        git(repo, "checkout", "-b", "speculoos/pr-158-auto-merge-execution-local")
        (repo / ".speculoos/manifest.yaml").write_text(
            "human_author:\n  email: 26621962+fr-meyer@users.noreply.github.com\n"
            "co_authored_by:\n  email: 285669409+mergeguez[bot]@users.noreply.github.com\n",
            encoding="utf-8",
        )
        (repo / "change.txt").write_text("change\n", encoding="utf-8")
        git(repo, "add", ".speculoos/manifest.yaml", "change.txt")
        git(repo, "commit", "-m", "feature without broker co-author")

        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge") as merge:
                exit_code, report = self.run_auto_merge_execute(
                    self.args(repo, confirm_auto_merge=True)
                )

        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("commit identity history check failed", " ".join(report["blockers"]))

    def test_confirm_executes_app_merge_and_records_evidence(self) -> None:
        repo = self.make_repo()
        evidence_file = repo / "tmp/merge-evidence/pr-158.json"
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 158,
            "merged": True,
            "merge_method": "merge",
            "sha": "c" * 40,
            "base": "dev",
            "head_ref": "speculoos/pr-158-auto-merge-execution-local",
            "head_sha": "a" * 40,
            "expected_actor_login": "mergeguez[bot]",
            "merged_by": {"login": "mergeguez[bot]"},
            "actor_verification": "passed",
            "token_material": "secret",
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge", return_value=(merge_payload, None)) as merge:
                exit_code, report = self.run_auto_merge_execute(
                    self.args(repo, confirm_auto_merge=True, evidence_file=str(evidence_file))
                )
        self.assertEqual(exit_code, 0)
        merge.assert_called_once()
        self.assertEqual(report["status"], "merged")
        self.assertEqual(report["merge_result"]["merged_by"]["login"], "mergeguez[bot]")
        self.assertEqual(report["merge_result"]["token_material"], "not_reported")
        self.assertTrue(evidence_file.exists())

    def test_blocks_disabled_policy(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_auto_merge_execute(self.args(self.make_repo(enabled=False)))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("auto_merge.enabled=true", " ".join(report["blockers"]))

    def test_branch_deletion_policy_does_not_block_merge(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge") as merge:
                exit_code, report = self.run_auto_merge_execute(self.args(self.make_repo(delete_branch=True)))
        self.assertEqual(exit_code, 0)
        merge.assert_not_called()
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["auto_merge"]["eligible"])
        self.assertEqual(report["auto_merge"]["delete_branch"], True)
        self.assertEqual(report["facts"]["auto_merge_execution"], "not-performed")
        checks = {item["name"]: item for item in report["checks"]}
        self.assertEqual(checks["auto_merge_branch_deletion"]["status"], "passed")
        self.assertIn("deferred", checks["auto_merge_branch_deletion"]["detail"])

    def test_confirm_merges_when_branch_cleanup_is_opted_in(self) -> None:
        repo = self.make_repo(delete_branch=True)
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 158,
            "merged": True,
            "merge_method": "merge",
            "sha": "c" * 40,
            "base": "dev",
            "head_ref": "speculoos/pr-158-auto-merge-execution-local",
            "head_sha": "a" * 40,
            "expected_actor_login": "mergeguez[bot]",
            "merged_by": {"login": "mergeguez[bot]"},
            "actor_verification": "passed",
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge", return_value=(merge_payload, None)) as merge:
                exit_code, report = self.run_auto_merge_execute(self.args(repo, confirm_auto_merge=True))
        self.assertEqual(exit_code, 0)
        merge.assert_called_once()
        self.assertEqual(report["status"], "merged")
        self.assertEqual(report["facts"]["auto_merge_execution"], "performed")
        self.assertTrue(report["auto_merge"]["delete_branch_after_merge"])

    def test_blocks_user_lane_actor_even_when_confirmed(self) -> None:
        repo = self.make_repo(merge_actor="user_api")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge") as merge:
                exit_code, report = self.run_auto_merge_execute(
                    self.args(repo, actor="user_api", confirm_auto_merge=True)
                )
        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertIn("only mergeguez_dev_merge", " ".join(report["blockers"]))

    def test_blocks_when_expected_actor_login_is_missing(self) -> None:
        repo = self.make_repo(mergeguez_bot_login=None)
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.auto_merge_execute._run_app_merge") as merge:
                exit_code, report = self.run_auto_merge_execute(
                    self.args(repo, confirm_auto_merge=True)
                )
        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertIn("--expected-actor-login", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
