from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.simplicity import parse_ponytail_review, simplicity_check_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class SimplicityCheckTests(unittest.TestCase):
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
            "repo_slug": "fr-meyer/speculoos",
            "base": "dev",
            "ponytail_review_file": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_simplicity_check(self, repo: Path, **overrides: object) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = simplicity_check_command(self.args(repo, **overrides))
        return exit_code, json.loads(stdout.getvalue())

    def test_parse_ponytail_review_findings(self) -> None:
        source = parse_ponytail_review(
            "src/repo.py:L88: yagni: AbstractRepository with one implementation. Inline it.\n"
            "net: -12 lines possible.\n",
            ".speculoos/ponytail-review.md",
        )
        self.assertEqual(source["status"], "advisory")
        self.assertEqual(source["finding_count"], 1)
        self.assertEqual(source["net_lines_possible"], 12)
        self.assertEqual(source["findings"][0]["tag"], "yagni")

    def test_parse_ponytail_review_lean(self) -> None:
        source = parse_ponytail_review("Lean already. Ship.\n", ".speculoos/ponytail-review.md")
        self.assertEqual(source["status"], "passed")
        self.assertEqual(source["finding_count"], 0)
        self.assertEqual(source["summary"], "Lean already. Ship.")

    def test_missing_native_review_is_unavailable_without_blocking(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_simplicity_check(repo)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["ponytail_source"], "native-review-missing")
        self.assertEqual(report["source"]["status"], "unavailable")
        self.assertEqual(report["findings"], [])
        self.assertIn("Native Ponytail review evidence missing", " ".join(report["warnings"]))

    def test_missing_requested_review_file_is_unavailable_without_blocking(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_simplicity_check(
            repo,
            ponytail_review_file=".speculoos/missing-ponytail-review.md",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["ponytail_source"], "native-review-file-missing")
        self.assertEqual(report["source"]["status"], "unavailable")
        self.assertEqual(report["source"]["evidence_ref"], ".speculoos/missing-ponytail-review.md")

    def test_native_review_file_is_used_when_supplied(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos").mkdir()
        (repo / ".speculoos/ponytail-review.md").write_text(
            "service.py:L7: shrink: manual loop builds dict. dict(zip(keys, values)), 1 line.\n"
            "net: -6 lines possible.\n",
            encoding="utf-8",
        )
        exit_code, report = self.run_simplicity_check(
            repo,
            ponytail_review_file=".speculoos/ponytail-review.md",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["ponytail_source"], "native-review-file")
        self.assertEqual(report["facts"]["ponytail_finding_count"], "1")
        self.assertEqual(report["facts"]["ponytail_net_lines_possible"], "6")


if __name__ == "__main__":
    unittest.main()
