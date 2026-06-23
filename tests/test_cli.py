from __future__ import annotations

import contextlib
import io
import unittest

from speculoos import __version__
from speculoos.cli import build_parser, main


class CliTests(unittest.TestCase):
    def test_version_metadata(self) -> None:
        self.assertEqual(__version__, "0.4.0")

    def test_help_includes_program_name(self) -> None:
        parser = build_parser()
        help_text = parser.format_help()
        self.assertIn("speculoos", help_text)
        self.assertIn("Spec-driven", help_text)

    def test_main_prints_help_by_default(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main([])
        self.assertEqual(exit_code, 0)
        self.assertIn("usage: speculoos", stdout.getvalue())

    def test_status_subcommand_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["status", "--repo", ".", "--json"])
        self.assertEqual(args.command, "status")
        self.assertEqual(args.repo, ".")
        self.assertTrue(args.json)

    def test_preflight_alias_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["ready", "--task", "pr-004-example"])
        self.assertEqual(args.command, "ready")
        self.assertEqual(args.task, "pr-004-example")

    def test_validate_subcommand_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["validate", "--validation", "python3 --version"])
        self.assertEqual(args.command, "validate")
        self.assertEqual(args.validations, ["python3 --version"])

    def test_planner_subcommands_are_registered(self) -> None:
        parser = build_parser()
        for command in (
            "start",
            "surface-sync",
            "close",
            "debrief",
            "release-plan",
            "actors",
            "auth",
            "merge-plan",
            "review-evidence",
        ):
            args = parser.parse_args([command])
            self.assertEqual(args.command, command)

    def test_auth_status_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "auth",
                "status",
                "--actor",
                "user_api",
                "--role",
                "merge_actor",
                "--broker-command",
                "/home/node/.openclaw/bin/mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-status-check",
                "--json",
            ]
        )
        self.assertEqual(args.command, "auth")
        self.assertEqual(args.auth_action, "status")
        self.assertEqual(args.actor, "user_api")
        self.assertEqual(args.role, "merge_actor")
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_status_check)
        self.assertTrue(args.json)

    def test_merge_plan_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "merge-plan",
                "--pr",
                "17",
                "--expected-head-sha",
                "a" * 40,
                "--actor",
                "user_api",
                "--live-check",
                "--broker-command",
                "/home/node/.openclaw/bin/mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
            ]
        )
        self.assertEqual(args.command, "merge-plan")
        self.assertEqual(args.pr, "17")
        self.assertEqual(args.actor, "user_api")
        self.assertTrue(args.live_check)
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_with_project_token)

    def test_review_evidence_live_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "review-evidence",
                "--pr",
                "33",
                "--expected-head-sha",
                "a" * 40,
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-033-live-review-evidence",
                "--live-check",
                "--broker-command",
                "/home/node/.openclaw/bin/mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
            ]
        )
        self.assertEqual(args.command, "review-evidence")
        self.assertEqual(args.pr, "33")
        self.assertEqual(args.expected_base, "dev")
        self.assertEqual(args.expected_head_branch, "speculoos/pr-033-live-review-evidence")
        self.assertTrue(args.live_check)
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_with_project_token)


if __name__ == "__main__":
    unittest.main()
