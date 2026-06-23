from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.planners import close_command, debrief_command, release_plan_command, start_command, surface_sync_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class PlannerTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos/surfaces").mkdir(parents=True)
        (repo / ".speculoos/goal.md").write_text("# Goal\n", encoding="utf-8")
        (repo / ".speculoos/manifest.yaml").write_text("project: Test\n", encoding="utf-8")
        (repo / ".speculoos/surfaces/github.yaml").write_text("surface: github\n", encoding="utf-8")
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text("surface: vibe\n", encoding="utf-8")
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def base_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "task": "pr-007-example",
            "branch": None,
            "title": "Example",
            "summary": "Example summary",
            "acceptance": ["done"],
            "write_paths": ["src/"],
            "validations": ["python3 --version"],
            "executor": "codex-only",
            "branch_plan": "feature branch",
            "private_data_scan": "required",
            "publish_authority": "approved",
            "issue": "1",
            "pr": "2",
            "project_item": "item",
            "vibe_task": "task",
            "release_tag": "v0.2.0",
            "release_source_branch": "dev",
            "release_target_branch": "main",
            "previous_tag": "v0.1.0",
            "version_policy": "SemVer",
            "release_notes_source": "RELEASE_NOTES.md",
            "dry_run": True,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_planner(self, command, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_start_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(start_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "start")
        self.assertIn("planned_actions", report)

    def test_surface_sync_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(surface_sync_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "surface-sync")
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})

    def test_close_blocks_without_pr(self) -> None:
        exit_code, report = self.run_planner(close_command, self.base_args(self.make_repo(), pr=None))
        self.assertEqual(report["command"], "close")
        self.assertEqual(exit_code, 1)
        self.assertIn("close needs --pr", report["blockers"])

    def test_close_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(close_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "close")
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})

    def test_debrief_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(debrief_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "debrief")
        self.assertIn("planned_debrief_path", report["facts"])

    def test_release_plan_requires_tag(self) -> None:
        exit_code, report = self.run_planner(release_plan_command, self.base_args(self.make_repo(), release_tag=None))
        self.assertEqual(report["command"], "release-plan")
        self.assertEqual(exit_code, 1)
        self.assertIn("release-plan needs --release-tag", report["blockers"])

    def test_release_plan_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(release_plan_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "release-plan")
        self.assertEqual(report["facts"]["release_tag"], "v0.2.0")
