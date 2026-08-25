from __future__ import annotations

import unittest

from speculoos.external_reconcile import ExternalAction, ExternalJournalEvent, RemoteObservation
from speculoos.ritournelle_core import (
    CORE_INTERFACE_VERSION,
    ActiveLease,
    ExternalActionState,
    ReducerState,
    SelectedTask,
    apply_external_checkpoint,
    plan_restart_reconciliation,
    replay_external_journal,
)
from speculoos.ritournelle_execution import (
    EXECUTION_INTERFACE_VERSION,
    propose_lease_transition,
)
from speculoos.ritournelle_integration import (
    INTEGRATION_INTERFACE_VERSION,
    binding_for_task,
)
from speculoos.ritournelle_scheduler import (
    SCHEDULER_INTERFACE_VERSION,
    select_next_contract,
)
from speculoos.ritournelle_supervisor import (
    SUPERVISOR_INTERFACE_VERSION,
    StopPolicy,
    stop_reasons,
)


HEAD = "a" * 40
PAYLOAD = "b" * 64


class RitournelleBoundaryTests(unittest.TestCase):
    def test_versioned_interfaces_are_exposed(self) -> None:
        self.assertEqual(CORE_INTERFACE_VERSION, "1")
        self.assertEqual(EXECUTION_INTERFACE_VERSION, "1")
        self.assertEqual(INTEGRATION_INTERFACE_VERSION, "1")
        self.assertEqual(SCHEDULER_INTERFACE_VERSION, "1")
        self.assertEqual(SUPERVISOR_INTERFACE_VERSION, "2")

    def test_reducer_fingerprint_is_stable_for_equal_state(self) -> None:
        selected = SelectedTask("task-a", "episode-a", "a" * 64, "dev", "speculoos/task-a")
        external = (ExternalActionState("action-a", "key-a", "pr", "pending", 1, 2, ""),)
        left = ReducerState(
            plan_sha256="b" * 64,
            selected_task=selected,
            completed_task_ids=["task-z"],
            external_actions=external,
        )
        right = ReducerState(
            plan_sha256="b" * 64,
            selected_task=selected,
            completed_task_ids=["task-z"],
            external_actions=external,
        )
        self.assertEqual(left.fingerprint(), right.fingerprint())

    def test_scheduler_preserves_materialized_order_and_skips_completed(self) -> None:
        contracts = [{"task_id": "first"}, {"task_id": "second"}]
        self.assertEqual(select_next_contract(contracts, ["first"]), contracts[1])
        self.assertEqual(select_next_contract(contracts, [], "second"), contracts[1])
        self.assertIsNone(select_next_contract(contracts, ["first", "second"]))

    def test_execution_seam_proposes_acquire_then_release(self) -> None:
        state = ReducerState(
            plan_sha256="a" * 64,
            selected_task=SelectedTask("task-a", "episode-a", "b" * 64, "dev", "speculoos/task-a"),
        )
        acquire = propose_lease_transition(state, plan_sha256="a" * 64, owner="worker", now=100, lease_ttl_seconds=30)
        self.assertEqual(acquire["event"], "lease_acquired")
        state.lease = ActiveLease(acquire["lease_id"], "worker", 130, "task-a")
        release = propose_lease_transition(state, plan_sha256="a" * 64, owner="worker", now=110, lease_ttl_seconds=30)
        self.assertEqual(release["event"], "lease_released")

    def test_execution_seam_rejects_foreign_owner_and_expired_claim(self) -> None:
        selected = SelectedTask("task-a", "episode-a", "c" * 64, "dev", "speculoos/task-a")
        state = ReducerState(plan_sha256="a" * 64, selected_task=selected)
        acquire = propose_lease_transition(
            state,
            plan_sha256="a" * 64,
            owner="owner-a",
            now=100,
            lease_ttl_seconds=30,
        )
        self.assertIsNotNone(acquire)
        held = ReducerState(
            plan_sha256="a" * 64,
            selected_task=selected,
            lease=ActiveLease(acquire["lease_id"], "owner-a", acquire["expires_at"], "task-a"),
        )
        self.assertIsNone(
            propose_lease_transition(
                held,
                plan_sha256="a" * 64,
                owner="owner-b",
                now=110,
                lease_ttl_seconds=30,
            )
        )
        expired = ReducerState(
            plan_sha256="a" * 64,
            selected_task=selected,
            lease=ActiveLease(acquire["lease_id"], "owner-a", 105, "task-a"),
        )
        self.assertIsNone(
            propose_lease_transition(
                expired,
                plan_sha256="a" * 64,
                owner="owner-a",
                now=106,
                lease_ttl_seconds=30,
            )
        )

    def test_execution_seam_rejects_unbound_or_invalid_lease_inputs(self) -> None:
        selected = SelectedTask("task-a", "episode-a", "c" * 64, "dev", "speculoos/task-a")
        state = ReducerState(plan_sha256="a" * 64, selected_task=selected)
        cases = (
            ({"plan_sha256": "b" * 64, "owner": "owner-a", "now": 100, "lease_ttl_seconds": 30}, "match"),
            ({"plan_sha256": "invalid", "owner": "owner-a", "now": 100, "lease_ttl_seconds": 30}, "SHA-256"),
            ({"plan_sha256": "a" * 64, "owner": "", "now": 100, "lease_ttl_seconds": 30}, "owner"),
            ({"plan_sha256": "a" * 64, "owner": "owner-a", "now": -1, "lease_ttl_seconds": 30}, "now"),
            ({"plan_sha256": "a" * 64, "owner": "owner-a", "now": 100, "lease_ttl_seconds": 0}, "positive"),
        )
        for inputs, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                propose_lease_transition(state, **inputs)

    def test_integration_binding_is_feature_to_dev_only(self) -> None:
        self.assertEqual(binding_for_task("task-a").head_branch, "speculoos/task-a")
        with self.assertRaises(ValueError):
            binding_for_task("task-a", base_branch="main")
        for unsafe_task_id in ("", "../main", "task/name", " task", "task\n", "task..main", "task.", "task.lock"):
            with self.subTest(task_id=unsafe_task_id), self.assertRaisesRegex(ValueError, "safe"):
                binding_for_task(unsafe_task_id)

    def test_supervisor_is_bounded(self) -> None:
        policy = StopPolicy(max_transitions=2, deadline_unix=10)
        self.assertEqual(stop_reasons(policy, transition_count=2, now=5), ["ritournelle reducer transition limit is exhausted"])
        self.assertEqual(stop_reasons(policy, transition_count=1, now=11), ["ritournelle reducer deadline has elapsed"])


