from __future__ import annotations

import unittest

from speculoos.external_reconcile import (
    ExternalAction,
    ExternalJournalEvent,
    ReconciliationPolicy,
    RemoteObservation,
    make_idempotency_key,
    plan_reconciliation,
    replay_journal,
)


HEAD = "a" * 40
OTHER_HEAD = "b" * 40
PAYLOAD = "c" * 64
OTHER_PAYLOAD = "d" * 64


class ExternalReconciliationTests(unittest.TestCase):
    def action(
        self,
        action_id: str = "action-a",
        *,
        kind: str = "pr",
        attempts: int = 0,
        head: str = HEAD,
        payload: str = PAYLOAD,
    ) -> ExternalAction:
        return ExternalAction.create(
            repository="repo/project",
            project_id="project",
            task_id="task-a",
            kind=kind,
            expected_head_sha=head,
            payload_sha256=payload,
            action_id=action_id,
            attempts=attempts,
        )

    def reconcile(self, actions, **kwargs):
        action_items = tuple(actions)
        kwargs.setdefault(
            "current_heads",
            {item.repository: HEAD for item in action_items if isinstance(item, ExternalAction)},
        )
        return plan_reconciliation(action_items, **kwargs)

    def event(
        self,
        sequence: int,
        *,
        action: ExternalAction | None = None,
        status: str = "started",
        attempt: int = 0,
        event_id: str | None = None,
    ) -> ExternalJournalEvent:
        item = action or self.action()
        return ExternalJournalEvent(
            sequence=sequence,
            event_id=event_id or f"event-{sequence}",
            action_id=item.action_id,
            idempotency_key=item.idempotency_key,
            status=status,
            attempt=attempt,
            expected_head_sha=item.expected_head_sha,
            payload_sha256=item.payload_sha256,
        )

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

    def test_idempotency_key_is_stable_and_attempt_independent(self) -> None:
        left = make_idempotency_key("repo/project", "project", "task", "pr", HEAD, PAYLOAD)
        right = make_idempotency_key("repo/project", "project", "task", "pr_create", HEAD, PAYLOAD)
        self.assertEqual(left, right)
        first = ExternalAction.create(
            repository="repo/project",
            project_id="project",
            task_id="task",
            kind="review",
            payload={"head": HEAD, "body": "exact"},
            expected_head_sha=HEAD,
            attempts=0,
        )
        second = ExternalAction.create(
            repository="repo/project",
            project_id="project",
            task_id="task",
            kind="review",
            payload={"body": "exact", "head": HEAD},
            expected_head_sha=HEAD,
            attempts=4,
        )
        self.assertEqual(first.idempotency_key, second.idempotency_key)

    def test_omitted_payload_has_one_identity_across_construction_paths(self) -> None:
        fields = {
            "repository": "repo/project",
            "project_id": "project",
            "task_id": "task",
            "kind": "review",
        }
        direct = ExternalAction.create(**fields)
        restored = ExternalAction.from_mapping(fields)
        self.assertEqual(restored.payload_sha256, direct.payload_sha256)
        self.assertEqual(restored.idempotency_key, direct.idempotency_key)
        self.assertNotEqual(direct.payload_sha256, "")

    def test_empty_payload_digest_still_binds_supplied_payload(self) -> None:
        fields = {
            "repository": "repo/project",
            "project_id": "project",
            "task_id": "task",
            "kind": "review",
            "expected_head_sha": HEAD,
        }
        left_payload = {"title": "one"}
        right_payload = {"title": "two"}
        hashed = ExternalAction.create(**fields, payload=left_payload)
        empty_digest = ExternalAction.create(
            **fields,
            payload=left_payload,
            payload_sha256="",
        )
        other_empty = ExternalAction.create(
            **fields,
            payload=right_payload,
            payload_sha256="",
        )
        self.assertEqual(empty_digest.payload_sha256, hashed.payload_sha256)
        self.assertEqual(empty_digest.idempotency_key, hashed.idempotency_key)
        self.assertNotEqual(empty_digest.idempotency_key, other_empty.idempotency_key)
        with self.assertRaisesRegex(ValueError, "does not match payload"):
            ExternalAction.create(
                **fields,
                payload=left_payload,
                payload_sha256=PAYLOAD,
            )

    def test_replay_is_contiguous_deterministic_and_preserves_latest_outcome(self) -> None:
        action = self.action()
        events = [self.event(1, action=action, status="started"), self.event(2, action=action, status="completed")]
        left = replay_journal(events)
        self.assertEqual(left, replay_journal(tuple(events)))
        self.assertEqual(left.last_sequence, 2)
        self.assertEqual(left.latest_by_key[action.idempotency_key].outcome, "completed")
        self.assertEqual(left.latest_by_key[action.idempotency_key].attempts, 0)
        with self.assertRaisesRegex(ValueError, "supplied order"):
            replay_journal(reversed(events))

        with self.assertRaisesRegex(ValueError, "contiguous"):
            replay_journal([self.event(2, action=action)])
        with self.assertRaisesRegex(ValueError, "cannot regress"):
            replay_journal([self.event(1, action=action, status="completed"), self.event(2, action=action, status="started")])

        split = ExternalJournalEvent(
            sequence=2,
            event_id="event-split",
            action_id=action.action_id,
            idempotency_key="different-key",
            status="started",
            attempt=1,
            expected_head_sha=action.expected_head_sha,
            payload_sha256=action.payload_sha256,
        )
        with self.assertRaisesRegex(ValueError, "changed idempotency key"):
            replay_journal([self.event(1, action=action), split])

    def test_replay_enforces_attempt_order_and_status_transitions(self) -> None:
        action = self.action()
        valid_retry = replay_journal(
            [
                self.event(1, action=action, status="failed", attempt=0),
                self.event(2, action=action, status="started", attempt=1),
                self.event(3, action=action, status="completed", attempt=1),
            ]
        )
        replayed = valid_retry.latest_by_key[action.idempotency_key]
        self.assertEqual(replayed.status, "completed")
        self.assertEqual(replayed.attempts, 1)

        with self.assertRaisesRegex(ValueError, "attempt cannot decrease"):
            replay_journal(
                [
                    self.event(1, action=action, status="started", attempt=2),
                    self.event(2, action=action, status="completed", attempt=1),
                ]
            )
        with self.assertRaisesRegex(ValueError, "invalid within an attempt"):
            replay_journal(
                [
                    self.event(1, action=action, status="failed", attempt=0),
                    self.event(2, action=action, status="completed", attempt=0),
                ]
            )
        with self.assertRaisesRegex(ValueError, "requires a failed or stale"):
            replay_journal(
                [
                    self.event(1, action=action, status="pending", attempt=0),
                    self.event(2, action=action, status="started", attempt=1),
                ]
            )
        with self.assertRaisesRegex(ValueError, "advance contiguously"):
            replay_journal(
                [
                    self.event(1, action=action, status="failed", attempt=0),
                    self.event(2, action=action, status="started", attempt=2),
                ]
            )
        with self.assertRaisesRegex(ValueError, "must begin in a non-terminal"):
            replay_journal(
                [
                    self.event(1, action=action, status="failed", attempt=0),
                    self.event(2, action=action, status="completed", attempt=1),
                ]
            )

    def test_not_started_action_proposes_one_bounded_retry(self) -> None:
        action = self.action()
        plan = self.reconcile([action], policy=ReconciliationPolicy(max_retry_attempts=2))
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "retry_proposed")
        self.assertEqual(decision.outcome, "not_started")
        self.assertEqual(decision.attempt, 1)
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.external_call_performed)

    def test_completed_remote_is_noop_and_duplicate_replay_cannot_repeat_write(self) -> None:
        action = self.action(kind="review")
        journal = [self.event(1, action=action, status="started"), self.event(2, action=action, status="completed")]
        plan = self.reconcile([action], journal_events=journal, observations=[self.observation(action, status="completed")])
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "noop")
        self.assertEqual(decision.outcome, "completed")
        self.assertEqual(plan.as_dict()["mutation_performed"], False)

    def test_completed_remote_without_payload_digest_is_unbound(self) -> None:
        action = self.action(kind="review")
        observation = RemoteObservation(
            idempotency_key=action.idempotency_key,
            kind=action.kind,
            status="completed",
            remote_id="remote-1",
            head_sha=HEAD,
            payload_sha256="",
        )
        plan = self.reconcile([action], observations=[observation])
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "blocked")
        self.assertIn("remote_payload_missing", decision.blockers)
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.external_call_performed)

    def test_completed_journal_with_explicit_absent_requires_inspection(self) -> None:
        action = self.action(kind="review")
        journal = [self.event(1, action=action, status="started"), self.event(2, action=action, status="completed")]
        observation = RemoteObservation(
            idempotency_key=action.idempotency_key,
            kind=action.kind,
            status="absent",
            remote_id="",
            head_sha="",
            payload_sha256="",
        )
        plan = self.reconcile([action], journal_events=journal, observations=[observation])
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "inspect")
        self.assertEqual(decision.outcome, "indeterminate")
        self.assertEqual(decision.reason, "journal_completed_without_remote_ack")
        self.assertIn("inspect_remote_before_retry", decision.blockers)
        self.assertEqual(decision.observed_status, "absent")
        self.assertFalse(plan.external_call_performed)

    def test_absent_remote_observation_rejects_object_evidence(self) -> None:
        action = self.action()
        base = {
            "idempotency_key": action.idempotency_key,
            "kind": action.kind,
            "status": "absent",
        }
        for field, value in (
            ("remote_id", "remote-1"),
            ("head_sha", HEAD),
            ("payload_sha256", PAYLOAD),
        ):
            with self.subTest(field=field, construction="mapping"):
                with self.assertRaisesRegex(
                    ValueError,
                    "absent remote observation cannot include object evidence",
                ):
                    self.reconcile([action], observations=[{**base, field: value}])
            with self.subTest(field=field, construction="typed"):
                with self.assertRaisesRegex(
                    ValueError,
                    "absent remote observation cannot include object evidence",
                ):
                    RemoteObservation(**{**base, field: value})

    def test_completed_journal_is_terminal_for_every_remote_outcome(self) -> None:
        action = self.action(kind="review")
        journal = [
            self.event(1, action=action, status="started"),
            self.event(2, action=action, status="completed"),
        ]
        for status in ("absent", "failed", "stale", "pending", "indeterminate", "completed"):
            with self.subTest(status=status):
                if status == "absent":
                    observation = RemoteObservation(
                        idempotency_key=action.idempotency_key,
                        kind=action.kind,
                        status=status,
                        remote_id="",
                        head_sha="",
                        payload_sha256="",
                    )
                else:
                    observation = self.observation(action, status=status)
                plan = self.reconcile(
                    [action],
                    journal_events=journal,
                    observations=[observation],
                )
                decision = plan.decision_for(action.action_id)
                if status == "completed":
                    self.assertEqual(decision.action, "noop")
                    self.assertEqual(decision.reason, "remote_acknowledged")
                    self.assertEqual(decision.outcome, "completed")
                else:
                    self.assertEqual(decision.action, "inspect")
                    self.assertEqual(decision.outcome, "indeterminate")
                    expected_reason = (
                        "journal_completed_without_remote_ack"
                        if status == "absent"
                        else "journal_completed_remote_conflict"
                    )
                    self.assertEqual(decision.reason, expected_reason)
                    self.assertEqual(decision.observed_status, status)
                self.assertEqual(plan.retry_proposals, ())
                self.assertFalse(plan.external_call_performed)

    def test_pending_and_indeterminate_states_never_blindly_retry(self) -> None:
        action = self.action()
        pending_remote = self.reconcile([action], observations=[self.observation(action, status="pending")])
        self.assertEqual(pending_remote.decision_for(action.action_id).action, "wait")
        self.assertEqual(pending_remote.decision_for(action.action_id).outcome, "pending")

        pending_journal = self.reconcile([action], journal_events=[self.event(1, action=action, status="started")])
        self.assertEqual(pending_journal.decision_for(action.action_id).action, "inspect")
        self.assertEqual(pending_journal.decision_for(action.action_id).outcome, "indeterminate")

        absent = RemoteObservation(
            idempotency_key=action.idempotency_key,
            kind=action.kind,
            status="absent",
            remote_id="",
            head_sha="",
            payload_sha256="",
        )
        pending_absent = self.reconcile(
            [action], journal_events=[self.event(1, action=action, status="started")], observations=[absent]
        )
        self.assertEqual(pending_absent.decision_for(action.action_id).action, "inspect")
        self.assertEqual(pending_absent.decision_for(action.action_id).reason, "journal_pending_without_remote_observation")

        uncertain = self.reconcile([action], observations=[self.observation(action, status="indeterminate")])
        self.assertEqual(uncertain.decision_for(action.action_id).reason, "inspect_before_retry")
        self.assertEqual(uncertain.decision_for(action.action_id).action, "inspect")

    def test_failed_or_stale_remote_respects_inspect_before_retry_policy(self) -> None:
        action = self.action(kind="push", attempts=1)
        failed = self.reconcile([action], observations=[self.observation(action, status="failed")])
        failed_decision = failed.decision_for(action.action_id)
        self.assertEqual(failed_decision.action, "inspect")
        self.assertEqual(failed_decision.reason, "inspect_before_retry")
        self.assertEqual(failed_decision.attempt, 1)
        self.assertEqual(failed.retry_proposals, ())

        retry_allowed = self.reconcile(
            [action],
            observations=[self.observation(action, status="failed")],
            policy=ReconciliationPolicy(inspect_before_retry=False),
        )
        retry_decision = retry_allowed.decision_for(action.action_id)
        self.assertEqual(retry_decision.action, "retry_proposed")
        self.assertEqual(retry_decision.attempt, 2)
        self.assertNotEqual(failed.plan_sha256, retry_allowed.plan_sha256)

        exhausted = self.reconcile(
            [self.action(kind="push", attempts=2)],
            policy=ReconciliationPolicy(max_retry_attempts=2),
        )
        exhausted_decision = exhausted.decision_for("action-a")
        self.assertEqual(exhausted_decision.reason, "retry_budget_exhausted")
        self.assertEqual(exhausted_decision.action, "blocked")

        stale_action = self.action(kind="advancement")
        stale = self.reconcile(
            [stale_action],
            observations=[self.observation(stale_action, status="stale")],
        )
        self.assertEqual(stale.decision_for("action-a").action, "inspect")
        stale_retry = self.reconcile(
            [stale_action],
            observations=[self.observation(stale_action, status="stale")],
            policy=ReconciliationPolicy(inspect_before_retry=False),
        )
        self.assertEqual(stale_retry.decision_for("action-a").action, "retry_proposed")

    def test_exact_head_payload_and_duplicate_remote_state_fail_closed(self) -> None:
        action = self.action()
        head_drift = self.reconcile([action], current_heads={action.repository: OTHER_HEAD})
        self.assertEqual(head_drift.decision_for(action.action_id).action, "blocked")
        self.assertIn(f"local_head:{OTHER_HEAD}!={HEAD}", head_drift.decision_for(action.action_id).blockers)

        remote_drift = self.reconcile([action], observations=[self.observation(action, head=OTHER_HEAD)])
        self.assertIn(f"remote_head:{OTHER_HEAD}!={HEAD}", remote_drift.decision_for(action.action_id).blockers)

        payload_drift = self.reconcile([action], observations=[self.observation(action, payload=OTHER_PAYLOAD)])
        self.assertIn("remote_payload_drift", payload_drift.decision_for(action.action_id).blockers)

        duplicate = self.reconcile(
            [action],
            observations=[self.observation(action, remote_id="remote-1"), self.observation(action, remote_id="remote-2")],
        )
        self.assertEqual(duplicate.decision_for(action.action_id).reason, "duplicate_remote_state")
        self.assertEqual(duplicate.decision_for(action.action_id).remote_ids, ("remote-1", "remote-2"))

    def test_current_head_repository_normalization_collision_fails_closed(self) -> None:
        action = self.action()
        for current_heads in (
            {action.repository: HEAD, f" {action.repository} ": OTHER_HEAD},
            {f" {action.repository} ": OTHER_HEAD, action.repository: HEAD},
        ):
            with self.subTest(current_heads=current_heads):
                with self.assertRaisesRegex(ValueError, "duplicate normalized repository"):
                    self.reconcile([action], current_heads=current_heads)

    def test_manual_merge_cleanup_gates_and_orphan_remote_are_explicit(self) -> None:
        merge = self.action(kind="merge")
        merge_plan = self.reconcile([merge], observations=[self.observation(merge, status="failed")])
        self.assertEqual(merge_plan.decision_for(merge.action_id).action, "blocked")
        self.assertEqual(merge_plan.decision_for(merge.action_id).reason, "manual_gate_required")

        cleanup = self.action(kind="cleanup")
        cleanup_plan = self.reconcile([cleanup], journal_events=[self.event(1, action=cleanup, status="stale")])
        self.assertEqual(cleanup_plan.decision_for(cleanup.action_id).reason, "manual_gate_required")

        orphan = RemoteObservation("orphan-key", "pr", "completed", "remote-orphan", HEAD, PAYLOAD)
        orphan_plan = self.reconcile([], observations=[orphan])
        self.assertEqual(orphan_plan.blocked[0].reason, "orphan_remote_state")

    def test_journal_and_remote_drift_is_rejected_before_any_proposal(self) -> None:
        action = self.action()
        drift_event = ExternalJournalEvent(
            sequence=1,
            event_id="event-1",
            action_id=action.action_id,
            idempotency_key=action.idempotency_key,
            status="started",
            expected_head_sha=OTHER_HEAD,
            payload_sha256=action.payload_sha256,
        )
        plan = self.reconcile([action], journal_events=[drift_event])
        self.assertEqual(plan.decision_for(action.action_id).action, "blocked")
        self.assertIn("journal_head_drift", plan.decision_for(action.action_id).blockers)

        duplicate_key = ExternalAction.create(
            action_id="action-b",
            kind=action.kind,
            repository=action.repository,
            project_id=action.project_id,
            task_id=action.task_id,
            expected_head_sha=action.expected_head_sha,
            payload_sha256=action.payload_sha256,
        )
        with self.assertRaisesRegex(ValueError, "unique idempotency"):
            self.reconcile([action, duplicate_key])

    def test_missing_current_head_blocks_even_when_remote_is_absent(self) -> None:
        decision = plan_reconciliation([self.action()]).decision_for("action-a")
        self.assertEqual(decision.action, "blocked")
        self.assertIn("local_head_missing", decision.blockers)

    def test_missing_remote_head_blocks_completed_remote_noop(self) -> None:
        action = self.action()
        observation = self.observation(action, head="")
        plan = self.reconcile(
            [action],
            current_heads={action.repository: HEAD},
            observations=[observation],
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "blocked")
        self.assertIn("remote_head_missing", decision.blockers)

    def test_idempotency_key_must_match_immutable_action_fields(self) -> None:
        with self.assertRaisesRegex(ValueError, "not bound"):
            ExternalAction.create(
                repository="repo/project",
                project_id="project",
                task_id="task-a",
                kind="pr",
                expected_head_sha=HEAD,
                payload_sha256=PAYLOAD,
                idempotency_key="caller-supplied-key",
            )


if __name__ == "__main__":
    unittest.main()
