from __future__ import annotations

import argparse
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.validation import collect_validate


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ValidationTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / ".speculoos/manifest.yaml").write_text(
            "\n".join(
                [
                    "commit_identity:",
                    "  human_author:",
                    "    email: 26621962+fr-meyer@users.noreply.github.com",
                    "  co_authored_by:",
                    "    email: 285669409+mergeguez[bot]@users.noreply.github.com",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        git(repo, "checkout", "-b", "feature")
        (repo / "feature.txt").write_text("feature\n", encoding="utf-8")
        git(repo, "add", "feature.txt")
        git(
            repo,
            "commit",
            "-m",
            "feature",
            "-m",
            "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>",
        )
        return repo

    def args(self, repo: Path, validations: list[str]) -> argparse.Namespace:
        return argparse.Namespace(
            repo=str(repo),
            base="dev",
            repo_slug=None,
            task="pr-004-example",
            validations=validations,
            json=True,
        )

    def test_validate_passes_custom_checks_and_identity(self) -> None:
        report = collect_validate(self.args(self.make_repo(), ["python3 --version"]))
        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["custom_validation_1"], "passed")
        self.assertEqual(statuses["private_data_scan"], "passed")
        self.assertEqual(statuses["commit_identity_history"], "passed")

    def test_validate_blocks_failed_custom_check(self) -> None:
        report = collect_validate(self.args(self.make_repo(), ["python3 -c 'raise SystemExit(7)'"]))
        self.assertEqual(report["status"], "blocked")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["custom_validation_1"], "failed")
