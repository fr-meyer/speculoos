from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.closeout_evidence import closeout_evidence_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class CloseoutEvidenceTests(unittest.TestCase):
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
        (repo / "tmp/speculoos/merges/pr-065").mkdir(parents=True)
        (repo / "tmp/speculoos/runs/pr-065").mkdir(parents=True)
        (repo / "tmp/speculoos/merges/pr-065/merge.json").write_text(
            json.dumps(
                {
                    "merge_result": {
                        "repo": "fr-meyer/speculoos",
                        "number": 65,
                        "merged": True,
                        "sha": "a" * 40,
                        "merged_by": {"login": "fr-meyer"},
                        "head_ref": "speculoos/pr-065-bounded-executor-run",
                    },
                    "preflight": {
                        "review_evidence": [
                            {
                                "name": "mergeguez_review",
                                "status": "approved",
                                "summary": "Mergeguez approved.",
                                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/65#review",
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        (repo / "tmp/speculoos/runs/pr-065/run.json").write_text(
            json.dumps(
                {
                    "task": "pr-065-bounded-executor-run",
                    "executor": "local-command",
                    "command": ["python3", "-m", "unittest"],
                    "changed_files": [],
                    "out_of_scope_files": [],
                    "exit_code": 0,
                    "timed_out": False,
                    "start_error": "",
                    "worker_may_merge": False,
                    "worker_may_publish": False,
                    "worker_output_role": "evidence",
                }
            ),
            encoding="utf-8",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-065-bounded-executor-run",
            "pr": "65",
            "merge_commit": "a" * 40,
            "merge_evidence": "tmp/speculoos/merges/pr-065/merge.json",
            "run_evidence": ["tmp/speculoos/runs/pr-065/run.json"],
            "metadata_only": False,
            "changed_paths": ["src/speculoos/executors.py", "tests/test_executors.py"],
            "validations": ["full tests passed"],
            "reviewer": "mergeguez_review",
            "review_status": None,
            "review_summary": None,
            "review_evidence_ref": None,
            "project_item": "PVTI_example",
            "project_status": "Done",
            "local_branch_deleted": True,
            "remote_branch_deleted": True,
            "output": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_closeout(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = closeout_evidence_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_aggregates_closeout_evidence_and_writes_output(self) -> None:
        repo = self.make_repo()
        output = "tmp/speculoos/closeout/pr-065.json"
        exit_code, report = self.run_closeout(self.args(repo, output=output))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["closeout"]["pull_request"]["merge_commit"], "a" * 40)
        self.assertFalse(report["closeout"]["metadata_only"])
        self.assertEqual(report["closeout"]["review"]["status"], "approved")
        self.assertEqual(report["closeout"]["project"]["status"], "Done")
        self.assertTrue((repo / output).exists())
        written = json.loads((repo / output).read_text(encoding="utf-8"))
        self.assertEqual(written["command"], "closeout-evidence")

    def test_blocks_when_project_is_not_done(self) -> None:
        exit_code, report = self.run_closeout(self.args(self.make_repo(), project_status="In Progress"))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("--project-status must be Done", " ".join(report["blockers"]))

    def test_requires_run_evidence_by_default(self) -> None:
        exit_code, report = self.run_closeout(self.args(self.make_repo(), run_evidence=[]))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("missing --run-evidence", " ".join(report["blockers"]))

    def test_allows_metadata_only_closeout_without_run_evidence(self) -> None:
        exit_code, report = self.run_closeout(
            self.args(self.make_repo(), metadata_only=True, run_evidence=[])
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["closeout"]["metadata_only"])
        self.assertEqual(report["closeout"]["runs"], [])
        self.assertEqual(report["facts"]["run_evidence_count"], "0")
        self.assertTrue(
            any(check["name"] == "metadata_only_closeout" for check in report["checks"])
        )

    def test_blocks_when_run_evidence_allows_worker_merge(self) -> None:
        repo = self.make_repo()
        path = repo / "tmp/speculoos/runs/pr-065/run.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["worker_may_merge"] = True
        path.write_text(json.dumps(payload), encoding="utf-8")
        exit_code, report = self.run_closeout(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("allows worker merge authority", " ".join(report["blockers"]))

    def test_blocks_when_run_output_is_not_evidence_only(self) -> None:
        repo = self.make_repo()
        path = repo / "tmp/speculoos/runs/pr-065/run.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["worker_output_role"] = "acceptance"
        path.write_text(json.dumps(payload), encoding="utf-8")
        exit_code, report = self.run_closeout(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("worker output role is not evidence", " ".join(report["blockers"]))

    def test_blocks_when_run_evidence_task_is_missing(self) -> None:
        repo = self.make_repo()
        path = repo / "tmp/speculoos/runs/pr-065/run.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["task"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        exit_code, report = self.run_closeout(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("is missing task", " ".join(report["blockers"]))

    def test_blocks_when_merge_actor_mismatches_expected_user(self) -> None:
        repo = self.make_repo()
        path = repo / "tmp/speculoos/merges/pr-065/merge.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["merge_result"]["expected_user_login"] = "fr-meyer"
        payload["merge_result"]["merged_by"] = {"login": "mergeguez[bot]"}
        path.write_text(json.dumps(payload), encoding="utf-8")
        exit_code, report = self.run_closeout(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("merged_by login does not match expected user", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
