from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from speculoos.artifacts import validate_artifact
from speculoos import fil_ariane as fil_ariane_module
from speculoos.epingles import fil_ariane_command
from speculoos.fil_ariane import collect_record_run


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class FilArianeRecordRunTests(unittest.TestCase):
    task = "pr-283-fil-ariane-cockpit-run-ingest"

    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Speculoos Tests")
        git(repo, "config", "user.email", "speculoos-tests@example.invalid")
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def evidence_payload(self, **overrides: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": "0.2",
            "kind": "speculoos.cockpit-run",
            "run_id": "run-one",
            "attempt": 1,
            "started_at": "2026-07-16T01:00:00.000Z",
            "completed_at": "2026-07-16T01:00:01.000Z",
            "status": "succeeded",
            "resumable": False,
            "allowed_paths": ["src/speculoos/"],
            "changed_files": ["src/speculoos/example.py"],
            "command": ["python3", "-m", "unittest", "tests.test_example"],
            "duration_ms": 1000,
            "executor": "local-command",
            "exit_code": 0,
            "out_of_scope_files": [],
            "start_error": "",
            "stderr_file": "stderr.txt",
            "stdout_file": "stdout.txt",
            "task": self.task,
            "timed_out": False,
            "timeout_seconds": 30,
            "worker_may_merge": False,
            "worker_may_publish": False,
            "worker_output_role": "evidence",
        }
        payload.update(overrides)
        return payload

    def write_evidence(self, payload: object, *, raw: str | None = None) -> tuple[Path, str]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "run.json"
        if raw is None:
            raw = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        path.write_text(raw, encoding="utf-8")
        return path, hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def args(self, repo: Path, evidence: Path, digest: str | None, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "command": "fil-ariane",
            "fil_ariane_command": "record-run",
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "task": self.task,
            "run_evidence": str(evidence),
            "private_ref": f"openclaw-private://runs/speculoos/{self.task}/run-one",
            "expected_sha256": digest,
            "entry_id": None,
            "artifact_file": None,
            "confirm_record": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_command(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = fil_ariane_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_dry_run_proposes_deterministic_sanitized_entry_without_writing(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        args = self.args(repo, evidence, digest)

        first_exit, first = self.run_command(args)
        second_exit, second = self.run_command(args)

        self.assertEqual(first_exit, 0)
        self.assertEqual(second_exit, 0)
        self.assertEqual(first["status"], "planned")
        self.assertFalse(first["applied"])
        self.assertEqual(first["proposed_entry"], second["proposed_entry"])
        self.assertEqual(first["proposed_entry"]["sha256"], digest)
        self.assertEqual(first["proposed_entry"]["run_status"], "succeeded")
        self.assertEqual(first["proposed_entry"]["status"], "current")
        self.assertFalse((repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").exists())
        boundary_checks = [
            check
            for check in first["checks"]
            if check["name"] in {"write_boundary", "no_write_boundary"}
        ]
        self.assertEqual(
            boundary_checks,
            [
                {
                    "name": "no_write_boundary",
                    "status": "passed",
                    "detail": "no artifact write was confirmed",
                }
            ],
        )

        rendered = json.dumps(first, sort_keys=True)
        self.assertNotIn(str(evidence), rendered)
        self.assertNotIn("tests.test_example", rendered)
        self.assertNotIn("src/speculoos/example.py", rendered)
        self.assertNotIn("stdout.txt", rendered)
        self.assertNotIn("stderr.txt", rendered)

    def test_reprise_verify_context_is_validated_and_sanitized_before_proposal(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        context = {
            "workflow_transition": "reprise-verify",
            "finding_ids": ["missing-guard"],
            "requested_outcome": "resolved",
            "target_head_sha": "c" * 40,
            "compagnon": "local-command",
            "mode": "validation",
            "validation_sha256": "d" * 64,
            "evidence_ref": f"openclaw-private://runs/speculoos/{self.task}/run-one",
        }

        report = collect_record_run(
            self.args(repo, evidence, digest),
            transition_context=context,
        )

        self.assertEqual(report["status"], "planned")
        entry = report["proposed_entry"]
        self.assertEqual(entry["id"], "reprise-verify-run-one")
        transition = entry["reprise_verify"]
        self.assertEqual(transition["workflow_transition"], "reprise-verify")
        self.assertEqual(transition["finding_ids"], ["missing-guard"])
        self.assertEqual(transition["target_head_sha"], "c" * 40)
        self.assertEqual(transition["validation_sha256"], "d" * 64)
        self.assertNotIn(str(evidence), json.dumps(report, sort_keys=True))

    def test_invalid_reprise_verify_context_blocks_before_write(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        context = {
            "workflow_transition": "reprise-verify",
            "finding_ids": ["../unsafe"],
            "requested_outcome": "merged",
            "target_head_sha": "not-a-sha",
            "compagnon": "https://private.example",
            "mode": "implementation_handoff",
            "validation_sha256": "not-a-digest",
            "evidence_ref": "file:///private/run.json",
            "prompt": "do not accept unknown fields",
        }

        report = collect_record_run(
            self.args(repo, evidence, digest, confirm_record=True),
            transition_context=context,
        )

        self.assertEqual(report["status"], "blocked")
        blockers = " ".join(report["blockers"])
        self.assertIn("unsupported fields: prompt", blockers)
        self.assertIn("finding_ids must be a non-empty list of slug-safe ids", blockers)
        self.assertIn("requested_outcome is unsupported", blockers)
        self.assertIn("target_head_sha must be a 40-character", blockers)
        self.assertIn("compagnon must be a safe alias", blockers)
        self.assertIn("mode must be validation", blockers)
        self.assertFalse((repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").exists())

    def test_confirmed_record_creates_schema_valid_artifact(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())

        exit_code, report = self.run_command(
            self.args(repo, evidence, digest, confirm_record=True)
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "recorded")
        self.assertTrue(report["applied"])
        artifact_path = repo / ".speculoos/fil-ariane" / f"{self.task}.yaml"
        artifact = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        validation = validate_artifact(artifact, "fil_ariane")
        self.assertEqual(validation["blockers"], [])
        self.assertEqual(artifact["trail"], [report["proposed_entry"]])

    def test_confirmed_record_preserves_untracked_temp_pattern_file(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        artifact_dir = repo / ".speculoos/fil-ariane"
        artifact_dir.mkdir(parents=True)
        candidate = artifact_dir / f".{self.task}.yaml.0123456789abcdef.tmp"
        candidate.write_text("user material\n", encoding="utf-8")

        report = collect_record_run(
            self.args(repo, evidence, digest, confirm_record=True)
        )

        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["write_state"], "not_applied")
        self.assertEqual(candidate.read_text(encoding="utf-8"), "user material\n")
        self.assertFalse((artifact_dir / f"{self.task}.yaml").exists())

    def test_confirmed_record_preserves_tracked_temp_pattern_file(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        artifact_dir = repo / ".speculoos/fil-ariane"
        artifact_dir.mkdir(parents=True)
        candidate = artifact_dir / f".{self.task}.yaml.0123456789abcdef.tmp"
        candidate.write_text("tracked user material\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "track temp-pattern fixture")

        report = collect_record_run(
            self.args(repo, evidence, digest, confirm_record=True)
        )

        self.assertEqual(report["status"], "recorded")
        self.assertEqual(candidate.read_text(encoding="utf-8"), "tracked user material\n")
        self.assertTrue((artifact_dir / f"{self.task}.yaml").is_file())

    def test_confirmed_record_fsyncs_file_and_replacement_directory(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        real_fsync = os.fsync
        synced_kinds: list[str] = []

        def record_fsync(descriptor: int) -> None:
            mode = os.fstat(descriptor).st_mode
            synced_kinds.append(
                "directory" if stat.S_ISDIR(mode) else "regular"
            )
            real_fsync(descriptor)

        with mock.patch("speculoos.fil_ariane.os.fsync", side_effect=record_fsync):
            report = collect_record_run(
                self.args(repo, evidence, digest, confirm_record=True)
            )

        self.assertEqual(report["status"], "recorded")
        self.assertIn("regular", synced_kinds)
        self.assertIn("directory", synced_kinds)

    def test_directory_rename_during_replacement_is_indeterminate_not_recorded(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        artifact_dir = repo / ".speculoos/fil-ariane"
        detached_dir = repo / ".speculoos/fil-ariane-detached"
        real_rename = fil_ariane_module._atomic_artifact_rename

        def rename_parent_after_replace(*args: Any, **kwargs: Any) -> None:
            real_rename(*args, **kwargs)
            artifact_dir.rename(detached_dir)
            artifact_dir.mkdir()

        with mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=rename_parent_after_replace,
        ):
            report = collect_record_run(
                self.args(repo, evidence, digest, confirm_record=True)
            )

        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertIn(
            "artifact write is indeterminate after replacement",
            " ".join(report["blockers"]),
        )
        self.assertFalse((artifact_dir / f"{self.task}.yaml").exists())
        self.assertTrue((detached_dir / f"{self.task}.yaml").is_file())

    def test_head_lock_exit_during_replacement_is_indeterminate(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        expected_head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        from speculoos import fil_ariane as fil_ariane_module

        real_popen_git = fil_ariane_module.popen_git
        real_rename = fil_ariane_module._atomic_artifact_rename
        processes: list[subprocess.Popen[Any]] = []

        def capture_process(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
            process = real_popen_git(*args, **kwargs)
            processes.append(process)
            return process

        def terminate_lock_then_replace(*args: Any, **kwargs: Any) -> None:
            process = processes[-1]
            process.terminate()
            process.wait(timeout=5)
            git(repo, "commit", "--allow-empty", "-m", "advance after lock loss")
            real_rename(*args, **kwargs)

        with mock.patch(
            "speculoos.fil_ariane.popen_git",
            side_effect=capture_process,
        ), mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=terminate_lock_then_replace,
        ):
            report = collect_record_run(
                self.args(
                    repo,
                    evidence,
                    digest,
                    confirm_record=True,
                    expected_repo_head_sha=expected_head,
                )
            )

        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertNotEqual(
            subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip(),
            expected_head,
        )
        self.assertNotIn(
            "exact HEAD retained",
            [check["detail"] for check in report["checks"]],
        )

    def test_directory_fsync_failure_reports_indeterminate_applied_state(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        real_rename = fil_ariane_module._atomic_artifact_rename
        real_fsync = os.fsync
        replacement_done = False

        def mark_replacement(*args: Any, **kwargs: Any) -> None:
            nonlocal replacement_done
            real_rename(*args, **kwargs)
            replacement_done = True

        def fail_replacement_directory_fsync(descriptor: int) -> None:
            if replacement_done and stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError("simulated directory fsync failure")
            real_fsync(descriptor)

        with mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=mark_replacement,
        ), mock.patch(
            "speculoos.fil_ariane.os.fsync",
            side_effect=fail_replacement_directory_fsync,
        ):
            report = collect_record_run(
                self.args(repo, evidence, digest, confirm_record=True)
            )

        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertTrue(
            (repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").is_file()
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

    def test_replace_that_takes_effect_then_raises_is_indeterminate(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        real_rename = fil_ariane_module._atomic_artifact_rename

        def replace_then_raise(*args: Any, **kwargs: Any) -> None:
            real_rename(*args, **kwargs)
            raise OSError("ambiguous replacement result")

        with mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=replace_then_raise,
        ):
            report = collect_record_run(
                self.args(repo, evidence, digest, confirm_record=True)
            )

        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertTrue(
            (repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").is_file()
        )

    def test_destination_race_before_guarded_replace_is_indeterminate(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        expected_head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        real_replace = fil_ariane_module._replace_artifact_entry

        def move_temp_to_destination_then_continue(
            parent: int,
            temp_name: str,
            destination_name: str,
            original_destination: os.stat_result | None,
            expected_replacement: os.stat_result | None = None,
        ) -> tuple[os.stat_result, str]:
            os.rename(
                temp_name,
                destination_name,
                src_dir_fd=parent,
                dst_dir_fd=parent,
            )
            return real_replace(
                parent,
                temp_name,
                destination_name,
                original_destination,
                expected_replacement,
            )

        with mock.patch(
            "speculoos.fil_ariane._replace_artifact_entry",
            side_effect=move_temp_to_destination_then_continue,
        ):
            report = collect_record_run(
                self.args(
                    repo,
                    evidence,
                    digest,
                    confirm_record=True,
                    expected_repo_head_sha=expected_head,
                )
            )

        target = repo / ".speculoos/fil-ariane" / f"{self.task}.yaml"
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertEqual(report["facts"]["temporary_residue"], "unknown")
        self.assertTrue(target.is_file())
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

    def test_indeterminate_replace_survives_uncertain_lock_cleanup(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        expected_head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        real_cleanup = fil_ariane_module._wait_or_stop_git_process

        def fail_replace(*args: Any, **kwargs: Any) -> None:
            raise fil_ariane_module._indeterminate_write(
                "simulated replacement uncertainty",
                residue="unknown",
            )

        def clean_process_but_report_uncertain(
            process: subprocess.Popen[bytes],
            *,
            force_group_cleanup: bool,
            deadline: float,
        ) -> bool:
            real_cleanup(
                process,
                force_group_cleanup=force_group_cleanup,
                deadline=deadline,
            )
            return False

        with mock.patch(
            "speculoos.fil_ariane._replace_artifact_entry",
            side_effect=fail_replace,
        ), mock.patch(
            "speculoos.fil_ariane._wait_or_stop_git_process",
            side_effect=clean_process_but_report_uncertain,
        ):
            report = collect_record_run(
                self.args(
                    repo,
                    evidence,
                    digest,
                    confirm_record=True,
                    expected_repo_head_sha=expected_head,
                )
            )

        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertEqual(report["facts"]["temporary_residue"], "unknown")
        self.assertIn(
            "artifact write is indeterminate after replacement",
            " ".join(report["blockers"]),
        )
        self.assertNotIn(
            "repository HEAD changed before Fil d'Ariane write",
            report["blockers"],
        )

    def test_group_cleanup_never_signals_an_already_reaped_leader(self) -> None:
        process = mock.Mock()
        process.pid = 4242
        process.returncode = 0

        with mock.patch(
            "speculoos.fil_ariane._signal_git_process_group"
        ) as signal_group:
            confirmed = fil_ariane_module._wait_or_stop_git_process(
                process,
                force_group_cleanup=True,
                deadline=0.0,
            )

        self.assertFalse(confirmed)
        signal_group.assert_not_called()
        process.wait.assert_not_called()
        process.kill.assert_not_called()

    def test_group_cleanup_keeps_leader_unreaped_until_final_group_signal(self) -> None:
        process = mock.Mock()
        process.pid = 4242
        process.returncode = None

        def reap_after_signals(*, timeout: float) -> int:
            process.returncode = -signal.SIGKILL
            return process.returncode

        process.wait.side_effect = reap_after_signals
        with mock.patch(
            "speculoos.fil_ariane._signal_git_process_group"
        ) as signal_group, mock.patch(
            "speculoos.fil_ariane.time.sleep"
        ) as sleep:
            confirmed = fil_ariane_module._wait_or_stop_git_process(
                process,
                force_group_cleanup=True,
                deadline=0.0,
            )

        self.assertTrue(confirmed)
        self.assertEqual(
            signal_group.call_args_list,
            [
                mock.call(process, signal.SIGTERM),
                mock.call(process, signal.SIGKILL),
            ],
        )
        sleep.assert_called_once()
        process.wait.assert_called_once()
        process.kill.assert_not_called()

    def test_replacement_rejects_swapped_temp_and_concurrent_destination(self) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        temp_name = "pending.tmp"
        descriptor = os.open(output / temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            expected_temp = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        os.unlink(output / temp_name)
        (output / temp_name).write_text("other writer\n", encoding="utf-8")

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with self.assertRaises(OSError):
                fil_ariane_module._replace_artifact_entry(
                    parent,
                    temp_name,
                    "trail.yaml",
                    None,
                    expected_temp,
                )
        finally:
            os.close(parent)

        self.assertFalse((output / "trail.yaml").exists())
        self.assertEqual(
            (output / temp_name).read_text(encoding="utf-8"),
            "other writer\n",
        )

        second_temp_name = "second-pending.tmp"
        (output / second_temp_name).write_text("our replacement\n", encoding="utf-8")
        expected_second_temp = os.stat(output / second_temp_name)
        (output / "trail.yaml").write_text("concurrent destination\n", encoding="utf-8")
        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with self.assertRaises(OSError):
                fil_ariane_module._replace_artifact_entry(
                    parent,
                    second_temp_name,
                    "trail.yaml",
                    None,
                    expected_second_temp,
                )
        finally:
            os.close(parent)
        self.assertEqual(
            (output / "trail.yaml").read_text(encoding="utf-8"),
            "concurrent destination\n",
        )
        self.assertTrue((output / second_temp_name).exists())

    def test_atomic_replacement_preserves_raced_destination_and_blocks_hardlink_noop(
        self,
    ) -> None:
        repo = self.make_repo()
        output = repo / "output"
        output.mkdir()
        destination = output / "trail.yaml"
        destination.write_text("expected old trail\n", encoding="utf-8")
        expected_destination = os.stat(destination)
        temp_name = "pending.tmp"
        (output / temp_name).write_text("our new trail\n", encoding="utf-8")
        expected_temp = os.stat(output / temp_name)
        raced_source = output / "raced-in.yaml"
        raced_source.write_text("concurrent writer trail\n", encoding="utf-8")
        real_rename = fil_ariane_module._atomic_artifact_rename

        def race_destination_then_exchange(*args: Any, **kwargs: Any) -> None:
            os.replace(raced_source, destination)
            real_rename(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane._atomic_artifact_rename",
                    side_effect=race_destination_then_exchange,
                ),
                self.assertRaises(fil_ariane_module._ArtifactWriteIndeterminate),
            ):
                fil_ariane_module._replace_artifact_entry(
                    parent,
                    temp_name,
                    destination.name,
                    expected_destination,
                    expected_temp,
                )
        finally:
            os.close(parent)

        self.assertEqual(destination.read_text(encoding="utf-8"), "our new trail\n")
        self.assertEqual(
            (output / temp_name).read_text(encoding="utf-8"),
            "concurrent writer trail\n",
        )

        destination.unlink()
        (output / temp_name).write_text("hardlinked trail\n", encoding="utf-8")
        expected_temp = os.stat(output / temp_name)

        def link_destination_before_noreplace(*args: Any, **kwargs: Any) -> None:
            os.link(output / temp_name, destination)
            real_rename(*args, **kwargs)

        parent = os.open(output, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            with (
                mock.patch(
                    "speculoos.fil_ariane._atomic_artifact_rename",
                    side_effect=link_destination_before_noreplace,
                ),
                self.assertRaises(fil_ariane_module._ArtifactWriteIndeterminate),
            ):
                fil_ariane_module._replace_artifact_entry(
                    parent,
                    temp_name,
                    destination.name,
                    None,
                    expected_temp,
                )
        finally:
            os.close(parent)

        self.assertTrue(destination.samefile(output / temp_name))
        self.assertEqual(destination.read_text(encoding="utf-8"), "hardlinked trail\n")

    def test_post_replace_identity_probe_failure_is_indeterminate(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        real_rename = fil_ariane_module._atomic_artifact_rename
        real_entry_stat = fil_ariane_module._artifact_entry_stat
        replacement_done = False
        probe_failed = False

        def mark_replacement(*args: Any, **kwargs: Any) -> None:
            nonlocal replacement_done
            real_rename(*args, **kwargs)
            replacement_done = True

        def fail_first_post_replace_probe(
            *args: Any,
            **kwargs: Any,
        ) -> os.stat_result | None:
            nonlocal probe_failed
            if replacement_done and not probe_failed:
                probe_failed = True
                raise OSError("simulated post-replacement identity probe failure")
            return real_entry_stat(*args, **kwargs)

        with mock.patch(
            "speculoos.fil_ariane._atomic_artifact_rename",
            side_effect=mark_replacement,
        ), mock.patch(
            "speculoos.fil_ariane._artifact_entry_stat",
            side_effect=fail_first_post_replace_probe,
        ):
            report = collect_record_run(
                self.args(repo, evidence, digest, confirm_record=True)
            )

        self.assertTrue(probe_failed)
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["applied"])
        self.assertEqual(report["write_state"], "indeterminate")
        self.assertTrue(
            (repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").is_file()
        )

    def test_confirmed_record_requires_matching_expected_digest(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        target = repo / ".speculoos/fil-ariane" / f"{self.task}.yaml"

        missing_exit, missing = self.run_command(
            self.args(repo, evidence, None, confirm_record=True)
        )
        mismatch_exit, mismatch = self.run_command(
            self.args(repo, evidence, "0" * 64, confirm_record=True)
        )

        self.assertEqual(missing_exit, 1)
        self.assertIn("--expected-sha256 is required with --confirm-record", missing["blockers"])
        self.assertEqual(mismatch_exit, 1)
        self.assertIn("cockpit-run evidence SHA-256 does not match --expected-sha256", mismatch["blockers"])
        self.assertNotEqual(digest, "0" * 64)
        self.assertFalse(target.exists())

    def test_confirmed_record_appends_retry_lineage_and_blocks_duplicate(self) -> None:
        repo = self.make_repo()
        first_payload = self.evidence_payload(
            status="failed",
            resumable=True,
            exit_code=7,
        )
        first_evidence, first_digest = self.write_evidence(first_payload)
        first_exit, _ = self.run_command(
            self.args(repo, first_evidence, first_digest, confirm_record=True)
        )
        self.assertEqual(first_exit, 0)
        git(repo, "add", ".")
        git(repo, "commit", "-m", "record first run")

        retry_payload = self.evidence_payload(
            run_id="run-two",
            attempt=2,
            status="failed",
            resumable=True,
            exit_code=8,
            resume={
                "from_run_id": "run-one",
                "mode": "fresh-rerun",
                "restores_process_state": False,
            },
        )
        retry_evidence, retry_digest = self.write_evidence(retry_payload)
        retry_exit, retry_report = self.run_command(
            self.args(
                repo,
                retry_evidence,
                retry_digest,
                confirm_record=True,
                private_ref=f"openclaw-private://runs/speculoos/{self.task}/run-two",
            )
        )
        self.assertEqual(retry_exit, 0)
        self.assertEqual(retry_report["proposed_entry"]["resume_from_run"], "run-one")
        self.assertEqual(
            retry_report["facts"]["temporary_residue"],
            "displaced_preserved",
        )
        artifact_path = repo / ".speculoos/fil-ariane" / f"{self.task}.yaml"
        residue_files = list(
            artifact_path.parent.glob(f".{artifact_path.name}.*.tmp")
        )
        self.assertEqual(len(residue_files), 1)
        recovered = yaml.safe_load(residue_files[0].read_text(encoding="utf-8"))
        self.assertEqual(
            [entry["run_id"] for entry in recovered["trail"]],
            ["run-one"],
        )
        residue_files[0].unlink()

        artifact = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        self.assertEqual([entry["run_id"] for entry in artifact["trail"]], ["run-one", "run-two"])
        git(repo, "add", ".")
        git(repo, "commit", "-m", "record retry")
        before = artifact_path.read_text(encoding="utf-8")

        duplicate_exit, duplicate = self.run_command(
            self.args(
                repo,
                retry_evidence,
                retry_digest,
                confirm_record=True,
                private_ref=f"openclaw-private://runs/speculoos/{self.task}/run-two",
            )
        )
        self.assertEqual(duplicate_exit, 1)
        self.assertIn("Fil d'Ariane already contains this cockpit-run evidence", duplicate["blockers"])
        self.assertEqual(artifact_path.read_text(encoding="utf-8"), before)

    def test_concurrent_same_head_appends_fail_closed_without_overwrite(self) -> None:
        repo = self.make_repo()
        first_evidence, first_digest = self.write_evidence(self.evidence_payload())
        first = collect_record_run(
            self.args(repo, first_evidence, first_digest, confirm_record=True)
        )
        self.assertEqual(first["status"], "recorded")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "record baseline run")

        inputs: list[tuple[Path, str, str]] = []
        for run_id in ("run-two", "run-three"):
            evidence, digest = self.write_evidence(
                self.evidence_payload(run_id=run_id)
            )
            inputs.append((evidence, digest, run_id))

        barrier = threading.Barrier(2)
        reports: list[dict[str, Any]] = []
        reports_lock = threading.Lock()

        def append(evidence: Path, digest: str, run_id: str) -> None:
            barrier.wait(timeout=5)
            report = collect_record_run(
                self.args(
                    repo,
                    evidence,
                    digest,
                    confirm_record=True,
                    private_ref=(
                        f"openclaw-private://runs/speculoos/{self.task}/{run_id}"
                    ),
                )
            )
            with reports_lock:
                reports.append(report)

        threads = [
            threading.Thread(target=append, args=item, daemon=True)
            for item in inputs
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sorted(report["status"] for report in reports), ["blocked", "recorded"])

        artifact_path = repo / ".speculoos/fil-ariane" / f"{self.task}.yaml"
        artifact = yaml.safe_load(artifact_path.read_text(encoding="utf-8"))
        run_ids = [entry["run_id"] for entry in artifact["trail"]]
        self.assertEqual(len(run_ids), 2)
        self.assertEqual(run_ids[0], "run-one")
        self.assertEqual(len(set(run_ids)), 2)
        blocked = next(report for report in reports if report["status"] == "blocked")
        self.assertIn(
            "worktree must be clean before recording Fil d'Ariane evidence",
            blocked["blockers"],
        )

    def test_malformed_mismatched_or_unsafe_evidence_blocks_before_write(self) -> None:
        cases: list[tuple[str, object, str | None, dict[str, Any], str]] = [
            (
                "malformed-json",
                {},
                "{not-json\n",
                {},
                "cockpit-run evidence must be valid UTF-8 JSON",
            ),
            (
                "duplicate-json-key",
                {},
                '{"schema_version":"0.2","schema_version":"0.2"}\n',
                {},
                "cockpit-run evidence must be valid UTF-8 JSON",
            ),
            (
                "oversized-json",
                {},
                '"' + ("x" * 1_048_576) + '"',
                {},
                "cockpit-run evidence exceeds the 1 MiB input limit",
            ),
            (
                "mismatched-task",
                self.evidence_payload(task="pr-elsewhere"),
                None,
                {},
                "cockpit-run evidence task does not match --task",
            ),
            (
                "unsafe-authority",
                self.evidence_payload(worker_may_merge=True),
                None,
                {},
                "cockpit-run evidence must deny worker merge authority",
            ),
            *[
                (
                    f"unsafe-private-ref-{label}",
                    self.evidence_payload(),
                    None,
                    {"private_ref": value},
                    "--private-ref must use openclaw-private://",
                )
                for label, value in [
                    ("empty", "openclaw-private://"),
                    ("doubled-separator", "openclaw-private://runs//run-one"),
                    ("query", "openclaw-private://runs/run-one?opaque=value"),
                    ("fragment", "openclaw-private://runs/run-one#fragment"),
                    ("backslash", "openclaw-private://runs\\run-one"),
                    ("control", "openclaw-private://runs/run-one\nprivate"),
                    ("traversal", "openclaw-private://runs/../secret"),
                ]
            ],
            (
                "tampered-lineage",
                self.evidence_payload(
                    attempt=1,
                    resume={
                        "from_run_id": "run-one",
                        "mode": "fresh-rerun",
                        "restores_process_state": False,
                    },
                ),
                None,
                {},
                "cockpit-run evidence cannot resume from its own run_id",
            ),
        ]
        for label, payload, raw, arg_overrides, expected in cases:
            with self.subTest(label=label):
                repo = self.make_repo()
                evidence, digest = self.write_evidence(copy.deepcopy(payload), raw=raw)
                exit_code, report = self.run_command(
                    self.args(
                        repo,
                        evidence,
                        digest,
                        confirm_record=True,
                        **arg_overrides,
                    )
                )
                self.assertEqual(exit_code, 1)
                self.assertIn(expected, report["blockers"])
                if "private_ref" in arg_overrides:
                    rejected_ref = str(arg_overrides["private_ref"])
                    self.assertEqual(report["facts"]["private_ref"], "invalid")
                    if rejected_ref != "openclaw-private://":
                        self.assertNotIn(
                            rejected_ref,
                            json.dumps(report, sort_keys=True),
                        )
                self.assertFalse(
                    (repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").exists()
                )

    def test_artifact_target_cannot_escape_fil_ariane_root(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        outside = repo.parent / "outside.yaml"

        exit_code, report = self.run_command(
            self.args(
                repo,
                evidence,
                digest,
                confirm_record=True,
                artifact_file="../outside.yaml",
            )
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("--file must be a .yaml path under .speculoos/fil-ariane", report["blockers"])
        self.assertFalse(outside.exists())

    def test_confirmed_record_ignores_ambient_git_repository_overrides(self) -> None:
        repo = self.make_repo()
        other = self.make_repo()
        git(other, "commit", "--allow-empty", "-m", "other repository head")
        evidence, digest = self.write_evidence(self.evidence_payload())
        injected = {
            "GIT_DIR": str(other / ".git"),
            "GIT_WORK_TREE": str(other),
            "GIT_INDEX_FILE": str(other / ".git/index"),
            "GIT_OBJECT_DIRECTORY": str(other / ".git/objects"),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(other / ".git/objects"),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.worktree",
            "GIT_CONFIG_VALUE_0": str(other),
        }

        with mock.patch.dict(os.environ, injected, clear=False):
            report = collect_record_run(
                self.args(repo, evidence, digest, confirm_record=True)
            )

        self.assertEqual(report["status"], "recorded")
        self.assertTrue(
            (repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").is_file()
        )
        self.assertFalse((other / ".speculoos/fil-ariane").exists())

    def test_confirmed_record_ignores_replacement_objects_for_cleanliness(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        original_head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        (repo / "README.md").write_text("# Replacement tree\n", encoding="utf-8")
        git(repo, "add", "README.md")
        replacement_tree = subprocess.run(
            ["git", "-C", str(repo), "write-tree"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        replacement_commit = subprocess.run(
            ["git", "-C", str(repo), "commit-tree", replacement_tree],
            check=True,
            input="replacement commit\n",
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        git(repo, "replace", original_head, replacement_commit)
        self.assertEqual(
            subprocess.run(
                ["git", "-C", str(repo), "status", "--porcelain"],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.strip(),
            "",
        )

        exit_code, report = self.run_command(
            self.args(repo, evidence, digest, confirm_record=True)
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("worktree must be clean before recording Fil d'Ariane evidence", report["blockers"])
        self.assertFalse((repo / ".speculoos/fil-ariane" / f"{self.task}.yaml").exists())

    def test_confirmed_record_rejects_clean_committed_symlinked_fil_ariane_root(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        metadata = repo / ".speculoos"
        redirected = metadata / "redirected-trails"
        redirected.mkdir(parents=True)
        (redirected / ".keep").write_text("keep\n", encoding="utf-8")
        (metadata / "fil-ariane").symlink_to("redirected-trails", target_is_directory=True)
        git(repo, "add", ".speculoos")
        git(repo, "commit", "-m", "add symlinked trail root")
        self.assertEqual(
            subprocess.run(
                ["git", "-C", str(repo), "status", "--porcelain"],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.strip(),
            "",
        )

        exit_code, report = self.run_command(
            self.args(repo, evidence, digest, confirm_record=True)
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("--file must be a .yaml path under .speculoos/fil-ariane", report["blockers"])
        self.assertIn(
            "existing Fil d'Ariane artifact must be a bounded regular file under non-symlink directories",
            report["blockers"],
        )
        self.assertFalse((redirected / f"{self.task}.yaml").exists())

    def test_artifact_target_cannot_escape_through_symlinked_metadata_root(self) -> None:
        repo = self.make_repo()
        evidence, digest = self.write_evidence(self.evidence_payload())
        outside_temp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_temp.cleanup)
        outside = Path(outside_temp.name)
        (repo / ".speculoos").symlink_to(outside, target_is_directory=True)

        exit_code, report = self.run_command(
            self.args(repo, evidence, digest, confirm_record=True)
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("--file must be a .yaml path under .speculoos/fil-ariane", report["blockers"])
        self.assertFalse((outside / "fil-ariane" / f"{self.task}.yaml").exists())

    def test_module_imports_when_fcntl_is_unavailable(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        script = """
import builtins
original_import = builtins.__import__
def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name == 'fcntl':
        raise ImportError('fcntl unavailable')
    return original_import(name, globals, locals, fromlist, level)
builtins.__import__ = guarded_import
import speculoos.fil_ariane
print('imported')
"""
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(project_root / "src")

        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=project_root,
            env=environment,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "imported")


if __name__ == "__main__":
    unittest.main()
