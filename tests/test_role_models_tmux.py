from __future__ import annotations

import json
import hashlib
import os
import stat
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from speculoos.cli import build_parser
from speculoos.role_models import (
    attest_cursor_stream_model,
    binding_sha256,
    canonical_role_bindings,
    capture_cursor_stream_invocation_session,
    load_cursor_catalog_evidence,
    reject_mismatch,
    validate_committed_role_contract,
    validate_cursor_catalog_evidence,
    validate_mergeguez_review_policy,
)
from speculoos.tmux_runtime import launch_tmux


class RoleModelsTmuxTests(unittest.TestCase):
    def valid_catalog_evidence(self, **overrides: object) -> dict[str, object]:
        entry = {
            "selector": "composer-2.5",
            "display_name": "Composer 2.5",
            "family": "composer-2.5",
            "variant": "standard",
            "fast": False,
        }
        entries = [entry]
        digest = lambda value: hashlib.sha256(  # noqa: E731 - compact fixture helper
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        payload: dict[str, object] = {
            "kind": "cursor_cli_model_catalog_evidence",
            "status": "verified",
            "catalog_verified": True,
            "captured_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "cli_version": "2026.07.21-abcdef0",
            "source_command": "agent --list-models",
            "catalog_sha256": digest(entries),
            "entry_sha256": digest(entry),
            "selector": "composer-2.5",
            "catalog_entry": entry,
            "catalog_entries": entries,
        }
        payload.update(overrides)
        return payload

    def test_legacy_contract_parses_but_committed_policy_refuses_its_reviewer(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        _, contract_errors = validate_committed_role_contract(repo)
        review = canonical_role_bindings()["review_model"]
        self.assertEqual(contract_errors, [])
        policy_errors = validate_mergeguez_review_policy(repo, review)
        self.assertEqual(len(policy_errors), 2)
        self.assertIn("legacy Mergeguez review adapter is disabled", policy_errors[0])
        self.assertIn("cannot satisfy the current required review policy", policy_errors[1])
        self.assertEqual(len(binding_sha256(review)), 64)

    def test_cursor_catalog_evidence_accepts_only_exact_standard_entry(self) -> None:
        binding = canonical_role_bindings()["code_model"]
        self.assertEqual(validate_cursor_catalog_evidence(binding, self.valid_catalog_evidence()), [])

    def test_cursor_catalog_evidence_rejects_missing_generic_and_fast_routes(self) -> None:
        binding = canonical_role_bindings()["fix_model"]
        self.assertTrue(validate_cursor_catalog_evidence(binding, None))
        generic = self.valid_catalog_evidence(selector="default")
        generic["catalog_entry"] = {**dict(generic["catalog_entry"]), "selector": "default"}
        self.assertIn("generic/default", " ".join(validate_cursor_catalog_evidence(binding, generic)))
        fast = self.valid_catalog_evidence(selector="composer-2.5-fast")
        fast["catalog_entry"] = {
            **dict(fast["catalog_entry"]),
            "selector": "composer-2.5-fast",
            "variant": "fast",
            "fast": True,
        }
        self.assertIn("fast=false", " ".join(validate_cursor_catalog_evidence(binding, fast)))

    def test_cursor_catalog_evidence_rejects_arbitrary_selector_and_unbound_digests(self) -> None:
        binding = canonical_role_bindings()["code_model"]
        arbitrary = self.valid_catalog_evidence(selector="totally-arbitrary")
        arbitrary_entry = {**dict(arbitrary["catalog_entry"]), "selector": "totally-arbitrary"}
        arbitrary["catalog_entry"] = arbitrary_entry
        arbitrary["catalog_entries"] = [arbitrary_entry]
        errors = " ".join(validate_cursor_catalog_evidence(binding, arbitrary))
        self.assertIn("exact Composer 2.5 standard selector", errors)
        self.assertIn("entry_sha256", errors)
        self.assertIn("catalog_sha256", errors)

    def test_cursor_catalog_evidence_rejects_stale_catalog(self) -> None:
        binding = canonical_role_bindings()["code_model"]
        stale = self.valid_catalog_evidence(
            captured_at=(datetime.now(UTC) - timedelta(days=8)).isoformat().replace("+00:00", "Z")
        )
        self.assertIn("stale", " ".join(validate_cursor_catalog_evidence(binding, stale)))

    def test_cursor_catalog_evidence_rejects_undeclared_private_fields(self) -> None:
        binding = canonical_role_bindings()["code_model"]
        top_level = self.valid_catalog_evidence(prompt="private prompt")
        self.assertIn(
            "declared sanitized fields",
            " ".join(validate_cursor_catalog_evidence(binding, top_level)),
        )

        nested = self.valid_catalog_evidence()
        entry = {**dict(nested["catalog_entry"]), "credential": "private"}
        nested["catalog_entry"] = entry
        nested["catalog_entries"] = [entry]
        errors = " ".join(validate_cursor_catalog_evidence(binding, nested))
        self.assertIn("catalog_entry must use only", errors)
        self.assertIn("every catalog_entries item", errors)

    def test_model_evidence_loader_rejects_paths_outside_repo(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            payload, errors = load_cursor_catalog_evidence(repo, "../catalog.json")
        self.assertIsNone(payload)
        self.assertIn("repo-contained", " ".join(errors))

    def test_cursor_stream_attestation_accepts_exact_actual_model_without_private_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stream = Path(directory) / "cursor.jsonl"
            stream.write_text(
                json.dumps(
                    {
                        "type": "system",
                        "subtype": "init",
                        "model": "Composer 2.5",
                        "session_id": "private-session-id",
                        "cwd": "/private/worktree",
                        "apiKeySource": "env",
                    }
                )
                + "\n"
                + json.dumps({"type": "assistant", "message": "private output"})
                + "\n",
                encoding="utf-8",
            )
            record, errors = attest_cursor_stream_model(
                stream,
                self.valid_catalog_evidence(),
                expected_session_id="private-session-id",
            )
        self.assertEqual(errors, [])
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["actual_model"], "Composer 2.5")
        self.assertEqual(record["requested_selector"], "composer-2.5")
        self.assertTrue(record["session_correlated"])
        self.assertEqual(
            set(record),
            {
                "kind",
                "status",
                "captured_at",
                "source_format",
                "requested_selector",
                "expected_display_name",
                "actual_model",
                "session_correlated",
                "catalog_entry_sha256",
                "sanitized_init_sha256",
            },
        )
        serialized = json.dumps(record)
        self.assertNotIn("private-session-id", serialized)
        self.assertNotIn("/private/worktree", serialized)
        self.assertNotIn("private output", serialized)
        self.assertNotIn("apiKeySource", serialized)
        self.assertNotIn("stream_sha256", record)
        self.assertNotIn("init_event_sha256", record)
        self.assertNotIn("session_sha256", record)

    def test_cursor_stream_invocation_capture_commits_only_launched_session_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stream = Path(directory) / "cursor.jsonl"
            stream.write_text(
                json.dumps(
                    {
                        "type": "system",
                        "subtype": "init",
                        "model": "Composer 2.5",
                        "session_id": "private-session-id",
                        "cwd": "/private/worktree",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            record, errors = capture_cursor_stream_invocation_session(
                stream, self.valid_catalog_evidence()
            )
        self.assertEqual(errors, [])
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(
            record["cursor_session_sha256"],
            hashlib.sha256("private-session-id".encode()).hexdigest(),
        )
        self.assertTrue(record["session_captured_from_launched_stream"])
        serialized = json.dumps(record)
        self.assertNotIn("private-session-id", serialized)
        self.assertNotIn("/private/worktree", serialized)

    def test_cursor_stream_attestation_rejects_invalid_evidence_and_ambiguous_streams(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stream = Path(directory) / "cursor.jsonl"
            valid_init = {
                "type": "system",
                "subtype": "init",
                "model": "Composer 2.5",
                "session_id": "private-session-id",
            }
            stream.write_text(json.dumps(valid_init) + "\n", encoding="utf-8")
            invalid_evidence = self.valid_catalog_evidence(status="unverified")
            record, errors = attest_cursor_stream_model(
                stream, invalid_evidence, expected_session_id="private-session-id"
            )
            self.assertIsNone(record)
            self.assertIn("valid current Cursor catalog evidence", " ".join(errors))

            stream.write_text(
                json.dumps(valid_init) + "\n" + json.dumps(valid_init) + "\n",
                encoding="utf-8",
            )
            record, errors = attest_cursor_stream_model(
                stream, self.valid_catalog_evidence(), expected_session_id="private-session-id"
            )
            self.assertIsNone(record)
            self.assertIn("exactly one system/init", " ".join(errors))

            stream.write_text(json.dumps(valid_init) + "\nnot-json\n", encoding="utf-8")
            record, errors = attest_cursor_stream_model(
                stream, self.valid_catalog_evidence(), expected_session_id="private-session-id"
            )
            self.assertIsNone(record)
            self.assertIn("valid UTF-8 JSON", " ".join(errors))

            missing_session = {**valid_init, "session_id": ""}
            stream.write_text(json.dumps(missing_session) + "\n", encoding="utf-8")
            record, errors = attest_cursor_stream_model(
                stream, self.valid_catalog_evidence(), expected_session_id="private-session-id"
            )
            self.assertIsNone(record)
            self.assertIn("session id", " ".join(errors))

            stream.write_text(json.dumps(valid_init) + "\n", encoding="utf-8")
            record, errors = attest_cursor_stream_model(
                stream, self.valid_catalog_evidence(), expected_session_id="different-session-id"
            )
            self.assertIsNone(record)
            self.assertIn("launched runtime session", " ".join(errors))

    def test_cursor_stream_attestation_rejects_actual_model_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stream = Path(directory) / "cursor.jsonl"
            stream.write_text(
                json.dumps(
                    {
                        "type": "system",
                        "subtype": "init",
                        "model": "Composer 2.5 Fast",
                        "session_id": "session-id",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            record, errors = attest_cursor_stream_model(
                stream, self.valid_catalog_evidence(), expected_session_id="session-id"
            )
        self.assertIsNone(record)
        self.assertIn("does not match", " ".join(errors))

    def test_mismatch_rejected(self) -> None:
        with self.assertRaises(ValueError):
            reject_mismatch(
                canonical_role_bindings()["code_model"],
                canonical_role_bindings("local-command")["code_model"],
            )

    def test_default_tmux_launch_is_plan_only_with_sanitized_digests(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = launch_tmux("speculoos-test", directory, ["echo", "ok"])
        self.assertEqual(result["status"], "planned")
        self.assertEqual(len(str(result["argv_sha256"])), 64)
        self.assertEqual(result["timeout_seconds"], 120)
        self.assertNotIn("argv", result)

    def test_fake_tmux_receives_one_safely_quoted_shell_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as private_directory:
            log = Path(directory) / "args"
            output = Path(private_directory) / "private-stream.jsonl"
            fake = Path(directory) / "tmux"
            fake_timeout = Path(directory) / "timeout"
            fake.write_text(
                "#!/bin/sh\n"
                "printf \"%s\\n\" \"$@\" > \"$TMUX_ARGS_LOG\"\n",
                encoding="utf-8",
            )
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            fake_timeout.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_timeout.chmod(fake_timeout.stat().st_mode | stat.S_IEXEC)
            with patch.dict(os.environ, {"TMUX_ARGS_LOG": str(log)}):
                result = launch_tmux(
                    "speculoos-test",
                    directory,
                    ["echo", "hello world"],
                    tmux=str(fake),
                    timeout_command=str(fake_timeout),
                    timeout_seconds=30,
                    confirm=True,
                    output_path=output,
                )
            self.assertEqual(result["status"], "started")
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                lines[-1],
                f"exec {fake_timeout} --foreground --signal=TERM --kill-after=5s 30s echo 'hello world' > {output} 2>&1",
            )
            self.assertEqual(result["timeout_seconds"], 30)
            self.assertNotIn(str(Path(directory).resolve()), json.dumps(result))

    def test_tmux_rejects_private_output_inside_runtime_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = launch_tmux(
                "speculoos-test",
                directory,
                ["echo", "ok"],
                confirm=True,
                output_path=Path(directory) / "private-stream.jsonl",
            )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("outside the runtime workdir", str(result["error"]))

    def test_tmux_duplicate_rejection_is_atomic_with_session_creation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "args"
            fake = Path(directory) / "tmux"
            fake_timeout = Path(directory) / "timeout"
            fake.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$1\" >> \"$TMUX_ARGS_LOG\"\n"
                "if [ \"$1\" = new-session ]; then exit 1; fi\n"
                "if [ \"$1\" = has-session ]; then exit 0; fi\n"
                "exit 2\n",
                encoding="utf-8",
            )
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            fake_timeout.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_timeout.chmod(fake_timeout.stat().st_mode | stat.S_IEXEC)
            with patch.dict(os.environ, {"TMUX_ARGS_LOG": str(log)}):
                result = launch_tmux(
                    "speculoos-test",
                    directory,
                    ["echo", "ok"],
                    tmux=str(fake),
                    timeout_command=str(fake_timeout),
                    confirm=True,
                )
            self.assertEqual(result["status"], "blocked")
            self.assertIn("already exists", str(result["error"]))
            self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["new-session", "has-session"])

    def test_tmux_cli_parser_preserves_top_level_command(self) -> None:
        args = build_parser().parse_args(
            [
                "tmux-launch",
                "--session",
                "work-one",
                "--workdir",
                ".",
                "--timeout-seconds",
                "30",
                "--",
                "echo",
                "ok",
            ]
        )
        self.assertEqual(args.command, "tmux-launch")
        self.assertEqual(args.timeout_seconds, 30)
        self.assertEqual(args.tmux_argv, ["--", "echo", "ok"])

    def test_tmux_rejects_non_positive_timeout_without_spawning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = launch_tmux(
                "speculoos-test",
                directory,
                ["echo", "ok"],
                timeout_seconds=0,
                confirm=True,
            )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("positive integer", str(result["error"]))

    def test_tmux_rejects_nul_argv_without_spawning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = launch_tmux(
                "speculoos-test",
                directory,
                ["echo", "bad\x00value"],
                confirm=True,
            )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("non-NUL", str(result["error"]))

    def test_tmux_rejects_unsafe_environment_names_and_newlines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for environment in ({"BAD-NAME": "x"}, {"SAFE": "x\nmalicious"}):
                result = launch_tmux(
                    "speculoos-test", directory, ["echo", "ok"],
                    environment=environment, confirm=True,
                )
                self.assertEqual(result["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
