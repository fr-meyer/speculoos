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

from speculoos.reprise import reprise_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ReprisePlanTests(unittest.TestCase):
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
                    "affected_paths": ["src/speculoos/loupe.py", "tests/test_loupe.py"],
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
            ],
            "verification": [".venv/bin/python -m unittest tests.test_epingles -q"],
            "ready_state": {"status": "not_evaluated"},
        }

    def run_reprise(self, repo: Path, path: Path, **overrides: Any) -> tuple[int, dict[str, Any]]:
        defaults = {
            "command": "reprise",
            "reprise_command": "plan",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": None,
            "artifact_file": str(path.relative_to(repo)),
            "selected_findings": ["missing-guard"],
            "target_branch": "speculoos/reprise/missing-guard",
            "target_head_sha": "b" * 40,
            "allowed_paths": [],
            "validations": [".venv/bin/python -m unittest tests.test_reprise -q"],
            "stop_conditions": ["stop after one bounded fix pass"],
            "boussole_profile": "balanced",
            "compagnon": "codex-handoff",
            "json": True,
        }
        defaults.update(overrides)
        args = argparse.Namespace(**defaults)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = reprise_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def run_verify(self, repo: Path, path: Path, **overrides: Any) -> tuple[int, dict[str, Any]]:
        defaults = {
            "command": "reprise",
            "reprise_command": "verify",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": None,
            "artifact_file": str(path.relative_to(repo)),
            "selected_findings": ["missing-guard"],
            "target_branch": "speculoos/reprise/missing-guard",
            "target_head_sha": "c" * 40,
            "validations": [".venv/bin/python -m unittest tests.test_reprise -q"],
            "evidence_refs": ["tmp/speculoos/reprise/pr-206/validation.json"],
            "outcome": "resolved",
            "json": True,
        }
        defaults.update(overrides)
        args = argparse.Namespace(**defaults)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = reprise_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def run_apply(self, repo: Path, path: Path, **overrides: Any) -> tuple[int, dict[str, Any]]:
        defaults = {
            "command": "reprise",
            "reprise_command": "apply",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": None,
            "artifact_file": str(path.relative_to(repo)),
            "selected_findings": ["missing-guard"],
            "target_branch": "speculoos/reprise/missing-guard",
            "target_head_sha": "e" * 40,
            "allowed_paths": [],
            "validations": [".venv/bin/python -m unittest tests.test_reprise -q"],
            "stop_conditions": ["stop after one bounded fix pass"],
            "evidence_refs": ["tmp/speculoos/reprise/pr-204/plan.json"],
            "approval": "approve no-write Reprise apply guard for missing-guard",
            "boussole_profile": "balanced",
            "compagnon": "codex-handoff",
            "json": True,
        }
        defaults.update(overrides)
        args = argparse.Namespace(**defaults)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = reprise_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def run_request_review(self, repo: Path, path: Path, **overrides: Any) -> tuple[int, dict[str, Any]]:
        defaults = {
            "command": "reprise",
            "reprise_command": "request-review",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": None,
            "artifact_file": str(path.relative_to(repo)),
            "selected_findings": ["missing-guard"],
            "pr": "206",
            "target_branch": "speculoos/pr-206-reprise-verify-no-write",
            "target_head_sha": "d" * 40,
            "validations": [".venv/bin/python -m unittest tests.test_reprise -q"],
            "evidence_refs": ["tmp/speculoos/reprise/pr-206/validation.json"],
            "reviewer": "mergeguez",
            "json": True,
        }
        defaults.update(overrides)
        args = argparse.Namespace(**defaults)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = reprise_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_reprise_plan_emits_ready_no_write_plan_from_selected_epingle(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        before = path.read_text(encoding="utf-8")

        exit_code, report = self.run_reprise(repo, path)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        plan = report["reprise_plan"]
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["selected_findings"][0]["id"], "missing-guard")
        self.assertEqual(plan["scope"]["allowed_paths"], ["src/speculoos/loupe.py", "tests/test_loupe.py"])
        self.assertEqual(plan["target"]["branch"], "speculoos/reprise/missing-guard")
        self.assertTrue(plan["policy"]["no_write"])
        self.assertFalse(plan["policy"]["auto_push"])
        self.assertFalse(plan["policy"]["auto_merge"])
        self.assertEqual(report["facts"]["reprise_selected_findings"], "1")
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_reprise_plan_blocks_missing_selected_finding(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_reprise(repo, path, selected_findings=["not-there"])

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("selected Epingles finding is missing: not-there", " ".join(report["blockers"]))
        self.assertEqual(report["reprise_plan"]["status"], "blocked")

    def test_reprise_plan_blocks_unsafe_target_and_host_paths(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_reprise(
            repo,
            path,
            target_branch="../bad",
            allowed_paths=["C:/Users/alice/private.txt"],
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("safe --target-branch", blockers)
        self.assertIn("allowed_paths[1] must stay inside the repository", blockers)

    def test_reprise_plan_blocks_without_validation_or_stop_condition(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_reprise(repo, path, validations=[], stop_conditions=[])

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("at least one --validation", blockers)
        self.assertIn("at least one --stop-condition", blockers)

    def test_reprise_apply_emits_no_write_guard_for_selected_epingle(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        before = path.read_text(encoding="utf-8")

        exit_code, report = self.run_apply(repo, path)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        apply_guard = report["reprise_apply"]
        self.assertEqual(apply_guard["status"], "ready")
        self.assertEqual(apply_guard["selected_findings"][0]["id"], "missing-guard")
        self.assertEqual(apply_guard["target"]["head_sha"], "e" * 40)
        self.assertEqual(apply_guard["scope"]["allowed_paths"], ["src/speculoos/loupe.py", "tests/test_loupe.py"])
        self.assertEqual(apply_guard["evidence"]["plan_refs"], ["tmp/speculoos/reprise/pr-204/plan.json"])
        self.assertTrue(apply_guard["approval"]["explicit"])
        self.assertTrue(apply_guard["policy"]["no_write"])
        self.assertTrue(apply_guard["policy"]["live_apply_not_implemented"])
        self.assertFalse(apply_guard["policy"]["auto_push"])
        self.assertFalse(apply_guard["policy"]["auto_merge"])
        self.assertEqual(report["facts"]["reprise_apply_selected_findings"], "1")
        self.assertEqual(report["facts"]["reprise_apply_approval"], "present")
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_reprise_apply_blocks_missing_approval_evidence_and_validation(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_apply(
            repo,
            path,
            approval="",
            evidence_refs=[],
            validations=[],
            stop_conditions=[],
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("explicit --approval text", blockers)
        self.assertIn("at least one --evidence-ref", blockers)
        self.assertIn("at least one --validation", blockers)
        self.assertIn("at least one --stop-condition", blockers)
        self.assertEqual(report["reprise_apply"]["status"], "blocked")

    def test_reprise_apply_blocks_unselected_finding_and_unsafe_scope(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_apply(
            repo,
            path,
            selected_findings=["stale-doc"],
            target_branch="../bad",
            target_head_sha="not-a-sha",
            allowed_paths=["https://example.com/private.patch"],
            evidence_refs=["file:///home/alice/private.log"],
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("not selected for Reprise: stale-doc", blockers)
        self.assertIn("safe --target-branch", blockers)
        self.assertIn("40-character lowercase hex SHA", blockers)
        self.assertIn("allowed_paths[1] must stay inside the repository", blockers)
        self.assertIn("evidence_refs[1] must use http, https, or openclaw-private scheme", blockers)

    def test_reprise_verify_emits_no_write_transition_proposal(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        before = path.read_text(encoding="utf-8")

        exit_code, report = self.run_verify(repo, path)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        verification = report["reprise_verification"]
        self.assertEqual(verification["status"], "ready")
        self.assertEqual(verification["target"]["head_sha"], "c" * 40)
        self.assertEqual(verification["requested_outcome"], "resolved")
        self.assertEqual(verification["selected_findings"][0]["id"], "missing-guard")
        self.assertEqual(
            verification["proposed_transitions"],
            [
                {
                    "finding_id": "missing-guard",
                    "from": "selected",
                    "to": "resolved",
                    "evidence_refs": ["tmp/speculoos/reprise/pr-206/validation.json"],
                }
            ],
        )
        self.assertTrue(verification["policy"]["no_write"])
        self.assertFalse(verification["policy"]["auto_push"])
        self.assertFalse(verification["policy"]["auto_merge"])
        self.assertEqual(report["facts"]["reprise_verify_selected_findings"], "1")
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_reprise_verify_blocks_missing_evidence_and_unsafe_outcome(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_verify(repo, path, evidence_refs=[], outcome="merged")

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("at least one --evidence-ref", blockers)
        self.assertIn("needs --outcome", blockers)
        self.assertEqual(report["reprise_verification"]["status"], "blocked")

    def test_reprise_verify_blocks_unselected_finding_and_unsafe_evidence(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_verify(
            repo,
            path,
            selected_findings=["stale-doc"],
            evidence_refs=["file:///home/alice/private.log"],
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("not selected for Reprise: stale-doc", blockers)
        self.assertIn("evidence_refs[1] must use http, https, or openclaw-private scheme", blockers)

    def test_reprise_request_review_emits_no_write_exact_head_plan(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        before = path.read_text(encoding="utf-8")

        exit_code, report = self.run_request_review(repo, path)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        review_request = report["reprise_review_request"]
        self.assertEqual(review_request["status"], "ready")
        self.assertEqual(review_request["target"]["pull_request"], 206)
        self.assertEqual(review_request["target"]["branch"], "speculoos/pr-206-reprise-verify-no-write")
        self.assertEqual(review_request["target"]["head_sha"], "d" * 40)
        self.assertEqual(review_request["selected_findings"][0]["id"], "missing-guard")
        self.assertEqual(review_request["reviewer"], "mergeguez")
        self.assertEqual(
            review_request["evidence"]["evidence_refs"],
            ["tmp/speculoos/reprise/pr-206/validation.json"],
        )
        self.assertTrue(review_request["policy"]["no_write"])
        self.assertFalse(review_request["policy"]["auto_push"])
        self.assertFalse(review_request["policy"]["auto_merge"])
        self.assertIn("--dry-run", review_request["command_shape"]["dry_run_args"])
        self.assertIn("--confirm-request", review_request["command_shape"]["live_request_args"])
        self.assertIn("--expected-head-sha", review_request["command_shape"]["dry_run_args"])
        self.assertEqual(report["facts"]["reprise_request_review_selected_findings"], "1")
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_reprise_request_review_blocks_missing_evidence_and_unsupported_reviewer(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_request_review(repo, path, evidence_refs=[], reviewer="pullfrog")

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("at least one --evidence-ref", blockers)
        self.assertIn("supports only --reviewer mergeguez", blockers)
        self.assertEqual(report["reprise_review_request"]["status"], "blocked")

    def test_reprise_request_review_blocks_unselected_finding_and_unsafe_target(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())

        exit_code, report = self.run_request_review(
            repo,
            path,
            selected_findings=["stale-doc"],
            pr="0",
            target_branch="../bad",
            target_head_sha="not-a-sha",
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("not selected for Reprise: stale-doc", blockers)
        self.assertIn("positive --pr number", blockers)
        self.assertIn("safe --target-branch", blockers)
        self.assertIn("40-character lowercase hex SHA", blockers)


if __name__ == "__main__":
    unittest.main()
