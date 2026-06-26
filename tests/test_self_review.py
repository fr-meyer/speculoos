from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.self_review import self_review_evidence_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class SelfReviewEvidenceTests(unittest.TestCase):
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

    def artifact(self, repo: Path, **overrides: object) -> Path:
        data: dict[str, object] = {
            "schema_version": "0.1",
            "status": "approved",
            "provider": "litellm",
            "model": "openkb-qwen",
            "route": "litellm/openkb-qwen",
            "reviewed_head_sha": "a" * 40,
            "summary": "Self-managed reviewer found no blocking issues.",
            "findings": [],
            "usage": {"input_tokens": 1000, "output_tokens": 200, "cost_usd": 0.01},
            "latency_ms": 1200,
        }
        data.update(overrides)
        path = repo / "tmp-self-review.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def args(self, repo: Path, artifact: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "artifact": str(artifact),
            "expected_head_sha": "a" * 40,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_self_review(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = self_review_evidence_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_validates_approved_self_managed_artifact(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_self_review(self.args(repo, self.artifact(repo)))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "self-review-evidence")
        self.assertEqual(report["source"]["kind"], "self_managed")
        self.assertEqual(report["source"]["status"], "approved")
        self.assertEqual(report["facts"]["self_review_model"], "openkb-qwen")
        self.assertEqual(report["facts"]["self_review_cost_usd"], "0.01")

    def test_blocks_stale_artifact(self) -> None:
        repo = self.make_repo()
        exit_code, report = self.run_self_review(
            self.args(repo, self.artifact(repo), expected_head_sha="b" * 40)
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["source"]["status"], "stale")
        self.assertIn("does not match expected PR head", " ".join(report["blockers"]))

    def test_blocks_approved_artifact_with_blocking_findings(self) -> None:
        repo = self.make_repo()
        artifact = self.artifact(
            repo,
            findings=[
                {
                    "severity": "high",
                    "path": "src/example.py",
                    "line": 12,
                    "title": "Potential regression",
                    "body": "The reviewer believes this is blocking.",
                }
            ],
        )
        exit_code, report = self.run_self_review(self.args(repo, artifact))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["source"]["status"], "failed")
        self.assertEqual(report["facts"]["self_review_blocking_finding_count"], "1")


if __name__ == "__main__":
    unittest.main()
