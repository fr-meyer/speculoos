from __future__ import annotations

import unittest

from speculoos.changes_requested import normalize_changes_requested_event, reduce_changes_requested_event


HEAD = "a" * 40


def review_event(**overrides: object) -> dict[str, object]:
    event: dict[str, object] = {
        "kind": "pull_request_review",
        "event_id": "review-1",
        "repository": "fr-meyer/speculoos",
        "pull_request": {"number": 318, "base": {"ref": "dev"}, "head": {"ref": "repair", "sha": HEAD}},
        "review": {"state": "changes_requested"},
        "cycle": 1,
    }
    event.update(overrides)
    return event


class ChangesRequestedTests(unittest.TestCase):
    def test_normalizes_review_event_to_stable_identity(self) -> None:
        envelope = normalize_changes_requested_event(review_event())
        self.assertEqual(envelope["status"], "accepted")
        self.assertEqual(envelope["repository"], "fr-meyer/speculoos")
        self.assertEqual(envelope["pull_request"], 318)
        self.assertEqual(envelope["head_sha"], HEAD)
        self.assertIn("cycle-1:changes_requested", envelope["correlation_key"])

    def test_accepts_mergeguez_failed_check_run(self) -> None:
        envelope = normalize_changes_requested_event(
            {
                "kind": "check_run",
                "repository": "fr-meyer/speculoos",
                "pr_number": 318,
                "head_sha": HEAD,
                "head_branch": "repair",
                "base_branch": "dev",
                "check_name": "Mergeguez review",
                "conclusion": "failure",
                "cycle": 1,
            }
        )
        self.assertEqual(envelope["reason"], "mergeguez_check_failed")

    def test_accepts_explicit_workflow_dispatch_only(self) -> None:
        event = review_event(kind="workflow_dispatch", inputs={"reason": "changes_requested", "cycle": "2"})
        event.pop("review")
        envelope = normalize_changes_requested_event(event)
        self.assertEqual(envelope["reason"], "workflow_dispatch")
        self.assertEqual(envelope["cycle"], 2)

    def test_rejects_missing_findings_trigger_signal(self) -> None:
        envelope = normalize_changes_requested_event(review_event(review={"state": "approved"}))
        self.assertEqual(envelope["status"], "rejected")
        self.assertEqual(envelope["reason_code"], "event_is_not_changes_requested")

    def test_rejects_stale_observed_head(self) -> None:
        envelope = normalize_changes_requested_event(review_event(current_head_sha="b" * 40))
        self.assertEqual(envelope["reason_code"], "stale_head")

    def test_duplicate_event_is_a_noop(self) -> None:
        first = reduce_changes_requested_event({}, review_event())
        second = reduce_changes_requested_event(first["state"], review_event())
        self.assertEqual(first["status"], "admitted")
        self.assertEqual(second["status"], "noop")
        self.assertEqual(second["reason_code"], "duplicate_event")

    def test_stale_cycle_is_a_noop_and_second_cycle_is_admitted(self) -> None:
        first = reduce_changes_requested_event({}, review_event())
        stale = reduce_changes_requested_event(first["state"], review_event(event_id="old", cycle=1))
        second = reduce_changes_requested_event(first["state"], review_event(event_id="review-2", cycle=2, head_sha="b" * 40))
        self.assertEqual(stale["reason_code"], "duplicate_event")
        self.assertEqual(second["status"], "admitted")
        self.assertEqual(second["event"]["cycle"], 2)

    def test_cycle_three_is_rejected_before_admission(self) -> None:
        envelope = normalize_changes_requested_event(review_event(cycle=3))
        self.assertEqual(envelope["reason_code"], "cycle_budget_exhausted")
        result = reduce_changes_requested_event({}, review_event(cycle=3))
        self.assertEqual(result["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
