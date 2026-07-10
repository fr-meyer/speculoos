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

from speculoos.croquis import croquis_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class CroquisCommandTests(unittest.TestCase):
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
            "croquis_command": "draft",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-180-croquis-no-write-mvp",
            "artifact_id": None,
            "objective": "Plan a bounded single-PR implementation slice.",
            "target_paths": ["src/speculoos/croquis.py", "tests/test_croquis.py"],
            "read_paths": ["docs/carte-blanche-roadmap.md"],
            "allowed_paths": ["src/speculoos/croquis.py", "tests/test_croquis.py"],
            "blocked_paths": ["tmp/private"],
            "acceptance": ["Draft command emits valid Croquis YAML."],
            "implementation_steps": ["Wire CLI support.", "Validate artifact shape."],
            "validations": ["python -m unittest tests.test_croquis -q"],
            "risks": ["Later Croquis critique/revise/ready commands stay out of scope."],
            "artifact_path": None,
            "conversation_owner": "openclaw",
            "agent_adapter": "codex",
            "model_profile": "boussole/implementation_handoff",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def status_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "croquis_command": "status",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-180-croquis-no-write-mvp",
            "artifact_file": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def write_croquis(self, repo: Path, artifact: dict[str, Any]) -> Path:
        artifact_path = repo / ".speculoos/croquis/pr-180-croquis-no-write-mvp.yaml"
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text(yaml.safe_dump(artifact, sort_keys=False), encoding="utf-8")
        return artifact_path

    def run_croquis(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = croquis_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_draft_emits_valid_artifact_without_writing(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_croquis(self.draft_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "croquis draft")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "croquis")
        self.assertEqual(report["facts"]["croquis_ready_state"], "not_evaluated")
        self.assertEqual(report["artifact"]["ready_state"]["status"], "not_evaluated")
        self.assertFalse((repo / ".speculoos/croquis/pr-180-croquis-no-write-mvp.yaml").exists())

    def test_draft_marks_missing_ready_inputs(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_croquis(
            self.draft_args(repo, target_paths=[], acceptance=[], implementation_steps=[], validations=[])
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["artifact"]["ready_state"]["status"], "blocked")
        self.assertEqual(
            report["artifact"]["ready_state"]["missing"],
            ["target_paths", "acceptance_criteria", "implementation_steps", "validation"],
        )

    def test_draft_blocks_without_objective(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_croquis(self.draft_args(repo, objective=""))

        self.assertEqual(exit_code, 1)
        self.assertIn("croquis draft needs --objective", report["blockers"])

    def test_status_validates_existing_artifact(self) -> None:
        repo = self.make_repo()
        _, draft = self.run_croquis(self.draft_args(repo))
        self.write_croquis(repo, draft["artifact"])

        exit_code, report = self.run_croquis(self.status_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "croquis status")
        self.assertEqual(report["facts"]["artifact_id"], "pr-180-croquis-no-write-mvp")
        self.assertEqual(report["facts"]["croquis_ready_state"], "not_evaluated")


if __name__ == "__main__":
    unittest.main()
