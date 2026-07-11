from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from speculoos.tourniquet_runtime import receiver_command, worker_command
from speculoos.webhooks import compute_github_signature


class TourniquetRuntimeTests(unittest.TestCase):
    secret_env = "SPECULOOS_TEST_TOURNIQUET_SECRET"

    def setUp(self) -> None:
        self.previous_secret = os.environ.get(self.secret_env)
        os.environ[self.secret_env] = "test-secret"

    def tearDown(self) -> None:
        if self.previous_secret is None:
            os.environ.pop(self.secret_env, None)
        else:
            os.environ[self.secret_env] = self.previous_secret

    def payload(self) -> bytes:
        return json.dumps(
            {
                "action": "created",
                "installation": {"id": 42},
                "repository": {
                    "id": 99,
                    "full_name": "fr-meyer/speculoos",
                    "private": True,
                    "default_branch": "dev",
                },
                "issue": {"number": 228, "pull_request": {"url": "https://api.github.test/prs/228"}},
                "comment": {
                    "id": 123,
                    "body": "@mergeguez review",
                    "author_association": "OWNER",
                },
                "sender": {"id": 7, "login": "fr-meyer", "type": "User"},
            },
            sort_keys=True,
        ).encode("utf-8")

    def receiver_args(
        self,
        queue_root: Path,
        payload_file: Path,
        signature: str | None,
        **overrides: Any,
    ) -> argparse.Namespace:
        values: dict[str, Any] = {
            "repo": ".",
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-228-tourniquet-runtime-dry-run",
            "config": None,
            "queue_root": str(queue_root),
            "webhook_secret_env": self.secret_env,
            "webhook_secret_file_env": "SPECULOOS_TEST_TOURNIQUET_SECRET_FILE",
            "payload_file": str(payload_file),
            "signature": signature,
            "event": "issue_comment",
            "delivery": "delivery-1",
            "host": "127.0.0.1",
            "port": 8765,
            "path": "/hooks/github",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def worker_args(self, queue_root: Path, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "repo": ".",
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-228-tourniquet-runtime-dry-run",
            "config": None,
            "queue_root": str(queue_root),
            "mode": "dry-run",
            "once": True,
            "max_jobs": 1,
            "poll_interval_seconds": 0,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_command(self, command: Any, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_receiver_enqueues_sanitized_job_and_dedupes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            queue_root = Path(temp) / "queue"
            payload_path = Path(temp) / "payload.json"
            payload = self.payload()
            payload_path.write_bytes(payload)
            signature = compute_github_signature(payload, "test-secret")

            exit_code, report = self.run_command(
                receiver_command,
                self.receiver_args(queue_root, payload_path, signature),
            )

            self.assertEqual(exit_code, 0)
            self.assertEqual(report["status"], "queued")
            queued_path = Path(report["queue_path"])
            self.assertTrue(queued_path.is_file())
            queued = json.loads(queued_path.read_text(encoding="utf-8"))
            self.assertFalse(queued["raw_payload_stored"])
            self.assertNotIn("raw_payload", queued)
            self.assertEqual(queued["comment"]["body_length"], len("@mergeguez review"))
            self.assertNotIn("body", queued["comment"])

            duplicate_code, duplicate = self.run_command(
                receiver_command,
                self.receiver_args(queue_root, payload_path, signature),
            )

            self.assertEqual(duplicate_code, 0)
            self.assertEqual(duplicate["status"], "duplicate")
            self.assertEqual(duplicate["job_id"], report["job_id"])

    def test_receiver_rejects_invalid_signature_before_enqueue(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            queue_root = Path(temp) / "queue"
            payload_path = Path(temp) / "payload.json"
            payload_path.write_bytes(self.payload())

            exit_code, report = self.run_command(
                receiver_command,
                self.receiver_args(queue_root, payload_path, "sha256=bad"),
            )

            self.assertEqual(exit_code, 1)
            self.assertEqual(report["status"], "blocked")
            self.assertIn("signature verification failed", " ".join(report["blockers"]))
            self.assertFalse((queue_root / "queued").exists())

    def test_worker_completes_dry_run_job_without_external_publication(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            queue_root = Path(temp) / "queue"
            payload_path = Path(temp) / "payload.json"
            payload = self.payload()
            payload_path.write_bytes(payload)
            signature = compute_github_signature(payload, "test-secret")
            self.run_command(receiver_command, self.receiver_args(queue_root, payload_path, signature))

            exit_code, report = self.run_command(worker_command, self.worker_args(queue_root))

            self.assertEqual(exit_code, 0)
            self.assertEqual(report["status"], "completed")
            self.assertFalse(report["write_boundary"]["external_calls"])
            self.assertFalse(report["write_boundary"]["model_calls"])
            self.assertFalse(report["write_boundary"]["review_publication"])
            completed_path = Path(report["processed"][0]["completed_path"])
            completed = json.loads(completed_path.read_text(encoding="utf-8"))
            self.assertTrue(completed["dry_run_result"]["policy_checked"])
            self.assertFalse(completed["dry_run_result"]["review_publication"])

    def test_worker_rejects_live_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            exit_code, report = self.run_command(
                worker_command,
                self.worker_args(Path(temp) / "queue", mode="live"),
            )

            self.assertEqual(exit_code, 1)
            self.assertEqual(report["status"], "blocked")
            self.assertIn("only --mode dry-run", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
