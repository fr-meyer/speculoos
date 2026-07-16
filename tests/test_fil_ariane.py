from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from speculoos.artifacts import validate_artifact
from speculoos.epingles import fil_ariane_command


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

        rendered = json.dumps(first, sort_keys=True)
        self.assertNotIn(str(evidence), rendered)
        self.assertNotIn("tests.test_example", rendered)
        self.assertNotIn("src/speculoos/example.py", rendered)
        self.assertNotIn("stdout.txt", rendered)
        self.assertNotIn("stderr.txt", rendered)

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

        artifact_path = repo / ".speculoos/fil-ariane" / f"{self.task}.yaml"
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
            (
                "unsafe-private-ref",
                self.evidence_payload(),
                None,
                {"private_ref": "openclaw-private://runs/../secret"},
                "--private-ref must use openclaw-private://",
            ),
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


if __name__ == "__main__":
    unittest.main()
