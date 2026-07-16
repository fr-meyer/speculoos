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

from speculoos.epingles import epingles_command, fil_ariane_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class EpinglesStatusTests(unittest.TestCase):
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

    def write_artifact(self, repo: Path, relative: str, payload: dict[str, Any]) -> Path:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
        return path

    def epingles_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "epingles",
            "id": "pr-202-epingles",
            "task_id": "pr-202-epingles-fil-ariane-status",
            "status": "reviewed",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/review",
            },
            "source_loupe": {
                "kind": "loupe",
                "artifact": ".speculoos/loupes/pr-190-loupe.yaml",
                "review_target": "pull_request:200",
            },
            "findings": [
                {
                    "id": "missing-guard",
                    "source_finding_id": "missing-guard",
                    "category": "bug",
                    "severity": "high",
                    "status": "selected",
                    "summary": "Missing guard before applying fixes.",
                    "affected_paths": ["src/speculoos/loupe.py"],
                    "evidence_refs": ["https://github.com/fr-meyer/speculoos/pull/200"],
                    "selected_for_reprise": True,
                    "fil_ariane_refs": [".speculoos/fil-ariane/pr-202.yaml#review"],
                },
                {
                    "id": "stale-doc",
                    "source_finding_id": "stale-doc",
                    "category": "clarity",
                    "severity": "low",
                    "status": "resolved",
                    "summary": "Documentation was stale.",
                    "affected_paths": ["docs/artifact-schemas.md"],
                    "evidence_refs": ["docs/artifact-schemas.md"],
                    "selected_for_reprise": False,
                },
                {
                    "id": "old-review",
                    "source_finding_id": "old-review",
                    "category": "maintainability",
                    "severity": "medium",
                    "status": "outdated",
                    "summary": "Older review no longer applies.",
                    "affected_paths": ["src/speculoos/artifacts.py"],
                    "evidence_refs": ["https://github.com/fr-meyer/speculoos/pull/199"],
                },
                {
                    "id": "verify-failed",
                    "source_finding_id": "verify-failed",
                    "category": "bug",
                    "severity": "blocker",
                    "status": "still-failing",
                    "summary": "Fix verification still fails.",
                    "affected_paths": ["tests/test_epingles.py"],
                    "evidence_refs": ["openclaw-private://sessions/speculoos/pr-202"],
                },
            ],
            "verification": [".venv/bin/python -m unittest tests.test_epingles -q"],
            "ready_state": {"status": "not_evaluated"},
        }

    def fil_ariane_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "fil_ariane",
            "id": "pr-202-trail",
            "task_id": "pr-202-epingles-fil-ariane-status",
            "status": "current",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/review",
            },
            "trail": [
                {
                    "id": "review",
                    "kind": "review",
                    "ref": "https://github.com/fr-meyer/speculoos/pull/200#pullrequestreview-4670163377",
                    "summary": "Mergeguez approved the exact head.",
                    "status": "current",
                },
                {
                    "id": "validation",
                    "kind": "validation",
                    "ref": "tests/test_epingles.py",
                    "summary": "Focused status command tests cover no-write readback.",
                    "status": "current",
                },
                {
                    "id": "private-session",
                    "kind": "private_ref",
                    "ref": "openclaw-private://sessions/speculoos/pr-202",
                    "summary": "Private session trace retained outside the repository.",
                    "status": "current",
                    "sha256": "a" * 64,
                },
                {
                    "id": "cockpit-run-run-one",
                    "kind": "run",
                    "ref": "openclaw-private://runs/speculoos/pr-202/run-one",
                    "summary": "Cockpit run run-one attempt 1 finished with status failed.",
                    "status": "failed",
                    "sha256": "b" * 64,
                    "source_kind": "speculoos.cockpit-run",
                    "source_schema_version": "0.2",
                    "run_id": "run-one",
                    "attempt": 1,
                    "run_status": "failed",
                    "resumable": True,
                    "executor": "local-command",
                },
            ],
            "ready_state": {"status": "not_evaluated"},
        }

    def run_epingles(self, repo: Path, path: Path) -> tuple[int, dict[str, Any]]:
        args = argparse.Namespace(
            command="epingles",
            epingles_command="status",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            task=None,
            artifact_file=str(path.relative_to(repo)),
            json=True,
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = epingles_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def run_fil_ariane(self, repo: Path, path: Path) -> tuple[int, dict[str, Any]]:
        args = argparse.Namespace(
            command="fil-ariane",
            fil_ariane_command="status",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            task=None,
            artifact_file=str(path.relative_to(repo)),
            json=True,
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = fil_ariane_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_epingles_status_reports_counts_without_writing(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        before = path.read_text(encoding="utf-8")

        exit_code, report = self.run_epingles(repo, path)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["epingles_count"], "4")
        self.assertEqual(report["facts"]["epingles_selected"], "1")
        self.assertEqual(report["facts"]["epingles_resolved"], "1")
        self.assertEqual(report["facts"]["epingles_outdated"], "1")
        self.assertEqual(report["facts"]["epingles_still_failing"], "1")
        self.assertEqual(report["epingles_report"]["finding_counts_by_category"]["bug"], 2)
        self.assertTrue(report["epingles_report"]["no_write"])
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_fil_ariane_status_reports_counts_without_writing(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", self.fil_ariane_payload())
        before = path.read_text(encoding="utf-8")

        exit_code, report = self.run_fil_ariane(repo, path)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["fil_ariane_entries"], "4")
        self.assertEqual(report["facts"]["fil_ariane_private_refs"], "2")
        self.assertEqual(report["facts"]["fil_ariane_run_entries"], "1")
        self.assertEqual(report["facts"]["fil_ariane.run_status.failed"], "1")
        self.assertEqual(report["fil_ariane_report"]["entry_counts_by_kind"]["review"], 1)
        self.assertEqual(report["fil_ariane_report"]["entry_counts_by_kind"]["validation"], 1)
        self.assertEqual(report["fil_ariane_report"]["entry_counts_by_kind"]["private_ref"], 1)
        self.assertEqual(report["fil_ariane_report"]["entry_counts_by_kind"]["run"], 1)
        self.assertEqual(report["fil_ariane_report"]["run_counts_by_status"]["failed"], 1)
        self.assertTrue(report["fil_ariane_report"]["no_write"])
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_status_blocks_invalid_fil_ariane_artifact(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2]["ref"] = "tmp/private-session.md"
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)

        exit_code, report = self.run_fil_ariane(repo, path)

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("must use openclaw-private://", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
