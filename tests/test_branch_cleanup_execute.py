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

from speculoos.branch_cleanup_execute import branch_cleanup_execute_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class BranchCleanupExecuteTests(unittest.TestCase):
    def make_repo(
        self,
        *,
        enabled: bool = True,
        delete_branch_after_merge: bool = True,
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
                            "name": "cleanup_dogfood",
                            "base_refs": ["dev"],
                            "head_patterns": ["speculoos/pr-*"],
                            "review_actor": "mergeguez_review",
                            "merge_actor": "mergeguez_dev_merge",
                            "auto_merge": {
                                "enabled": enabled,
                                "delete_branch_after_merge": delete_branch_after_merge,
                            },
                        }
                    ],
                    "profiles": {
                        "user_api": {"roles": ["merge_actor"]},
                        "mergeguez_review": {"roles": ["review_actor"], "bot_login": "mergeguez[bot]"},
                        "mergeguez_dev_merge": {"roles": ["merge_actor"], "bot_login": "mergeguez[bot]"},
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
            "pr": "162",
            "expected_base": "dev",
            "expected_head_branch": "speculoos/pr-162-branch-cleanup-execution-local",
            "expected_head_sha": "a" * 40,
            "actor": "mergeguez_dev_merge",
            "self_review_artifact": [],
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": True,
            "evidence_file": None,
            "confirm_branch_cleanup": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def broker_payload(self, *, state: str = "closed", merged: bool = True) -> dict[str, object]:
        head_sha = "a" * 40
        return {
            "repo": "fr-meyer/speculoos",
            "number": 162,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/162",
            "author": {"login": "fr-meyer", "type": "User"},
            "state": state,
            "merged": merged,
            "merged_at": "2026-07-09T12:00:00Z" if merged else None,
            "merge_commit_sha": "c" * 40 if merged else None,
            "merged_by": {"login": "mergeguez[bot]"} if merged else None,
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-162-branch-cleanup-execution-local",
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

    def cleanup_payload(self, *, deleted: bool = True, remote_exists: bool = True) -> dict[str, object]:
        return {
            "repo": "fr-meyer/speculoos",
            "number": 162,
            "branch": "speculoos/pr-162-branch-cleanup-execution-local",
            "expected_sha": "a" * 40,
            "remote_sha": "a" * 40 if remote_exists else None,
            "remote_branch_exists": remote_exists,
            "dry_run": False,
            "deleted": deleted,
        }

    def run_branch_cleanup_execute(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = branch_cleanup_execute_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_ready_dry_run_does_not_delete(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.branch_cleanup_execute._run_branch_cleanup") as cleanup:
                exit_code, report = self.run_branch_cleanup_execute(self.args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        cleanup.assert_not_called()
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["branch_cleanup"]["eligible"])
        self.assertEqual(report["facts"]["branch_cleanup_execution"], "not-performed")

    def test_confirm_deletes_branch_and_records_evidence(self) -> None:
        repo = self.make_repo()
        evidence_file = repo / "tmp/cleanup-evidence/pr-162.json"
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch(
                "speculoos.branch_cleanup_execute._run_branch_cleanup",
                return_value=(self.cleanup_payload(), None),
            ) as cleanup:
                exit_code, report = self.run_branch_cleanup_execute(
                    self.args(repo, confirm_branch_cleanup=True, evidence_file=str(evidence_file))
                )
        self.assertEqual(exit_code, 0)
        cleanup.assert_called_once()
        self.assertEqual(report["status"], "deleted")
        self.assertTrue(report["branch_cleanup_result"]["deleted"])
        self.assertTrue(evidence_file.exists())

    def test_confirm_accepts_already_absent_branch(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch(
                "speculoos.branch_cleanup_execute._run_branch_cleanup",
                return_value=(self.cleanup_payload(deleted=False, remote_exists=False), None),
            ):
                exit_code, report = self.run_branch_cleanup_execute(
                    self.args(self.make_repo(), confirm_branch_cleanup=True)
                )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "cleaned")
        self.assertFalse(report["branch_cleanup_result"]["remote_branch_exists"])

    def test_blocks_disabled_policy(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.branch_cleanup_execute._run_branch_cleanup") as cleanup:
                exit_code, report = self.run_branch_cleanup_execute(
                    self.args(self.make_repo(delete_branch_after_merge=False))
                )
        self.assertEqual(exit_code, 1)
        cleanup.assert_not_called()
        self.assertIn("delete_branch_after_merge=true", " ".join(report["blockers"]))

    def test_blocks_unmerged_pr(self) -> None:
        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(state="open", merged=False), None),
        ):
            with patch("speculoos.branch_cleanup_execute._run_branch_cleanup") as cleanup:
                exit_code, report = self.run_branch_cleanup_execute(
                    self.args(self.make_repo(), confirm_branch_cleanup=True)
                )
        self.assertEqual(exit_code, 1)
        cleanup.assert_not_called()
        self.assertIn("eligible branch_cleanup report", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
