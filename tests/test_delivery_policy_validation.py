from __future__ import annotations

import unittest

from speculoos.delivery_policy import collect_delivery_policy


FEATURE = {
    "name": "feature_to_dev",
    "auto_merge": {"enabled": True, "delete_branch_after_merge": True},
}


class DeliveryPolicyValidationTests(unittest.TestCase):
    def report(self, policy: object) -> dict[str, object]:
        return collect_delivery_policy(
            task={
                "branch": "speculoos/pr-123-example",
                "base_branch": "dev",
                "branch_plan": "stop before stable promotion",
                "delivery_policy": policy,
            },
            branch_policy=FEATURE,
        )

    def test_null_and_scalar_mappings_fail_closed(self) -> None:
        for policy in (None, "inherit_branch_policy"):
            with self.subTest(policy=policy):
                self.assertEqual(self.report(policy)["status"], "blocked")

    def test_unknown_mode_and_key_fail_closed(self) -> None:
        reports = (
            self.report({"mode": "other"}),
            self.report({"mode": "inherit_branch_policy", "unexpected": True}),
        )
        self.assertTrue(all(report["status"] == "blocked" for report in reports))

    def test_review_stop_requires_string_reason(self) -> None:
        for reason in (None, "", 42):
            with self.subTest(reason=reason):
                report = self.report({"mode": "stop_after_review", "reason": reason})
                self.assertEqual(report["status"], "blocked")

    def test_legacy_boolean_auto_merge_uses_shared_semantics(self) -> None:
        report = collect_delivery_policy(
            task={"branch_plan": "stop before stable promotion"},
            branch_policy={"name": "legacy", "auto_merge": True},
        )

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["delivery_effective_boundary"], "integration_merge")

    def test_malformed_auto_merge_fails_closed(self) -> None:
        policies = (
            {"name": "bad", "auto_merge": "yes"},
            {"name": "bad", "auto_merge": {"enabled": "yes"}},
            {
                "name": "bad",
                "auto_merge": {"enabled": True, "delete_branch_after_merge": "yes"},
            },
        )
        for policy in policies:
            with self.subTest(policy=policy):
                report = collect_delivery_policy(
                    task={"branch_plan": "stop before stable promotion"},
                    branch_policy=policy,
                )
                self.assertEqual(report["status"], "blocked")
                self.assertIn("auto_merge", " ".join(report["blockers"]))
