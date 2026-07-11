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

from speculoos.workflow_plans import enchainements_command, manege_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class WorkflowPlanTests(unittest.TestCase):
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

    def test_enchainements_plan_emits_reusable_command_shape(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            enchainements_command,
            self.args(
                repo,
                enchainements_command="plan",
                workflow_id="review-and-fix",
                command_name="review-fix-loop",
                mode="review",
                step=["run loupe", "select epingles", "plan reprise"],
                argument=["pr=Pull request number", "head_sha=Exact reviewed head"],
                next_step=["request Mergeguez review after fixes"],
                output_artifact="loupe",
                boussole_profile="balanced",
                requires_human_approval=True,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["writes"])
        proposal = report["proposal"]
        self.assertEqual(proposal["command_name"], "review-fix-loop")
        self.assertIn(".speculoos/enchainements/review-and-fix/workflow.yaml", proposal["layout"]["workflow"])
        self.assertEqual(proposal["arguments"][0]["name"], "pr")
        self.assertTrue(proposal["safety_policy"]["requires_human_approval"])

    def test_enchainements_plan_blocks_missing_steps(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            enchainements_command,
            self.args(
                repo,
                enchainements_command="plan",
                workflow_id="empty",
                command_name="empty",
                mode="planning",
                step=[],
                argument=[],
                next_step=[],
                output_artifact="croquis",
                boussole_profile="balanced",
                requires_human_approval=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("at least one --step", " ".join(report["blockers"]))

    def test_manege_plan_emits_parallel_lane_shape(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="plan",
                lane=["docs:pr-224-docs", "cli:pr-224-cli:speculoos/pr-224-cli"],
                max_parallel="2",
                branch_prefix="speculoos/pr-224",
                conflict_policy="isolate-and-compare",
                worktree_root="../worktrees",
                budget_profile="balanced",
                allow_dirty_source=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["worktrees_created"])
        self.assertEqual(report["proposal"]["effective_parallelism"], 2)
        self.assertEqual(report["proposal"]["lanes"][0]["worktree_path"], "../worktrees/docs")
        self.assertIn("cross-lane overlap report", report["proposal"]["evidence_requirements"])

    def test_manege_plan_blocks_absolute_worktree_root_and_dirty_source(self) -> None:
        repo = self.make_repo()
        (repo / "README.md").write_text("# Dirty\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="plan",
                lane=["docs"],
                max_parallel="1",
                branch_prefix="speculoos/pr-224",
                conflict_policy="serialize",
                worktree_root="/tmp/speculoos-worktrees",
                budget_profile="balanced",
                allow_dirty_source=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("--worktree-root must stay relative", blockers)
        self.assertIn("dirty source worktree", blockers)


if __name__ == "__main__":
    unittest.main()
