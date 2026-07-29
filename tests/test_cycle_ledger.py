from __future__ import annotations

import json
import unittest

from speculoos.cycle_ledger import (
    BackoffActive,
    CycleBudgetExceeded,
    CycleLedger,
    LedgerPolicy,
    LeaseConflict,
    TerminalStateError,
)


class CycleLedgerTests(unittest.TestCase):
    def ledger(self, *, policy: LedgerPolicy | None = None) -> CycleLedger:
        ledger = CycleLedger("inst/repo/pr-228/head-a/cycle-ledger", policy)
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

    def test_policy_cannot_authorize_a_third_cycle(self) -> None:
        with self.assertRaises(ValueError):
            LedgerPolicy(max_cycles=3)
        with self.assertRaises(ValueError):
            CycleLedger("../unsafe")


if __name__ == "__main__":
    unittest.main()
