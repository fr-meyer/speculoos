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
            "run_id": None,
            "resume_from_run": None,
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
        self.assertEqual(payload["schema_version"], "0.2")
        self.assertEqual(payload["status"], "succeeded")
        self.assertFalse(payload["resumable"])
        run_id = report["facts"]["run_id"]
        immutable = repo / f"tmp/speculoos/runs/pr-065-example/runs/{run_id}/run.json"
        self.assertEqual(json.loads(immutable.read_text(encoding="utf-8")), payload)
        latest = json.loads(
            (repo / "tmp/speculoos/runs/pr-065-example/latest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(latest["run_id"], run_id)
        self.assertEqual(latest["run_evidence"], f"runs/{run_id}/run.json")

    def test_cockpit_run_never_overwrites_explicit_run_id(self) -> None:
        repo = self.make_repo()
        args = self.args(repo, worker_command="python3 -c pass", run_id="attempt-one")
        first_exit, _ = self.run_executor(args)
        second_exit, second_report = self.run_executor(args)
        self.assertEqual(first_exit, 0)
        self.assertEqual(second_exit, 1)
        self.assertIn("run id already exists in evidence root: attempt-one", second_report["blockers"])

    def test_cockpit_run_blocks_unsafe_run_id_before_worker(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_executor(self.args(repo, run_id="../unsafe"))
        self.assertEqual(exit_code, 1)
        self.assertIn("--run-id must be a lowercase slug of at most 64 characters", report["blockers"])
        self.assertEqual((repo / "allowed.txt").read_text(encoding="utf-8"), "before\n")

    def test_cockpit_run_records_validated_fresh_rerun_lineage(self) -> None:
        repo = self.make_repo()
        command = "python3 -c 'raise SystemExit(2)'"
        first_exit, _ = self.run_executor(self.args(repo, worker_command=command, run_id="attempt-one"))
        second_exit, second_report = self.run_executor(
            self.args(
                repo,
                worker_command=command,
                run_id="attempt-two",
                resume_from_run="attempt-one",
            )
        )
        self.assertEqual(first_exit, 1)
        self.assertEqual(second_exit, 1)
        self.assertEqual(second_report["facts"]["attempt"], "2")
        payload = json.loads(
            (
                repo
                / "tmp/speculoos/runs/pr-065-example/runs/attempt-two/run.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(payload["attempt"], 2)
        self.assertEqual(payload["status"], "failed")
        self.assertTrue(payload["resumable"])
        self.assertEqual(
            payload["resume"],
            {
                "from_run_id": "attempt-one",
                "mode": "fresh-rerun",
                "restores_process_state": False,
            },
        )

    def test_cockpit_run_blocks_resume_from_successful_run(self) -> None:
        repo = self.make_repo()
        command = "python3 -c pass"
        first_exit, _ = self.run_executor(self.args(repo, worker_command=command, run_id="complete-one"))
        second_exit, second_report = self.run_executor(
            self.args(
                repo,
                worker_command=command,
                run_id="attempt-two",
                resume_from_run="complete-one",
            )
        )
        self.assertEqual(first_exit, 0)
        self.assertEqual(second_exit, 1)
        self.assertIn("resume evidence blocked: source run is not resumable", second_report["blockers"])
        self.assertFalse(
            (repo / "tmp/speculoos/runs/pr-065-example/runs/attempt-two/run.json").exists()
        )

    def test_cockpit_run_blocks_mismatched_resume_contract(self) -> None:
        repo = self.make_repo()
        first_exit, _ = self.run_executor(
            self.args(
                repo,
                worker_command="python3 -c 'raise SystemExit(2)'",
                run_id="attempt-one",
            )
        )
        second_exit, second_report = self.run_executor(
            self.args(
                repo,
                worker_command="python3 -c 'raise SystemExit(3)'",
                run_id="attempt-two",
                resume_from_run="attempt-one",
            )
        )
        self.assertEqual(first_exit, 1)
        self.assertEqual(second_exit, 1)
        self.assertIn("resume evidence blocked: command mismatch", second_report["blockers"])

    def test_cockpit_run_blocks_missing_or_malformed_resume_evidence(self) -> None:
        repo = self.make_repo()
        missing_exit, missing_report = self.run_executor(
            self.args(repo, run_id="attempt-two", resume_from_run="missing-run")
        )
        self.assertEqual(missing_exit, 1)
        self.assertIn("resume evidence blocked: source run evidence is missing", missing_report["blockers"])

        malformed = repo / "tmp/speculoos/runs/pr-065-example/runs/malformed-run"
        malformed.mkdir(parents=True)
        (malformed / "run.json").write_text("{not-json\n", encoding="utf-8")
        malformed_exit, malformed_report = self.run_executor(
            self.args(repo, run_id="attempt-three", resume_from_run="malformed-run")
        )
        self.assertEqual(malformed_exit, 1)
        self.assertTrue(
            any("source run evidence has invalid JSON" in item for item in malformed_report["blockers"])
        )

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
