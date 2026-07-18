from __future__ import annotations

import argparse
import copy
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

from speculoos.cockpit_evidence import command_argv_sha256
from speculoos.compagnonnage import compagnonnage_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class CompagnonnageCommandTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        self.write_compagnonnage(repo)
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def write_compagnonnage(self, repo: Path, **overrides: object) -> Path:
        config: dict[str, Any] = {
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
                    "description": "Local validation adapter.",
                    "modes": ["validation", "fallback"],
                    "compatible_boussole_profiles": ["cheap", "balanced"],
                    "permission_tier": "local_command",
                    "shell_policy": "argv_only_no_shell",
                    "timeout_policy": "bounded_required",
                    "evidence": {
                        "required": True,
                        "default_dir": "tmp/speculoos/runs/{task}",
                        "structured_report": "run.json",
                        "stdout": "private",
                        "stderr": "private",
                    },
                    "adapter": {
                        "key": "local-command",
                        "private_command_required": True,
                        "committed_command_material": False,
                    },
                },
                "codex-handoff": {
                    "description": "Codex/OpenClaw handoff profile.",
                    "modes": ["planning", "implementation_handoff", "review_fix"],
                    "compatible_boussole_profiles": ["balanced", "frontier", "advisory"],
                    "permission_tier": "agent_handoff",
                    "shell_policy": "no_direct_shell_from_profile",
                    "timeout_policy": "operator_managed",
                    "evidence": {
                        "required": True,
                        "default_dir": "tmp/speculoos/runs/{task}",
                        "structured_report": "handoff.json",
                    },
                    "adapter": {
                        "key": "codex-openclaw",
                        "private_command_required": False,
                        "committed_command_material": False,
                    },
                },
                "cursor-composer": {
                    "description": "Cursor Composer CLI handoff profile.",
                    "modes": ["implementation_handoff", "review_fix"],
                    "compatible_boussole_profiles": ["balanced", "frontier"],
                    "permission_tier": "agent_handoff",
                    "shell_policy": "no_direct_shell_from_profile",
                    "timeout_policy": "operator_managed",
                    "evidence": {
                        "required": True,
                        "default_dir": "tmp/speculoos/runs/{task}",
                        "structured_report": "cursor-composer-handoff.json",
                        "availability_report": "cursor-composer-detect.json",
                    },
                    "adapter": {
                        "key": "cursor-composer",
                        "private_command_required": True,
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
        config.update(overrides)
        path = repo / ".speculoos/compagnonnage.yaml"
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        return path

    def args(self, repo: Path, command: str, **overrides: object) -> argparse.Namespace:
        values: dict[str, Any] = {
            "compagnonnage_command": command,
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "config_file": None,
            "compagnon": None,
            "mode": "validation",
            "task": None,
            "boussole_profile": None,
            "context": [],
            "include_modes": False,
            "dry_run": False,
            "run_evidence": None,
            "expected_sha256": None,
            "expected_command_sha256": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_compagnonnage(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = compagnonnage_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def cockpit_run_payload(self, **overrides: object) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": "0.2",
            "kind": "speculoos.cockpit-run",
            "run_id": "run-one",
            "attempt": 1,
            "started_at": "2026-07-16T00:00:00.000Z",
            "completed_at": "2026-07-16T00:00:01.000Z",
            "status": "succeeded",
            "resumable": False,
            "allowed_paths": ["src"],
            "changed_files": ["src/example.py"],
            "command": ["python3", "/private/work/run.py", "--token", "private-token"],
            "duration_ms": 1000,
            "executor": "local-command",
            "exit_code": 0,
            "out_of_scope_files": [],
            "start_error": "",
            "stderr_file": "stderr.txt",
            "stdout_file": "stdout.txt",
            "task": "pr-284-compagnonnage-cockpit-run-verification",
            "timed_out": False,
            "timeout_seconds": 120,
            "worker_may_merge": False,
            "worker_may_publish": False,
            "worker_output_role": "evidence",
        }
        payload.update(overrides)
        return payload

    def write_cockpit_run(self, payload: dict[str, Any]) -> tuple[Path, str]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "run.json"
        raw = (json.dumps(payload, sort_keys=True) + "\n").encode()
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    def test_list_profiles_from_committed_config(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_compagnonnage(self.args(repo, "list", include_modes=True))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "compagnonnage list")
        self.assertEqual(report["facts"]["compagnonnage_default"], "local-command")
        self.assertEqual(
            {profile["name"] for profile in report["profiles"]},
            {"local-command", "codex-handoff", "cursor-composer"},
        )
        self.assertEqual(report["required_modes"], ["planning", "implementation_handoff", "validation", "review_fix", "fallback"])

    def test_show_reports_profile_without_private_command_material(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_compagnonnage(self.args(repo, "show", compagnon="local-command"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["profile"]["name"], "local-command")
        self.assertEqual(report["profile"]["adapter"]["key"], "local-command")
        self.assertFalse(report["profile"]["adapter"]["committed_command_material"])
        self.assertNotIn("raw_command", report["profile"]["adapter"])
        self.assertNotIn("host_path", json.dumps(report["profile"]))

    def test_resolve_emits_no_execution_handoff_policy(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_compagnonnage(
            self.args(
                repo,
                "resolve",
                compagnon="local-command",
                mode="validation",
                task="pr-200-compagnonnage-profile-commands",
                boussole_profile="cheap",
                context=["safe task summary"],
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "compagnonnage resolve")
        self.assertEqual(report["resolution"]["compagnon"], "local-command")
        self.assertEqual(report["resolution"]["mode"], "validation")
        self.assertEqual(report["resolution"]["adapter_key"], "local-command")
        self.assertFalse(report["resolution"]["handoff_policy"]["writes"])
        self.assertFalse(report["resolution"]["handoff_policy"]["runs_commands"])
        self.assertFalse(report["resolution"]["execution"]["stores_private_commands"])

    def test_resolve_cursor_composer_profile_without_private_command_material(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_compagnonnage(
            self.args(
                repo,
                "resolve",
                compagnon="cursor-composer",
                mode="implementation_handoff",
                task="pr-235-cursor-composer-compagnon",
                boussole_profile="frontier",
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["resolution"]["compagnon"], "cursor-composer")
        self.assertEqual(report["resolution"]["adapter_key"], "cursor-composer")
        self.assertFalse(report["resolution"]["execution"]["runs_commands"])
        self.assertNotIn("raw_command", json.dumps(report["resolution"]))
        self.assertNotIn("/usr/bin/cursor", json.dumps(report["resolution"]))

    def test_detect_cursor_composer_uses_path_lookup_without_running_executor(self) -> None:
        repo = self.make_repo()

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor") as which:
            exit_code, report = self.run_compagnonnage(
                self.args(repo, "detect", compagnon="cursor-composer", mode="review_fix")
            )

        self.assertEqual(exit_code, 0)
        self.assertIn(mock.call("cursor"), which.call_args_list)
        self.assertEqual(report["command"], "compagnonnage detect")
        self.assertEqual(report["detection"]["status"], "available")
        self.assertEqual(report["detection"]["executable"], "cursor")
        self.assertTrue(report["detection"]["executable_found"])
        self.assertFalse(report["detection"]["runs_executor"])
        self.assertFalse(report["detection"]["writes"])
        self.assertNotIn("/usr/bin/cursor", json.dumps(report))

    def test_detect_cursor_composer_can_plan_without_path_lookup(self) -> None:
        repo = self.make_repo()

        with mock.patch("speculoos.compagnonnage.shutil.which") as which:
            exit_code, report = self.run_compagnonnage(
                self.args(repo, "detect", compagnon="cursor-composer", mode="implementation_handoff", dry_run=True)
            )

        self.assertEqual(exit_code, 0)
        self.assertNotIn(mock.call("cursor"), which.call_args_list)
        self.assertEqual(report["detection"]["status"], "planned")

    def test_verify_run_resolves_profile_and_emits_only_sanitized_evidence(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_cockpit_run(self.cockpit_run_payload())

        exit_code, report = self.run_compagnonnage(
            self.args(
                repo,
                "verify-run",
                task="pr-284-compagnonnage-cockpit-run-verification",
                mode="validation",
                run_evidence=str(evidence),
                expected_sha256=digest,
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "compagnonnage verify-run")
        self.assertEqual(report["status"], "verified")
        self.assertEqual(report["verification"]["compagnon"], "local-command")
        self.assertEqual(report["verification"]["executor"], "local-command")
        self.assertEqual(report["verification"]["sha256"], digest)
        self.assertEqual(
            report["verification"]["command_sha256"],
            command_argv_sha256(self.cockpit_run_payload()["command"]),
        )
        self.assertEqual(report["verification"]["evidence_policy"]["structured_report"], "run.json")
        self.assertFalse(report["verification"]["execution"]["runs_executor"])
        self.assertFalse(report["verification"]["execution"]["writes"])
        rendered = json.dumps(report)
        self.assertNotIn(str(repo), rendered)
        self.assertNotIn(str(evidence), rendered)
        self.assertNotIn("/private/work/run.py", rendered)
        self.assertNotIn("private-token", rendered)
        self.assertNotIn("src/example.py", rendered)

    def test_verify_run_blocks_digest_authority_profile_and_mode_mismatches(self) -> None:
        cases = [
            (
                "digest",
                self.cockpit_run_payload(),
                {"expected_sha256": "0" * 64},
                "SHA-256 does not match",
            ),
            (
                "command",
                self.cockpit_run_payload(),
                {"expected_command_sha256": "0" * 64},
                "command does not match declared Reprise validation",
            ),
            (
                "authority",
                self.cockpit_run_payload(worker_may_merge=True),
                {},
                "deny worker merge authority",
            ),
            (
                "profile",
                self.cockpit_run_payload(),
                {"compagnon": "codex-handoff"},
                "adapter does not match",
            ),
            (
                "mode",
                self.cockpit_run_payload(),
                {"mode": "planning"},
                "does not support mode",
            ),
        ]
        for label, payload, overrides, expected in cases:
            with self.subTest(label=label):
                repo = self.make_repo()
                evidence, digest = self.write_cockpit_run(payload)
                args = {
                    "task": "pr-284-compagnonnage-cockpit-run-verification",
                    "mode": "validation",
                    "run_evidence": str(evidence),
                    "expected_sha256": digest,
                    **overrides,
                }

                exit_code, report = self.run_compagnonnage(
                    self.args(repo, "verify-run", **args)
                )

                self.assertEqual(exit_code, 1)
                self.assertIn(expected, " ".join(report["blockers"]))
                self.assertFalse(report["verification"]["verified"])

    def test_verify_run_requires_unambiguous_adapter_resolution(self) -> None:
        repo = self.make_repo()
        config = yaml.safe_load((repo / ".speculoos/compagnonnage.yaml").read_text(encoding="utf-8"))
        config["compagnons"]["local-command-shadow"] = copy.deepcopy(
            config["compagnons"]["local-command"]
        )
        self.write_compagnonnage(repo, compagnons=config["compagnons"])
        evidence, digest = self.write_cockpit_run(self.cockpit_run_payload())

        exit_code, report = self.run_compagnonnage(
            self.args(
                repo,
                "verify-run",
                task="pr-284-compagnonnage-cockpit-run-verification",
                mode="validation",
                run_evidence=str(evidence),
                expected_sha256=digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("resolves to multiple Compagnon profiles", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["cockpit_run_adapter_match_count"], "2")

    def test_resolve_blocks_unsupported_mode_or_profile(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_compagnonnage(self.args(repo, "resolve", compagnon="local-command", mode="planning"))

        self.assertEqual(exit_code, 1)
        self.assertIn("does not support mode", " ".join(report["blockers"]))

        exit_code, report = self.run_compagnonnage(
            self.args(repo, "resolve", compagnon="codex-handoff", mode="implementation_handoff", boussole_profile="cheap")
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("not compatible", " ".join(report["blockers"]))

    def test_blocks_secret_bearing_config_keys(self) -> None:
        repo = self.make_repo()
        payload = yaml.safe_load((repo / ".speculoos/compagnonnage.yaml").read_text(encoding="utf-8"))
        payload["compagnons"]["local-command"]["adapter"]["command"] = "echo private"
        self.write_compagnonnage(repo, compagnons=payload["compagnons"])

        exit_code, report = self.run_compagnonnage(self.args(repo, "list"))

        self.assertEqual(exit_code, 1)
        self.assertIn("secret-bearing keys", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
