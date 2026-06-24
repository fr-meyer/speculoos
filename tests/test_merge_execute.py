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

from speculoos.merge_execute import _sanitized_merge_result, merge_execute_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class MergeExecuteTests(unittest.TestCase):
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
                            "kind": "github_app_user_access_token",
                            "roles": ["merge_actor"],
                            "credential_location": "private_host_config",
                        }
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
                        "reviewers": {"pullfrog": {"policy": "required", "allow_skipped": False}},
                    },
                    "sources": {
                        "local_validation": {
                            "kind": "local_validation",
                            "status": "passed",
                            "summary": "unit tests passed",
                        },
                        "github_checks": {
                            "kind": "github_checks",
                            "status": "pending-live-read",
                            "summary": "checks need live read",
                        },
                        "pullfrog": {
                            "kind": "pullfrog",
                            "status": "pending-live-read",
                            "summary": "Pullfrog needs live read",
                        },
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
            "pr": "39",
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-039-user-api-live-merge-lane",
            "expected_head_sha": "a" * 40,
            "actor": "user_api",
            "expected_user_login": "fr-meyer",
            "merge_method": "merge",
            "approval": None,
            "release_pr": False,
            "delete_branch": False,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": True,
            "evidence_file": None,
            "dry_run": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def approval(self, sha: str = "a" * 40) -> str:
        return (
            "approve user_api merge PR #39 base dev "
            f"head speculoos/pr-039-user-api-live-merge-lane sha {sha} as fr-meyer"
        )

    def broker_payload(self, head_sha: str = "a" * 40) -> dict[str, object]:
        return {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/39",
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-039-user-api-live-merge-lane",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": [], "errors": []},
            "reviewers": {
                "pullfrog": {
                    "status": "approved",
                    "summary": "Pullfrog approved.",
                    "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/39#pullfrog",
                    "updated_at": "2026-06-24T01:00:00Z",
                }
            },
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }

    def run_merge_execute(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = merge_execute_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_blocks_without_exact_approval(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.merge_execute._run_user_merge") as merge:
                exit_code, report = self.run_merge_execute(self.args(self.make_repo()))
        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("explicit approval text", " ".join(report["blockers"]))
        self.assertIn("approve user_api merge PR #39", report["approval_prompt"])

    def test_executes_user_merge_and_records_sanitized_evidence(self) -> None:
        repo = self.make_repo()
        evidence_file = repo / "tmp/merge-evidence/pr-039.json"
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": "c" * 40,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)) as merge:
                exit_code, report = self.run_merge_execute(
                    self.args(repo, approval=self.approval(), evidence_file=str(evidence_file))
                )
        self.assertEqual(exit_code, 0)
        merge.assert_called_once()
        self.assertEqual(report["status"], "merged")
        self.assertEqual(report["merge_result"]["merged_by"]["login"], "fr-meyer")
        self.assertEqual(report["merge_result"]["token_material"], "not_reported")
        self.assertTrue(evidence_file.exists())
        evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
        self.assertEqual(evidence["status"], "merged")
        self.assertEqual(evidence["merge_result"]["merged_by"]["login"], "fr-meyer")

    def test_sanitized_merge_result_overwrites_token_material(self) -> None:
        result = _sanitized_merge_result(
            {
                "merged": True,
                "merged_by": {"login": "fr-meyer", "extra": "ignored"},
                "token_material": "unexpected broker value",
            }
        )
        self.assertEqual(result["token_material"], "not_reported")
        self.assertEqual(result["merged_by"], {"login": "fr-meyer"})


if __name__ == "__main__":
    unittest.main()
