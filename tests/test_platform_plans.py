from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from speculoos.platform_plans import le_commis_command, ruleset_command, tourniquet_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class PlatformPlanTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-224-platform-product-planners",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_command(self, command: Any, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = command(args)
        return exit_code, json.loads(stdout.getvalue())

    def tourniquet_args(self, repo: Path, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "tourniquet_command": "plan",
            "repo_alias": "speculoos",
            "event": "issue_comment",
            "trigger_mode": "maintainer-comment",
            "actor_role": "maintainer",
            "installation_id": "inst-42",
            "repository_id": "repo-99",
            "trigger_id": "comment-123",
            "pr": "224",
            "head_sha": "a" * 40,
            "budget_profile": "private-low",
            "max_files": "80",
            "max_patch_bytes": "200000",
            "max_prompt_tokens": "120000",
            "max_completion_tokens": "12000",
            "public_repo": False,
            "fork": False,
            "allow_forks": False,
            "maintainer_opt_in": False,
            "global_kill_switch": False,
        }
        values.update(overrides)
        return self.args(repo, **values)

    def test_tourniquet_plan_emits_idempotent_queue_and_budget_schema(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(tourniquet_command, self.tourniquet_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["writes"])
        self.assertEqual(
            report["job_schema"]["idempotency_key"],
            f"inst-42/repo-99/224/{'a' * 40}/comment-123",
        )
        self.assertTrue(report["job_schema"]["duplicate_run_policy"]["one_active_job_per_pr_head"])
        self.assertEqual(report["job_schema"]["budget"]["ledger_counters"], ["installation", "repository", "actor", "job"])
        self.assertEqual(report["job_schema"]["policy"]["decision"], "queue_review")

    def test_tourniquet_plan_blocks_public_outside_contributor_without_opt_in(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            tourniquet_command,
            self.tourniquet_args(repo, public_repo=True, actor_role="outside-contributor"),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("public outside-contributor", " ".join(report["blockers"]))
        self.assertEqual(report["job_schema"]["policy"]["decision"], "blocked")

    def test_le_commis_plan_is_approval_gated_and_no_write(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            le_commis_command,
            self.args(
                repo,
                le_commis_command="plan",
                app_name="Le Commis",
                owner="fr-meyer",
                github_repo="fr-meyer/speculoos",
                dogfood_repo="fr-meyer/speculoos",
                install_scope="selected-repos",
                permission=[],
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["write_boundary"]["secrets"])
        self.assertIn("GitHub App private key", " ".join(report["blockers"]))
        self.assertIn("le-commis pr-create", report["proposal"]["forced_bridge_commands"])
        self.assertIn("Mergeguez native review", " ".join(report["proposal"]["dogfood"]["required_evidence"]))

    def test_ruleset_plan_is_dry_run_proposal_only(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            ruleset_command,
            self.args(
                repo,
                ruleset_command="plan",
                branch="dev",
                required_check=["Mergeguez review"],
                require_conversation_resolution=True,
                require_pr_review=True,
                enforcement="active",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["admin"])
        self.assertTrue(report["proposal"]["approval_required_before_apply"])
        self.assertEqual(report["proposal"]["required_status_checks"], ["Mergeguez review"])
        self.assertIn("proposal only", " ".join(report["warnings"]))


if __name__ == "__main__":
    unittest.main()
