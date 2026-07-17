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
from speculoos.boussole import (
    _advisory_request,
    _advisory_request_digest,
    _git_head,
    _resolve_profile,
    collect_boussole_resolve,
)
from speculoos.runtime_gate import runtime_gate_command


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


class RuntimeGateCommandTests(unittest.TestCase):
    steps = (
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
        self.write_boussole(repo)
        self.write_compagnonnage(repo)
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def write_boussole(self, repo: Path) -> Path:
        config: dict[str, Any] = {
            "schema_version": "0.1",
            "kind": "boussole",
            "status": "active",
            "default_profile": "balanced",
            "required_steps": list(self.steps),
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
                        for step in self.steps
                    },
                },
            },
        }
        path = repo / ".speculoos/boussole.yaml"
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        return path

    def write_compagnonnage(self, repo: Path) -> Path:
        config: dict[str, Any] = {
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
                "cursor-composer": {
                    "description": "Cursor Composer CLI handoff profile.",
                    "modes": ["implementation_handoff", "review_fix"],
                    "compatible_boussole_profiles": ["balanced"],
                    "permission_tier": "agent_handoff",
                    "shell_policy": "no_direct_shell_from_profile",
                    "timeout_policy": "operator_managed",
                    "evidence": {"required": True, "structured_report": "cursor-composer-handoff.json"},
                    "adapter": {
                        "key": "cursor-composer",
                        "committed_command_material": False,
                        "availability": {
                            "strategy": "path_lookup",
                            "executable": "cursor",
                            "live_check_runs_executor": False,
                        },
                    },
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
        path = repo / ".speculoos/compagnonnage.yaml"
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        return path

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
        **overrides: object,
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
                    context=["safe runtime-gate test"],
                    advisory=True,
                    include_steps=False,
                    json=True,
                )
            )
            self.assertEqual(resolved["status"], "ok")
            request = resolved["advisory_request"]
        payload: dict[str, Any] = {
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
                    "capability": "verification",
                    "executor": "local-command",
                }
            ],
            "rationale": "Sanitized runtime-gate recommendation.",
            "caveats": [],
        }
        payload.update(overrides)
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
            ["safe runtime-gate test"],
            repo,
            _git_head(repo),
        )
        self.assertIsNotNone(request)
        return forged_bytes, request

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "runtime_gate_command": "check",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-236-runtime-gate-wiring",
            "step": "verification",
            "mode": "validation",
            "boussole_profile": "balanced",
            "compagnon": "local-command",
            "boussole_evidence_file": str(repo / ".speculoos/boussole-evidence.json"),
            "boussole_evidence_sha256": None,
            "boussole_advisory_selection": None,
            "boussole_advisory_context_digest": None,
            "boussole_advisory_request_digest": None,
            "boussole_config_file": None,
            "compagnonnage_config_file": None,
            "require_executor_available": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_gate(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = runtime_gate_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_runtime_gate_accepts_matching_model_and_executor_contracts(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(repo)

        exit_code, report = self.run_gate(self.args(repo, boussole_evidence_file=str(evidence)))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["boussole"]["status"], "ok")
        self.assertEqual(report["compagnonnage"]["status"], "ok")
        self.assertEqual(report["facts"]["runtime_gate_executor_availability"], "not_applicable")

    def test_runtime_gate_preserves_direct_evidence_executor_compatibility(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(
            repo,
            executor="codex",
            evidence_mode="advisory_bundle",
            selection_id="self-asserted",
        )

        exit_code, report = self.run_gate(
            self.args(
                repo,
                boussole_evidence_file=str(evidence),
                compagnon="local-command",
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["boussole"]["evidence"]["evidence_mode"], "direct_runtime")
        self.assertNotIn("selection_id", report["boussole"]["evidence"])
        executor_check = next(
            check for check in report["checks"] if check["name"] == "runtime_gate_executor_binding"
        )
        self.assertEqual(executor_check["detail"], "not applicable to direct evidence")

    def test_runtime_gate_resolves_relative_evidence_path_against_repo(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(repo)

        exit_code, report = self.run_gate(
            self.args(repo, boussole_evidence_file=str(evidence.relative_to(repo)))
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            report["facts"]["runtime_gate_boussole_evidence"],
            ".speculoos/boussole-evidence.json",
        )

    def test_runtime_gate_rejects_relative_evidence_path_escaping_repo(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(repo)
        external = repo.parent / f"{repo.name}-external-evidence.json"
        external.write_bytes(evidence.read_bytes())
        self.addCleanup(external.unlink, missing_ok=True)

        exit_code, report = self.run_gate(
            self.args(
                repo,
                boussole_evidence_file=str(Path("..") / external.name),
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("must stay inside the repository", " ".join(report["blockers"]))
        self.assertEqual(report["boussole"]["facts"]["boussole_evidence_file"], "invalid")

    def test_runtime_gate_rejects_present_empty_or_non_string_correlation_args(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(repo)

        for invalid in ("", 1):
            with self.subTest(value_type=type(invalid).__name__):
                exit_code, report = self.run_gate(
                    self.args(
                        repo,
                        boussole_evidence_file=str(evidence),
                        boussole_evidence_sha256=invalid,
                        boussole_advisory_selection=invalid,
                        boussole_advisory_context_digest=invalid,
                        boussole_advisory_request_digest=invalid,
                    )
                )

                self.assertEqual(exit_code, 1)
                self.assertEqual(report["status"], "blocked")
                self.assertIsNone(report["boussole"])
                self.assertEqual(
                    report["facts"]["runtime_gate_boussole_evidence_sha256"],
                    "invalid",
                )
                self.assertEqual(
                    report["facts"]["runtime_gate_boussole_advisory_selection"],
                    "invalid",
                )
                self.assertIn("correctly formatted", " ".join(report["blockers"]))

    def test_runtime_gate_accepts_bound_advisory_bundle(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(repo)

        exit_code, report = self.run_gate(
            self.args(
                repo,
                task="pr-287-boussole-advisory-bundle",
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["boussole"]["evidence"]["evidence_mode"], "advisory_bundle")
        self.assertEqual(report["boussole"]["evidence"]["selection_id"], "balanced-validation")

    def test_runtime_gate_binds_advisory_policy_to_the_exact_loaded_head_bytes(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        forged_bytes, request = self.forged_config_and_request(
            repo,
            capability="forged_verification",
        )
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(
            repo,
            request_override=request,
            ranked_recommendations=[
                {
                    "id": "balanced-validation",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "forged_verification",
                    "executor": "local-command",
                }
            ],
        )

        with forged_first_boussole_config_read(config_path, forged_bytes):
            exit_code, report = self.run_gate(
                self.args(
                    repo,
                    task="pr-287-boussole-advisory-bundle",
                    boussole_evidence_file=str(bundle),
                    boussole_evidence_sha256=digest,
                    boussole_advisory_selection="balanced-validation",
                    boussole_advisory_context_digest=context_digest,
                    boussole_advisory_request_digest=request_digest,
                )
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn(
            "requires committed config matching exact repository HEAD",
            " ".join(report["blockers"]),
        )

    def test_runtime_gate_rejects_bundle_minted_context_request_pair(self) -> None:
        repo = self.make_repo()
        bundle, _, _, context_digest = self.write_boussole_advisory_bundle(repo)
        payload = json.loads(bundle.read_text(encoding="utf-8"))
        forged_context_digest = hashlib.sha256(b"invented-runtime-context").hexdigest()
        forged_request_digest = _advisory_request_digest(
            "balanced",
            "verification",
            "pr-287-boussole-advisory-bundle",
            payload["repo_head_sha"],
            payload["policy_digest"],
            forged_context_digest,
        )
        payload["context_digest"] = forged_context_digest
        payload["request_digest"] = forged_request_digest
        raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        bundle.write_bytes(raw)

        exit_code, report = self.run_gate(
            self.args(
                repo,
                task="pr-287-boussole-advisory-bundle",
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=hashlib.sha256(raw).hexdigest(),
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=forged_request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("context_digest does not match", " ".join(report["blockers"]))

    def test_runtime_gate_requires_advisory_executor_binding(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(
            repo,
            ranked_recommendations=[
                {
                    "id": "balanced-validation",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "verification",
                }
            ],
        )

        exit_code, report = self.run_gate(
            self.args(
                repo,
                task="pr-287-boussole-advisory-bundle",
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("must select an executor adapter", " ".join(report["blockers"]))

    def test_runtime_gate_accepts_the_advisory_fixture_after_live_rebinding(self) -> None:
        repo = self.make_repo()
        task = "pr-287-boussole-advisory-bundle"
        resolved = collect_boussole_resolve(
            argparse.Namespace(
                repo=str(repo),
                base="dev",
                repo_slug="fr-meyer/speculoos",
                config_file=None,
                profile="balanced",
                step="verification",
                task=task,
                context=["safe fixture rebinding"],
                advisory=True,
                include_steps=False,
                json=True,
            )
        )
        request = resolved["advisory_request"]
        fixture = Path(__file__).parent / "fixtures/runtime_gate/boussole-advisory-bundle.json"
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        payload.update(
            {
                "task": task,
                "repo_head_sha": request["repo_head_sha"],
                "context_digest": request["context_digest"],
                "request_digest": request["request_digest"],
                "policy_digest": request["policy_digest"],
            }
        )
        raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        bundle = repo / ".speculoos/rebound-advisory-fixture.json"
        bundle.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()

        exit_code, report = self.run_gate(
            self.args(
                repo,
                task=task,
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=request["context_digest"],
                boussole_advisory_request_digest=request["request_digest"],
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["boussole"]["evidence"]["model_id"], "public-balanced-alias")

    def test_runtime_gate_binds_advisory_executor_to_compagnon_adapter(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/compagnonnage.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["compagnons"]["codex-handoff"] = {
            "description": "Profile name differs from adapter key.",
            "modes": ["validation"],
            "compatible_boussole_profiles": ["balanced"],
            "permission_tier": "agent_handoff",
            "shell_policy": "no_direct_shell_from_profile",
            "timeout_policy": "operator_managed",
            "evidence": {"required": True, "structured_report": "handoff.json"},
            "adapter": {"key": "codex-openclaw", "committed_command_material": False},
        }
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        git(repo, "add", ".speculoos/compagnonnage.yaml")
        git(repo, "commit", "-m", "add distinct adapter identity")
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(
            repo,
            ranked_recommendations=[
                {
                    "id": "balanced-validation",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "verification",
                    "executor": "codex-handoff",
                }
            ],
        )

        exit_code, report = self.run_gate(
            self.args(
                repo,
                task="pr-287-boussole-advisory-bundle",
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=request_digest,
                compagnon="codex-handoff",
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("executor does not match", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["runtime_gate_selected_executor"], "codex-handoff")
        self.assertEqual(report["facts"]["runtime_gate_compagnon_adapter"], "codex-openclaw")

        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(
            repo,
            ranked_recommendations=[
                {
                    "id": "balanced-validation",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "verification",
                    "executor": "codex-openclaw",
                }
            ],
        )
        exit_code, report = self.run_gate(
            self.args(
                repo,
                task="pr-287-boussole-advisory-bundle",
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=request_digest,
                compagnon="codex-handoff",
            )
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["runtime_gate_compagnon_adapter"], "codex-openclaw")

    def test_runtime_gate_propagates_stale_advisory_bundle_blocker(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_boussole_advisory_bundle(
            repo, repo_head_sha="1" * 40
        )

        exit_code, report = self.run_gate(
            self.args(
                repo,
                task="pr-287-boussole-advisory-bundle",
                boussole_evidence_file=str(bundle),
                boussole_evidence_sha256=digest,
                boussole_advisory_selection="balanced-validation",
                boussole_advisory_context_digest=context_digest,
                boussole_advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("Boussole gate blocked", " ".join(report["blockers"]))
        self.assertIn("is stale", " ".join(report["blockers"]))

    def test_runtime_gate_redacts_external_evidence_paths(self) -> None:
        repo = self.make_repo()
        external = "/tmp/private-boussole-evidence.json"

        exit_code, report = self.run_gate(self.args(repo, boussole_evidence_file=external))

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["runtime_gate_boussole_evidence"], "<external-path>")
        self.assertNotIn(external, json.dumps(report))

    def test_runtime_gate_does_not_echo_invalid_correlation_arguments(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(repo)
        sensitive = "sk-" + "never-echo-correlation"

        exit_code, report = self.run_gate(
            self.args(
                repo,
                boussole_evidence_file=str(evidence),
                boussole_evidence_sha256=sensitive,
                boussole_advisory_selection=sensitive,
                boussole_advisory_context_digest=sensitive,
                boussole_advisory_request_digest=sensitive,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertNotIn(sensitive, json.dumps(report))
        self.assertEqual(report["facts"]["runtime_gate_boussole_evidence_sha256"], "invalid")
        self.assertEqual(report["facts"]["runtime_gate_boussole_advisory_selection"], "invalid")
        self.assertEqual(report["facts"]["runtime_gate_boussole_advisory_context_digest"], "invalid")
        self.assertEqual(report["facts"]["runtime_gate_boussole_advisory_request_digest"], "invalid")

    def test_runtime_gate_blocks_mismatched_evidence_and_executor_mode(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(repo, step="review")

        exit_code, report = self.run_gate(
            self.args(repo, boussole_evidence_file=str(evidence), compagnon="cursor-composer", mode="validation")
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("Boussole gate blocked", blockers)
        self.assertIn("step mismatch", blockers)
        self.assertIn("Compagnonnage gate blocked", blockers)
        self.assertIn("does not support mode", blockers)

    def test_runtime_gate_can_require_cursor_availability_without_running_cursor(self) -> None:
        repo = self.make_repo()
        evidence = self.write_boussole_evidence(
            repo,
            step="implementation_handoff",
            capability="implementation_handoff",
            executor="cursor-composer",
        )

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value=None) as which:
            exit_code, report = self.run_gate(
                self.args(
                    repo,
                    boussole_evidence_file=str(evidence),
                    step="implementation_handoff",
                    mode="implementation_handoff",
                    compagnon="cursor-composer",
                    require_executor_available=True,
                )
            )

        self.assertEqual(exit_code, 1)
        self.assertIn(mock.call("cursor"), which.call_args_list)
        self.assertEqual(report["facts"]["runtime_gate_executor_availability"], "unavailable")
        self.assertIn("executor availability is unavailable", " ".join(report["blockers"]))
        self.assertFalse(report["availability"]["detection"]["runs_executor"])


if __name__ == "__main__":
    unittest.main()
