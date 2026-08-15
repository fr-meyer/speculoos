from __future__ import annotations

import argparse
import json
import tempfile
import unittest
from pathlib import Path

from speculoos.publish_rereview_plan import collect_publish_rereview_plan


class PublishRereviewPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.old_head = "a" * 40
        self.new_head = "b" * 40
        self.pre = self._pr(self.old_head)
        self.publication = {
            "status": "published",
            "repo": "fr-meyer/speculoos",
            "number": 321,
            "base": "dev",
            "branch": "feature/repair",
            "old_head_sha": self.old_head,
            "new_head_sha": self.new_head,
        }
        self.request = {
            "status": "completed",
            "repo": "fr-meyer/speculoos",
            "number": 321,
            "base": "dev",
            "branch": "feature/repair",
            "expected_head_sha": self.new_head,
            "reviewer": "mergeguez",
            "requested": True,
        }
        self.post = self._pr(self.new_head)
        self.post["mergeguez_review"] = {"status": "pending", "reviewed_head_sha": self.new_head}

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _write(self, name: str, value: object) -> str:
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return str(path)

    def _args(self, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(self.root),
            "repo_slug": "fr-meyer/speculoos",
            "base": "dev",
            "branch": "feature/repair",
            "pr": "321",
            "pre_state": self._write("pre.json", self.pre),
            "publication_receipt": self._write("publication.json", self.publication),
            "review_request_receipt": self._write("request.json", self.request),
            "post_state": self._write("post.json", self.post),
            "expected_old_head_sha": None,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def _pr(self, head_sha: str) -> dict[str, object]:
        return {
            "repo": "fr-meyer/speculoos",
            "number": 321,
            "state": "open",
            "draft": False,
            "base": {"repo": "fr-meyer/speculoos", "ref": "dev"},
            "head": {"repo": "fr-meyer/speculoos", "ref": "feature/repair", "sha": head_sha},
        }

    def test_verifies_completed_receipts_without_proposing_duplicate_writes(self) -> None:
        report = collect_publish_rereview_plan(self._args())
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["phase"], "post_request_verified")
        self.assertEqual(report["facts"]["fresh_head_sha"], self.new_head)
        self.assertEqual(report["facts"]["writes_performed"], [])
        self.assertEqual(report["execution_boundary"]["proposed_operations"], [])
        self.assertEqual(report["publication_evidence"]["status"], "verified_completed")
        self.assertEqual(report["review_request_evidence"]["observed_head_sha"], self.new_head)
        self.assertNotIn("publication_proposal", report)
        self.assertNotIn("review_request_proposal", report)

    def test_verifies_separate_old_and_new_publication_head_bindings(self) -> None:
        publication = dict(self.publication)
        publication["expected_head_sha"] = self.old_head

        report = collect_publish_rereview_plan(
            self._args(publication_receipt=self._write("both-heads.json", publication))
        )

        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["facts"]["fresh_head_sha"], self.new_head)
        self.assertEqual(report["publication_evidence"]["status"], "verified_completed")

    def test_blocks_conflicting_publication_old_head_bindings(self) -> None:
        publication = dict(self.publication)
        publication["expected_head_sha"] = "c" * 40

        report = collect_publish_rereview_plan(
            self._args(publication_receipt=self._write("conflicting-heads.json", publication))
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("publication old head mismatch", " ".join(report["blockers"]))

    def test_blocks_noncanonical_repository_slug(self) -> None:
        report = collect_publish_rereview_plan(self._args(repo_slug="owner/.."))

        self.assertEqual(report["status"], "blocked")
        self.assertIn(
            "a valid --repo-slug or pre-publish repository is required",
            report["blockers"],
        )

    def test_blocks_pre_publish_head_drift(self) -> None:
        pre = self._pr("c" * 40)
        report = collect_publish_rereview_plan(self._args(pre_state=self._write("drift.json", pre)))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("publication old head mismatch", " ".join(report["blockers"]))

    def test_blocks_publication_without_fresh_head(self) -> None:
        publication = dict(self.publication)
        publication["new_head_sha"] = self.old_head
        report = collect_publish_rereview_plan(
            self._args(publication_receipt=self._write("same.json", publication))
        )
        self.assertEqual(report["status"], "blocked")
        self.assertIn("fresh head", " ".join(report["blockers"]))

    def test_blocks_nonterminal_publication_status(self) -> None:
        publication = dict(self.publication)
        publication["status"] = "accepted"
        report = collect_publish_rereview_plan(
            self._args(publication_receipt=self._write("accepted.json", publication))
        )
        self.assertEqual(report["status"], "blocked")
        self.assertIn("publication did not explicitly succeed", " ".join(report["blockers"]))

    def test_blocks_acknowledged_but_incomplete_review_request(self) -> None:
        request = dict(self.request)
        request["status"] = "accepted"
        report = collect_publish_rereview_plan(
            self._args(review_request_receipt=self._write("accepted-request.json", request))
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("review-request did not explicitly succeed", " ".join(report["blockers"]))
        self.assertEqual(report["review_request_evidence"]["status"], "blocked")

    def test_blocks_count_only_or_missing_request_evidence(self) -> None:
        request = dict(self.request)
        request.pop("requested")
        report = collect_publish_rereview_plan(
            self._args(review_request_receipt=self._write("count-only.json", request))
        )
        self.assertEqual(report["status"], "blocked")
        self.assertIn("explicit request evidence", " ".join(report["blockers"]))

    def test_blocks_missing_mergeguez_reviewer(self) -> None:
        request = dict(self.request)
        request.pop("reviewer")
        report = collect_publish_rereview_plan(
            self._args(review_request_receipt=self._write("missing-reviewer.json", request))
        )
        self.assertEqual(report["status"], "blocked")
        self.assertIn("must explicitly be Mergeguez", " ".join(report["blockers"]))

    def test_blocks_post_request_stale_review_head(self) -> None:
        post = self._pr(self.new_head)
        post["mergeguez_review"] = {"status": "pending", "reviewed_head_sha": self.old_head}
        report = collect_publish_rereview_plan(self._args(post_state=self._write("stale.json", post)))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("reviewed head is stale", " ".join(report["blockers"]))

    def test_blocks_post_request_missing_reviewed_head(self) -> None:
        post = self._pr(self.new_head)
        post["mergeguez_review"] = {"status": "pending"}
        report = collect_publish_rereview_plan(
            self._args(post_state=self._write("missing-reviewed-head.json", post))
        )
        self.assertEqual(report["status"], "blocked")
        self.assertIn("missing an exact reviewed head SHA", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
