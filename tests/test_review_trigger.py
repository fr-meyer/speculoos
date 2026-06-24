from __future__ import annotations

import argparse
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from speculoos.review_trigger import review_trigger_command


class ReviewTriggerTests(unittest.TestCase):
    def args(self, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": ".",
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "reviewer": "pullfrog",
            "method": "dispatch",
            "pr": "41",
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-041-review-trigger-command",
            "expected_head_sha": "a" * 40,
            "ref": None,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": False,
            "force": False,
            "confirm_trigger": False,
            "dry_run": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def broker_payload(self, pullfrog_status: str = "missing", head_sha: str = "a" * 40) -> dict[str, object]:
        reviewers: dict[str, object] = {}
        if pullfrog_status != "missing":
            commit_id = "b" * 40 if pullfrog_status == "stale" else head_sha
            reviewers = {
                "pullfrog": {
                    "status": "approved" if pullfrog_status == "stale" else pullfrog_status,
                    "summary": "Pullfrog evidence.",
                    "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/41#pullfrog",
                    "updated_at": "2026-06-24T03:00:00Z",
                    "commit_id": commit_id,
                }
            }
        return {
            "repo": "fr-meyer/speculoos",
            "number": 41,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/41",
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "c" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-041-review-trigger-command",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": [], "errors": []},
            "reviewers": reviewers,
            "read_only": True,
        }

    def run_review_trigger(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = review_trigger_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_dry_run_reports_ready_without_triggering(self) -> None:
        with patch("speculoos.review_trigger._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.review_trigger._run_review_trigger") as trigger:
                exit_code, report = self.run_review_trigger(self.args(dry_run=True))
        self.assertEqual(exit_code, 0)
        trigger.assert_not_called()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["live_pullfrog_status"], "missing")

    def test_blocks_live_trigger_without_confirm_flag(self) -> None:
        with patch("speculoos.review_trigger._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.review_trigger._run_review_trigger") as trigger:
                exit_code, report = self.run_review_trigger(self.args())
        self.assertEqual(exit_code, 1)
        trigger.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("--confirm-trigger", " ".join(report["blockers"]))

    def test_dispatches_pullfrog_when_confirmed(self) -> None:
        trigger_payload = {"repo": "fr-meyer/speculoos", "number": 41, "workflow": "pullfrog.yml", "dispatched": True}
        with patch("speculoos.review_trigger._run_broker", return_value=(self.broker_payload(), None)):
            with patch(
                "speculoos.review_trigger._run_review_trigger",
                return_value=(trigger_payload, None),
            ) as trigger:
                exit_code, report = self.run_review_trigger(self.args(confirm_trigger=True))
        self.assertEqual(exit_code, 0)
        trigger.assert_called_once()
        self.assertEqual(report["status"], "triggered")
        self.assertEqual(report["facts"]["trigger_execution"], "performed")
        self.assertTrue(report["trigger_result"]["dispatched"])

    def test_blocks_when_pullfrog_is_already_current(self) -> None:
        with patch("speculoos.review_trigger._run_broker", return_value=(self.broker_payload("approved"), None)):
            with patch("speculoos.review_trigger._run_review_trigger") as trigger:
                exit_code, report = self.run_review_trigger(self.args(confirm_trigger=True))
        self.assertEqual(exit_code, 1)
        trigger.assert_not_called()
        self.assertIn("already current", " ".join(report["blockers"]))

    def test_allows_stale_pullfrog_trigger(self) -> None:
        with patch("speculoos.review_trigger._run_broker", return_value=(self.broker_payload("stale"), None)):
            with patch(
                "speculoos.review_trigger._run_review_trigger",
                return_value=({"repo": "fr-meyer/speculoos", "number": 41, "dispatched": True}, None),
            ):
                exit_code, report = self.run_review_trigger(self.args(confirm_trigger=True))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "stale")


if __name__ == "__main__":
    unittest.main()
