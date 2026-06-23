from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.review_evidence import review_evidence_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ReviewEvidenceTests(unittest.TestCase):
    def make_repo(
        self,
        github_status: str = "passed",
        include_pullfrog: bool = True,
        pullfrog_policy: str = "optional",
        pullfrog_status: str = "optional",
        allow_skipped: bool = False,
    ) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        sources = {
            "local_validation": {
                "kind": "local_validation",
                "status": "passed",
                "summary": "unit tests passed",
            },
            "github_checks": {
                "kind": "github_checks",
                "status": github_status,
                "summary": "checks passed",
            },
        }
        if include_pullfrog:
            sources["pullfrog"] = {
                "kind": "pullfrog",
                "status": pullfrog_status,
                "summary": "Pullfrog review",
            }
        (repo / ".speculoos/review-evidence.json").write_text(
            json.dumps(
                {
                    "requirements": {
                        "required_sources": ["local_validation", "github_checks"],
                        "optional_sources": [],
                        "reviewers": {
                            "pullfrog": {
                                "policy": pullfrog_policy,
                                "allow_skipped": allow_skipped,
                            }
                        },
                    },
                    "sources": sources,
                }
            ),
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path) -> argparse.Namespace:
        return argparse.Namespace(repo=str(repo), base="dev", repo_slug=None, json=True)

    def run_review_evidence(self, repo: Path) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = review_evidence_command(self.args(repo))
        return exit_code, json.loads(stdout.getvalue())

    def test_reports_ready_when_required_sources_pass(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo())
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "review-evidence")
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["facts"]["review_evidence_status"], "ready")
        self.assertEqual(report["facts"]["reviewer_policy_pullfrog"], "optional")

    def test_blocks_when_required_source_is_pending(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo(github_status="pending-live-read"))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("required review evidence source github_checks", " ".join(report["blockers"]))

    def test_optional_source_absence_warns_without_blocking(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo(include_pullfrog=False))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertIn("optional review evidence source not recorded: pullfrog", report["warnings"])

    def test_required_pullfrog_passes_when_approved(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="approved")
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["reviewer_policy_pullfrog"], "required")

    def test_required_pullfrog_blocks_when_pending(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="pending")
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("required review evidence source pullfrog is pending", report["blockers"])

    def test_required_pullfrog_blocks_when_skipped_by_default(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="skipped")
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("required review evidence source pullfrog is skipped", report["blockers"])

    def test_required_pullfrog_can_explicitly_allow_skipped(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="skipped", allow_skipped=True)
        )
        self.assertEqual(exit_code, 0)
        self.assertIn("required review evidence source pullfrog was explicitly allowed to skip", report["warnings"])

    def test_disabled_pullfrog_ignores_missing_source(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(include_pullfrog=False, pullfrog_policy="disabled")
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["facts"]["reviewer_policy_pullfrog"], "disabled")

    def test_invalid_reviewer_policy_blocks(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo(pullfrog_policy="sometimes"))
        self.assertEqual(exit_code, 1)
        self.assertIn("reviewer policy pullfrog must be one of", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
