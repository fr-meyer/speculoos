from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import signal
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from typing import Any

import yaml

from speculoos import fil_ariane as fil_ariane_module
from speculoos import git_safety as git_safety_module
from speculoos import reprise as reprise_module
from speculoos.reprise import reprise_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


def git_text(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.strip()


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

    def write_compagnonnage(self, repo: Path) -> Path:
        return self.write_artifact(
            repo,
            ".speculoos/compagnonnage.yaml",
            {
                "schema_version": "0.1",
                "kind": "compagnonnage",
                "status": "active",
                "default_compagnon": "local-command",
                "required_modes": [
                    "planning",
                    "implementation_handoff",
                    "validation",
                    "review_fix",
                    "fallback",
                ],
                "compagnons": {
                    "local-command": {
                        "description": "Bounded validation adapter.",
                        "modes": ["validation"],
                        "compatible_boussole_profiles": ["balanced"],
                        "permission_tier": "local_command",
                        "shell_policy": "argv_only_no_shell",
                        "timeout_policy": "bounded_required",
                        "evidence": {
                            "required": True,
                            "structured_report": "run.json",
                            "changed_files": "required",
                        },
                        "adapter": {
                            "key": "local-command",
                            "private_command_required": True,
                            "committed_command_material": False,
                        },
                    }
                },
                "handoff_policy": {
                    "writes": False,
                    "runs_commands": False,
                    "stores_private_commands": False,
                    "worker_output_role": "evidence",
                    "merge_authority": "none",
                    "publish_authority": "none",
                },
            },
        )

    def write_cockpit_run(self, **overrides: Any) -> tuple[Path, str]:
        payload: dict[str, Any] = {
            "schema_version": "0.2",
            "kind": "speculoos.cockpit-run",
            "run_id": "reprise-validation-one",
            "attempt": 1,
            "started_at": "2026-07-17T00:00:00.000Z",
            "completed_at": "2026-07-17T00:00:01.000Z",
            "status": "succeeded",
            "resumable": False,
            "allowed_paths": ["src/speculoos/reprise.py"],
            "changed_files": ["src/speculoos/reprise.py"],
            "command": [
                ".venv/bin/python",
                "-m",
                "unittest",
                "tests.test_reprise",
                "-q",
            ],
            "duration_ms": 1000,
            "executor": "local-command",
            "exit_code": 0,
            "out_of_scope_files": [],
            "start_error": "",
            "stderr_file": "stderr.txt",
            "stdout_file": "stdout.txt",
            "task": "pr-202-epingles-fil-ariane-status",
            "timed_out": False,
            "timeout_seconds": 120,
            "worker_may_merge": False,
            "worker_may_publish": False,
            "worker_output_role": "evidence",
        }
        payload.update(overrides)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "run.json"
        raw = (json.dumps(payload, sort_keys=True) + "\n").encode()
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    def commit_runtime_fixtures(self, repo: Path, path: Path) -> None:
        self.write_compagnonnage(repo)
        git(repo, "add", str(path.relative_to(repo)), ".speculoos/compagnonnage.yaml")
        git(repo, "commit", "-m", "add reprise runtime fixtures")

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
            "artifact_file": str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path),
            "selected_findings": ["missing-guard"],
            "target_branch": "speculoos/reprise/missing-guard",
            "target_head_sha": "c" * 40,
            "validations": [".venv/bin/python -m unittest tests.test_reprise -q"],
            "evidence_refs": ["tmp/speculoos/reprise/pr-206/validation.json"],
            "outcome": "resolved",
            "json": True,
        }
        defaults.update(overrides)
        if (
            "evidence_refs" not in overrides
            and defaults.get("run_evidence")
            and isinstance(defaults.get("private_ref"), str)
            and defaults["private_ref"].startswith("openclaw-private://")
        ):
            defaults["evidence_refs"] = [defaults["private_ref"]]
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
        self.assertEqual(plan["policy"]["fix_role_binding"]["role"], "fix_model")
        self.assertEqual(plan["policy"]["fix_role_binding"]["model"]["variant"], "standard")
        self.assertFalse(plan["policy"]["fix_role_binding"]["model"]["fast"])
        self.assertEqual(plan["policy"]["fix_role_binding"]["session_backend"], "tmux")
        self.assertEqual(len(plan["policy"]["fix_role_binding"]["sha256"]), 64)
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
        self.assertEqual(apply_guard["policy"]["fix_role_binding"]["role"], "fix_model")
        self.assertEqual(apply_guard["policy"]["fix_role_binding"]["session_backend"], "tmux")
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
        self.assertEqual(
            [
                (check["name"], check["status"])
                for check in report["checks"]
                if check["name"] in {"write_boundary", "no_write_boundary"}
            ],
            [("no_write_boundary", "passed")],
        )

    def test_reprise_verify_proposes_compagnonnage_bound_fil_ariane_entry(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        target_head_sha = git_text(repo, "rev-parse", "HEAD")

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        runtime = report["runtime_evidence"]
        self.assertEqual(runtime["status"], "planned")
        self.assertTrue(runtime["compagnonnage"]["verified"])
        self.assertEqual(runtime["compagnonnage"]["compagnon"], "local-command")
        self.assertEqual(runtime["compagnonnage"]["mode"], "validation")
        self.assertEqual(
            [
                (check["name"], check["status"])
                for check in report["checks"]
                if check["name"] in {"write_boundary", "no_write_boundary"}
            ],
            [("no_write_boundary", "passed")],
        )
        entry = runtime["fil_ariane"]["proposed_entry"]
        self.assertEqual(entry["id"], "reprise-verify-reprise-validation-one")
        transition = entry["reprise_verify"]
        self.assertEqual(transition["workflow_transition"], "reprise-verify")
        self.assertEqual(transition["finding_ids"], ["missing-guard"])
        self.assertEqual(transition["requested_outcome"], "resolved")
        self.assertEqual(transition["target_head_sha"], target_head_sha)
        self.assertEqual(transition["compagnon"], "local-command")
        self.assertEqual(transition["mode"], "validation")
        self.assertEqual(transition["evidence_ref"], entry["ref"])
        self.assertEqual(
            transition["validation_sha256"],
            runtime["compagnonnage"]["command_sha256"],
        )
        self.assertFalse(runtime["fil_ariane"]["applied"])
        self.assertFalse((repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists())
        rendered = json.dumps(report, sort_keys=True)
        self.assertNotIn(str(evidence), rendered)
        self.assertNotIn("private-token", rendered)
        self.assertNotIn("/private/run-validation.py", rendered)

    def test_reprise_runtime_evidence_must_match_exact_declared_validation(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run(command=["true"])
        target_head_sha = git_text(repo, "rev-parse", "HEAD")

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn(
            "cockpit-run evidence command does not match declared Reprise validation",
            report["blockers"],
        )
        self.assertIsNone(report["runtime_evidence"]["fil_ariane"])
        self.assertFalse(
            (repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists()
        )
        self.assertNotIn("command", report["runtime_evidence"]["compagnonnage"])
        self.assertNotIn('"command": ["true"]', json.dumps(report, sort_keys=True))

    def test_reprise_runtime_report_redacts_validation_argv_and_rejected_evidence_ref(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            self.epingles_payload(),
        )
        self.commit_runtime_fixtures(repo, path)
        sensitive_marker = "synthetic-sensitive-value-r288"
        command = [
            ".venv/bin/python",
            "-m",
            "unittest",
            "tests.test_reprise",
            "-q",
            "--token",
            sensitive_marker,
        ]
        evidence, digest = self.write_cockpit_run(command=command)
        private_ref = (
            "openclaw-private://runs/speculoos/pr-202/reprise-validation-one"
        )

        success_code, success_report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            validations=[" ".join(command)],
            evidence_refs=[private_ref],
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref=private_ref,
        )

        self.assertEqual(success_code, 0)
        rendered_success = json.dumps(success_report, sort_keys=True)
        self.assertNotIn(sensitive_marker, rendered_success)
        public_evidence = success_report["reprise_verification"]["evidence"]
        self.assertEqual(public_evidence["validation_count"], 1)
        self.assertNotIn("validation", public_evidence)
        self.assertEqual(public_evidence["evidence_refs"], [private_ref])

        leaked_ref = "/home/alice/private/reprise-run.json"
        blocked_code, blocked_report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            validations=[" ".join(command)],
            evidence_refs=[leaked_ref],
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref=private_ref,
        )

        self.assertEqual(blocked_code, 1)
        self.assertNotIn(leaked_ref, json.dumps(blocked_report, sort_keys=True))
        self.assertEqual(
            blocked_report["reprise_verification"]["evidence"]["evidence_refs"],
            [],
        )

    def test_reprise_runtime_report_redacts_malformed_private_reference(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            self.epingles_payload(),
        )
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        malformed = "openclaw-private://runs/../private-ref-sensitive-r288"

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            evidence_refs=[malformed],
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref=malformed,
        )

        rendered = json.dumps(report, sort_keys=True)
        self.assertEqual(exit_code, 1)
        self.assertEqual(
            report["reprise_verification"]["evidence"]["evidence_refs"],
            [],
        )
        self.assertIsNone(report["runtime_evidence"]["fil_ariane"])
        self.assertNotIn(malformed, rendered)
        self.assertNotIn("private-ref-sensitive-r288", rendered)

    def test_reprise_runtime_report_redacts_non_private_runtime_reference(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            self.epingles_payload(),
        )
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        rejected = "https://example.invalid/evidence/private-ref-synthetic-r288"

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            evidence_refs=[rejected],
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref=rejected,
        )

        rendered = json.dumps(report, sort_keys=True)
        self.assertEqual(exit_code, 1)
        self.assertTrue(
            {
                "Reprise runtime verification blocked",
                "reprise verify runtime private reference must use a sanitized openclaw-private:// alias",
            }
            & set(report["blockers"])
        )
        self.assertIn(
            ("reprise_runtime_private_ref", "blocked"),
            {(check["name"], check["status"]) for check in report["checks"]},
        )
        self.assertEqual(
            report["reprise_verification"]["evidence"]["evidence_refs"],
            [],
        )
        self.assertNotIn(rejected, rendered)
        self.assertNotIn("private-ref-synthetic-r288", rendered)

    def test_reprise_runtime_report_redacts_outer_private_values(self) -> None:
        repo = self.make_repo()
        payload = self.epingles_payload()
        leaked_artifact_id = "/home/alice/private/artifact-r288"
        leaked_finding_id = "/home/alice/private/select-r288"
        payload["id"] = leaked_artifact_id
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            payload,
        )
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        private_ref = "openclaw-private://runs/speculoos/pr-202/reprise-validation-one"

        exit_code, report = self.run_verify(
            repo,
            path,
            selected_findings=[leaked_finding_id],
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref=private_ref,
        )

        rendered = json.dumps(report, sort_keys=True)
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["repo"], ".")
        self.assertNotIn("repo_root", report["facts"])
        self.assertIsNone(report["reprise_verification"]["source_epingles"]["id"])
        self.assertNotIn(str(repo), rendered)
        self.assertNotIn(leaked_artifact_id, rendered)
        self.assertNotIn(leaked_finding_id, rendered)

    def test_git_context_discovery_resolves_pair_in_one_process(self) -> None:
        repo = self.make_repo()

        with mock.patch(
            "speculoos.git_safety.subprocess.run",
            wraps=subprocess.run,
        ) as run:
            context, error = git_safety_module.discover_git_context(repo)

        self.assertIsNone(error)
        self.assertIsNotNone(context)
        first_argv = run.call_args_list[0].args[0]
        self.assertIn("--show-toplevel", first_argv)
        self.assertIn("--absolute-git-dir", first_argv)
        self.assertEqual(first_argv[-2:], ["--show-toplevel", "--absolute-git-dir"])

    def test_runtime_epingles_parent_swap_is_rejected(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            self.epingles_payload(),
        )
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        original_parent = path.parent
        displaced_parent = original_parent.with_name("epingles-before-swap")
        real_parent_match = reprise_module._epingles_parent_matches_path
        swapped = False

        def swap_parent(candidate: Path, descriptor: int) -> bool:
            nonlocal swapped
            if not swapped:
                swapped = True
                original_parent.rename(displaced_parent)
                original_parent.mkdir()
                path.write_text("not the committed artifact\n", encoding="utf-8")
            return real_parent_match(candidate, descriptor)

        with mock.patch(
            "speculoos.reprise._epingles_parent_matches_path",
            side_effect=swap_parent,
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=git_text(repo, "rev-parse", "HEAD"),
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref=(
                    "openclaw-private://runs/speculoos/pr-202/"
                    "reprise-validation-one"
                ),
            )

        self.assertTrue(swapped)
        self.assertEqual(exit_code, 1)
        self.assertIn(
            "bounded regular Épingles artifact with no symlink components",
            " ".join(report["blockers"]),
        )

    def test_transition_only_reprise_rejects_invalid_utf8_and_symlink(self) -> None:
        repo = self.make_repo()
        invalid = repo / ".speculoos/epingles/invalid.yaml"
        invalid.parent.mkdir(parents=True, exist_ok=True)
        invalid.write_bytes(b"\xff\xfe\x00")

        invalid_code, invalid_report = self.run_verify(repo, invalid)

        self.assertEqual(invalid_code, 1)
        self.assertIn("valid UTF-8", " ".join(invalid_report["blockers"]))

        target = repo / ".speculoos/epingles/target.yaml"
        target.write_text(yaml.safe_dump(self.epingles_payload()), encoding="utf-8")
        linked = repo / ".speculoos/epingles/linked.yaml"
        try:
            linked.symlink_to(target.name)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are unavailable on this platform")

        linked_code, linked_report = self.run_verify(repo, linked)

        self.assertEqual(linked_code, 1)
        self.assertIn(
            "without symlink components",
            " ".join(linked_report["blockers"]),
        )

    def test_reprise_runtime_requires_exactly_one_matching_private_reference(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            self.epingles_payload(),
        )
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        private_ref = "openclaw-private://runs/speculoos/pr-202/reprise-validation-one"
        other_ref = "openclaw-private://runs/speculoos/pr-202/reprise-validation-two"

        for evidence_refs in ([private_ref, private_ref], [private_ref, other_ref]):
            with self.subTest(evidence_refs=evidence_refs):
                exit_code, report = self.run_verify(
                    repo,
                    path,
                    target_head_sha=git_text(repo, "rev-parse", "HEAD"),
                    evidence_refs=evidence_refs,
                    run_evidence=str(evidence),
                    expected_sha256=digest,
                    private_ref=private_ref,
                )

                self.assertEqual(exit_code, 1)
                self.assertIn(
                    "reprise verify runtime private reference must match exactly "
                    "one declared private --evidence-ref",
                    report["blockers"],
                )
                self.assertIsNone(report["runtime_evidence"]["compagnonnage"])

    def test_reprise_runtime_evidence_blocks_multiple_declared_validations(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            validations=[
                ".venv/bin/python -m unittest tests.test_reprise -q",
                ".venv/bin/python -m unittest tests.test_fil_ariane -q",
            ],
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        )

        self.assertEqual(exit_code, 1)
        self.assertIn(
            "reprise verify runtime evidence needs exactly one --validation per cockpit run",
            report["blockers"],
        )
        self.assertIsNone(report["runtime_evidence"]["compagnonnage"])

    def test_reprise_runtime_validation_uses_cockpit_shell_quoting_semantics(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            validations=[
                ".venv/bin/python -m unittest 'tests.test_reprise' -q"
            ],
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["runtime_evidence"]["status"], "planned")
        self.assertIsNotNone(
            report["runtime_evidence"]["compagnonnage"]["command_sha256"]
        )

    def test_reprise_runtime_status_is_bound_to_requested_outcome(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        failed_evidence, failed_digest = self.write_cockpit_run(
            status="failed",
            resumable=True,
            exit_code=1,
        )
        private_ref = "openclaw-private://runs/speculoos/pr-202/reprise-validation-one"

        failed_code, failed_report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            outcome="still-failing",
            run_evidence=str(failed_evidence),
            expected_sha256=failed_digest,
            private_ref=private_ref,
        )

        self.assertEqual(failed_code, 0)
        failed_entry = failed_report["runtime_evidence"]["fil_ariane"]["proposed_entry"]
        self.assertEqual(failed_entry["run_status"], "failed")
        self.assertEqual(
            failed_entry["reprise_verify"]["requested_outcome"],
            "still-failing",
        )

        succeeded_evidence, succeeded_digest = self.write_cockpit_run()
        succeeded_code, succeeded_report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            outcome="still-failing",
            run_evidence=str(succeeded_evidence),
            expected_sha256=succeeded_digest,
            private_ref=private_ref,
        )
        self.assertEqual(succeeded_code, 1)
        self.assertIn(
            "terminal status conflicts with requested outcome",
            " ".join(succeeded_report["blockers"]),
        )

    def test_reprise_runtime_git_calls_ignore_ambient_repository_overrides(self) -> None:
        repo = self.make_repo()
        other = self.make_repo()
        git(other, "commit", "--allow-empty", "-m", "other repository head")
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        target_head_sha = git_text(repo, "rev-parse", "HEAD")
        other_head = git_text(other, "rev-parse", "HEAD")
        self.assertNotEqual(target_head_sha, other_head)

        injected = {
            "GIT_DIR": str(other / ".git"),
            "GIT_WORK_TREE": str(other),
            "GIT_INDEX_FILE": str(other / ".git/index"),
            "GIT_OBJECT_DIRECTORY": str(other / ".git/objects"),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.worktree",
            "GIT_CONFIG_VALUE_0": str(other),
        }
        with mock.patch.dict(os.environ, injected, clear=False):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=target_head_sha,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                confirm_fil_ariane=True,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "recorded")
        self.assertEqual(report["facts"]["head"], target_head_sha[:7])
        self.assertTrue(
            (repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").is_file()
        )
        self.assertFalse((other / ".speculoos/fil-ariane").exists())

    def test_reprise_verify_explicitly_records_only_sanitized_fil_ariane_entry(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        target_head_sha = git_text(repo, "rev-parse", "HEAD")

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "recorded")
        self.assertEqual(report["runtime_evidence"]["status"], "recorded")
        self.assertTrue(report["runtime_evidence"]["fil_ariane"]["applied"])
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        payload = yaml.safe_load(trail_path.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["trail"]), 1)
        entry = payload["trail"][0]
        self.assertEqual(entry["reprise_verify"]["workflow_transition"], "reprise-verify")
        self.assertEqual(entry["sha256"], digest)
        self.assertEqual(
            entry["ref"],
            "openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        )
        committed = trail_path.read_text(encoding="utf-8")
        self.assertNotIn(str(evidence), committed)
        self.assertNotIn("private-token", committed)
        self.assertNotIn("/private/run-validation.py", committed)

    def test_reprise_verify_accepts_absolute_in_repo_committed_epingles_for_runtime(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        target_head_sha = git_text(repo, "rev-parse", "HEAD")

        exit_code, report = self.run_verify(
            repo,
            path.resolve(),
            target_head_sha=target_head_sha,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["runtime_evidence"]["status"], "planned")
        exact_head_check = next(
            check
            for check in report["checks"]
            if check["name"] == "reprise_runtime_epingles_exact_head"
        )
        self.assertEqual(exact_head_check["status"], "passed")

    def test_reprise_verify_blocks_external_epingles_before_confirmed_write(self) -> None:
        repo = self.make_repo()
        config = self.write_compagnonnage(repo)
        git(repo, "add", str(config.relative_to(repo)))
        git(repo, "commit", "-m", "add compagnonnage config")
        external_temp = tempfile.TemporaryDirectory()
        self.addCleanup(external_temp.cleanup)
        external = Path(external_temp.name) / "outside-epingles.yaml"
        external.write_text(yaml.safe_dump(self.epingles_payload(), sort_keys=False), encoding="utf-8")
        evidence, digest = self.write_cockpit_run()

        exit_code, report = self.run_verify(
            repo,
            external,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn(
            "requires a regular Épingles artifact inside the repository with no symlink components",
            " ".join(report["blockers"]),
        )
        self.assertEqual(report["facts"]["epingles_file"], "external")
        self.assertNotIn(str(external), json.dumps(report, sort_keys=True))
        self.assertFalse(
            (repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists()
        )

    def test_reprise_verify_blocks_untracked_or_modified_epingles_before_write(self) -> None:
        for scenario in ("untracked", "modified"):
            with self.subTest(scenario=scenario):
                repo = self.make_repo()
                path = self.write_artifact(
                    repo,
                    ".speculoos/epingles/pr-202.yaml",
                    self.epingles_payload(),
                )
                config = self.write_compagnonnage(repo)
                if scenario == "modified":
                    git(repo, "add", str(path.relative_to(repo)), str(config.relative_to(repo)))
                    git(repo, "commit", "-m", "add runtime fixtures")
                    path.write_text(path.read_text(encoding="utf-8") + "# modified\n", encoding="utf-8")
                else:
                    git(repo, "add", str(config.relative_to(repo)))
                    git(repo, "commit", "-m", "add compagnonnage config")
                evidence, digest = self.write_cockpit_run()
                trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"

                exit_code, report = self.run_verify(
                    repo,
                    path,
                    target_head_sha=git_text(repo, "rev-parse", "HEAD"),
                    run_evidence=str(evidence),
                    expected_sha256=digest,
                    private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                    confirm_fil_ariane=True,
                )

                self.assertEqual(exit_code, 1)
                blockers = " ".join(report["blockers"])
                if scenario == "untracked":
                    self.assertIn("committed as a regular file at exact repository HEAD", blockers)
                else:
                    self.assertIn("Épingles bytes matching exact repository HEAD", blockers)
                self.assertFalse(trail_path.exists())

    def test_reprise_verify_blocks_traversing_symlinked_and_non_regular_epingles(self) -> None:
        for scenario in ("traversing", "symlinked", "non_regular"):
            with self.subTest(scenario=scenario):
                repo = self.make_repo()
                config = self.write_compagnonnage(repo)
                committed_path = self.write_artifact(
                    repo,
                    ".speculoos/epingles/pr-202.yaml",
                    self.epingles_payload(),
                )
                git(repo, "add", str(config.relative_to(repo)), str(committed_path.relative_to(repo)))
                git(repo, "commit", "-m", "add runtime fixtures")
                if scenario == "traversing":
                    external_temp = tempfile.TemporaryDirectory(dir=repo.parent)
                    self.addCleanup(external_temp.cleanup)
                    external = Path(external_temp.name) / "outside-epingles.yaml"
                    external.write_text(
                        yaml.safe_dump(self.epingles_payload(), sort_keys=False),
                        encoding="utf-8",
                    )
                    path = (
                        repo
                        / ".speculoos"
                        / "epingles"
                        / ".."
                        / ".."
                        / ".."
                        / Path(external_temp.name).name
                        / external.name
                    )
                elif scenario == "symlinked":
                    alias = repo / ".speculoos" / "epingles-link"
                    alias.symlink_to(repo / ".speculoos" / "epingles", target_is_directory=True)
                    path = alias / committed_path.name
                else:
                    path = repo / ".speculoos" / "epingles-directory.yaml"
                    path.mkdir()
                evidence, digest = self.write_cockpit_run()
                trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"

                exit_code, report = self.run_verify(
                    repo,
                    path,
                    target_head_sha=git_text(repo, "rev-parse", "HEAD"),
                    run_evidence=str(evidence),
                    expected_sha256=digest,
                    private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                    confirm_fil_ariane=True,
                )

                self.assertEqual(exit_code, 1)
                self.assertIn(
                    "requires a regular Épingles artifact inside the repository with no symlink components",
                    " ".join(report["blockers"]),
                )
                if scenario == "traversing":
                    self.assertEqual(report["facts"]["epingles_file"], "external")
                    self.assertNotIn(str(external), json.dumps(report, sort_keys=True))
                self.assertFalse(trail_path.exists())

    def test_reprise_verify_blocks_oversized_committed_epingles_before_read_or_write(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        with path.open("a", encoding="utf-8") as handle:
            handle.write("#" + ("x" * 1_048_576) + "\n")
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=git_text(repo, "rev-parse", "HEAD"),
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("not exceeding the 1 MiB input limit", " ".join(report["blockers"]))
        self.assertFalse(
            (repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists()
        )

    def test_reprise_verify_ignores_git_replacement_objects_for_exact_head_source(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        original_head = git_text(repo, "rev-parse", "HEAD")
        parent = git_text(repo, "rev-parse", f"{original_head}^")

        replacement_payload = self.epingles_payload()
        replacement_payload["findings"][0]["summary"] = "Replacement-only Épingles content."
        path.write_text(yaml.safe_dump(replacement_payload, sort_keys=False), encoding="utf-8")
        git(repo, "add", str(path.relative_to(repo)))
        replacement_tree = git_text(repo, "write-tree")
        replacement_commit = subprocess.run(
            ["git", "-C", str(repo), "commit-tree", replacement_tree, "-p", parent],
            check=True,
            input="replacement commit\n",
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        git(repo, "replace", original_head, replacement_commit)
        self.assertEqual(git_text(repo, "status", "--porcelain"), "")
        evidence, digest = self.write_cockpit_run()
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha=original_head,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("Épingles bytes matching exact repository HEAD", " ".join(report["blockers"]))
        self.assertFalse(trail_path.exists())

    def test_reprise_verify_blocks_head_change_before_confirmed_write(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        captured_head = git_text(repo, "rev-parse", "HEAD")

        with mock.patch(
            "speculoos.fil_ariane._exact_repo_head",
            return_value="d" * 40,
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=captured_head,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                confirm_fil_ariane=True,
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("repository HEAD changed before Fil d'Ariane write", " ".join(report["blockers"]))
        self.assertFalse(
            (repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists()
        )

    def test_head_change_preserves_failed_temp_instead_of_unlinking_by_name(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        captured_head = git_text(repo, "rev-parse", "HEAD")
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        real_fsync = os.fsync
        advanced_head = False

        def advance_head_during_fsync(descriptor: int) -> None:
            nonlocal advanced_head
            real_fsync(descriptor)
            if not advanced_head and stat.S_ISREG(os.fstat(descriptor).st_mode):
                advanced_head = True
                git(repo, "commit", "--allow-empty", "-m", "advance HEAD during trail fsync")

        with mock.patch(
            "speculoos.fil_ariane.os.fsync",
            side_effect=advance_head_during_fsync,
        ), mock.patch(
            "speculoos.fil_ariane.os.unlink",
            side_effect=AssertionError("failed temp must not be unlinked by name"),
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=captured_head,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                confirm_fil_ariane=True,
            )

        self.assertTrue(advanced_head)
        self.assertNotEqual(git_text(repo, "rev-parse", "HEAD"), captured_head)
        self.assertEqual(exit_code, 1)
        self.assertIn("repository HEAD changed before Fil d'Ariane write", report["blockers"])
        self.assertEqual(
            report["runtime_evidence"]["fil_ariane"]["write_state"],
            "not_applied",
        )
        self.assertEqual(
            report["runtime_evidence"]["fil_ariane"]["temporary_residue"],
            "preserved",
        )
        self.assertFalse(
            any(
                check["status"] == "passed"
                and check["name"] in {"write_boundary", "no_write_boundary"}
                for check in report["checks"]
            )
        )
        self.assertIn(
            ("write_boundary", "blocked"),
            {(check["name"], check["status"]) for check in report["checks"]},
        )
        self.assertFalse(trail_path.exists())
        residues = list(trail_path.parent.glob(f".{trail_path.name}.*.tmp"))
        self.assertEqual(len(residues), 1)
        self.assertTrue(residues[0].is_file())
        self.assertNotIn("private-segment", residues[0].read_text(encoding="utf-8"))

    def test_reprise_verify_holds_exact_head_lock_through_replacement(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        captured_head = git_text(repo, "rev-parse", "HEAD")
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        real_rename = fil_ariane_module._atomic_artifact_rename
        head_change_attempted = False

        def attempt_head_change_during_replace(*args: Any, **kwargs: Any) -> None:
            nonlocal head_change_attempted
            head_change_attempted = True
            attempted_commit = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "commit",
                    "--allow-empty",
                    "-m",
                    "attempt HEAD advance during trail replacement",
                ],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertNotEqual(attempted_commit.returncode, 0)
            real_rename(*args, **kwargs)

        with mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=attempt_head_change_during_replace,
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=captured_head,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                confirm_fil_ariane=True,
            )

        self.assertTrue(head_change_attempted)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "recorded")
        self.assertEqual(git_text(repo, "rev-parse", "HEAD"), captured_head)
        self.assertTrue(trail_path.is_file())
        self.assertEqual(list(trail_path.parent.glob(f".{trail_path.name}.*.tmp")), [])

    def test_reprise_verify_holds_head_symbolic_ref_lock_through_replacement(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/epingles/pr-202.yaml",
            self.epingles_payload(),
        )
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        captured_head = git_text(repo, "rev-parse", "HEAD")
        captured_branch = git_text(repo, "symbolic-ref", "--short", "HEAD")
        git(repo, "branch", "retarget-during-write")
        trail_path = (
            repo
            / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        )
        real_rename = fil_ariane_module._atomic_artifact_rename
        retarget_attempted = False

        def attempt_head_retarget_during_replace(*args: Any, **kwargs: Any) -> None:
            nonlocal retarget_attempted
            retarget_attempted = True
            attempted_retarget = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "symbolic-ref",
                    "HEAD",
                    "refs/heads/retarget-during-write",
                ],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertNotEqual(attempted_retarget.returncode, 0)
            real_rename(*args, **kwargs)

        with mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=attempt_head_retarget_during_replace,
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=captured_head,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref=(
                    "openclaw-private://runs/speculoos/pr-202/"
                    "reprise-validation-one"
                ),
                confirm_fil_ariane=True,
            )

        self.assertTrue(retarget_attempted)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "recorded")
        self.assertEqual(git_text(repo, "rev-parse", "HEAD"), captured_head)
        self.assertEqual(
            git_text(repo, "symbolic-ref", "--short", "HEAD"),
            captured_branch,
        )
        self.assertTrue(trail_path.is_file())
        self.assertEqual(list(trail_path.parent.glob(f".{trail_path.name}.*.tmp")), [])

    def test_reprise_verify_marks_indeterminate_when_exact_head_lock_process_exits(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        captured_head = git_text(repo, "rev-parse", "HEAD")
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        real_popen = subprocess.Popen
        real_rename = fil_ariane_module._atomic_artifact_rename
        holder: dict[str, subprocess.Popen[str]] = {}
        interrupted = False

        def capture_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[str]:
            process = real_popen(*args, **kwargs)
            holder["process"] = process
            return process

        def lose_lock_then_replace(*args: Any, **kwargs: Any) -> None:
            nonlocal interrupted
            if not interrupted:
                interrupted = True
                process = holder["process"]
                process.terminate()
                process.wait(timeout=5)
                git(repo, "commit", "--allow-empty", "-m", "advance after lock loss")
            real_rename(*args, **kwargs)

        with (
            mock.patch(
                "speculoos.fil_ariane.subprocess.Popen",
                side_effect=capture_popen,
            ),
            mock.patch(
                "speculoos.fil_ariane._atomic_artifact_rename",
                side_effect=lose_lock_then_replace,
            ),
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=captured_head,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                confirm_fil_ariane=True,
            )

        self.assertTrue(interrupted)
        self.assertNotEqual(git_text(repo, "rev-parse", "HEAD"), captured_head)
        self.assertEqual(exit_code, 1)
        self.assertEqual(
            report["runtime_evidence"]["fil_ariane"]["write_state"],
            "indeterminate",
        )
        self.assertIn(
            "Fil d'Ariane artifact write is indeterminate after replacement",
            report["blockers"],
        )
        self.assertTrue(trail_path.is_file())
        self.assertEqual(list(trail_path.parent.glob(f".{trail_path.name}.*.tmp")), [])
        self.assertEqual(list(trail_path.parent.glob(f".{trail_path.name}.*.rollback")), [])
        self.assertFalse(
            any(
                check["status"] == "passed"
                and check["name"] in {"write_boundary", "no_write_boundary"}
                for check in report["checks"]
            )
        )
        self.assertIn(
            ("write_boundary", "blocked"),
            {(check["name"], check["status"]) for check in report["checks"]},
        )

    def test_reprise_verify_marks_indeterminate_when_exact_head_abort_fails(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        captured_head = git_text(repo, "rev-parse", "HEAD")
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        fake_git = repo.parent / "failing-update-ref"
        fake_git.write_text(
            """#!/usr/bin/env python3
import sys
for raw in sys.stdin:
    command = raw.strip().split(" ", 1)[0]
    if command == "start":
        print("start: ok", flush=True)
    elif command == "prepare":
        print("prepare: ok", flush=True)
    elif command == "abort":
        raise SystemExit(7)
""",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        real_popen = subprocess.Popen
        holder: dict[str, subprocess.Popen[str]] = {}

        def fail_abort(*args: Any, **kwargs: Any) -> subprocess.Popen[str]:
            command = args[0] if args else kwargs.get("args")
            if isinstance(command, list) and "update-ref" in command:
                process = real_popen([str(fake_git)], **kwargs)
                holder["process"] = process
                return process
            return real_popen(*args, **kwargs)

        with mock.patch(
            "speculoos.fil_ariane.subprocess.Popen",
            side_effect=fail_abort,
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=captured_head,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
                confirm_fil_ariane=True,
            )

        self.assertEqual(holder["process"].returncode, 7)
        self.assertEqual(exit_code, 1)
        self.assertEqual(
            report["runtime_evidence"]["fil_ariane"]["write_state"],
            "indeterminate",
        )
        self.assertIn(
            "Fil d'Ariane artifact write is indeterminate after replacement",
            report["blockers"],
        )
        self.assertTrue(trail_path.is_file())
        self.assertEqual(list(trail_path.parent.glob(f".{trail_path.name}.*.tmp")), [])
        self.assertEqual(list(trail_path.parent.glob(f".{trail_path.name}.*.rollback")), [])

    def test_exact_head_abort_failure_leaves_new_destination_indeterminate(self) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        destination = output / "trail.yaml"
        destination.write_text("old trail\n", encoding="utf-8")
        (output / "pending.tmp").write_text("new trail\n", encoding="utf-8")
        fake_git = repo.parent / "failing-existing-update-ref"
        fake_git.write_text(
            """#!/usr/bin/env python3
import sys
for raw in sys.stdin:
    command = raw.strip().split(" ", 1)[0]
    if command == "start":
        print("start: ok", flush=True)
    elif command == "prepare":
        print("prepare: ok", flush=True)
    elif command == "abort":
        raise SystemExit(9)
""",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        real_popen = subprocess.Popen

        def fail_abort(*args: Any, **kwargs: Any) -> subprocess.Popen[str]:
            command = args[0] if args else kwargs.get("args")
            if isinstance(command, list) and "update-ref" in command:
                return real_popen([str(fake_git)], **kwargs)
            return real_popen(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane.subprocess.Popen",
                    side_effect=fail_abort,
                ),
                self.assertRaises(
                    fil_ariane_module._ArtifactWriteIndeterminate,
                ) as raised,
            ):
                fil_ariane_module._replace_with_exact_head_lock(
                    repo,
                    destination,
                    parent,
                    "pending.tmp",
                    destination.name,
                    "a" * 40,
                )
        finally:
            os.close(parent)

        self.assertEqual(destination.read_text(encoding="utf-8"), "new trail\n")
        self.assertEqual(
            (output / "pending.tmp").read_text(encoding="utf-8"),
            "old trail\n",
        )
        self.assertEqual(
            getattr(raised.exception, "fil_ariane_temp_residue", None),
            "displaced_preserved",
        )
        self.assertEqual(list(output.glob(f".{destination.name}.*.rollback")), [])

    def test_timed_out_cleanup_gracefully_releases_real_git_ref_locks(self) -> None:
        repo = self.make_repo()
        captured_head = git_text(repo, "rev-parse", "HEAD")
        process = subprocess.Popen(
            ["git", "-C", str(repo), "update-ref", "--stdin"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            bufsize=0,
            start_new_session=True,
        )
        try:
            self.assertIsNotNone(process.stdin)
            self.assertIsNotNone(process.stdout)
            process.stdin.write(
                f"start\nverify HEAD {captured_head}\nprepare\n".encode("ascii")
            )
            process.stdin.flush()
            self.assertEqual(process.stdout.readline(), b"start: ok\n")
            self.assertEqual(process.stdout.readline(), b"prepare: ok\n")
            git_dir = repo / ".git"
            self.assertTrue((git_dir / "HEAD.lock").is_file())
            self.assertTrue((git_dir / "refs/heads/dev.lock").is_file())

            fil_ariane_module._wait_or_stop_git_process(
                process,
                force_group_cleanup=True,
                deadline=time.monotonic() - 1.0,
            )

            self.assertIsNotNone(process.poll())
            self.assertFalse((git_dir / "HEAD.lock").exists())
            self.assertFalse((git_dir / "refs/heads/dev.lock").exists())
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=1)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()

    def test_unreaped_git_process_keeps_truthful_returncode_and_starts_reaper(
        self,
    ) -> None:
        process = mock.Mock()
        process.pid = 424242
        process.returncode = None
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired(
            cmd="git update-ref",
            timeout=0.0,
        )

        with (
            mock.patch(
                "speculoos.fil_ariane.GIT_PROCESS_CLEANUP_GRACE_SECONDS",
                0.0,
            ),
            mock.patch("speculoos.fil_ariane._signal_git_process_group"),
            mock.patch(
                "speculoos.fil_ariane._start_git_process_reaper"
            ) as start_reaper,
        ):
            cleanup_confirmed = fil_ariane_module._wait_or_stop_git_process(
                process,
                force_group_cleanup=True,
                deadline=time.monotonic() - 1.0,
            )

        self.assertFalse(cleanup_confirmed)
        self.assertIsNone(process.returncode)
        start_reaper.assert_called_once_with(process)

    def test_exact_head_abort_timeout_leaves_replacement_indeterminate(self) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        (output / "pending.tmp").write_text("new trail\n", encoding="utf-8")
        fake_git = repo.parent / "hanging-update-ref"
        fake_git.write_text(
            """#!/usr/bin/env python3
import sys
import time
for raw in sys.stdin:
    command = raw.strip().split(" ", 1)[0]
    if command == "start":
        print("start: ok", flush=True)
    elif command == "prepare":
        print("prepare: ok", flush=True)
    elif command == "abort":
        time.sleep(60)
""",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        real_popen = subprocess.Popen

        def hang_on_abort(*args: Any, **kwargs: Any) -> subprocess.Popen[str]:
            command = args[0] if args else kwargs.get("args")
            if isinstance(command, list) and "update-ref" in command:
                return real_popen([str(fake_git)], **kwargs)
            return real_popen(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane.subprocess.Popen",
                    side_effect=hang_on_abort,
                ),
                mock.patch(
                    "speculoos.fil_ariane.GIT_TRANSACTION_TIMEOUT_SECONDS",
                    0.05,
                ),
                self.assertRaises(
                    fil_ariane_module._ArtifactWriteIndeterminate,
                ),
            ):
                fil_ariane_module._replace_with_exact_head_lock(
                    repo,
                    output / "trail.yaml",
                    parent,
                    "pending.tmp",
                    "trail.yaml",
                    "a" * 40,
                )
        finally:
            os.close(parent)

        self.assertEqual(
            (output / "trail.yaml").read_text(encoding="utf-8"),
            "new trail\n",
        )
        self.assertFalse((output / "pending.tmp").exists())
        self.assertEqual(list(output.glob(".trail.yaml.*.rollback")), [])

    def test_exact_head_abort_ack_with_nonzero_exit_is_indeterminate(self) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        (output / "pending.tmp").write_text("new trail\n", encoding="utf-8")
        fake_git = repo.parent / "nonzero-after-abort-update-ref"
        fake_git.write_text(
            """#!/usr/bin/env python3
import sys
for raw in sys.stdin:
    command = raw.strip().split(" ", 1)[0]
    if command == "start":
        print("start: ok", flush=True)
    elif command == "prepare":
        print("prepare: ok", flush=True)
    elif command == "abort":
        print("abort: ok", flush=True)
        raise SystemExit(11)
""",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        real_popen = subprocess.Popen

        def nonzero_after_abort(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
            command = args[0] if args else kwargs.get("args")
            if isinstance(command, list) and "update-ref" in command:
                return real_popen([str(fake_git)], **kwargs)
            return real_popen(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane.subprocess.Popen",
                    side_effect=nonzero_after_abort,
                ),
                self.assertRaises(fil_ariane_module._ArtifactWriteIndeterminate),
            ):
                fil_ariane_module._replace_with_exact_head_lock(
                    repo,
                    output / "trail.yaml",
                    parent,
                    "pending.tmp",
                    "trail.yaml",
                    "a" * 40,
                )
        finally:
            os.close(parent)

        self.assertEqual((output / "trail.yaml").read_text(), "new trail\n")

    def test_exact_head_unexpected_protocol_output_is_indeterminate(self) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        (output / "pending.tmp").write_text("new trail\n", encoding="utf-8")
        fake_git = repo.parent / "extra-output-update-ref"
        fake_git.write_text(
            """#!/usr/bin/env python3
import sys
for raw in sys.stdin:
    command = raw.strip().split(" ", 1)[0]
    if command == "start":
        print("start: ok", flush=True)
    elif command == "prepare":
        print("prepare: ok", flush=True)
    elif command == "abort":
        print("abort: ok", flush=True)
        print("unexpected: output", flush=True)
        raise SystemExit(0)
""",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        real_popen = subprocess.Popen

        def extra_output(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
            command = args[0] if args else kwargs.get("args")
            if isinstance(command, list) and "update-ref" in command:
                return real_popen([str(fake_git)], **kwargs)
            return real_popen(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane.subprocess.Popen",
                    side_effect=extra_output,
                ),
                self.assertRaises(fil_ariane_module._ArtifactWriteIndeterminate),
            ):
                fil_ariane_module._replace_with_exact_head_lock(
                    repo,
                    output / "trail.yaml",
                    parent,
                    "pending.tmp",
                    "trail.yaml",
                    "a" * 40,
                )
        finally:
            os.close(parent)

        self.assertEqual((output / "trail.yaml").read_text(), "new trail\n")

    def test_exact_head_inherited_stdout_is_bounded_and_process_group_is_cleaned(self) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        (output / "pending.tmp").write_text("new trail\n", encoding="utf-8")
        fake_git = repo.parent / "inherited-stdout-update-ref"
        child_pid_file = repo.parent / "inherited-stdout-child.pid"
        fake_git.write_text(
            f"""#!/usr/bin/env python3
import os
import signal
import sys
import time
for raw in sys.stdin:
    command = raw.strip().split(" ", 1)[0]
    if command == "start":
        print("start: ok", flush=True)
    elif command == "prepare":
        print("prepare: ok", flush=True)
    elif command == "abort":
        child = os.fork()
        if child == 0:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            time.sleep(60)
            raise SystemExit(0)
        with open({str(child_pid_file)!r}, "w", encoding="utf-8") as handle:
            handle.write(str(child))
        print("abort: ok", flush=True)
        raise SystemExit(0)
""",
            encoding="utf-8",
        )
        fake_git.chmod(0o700)
        real_popen = subprocess.Popen

        def inherited_stdout(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
            command = args[0] if args else kwargs.get("args")
            if isinstance(command, list) and "update-ref" in command:
                return real_popen([str(fake_git)], **kwargs)
            return real_popen(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        started = time.monotonic()
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane.subprocess.Popen",
                    side_effect=inherited_stdout,
                ),
                mock.patch(
                    "speculoos.fil_ariane.GIT_TRANSACTION_TIMEOUT_SECONDS",
                    0.1,
                ),
                self.assertRaises(fil_ariane_module._ArtifactWriteIndeterminate),
            ):
                fil_ariane_module._replace_with_exact_head_lock(
                    repo,
                    output / "trail.yaml",
                    parent,
                    "pending.tmp",
                    "trail.yaml",
                    "a" * 40,
                )
        finally:
            os.close(parent)

        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual((output / "trail.yaml").read_text(), "new trail\n")
        child_pid = int(child_pid_file.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.01)
        else:
            self.fail("inherited-stdout descendant survived process-group cleanup")

    def test_reprise_verify_redacts_invalid_runtime_values_from_blocked_reports(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        target_head_sha = git_text(repo, "rev-parse", "HEAD")
        leaked_run_id = "/home/alice/private/run.json"
        bad_run, bad_run_digest = self.write_cockpit_run(run_id=leaked_run_id)

        run_exit, run_report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(bad_run),
            expected_sha256=bad_run_digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        )

        self.assertEqual(run_exit, 1)
        self.assertIsNone(run_report["runtime_evidence"]["compagnonnage"]["run_id"])
        self.assertNotIn(leaked_run_id, json.dumps(run_report, sort_keys=True))

        good_run, good_run_digest = self.write_cockpit_run()
        leaked_private_ref = "/home/alice/private/run.json"
        ref_exit, ref_report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(good_run),
            expected_sha256=good_run_digest,
            private_ref=leaked_private_ref,
            confirm_fil_ariane=True,
        )

        self.assertEqual(ref_exit, 1)
        self.assertIsNone(ref_report["runtime_evidence"]["fil_ariane"])
        self.assertNotIn(leaked_private_ref, json.dumps(ref_report, sort_keys=True))
        self.assertFalse(
            (repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists()
        )

    def test_reprise_verify_redacts_untrusted_compagnonnage_diagnostics(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        target_head_sha = git_text(repo, "rev-parse", "HEAD")
        leaked_value = "/home/alice/private/compagnon-config.yaml"
        untrusted_report = {
            "warnings": [f"warning from {leaked_value}"],
            "blockers": [f"Compagnon {leaked_value} is unsupported"],
            "checks": [{"name": "private", "status": "blocked", "detail": leaked_value}],
            "verification": {
                "verified": False,
                "source_kind": "speculoos.cockpit-run",
                "source_schema_version": "0.2",
                "sha256": digest,
                "run_id": leaked_value,
                "attempt": 1,
                "terminal_status": "succeeded",
                "resumable": False,
                "resume_from_run": None,
                "executor": leaked_value,
                "compagnon": leaked_value,
                "mode": "validation",
                "permission_tier": "local_command",
                "evidence_policy": {},
            },
        }

        with mock.patch(
            "speculoos.reprise.collect_compagnonnage_verify_run",
            return_value=untrusted_report,
        ):
            exit_code, report = self.run_verify(
                repo,
                path,
                target_head_sha=target_head_sha,
                run_evidence=str(evidence),
                expected_sha256=digest,
                private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("Compagnonnage runtime evidence validation failed", report["blockers"])
        self.assertIn("Compagnonnage emitted validation warnings", report["warnings"])
        self.assertIsNone(report["runtime_evidence"]["compagnonnage"]["run_id"])
        self.assertIsNone(report["runtime_evidence"]["compagnonnage"]["executor"])
        self.assertNotIn(leaked_value, json.dumps(report, sort_keys=True))

    def test_reprise_verify_runtime_correlation_inputs_are_all_or_none(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        target_head_sha = git_text(repo, "rev-parse", "HEAD")
        fields = {
            "run_evidence": str(evidence),
            "expected_sha256": digest,
            "private_ref": "openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
        }
        required_messages = {
            "run_evidence": "reprise verify runtime evidence needs --run-evidence",
            "expected_sha256": "reprise verify runtime evidence needs --expected-sha256",
            "private_ref": "reprise verify runtime evidence needs --private-ref",
        }
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"

        for mask in range(8):
            for confirm in (False, True):
                if mask == 0 and not confirm:
                    continue
                if mask == 7:
                    continue
                supplied = {
                    name: value
                    for index, (name, value) in enumerate(fields.items())
                    if mask & (1 << index)
                }
                with self.subTest(mask=mask, confirm=confirm):
                    exit_code, report = self.run_verify(
                        repo,
                        path,
                        target_head_sha=target_head_sha,
                        confirm_fil_ariane=confirm,
                        **supplied,
                    )
                    self.assertEqual(exit_code, 1)
                    blockers = " ".join(report["blockers"])
                    for name, message in required_messages.items():
                        if name not in supplied:
                            self.assertIn(message, blockers)
                    self.assertFalse(trail_path.exists())

    def test_reprise_verify_blocks_bad_or_failed_runtime_evidence_before_write(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        target_head_sha = git_text(repo, "rev-parse", "HEAD")
        evidence, _ = self.write_cockpit_run(
            status="failed",
            resumable=True,
            exit_code=1,
        )
        digest = hashlib.sha256(evidence.read_bytes()).hexdigest()

        failed_code, failed_report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )
        mismatch_code, mismatch_report = self.run_verify(
            repo,
            path,
            target_head_sha=target_head_sha,
            run_evidence=str(evidence),
            expected_sha256="0" * 64,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(failed_code, 1)
        self.assertIn(
            "terminal status conflicts with requested outcome",
            " ".join(failed_report["blockers"]),
        )
        self.assertEqual(mismatch_code, 1)
        self.assertIn("SHA-256 does not match", " ".join(mismatch_report["blockers"]))
        self.assertFalse((repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists())

    def test_reprise_verify_blocks_stale_target_head_before_write(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()

        exit_code, report = self.run_verify(
            repo,
            path,
            target_head_sha="d" * 40,
            run_evidence=str(evidence),
            expected_sha256=digest,
            private_ref="openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            confirm_fil_ariane=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn(
            "target head does not match current repository HEAD",
            " ".join(report["blockers"]),
        )
        self.assertFalse((repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml").exists())

    def test_reprise_verify_blocks_reprise_error_or_duplicate_before_write(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        self.commit_runtime_fixtures(repo, path)
        evidence, digest = self.write_cockpit_run()
        runtime_args = {
            "target_head_sha": git_text(repo, "rev-parse", "HEAD"),
            "run_evidence": str(evidence),
            "expected_sha256": digest,
            "private_ref": "openclaw-private://runs/speculoos/pr-202/reprise-validation-one",
            "confirm_fil_ariane": True,
        }

        invalid_code, invalid_report = self.run_verify(
            repo,
            path,
            selected_findings=["not-there"],
            **runtime_args,
        )
        trail_path = repo / ".speculoos/fil-ariane/pr-202-epingles-fil-ariane-status.yaml"
        self.assertEqual(invalid_code, 1)
        self.assertIn("selected Epingles finding is missing", " ".join(invalid_report["blockers"]))
        self.assertFalse(trail_path.exists())

        first_code, _ = self.run_verify(repo, path, **runtime_args)
        self.assertEqual(first_code, 0)
        git(repo, "add", str(trail_path.relative_to(repo)))
        git(repo, "commit", "-m", "record reprise verification trail")
        runtime_args["target_head_sha"] = git_text(repo, "rev-parse", "HEAD")
        before = trail_path.read_text(encoding="utf-8")
        duplicate_code, duplicate_report = self.run_verify(repo, path, **runtime_args)
        self.assertEqual(duplicate_code, 1)
        self.assertIn("already contains this cockpit-run evidence", " ".join(duplicate_report["blockers"]))
        self.assertEqual(trail_path.read_text(encoding="utf-8"), before)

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

        exit_code, report = self.run_request_review(repo, path, evidence_refs=[], reviewer="legacy-reviewer")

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
