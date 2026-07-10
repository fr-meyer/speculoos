from __future__ import annotations

import unittest

from speculoos.branch_cleanup_policy import branch_cleanup_report

HEAD = "a" * 40


PROFILES = {
    "mergeguez_dev_merge": {
        "roles": ["merge_actor"],
        "bot_login": "mergeguez[bot]",
    },
    "user_api": {
        "roles": ["merge_actor"],
        "expected_login": "fr-meyer",
    },
}


def policy(
    *,
    enabled: bool = True,
    delete_branch_after_merge: bool = False,
    actor: str = "mergeguez_dev_merge",
) -> dict[str, object]:
    return {
        "name": "feature_to_dev",
        "base_refs": ["dev"],
        "head_patterns": ["speculoos/pr-*"],
        "merge_actor": actor,
        "auto_merge": {
            "enabled": enabled,
            "delete_branch_after_merge": delete_branch_after_merge,
        },
    }


def live_payload(
    *,
    state: str = "closed",
    merged: bool = True,
    head_ref: str = "speculoos/pr-161-branch-cleanup-policy-report",
    head_sha: str = HEAD,
    base_repo: str = "fr-meyer/speculoos",
    head_repo: str = "fr-meyer/speculoos",
    merged_by: str = "mergeguez[bot]",
) -> dict[str, object]:
    return {
        "status": "blocked" if state != "open" else "ok",
        "state": {
            "number": 161,
            "state": state,
            "merged": merged,
            "merged_by": {"login": merged_by},
            "base": {"ref": "dev", "sha": "b" * 40, "repo": base_repo},
            "head": {"ref": head_ref, "sha": head_sha, "repo": head_repo},
        },
    }


class BranchCleanupPolicyTests(unittest.TestCase):
    def report(self, **overrides: object) -> dict[str, object]:
        values = {
            "branch_policy": policy(),
            "profiles": PROFILES,
            "expected_pr_number": "161",
            "expected_base": "dev",
            "expected_head_branch": "speculoos/pr-161-branch-cleanup-policy-report",
            "expected_head_sha": HEAD,
            "live_state": live_payload(),
        }
        values.update(overrides)
        return branch_cleanup_report(**values)

    def test_disabled_by_default(self) -> None:
        result = self.report(branch_policy=policy(delete_branch_after_merge=False))
        self.assertFalse(result["enabled"])
        self.assertEqual(result["status"], "disabled")
        self.assertIn("disabled by policy", " ".join(result["blockers"]))

    def test_blocks_unmerged_pr(self) -> None:
        result = self.report(
            branch_policy=policy(delete_branch_after_merge=True),
            live_state=live_payload(state="open", merged=False),
        )
        self.assertFalse(result["eligible"])
        self.assertEqual(result["status"], "blocked")
        self.assertIn("needs merged PR readback", " ".join(result["blockers"]))

    def test_reports_eligible_after_exact_post_merge_readback(self) -> None:
        result = self.report(branch_policy=policy(delete_branch_after_merge=True))
        self.assertTrue(result["enabled"])
        self.assertTrue(result["eligible"])
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["target_branch"], "speculoos/pr-161-branch-cleanup-policy-report")

    def test_blocks_protected_heads_forks_sha_and_actor_mismatch(self) -> None:
        cases = [
            (
                {"live_state": live_payload(head_ref="dev"), "expected_head_branch": "dev"},
                "protected/stable head branch dev",
            ),
            (
                {"live_state": live_payload(head_repo="someone/speculoos")},
                "fork/cross-repo heads",
            ),
            (
                {"live_state": live_payload(head_sha="c" * 40)},
                "head SHA mismatch",
            ),
            (
                {"live_state": live_payload(merged_by="fr-meyer")},
                "merge actor mismatch",
            ),
        ]
        for overrides, message in cases:
            with self.subTest(message=message):
                result = self.report(branch_policy=policy(delete_branch_after_merge=True), **overrides)
                self.assertFalse(result["eligible"])
                self.assertIn(message, " ".join(result["blockers"]))

    def test_blocks_cleanup_when_auto_merge_is_disabled(self) -> None:
        result = self.report(branch_policy=policy(enabled=False, delete_branch_after_merge=True))
        self.assertFalse(result["eligible"])
        self.assertIn("auto_merge.enabled=true", " ".join(result["blockers"]))


if __name__ == "__main__":
    unittest.main()
