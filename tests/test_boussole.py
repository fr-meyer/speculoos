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

from speculoos.boussole import boussole_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class BoussoleCommandTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        self.write_boussole(repo)
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def write_boussole(self, repo: Path, **overrides: object) -> Path:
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
        config: dict[str, Any] = {
            "schema_version": "0.1",
            "kind": "boussole",
            "status": "active",
            "default_profile": "balanced",
            "required_steps": list(steps),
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
                    "description": "Balanced test profile.",
                    "steps": {
                        step: {
                            "route_policy": "current_default",
                            "capability": step,
                            "effort": "medium",
                            "strict_contract": {
                                "evidence_required": True,
                                "required_route_class": "current_default",
                                "allowed_evidence_sources": ["boussole-runtime-evidence.v1"],
                            },
                        }
                        for step in steps
                    },
                },
                "cheap": {
                    "mode": "custom-profile",
                    "inherits": "balanced",
                    "description": "Cheap test profile.",
                    "overrides": {
                        "planning": {"capability": "concise_planning", "effort": "low"},
                        "summarization": {"effort": "low"},
                    },
                },
                "advisory": {
                    "mode": "advisory",
                    "inherits": "balanced",
                    "description": "Advisory test profile.",
                },
            },
        }
        config.update(overrides)
        path = repo / ".speculoos/boussole.yaml"
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        return path

    def write_evidence(self, repo: Path, **overrides: object) -> Path:
        payload: dict[str, Any] = {
            "schema_version": "0.1",
            "kind": "boussole_runtime_evidence",
            "source": "boussole-runtime-evidence.v1",
            "task": "pr-234-boussole-strict-contracts",
            "step": "planning",
            "profile": "balanced",
            "route_class": "current_default",
            "capability": "planning",
            "executor": "codex",
        }
        payload.update(overrides)
        path = repo / ".speculoos/boussole-evidence.json"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def args(self, repo: Path, command: str, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "boussole_command": command,
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "config_file": None,
            "profile": None,
            "step": "planning",
            "task": None,
            "context": [],
            "advisory": False,
            "evidence_file": None,
            "include_steps": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_boussole(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = boussole_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_list_profiles_from_committed_config(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_boussole(self.args(repo, "list"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "boussole list")
        self.assertEqual(report["facts"]["boussole_default_profile"], "balanced")
        self.assertEqual({profile["name"] for profile in report["profiles"]}, {"balanced", "cheap", "advisory"})

    def test_show_resolves_custom_profile_inheritance(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_boussole(self.args(repo, "show", profile="cheap"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["profile"]["name"], "cheap")
        self.assertEqual(report["profile"]["steps"]["planning"]["capability"], "concise_planning")
        self.assertEqual(report["profile"]["steps"]["review"]["capability"], "review")

    def test_resolve_emits_step_policy(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_boussole(self.args(repo, "resolve", profile="cheap", step="planning"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "boussole resolve")
        self.assertEqual(report["resolution"]["profile"], "cheap")
        self.assertEqual(report["resolution"]["policy"]["effort"], "low")
        self.assertIsNone(report["advisory_request"])

    def test_resolve_can_emit_no_secret_advisory_shape(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="advisory",
                step="review",
                task="pr-174-boussole-profile-commands",
                context=["safe repo-local task summary"],
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["advisory_request"]["provider"], "model-a-la-carte")
        self.assertEqual(report["advisory_request"]["mode"], "no-secret-advisory")
        self.assertFalse(report["advisory_request"]["writes"])
        self.assertEqual(report["advisory_request"]["task"], "pr-174-boussole-profile-commands")

    def test_blocks_secret_bearing_config_keys(self) -> None:
        repo = self.make_repo()
        self.write_boussole(
            repo,
            advisory_bridge={
                "provider": "model-a-la-carte",
                "mode": "no-secret-advisory",
                "writes": False,
                "api_key": "x",
            },
        )

        exit_code, report = self.run_boussole(self.args(repo, "list"))

        self.assertEqual(exit_code, 1)
        self.assertIn("secret-bearing keys", " ".join(report["blockers"]))

    def test_evidence_check_accepts_matching_strict_contract(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(repo)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-234-boussole-strict-contracts",
                evidence_file=str(evidence),
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "boussole evidence-check")
        self.assertEqual(report["strict_contract"]["required_profile"], "balanced")
        self.assertEqual(report["evidence"]["profile"], "balanced")
        self.assertEqual(report["evidence"]["step"], "planning")
        evidence_file_checks = [check for check in report["checks"] if check["name"] == "boussole_evidence_file"]
        self.assertEqual(evidence_file_checks[-1]["detail"], ".speculoos/boussole-evidence.json")

    def test_evidence_check_requires_evidence_when_contract_is_strict(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_boussole(
            self.args(repo, "evidence-check", profile="balanced", step="planning")
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("requires runtime evidence", " ".join(report["blockers"]))
        self.assertEqual(report["strict_contract"]["evidence_required"], True)

    def test_evidence_check_blocks_profile_step_route_and_task_mismatch(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(
            repo,
            task="pr-999-wrong-task",
            step="review",
            profile="cheap",
            route_class="frontier",
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-234-boussole-strict-contracts",
                evidence_file=str(evidence),
            )
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("profile mismatch", blockers)
        self.assertIn("step mismatch", blockers)
        self.assertIn("route_class mismatch", blockers)
        self.assertIn("task mismatch", blockers)

    def test_evidence_check_defaults_required_profile_to_selected_profile_after_inheritance(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(repo, profile="cheap", capability="concise_planning")

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="cheap",
                step="planning",
                task="pr-234-boussole-strict-contracts",
                evidence_file=str(evidence),
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["strict_contract"]["required_profile"], "cheap")

    def test_evidence_check_blocks_secret_bearing_evidence_keys(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(repo, access_token="not-allowed")

        exit_code, report = self.run_boussole(
            self.args(repo, "evidence-check", profile="balanced", step="planning", evidence_file=str(evidence))
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("secret-bearing keys", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
