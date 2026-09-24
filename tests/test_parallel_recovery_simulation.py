from __future__ import annotations

import json
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from speculoos.external_reconcile import (
    ExternalAction,
    ExternalJournalEvent,
    RemoteObservation,
    plan_reconciliation,
    replay_journal,
)


FIXTURE = Path(__file__).parent / "fixtures" / "ritournelle" / "parallel-recovery-scenarios.json"
REPOSITORY = "repo/project"
PROJECT = "project"
HEAD = "a" * 40
PAYLOAD = "b" * 64


@dataclass(frozen=True)
class Claim:
    task_id: str
    owner: str
    token: str
    expires_at: int


class ClaimLedger:
    """Tiny deterministic claim model used only by the provider-free simulation."""

    def __init__(self) -> None:
        self.claims: dict[str, Claim] = {}
        self.transitions: list[str] = []

    def claim(self, task_id: str, owner: str, *, now: int, ttl: int = 10) -> bool:
        current = self.claims.get(task_id)
        if current is not None and current.expires_at > now:
            self.transitions.append(f"blocked:{task_id}:{owner}")
            return False
        token = f"{task_id}:{owner}:{now}"
        self.claims[task_id] = Claim(task_id, owner, token, now + ttl)
        self.transitions.append(f"claimed:{task_id}:{owner}")
        return True

    def active_owner(self, task_id: str, *, now: int) -> str | None:
        claim = self.claims.get(task_id)
        if claim is None or claim.expires_at <= now:
            return None
        return claim.owner


class ParallelRecoverySimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.scenarios = {item["name"]: item for item in cls.fixture["scenarios"]}

    def action(self, scenario: dict[str, Any], *, kind: str | None = None) -> ExternalAction:
        return ExternalAction.create(
            repository=REPOSITORY,
            project_id=PROJECT,
            task_id=scenario["task_id"],
            kind=kind or scenario.get("action_kind", "pr"),
            payload_sha256=PAYLOAD,
            expected_head_sha=HEAD,
        )

    def reconcile(self, actions, **kwargs):
        action_items = tuple(actions)
        kwargs.setdefault("current_heads", {item.repository: HEAD for item in action_items})
        return plan_reconciliation(action_items, **kwargs)

    def observation(
        self,
        action: ExternalAction,
        *,
        status: str = "completed",
        remote_id: str = "remote-1",
        head: str = HEAD,
        payload: str = PAYLOAD,
    ) -> RemoteObservation:
        return RemoteObservation(
            idempotency_key=action.idempotency_key,
            kind=action.kind,
            status=status,
            remote_id=remote_id,
            head_sha=head,
            payload_sha256=payload,
        )

    def event(self, action: ExternalAction, *, sequence: int = 1, status: str = "started") -> ExternalJournalEvent:
        return ExternalJournalEvent(
            sequence=sequence,
            event_id=f"event-{sequence}-{action.task_id}",
            action_id=action.action_id,
            idempotency_key=action.idempotency_key,
            status=status,
            kind=action.kind,
            attempt=1,
            expected_head_sha=action.expected_head_sha,
            payload_sha256=action.payload_sha256,
        )

    def test_fixture_is_complete_and_deterministic(self) -> None:
        expected = {
            "conflicting_claims",
            "worker_loss",
            "base_drift",
            "duplicate_webhook",
            "ambiguous_external_write",
            "review_after_head_drift",
            "restart_replay",
        }
        self.assertEqual(set(self.scenarios), expected)
        self.assertEqual(self.fixture["expected"]["head_sha"], HEAD)
        self.assertEqual(self.fixture["expected"]["payload_sha256"], PAYLOAD)
        self.assertEqual(json.loads(FIXTURE.read_text(encoding="utf-8")), self.fixture)

    def test_conflicting_claims_allow_one_owner_only(self) -> None:
        scenario = self.scenarios["conflicting_claims"]
        ledger = ClaimLedger()
        self.assertTrue(ledger.claim(scenario["task_id"], scenario["first_owner"], now=100))
        self.assertFalse(ledger.claim(scenario["task_id"], scenario["second_owner"], now=101))
        self.assertEqual(ledger.active_owner(scenario["task_id"], now=101), scenario["first_owner"])
        self.assertEqual(len([item for item in ledger.transitions if item.startswith("claimed:")]), 1)

    def test_worker_loss_releases_only_after_lease_expiry(self) -> None:
        scenario = self.scenarios["worker_loss"]
        ledger = ClaimLedger()
        task_id = scenario["task_id"]
        self.assertTrue(ledger.claim(task_id, scenario["first_owner"], now=100, ttl=10))
        self.assertFalse(ledger.claim(task_id, scenario["replacement_owner"], now=109, ttl=10))
        self.assertIsNone(ledger.active_owner(task_id, now=110))
        self.assertTrue(ledger.claim(task_id, scenario["replacement_owner"], now=111, ttl=10))
        self.assertEqual(ledger.active_owner(task_id, now=111), scenario["replacement_owner"])

    def test_base_drift_and_review_after_head_drift_fail_closed(self) -> None:
        for name in ("base_drift", "review_after_head_drift"):
            scenario = self.scenarios[name]
            action = self.action(scenario)
            plan = self.reconcile(
                [action],
                current_heads={REPOSITORY: scenario["current_head"]},
            )
            decision = plan.decision_for(action.action_id)
            self.assertEqual(decision.action, "blocked", name)
            self.assertIn("local_head:", " ".join(decision.blockers), name)
            self.assertEqual(plan.retry_proposals, (), name)
            self.assertFalse(plan.mutation_performed)
            self.assertFalse(plan.external_call_performed)

    def test_duplicate_webhook_cannot_create_duplicate_remote_action(self) -> None:
        scenario = self.scenarios["duplicate_webhook"]
        action = self.action(scenario)
        plan = self.reconcile(
            [action],
            observations=[
                self.observation(action, remote_id=scenario["remote_ids"][0]),
                self.observation(action, remote_id=scenario["remote_ids"][1]),
            ],
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "blocked")
        self.assertEqual(decision.reason, "duplicate_remote_state")
        self.assertEqual(decision.remote_ids, tuple(scenario["remote_ids"]))
        self.assertEqual(plan.retry_proposals, ())

    def test_ambiguous_external_write_requires_inspection(self) -> None:
        scenario = self.scenarios["ambiguous_external_write"]
        action = self.action(scenario)
        plan = self.reconcile(
            [action],
            observations=[self.observation(action, status=scenario["remote_status"])],
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "inspect")
        self.assertEqual(decision.outcome, "indeterminate")
        self.assertIn("remote_outcome_indeterminate", decision.blockers)
        self.assertEqual(plan.retry_proposals, ())

    def test_restart_replay_is_same_plan_and_pending_state_is_not_retried(self) -> None:
        scenario = self.scenarios["restart_replay"]
        action = self.action(scenario)
        events = [
            self.event(action, sequence=1, status="started"),
            self.event(action, sequence=2, status=scenario["journal_status"]),
        ]
        reconstructed = [
            self.event(action, sequence=1, status="started"),
            self.event(action, sequence=2, status=scenario["journal_status"]),
        ]
        first = self.reconcile([action], journal_events=events)
        second = self.reconcile([action], journal_events=reconstructed)
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        self.assertEqual(first.decision_for(action.action_id).action, "inspect")
        self.assertEqual(first.decision_for(action.action_id).outcome, "indeterminate")
        self.assertFalse(first.mutation_performed)
        self.assertFalse(first.external_call_performed)

        checkpoint = replay_journal(events)
        self.assertEqual(checkpoint.latest_by_key[action.idempotency_key].outcome, "pending")
        with self.assertRaisesRegex(ValueError, "supplied order"):
            replay_journal(reversed(events))

    def test_all_external_kinds_fail_closed_on_duplicate_remote_state(self) -> None:
        for kind in ("push", "pr", "review", "merge", "advancement", "cleanup"):
            scenario = {"task_id": f"task-{kind}", "action_kind": kind}
            action = self.action(scenario)
            plan = self.reconcile(
                [action],
                observations=[
                    self.observation(action, remote_id=f"{kind}-1"),
                    self.observation(action, remote_id=f"{kind}-2"),
                ],
            )
            decision = plan.decision_for(action.action_id)
            self.assertEqual(decision.action, "blocked", kind)
            self.assertEqual(decision.reason, "duplicate_remote_state", kind)
            self.assertEqual(plan.retry_proposals, (), kind)

    def test_completed_replay_is_noop_and_never_authorizes_a_second_write(self) -> None:
        scenario = {"task_id": "task-completed", "action_kind": "pr"}
        action = self.action(scenario)
        events = [self.event(action, status="started"), self.event(action, sequence=2, status="completed")]
        remote = self.observation(action, status="completed", remote_id="pr-1")
        plan = self.reconcile([action], journal_events=events, observations=[remote])
        self.assertEqual(plan.decision_for(action.action_id).action, "noop")
        self.assertEqual(plan.decision_for(action.action_id).outcome, "completed")
        self.assertEqual(plan.retry_proposals, ())
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.external_call_performed)


if __name__ == "__main__":
    unittest.main()
