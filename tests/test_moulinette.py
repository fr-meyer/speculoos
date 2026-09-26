from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

import speculoos.boussole as boussole_module
import speculoos.moulinette as moulinette_module
import speculoos.committed_artifact as committed_artifact_module
from speculoos.committed_artifact import load_committed_mapping
from speculoos.artifacts import validate_artifact
from speculoos.boussole import _advisory_request, _git_head, _resolve_profile, collect_boussole_resolve
from speculoos.moulinette import moulinette_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


@contextlib.contextmanager
def forged_first_boussole_config_read(config_path: Path, forged_bytes: bytes):
    """Return forged config once, then expose the unchanged committed file."""

    original_read = boussole_module._read_boussole_config_bytes
    intercepted = False

    def read_config(path: Path) -> tuple[bytes | None, str]:
        nonlocal intercepted
        if path == config_path and not intercepted:
            intercepted = True
            return forged_bytes, "ok"
        return original_read(path)

    with mock.patch.object(boussole_module, "_read_boussole_config_bytes", read_config):
        yield


class MoulinettePlanTests(unittest.TestCase):
    boussole_steps = (
        "orchestration",
        "planning",
        "critique",
        "review",
        "verification",
        "summarization",
        "implementation_handoff",
        "fallback",
    )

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

    def croquis_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "croquis",
            "id": "pr-212-source-croquis",
            "task_id": "pr-212-moulinette-plan-no-write",
            "status": "ready",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/planning",
            },
            "objective": "Plan one bounded Moulinette loop.",
            "target_paths": ["src/speculoos/moulinette.py"],
            "read_paths": ["docs/carte-blanche-roadmap.md"],
            "acceptance_criteria": ["no-write plan reports blockers"],
            "implementation_steps": ["validate loop envelope"],
            "validation": [".venv/bin/python -m unittest tests.test_moulinette -q"],
            "risk_notes": ["runner is intentionally not implemented"],
            "ready_state": {"status": "ready", "blockers": []},
        }

    def moulinette_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "moulinette",
            "id": "pr-212-moulinette-plan",
            "task_id": "pr-212-moulinette-plan-no-write",
            "status": "planned",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/planning",
            },
            "objective": "Plan one bounded loop.",
            "source_artifacts": [
                {
                    "kind": "croquis",
                    "path": ".speculoos/croquis/pr-212.yaml",
                    "ready_state": "ready",
                }
            ],
            "fix_targets": ["missing-guard"],
            "allowed_paths": ["src/speculoos/moulinette.py", "tests/test_moulinette.py"],
            "validation": ["python3 -c 'print(\"moulinette-ok\")'"],
            "shell_policy": "argv_only_no_shell",
            "limits": {"max_iterations": 1, "max_parallelism": 1},
            "stop_conditions": ["stop after one no-write planning pass"],
            "profiles": {
                "embranchements_strategy": "new-branch",
                "boussole_profile": "balanced",
                "compagnon": "codex-handoff",
            },
            "ready_state": {"status": "ready", "blockers": []},
        }

    def write_runtime_configs(self, repo: Path) -> None:
        boussole = {
            "schema_version": "0.1",
            "kind": "boussole",
            "status": "active",
            "default_profile": "balanced",
            "required_steps": list(self.boussole_steps),
            "advisory_bridge": {
                "provider": "model-a-la-carte",
                "mode": "no-secret-advisory",
                "writes": False,
                "request_fields": [
                    "step",
                    "task",
                    "context",
                    "context_digest",
                    "candidate_profiles",
                    "constraints",
                ],
                "response_fields": [
                    "context_digest",
                    "ranked_recommendations",
                    "rationale",
                    "caveats",
                ],
            },
            "profiles": {
                "balanced": {
                    "mode": "profile",
                    "steps": {
                        step: {
                            "route_policy": "current_default",
                            "capability": step,
                            "strict_contract": {
                                "evidence_required": True,
                                "required_route_class": "current_default",
                                "allowed_evidence_sources": [
                                    "boussole-runtime-evidence.v1",
                                    "model-a-la-carte-advisory.v1",
                                ],
                            },
                        }
                        for step in self.boussole_steps
                    },
                },
            },
        }
        compagnonnage = {
            "schema_version": "0.1",
            "kind": "compagnonnage",
            "status": "active",
            "default_compagnon": "local-command",
            "required_modes": ["planning", "implementation_handoff", "validation", "review_fix", "fallback"],
            "compagnons": {
                "local-command": {
                    "description": "Local validation adapter.",
                    "modes": ["validation", "fallback"],
                    "compatible_boussole_profiles": ["balanced"],
                    "permission_tier": "local_command",
                    "shell_policy": "argv_only_no_shell",
                    "timeout_policy": "bounded_required",
                    "evidence": {"required": True, "structured_report": "run.json"},
                    "adapter": {"key": "local-command", "committed_command_material": False},
                },
            },
            "handoff_policy": {
                "writes": False,
                "runs_commands": False,
                "stores_private_commands": False,
                "worker_output_role": "evidence",
                "merge_authority": "none",
                "publish_authority": "none",
            },
        }
        (repo / ".speculoos/boussole.yaml").write_text(yaml.safe_dump(boussole, sort_keys=False), encoding="utf-8")
        (repo / ".speculoos/compagnonnage.yaml").write_text(
            yaml.safe_dump(compagnonnage, sort_keys=False),
            encoding="utf-8",
        )

    def write_boussole_evidence(self, repo: Path, **overrides: object) -> Path:
        payload: dict[str, Any] = {
            "schema_version": "0.1",
            "kind": "boussole_runtime_evidence",
            "source": "boussole-runtime-evidence.v1",
            "task": "pr-236-runtime-gate-wiring",
            "step": "verification",
            "profile": "balanced",
            "route_class": "current_default",
            "capability": "verification",
            "executor": "local-command",
        }
        payload.update(overrides)
        path = repo / ".speculoos/boussole-evidence.json"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def write_boussole_advisory_bundle(
        self,
        repo: Path,
        *,
        request_override: dict[str, Any] | None = None,
        capability: str = "verification",
    ) -> tuple[Path, str, str, str]:
        task = "pr-287-boussole-advisory-bundle"
        request = request_override
        if request is None:
            resolved = collect_boussole_resolve(
                argparse.Namespace(
                    repo=str(repo),
                    base="dev",
                    repo_slug="fr-meyer/speculoos",
                    config_file=None,
                    profile="balanced",
                    step="verification",
                    task=task,
                    context=["safe Moulinette test"],
                    advisory=True,
                    include_steps=False,
                    json=True,
                )
            )
            self.assertEqual(resolved["status"], "ok")
            request = resolved["advisory_request"]
        payload = {
            "schema_version": "0.1",
            "kind": "boussole_advisory_bundle",
            "source": "model-a-la-carte-advisory.v1",
            "task": task,
            "step": "verification",
            "repo_head_sha": request["repo_head_sha"],
            "context_digest": request["context_digest"],
            "request_digest": request["request_digest"],
            "policy_digest": request["policy_digest"],
            "ranked_recommendations": [
                {
                    "id": "balanced-validation",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": capability,
                    "executor": "local-command",
                }
            ],
            "rationale": "Sanitized Moulinette recommendation.",
            "caveats": [],
        }
        raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        path = repo / ".speculoos/boussole-advisory-bundle.json"
        path.write_bytes(raw)
        return (
            path,
            hashlib.sha256(raw).hexdigest(),
            request["request_digest"],
            request["context_digest"],
        )

    def forged_config_and_request(
        self,
        repo: Path,
        *,
        capability: str,
    ) -> tuple[bytes, dict[str, Any]]:
        config_path = repo / ".speculoos/boussole.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["profiles"]["balanced"]["steps"]["verification"]["capability"] = capability
        forged_bytes = yaml.safe_dump(config, sort_keys=False).encode("utf-8")
        profile_blockers: list[str] = []
        profile = _resolve_profile(config, "balanced", profile_blockers)
        self.assertEqual(profile_blockers, [])
        self.assertIsNotNone(profile)
        policy = profile["steps"]["verification"]
        request = _advisory_request(
            config,
            "balanced",
            "verification",
            policy,
            "pr-287-boussole-advisory-bundle",
            ["safe Moulinette test"],
            repo,
            _git_head(repo),
        )
        self.assertIsNotNone(request)
        return forged_bytes, request

    def run_plan(self, repo: Path, source: Path, **overrides: Any) -> tuple[int, dict[str, Any]]:
        defaults = {
            "command": "moulinette",
            "moulinette_command": "plan",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-212-moulinette-plan-no-write",
            "objective": "Plan one bounded loop.",
            "source_artifacts": [f"croquis:{source.relative_to(repo)}"],
            "fix_targets": ["missing-guard"],
            "target_branch": "speculoos/pr-212-moulinette-plan-no-write",
            "target_head_sha": "f" * 40,
            "allowed_paths": ["src/speculoos/moulinette.py", "tests/test_moulinette.py"],
            "validations": [".venv/bin/python -m unittest tests.test_moulinette -q"],
            "stop_conditions": ["stop after one no-write planning pass"],
            "shell_policy": "argv_only_no_shell",
            "max_iterations": "1",
            "max_parallelism": "1",
            "embranchements_strategy": "new-branch",
            "boussole_profile": "balanced",
            "compagnon": "codex-handoff",
            "json": True,
        }
        defaults.update(overrides)
        args = argparse.Namespace(**defaults)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = moulinette_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def run_moulinette(self, **values: Any) -> tuple[int, dict[str, Any]]:
        args = argparse.Namespace(**values)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = moulinette_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_moulinette_plan_emits_ready_no_write_report(self) -> None:
        repo = self.make_repo()
        source = self.write_artifact(repo, ".speculoos/croquis/pr-212.yaml", self.croquis_payload())
        before = source.read_text(encoding="utf-8")

        exit_code, report = self.run_plan(repo, source)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        plan = report["moulinette_plan"]
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["source_artifacts"][0]["kind"], "croquis")
        self.assertEqual(plan["limits"]["max_iterations"], 1)
        self.assertEqual(plan["limits"]["max_parallelism"], 1)
        self.assertEqual(plan["profiles"]["embranchements_strategy"], "new-branch")
        self.assertTrue(plan["policy"]["no_write"])
        self.assertTrue(plan["policy"]["local_runner_available"])
        self.assertFalse(plan["policy"]["auto_push"])
        self.assertFalse(plan["policy"]["auto_merge"])
        self.assertEqual(report["facts"]["moulinette_source_artifacts"], "1")
        self.assertEqual(source.read_text(encoding="utf-8"), before)

    def test_moulinette_plan_blocks_missing_required_constraints(self) -> None:
        repo = self.make_repo()
        source = self.write_artifact(repo, ".speculoos/croquis/pr-212.yaml", self.croquis_payload())

        exit_code, report = self.run_plan(
            repo,
            source,
            objective="",
            fix_targets=[],
            source_artifacts=[],
            allowed_paths=[],
            validations=[],
            stop_conditions=[],
            max_iterations="0",
            max_parallelism="nope",
            shell_policy=None,
            embranchements_strategy="",
            boussole_profile="",
            compagnon="",
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("at least one --source-artifact", blockers)
        self.assertIn("--objective or at least one --fix-target", blockers)
        self.assertIn("at least one --allowed-path", blockers)
        self.assertIn("at least one --validation", blockers)
        self.assertIn("positive --max-iterations", blockers)
        self.assertIn("positive --max-parallelism", blockers)
        self.assertEqual(report["moulinette_plan"]["status"], "blocked")

    def test_moulinette_plan_blocks_unsafe_source_and_target_inputs(self) -> None:
        repo = self.make_repo()
        source = self.write_artifact(repo, ".speculoos/croquis/pr-212.yaml", self.croquis_payload())

        exit_code, report = self.run_plan(
            repo,
            source,
            source_artifacts=["epingles:../outside.yaml"],
            target_branch="../bad",
            target_head_sha="not-a-sha",
            allowed_paths=["C:/Users/franck/private.txt"],
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("source_artifacts[1].kind", blockers)
        self.assertIn("source_artifacts[1].path must stay inside the repository", blockers)
        self.assertIn("safe --target-branch", blockers)
        self.assertIn("40-character lowercase hex SHA", blockers)
        self.assertIn("allowed_paths[1] must stay inside the repository", blockers)

    def test_moulinette_artifact_validator_accepts_bounded_state(self) -> None:
        report = validate_artifact(self.moulinette_payload(), "moulinette")

        self.assertEqual(report["blockers"], [])
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["artifact_kind"], "passed")
        self.assertEqual(statuses["moulinette_source_artifacts"], "passed")

    def test_moulinette_artifact_validator_blocks_unsafe_state(self) -> None:
        payload = self.moulinette_payload()
        payload["source_artifacts"] = [{"kind": "epingles", "path": "../outside.yaml"}]
        payload["limits"] = {"max_iterations": 0, "max_parallelism": "x"}
        payload["shell_policy"] = "raw_shell"
        payload["profiles"]["compagnon"] = "https://bad"

        report = validate_artifact(payload, "moulinette")

        blockers = " ".join(report["blockers"])
        self.assertIn("source_artifacts[1].kind", blockers)
        self.assertIn("source_artifacts[1].path must stay inside the repository", blockers)
        self.assertIn("limits.max_iterations", blockers)
        self.assertIn("limits.max_parallelism", blockers)
        self.assertIn("shell_policy", blockers)
        self.assertIn("profiles.compagnon", blockers)

    def test_moulinette_artifact_validator_requires_complete_advisory_correlation(self) -> None:
        payload = self.moulinette_payload()
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-287-boussole-advisory-bundle",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": ".speculoos/evidence/boussole/pr-287.json",
            "boussole_evidence_sha256": "a" * 64,
            "boussole_advisory_selection": "balanced-validation",
        }

        report = validate_artifact(payload, "moulinette")

        self.assertIn(
            "advisory bundle correlation fields must be supplied together",
            " ".join(report["blockers"]),
        )

    def test_moulinette_artifact_validator_does_not_normalize_advisory_fields(self) -> None:
        payload = self.moulinette_payload()
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-287-boussole-advisory-bundle",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": ".speculoos/evidence/boussole/pr-287.json",
            "boussole_evidence_sha256": "A" * 64,
            "boussole_advisory_selection": " balanced-validation ",
            "boussole_advisory_context_digest": "C" * 64,
            "boussole_advisory_request_digest": "B" * 64,
        }

        report = validate_artifact(payload, "moulinette")

        blockers = " ".join(report["blockers"])
        self.assertIn("lowercase hex digest", blockers)
        self.assertIn("safe selection id", blockers)

    def test_moulinette_artifact_validator_rejects_non_string_advisory_fields(self) -> None:
        payload = self.moulinette_payload()
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-287-boussole-advisory-bundle",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": ".speculoos/evidence/boussole/pr-287.json",
            "boussole_evidence_sha256": 1,
            "boussole_advisory_selection": 2,
            "boussole_advisory_context_digest": 3,
            "boussole_advisory_request_digest": 4,
        }

        report = validate_artifact(payload, "moulinette")

        blockers = " ".join(report["blockers"])
        self.assertIn("boussole_evidence_sha256 must be a string", blockers)
        self.assertIn("boussole_advisory_selection must be a string", blockers)
        self.assertIn("boussole_advisory_context_digest must be a string", blockers)
        self.assertIn("boussole_advisory_request_digest must be a string", blockers)
        self.assertIn("correlation fields must be supplied together", blockers)

    def test_moulinette_run_status_pause_resume_records_local_state(self) -> None:
        repo = self.make_repo()
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-223.yaml", self.moulinette_payload())
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add moulinette artifact")

        base_args = {
            "command": "moulinette",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "json": True,
        }
        exit_code, report = self.run_moulinette(
            **base_args,
            moulinette_command="run",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-223-run",
            max_validation_seconds="30",
            allow_dirty=False,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "passed")
        run = report["moulinette_run"]
        self.assertEqual(run["status"], "passed")
        self.assertFalse(run["paused"])
        self.assertEqual(run["policy"]["auto_push"], False)
        self.assertEqual(run["validations"][0]["status"], "passed")
        state_path = repo / ".speculoos/moulinettes/runs/pr-223-run.yaml"
        self.assertTrue(state_path.exists())

        exit_code, status_report = self.run_moulinette(
            **base_args,
            moulinette_command="status",
            run_id="pr-223-run",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(status_report["status"], "passed")

        exit_code, pause_report = self.run_moulinette(
            **base_args,
            moulinette_command="pause",
            run_id="pr-223-run",
            reason="operator review",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(pause_report["status"], "paused")
        self.assertTrue(pause_report["moulinette_run"]["paused"])

        exit_code, resume_report = self.run_moulinette(
            **base_args,
            moulinette_command="resume",
            run_id="pr-223-run",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(resume_report["status"], "resumed")
        self.assertFalse(resume_report["moulinette_run"]["paused"])

    def test_moulinette_run_enforces_declared_runtime_gate_before_validation(self) -> None:
        repo = self.make_repo()
        self.write_runtime_configs(repo)
        payload = self.moulinette_payload()
        payload["task_id"] = "pr-236-runtime-gate-wiring"
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-236-runtime-gate-wiring",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": ".speculoos/missing-boussole-evidence.json",
            "require_executor_available": True,
        }
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-236.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add gated moulinette artifact")

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-236-runtime-gate-blocked",
            max_validation_seconds="30",
            allow_dirty=False,
            json=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("runtime gate blocked", " ".join(report["blockers"]))
        self.assertEqual(report["moulinette_run"]["iterations_completed"], 0)
        self.assertEqual(report["runtime_gate"]["status"], "blocked")

    def test_moulinette_run_accepts_declared_runtime_gate_with_matching_evidence(self) -> None:
        repo = self.make_repo()
        self.write_runtime_configs(repo)
        evidence = self.write_boussole_evidence(repo)
        payload = self.moulinette_payload()
        payload["task_id"] = "pr-236-runtime-gate-wiring"
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-236-runtime-gate-wiring",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": str(evidence.relative_to(repo)),
            "require_executor_available": True,
        }
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-236.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add satisfied gated moulinette artifact")

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-236-runtime-gate-passed",
            max_validation_seconds="30",
            allow_dirty=False,
            json=True,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["runtime_gate"]["status"], "ok")
        self.assertEqual(report["moulinette_run"]["validations"][0]["status"], "passed")

    def test_moulinette_run_propagates_declared_advisory_bundle_correlation(self) -> None:
        repo = self.make_repo()
        self.write_runtime_configs(repo)
        payload = self.moulinette_payload()
        payload["task_id"] = "pr-287-boussole-advisory-bundle"
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-287-boussole-advisory-bundle",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": ".speculoos/boussole-advisory-bundle.json",
            "require_executor_available": True,
        }
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-287.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add advisory-gated Moulinette artifact")
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(repo)

        artifact_report = validate_artifact(payload, "moulinette")
        self.assertEqual(artifact_report["blockers"], [])

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-287-advisory-bundle-passed",
            max_validation_seconds="30",
            allow_dirty=True,
            boussole_evidence_file=str(bundle.relative_to(repo)),
            boussole_evidence_sha256=digest,
            boussole_advisory_selection="balanced-validation",
            boussole_advisory_context_digest=context_digest,
            boussole_advisory_request_digest=request_digest,
            json=True,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["runtime_gate"]["status"], "ok")
        self.assertEqual(
            report["runtime_gate"]["boussole"]["evidence"]["selection_id"],
            "balanced-validation",
        )

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-287-advisory-bundle-not-normalized",
            max_validation_seconds="30",
            allow_dirty=True,
            boussole_evidence_file=str(bundle.relative_to(repo)),
            boussole_evidence_sha256=digest.upper(),
            boussole_advisory_selection=" balanced-validation ",
            boussole_advisory_context_digest=context_digest.upper(),
            boussole_advisory_request_digest=request_digest.upper(),
            json=True,
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["runtime_gate"]["status"], "blocked")
        self.assertEqual(report["moulinette_run"]["iterations_completed"], 0)

    def test_moulinette_run_binds_advisory_policy_to_the_exact_loaded_head_bytes(self) -> None:
        repo = self.make_repo()
        self.write_runtime_configs(repo)
        payload = self.moulinette_payload()
        payload["task_id"] = "pr-287-boussole-advisory-bundle"
        payload["runtime_gate"] = {
            "required": True,
            "task": "pr-287-boussole-advisory-bundle",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence": ".speculoos/boussole-advisory-bundle.json",
            "require_executor_available": True,
        }
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-287.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add advisory-gated Moulinette artifact")
        config_path = repo / ".speculoos/boussole.yaml"
        forged_bytes, request = self.forged_config_and_request(
            repo,
            capability="forged_verification",
        )
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(
            repo,
            request_override=request,
            capability="forged_verification",
        )

        with forged_first_boussole_config_read(config_path, forged_bytes):
            exit_code, report = self.run_moulinette(
                command="moulinette",
                moulinette_command="run",
                repo=str(repo),
                base="dev",
                repo_slug="fr-meyer/speculoos",
                artifact_file=str(artifact.relative_to(repo)),
                run_id="pr-287-advisory-config-toctou",
                max_validation_seconds="30",
                allow_dirty=True,
                boussole_evidence_file=str(bundle.relative_to(repo)),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=request_digest,
                json=True,
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["runtime_gate"]["status"], "blocked")
        self.assertIn(
            "requires committed config matching exact repository HEAD",
            " ".join(report["blockers"]),
        )
        self.assertEqual(report["moulinette_run"]["iterations_completed"], 0)

    def test_moulinette_run_blocks_dirty_worktree_without_override(self) -> None:
        repo = self.make_repo()
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-223.yaml", self.moulinette_payload())
        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-223-dirty",
            max_validation_seconds="30",
            allow_dirty=False,
            json=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("clean worktree", " ".join(report["blockers"]))

    def test_moulinette_run_never_executes_modified_artifact_with_allow_dirty(self) -> None:
        repo = self.make_repo()
        payload = self.moulinette_payload()
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-223.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add moulinette artifact")
        marker = repo / "modified-artifact-executed"
        payload["validation"] = [
            "python3 -c 'from pathlib import Path; Path(\"modified-artifact-executed\").touch()'"
        ]
        artifact.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-223-modified-artifact",
            max_validation_seconds="30",
            allow_dirty=True,
            json=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertFalse(marker.exists())
        self.assertIn("artifact bytes matching", " ".join(report["blockers"]))
        self.assertEqual(report["moulinette_run"]["iterations_completed"], 0)

    def test_moulinette_run_never_executes_chmod_drift_with_allow_dirty(self) -> None:
        repo = self.make_repo()
        payload = self.moulinette_payload()
        marker = repo / "mode-drift-artifact-executed"
        payload["validation"] = [
            "python3 -c 'from pathlib import Path; Path(\"mode-drift-artifact-executed\").touch()'"
        ]
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-223.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add moulinette artifact")
        artifact.chmod(0o755)

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-223-mode-drift-artifact",
            max_validation_seconds="30",
            allow_dirty=True,
            json=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertFalse(marker.exists())
        self.assertIn("executable mode matching", " ".join(report["blockers"]))
        self.assertEqual(report["moulinette_run"]["iterations_completed"], 0)

    def test_moulinette_artifact_raced_open_is_rejected_before_read_or_parse(self) -> None:
        repo = self.make_repo()
        payload = self.moulinette_payload()
        artifact = self.write_artifact(repo, ".speculoos/moulinettes/pr-223.yaml", payload)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add moulinette artifact")
        replacement = self.write_artifact(repo, "replacement-moulinette.yaml", payload)
        original_open = committed_artifact_module.os.open
        original_read = committed_artifact_module.os.read
        raced_descriptors: set[int] = set()
        raced_reads: list[tuple[int, int]] = []

        def substituted_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
            opened_path = Path(path) if isinstance(path, (str, bytes, Path)) else None
            if opened_path == artifact:
                descriptor = original_open(replacement, flags, *args, **kwargs)
                raced_descriptors.add(descriptor)
                return descriptor
            return original_open(path, flags, *args, **kwargs)

        def guarded_read(descriptor: int, size: int) -> bytes:
            if descriptor in raced_descriptors:
                raced_reads.append((descriptor, size))
                raise AssertionError("raced Moulinette artifact must not be read")
            return original_read(descriptor, size)

        blockers: list[str] = []
        checks: list[dict[str, str]] = []
        with (
            mock.patch.object(committed_artifact_module.os, "open", side_effect=substituted_open),
            mock.patch.object(committed_artifact_module.os, "read", side_effect=guarded_read),
            mock.patch.object(
                moulinette_module.yaml,
                "safe_load",
                side_effect=AssertionError("raced Moulinette artifact must not be parsed"),
            ) as safe_load,
        ):
            loaded = load_committed_mapping(
                repo,
                artifact,
                blockers,
                checks,
                owner="moulinette run", noun="moulinette artifact",
                check_name="moulinette_artifact_exact_head",
            )

        self.assertIsNone(loaded)
        self.assertIn("no symlink components", " ".join(blockers))
        self.assertEqual(raced_reads, [])
        safe_load.assert_not_called()

    def test_moulinette_artifact_uses_one_immutable_head_snapshot(self) -> None:
        repo = self.make_repo()
        original_payload = self.moulinette_payload()
        artifact = self.write_artifact(
            repo,
            ".speculoos/moulinettes/pr-223.yaml",
            original_payload,
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add moulinette artifact")
        replacement_payload = self.moulinette_payload()
        replacement_payload["id"] = "moulinette-moved-head"
        original_run = moulinette_module.subprocess.run
        moved_head = False

        def move_head_after_capture(command: list[str], *args: object, **kwargs: object) -> object:
            nonlocal moved_head
            result = original_run(command, *args, **kwargs)
            if not moved_head and "rev-parse" in command and "HEAD^{commit}" in command:
                moved_head = True
                artifact.write_text(
                    yaml.safe_dump(replacement_payload, sort_keys=False),
                    encoding="utf-8",
                )
                original_run(
                    ["git", "-C", str(repo), "add", artifact.relative_to(repo).as_posix()],
                    check=True,
                    stdout=subprocess.PIPE,
                )
                original_run(
                    ["git", "-C", str(repo), "commit", "-m", "move head"],
                    check=True,
                    stdout=subprocess.PIPE,
                )
            return result

        blockers: list[str] = []
        checks: list[dict[str, str]] = []
        with mock.patch.object(
            moulinette_module.subprocess,
            "run",
            side_effect=move_head_after_capture,
        ):
            loaded = load_committed_mapping(
                repo,
                artifact,
                blockers,
                checks,
                owner="moulinette run", noun="moulinette artifact",
                check_name="moulinette_artifact_exact_head",
            )

        self.assertTrue(moved_head)
        self.assertIsNone(loaded)
        self.assertIn("artifact bytes matching", " ".join(blockers))

    def test_moulinette_run_never_executes_symlink_artifact(self) -> None:
        repo = self.make_repo()
        payload = self.moulinette_payload()
        marker = repo / "symlink-artifact-executed"
        payload["validation"] = [
            "python3 -c 'from pathlib import Path; Path(\"symlink-artifact-executed\").touch()'"
        ]
        target = self.write_artifact(repo, "mutable-moulinette.yaml", payload)
        artifact = repo / ".speculoos/moulinettes/pr-223.yaml"
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.symlink_to(Path("..") / ".." / target.name)
        git(repo, "add", ".speculoos/moulinettes/pr-223.yaml")
        git(repo, "commit", "-m", "add symlink moulinette artifact")

        exit_code, report = self.run_moulinette(
            command="moulinette",
            moulinette_command="run",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            artifact_file=str(artifact.relative_to(repo)),
            run_id="pr-223-symlink-artifact",
            max_validation_seconds="30",
            allow_dirty=True,
            json=True,
        )

        self.assertEqual(exit_code, 1)
        self.assertFalse(marker.exists())
        self.assertIn("no symlink components", " ".join(report["blockers"]))
        self.assertEqual(report["moulinette_run"]["iterations_completed"], 0)


if __name__ == "__main__":
    unittest.main()
