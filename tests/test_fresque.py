from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from speculoos.fresque import fresque_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class FresqueCommandTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def draft_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "fresque_command": "draft",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-168-fresque-no-write-mvp",
            "artifact_id": None,
            "objective": "Draft broad-objective artifacts without writes.",
            "context": ["docs/carte-blanche-roadmap.md"],
            "assumptions": ["The first slice should stay no-write."],
            "risks": ["Draft artifacts may need later revision."],
            "acceptance": ["Draft command emits valid Fresque YAML."],
            "allowed_paths": ["src/speculoos/fresque.py", "tests/test_fresque.py"],
            "blocked_paths": ["tmp/private"],
            "validations": ["python -m unittest discover -s tests"],
            "candidate_tasks": ["Add Fresque status readback."],
            "artifact_path": None,
            "conversation_owner": "openclaw",
            "agent_adapter": "codex",
            "model_profile": "boussole/planning",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def status_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "fresque_command": "status",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-168-fresque-no-write-mvp",
            "artifact_file": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_fresque(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = fresque_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_draft_emits_valid_artifact_without_writing(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_fresque(self.draft_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "fresque draft")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "fresque")
        self.assertEqual(report["artifact"]["ready_state"]["status"], "not_evaluated")
        self.assertFalse((repo / ".speculoos/fresques/pr-168-fresque-no-write-mvp.yaml").exists())

    def test_draft_adds_open_questions_when_ready_inputs_are_missing(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_fresque(
            self.draft_args(repo, context=[], acceptance=[], allowed_paths=[], validations=[])
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["artifact"]["ready_state"]["status"], "blocked")
        self.assertEqual(report["facts"]["fresque_questions"], "4")

    def test_draft_blocks_without_objective(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_fresque(self.draft_args(repo, objective=""))

        self.assertEqual(exit_code, 1)
        self.assertIn("fresque draft needs --objective", report["blockers"])

    def test_status_validates_existing_artifact(self) -> None:
        repo = self.make_repo()
        _, draft = self.run_fresque(self.draft_args(repo))
        artifact_path = repo / ".speculoos/fresques/pr-168-fresque-no-write-mvp.yaml"
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text(yaml.safe_dump(draft["artifact"], sort_keys=False), encoding="utf-8")

        exit_code, report = self.run_fresque(self.status_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "fresque status")
        self.assertEqual(report["facts"]["artifact_id"], "pr-168-fresque-no-write-mvp")
        self.assertEqual(report["facts"]["fresque_ready_state"], "not_evaluated")

    def test_status_blocks_missing_artifact(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_fresque(self.status_args(repo))

        self.assertEqual(exit_code, 1)
        self.assertIn("missing Fresque artifact file", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
