from __future__ import annotations

import unittest

from speculoos.delivery_policy import collect_delivery_policy


FEATURE_POLICY = {
    "name": "feature_to_dev",
    "auto_merge": {"enabled": True, "delete_branch_after_merge": True},
}
STABLE_POLICY = {
    "name": "dev_to_stable",
    "auto_merge": {"enabled": False, "delete_branch_after_merge": False},
}


class DeliveryPolicyTests(unittest.TestCase):
    def task(self, **overrides: object) -> dict[str, object]:
        task: dict[str, object] = {
            "branch": "feat/pr-123-example",
            "base_branch": "dev",
            "branch_plan": "merge through the feature-to-dev lane and stop before stable promotion",
            "publish_authority": "dev closeout approved; stable promotion excluded",
        }
        task.update(overrides)
        return task

    def test_inherit_resolves_feature_policy_through_closeout(self) -> None:
        report = collect_delivery_policy(task=self.task(), branch_policy=FEATURE_POLICY)

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["delivery_policy_mode"], "inherit_branch_policy")
        self.assertEqual(report["facts"]["delivery_effective_boundary"], "integration_closeout")
        self.assertEqual(report["facts"]["delivery_continue_after_review"], "true")

    def test_inherit_blocks_bare_stop_before_merge_wording(self) -> None:
        report = collect_delivery_policy(
            task=self.task(branch_plan="publish and stop before merge"),
            branch_policy=FEATURE_POLICY,
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("ambiguous stop-before-merge", " ".join(report["blockers"]))

    def test_ambiguous_wording_fields_and_equivalents_are_checked(self) -> None:
        cases = [
            {"summary": "stop before merging"},
            {"acceptance": ["merge execution is excluded"]},
            {"non_goals": ["merge and cleanup remain excluded"]},
        ]
        for case in cases:
            with self.subTest(case=case):
                report = collect_delivery_policy(task=self.task(**case), branch_policy=FEATURE_POLICY)
                self.assertEqual(report["status"], "blocked")

    def test_equivalent_merge_halt_wording_is_checked(self) -> None:
        phrases = (
            "do not merge yet",
            "do not auto-merge",
            "do not automatically merge",
            "disable auto-merge",
            "auto-merge is disabled",
            "review-only. No merge.",
            "review-only\nNo automatic merge.",
            "hold the merge pending approval",
            "pause merge execution",
            "merge is paused",
            "review-only delivery, no merge",
            "no auto-merge",
            "stop_before_dev_merge",
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                report = collect_delivery_policy(
                    task=self.task(summary=phrase),
                    branch_policy=FEATURE_POLICY,
                )
                self.assertEqual(report["status"], "blocked")

    def test_stable_merge_target_is_not_treated_as_integration_stop(self) -> None:
        for wording in ("do not merge dev to main", "review-only. No merge to main"):
            with self.subTest(wording=wording):
                report = collect_delivery_policy(
                    task=self.task(non_goals=[wording]),
                    branch_policy=FEATURE_POLICY,
                )

                self.assertEqual(report["status"], "ok")

    def test_publish_artifact_wording_is_checked_too(self) -> None:
        report = collect_delivery_policy(
            task=self.task(),
            branch_policy=FEATURE_POLICY,
            extra_text="Merge and cleanup remain excluded.",
        )

        self.assertEqual(report["status"], "blocked")

    def test_implicit_inherit_ambiguous_wording_requires_matching_branch_policy(self) -> None:
        report = collect_delivery_policy(
            task=self.task(branch_plan="stop before merge"),
            branch_policy=None,
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("ambiguous inherited delivery wording", " ".join(report["blockers"]))

    def test_implicit_inherit_neutral_wording_requires_matching_branch_policy(self) -> None:
        report = collect_delivery_policy(
            task=self.task(
                branch_plan="implement the requested change",
                publish_authority="routine development work approved",
            ),
            branch_policy=None,
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("implicit task delivery_policy", " ".join(report["blockers"]))

    def test_stable_word_does_not_hide_integration_merge_stop(self) -> None:
        report = collect_delivery_policy(
            task=self.task(
                branch_plan="stop before merge while stable promotion remains excluded"
            ),
            branch_policy=FEATURE_POLICY,
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("ambiguous stop-before-merge", " ".join(report["blockers"]))

    def test_explicit_inherit_requires_matching_branch_policy(self) -> None:
        report = collect_delivery_policy(
            task=self.task(delivery_policy={"mode": "inherit_branch_policy"}),
            branch_policy=None,
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("requires a matching valid branch policy", " ".join(report["blockers"]))

    def test_explicit_review_stop_requires_reason(self) -> None:
        report = collect_delivery_policy(
            task=self.task(delivery_policy={"mode": "stop_after_review"}),
            branch_policy=FEATURE_POLICY,
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("requires a non-empty reason", " ".join(report["blockers"]))

    def test_explicit_review_stop_is_valid_and_halts_continuation(self) -> None:
        report = collect_delivery_policy(
            task=self.task(
                delivery_policy={"mode": "stop_after_review", "reason": "human comparison checkpoint"},
                branch_plan="stop before merge for a human comparison checkpoint",
            ),
            branch_policy=FEATURE_POLICY,
        )

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["delivery_effective_boundary"], "exact_head_review")
        self.assertEqual(report["facts"]["delivery_continue_after_review"], "false")

    def test_stable_policy_remains_manual(self) -> None:
        report = collect_delivery_policy(task=self.task(), branch_policy=STABLE_POLICY)

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["delivery_effective_boundary"], "manual_merge_gate")
        self.assertEqual(report["facts"]["delivery_continue_after_review"], "false")
