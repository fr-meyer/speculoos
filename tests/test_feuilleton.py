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

    def existing_artifact_args(self, repo: Path, command: str, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "feuilleton_command": command,
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-192-feuilleton-no-write-draft",
            "artifact_file": None,
            "objective": None,
            "episodes": [],
            "carry_forward": [],
            "adaptation_history": [],
            "complete_episode": None,
            "evidence_refs": [],
            "apply": False,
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

    def test_critique_reports_readiness_without_writing(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_feuilleton(self.existing_artifact_args(repo, "critique"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton critique")
        self.assertEqual(report["critique"]["ready_state"]["status"], "ready")
        self.assertEqual(report["facts"]["pret_a_coder"], "ready")
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)

    def test_ready_reports_ready_for_complete_artifact(self) -> None:
        repo = self.make_repo()
        self.write_feuilleton_artifact(repo)

        exit_code, report = self.run_feuilleton(self.existing_artifact_args(repo, "ready"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton ready")
        self.assertEqual(report["status"], "ready")
        self.assertTrue(report["pret_a_coder"]["ready"])
        self.assertEqual(report["facts"]["pret_a_coder_blockers"], "0")

    def test_ready_blocks_incomplete_episode(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        payload = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        payload["episodes"][0]["allowed_paths"] = []
        artifact_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

        exit_code, report = self.run_feuilleton(self.existing_artifact_args(repo, "ready"))

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["command"], "feuilleton ready")
        self.assertIn("feuilleton ready missing episode:validators:allowed_paths", report["blockers"])

    def test_advance_reports_current_episode_without_writing(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_feuilleton(self.existing_artifact_args(repo, "advance"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton advance")
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["facts"]["feuilleton_advance_action"], "start_episode")
        self.assertEqual(report["advancement"]["current_episode"]["id"], "validators")
        self.assertEqual(report["advancement"]["following_episode"]["id"], "draft-status")
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)

    def test_advance_blocks_completed_episode_without_evidence(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        payload = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        payload["episodes"][0]["status"] = "completed"
        artifact_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

        exit_code, report = self.run_feuilleton(self.existing_artifact_args(repo, "advance"))

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["command"], "feuilleton advance")
        self.assertIn("feuilleton advance needs evidence_refs for completed episode:validators", report["blockers"])
        self.assertEqual(report["advancement"]["action"], "blocked")

    def test_advance_moves_to_next_episode_after_completed_evidence(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        payload = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        payload["episodes"][0]["status"] = "completed"
        payload["episodes"][0]["evidence_refs"] = ["https://github.com/fr-meyer/speculoos/pull/192"]
        artifact_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

        exit_code, report = self.run_feuilleton(self.existing_artifact_args(repo, "advance"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton advance")
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["advancement"]["current_episode"]["id"], "draft-status")
        self.assertEqual(report["advancement"]["completed_episode_ids"], ["validators"])
        self.assertEqual(report["advancement"]["dependency_statuses"], [{"id": "validators", "status": "completed"}])

    def test_advance_completion_proposal_emits_yaml_without_writing(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_feuilleton(
            self.existing_artifact_args(
                repo,
                "advance",
                complete_episode="validators",
                evidence_refs=["https://github.com/fr-meyer/speculoos/pull/198"],
                carry_forward=["Validators landed."],
                adaptation_history=["Advance apply proposed."],
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton advance")
        self.assertFalse(report["applied"])
        self.assertEqual(report["artifact"]["episodes"][0]["status"], "completed")
        self.assertEqual(report["artifact"]["episodes"][1]["status"], "in_progress")
        self.assertIn("https://github.com/fr-meyer/speculoos/pull/198", report["artifact"]["episodes"][0]["evidence_refs"])
        self.assertIn("Validators landed.", report["artifact"]["carry_forward"])
        self.assertIn("Advance apply proposed.", report["artifact"]["adaptation_history"])
        self.assertIn("artifact_yaml", report)
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)
        self.assertIn("no_write_boundary", {check["name"] for check in report["checks"]})

    def test_advance_apply_writes_artifact_only(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)

        exit_code, report = self.run_feuilleton(
            self.existing_artifact_args(
                repo,
                "advance",
                complete_episode="validators",
                evidence_refs=["https://github.com/fr-meyer/speculoos/pull/198"],
                carry_forward=["Validators landed."],
                adaptation_history=["Advance apply applied."],
                apply=True,
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton advance")
        self.assertTrue(report["applied"])
        written = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        self.assertEqual(written["episodes"][0]["status"], "completed")
        self.assertEqual(written["episodes"][1]["status"], "in_progress")
        self.assertEqual(written["episodes"][0]["evidence_refs"], ["https://github.com/fr-meyer/speculoos/pull/198"])
        self.assertIn("Validators landed.", written["carry_forward"])
        self.assertIn("Advance apply applied.", written["adaptation_history"])
        self.assertIn("artifact_write_boundary", {check["name"] for check in report["checks"]})

    def test_advance_apply_requires_current_episode_and_evidence(self) -> None:
        repo = self.make_repo()
        self.write_feuilleton_artifact(repo)

        missing_evidence_exit, missing_evidence_report = self.run_feuilleton(
            self.existing_artifact_args(repo, "advance", complete_episode="validators", apply=True)
        )
        self.assertEqual(missing_evidence_exit, 1)
        self.assertIn(
            "feuilleton advance needs --evidence-ref when completing an episode",
            missing_evidence_report["blockers"],
        )

        wrong_episode_exit, wrong_episode_report = self.run_feuilleton(
            self.existing_artifact_args(
                repo,
                "advance",
                complete_episode="draft-status",
                evidence_refs=["https://github.com/fr-meyer/speculoos/pull/198"],
                apply=True,
            )
        )
        self.assertEqual(wrong_episode_exit, 1)
        self.assertIn(
            "feuilleton advance can only complete the current episode: validators",
            wrong_episode_report["blockers"],
        )

    def test_revise_emits_yaml_without_writing(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_feuilleton_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_feuilleton(
            self.existing_artifact_args(
                repo,
                "revise",
                objective="Plan ordered Feuilleton episodes with explicit readiness.",
                episodes=[
                    (
                        "id=ready-loop;depends=draft-status;objective=Add critique revise ready commands;"
                        "acceptance=ready reports ready state;"
                        "path=src/speculoos/feuilleton.py,tests/test_feuilleton.py;"
                        "validation=python -m unittest tests.test_feuilleton -q;"
                        "strategy=feature_branch"
                    )
                ],
                carry_forward=["Keep advance out of scope."],
                adaptation_history=["Added readiness loop episode."],
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "feuilleton revise")
        self.assertEqual(report["artifact"]["status"], "ready")
        self.assertEqual(report["artifact"]["episodes"][2]["id"], "ready-loop")
        self.assertIn("Keep advance out of scope.", report["artifact"]["carry_forward"])
        self.assertIn("artifact_yaml", report)
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
