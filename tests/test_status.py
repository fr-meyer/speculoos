from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.cli import main
from speculoos.status import collect_status


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class StatusTests(unittest.TestCase):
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

    def test_collect_status_reports_clean_git_repo(self) -> None:
        repo = self.make_repo()
        report = collect_status(repo, base="dev", repo_slug="fr-meyer/speculoos")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["branch"], "dev")
        self.assertEqual(report["facts"]["worktree"], "clean")
        self.assertEqual(report["facts"]["base_branch_present"], "true")
        self.assertEqual(report["facts"][".speculoos/manifest.yaml"], "present")
        self.assertEqual(report["facts"]["repo_slug"], "fr-meyer/speculoos")

    def test_main_status_json(self) -> None:
        repo = self.make_repo()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(["status", "--repo", str(repo), "--json"])
        self.assertEqual(exit_code, 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["command"], "status")
        self.assertEqual(data["facts"]["branch"], "dev")


if __name__ == "__main__":
    unittest.main()
