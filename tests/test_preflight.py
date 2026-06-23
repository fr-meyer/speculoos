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