class RitournelleExternalCoreTests(unittest.TestCase):
    def action(self) -> ExternalAction:
        return ExternalAction.create(
            repository="repo/project",
            project_id="project",
            task_id="task-a",
            kind="pr",
            expected_head_sha=HEAD,
            payload_sha256=PAYLOAD,
            action_id="action-a",
        )

    def test_replay_checkpoint_projects_external_state_without_mutating_input(self) -> None:
        action = self.action()
        event = ExternalJournalEvent(
            sequence=1,
            event_id="event-1",
            action_id=action.action_id,
            idempotency_key=action.idempotency_key,
            status="started",
            attempt=1,
            expected_head_sha=HEAD,
            payload_sha256=PAYLOAD,
        )
        checkpoint = replay_external_journal([event])
        state = ReducerState(plan_sha256=PAYLOAD)
        projected = apply_external_checkpoint(state, checkpoint)
        self.assertEqual(state.external_actions, ())
        self.assertEqual(projected.external_last_sequence, 1)
        self.assertEqual(projected.external_actions[0].status, "pending")
        self.assertEqual(projected.external_actions[0].attempts, 1)
        self.assertNotEqual(state.fingerprint(), projected.fingerprint())

    def test_restart_plan_is_read_only_and_uses_core_seam(self) -> None:
        action = self.action()
        state = ReducerState(plan_sha256="project-plan")
        plan = plan_restart_reconciliation(
            state,
            [action],
            observations=[RemoteObservation(action.idempotency_key, "pr", "completed", "pr-1", HEAD, PAYLOAD)],
            current_heads={action.repository: HEAD},
        )
        self.assertEqual(plan.decision_for(action.action_id).action, "noop")
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.external_call_performed)
        self.assertEqual(state.external_actions, ())

    def _started_event(self, action: ExternalAction, *, event_id: str = "event-1") -> ExternalJournalEvent:
        return ExternalJournalEvent(
            sequence=1,
            event_id=event_id,
            action_id=action.action_id,
            idempotency_key=action.idempotency_key,
            status="started",
            attempt=1,
            expected_head_sha=HEAD,
            payload_sha256=PAYLOAD,
        )

    def test_restart_plan_accepts_matching_persisted_journal_identity(self) -> None:
        action = self.action()
        event = self._started_event(action)
        checkpoint = replay_external_journal([event])
        state = ReducerState(
            plan_sha256="project-plan",
            external_last_sequence=checkpoint.last_sequence,
            external_journal_sha256=checkpoint.journal_sha256,
        )
        plan = plan_restart_reconciliation(
            state,
            [action],
            journal_events=[event],
            observations=[RemoteObservation(action.idempotency_key, "pr", "completed", "pr-1", HEAD, PAYLOAD)],
            current_heads={action.repository: HEAD},
        )
        self.assertEqual(plan.checkpoint.journal_sha256, state.external_journal_sha256)
        self.assertEqual(plan.checkpoint.last_sequence, state.external_last_sequence)
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.external_call_performed)

    def test_restart_plan_rejects_missing_truncated_or_different_journal(self) -> None:
        action = self.action()
        event = self._started_event(action)
        other = self._started_event(action, event_id="event-other")
        checkpoint = replay_external_journal([event])
        second = ExternalJournalEvent(
            sequence=2,
            event_id="event-2",
            action_id=action.action_id,
            idempotency_key=action.idempotency_key,
            status="completed",
            attempt=1,
            expected_head_sha=HEAD,
            payload_sha256=PAYLOAD,
        )
        persisted = ReducerState(
            plan_sha256="project-plan",
            external_last_sequence=checkpoint.last_sequence,
            external_journal_sha256=checkpoint.journal_sha256,
        )
        cases = (
            (),
            (other,),
            (event, second),
        )
        for journal in cases:
            with self.subTest(journal_len=len(journal)), self.assertRaisesRegex(
                ValueError,
                "persisted journal identity",
            ):
                plan_restart_reconciliation(persisted, [action], journal_events=journal)

        sha_mismatch = ReducerState(
            plan_sha256="project-plan",
            external_last_sequence=checkpoint.last_sequence,
            external_journal_sha256="c" * 64,
        )
        sequence_mismatch = ReducerState(
            plan_sha256="project-plan",
            external_last_sequence=checkpoint.last_sequence + 1,
            external_journal_sha256=checkpoint.journal_sha256,
        )
        for state in (sha_mismatch, sequence_mismatch):
            with self.subTest(seq=state.external_last_sequence), self.assertRaisesRegex(
                ValueError,
                "persisted journal identity",
            ):
                plan_restart_reconciliation(state, [action], journal_events=[event])


if __name__ == "__main__":
    unittest.main()
