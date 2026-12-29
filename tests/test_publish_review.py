from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos import publish_review
from speculoos.publish_review import publish_review_command


class PublishReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmpdir.name)
        subprocess.run(["git", "init", "-b", "dev"], cwd=self.repo, check=True, stdout=subprocess.PIPE)
        subprocess.run(["git", "config", "user.email", "tests@example.invalid"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Speculoos Tests"], cwd=self.repo, check=True)
        (self.repo / ".speculoos").mkdir()
        self.manifest = self.repo / ".speculoos" / "manifest.yaml"
        self.manifest.write_text(
            "review_policy:\n  mergeguez_review: {policy: primary}\n"
            "  required_pr_review: {primary: [mergeguez_review]}\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", ".speculoos/manifest.yaml"], cwd=self.repo, check=True)
        (self.repo / "README.md").write_text("# test\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=self.repo, check=True, stdout=subprocess.PIPE)
        subprocess.run(["git", "checkout", "-b", "feat/publish-review"], cwd=self.repo, check=True, stdout=subprocess.PIPE)
        (self.repo / "feature.txt").write_text("feature\n", encoding="utf-8")
        subprocess.run(["git", "add", "feature.txt"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-m", "feat: publish review"], cwd=self.repo, check=True, stdout=subprocess.PIPE)
        self.head_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.repo, text=True
        ).strip()
        (self.repo / "pr-body.md").write_text("## Summary\n\nReview gate.\n", encoding="utf-8")
        (self.repo / "commit-message.txt").write_text("feat: publish review\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def args(self, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(self.repo),
            "repo_slug": "fr-meyer/speculoos",
            "base": "dev",
            "task": "pr-302-fail-closed-publish-review",
            "branch": "feat/publish-review",
            "pr": None,
            "title": "feat: publish review gate",
            "pr_body": "pr-body.md",
            "commit_message": "commit-message.txt",
            "policy": ".speculoos/publish-policy.yaml",
            "expected_head_sha": None,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": False,
            "as_user": True,
            "expected_user_login": "fr-meyer",
            "force_with_lease": False,
            "force_review_request": False,
            "confirm_publish": False,
            "confirm_request_review": False,
            "dry_run": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_publish_review(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = publish_review_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def publish_check_ok(self) -> dict[str, object]:
        return {"status": "ok", "blockers": [], "checks": []}

    def pr_payload(self, head_sha: str | None = None) -> dict[str, object]:
        return {
            "repo": "fr-meyer/speculoos",
            "number": 302,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/302",
            "draft": False,
            "author": {"login": "fr-meyer", "type": "User"},
            "state": "open",
            "base": {"ref": "dev", "repo": "fr-meyer/speculoos", "sha": "c" * 40},
            "head": {"ref": "feat/publish-review", "repo": "fr-meyer/speculoos", "sha": head_sha or self.head_sha},
            "checks": {"ready": False, "combined_status": {"state": "pending", "total_count": 0}, "check_runs": [], "errors": []},
            "reviewers": {},
            "reviews": {"errors": [], "pull_request_reviews": []},
        }

    def test_retired_or_missing_review_policy_blocks_before_publication(self):
        self.manifest.write_text(
            "review_policy:\n  mergeguez_review: {policy: disabled}\n"
            "  required_pr_review: {primary: [pullfrog_review]}\n",
            encoding="utf-8",
        )
        for missing in (False, True):
            if missing:
                self.manifest.unlink()
            with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()), \
                    patch("speculoos.publish_review._run_text_command") as write:
                code, result = self.run_publish_review(
                    self.args(confirm_publish=True, confirm_request_review=True)
                )
            self.assertEqual(code, 1)
            self.assertEqual(result["status"], "blocked")
            write.assert_not_called()

    def test_dry_run_plans_without_writes(self) -> None:
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch("speculoos.publish_review._run_text_command") as broker_write:
                exit_code, report = self.run_publish_review(self.args(dry_run=True))
        self.assertEqual(exit_code, 0)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "planned")
        self.assertEqual(report["facts"]["expected_head_sha"], self.head_sha)

    def test_push_binds_broker_publication_to_expected_sha(self) -> None:
        args = self.args()
        with patch(
            "speculoos.publish_review._run_text_command",
            return_value=("pushed", None),
        ) as run_command:
            result, error = publish_review._run_push_branch(args, args.branch, self.head_sha)
        self.assertIsNone(error)
        self.assertEqual(result["output"], "pushed")
        command = run_command.call_args.args[0]
        self.assertEqual(command[-2:], ["--expected-sha", self.head_sha])

    def test_blocks_publish_check_before_writes(self) -> None:
        with patch(
            "speculoos.publish_review.collect_publish_check",
            return_value={"status": "blocked", "blockers": ["publish body missing Publication Boundary"], "checks": []},
        ):
            with patch("speculoos.publish_review._run_text_command") as broker_write:
                exit_code, report = self.run_publish_review(
                    self.args(confirm_publish=True, confirm_request_review=True)
                )
        self.assertEqual(exit_code, 1)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("publish body missing Publication Boundary", report["blockers"])

    def test_blocks_publish_check_status_without_blockers(self) -> None:
        with patch(
            "speculoos.publish_review.collect_publish_check",
            return_value={"status": "blocked", "blockers": [], "checks": []},
        ):
            with patch("speculoos.publish_review._run_text_command") as broker_write:
                exit_code, report = self.run_publish_review(
                    self.args(confirm_publish=True, confirm_request_review=True)
                )
        self.assertEqual(exit_code, 1)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("publish-check returned non-success status", " ".join(report["blockers"]))

    def test_blocks_malformed_publish_check_report_before_writes(self) -> None:
        with patch("speculoos.publish_review.collect_publish_check", return_value=None):
            with patch("speculoos.publish_review._run_text_command") as broker_write:
                exit_code, report = self.run_publish_review(
                    self.args(confirm_publish=True, confirm_request_review=True)
                )
        self.assertEqual(exit_code, 1)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("malformed dependency report", " ".join(report["blockers"]))

    def test_blocks_invalid_publish_check_blockers_shape_before_writes(self) -> None:
        with patch(
            "speculoos.publish_review.collect_publish_check",
            return_value={"status": "ok", "blockers": None, "checks": []},
        ):
            with patch("speculoos.publish_review._run_text_command") as broker_write:
                exit_code, report = self.run_publish_review(
                    self.args(confirm_publish=True, confirm_request_review=True)
                )
        self.assertEqual(exit_code, 1)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("invalid blockers", " ".join(report["blockers"]))

    def test_blocks_publish_check_exception_before_writes(self) -> None:
        with patch(
            "speculoos.publish_review.collect_publish_check",
            side_effect=RuntimeError("malformed publish-check response"),
        ):
            with patch("speculoos.publish_review._run_text_command") as broker_write:
                exit_code, report = self.run_publish_review(
                    self.args(confirm_publish=True, confirm_request_review=True)
                )
        self.assertEqual(exit_code, 1)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("publish-check dependency raised RuntimeError", " ".join(report["blockers"]))

    def test_live_sequence_pushes_creates_requests_and_rereads_state(self) -> None:
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch(
                "speculoos.publish_review._run_text_command",
                side_effect=[
                    ("pushed fr-meyer/speculoos:feat/publish-review", None),
                    ("https://github.com/fr-meyer/speculoos/pull/302", None),
                ],
            ) as broker_write:
                with patch(
                    "speculoos.publish_review.collect_request_review",
                    return_value={"status": "requested", "blockers": [], "checks": []},
                ) as request_review:
                    with patch("speculoos.publish_review._run_broker", return_value=(self.pr_payload(), None)):
                        exit_code, report = self.run_publish_review(
                            self.args(confirm_publish=True, confirm_request_review=True)
                        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "requested")
        self.assertEqual(report["facts"]["pr_number"], "302")
        self.assertEqual(report["facts"]["post_request_head_sha"], self.head_sha)
        self.assertEqual(broker_write.call_count, 2)
        request_review.assert_called_once()
        self.assertIsNone(getattr(request_review.call_args.args[0], "task", None))

    def test_blocks_existing_pr_scope_before_push(self) -> None:
        bad_scope = self.pr_payload()
        bad_scope["draft"] = True
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch("speculoos.publish_review._run_broker", return_value=(bad_scope, None)):
                with patch("speculoos.publish_review._run_text_command") as broker_write:
                    exit_code, report = self.run_publish_review(
                        self.args(pr="302", confirm_publish=True, confirm_request_review=True)
                    )
        self.assertEqual(exit_code, 1)
        broker_write.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("draft state", " ".join(report["blockers"]))

    def test_blocks_post_request_closed_pr(self) -> None:
        closed = self.pr_payload()
        closed["state"] = "closed"
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch(
                "speculoos.publish_review._run_text_command",
                side_effect=[
                    ("pushed fr-meyer/speculoos:feat/publish-review", None),
                    ("https://github.com/fr-meyer/speculoos/pull/302", None),
                ],
            ):
                with patch(
                    "speculoos.publish_review.collect_request_review",
                    return_value={"status": "requested", "blockers": [], "checks": []},
                ):
                    with patch("speculoos.publish_review._run_broker", return_value=(closed, None)):
                        exit_code, report = self.run_publish_review(
                            self.args(confirm_publish=True, confirm_request_review=True)
                        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("not open", " ".join(report["blockers"]))

    def test_blocks_request_review_status_without_blockers(self) -> None:
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch(
                "speculoos.publish_review._run_text_command",
                side_effect=[
                    ("pushed fr-meyer/speculoos:feat/publish-review", None),
                    ("https://github.com/fr-meyer/speculoos/pull/302", None),
                ],
            ):
                with patch(
                    "speculoos.publish_review.collect_request_review",
                    return_value={"status": "blocked", "blockers": [], "checks": []},
                ) as request_review:
                    with patch("speculoos.publish_review._run_broker") as post_request_state:
                        exit_code, report = self.run_publish_review(
                            self.args(confirm_publish=True, confirm_request_review=True)
                        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("request-review returned non-success status", " ".join(report["blockers"]))
        request_review.assert_called_once()
        post_request_state.assert_not_called()

    def test_blocks_request_review_exception_after_publish(self) -> None:
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch(
                "speculoos.publish_review._run_text_command",
                side_effect=[
                    ("pushed fr-meyer/speculoos:feat/publish-review", None),
                    ("https://github.com/fr-meyer/speculoos/pull/302", None),
                ],
            ) as broker_write:
                with patch(
                    "speculoos.publish_review.collect_request_review",
                    side_effect=RuntimeError("malformed request-review response"),
                ) as request_review:
                    with patch("speculoos.publish_review._run_broker") as post_request_state:
                        exit_code, report = self.run_publish_review(
                            self.args(confirm_publish=True, confirm_request_review=True)
                        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("request-review dependency raised RuntimeError", " ".join(report["blockers"]))
        self.assertEqual(broker_write.call_count, 2)
        request_review.assert_called_once()
        post_request_state.assert_not_called()

    def test_blocks_when_post_request_head_drifts(self) -> None:
        with patch("speculoos.publish_review.collect_publish_check", return_value=self.publish_check_ok()):
            with patch(
                "speculoos.publish_review._run_text_command",
                side_effect=[
                    ("pushed fr-meyer/speculoos:feat/publish-review", None),
                    ("https://github.com/fr-meyer/speculoos/pull/302", None),
                ],
            ):
                with patch(
                    "speculoos.publish_review.collect_request_review",
                    return_value={"status": "requested", "blockers": [], "checks": []},
                ):
                    with patch("speculoos.publish_review._run_broker", return_value=(self.pr_payload("b" * 40), None)):
                        exit_code, report = self.run_publish_review(
                            self.args(confirm_publish=True, confirm_request_review=True)
                        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("post-request PR head SHA mismatch", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
