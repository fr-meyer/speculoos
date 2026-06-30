from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from speculoos.release_evidence import _git, release_evidence_command


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE, text=True)
    return result.stdout.strip()


class ReleaseEvidenceTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, stdout=subprocess.PIPE)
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

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "main",
            "repo_slug": "fr-meyer/speculoos",
            "release_tag": "v0.6.0",
            "expected_target": None,
            "output": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_release_evidence(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = release_evidence_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_captures_annotated_tag_object_and_target(self) -> None:
        repo = self.make_repo()
        target = git(repo, "rev-parse", "HEAD")
        git(repo, "tag", "-a", "v0.6.0", "-m", "Speculoos v0.6.0")
        tag_object = git(repo, "rev-parse", "v0.6.0^{tag}")

        exit_code, report = self.run_release_evidence(
            self.args(repo, expected_target=target, output="tmp/speculoos/releases/v0.6.0.json")
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["release_evidence"]["tag_object_sha"], tag_object)
        self.assertEqual(report["release_evidence"]["tag_target_sha"], target)
        self.assertTrue((repo / "tmp/speculoos/releases/v0.6.0.json").exists())

    def test_blocks_lightweight_tags_because_object_sha_is_missing(self) -> None:
        repo = self.make_repo()
        git(repo, "tag", "v0.6.0")

        exit_code, report = self.run_release_evidence(self.args(repo))

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("not annotated", " ".join(report["blockers"]))

    def test_blocks_non_semver_tag_names_before_git_resolution(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_release_evidence(self.args(repo, release_tag="--weird"))

        self.assertEqual(exit_code, 1)
        self.assertIn("stable SemVer tag", " ".join(report["blockers"]))

    def test_git_invocations_use_argument_lists_without_shell(self) -> None:
        repo = self.make_repo()
        tag_object = "a" * 40
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=tag_object + "\n", stderr="")

        with mock.patch("speculoos.release_evidence.subprocess.run", return_value=completed) as run_mock:
            output, error = _git(repo, "rev-parse", "--verify", "v0.6.0^{tag}")

        self.assertIsNone(error)
        self.assertEqual(output, tag_object)
        self.assertEqual(run_mock.call_count, 1)
        call = run_mock.call_args_list[0]
        self.assertIsInstance(call.args[0], list)
        self.assertEqual(call.args[0][-3:], ["rev-parse", "--verify", "v0.6.0^{tag}"])
        self.assertNotIn("shell", call.kwargs)

    def test_blocks_when_expected_target_differs(self) -> None:
        repo = self.make_repo()
        git(repo, "tag", "-a", "v0.6.0", "-m", "Speculoos v0.6.0")

        exit_code, report = self.run_release_evidence(self.args(repo, expected_target="c" * 40))

        self.assertEqual(exit_code, 1)
        self.assertIn("does not match expected", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
