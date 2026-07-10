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

from speculoos.loupe import loupe_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class LoupeCommandTests(unittest.TestCase):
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
            "loupe_command": "draft",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-186-loupe-no-write-draft",
            "artifact_id": None,
            "objective": "Review one PR and classify findings for later fixer handoff.",
            "target_kind": "pull_request",
            "target_ref": "185",
            "base_ref": "dev",
            "head_ref": "speculoos/pr-185-pr-184-closeout-metadata",
            "paths": ["src/speculoos/loupe.py", "tests/test_loupe.py"],
            "categories": [],
            "severities": [],
            "evidence_refs": ["https://github.com/fr-meyer/speculoos/pull/185"],
            "validations": ["python -m unittest tests.test_loupe -q"],
            "artifact_path": None,
            "conversation_owner": "openclaw",
            "agent_adapter": "codex",
            "model_profile": "boussole/review",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "loupe_command": "run",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-186-loupe-no-write-draft",
            "artifact_file": None,
            "findings": [],
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_loupe(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = loupe_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def write_loupe_artifact(self, repo: Path) -> Path:
        exit_code, report = self.run_loupe(self.draft_args(repo))
        self.assertEqual(exit_code, 0)
        path = repo / ".speculoos/loupes/pr-186-loupe-no-write-draft.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(report["artifact_yaml"], encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add loupe artifact")
        return path

    def write_reviewed_loupe_artifact(self, repo: Path) -> Path:
        path = self.write_loupe_artifact(repo)
        exit_code, report = self.run_loupe(
            self.run_args(
                repo,
                findings=[
                    "id=missing-guard;category=bug;severity=high;summary=Missing guard before review report;path=src/speculoos/loupe.py"
                ],
            )
        )
        self.assertEqual(exit_code, 0)
        path.write_text(report["artifact_yaml"], encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "review loupe artifact")
        return path

    def test_draft_emits_valid_artifact_without_writing(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_loupe(self.draft_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "loupe draft")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "loupe")
        self.assertEqual(report["facts"]["loupe_ready_state"], "not_evaluated")
        self.assertEqual(report["artifact"]["review_target"]["kind"], "pull_request")
        self.assertIn("bug", report["artifact"]["categories"])
        self.assertIn("blocker", report["artifact"]["severity_levels"])
        self.assertEqual(report["artifact"]["fix_handoff"]["status"], "not_selected")
        self.assertFalse((repo / ".speculoos/loupes/pr-186-loupe-no-write-draft.yaml").exists())

    def test_draft_marks_missing_target_inputs(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_loupe(self.draft_args(repo, target_ref="", paths=[]))

        self.assertEqual(exit_code, 1)
        self.assertIn("loupe draft needs --target-ref or --path", report["blockers"])
        self.assertEqual(report["artifact"]["ready_state"]["status"], "blocked")
        self.assertIn("review_target.ref_or_paths", report["artifact"]["ready_state"]["missing"])

    def test_draft_blocks_host_path(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_loupe(self.draft_args(repo, paths=["/tmp/private"]))

        self.assertEqual(exit_code, 1)
        self.assertIn("review_target.paths must stay inside the repository", " ".join(report["blockers"]))

    def test_run_emits_review_report_without_writing(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_loupe_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_loupe(
            self.run_args(
                repo,
                findings=[
                    "id=missing-guard;category=bug;severity=high;summary=Missing guard before review report;path=src/speculoos/loupe.py"
                ],
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "loupe run")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["review_report"]["status"], "reviewed")
        self.assertEqual(report["review_report"]["finding_counts"]["bug"], 1)
        self.assertEqual(report["review_report"]["severity_counts"]["high"], 1)
        self.assertEqual(report["artifact"]["status"], "reviewed")
        self.assertEqual(report["artifact"]["findings"][0]["id"], "missing-guard")
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)

    def test_run_blocks_invalid_category(self) -> None:
        repo = self.make_repo()
        self.write_loupe_artifact(repo)

        exit_code, report = self.run_loupe(
            self.run_args(repo, findings=["category=style;severity=low;summary=Unsupported category"])
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("category must be one of", " ".join(report["blockers"]))

    def test_run_blocks_unsafe_finding_path(self) -> None:
        repo = self.make_repo()
        self.write_loupe_artifact(repo)

        exit_code, report = self.run_loupe(
            self.run_args(repo, findings=["category=bug;severity=medium;summary=Unsafe path;path=/tmp/private"])
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("must stay inside the repository", " ".join(report["blockers"]))

    def test_handoff_selects_findings_without_writing(self) -> None:
        repo = self.make_repo()
        artifact_path = self.write_reviewed_loupe_artifact(repo)
        before = artifact_path.read_text(encoding="utf-8")

        exit_code, report = self.run_loupe(
            argparse.Namespace(
                loupe_command="handoff",
                repo=str(repo),
                base="dev",
                repo_slug="fr-meyer/speculoos",
                task="pr-186-loupe-no-write-draft",
                artifact_file=None,
                selected_findings=["missing-guard"],
                target_lane="reprise",
                notes=["Fix only after Reprise is explicit."],
                json=True,
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "loupe handoff")
        self.assertEqual(report["handoff_report"]["status"], "handoff_ready")
        self.assertEqual(report["handoff_report"]["selected_count"], 1)
        self.assertEqual(report["artifact"]["findings"][0]["status"], "selected")
        self.assertEqual(report["artifact"]["selected_epingles"][0]["finding_id"], "missing-guard")
        self.assertEqual(report["artifact"]["fix_handoff"]["status"], "handoff_ready")
        self.assertEqual(report["artifact"]["fix_handoff"]["selected_findings"], ["missing-guard"])
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)

    def test_handoff_requires_selection(self) -> None:
        repo = self.make_repo()
        self.write_reviewed_loupe_artifact(repo)

        exit_code, report = self.run_loupe(
            argparse.Namespace(
                loupe_command="handoff",
                repo=str(repo),
                base="dev",
                repo_slug="fr-meyer/speculoos",
                task="pr-186-loupe-no-write-draft",
                artifact_file=None,
                selected_findings=[],
                target_lane="reprise",
                notes=[],
                json=True,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("loupe handoff needs --select-finding", report["blockers"])

    def test_handoff_blocks_missing_finding(self) -> None:
        repo = self.make_repo()
        self.write_reviewed_loupe_artifact(repo)

        exit_code, report = self.run_loupe(
            argparse.Namespace(
                loupe_command="handoff",
                repo=str(repo),
                base="dev",
                repo_slug="fr-meyer/speculoos",
                task="pr-186-loupe-no-write-draft",
                artifact_file=None,
                selected_findings=["missing-id"],
                target_lane="reprise",
                notes=[],
                json=True,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("selected finding is missing: missing-id", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
