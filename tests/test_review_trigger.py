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
            "reviewer": None,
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

    def run_review_trigger(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = review_trigger_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_legacy_trigger_is_disabled(self) -> None:
        with patch("subprocess.run") as subprocess_run:
            exit_code, report = self.run_review_trigger(self.args(confirm_trigger=True))
        self.assertEqual(exit_code, 1)
        subprocess_run.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["facts"]["trigger_execution"], "disabled")
        self.assertIn("request-review --reviewer mergeguez", " ".join(report["blockers"]))

    def test_legacy_trigger_is_disabled_even_in_dry_run(self) -> None:
        exit_code, report = self.run_review_trigger(self.args(dry_run=True))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("Legacy reviewer", report["checks"][0]["detail"])


if __name__ == "__main__":
    unittest.main()
