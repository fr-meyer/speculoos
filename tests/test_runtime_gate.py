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
from unittest import mock

import yaml

from speculoos.runtime_gate import runtime_gate_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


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
                "request_fields": ["step", "task", "context", "candidate_profiles", "constraints"],
                "response_fields": ["ranked_recommendations", "rationale", "caveats"],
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
                                "allowed_evidence_sources": ["boussole-runtime-evidence.v1"],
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
