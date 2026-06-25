from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.executors import _path_is_allowed, cockpit_run_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ExecutorTests(unittest.TestCase):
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
        (repo / ".gitignore").write_text("tmp/\n", encoding="utf-8")
        (repo / "allowed.txt").write_text("before\n", encoding="utf-8")
        (repo / "outside.txt").write_text("before\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "task": "pr-065-example",
            "executor": "local-command",
            "worker_command": "python3 -c \"from pathlib import Path; Path('allowed.txt').write_text('after\\n')\"",
            "allowed_paths": ["allowed.txt"],
            "evidence_dir": "tmp/speculoos/runs/pr-065-example",
            "timeout_seconds": "30",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_executor(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = cockpit_run_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_cockpit_run_captures_successful_bounded_command(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_executor(self.args(repo))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "cockpit-run")
        self.assertEqual(report["facts"]["worker_may_merge"], "false")
        self.assertEqual(report["facts"]["out_of_scope_file_count"], "0")
        evidence = repo / "tmp/speculoos/runs/pr-065-example/run.json"
        self.assertTrue(evidence.exists())
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(payload["changed_files"], ["allowed.txt"])
        self.assertFalse(payload["worker_may_publish"])

    def test_cockpit_run_blocks_out_of_scope_changes(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_executor(
            self.args(
                repo,
                worker_command="python3 -c \"from pathlib import Path; Path('outside.txt').write_text('after\\n')\"",
            )
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("worker changed files outside allowed paths", report["blockers"])
        self.assertEqual(report["facts"]["out_of_scope_file_count"], "1")

    def test_cockpit_run_blocks_before_running_on_dirty_worktree(self) -> None:
        repo = self.make_repo()
        (repo / "outside.txt").write_text("dirty\n", encoding="utf-8")
        exit_code, report = self.run_executor(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("worktree must be clean before cockpit-run", report["blockers"])
        self.assertFalse((repo / "tmp/speculoos/runs/pr-065-example/run.json").exists())

    def test_cockpit_run_blocks_timed_out_worker(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_executor(
            self.args(repo, worker_command="python3 -c \"import time; time.sleep(2)\"", timeout_seconds="1")
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("worker timed out", report["blockers"])
        evidence = repo / "tmp/speculoos/runs/pr-065-example/run.json"
        self.assertTrue(evidence.exists())
        self.assertTrue(json.loads(evidence.read_text(encoding="utf-8"))["timed_out"])

    def test_cockpit_run_blocks_when_worker_cannot_start(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_executor(self.args(repo, worker_command="definitely-missing-speculoos-worker"))
        self.assertEqual(exit_code, 1)
        self.assertIn("worker command could not start", report["blockers"])
        self.assertEqual(report["facts"]["exit_code"], "not-started")
        evidence = repo / "tmp/speculoos/runs/pr-065-example/run.json"
        self.assertTrue(evidence.exists())
        self.assertIn("No such file", json.loads(evidence.read_text(encoding="utf-8"))["start_error"])

    def test_cockpit_run_blocks_invalid_allowlist_before_running_worker(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_executor(
            self.args(
                repo,
                allowed_paths=["."],
                worker_command="python3 -c \"from pathlib import Path; Path('outside.txt').write_text('after\\n')\"",
            )
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("invalid --allowed-path: .", report["blockers"])
        self.assertEqual((repo / "outside.txt").read_text(encoding="utf-8"), "before\n")
        self.assertFalse((repo / "tmp/speculoos/runs/pr-065-example/run.json").exists())

    def test_path_scope_rejects_absolute_and_traversal_allowlist_entries(self) -> None:
        self.assertFalse(_path_is_allowed("outside.txt", ["../outside.txt"]))
        self.assertFalse(_path_is_allowed("outside.txt", ["/outside.txt"]))
        self.assertTrue(_path_is_allowed(".speculoos/goal.md", [".speculoos/goal.md"]))
