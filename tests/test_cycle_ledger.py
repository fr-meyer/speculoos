from __future__ import annotations

import copy
import json
import unittest

from speculoos.cycle_ledger import (
    BackoffActive,
    CycleBudgetExceeded,
    CycleLedger,
    CycleLedgerError,
    LedgerPolicy,
    LeaseConflict,
    TerminalStateError,
)


class CycleLedgerTests(unittest.TestCase):
    def ledger(self, *, policy: LedgerPolicy | None = None) -> CycleLedger:
        ledger = CycleLedger(
            "inst/repo/pr-228/head-a/cycle-ledger",
            policy,
            repository="fr-meyer/speculoos",
            pull_request=228,
            head_sha="a" * 40,
        )
        ledger.start_cycle(1, now=100)
        return ledger

    def test_two_cycles_are_the_hard_limit_and_cycle_four_is_explicitly_blocked(self) -> None:
        ledger = self.ledger()
        ledger.claim("lease-one", now=101)
        ledger.review_changes_requested("lease-one", now=102)
        self.assertEqual(ledger.snapshot()["cycle"], 2)
        ledger.claim("lease-two", now=103)

        exhausted = ledger.review_changes_requested("lease-two", now=104)

        self.assertEqual(exhausted["status"], "exhausted")
        self.assertEqual(exhausted["reason_code"], "cycle_budget_exhausted")
        self.assertEqual(exhausted["notifications"][-1]["kind"], "cycle_budget_exhausted")

        out_of_scope = CycleLedger("run-out-of-scope")
        with self.assertRaises(CycleBudgetExceeded):
            out_of_scope.start_cycle(4, now=200)
        self.assertEqual(out_of_scope.snapshot()["status"], "blocked")
        self.assertEqual(out_of_scope.snapshot()["reason_code"], "out_of_scope_cycle")
        self.assertEqual(out_of_scope.snapshot()["events"][-1]["requested_cycle"], 4)

    def test_retry_backoff_and_attempt_budget_are_deterministic(self) -> None:
        ledger = self.ledger()
        ledger.claim("lease-one", now=100)
        retry = ledger.record_failure(
            "lease-one", reason_code="provider-timeout", retryable=True, now=101
        )

        self.assertEqual(retry["status"], "retry_wait")
        self.assertEqual(retry["retry"]["next_retry_at"], 106)
        with self.assertRaises(BackoffActive):
            ledger.claim("lease-two", now=105)

        ledger.claim("lease-two", now=106)
        failed = ledger.record_failure(
            "lease-two", reason_code="provider-timeout", retryable=True, now=107
        )
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["reason_code"], "retry_budget_exhausted")
        self.assertEqual(failed["attempts_total"], 2)

    def test_expired_lease_recovers_and_old_lease_cannot_mutate(self) -> None:
        ledger = self.ledger(policy=LedgerPolicy(lease_seconds=5))
        ledger.claim("old-lease", now=100)
        recovered = ledger.recover(now=105)
        self.assertEqual(recovered["status"], "retry_wait")
        self.assertEqual(recovered["recovery_count"], 1)
        self.assertEqual(recovered["notifications"][-1]["kind"], "run_recovered")

        ledger.claim("new-lease", now=105)
        with self.assertRaises(LeaseConflict):
            ledger.complete("old-lease", now=106)
        completed = ledger.complete("new-lease", now=106, evidence={"token": "sk-not-stored"})
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["repository"], "fr-meyer/speculoos")
        self.assertEqual(completed["pull_request"], 228)
        self.assertEqual(completed["head_sha"], "a" * 40)
        serialized = json.dumps(completed, sort_keys=True)
        self.assertNotIn("sk-not-stored", serialized)
        self.assertNotIn("old-lease", serialized)
        claim_event = next(event for event in completed["events"] if event["event"] == "claim_acquired")
        self.assertEqual(len(claim_event["lease_digest"]), 16)

    def test_budget_exhaustion_is_terminal_and_fail_closed(self) -> None:
        ledger = self.ledger(policy=LedgerPolicy(max_budget_units=1))
        ledger.claim("lease-one", now=100)
        ledger.reserve_budget("lease-one", 1, now=101)
        with self.assertRaises(CycleBudgetExceeded):
            ledger.reserve_budget("lease-one", 1, now=102)
        self.assertEqual(ledger.snapshot()["status"], "exhausted")
        self.assertEqual(ledger.snapshot()["reason_code"], "budget_exhausted")
        with self.assertRaises(TerminalStateError):
            ledger.claim("lease-two", now=103)

    def test_budget_units_require_a_non_boolean_positive_integer(self) -> None:
        for units in (True, False, 1.0, "1", None):
            with self.subTest(units=units):
                ledger = self.ledger()
                ledger.claim("lease-one", now=100)
                with self.assertRaisesRegex(CycleLedgerError, "positive integer"):
                    ledger.reserve_budget("lease-one", units, now=101)
                self.assertEqual(ledger.snapshot()["budget"]["spent_units"], 0)

    def test_non_retryable_failure_and_terminal_protection(self) -> None:
        ledger = self.ledger()
        ledger.claim("lease-one", now=100)
        failed = ledger.record_failure(
            "lease-one", reason_code="missing-findings", retryable=False, now=101
        )
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["reason_code"], "missing_findings")
        with self.assertRaises(TerminalStateError):
            ledger.block(reason_code="late-block", now=102)

    def test_replay_reconstructs_identical_sanitized_evidence(self) -> None:
        policy = LedgerPolicy(backoff_base_seconds=3, max_budget_units=4)
        ledger = self.ledger(policy=policy)
        ledger.claim("lease-one", now=100)
        ledger.reserve_budget("lease-one", 1, now=101)
        ledger.record_failure("lease-one", reason_code="worker-crash", retryable=True, now=102)
        ledger.claim("lease-two", now=105)
        ledger.reserve_budget("lease-two", 1, now=106)
        original = ledger.complete("lease-two", now=107, evidence={"stdout": "private"})

        replayed = CycleLedger.replay(ledger.run_key, ledger.events, policy)

        self.assertEqual(replayed.snapshot(), original)

    def test_second_cycle_transition_round_trips_immediately(self) -> None:
        ledger = self.ledger()
        ledger.claim("lease-one", now=101)

        entered_second_cycle = ledger.review_changes_requested("lease-one", now=102)
        replayed = CycleLedger.replay(ledger.run_key, ledger.events, ledger.policy)

        self.assertEqual(
            [event["event"] for event in entered_second_cycle["events"][-2:]],
            ["review_changes_requested", "cycle_started"],
        )
        self.assertEqual(replayed.snapshot(), entered_second_cycle)

    def test_replay_rejects_policy_and_transition_violations(self) -> None:
        cycle = self.ledger()
        bad_cycle = [copy.deepcopy(event) for event in cycle.events]
        bad_cycle[0]["cycle"] = 3

        claimed = self.ledger()
        claimed.claim("lease-one", now=101)
        bad_attempt = [copy.deepcopy(event) for event in claimed.events]
        bad_attempt[-1]["attempt_in_cycle"] = 3

        wrong_identity = [copy.deepcopy(event) for event in claimed.events]
        wrong_identity[-1]["pull_request"] = 229

        budgeted = self.ledger()
        budgeted.claim("lease-one", now=101)
        budgeted.reserve_budget("lease-one", 1, now=102)
        negative_budget = [copy.deepcopy(event) for event in budgeted.events]
        negative_budget[-1]["reserved_units"] = -1
        excessive_budget = [copy.deepcopy(event) for event in budgeted.events]
        excessive_budget[-1]["spent_units"] = 99

        terminal = self.ledger()
        terminal.block(reason_code="manual_block", now=101)
        unsupported_terminal = [copy.deepcopy(event) for event in terminal.events]
        unsupported_terminal[-1]["status"] = "running"
        event_after_terminal = [copy.deepcopy(event) for event in terminal.events]
        event_after_terminal.append(
            {
                "schema_version": terminal.schema_version,
                "seq": len(event_after_terminal) + 1,
                "event": "cycle_started",
                "at": 102,
                "cycle": 2,
            }
        )

        noncontiguous = [copy.deepcopy(event) for event in claimed.events]
        noncontiguous[-1]["seq"] = 7

        forged_failure = [copy.deepcopy(event) for event in terminal.events]
        forged_failure[-1]["status"] = "failed"
        forged_failure[-1]["notification"] = "run_failed"

        forged_notification = [copy.deepcopy(event) for event in claimed.events]
        forged_notification[-1]["notification"] = "run_failed"

        retrying = self.ledger()
        retrying.claim("lease-one", now=101)
        retrying.record_failure("lease-one", reason_code="provider_timeout", retryable=True, now=102)
        bad_backoff = [copy.deepcopy(event) for event in retrying.events]
        bad_backoff[-1]["retry_after"] += 1

        recovering = self.ledger(policy=LedgerPolicy(lease_seconds=5))
        recovering.claim("lease-one", now=101)
        recovering.recover(now=106)
        bad_recovery_digest = [copy.deepcopy(event) for event in recovering.events]
        bad_recovery_digest[-1]["expired_lease_digest"] = "0" * 16

        for label, events in (
            ("cycle_above_policy", bad_cycle),
            ("attempt_above_policy", bad_attempt),
            ("identity_mismatch", wrong_identity),
            ("negative_budget", negative_budget),
            ("excessive_budget", excessive_budget),
            ("unsupported_terminal", unsupported_terminal),
            ("event_after_terminal", event_after_terminal),
            ("noncontiguous_sequence", noncontiguous),
            ("forged_failure_without_claim", forged_failure),
            ("forged_notification", forged_notification),
            ("invalid_retry_backoff", bad_backoff),
            ("mismatched_recovery_digest", bad_recovery_digest),
        ):
            with self.subTest(label=label), self.assertRaises(CycleLedgerError):
                CycleLedger.replay("adversarial-replay", events)

    def test_replay_accepts_every_emitted_terminal_path(self) -> None:
        blocked = self.ledger()
        blocked.block(reason_code="manual_block", now=101)

        failed = self.ledger()
        failed.claim("lease-one", now=101)
        failed.record_failure("lease-one", reason_code="worker_failed", retryable=False, now=102)

        retry_exhausted = self.ledger()
        retry_exhausted.claim("lease-one", now=101)
        retry_exhausted.record_failure("lease-one", reason_code="worker_failed", retryable=True, now=102)
        retry_exhausted.claim("lease-two", now=107)
        retry_exhausted.record_failure("lease-two", reason_code="worker_failed", retryable=True, now=108)

        budget_exhausted = self.ledger(policy=LedgerPolicy(max_budget_units=1))
        budget_exhausted.claim("lease-one", now=101)
        budget_exhausted.reserve_budget("lease-one", 1, now=102)
        with self.assertRaises(CycleBudgetExceeded):
            budget_exhausted.reserve_budget("lease-one", 1, now=103)

        cycle_exhausted = self.ledger()
        cycle_exhausted.claim("lease-one", now=101)
        cycle_exhausted.review_changes_requested("lease-one", now=102)
        cycle_exhausted.claim("lease-two", now=103)
        cycle_exhausted.review_changes_requested("lease-two", now=104)

        out_of_scope = CycleLedger("out-of-scope-replay")
        with self.assertRaises(CycleBudgetExceeded):
            out_of_scope.start_cycle(3, now=100)

        for ledger in (
            blocked,
            failed,
            retry_exhausted,
            budget_exhausted,
            cycle_exhausted,
            out_of_scope,
        ):
            with self.subTest(reason=ledger.reason_code):
                replayed = CycleLedger.replay(ledger.run_key, ledger.events, ledger.policy)
                self.assertEqual(replayed.snapshot(), ledger.snapshot())

    def test_replay_rejects_claim_without_a_started_cycle(self) -> None:
        event = {
            "schema_version": CycleLedger.schema_version,
            "seq": 1,
            "event": "claim_acquired",
            "at": 100,
            "cycle": 1,
            "attempt_in_cycle": 1,
            "attempts_total": 1,
            "lease_digest": "a" * 16,
            "lease_expires_at": 400,
        }
        with self.assertRaises(CycleLedgerError):
            CycleLedger.replay("claim-without-cycle", [event])

    def test_policy_cannot_authorize_a_third_cycle(self) -> None:
        with self.assertRaises(ValueError):
            LedgerPolicy(max_cycles=3)
        with self.assertRaises(ValueError):
            CycleLedger("../unsafe")


if __name__ == "__main__":
    unittest.main()
