from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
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
    boussole_command,
)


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
                    "description": "Balanced test profile.",
                    "steps": {
                        step: {
                            "route_policy": "current_default",
                            "capability": step,
                            "effort": "medium",
                            "strict_contract": {
                                "evidence_required": True,
                                "required_route_class": "current_default",
                                "allowed_evidence_sources": [
                                    "boussole-runtime-evidence.v1",
                                    "model-a-la-carte-advisory.v1",
                                ],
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

    def write_advisory_bundle(
        self,
        repo: Path,
        *,
        task: str = "pr-287-boussole-advisory-bundle",
        selection_id: str = "balanced-default",
        requested_profile: str = "balanced",
        request_override: dict[str, Any] | None = None,
        **overrides: object,
    ) -> tuple[Path, str, str, str]:
        request = request_override
        if request is None:
            exit_code, resolved = self.run_boussole(
                self.args(
                    repo,
                    "resolve",
                    profile=requested_profile,
                    step="planning",
                    task=task,
                    advisory=True,
                    context=["safe test context"],
                )
            )
            self.assertEqual(exit_code, 0)
            request = resolved["advisory_request"]
        payload: dict[str, Any] = {
            "schema_version": "0.1",
            "kind": "boussole_advisory_bundle",
            "source": "model-a-la-carte-advisory.v1",
            "task": task,
            "step": "planning",
            "repo_head_sha": request["repo_head_sha"],
            "context_digest": request["context_digest"],
            "request_digest": request["request_digest"],
            "policy_digest": request["policy_digest"],
            "ranked_recommendations": [
                {
                    "id": selection_id,
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "planning",
                    "executor": "codex",
                    "model_id": "public-balanced-alias",
                }
            ],
            "rationale": "Sanitized recommendation rationale.",
            "caveats": ["No provider call is made by Speculoos."],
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
        context: list[str] | None = None,
    ) -> tuple[bytes, dict[str, Any]]:
        config_path = repo / ".speculoos/boussole.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["profiles"]["balanced"]["steps"]["planning"]["capability"] = capability
        forged_bytes = yaml.safe_dump(config, sort_keys=False).encode("utf-8")
        profile_blockers: list[str] = []
        profile = _resolve_profile(config, "balanced", profile_blockers)
        self.assertEqual(profile_blockers, [])
        self.assertIsNotNone(profile)
        policy = profile["steps"]["planning"]
        request = _advisory_request(
            config,
            "balanced",
            "planning",
            policy,
            "pr-287-boussole-advisory-bundle",
            context or ["safe test context"],
            repo,
            _git_head(repo),
        )
        self.assertIsNotNone(request)
        return forged_bytes, request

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
            "expected_evidence_sha256": None,
            "advisory_selection": None,
            "advisory_context_digest": None,
            "advisory_request_digest": None,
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

    def test_config_symlink_is_rejected_before_read_or_parse(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        target = repo / ".speculoos/real-boussole.yaml"
        config_path.replace(target)
        config_path.symlink_to(target.name)

        with mock.patch.object(yaml, "safe_load", wraps=yaml.safe_load) as safe_load:
            exit_code, report = self.run_boussole(self.args(repo, "list"))

        self.assertEqual(exit_code, 1)
        self.assertIn("regular file with no symlink components", " ".join(report["blockers"]))
        safe_load.assert_not_called()

    def test_config_ancestor_symlink_is_rejected_before_read_or_parse(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        real_directory = repo / ".speculoos/real-config"
        real_directory.mkdir()
        target = real_directory / "boussole.yaml"
        target.write_bytes(config_path.read_bytes())
        alias = repo / ".speculoos/config-alias"
        alias.symlink_to(real_directory.name, target_is_directory=True)

        with mock.patch.object(yaml, "safe_load", wraps=yaml.safe_load) as safe_load:
            exit_code, report = self.run_boussole(
                self.args(repo, "list", config_file=str(alias / target.name))
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("regular file with no symlink components", " ".join(report["blockers"]))
        safe_load.assert_not_called()

    def test_config_raced_open_is_rejected_before_read(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        replacement = repo / ".speculoos/replacement.yaml"
        replacement.write_bytes(config_path.read_bytes())
        original_open = os.open
        original_read = os.read

        def substituted_open(
            path: str | os.PathLike[str], flags: int, *args: Any, **kwargs: Any
        ) -> int:
            if Path(path) == config_path:
                return original_open(replacement, os.O_RDONLY)
            return original_open(path, flags, *args, **kwargs)

        with mock.patch.object(boussole_module.os, "open", substituted_open), mock.patch.object(
            boussole_module.os, "read", wraps=original_read
        ) as read_call:
            raw, read_status = boussole_module._read_boussole_config_bytes(config_path)

        self.assertIsNone(raw)
        self.assertEqual(read_status, "not regular or symlinked")
        read_call.assert_not_called()

    def test_config_fifo_is_rejected_before_read_or_parse(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        config_path.unlink()
        os.mkfifo(config_path)
        original_read_bytes = Path.read_bytes

        def reject_config_read(path: Path, *args: Any, **kwargs: Any) -> bytes:
            if path == config_path:
                raise AssertionError("Boussole config FIFO must not be read")
            return original_read_bytes(path, *args, **kwargs)

        with mock.patch.object(Path, "read_bytes", reject_config_read), mock.patch.object(
            yaml, "safe_load", wraps=yaml.safe_load
        ) as safe_load:
            exit_code, report = self.run_boussole(self.args(repo, "list"))

        self.assertEqual(exit_code, 1)
        self.assertIn("regular file with no symlink components", " ".join(report["blockers"]))
        safe_load.assert_not_called()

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

    def test_resolve_advisory_emits_stable_request_and_policy_digests(self) -> None:
        repo = self.make_repo()
        args = self.args(
            repo,
            "resolve",
            profile="balanced",
            step="planning",
            task="pr-287-boussole-advisory-bundle",
            advisory=True,
            context=["safe test context"],
        )

        first_code, first = self.run_boussole(args)
        second_code, second = self.run_boussole(args)
        changed_code, changed = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                advisory=True,
                context=["different safe context"],
            )
        )

        self.assertEqual((first_code, second_code, changed_code), (0, 0, 0))
        request = first["advisory_request"]
        self.assertRegex(request["repo_head_sha"], r"^[0-9a-f]{40}$")
        self.assertRegex(request["policy_digest"], r"^[0-9a-f]{64}$")
        self.assertRegex(request["context_digest"], r"^[0-9a-f]{64}$")
        self.assertRegex(request["request_digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(request["request_digest"], second["advisory_request"]["request_digest"])
        self.assertNotEqual(request["context_digest"], changed["advisory_request"]["context_digest"])
        self.assertNotEqual(request["request_digest"], changed["advisory_request"]["request_digest"])
        self.assertEqual(request["candidate_profiles"], ["balanced", "cheap"])
        self.assertEqual(
            sorted(request["constraints"]["policy"]["candidate_profiles"]),
            ["balanced", "cheap"],
        )

    def test_advisory_profile_can_select_an_advertised_concrete_profile(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
            repo,
            requested_profile="advisory",
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="advisory",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["evidence"]["profile"], "balanced")
        self.assertEqual(report["strict_contract"]["required_profile"], "balanced")

    def test_advisory_selection_rejects_selected_contract_profile_mismatch(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["profiles"]["cheap"]["overrides"]["planning"]["strict_contract"] = {
            "evidence_required": True,
            "required_profile": "balanced",
            "required_route_class": "current_default",
            "allowed_evidence_sources": [
                "boussole-runtime-evidence.v1",
                "model-a-la-carte-advisory.v1",
            ],
        }
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        git(repo, "add", ".speculoos/boussole.yaml")
        git(repo, "commit", "-m", "add mismatched selected profile contract")
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
            repo,
            requested_profile="advisory",
            selection_id="cheap-default",
            ranked_recommendations=[
                {
                    "id": "cheap-default",
                    "profile": "cheap",
                    "route_class": "current_default",
                    "capability": "concise_planning",
                    "executor": "codex",
                }
            ],
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="advisory",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="cheap-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["evidence"])
        self.assertIn("required_profile must match", " ".join(report["blockers"]))

    def test_evidence_check_accepts_digest_pinned_external_advisory_selection(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["evidence"]["kind"], "boussole_runtime_evidence")
        self.assertEqual(report["evidence"]["input_kind"], "boussole_advisory_bundle")
        self.assertEqual(report["evidence"]["evidence_mode"], "advisory_bundle")
        self.assertEqual(report["evidence"]["selection_id"], "balanced-default")
        self.assertEqual(report["evidence"]["sha256"], digest)

    def test_advisory_bundle_cannot_approve_itself(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo, approved=True)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("needs a safe --advisory-selection", blockers)
        self.assertIn("unsupported fields: approved", blockers)

    def test_advisory_bundle_rejects_mismatched_or_stale_correlation(self) -> None:
        cases: dict[str, tuple[dict[str, object], dict[str, object], str]] = {
            "task": ({"task": "pr-wrong"}, {}, "task mismatch"),
            "step": ({"step": "review"}, {}, "step mismatch"),
            "head": ({"repo_head_sha": "1" * 40}, {}, "is stale"),
            "request": ({"request_digest": "2" * 64}, {}, "request_digest does not match"),
            "policy": ({"policy_digest": "3" * 64}, {}, "policy_digest does not match"),
            "selection": ({}, {"advisory_selection": "missing-id"}, "does not match a ranked recommendation"),
            "digest": ({}, {"expected_evidence_sha256": "4" * 64}, "SHA-256 does not match"),
        }
        for label, (bundle_overrides, arg_overrides, message) in cases.items():
            with self.subTest(label=label):
                repo = self.make_repo()
                bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo, **bundle_overrides)
                values: dict[str, object] = {
                    "profile": "balanced",
                    "step": "planning",
                    "task": "pr-287-boussole-advisory-bundle",
                    "evidence_file": str(bundle),
                    "expected_evidence_sha256": digest,
                    "advisory_selection": "balanced-default",
                    "advisory_context_digest": context_digest,
                    "advisory_request_digest": request_digest,
                }
                values.update(arg_overrides)

                exit_code, report = self.run_boussole(self.args(repo, "evidence-check", **values))

                self.assertEqual(exit_code, 1)
                self.assertIn(message, " ".join(report["blockers"]))

    def test_advisory_bundle_cannot_replay_across_contexts(self) -> None:
        repo = self.make_repo()
        bundle, digest, _, context_digest = self.write_advisory_bundle(repo)
        exit_code, changed = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                advisory=True,
                context=["different safe context"],
            )
        )
        self.assertEqual(exit_code, 0)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=changed["advisory_request"]["context_digest"],
                advisory_request_digest=changed["advisory_request"]["request_digest"],
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["evidence"])
        self.assertIn("context_digest does not match", " ".join(report["blockers"]))

    def test_advisory_bundle_cannot_mint_its_own_context_request_pair(self) -> None:
        repo = self.make_repo()
        bundle, _, _, context_digest = self.write_advisory_bundle(repo)
        payload = json.loads(bundle.read_text(encoding="utf-8"))
        forged_context_digest = hashlib.sha256(b"invented-context-not-from-resolve").hexdigest()
        forged_request_digest = _advisory_request_digest(
            "balanced",
            "planning",
            "pr-287-boussole-advisory-bundle",
            payload["repo_head_sha"],
            payload["policy_digest"],
            forged_context_digest,
        )
        payload["context_digest"] = forged_context_digest
        payload["request_digest"] = forged_request_digest
        raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        bundle.write_bytes(raw)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=hashlib.sha256(raw).hexdigest(),
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=forged_request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["evidence"])
        self.assertIn("context_digest does not match", " ".join(report["blockers"]))

    def test_advisory_bundle_rejects_case_or_whitespace_normalization(self) -> None:
        cases: dict[str, tuple[dict[str, object], dict[str, object], str]] = {
            "uppercase-context-digest": (
                {"context_digest": "A" * 64},
                {},
                "context_digest must be a lowercase SHA-256",
            ),
            "uppercase-request-digest": (
                {"request_digest": "A" * 64},
                {"advisory_request_digest": "A" * 64},
                "request_digest does not match",
            ),
            "whitespace-profile": (
                {
                    "ranked_recommendations": [
                        {
                            "id": "balanced-default",
                            "profile": " balanced ",
                            "route_class": "current_default",
                            "capability": "planning",
                            "executor": "codex",
                        }
                    ]
                },
                {},
                "must name a configured Boussole profile",
            ),
        }
        for label, (bundle_overrides, arg_overrides, message) in cases.items():
            with self.subTest(label=label):
                repo = self.make_repo()
                bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo, **bundle_overrides)
                values: dict[str, object] = {
                    "profile": "balanced",
                    "step": "planning",
                    "task": "pr-287-boussole-advisory-bundle",
                    "evidence_file": str(bundle),
                    "expected_evidence_sha256": digest,
                    "advisory_selection": "balanced-default",
                    "advisory_context_digest": context_digest,
                    "advisory_request_digest": request_digest,
                }
                values.update(arg_overrides)

                exit_code, report = self.run_boussole(self.args(repo, "evidence-check", **values))

                self.assertEqual(exit_code, 1)
                self.assertIsNone(report["evidence"])
                self.assertIn(message, " ".join(report["blockers"]))

        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo)
        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest.upper(),
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("lowercase SHA-256", " ".join(report["blockers"]))

    def test_advisory_bundle_rejects_a_pin_not_emitted_for_the_current_request(self) -> None:
        repo = self.make_repo()
        bundle, digest, _, context_digest = self.write_advisory_bundle(repo, request_digest="2" * 64)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest="2" * 64,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("does not match the current advisory request binding", " ".join(report["blockers"]))

    def test_advisory_bundle_rejects_dirty_config_after_request_resolution(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo)
        config_path = repo / ".speculoos/boussole.yaml"
        config_path.write_text(config_path.read_text(encoding="utf-8") + "\n# local drift\n", encoding="utf-8")

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("requires committed config matching exact repository HEAD", " ".join(report["blockers"]))

    def test_advisory_resolve_binds_policy_to_the_exact_loaded_head_bytes(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        forged_bytes, _ = self.forged_config_and_request(
            repo,
            capability="forged_planning",
        )

        with forged_first_boussole_config_read(config_path, forged_bytes):
            exit_code, report = self.run_boussole(
                self.args(
                    repo,
                    "resolve",
                    profile="balanced",
                    step="planning",
                    task="pr-287-boussole-advisory-bundle",
                    advisory=True,
                    context=["safe test context"],
                )
            )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["advisory_request"])
        self.assertIn(
            "committed config matching exact repository HEAD",
            " ".join(report["blockers"]),
        )

    def test_advisory_evidence_check_binds_policy_to_the_exact_loaded_head_bytes(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        forged_bytes, request = self.forged_config_and_request(
            repo,
            capability="forged_planning",
        )
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
            repo,
            request_override=request,
            ranked_recommendations=[
                {
                    "id": "balanced-default",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "forged_planning",
                    "executor": "codex",
                    "model_id": "public-balanced-alias",
                }
            ],
        )

        with forged_first_boussole_config_read(config_path, forged_bytes):
            exit_code, report = self.run_boussole(
                self.args(
                    repo,
                    "evidence-check",
                    profile="balanced",
                    step="planning",
                    task="pr-287-boussole-advisory-bundle",
                    evidence_file=str(bundle),
                    expected_evidence_sha256=digest,
                    advisory_selection="balanced-default",
                    advisory_context_digest=context_digest,
                    advisory_request_digest=request_digest,
                )
            )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["evidence"])
        self.assertIn(
            "requires committed config matching exact repository HEAD",
            " ".join(report["blockers"]),
        )

    def test_advisory_resolve_rejects_hidden_index_config_drift(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        git(repo, "update-index", "--assume-unchanged", ".speculoos/boussole.yaml")
        config_path.write_text(
            config_path.read_text(encoding="utf-8").replace("capability: planning", "capability: drifted"),
            encoding="utf-8",
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                advisory=True,
                context=["safe context"],
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["advisory_request"])
        self.assertIn("committed config matching exact repository HEAD", " ".join(report["blockers"]))

    def test_advisory_resolve_rejects_sensitive_context_without_echoing_it(self) -> None:
        repo = self.make_repo()
        sensitive_value = str(Path("/", "home", "never-echo-this"))

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                advisory=True,
                context=[sensitive_value],
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["advisory_request"])
        self.assertIn("contains secret-like or host-local material", " ".join(report["blockers"]))
        self.assertNotIn(sensitive_value, json.dumps(report))

    def test_direct_evidence_cannot_self_assert_advisory_normalization_fields(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(
            repo,
            evidence_mode="advisory_bundle",
            input_kind="boussole_advisory_bundle",
            selection_id="self-asserted",
            sha256="a" * 64,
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

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["evidence"]["evidence_mode"], "direct_runtime")
        self.assertNotIn("input_kind", report["evidence"])
        self.assertNotIn("selection_id", report["evidence"])
        self.assertNotIn("sha256", report["evidence"])

    def test_direct_evidence_cannot_use_the_reserved_advisory_source(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(repo, source="model-a-la-carte-advisory.v1")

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
        self.assertIn("must use the boussole_advisory_bundle kind", " ".join(report["blockers"]))

    def test_direct_evidence_rejects_advisory_correlation_inputs(self) -> None:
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
                expected_evidence_sha256="a" * 64,
                advisory_selection="balanced-default",
                advisory_context_digest="c" * 64,
                advisory_request_digest="b" * 64,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("require a boussole_advisory_bundle evidence kind", " ".join(report["blockers"]))

    def test_advisory_bundle_rejects_secret_bearing_nested_fields(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
            repo,
            ranked_recommendations=[
                {
                    "id": "balanced-default",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "api_key": "forbidden",
                }
            ],
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("secret-bearing keys", " ".join(report["blockers"]))

    def test_rejected_secret_bearing_model_is_not_echoed(self) -> None:
        for sensitive_model in (
            "sk-" + "never-echo-this-value",
            "AKIA" + "A1B2C3D4E5F6G7H8",
        ):
            with self.subTest(kind=sensitive_model[:4]):
                repo = self.make_repo()
                bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
                    repo,
                    ranked_recommendations=[
                        {
                            "id": "balanced-default",
                            "profile": "balanced",
                            "route_class": "current_default",
                            "capability": "planning",
                            "executor": "codex",
                            "model_id": sensitive_model,
                        }
                    ],
                )

                exit_code, report = self.run_boussole(
                    self.args(
                        repo,
                        "evidence-check",
                        profile="balanced",
                        step="planning",
                        task="pr-287-boussole-advisory-bundle",
                        evidence_file=str(bundle),
                        expected_evidence_sha256=digest,
                        advisory_selection="balanced-default",
                        advisory_context_digest=context_digest,
                        advisory_request_digest=request_digest,
                    )
                )

                self.assertEqual(exit_code, 1)
                self.assertIsNone(report["evidence"])
                self.assertNotIn(sensitive_model, json.dumps(report))

    def test_secret_shaped_selection_and_unknown_key_are_not_echoed(self) -> None:
        for location in ("selection", "unknown-key"):
            with self.subTest(location=location):
                repo = self.make_repo()
                sensitive = "AKIA" + "A1B2C3D4E5F6G7H8"
                overrides: dict[str, object] = {}
                if location == "unknown-key":
                    overrides[sensitive] = "not-used"
                bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo, **overrides)
                selection = sensitive if location == "selection" else "balanced-default"

                exit_code, report = self.run_boussole(
                    self.args(
                        repo,
                        "evidence-check",
                        profile="balanced",
                        step="planning",
                        task="pr-287-boussole-advisory-bundle",
                        evidence_file=str(bundle),
                        expected_evidence_sha256=digest,
                        advisory_selection=selection,
                        advisory_context_digest=context_digest,
                        advisory_request_digest=request_digest,
                    )
                )

                self.assertEqual(exit_code, 1)
                self.assertIsNone(report["evidence"])
                self.assertNotIn(sensitive, json.dumps(report))

    def test_advisory_selection_must_match_selected_profile_capability(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
            repo,
            ranked_recommendations=[
                {
                    "id": "balanced-default",
                    "profile": "balanced",
                    "route_class": "current_default",
                    "capability": "totally-wrong",
                    "executor": "codex",
                }
            ],
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["evidence"])
        self.assertIn("capability mismatch", " ".join(report["blockers"]))

    def test_advisory_bundle_rejects_sensitive_rationale_without_echoing_it(self) -> None:
        repo = self.make_repo()
        sensitive_rationale = "/tmp/private-rationale.log"
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(
            repo,
            rationale=sensitive_rationale,
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                evidence_file=str(bundle),
                expected_evidence_sha256=digest,
                advisory_selection="balanced-default",
                advisory_context_digest=context_digest,
                advisory_request_digest=request_digest,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["evidence"])
        self.assertNotIn(sensitive_rationale, json.dumps(report))

    def test_evidence_check_rejects_duplicate_json_keys(self) -> None:
        repo = self.make_repo()
        evidence = repo / ".speculoos/boussole-evidence.json"
        evidence.write_text(
            '{"schema_version":"0.1","kind":"boussole_runtime_evidence",'
            '"kind":"boussole_advisory_bundle"}',
            encoding="utf-8",
        )

        exit_code, report = self.run_boussole(
            self.args(repo, "evidence-check", profile="balanced", step="planning", evidence_file=str(evidence))
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("duplicate key", " ".join(report["blockers"]))

    def test_blocks_secret_bearing_config_keys(self) -> None:
        for key in ("api_key", "client_secret", "password", "authorization", "private_key"):
            with self.subTest(key=key):
                repo = self.make_repo()
                self.write_boussole(
                    repo,
                    advisory_bridge={
                        "provider": "model-a-la-carte",
                        "mode": "no-secret-advisory",
                        "writes": False,
                        key: "never-echo-this",
                    },
                )

                exit_code, report = self.run_boussole(self.args(repo, "list"))

                self.assertEqual(exit_code, 1)
                self.assertIn("secret-bearing keys", " ".join(report["blockers"]))
                self.assertNotIn("never-echo-this", json.dumps(report))

    def test_sensitive_config_key_is_not_echoed_in_facts(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        profile = config["profiles"].pop("balanced")
        sensitive_name = "/tmp/private-profile"
        config["profiles"][sensitive_name] = profile
        config["default_profile"] = sensitive_name
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

        exit_code, report = self.run_boussole(self.args(repo, "list"))

        self.assertEqual(exit_code, 1)
        self.assertNotIn(sensitive_name, json.dumps(report))
        self.assertIn("host-local material", " ".join(report["blockers"]))

    def test_sensitive_config_bridge_value_is_not_echoed_in_facts(self) -> None:
        repo = self.make_repo()
        sensitive_provider = "sk-" + "never-echo-provider"
        self.write_boussole(
            repo,
            advisory_bridge={
                "provider": sensitive_provider,
                "mode": "no-secret-advisory",
                "writes": False,
            },
        )

        exit_code, report = self.run_boussole(self.args(repo, "list"))

        self.assertEqual(exit_code, 1)
        self.assertNotIn(sensitive_provider, json.dumps(report))
        self.assertIn("secret-bearing", " ".join(report["blockers"]))

    def test_blocks_sensitive_config_values_without_echoing_them(self) -> None:
        for sensitive_value in ("/tmp/private-provider.log", "password" + "=never-echo-this"):
            with self.subTest(sensitive_value=sensitive_value.split("=")[0]):
                repo = self.make_repo()
                config_path = repo / ".speculoos/boussole.yaml"
                config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
                config["profiles"]["balanced"]["steps"]["planning"]["note"] = sensitive_value
                config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
                git(repo, "add", ".speculoos/boussole.yaml")
                git(repo, "commit", "-m", "add unsafe policy note")

                exit_code, report = self.run_boussole(
                    self.args(
                        repo,
                        "resolve",
                        profile="balanced",
                        step="planning",
                        task="pr-287-boussole-advisory-bundle",
                        advisory=True,
                    )
                )

                self.assertEqual(exit_code, 1)
                self.assertIsNone(report["advisory_request"])
                self.assertIn("host-local material", " ".join(report["blockers"]))
                self.assertNotIn(sensitive_value, json.dumps(report))

    def test_valid_yaml_with_unsupported_date_fails_closed(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        config_text = config_path.read_text(encoding="utf-8")
        config_path.write_text(
            config_text.replace("        effort: medium\n", "        effort: medium\n        note: 2026-07-17\n", 1),
            encoding="utf-8",
        )

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                advisory=True,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["advisory_request"])
        self.assertIn("unsupported", " ".join(report["blockers"]))

    def test_large_numeric_json_and_yaml_fail_closed(self) -> None:
        huge_number = "9" * 5000

        repo = self.make_repo()
        evidence = repo / ".speculoos/huge-number.json"
        evidence.write_text('{"value":' + huge_number + "}", encoding="utf-8")
        exit_code, report = self.run_boussole(
            self.args(repo, "evidence-check", profile="balanced", step="planning", evidence_file=str(evidence))
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("deeply nested or complex", " ".join(report["blockers"]))

        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        config_path.write_text(
            config_path.read_text(encoding="utf-8") + "\nlarge_number: " + huge_number + "\n",
            encoding="utf-8",
        )
        exit_code, report = self.run_boussole(self.args(repo, "list"))
        self.assertEqual(exit_code, 1)
        self.assertIn("deeply nested or complex", " ".join(report["blockers"]))

    def test_non_mapping_candidate_policy_fails_closed(self) -> None:
        repo = self.make_repo()
        config_path = repo / ".speculoos/boussole.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["profiles"]["cheap"]["overrides"]["planning"] = "not-a-policy"
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        git(repo, "add", ".speculoos/boussole.yaml")
        git(repo, "commit", "-m", "add malformed candidate policy")

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "resolve",
                profile="balanced",
                step="planning",
                task="pr-287-boussole-advisory-bundle",
                advisory=True,
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(report["advisory_request"])
        self.assertIn("policy must be a mapping", " ".join(report["blockers"]))

    def test_deeply_nested_json_fails_closed(self) -> None:
        repo = self.make_repo()
        evidence = repo / ".speculoos/deep-evidence.json"
        evidence.write_text('{"nested":' * 1200 + "null" + "}" * 1200, encoding="utf-8")

        exit_code, report = self.run_boussole(
            self.args(repo, "evidence-check", profile="balanced", step="planning", evidence_file=str(evidence))
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("deeply nested or complex", " ".join(report["blockers"]))
        self.assertIsNone(report["evidence"])

    def test_direct_runtime_evidence_preserves_symlink_compatibility(self) -> None:
        repo = self.make_repo()
        target = self.write_evidence(repo)
        link = repo / ".speculoos/linked-boussole-evidence.json"
        link.symlink_to(target.name)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-234-boussole-strict-contracts",
                evidence_file=str(link),
            )
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["evidence"]["kind"], "boussole_runtime_evidence")

    def test_evidence_check_rejects_relative_path_escaping_repo(self) -> None:
        repo = self.make_repo()
        evidence = self.write_evidence(repo)
        external = repo.parent / f"{repo.name}-external-evidence.json"
        external.write_bytes(evidence.read_bytes())
        self.addCleanup(external.unlink, missing_ok=True)

        exit_code, report = self.run_boussole(
            self.args(
                repo,
                "evidence-check",
                profile="balanced",
                step="planning",
                task="pr-234-boussole-strict-contracts",
                evidence_file=str(Path("..") / external.name),
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("must stay inside the repository", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["boussole_evidence_file"], "invalid")
        self.assertIsNone(report["evidence"])

    def test_advisory_bundle_rejects_symlink_without_normalizing_it(self) -> None:
        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo)
        link = repo / ".speculoos/linked-advisory-bundle.json"
        link.symlink_to(bundle.name)

        args = self.args(
            repo,
            "evidence-check",
            profile="balanced",
            step="planning",
            task="pr-287-boussole-advisory-bundle",
            evidence_file=str(link),
            expected_evidence_sha256=digest,
            advisory_selection="balanced-default",
            advisory_context_digest=context_digest,
            advisory_request_digest=request_digest,
        )
        with mock.patch.object(
            boussole_module.json,
            "loads",
            side_effect=AssertionError("symlinked advisory bundle must not be parsed"),
        ) as loads:
            report = boussole_module.collect_boussole_evidence_check(args)

        self.assertEqual(report["status"], "blocked")
        self.assertIn("no symlink components", " ".join(report["blockers"]))
        self.assertIsNone(report["evidence"])
        loads.assert_not_called()

    def test_advisory_bundle_rejects_fifo_and_ancestor_symlink(self) -> None:
        repo = self.make_repo()
        fifo = repo / ".speculoos/advisory.fifo"
        os.mkfifo(fifo)
        fifo_args = self.args(
            repo,
            "evidence-check",
            profile="balanced",
            step="planning",
            task="pr-287-boussole-advisory-bundle",
            evidence_file=str(fifo),
            expected_evidence_sha256="a" * 64,
            advisory_selection="balanced-default",
            advisory_context_digest="c" * 64,
            advisory_request_digest="b" * 64,
        )
        with mock.patch.object(
            boussole_module.json,
            "loads",
            side_effect=AssertionError("advisory FIFO must not be parsed"),
        ) as loads:
            report = boussole_module.collect_boussole_evidence_check(fifo_args)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("regular file", " ".join(report["blockers"]))
        self.assertIsNone(report["evidence"])
        loads.assert_not_called()

        repo = self.make_repo()
        bundle, digest, request_digest, context_digest = self.write_advisory_bundle(repo)
        alias = repo / ".speculoos/alias"
        alias.symlink_to(".", target_is_directory=True)
        linked_path = alias / bundle.name
        alias_args = self.args(
            repo,
            "evidence-check",
            profile="balanced",
            step="planning",
            task="pr-287-boussole-advisory-bundle",
            evidence_file=str(linked_path),
            expected_evidence_sha256=digest,
            advisory_selection="balanced-default",
            advisory_context_digest=context_digest,
            advisory_request_digest=request_digest,
        )
        with mock.patch.object(
            boussole_module.json,
            "loads",
            side_effect=AssertionError("ancestor-linked advisory bundle must not be parsed"),
        ) as loads:
            report = boussole_module.collect_boussole_evidence_check(alias_args)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("no symlink components", " ".join(report["blockers"]))
        self.assertIsNone(report["evidence"])
        loads.assert_not_called()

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
        evidence = self.write_evidence(repo, **{"_".join(("access", "token")): "not-allowed"})

        exit_code, report = self.run_boussole(
            self.args(repo, "evidence-check", profile="balanced", step="planning", evidence_file=str(evidence))
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("secret-bearing keys", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
