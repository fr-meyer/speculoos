from __future__ import annotations

import argparse
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.preflight import collect_preflight


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class PreflightTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "task": "pr-004-example",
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
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_preflight_passes_when_required_gates_present(self) -> None:
        report = collect_preflight(self.args(self.make_repo()))
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["checks"][0]["status"], "passed")

    def test_preflight_blocks_missing_acceptance(self) -> None:
        report = collect_preflight(self.args(self.make_repo(), acceptance=[]))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("missing --acceptance", report["blockers"])

    def test_preflight_hydrates_missing_inputs_from_task_yaml(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Hydrated task
summary: Hydrated summary
branch: speculoos/pr-004-example
base_branch: dev
acceptance:
  - hydrated criterion
write_scope:
  allowed:
    - src/
validation:
  - python3 --version
executor: codex-only
branch_plan: use the recorded feature branch
private_data_scan: required
publish_authority: approved dev lane
""",
            encoding="utf-8",
        )
        git(repo, "add", ".speculoos")
        git(repo, "commit", "-m", "add task metadata")

        report = collect_preflight(
            self.args(
                repo,
                branch=None,
                title=None,
                summary=None,
                acceptance=[],
                write_paths=[],
                validations=[],
                executor=None,
                branch_plan=None,
                private_data_scan=None,
                publish_authority=None,
            )
        )

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["planned_branch"], "speculoos/pr-004-example")
        self.assertEqual(report["facts"]["task_metadata"], "loaded")
        self.assertIn("validations", report["facts"]["task_hydrated_fields"])
        self.assertEqual(report["facts"]["input_source.title"], "task_metadata")

    def test_preflight_explicit_cli_values_override_task_yaml(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Task title
summary: Task summary
acceptance: [task criterion]
write_paths: [task-path/]
validation: [task validation]
executor: task-executor
branch_plan: task branch plan
private_data_scan: task scan
publish_authority: task authority
""",
            encoding="utf-8",
        )
        git(repo, "add", ".speculoos")
        git(repo, "commit", "-m", "add task metadata")

        report = collect_preflight(self.args(repo, title="CLI title", validations=["CLI validation"]))

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["input_source.title"], "cli")
        self.assertEqual(report["facts"]["input_source.validations"], "cli")
        self.assertEqual(report["facts"]["input_source.summary"], "cli")

    def test_preflight_blocks_mismatched_task_metadata_id(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            "id: pr-999-other\n",
            encoding="utf-8",
        )
        git(repo, "add", ".speculoos")
        git(repo, "commit", "-m", "add mismatched metadata")

        report = collect_preflight(self.args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("task metadata id mismatch" in blocker for blocker in report["blockers"]))
        checks = {check["name"]: check for check in report["checks"]}
        self.assertEqual(checks["task_metadata"]["status"], "failed")
