from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from speculoos.request_review import request_review_command


class RequestReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        # Exercise the legacy adapter against an explicit compatibility fixture,
        # not the committed repository policy, which now refuses this reviewer.
        self.legacy_temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.legacy_temp.cleanup)
        self.legacy_repo = Path(self.legacy_temp.name)
        directory = self.legacy_repo / ".speculoos"
        directory.mkdir()
        (directory / "manifest.yaml").write_text(
            "review_policy:\n"
            "  mergeguez_review:\n"
            "    policy: primary\n"
            "  required_pr_review:\n"
            "    primary: [mergeguez_review]\n",
            encoding="utf-8",
        )

    def args(self, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(self.legacy_repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "reviewer": "mergeguez",
            "pr": "41",
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-041-mergeguez-review-request",
            "expected_head_sha": "a" * 40,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": False,
            "force": False,
            "confirm_request": False,
            "dry_run": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def broker_payload(self, mergeguez_status: str = "missing", head_sha: str = "a" * 40) -> dict[str, object]:
        reviewers: dict[str, object] = {}
        if mergeguez_status != "missing":
            reviewed_head = "b" * 40 if mergeguez_status == "stale" else head_sha
            reviewers["mergeguez_review"] = {
                "status": "approved" if mergeguez_status == "stale" else mergeguez_status,
                "summary": "Mergeguez evidence.",
                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/41#mergeguez",
                "updated_at": "2026-07-08T03:00:00Z",
                "reviewed_head_sha": reviewed_head,
                "blocking_finding_count": "0",
            }
        return {
            "repo": "fr-meyer/speculoos",
            "number": 41,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/41",
            "author": {"login": "fr-meyer", "type": "User"},
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "c" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-041-mergeguez-review-request",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": [], "errors": []},
            "reviewers": reviewers,
            "read_only": True,
        }

    def run_request_review(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = request_review_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_legacy_request_cannot_ignore_explicit_task(self):
        from speculoos.cli import build_parser

        args = build_parser().parse_args([
            "request-review", "--repo", str(self.legacy_repo), "--pr", "41",
            "--expected-head-sha", "a" * 40, "--task", "missing-task",
            "--confirm-request", "--json",
        ])
        with (
            patch("speculoos.request_review._run_broker", return_value=(self.broker_payload(), None)) as read,
            patch("speculoos.request_review._run_mergeguez_review_request", return_value=({}, None)) as dispatch,
        ):
            code, report = self.run_request_review(args)
        self.assertEqual(code, 1)
        self.assertIn("cannot honor", " ".join(report["blockers"]))
        read.assert_not_called()
        dispatch.assert_not_called()

    def test_task_evidence_is_never_ignored_by_legacy_request(self):
        with patch("speculoos.request_review._run_broker") as broker:
            code, result = self.run_request_review(
                self.args(confirm_request=True, boussole_advisory_selection="any")
            )
        self.assertEqual(code, 1)
        self.assertIn("cannot honor", " ".join(result["blockers"]))
        broker.assert_not_called()

    def test_pullfrog_evidence_cannot_be_routed_to_legacy_request(self):
        for option in ({"pullfrog_receipt": "gate.json"}, {"check_review_threads": True}):
            with patch("speculoos.request_review._run_broker") as broker:
                code, result = self.run_request_review(self.args(confirm_request=True, **option))
                self.assertEqual(code, 1)
                self.assertIn("cannot honor", " ".join(result["blockers"]))
                broker.assert_not_called()

    def test_pullfrog_request_refuses_unpinned_base_before_broker_read(self):
        from speculoos.cli import build_parser

        args = build_parser().parse_args([
            "request-review", "--reviewer", "pullfrog", "--repo", str(self.legacy_repo),
            "--task", "test-1", "--pr", "1", "--repo-slug", "fr-meyer/speculoos",
            "--expected-head-sha", "1" * 40, "--expected-head-branch", "feat/example",
            "--confirm-request", "--json",
        ])
        with patch("speculoos.pullfrog_review._run_broker") as broker:
            code, result = self.run_request_review(args)
        self.assertEqual(code, 1)
        self.assertIn("base and head", " ".join(result["blockers"]))
        broker.assert_not_called()

    def test_dry_run_reports_ready_without_requesting(self) -> None:
        with patch("speculoos.request_review._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                exit_code, report = self.run_request_review(self.args(dry_run=True))
        self.assertEqual(exit_code, 0)
        request.assert_not_called()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "missing")
        self.assertEqual(report["facts"]["review_model"], "mergeguez_review")
        self.assertEqual(report["review_model_binding"]["policy_ref"], "manifest.review_policy.mergeguez_review")
        self.assertEqual(len(report["review_model_binding"]["sha256"]), 64)

    def test_blocks_live_request_without_confirm_flag(self) -> None:
        with patch("speculoos.request_review._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                exit_code, report = self.run_request_review(self.args())
        self.assertEqual(exit_code, 1)
        request.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("--confirm-request", " ".join(report["blockers"]))

    def test_blocks_when_manifest_review_policy_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            speculoos_dir = Path(tmp) / ".speculoos"
            speculoos_dir.mkdir()
            (speculoos_dir / "manifest.yaml").write_text(
                "release_policy:\n  branch_model: feature-branch-to-dev\n",
                encoding="utf-8",
            )
            with patch("speculoos.request_review._run_broker") as broker:
                with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                    exit_code, report = self.run_request_review(
                        self.args(repo=tmp, confirm_request=True)
                    )
        self.assertEqual(exit_code, 1)
        broker.assert_not_called()
        request.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("legacy Mergeguez review adapter is disabled", " ".join(report["blockers"]))

    def test_blocks_when_live_broker_cli_is_unavailable(self) -> None:
        exit_code, report = self.run_request_review(
            self.args(
                broker_command="/definitely/missing/speculoos-broker",
                confirm_request=True,
            )
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("failed to start", " ".join(report["blockers"]))

    def test_allows_pending_mergeguez_review_request(self) -> None:
        request_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 41,
            "commented": True,
        }
        with patch(
            "speculoos.request_review._run_broker",
            return_value=(self.broker_payload("pending"), None),
        ):
            with patch(
                "speculoos.request_review._run_mergeguez_review_request",
                return_value=(request_payload, None),
            ) as request:
                exit_code, report = self.run_request_review(self.args(confirm_request=True))
        self.assertEqual(exit_code, 0)
        request.assert_called_once()
        self.assertEqual(report["status"], "requested")
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "pending")

    def test_current_exact_head_review_is_not_marked_stale(self) -> None:
        with patch(
            "speculoos.request_review._run_broker",
            return_value=(self.broker_payload("approved"), None),
        ) as broker:
            with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                exit_code, report = self.run_request_review(self.args(dry_run=True, force=True))
        self.assertEqual(exit_code, 0)
        broker.assert_called_once()
        request.assert_not_called()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        self.assertNotIn("stale", " ".join(report["blockers"]).lower())

    def test_posts_mergeguez_request_when_confirmed(self) -> None:
        request_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 41,
            "commented": True,
            "comment_url": "https://github.com/fr-meyer/speculoos/pull/41#issuecomment-1",
        }
        with patch("speculoos.request_review._run_broker", return_value=(self.broker_payload(), None)):
            with patch(
                "speculoos.request_review._run_mergeguez_review_request",
                return_value=(request_payload, None),
            ) as request:
                exit_code, report = self.run_request_review(self.args(confirm_request=True))
        self.assertEqual(exit_code, 0)
        request.assert_called_once()
        self.assertEqual(report["status"], "requested")
        self.assertEqual(report["facts"]["request_execution"], "performed")
        self.assertTrue(report["request_result"]["commented"])

    def test_blocks_when_mergeguez_review_is_already_current(self) -> None:
        with patch(
            "speculoos.request_review._run_broker",
            return_value=(self.broker_payload("approved"), None),
        ):
            with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                exit_code, report = self.run_request_review(self.args(confirm_request=True))
        self.assertEqual(exit_code, 1)
        request.assert_not_called()
        self.assertIn("already current", " ".join(report["blockers"]))

    def test_allows_stale_mergeguez_review_request(self) -> None:
        with patch(
            "speculoos.request_review._run_broker",
            return_value=(self.broker_payload("stale"), None),
        ):
            with patch(
                "speculoos.request_review._run_mergeguez_review_request",
                return_value=({"repo": "fr-meyer/speculoos", "number": 41, "commented": True}, None),
            ):
                exit_code, report = self.run_request_review(self.args(confirm_request=True))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "stale")

    def test_blocks_current_mergeguez_review_with_blocking_findings(self) -> None:
        payload = self.broker_payload("approved")
        payload["reviewers"]["mergeguez_review"]["blocking_finding_count"] = "2"
        with patch("speculoos.request_review._run_broker", return_value=(payload, None)):
            with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                exit_code, report = self.run_request_review(self.args(confirm_request=True))
        self.assertEqual(exit_code, 1)
        request.assert_not_called()
        self.assertIn("blocking findings", " ".join(report["blockers"]))

    def test_blocks_mergeguez_request_on_mergeguez_authored_pr(self) -> None:
        payload = self.broker_payload()
        payload["author"] = {"login": "mergeguez[bot]", "type": "Bot"}
        with patch("speculoos.request_review._run_broker", return_value=(payload, None)):
            with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                exit_code, report = self.run_request_review(self.args(confirm_request=True))
        self.assertEqual(exit_code, 1)
        request.assert_not_called()
        self.assertIn("cannot submit native approval", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["live_pr_author_login"], "mergeguez[bot]")

    def test_blocks_actor_policy_configured_native_review_author(self) -> None:
        payload = self.broker_payload()
        payload["author"] = {"login": "reviewer-bot[bot]", "type": "Bot"}
        with tempfile.TemporaryDirectory() as tmp:
            speculoos_dir = Path(tmp) / ".speculoos"
            speculoos_dir.mkdir()
            shutil.copy(
                self.legacy_repo / ".speculoos" / "manifest.yaml",
                speculoos_dir / "manifest.yaml",
            )
            (speculoos_dir / "actors.json").write_text(
                json.dumps(
                    {
                        "defaults": {},
                        "profiles": {
                            "mergeguez_review": {
                                "forbidden_pr_author_logins_for_native_review": [
                                    "reviewer-bot[bot]"
                                ]
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            with patch("speculoos.request_review._run_broker", return_value=(payload, None)):
                with patch("speculoos.request_review._run_mergeguez_review_request") as request:
                    exit_code, report = self.run_request_review(
                        self.args(repo=tmp, confirm_request=True)
                    )
        self.assertEqual(exit_code, 1)
        request.assert_not_called()
        self.assertIn("reviewer-bot[bot]", " ".join(report["blockers"]))
        self.assertEqual(
            report["facts"]["forbidden_native_review_author_logins"],
            "reviewer-bot[bot]",
        )
        self.assertEqual(report["facts"]["forbidden_native_review_author_source"], "mergeguez_review")


if __name__ == "__main__":
    unittest.main()
