from __future__ import annotations

import unittest

from speculoos.auto_merge_policy import auto_merge_report

HEAD = "a" * 40


def policy(actor: str = "mergeguez_dev_merge", base: str = "dev") -> dict[str, object]:
    return {
        "name": "feature_to_dev",
        "base_refs": [base],
        "review_actor": "mergeguez_review",
        "merge_actor": actor,
        "auto_merge": {"enabled": True, "delete_branch_after_merge": False},
    }


PROFILES = {
    "mergeguez_review": {"roles": ["review_actor"], "bot_login": "mergeguez[bot]"},
    "mergeguez_dev_merge": {"roles": ["merge_actor"]},
    "user_api": {"roles": ["merge_actor"]},
}


def live(reviews: list[dict[str, object]] | None = None, *, checks: str = "ready") -> dict[str, object]:
    return {
        "status": "ok",
        "facts": {"live_pr_state": "read", "live_pr_checks": checks},
        "state": {"reviews": {"pull_request_reviews": reviews or []}},
    }


def approval() -> dict[str, object]:
    return {"state": "APPROVED", "user_login": "mergeguez[bot]", "commit_id": HEAD}


def evidence(blockers: str = "0") -> dict[str, object]:
    return {
        "facts": {"review_evidence_status": "ready"},
        "sources": [{"name": "mergeguez_review", "blocking_finding_count": blockers}],
    }


class AutoMergePolicyTests(unittest.TestCase):
    def report(self, **overrides: object) -> dict[str, object]:
        values = {
            "branch_policy": policy(),
            "profiles": PROFILES,
            "expected_base": "dev",
            "expected_head_sha": HEAD,
            "live_state": live([approval()]),
            "evidence": evidence(),
        }
        values.update(overrides)
        return auto_merge_report(**values)

    def test_disabled_by_default(self) -> None:
        result = self.report(branch_policy={"name": "feature_to_dev", "merge_actor": "mergeguez_dev_merge"})
        self.assertFalse(result["enabled"])
        self.assertEqual(result["status"], "disabled")

    def test_reports_eligible_for_dev_with_exact_head_approval(self) -> None:
        result = self.report()
        self.assertTrue(result["eligible"])
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["actor"], "mergeguez_dev_merge")
        self.assertFalse(result["delete_branch_after_merge"])

    def test_blocks_protected_or_manual_merge_lanes(self) -> None:
        cases = [
            ({"expected_base": "main", "branch_policy": policy(base="main")}, "hard-denied"),
            ({"branch_policy": policy(actor="user_api")}, "user/manual promotion lane"),
            ({"evidence": evidence("1")}, "blocking findings: 1"),
            ({"live_state": live([])}, "native Mergeguez APPROVED"),
        ]
        for overrides, message in cases:
            with self.subTest(message=message):
                result = self.report(**overrides)
                self.assertFalse(result["eligible"])
                self.assertEqual(result["status"], "blocked")
                self.assertIn(message, " ".join(result["blockers"]))

    def test_pullfrog_policy_excludes_legacy_approval_even_when_evidence_says_ready(self):
        supplied = evidence()
        supplied["facts"]["required_review_backend"] = "pullfrog_review"
        result = self.report(evidence=supplied)
        self.assertFalse(result["eligible"])
        self.assertIn("Pullfrog", " ".join(result["blockers"]))

    def test_blocks_later_request_changes(self) -> None:
        result = self.report(
            live_state=live(
                [
                    approval(),
                    {"state": "CHANGES_REQUESTED", "user_login": "mergeguez[bot]", "commit_id": HEAD},
                ]
            )
        )
        self.assertFalse(result["eligible"])
        self.assertIn("later REQUEST_CHANGES", " ".join(result["blockers"]))
