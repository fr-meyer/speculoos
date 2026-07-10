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

from speculoos.feuilleton import feuilleton_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class FeuilletonCommandTests(unittest.TestCase):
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
            "feuilleton_command": "draft",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-192-feuilleton-no-write-draft",
            "artifact_id": None,
            "objective": "Plan ordered Feuilleton episodes with validation between PRs.",
            "episodes": [
                (
                    "id=validators;objective=Add Feuilleton artifact validators;"
                    "acceptance=artifact validate accepts a valid Feuilleton;"
                    "path=src/speculoos/artifacts.py,tests/test_artifacts.py;"
                    "validation=python -m unittest tests.test_artifacts -q;"
                    "strategy=feature_branch;branch=speculoos/pr-192-feuilleton-no-write-draft"
                ),
                (
                    "id=draft-status;depends=validators;objective=Add Feuilleton draft and status commands;"
                    "acceptance=draft emits artifact YAML|status reads committed artifact;"
                    "path=src/speculoos/feuilleton.py,src/speculoos/cli.py,tests/test_feuilleton.py;"
                    "validation=python -m unittest tests.test_feuilleton tests.test_cli -q;"
                    "strategy=feature_branch"
                ),
            ],
            "carry_forward": ["Keep episode advancement out of the first slice."],
            "adaptation_history": [],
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
            "feuilleton_command": "status",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-192-feuilleton-no-write-draft",
            "artifact_file": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_feuilleton(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = feuilleton_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def write_feuilleton_artifact(self, repo: Path) -> Path:
        exit_code, report = self.run_feuilleton(self.draft_args(repo))
        self.assertEqual(exit_code, 0)
        path = repo / ".speculoos/feuilletons/pr-192-feuilleton-no-write-draft.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(report["artifact_yaml"], encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add feuilleton artifact")
        return path

    def test_draft_emits_valid_artifact_without_writing(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_feuilleton(self.draft_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "feuilleton draft")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "feuilleton")
        self.assertEqual(report["facts"]["feuilleton_ready_state"], "not_evaluated")
        self.assertEqual(report["facts"]["feuilleton_episodes"], "2")
        self.assertEqual(report["artifact"]["episodes"][1]["dependencies"], ["validators"])
        self.assertEqual(report["artifact"]["carry_forward"], ["Keep episode advancement out of the first slice."])
        self.assertFalse((repo / ".speculoos/feuilletons/pr-192-feuilleton-no-write-draft.yaml").exists())

    def test_draft_requires_episode(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_feuilleton(self.draft_args(repo, episodes=[]))

        self.assertEqual(exit_code, 1)
        self.assertIn("feuilleton draft needs at least one --episode", report["blockers"])
        self.assertEqual(report["artifact"]["ready_state"]["status"], "blocked")
        self.assertIn("episodes", report["artifact"]["ready_state"]["missing"])

    def test_draft_blocks_forward_dependency(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_feuilleton(
            self.draft_args(
                repo,
                episodes=[
                    (
                        "id=first;depends=later;objective=Depends on a later episode;"
                        "acceptance=blocked;path=src/speculoos/feuilleton.py;"
                        "validation=python -m unittest tests.test_feuilleton -q"
                    ),
                    (
                        "id=later;objective=Later episode;"
                        "acceptance=valid;path=tests/test_feuilleton.py;"
                        "validation=python -m unittest tests.test_feuilleton -q"
                    ),
                ],
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("dependencies must reference earlier episode ids", " ".join(report["blockers"]))

    def test_status_reads_committed_artifact(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_feuilleton(self.status_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton status")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["feuilleton_episodes"], "2")
        self.assertEqual(report["facts"]["feuilleton_next_episode"], "validators")
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
