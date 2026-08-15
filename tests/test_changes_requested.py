from __future__ import annotations

import json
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


def review_event_at_head(head_sha: str, **overrides: object) -> dict[str, object]:
    event = review_event(**overrides)
    pull_request = event["pull_request"]
    assert isinstance(pull_request, dict)
    nested_head = pull_request["head"]
    assert isinstance(nested_head, dict)
    pull_request["head"] = {**nested_head, "sha": head_sha}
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

    def test_rejects_malformed_observed_head(self) -> None:
        envelope = normalize_changes_requested_event(review_event(observed_head_sha="not-a-sha"))
        self.assertEqual(envelope["reason_code"], "invalid_observed_head")

    def test_rejects_conflicting_top_level_and_nested_identities(self) -> None:
        nested = review_event()["pull_request"]
        self.assertIsInstance(nested, dict)
        cases = (
            (
                "conflicting_repository",
                review_event(pull_request={**nested, "repository": "other/speculoos"}),
            ),
            ("conflicting_pull_request", review_event(pr_number=319)),
            ("conflicting_head_sha", review_event(head_sha="b" * 40)),
            ("conflicting_head_branch", review_event(head_branch="other-repair")),
            ("conflicting_base_branch", review_event(base_branch="main")),
        )
        for blocker, event in cases:
            with self.subTest(blocker=blocker):
                envelope = normalize_changes_requested_event(event)
                self.assertEqual(envelope["status"], "rejected")
                self.assertIn(blocker, envelope["blockers"])

    def test_rejects_noncanonical_repository_slugs(self) -> None:
        for repository in ("owner/repo/extra", "/repo", "owner/../repo", "owner/.."):
            with self.subTest(repository=repository):
                envelope = normalize_changes_requested_event(review_event(repository=repository))
                self.assertEqual(envelope["status"], "rejected")
                self.assertIn("invalid_supplied_repository", envelope["blockers"])

    def test_rejects_malformed_duplicate_identity(self) -> None:
        envelope = normalize_changes_requested_event(review_event(pr_number="not-a-number"))
        self.assertEqual(envelope["status"], "rejected")
        self.assertIn("invalid_supplied_pull_request", envelope["blockers"])

    def test_rejects_missing_cycle_instead_of_defaulting(self) -> None:
        event = review_event()
        event.pop("cycle")
        envelope = normalize_changes_requested_event(event)
        self.assertEqual(envelope["reason_code"], "missing_or_invalid_cycle")

    def test_malformed_persisted_state_fails_closed_without_raising(self) -> None:
        malformed_states = (
            ("root", ["not", "a", "mapping"], "malformed_state_root"),
            ("seen_keys", {"seen_keys": 1}, "malformed_state_seen_keys"),
            ("active_keys", {"active_keys": {}}, "malformed_state_active_keys"),
            ("latest_heads_container", {"latest_heads": []}, "malformed_state_latest_heads"),
            (
                "latest_heads_value",
                {"latest_heads": {"fr-meyer/speculoos#318": "not-a-sha"}},
                "malformed_state_latest_heads",
            ),
            ("cycles_container", {"cycles": []}, "malformed_state_cycles"),
            (
                "unicode_numeric_cycle",
                {"cycles": {"fr-meyer/speculoos#318": "²"}},
                "malformed_state_cycles",
            ),
        )

        for label, state, expected_blocker in malformed_states:
            with self.subTest(label=label):
                result = reduce_changes_requested_event(state, review_event())
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason_code"], "malformed_state")
                self.assertIn(expected_blocker, result["blockers"])
                self.assertEqual(
                    set(result["state"]),
                    {"seen_keys", "active_keys", "latest_heads", "cycles"},
                )

    def test_rejected_event_returns_only_sanitized_json_safe_state(self) -> None:
        state: dict[str, object] = {
            "seen_keys": [" seen "],
            "active_keys": [],
            "latest_heads": {},
            "cycles": {},
            "secret": {"token": object()},
        }
        result = reduce_changes_requested_event(
            state, review_event(review={"state": "approved"})
        )

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(
            result["state"],
            {
                "seen_keys": ["seen"],
                "active_keys": [],
                "latest_heads": {},
                "cycles": {},
            },
        )
        self.assertNotIn("secret", result["state"])
        json.dumps(result)

    def test_duplicate_event_is_a_noop(self) -> None:
        first = reduce_changes_requested_event({}, review_event())
        second = reduce_changes_requested_event(first["state"], review_event())
        self.assertEqual(first["status"], "admitted")
        self.assertEqual(second["status"], "noop")
        self.assertEqual(second["reason_code"], "duplicate_event")

    def test_stale_cycle_is_a_noop_and_second_cycle_is_admitted(self) -> None:
        first = reduce_changes_requested_event({}, review_event())
        stale = reduce_changes_requested_event(first["state"], review_event(event_id="old", cycle=1))
        second = reduce_changes_requested_event(
            first["state"], review_event_at_head("b" * 40, event_id="review-2", cycle=2)
        )
        self.assertEqual(stale["reason_code"], "duplicate_event")
        self.assertEqual(second["status"], "admitted")
        self.assertEqual(second["event"]["cycle"], 2)

    def test_cycle_two_cannot_be_the_first_admitted_cycle(self) -> None:
        result = reduce_changes_requested_event(
            {}, review_event_at_head("b" * 40, event_id="review-2", cycle=2)
        )
        self.assertEqual(result["status"], "noop")
        self.assertEqual(result["reason_code"], "nonsequential_cycle")

    def test_cycle_three_is_rejected_before_admission(self) -> None:
        envelope = normalize_changes_requested_event(review_event(cycle=3))
        self.assertEqual(envelope["reason_code"], "cycle_budget_exhausted")
        result = reduce_changes_requested_event({}, review_event(cycle=3))
        self.assertEqual(result["status"], "rejected")

    def test_same_head_cannot_be_reused_for_a_new_cycle(self) -> None:
        first = reduce_changes_requested_event({}, review_event())
        result = reduce_changes_requested_event(
            first["state"], review_event(event_id="review-2", cycle=2)
        )
        self.assertEqual(result["status"], "noop")
        self.assertEqual(result["reason_code"], "same_head_reuse")


if __name__ == "__main__":
    unittest.main()
