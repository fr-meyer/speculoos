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

from speculoos.embranchements import embranchements_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class EmbranchementsCommandTests(unittest.TestCase):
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

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "embranchements_command": "plan",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-176-embranchements-plan",
            "branch": None,
            "strategy": "current-branch",
            "pr_kind": "feature",
            "worktree_path": None,
            "stable_branch": "main",
            "carry_uncommitted": False,
            "allow_dirty_current": False,
            "cleanup_policy": "delete-merged-remote-branch-after-policy-gated-merge",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_embranchements(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = embranchements_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_plan_current_branch_feature_flow(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_embranchements(self.args(repo, task=None))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "embranchements plan")
        self.assertEqual(report["plan"]["strategy"], "current-branch")
        self.assertEqual(report["plan"]["pull_request"]["target_base"], "dev")
        self.assertEqual(report["artifact_proposal"]["release_flow"]["feature_pr_target"], "dev")
        self.assertFalse(report["artifact_proposal"]["worktree_policy"]["absolute_paths_in_committed_metadata"])

    def test_dirty_current_branch_blocks_without_explicit_waiver(self) -> None:
        repo = self.make_repo()
        (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")

        exit_code, report = self.run_embranchements(self.args(repo))

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["embranchements_dirty_current_worktree"], "true")
        self.assertIn("requires a clean current worktree", " ".join(report["blockers"]))

    def test_new_worktree_detects_branch_checked_out_elsewhere(self) -> None:
        repo = self.make_repo()
        branch = "speculoos/checked-elsewhere"
        git(repo, "branch", branch)
        other_temp = tempfile.TemporaryDirectory()
        self.addCleanup(other_temp.cleanup)
        other_worktree = Path(other_temp.name) / "other-worktree"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", str(other_worktree), branch],
            check=True,
            stdout=subprocess.PIPE,
        )

        exit_code, report = self.run_embranchements(
            self.args(repo, strategy="new-worktree", branch=branch, worktree_path="../planned-worktree")
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["embranchements_branch_checked_out_elsewhere"], "true")
        self.assertIn("already checked out", " ".join(report["blockers"]))
        self.assertTrue(any(worktree["branch"] == branch for worktree in report["worktrees"]))

    def test_release_pr_targets_main(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_embranchements(
            self.args(repo, strategy="new-worktree", pr_kind="release", worktree_path="../release-worktree")
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["plan"]["pull_request"]["target_base"], "main")
        self.assertEqual(report["artifact_proposal"]["release_flow"]["release_pr_target"], "main")

    def test_absolute_worktree_path_is_refused(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_embranchements(
            self.args(repo, strategy="new-worktree", worktree_path=str(repo.parent / "absolute-worktree"))
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("absolute host paths stay private", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
