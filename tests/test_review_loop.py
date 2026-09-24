from __future__ import annotations

import unittest

from speculoos.cli import build_parser
from speculoos.conflict_reservations import build_conflict_graph, reserve_conflict_free
from speculoos.decomposition_planner import plan_ready_frontier
from speculoos.external_reconcile import (
    ExternalAction,
    ExternalJournalEvent,
    ReconciliationPolicy,
    RemoteObservation,
    plan_reconciliation,
    replay_journal,
)
from speculoos.ritournelle_scheduler import SchedulerPolicy, select_ready_frontier
from speculoos.task_metadata import canonical_payload_sha256
from speculoos.workboard_dispatch import (
    WORKBOARD_DISPATCH_INTERFACE_VERSION,
    WORKBOARD_RECONCILE_ACTION,
    WorkboardDispatchPlan,
    WorkboardDispatchPolicy,
    VerifiedWorkspace,
    apply_workboard_dispatch,
    plan_workboard_dispatch,
    workboard_operation_authorization_digest,
)
from speculoos.worker_pool import AdmissionCandidate, WorkerPoolPolicy, plan_worker_admission

HEAD = "a" * 40
PAYLOAD = "b" * 64
REPOSITORY = "repo/project"


class ReviewLoopSafetyTests(unittest.TestCase):
    def external_action(self, *, task_id: str = "task-a", kind: str = "review") -> ExternalAction:
        return ExternalAction.create(
            repository=REPOSITORY,
            project_id="project",
            task_id=task_id,
            kind=kind,
            expected_head_sha=HEAD,
            payload_sha256=PAYLOAD,
        )

    def remote_observation(
        self,
        action: ExternalAction,
        *,
        status: str = "failed",
        remote_id: str = "",
    ) -> RemoteObservation:
        return RemoteObservation(
            idempotency_key=action.idempotency_key,
            kind=action.kind,
            status=status,
            remote_id=remote_id,
            head_sha=HEAD,
            payload_sha256=PAYLOAD,
        )

    def worker_candidate(self, task_id: str, **kwargs: object) -> dict[str, object]:
        return {
            "task_id": task_id,
            "priority": kwargs.get("priority", 2),
            "critical_path": kwargs.get("critical_path", 0),
            "wait_cycles": kwargs.get("wait_cycles", 0),
            "queue_position": kwargs.get("queue_position", 0),
            "retry_count": kwargs.get("retry_count", 0),
            "resources": kwargs.get("resources", []),
        }

    def worker_attempt(
        self,
        task_id: str,
        *,
        status: str = "running",
        lease_id: str = "lease-1",
        attempt: int = 1,
        lease_expires_at: int = 400,
        last_heartbeat_at: int = 300,
        contract_sha256: str | None = None,
    ) -> dict[str, object]:
        if contract_sha256 is None:
            contract_sha256 = AdmissionCandidate.from_mapping(
                self.worker_candidate(task_id)
            ).contract_sha256
        return {
            "task_id": task_id,
            "worker_id": "worker-1",
            "lease_id": lease_id,
            "attempt": attempt,
            "acquired_at": 100,
            "lease_expires_at": lease_expires_at,
            "last_heartbeat_at": last_heartbeat_at,
            "status": status,
            "resources": [],
            "contract_sha256": contract_sha256,
        }

    def observed_workboard_attempt(
        self,
        task_id: str,
        *,
        status: str = "running",
        started_at: int = 100,
        last_heartbeat_at: int = 100,
        proof_status: str = "missing",
        closeout_status: str | None = None,
        attempt_id: str = "attempt-a",
        attempt: int = 1,
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "card_id": "card-a",
            "attempt_id": attempt_id,
            "attempt": attempt,
            "worker_id": "worker-a",
            "lease_id": "lease-a",
            "status": status,
            "session_id": "session-a",
            "started_at": started_at,
            "last_heartbeat_at": last_heartbeat_at,
            "proof_status": proof_status,
            "closeout_status": closeout_status,
        }

    def workboard_mapping(
        self, task_id: str = "task-a", *, contract_sha256: str
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "card_id": "card-a",
            "idempotency_key": "workboard-sync-key-a",
            "contract_sha256": contract_sha256,
            "workspace": "/tmp/speculoos/task-a",
            "workspace_owner": "speculoos",
        }

    def contract(
        self,
        task_id: str,
        *,
        dependencies: list[str] | None = None,
        writes: list[str] | None = None,
        status: str = "planned",
        priority: str = "normal",
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "episode_id": task_id,
            "status": status,
            "priority": priority,
            "dependencies": [
                {"episode_id": dependency, "task_id": dependency}
                for dependency in (dependencies or [])
            ],
            "read_paths": [],
            "exclusive_write_paths": writes or [],
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": "parallel_frontier",
        }

    def test_duplicate_remote_observations_without_ids_block_retry(self) -> None:
        action = self.external_action()
        plan = plan_reconciliation(
            [action],
            current_heads={REPOSITORY: HEAD},
            observations=[
                self.remote_observation(action, remote_id=""),
                self.remote_observation(action, remote_id=""),
            ],
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "blocked")
        self.assertEqual(decision.reason, "duplicate_remote_state")
        self.assertIn("duplicate_remote_state", decision.blockers)
        self.assertEqual(plan.retry_proposals, ())

    def test_retry_idempotency_boundary_respects_max_attempts(self) -> None:
        action = ExternalAction.create(
            repository=REPOSITORY,
            project_id="project",
            task_id="task-a",
            kind="push",
            expected_head_sha=HEAD,
            payload_sha256=PAYLOAD,
            attempts=2,
        )
        plan = plan_reconciliation(
            [action],
            current_heads={REPOSITORY: HEAD},
            policy=ReconciliationPolicy(max_retry_attempts=2),
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "blocked")
        self.assertEqual(decision.reason, "retry_budget_exhausted")
        self.assertEqual(plan.retry_proposals, ())

    def test_restart_replay_produces_identical_plan(self) -> None:
        action = self.external_action()
        events = [
            ExternalJournalEvent(
                sequence=1,
                event_id="event-1",
                action_id=action.action_id,
                idempotency_key=action.idempotency_key,
                status="started",
                expected_head_sha=action.expected_head_sha,
                payload_sha256=action.payload_sha256,
            )
        ]
        first = plan_reconciliation(
            [action],
            journal_events=events,
            current_heads={REPOSITORY: HEAD},
        )
        second = plan_reconciliation(
            [action],
            journal_events=list(reversed(events)),
            current_heads={REPOSITORY: HEAD},
        )
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        self.assertEqual(first.decision_for(action.action_id).action, "inspect")
        checkpoint = replay_journal(events)
        self.assertEqual(checkpoint.latest_by_key[action.idempotency_key].outcome, "pending")

    def test_lease_expiry_recovery_is_bounded_without_mutation(self) -> None:
        plan = plan_worker_admission(
            [self.worker_candidate("expired"), self.worker_candidate("other")],
            policy=WorkerPoolPolicy(max_workers=2, heartbeat_timeout_seconds=50),
            now=500,
            active_attempts=[
                self.worker_attempt("expired", lease_expires_at=400, last_heartbeat_at=350),
            ],
        )
        self.assertEqual(plan.decision_for("expired").action, "recover")
        self.assertEqual(plan.decision_for("expired").reason, "lease_expired")
        self.assertTrue(plan.recovery_proposals[0].safe_to_retry)
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.dispatch_performed)

    def test_lease_expiry_recovery_without_contract_digest_is_not_safe_to_retry(self) -> None:
        plan = plan_worker_admission(
            [self.worker_candidate("expired")],
            policy=WorkerPoolPolicy(max_workers=1, heartbeat_timeout_seconds=50),
            now=500,
            active_attempts=[
                self.worker_attempt(
                    "expired",
                    lease_expires_at=400,
                    last_heartbeat_at=350,
                    contract_sha256="",
                ),
            ],
        )
        self.assertEqual(plan.decision_for("expired").action, "recover")
        self.assertFalse(plan.recovery_proposals[0].safe_to_retry)

    def test_dependency_cycles_block_frontier_progression(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("a", dependencies=["b"]),
                self.contract("b", dependencies=["a"]),
                self.contract("ready"),
            ]
        )
        self.assertEqual(plan.ready_task_ids, ("ready",))
        self.assertEqual(plan.decision_for("a").reason, "dependency_cycle")
        self.assertEqual(plan.decision_for("b").reason, "dependency_cycle")

    def test_path_ancestry_conflicts_block_parallel_reservation(self) -> None:
        graph = build_conflict_graph(
            [
                self.contract("writer", writes=["src/shared"]),
                self.contract("nested", writes=["src/shared/nested.py"]),
            ]
        )
        plan = reserve_conflict_free(graph, ["writer", "nested"], max_parallel=2)
        by_id = {decision.task_id: decision for decision in plan.decisions}
        self.assertTrue(by_id["nested"].reserved)
        self.assertEqual(by_id["writer"].reason, "conflict")
        self.assertEqual(by_id["writer"].blocked_by, ("nested",))

    def test_scheduler_frontier_respects_dependency_and_path_conflicts(self) -> None:
        contracts = [
            self.contract("blocked-child", dependencies=["parent"]),
            self.contract("parent", status="in_progress"),
            self.contract("low", priority="low", writes=["src/shared.py"]),
            self.contract("high", priority="high", writes=["src/shared.py"]),
        ]
        plan = select_ready_frontier(contracts, policy=SchedulerPolicy(max_parallel=3))
        self.assertEqual(plan.decision_for("blocked-child").reason, "dependency_pending")
        self.assertEqual(plan.decision_for("low").reason, "conflict")
        self.assertEqual(plan.decision_for("low").blockers, ("high",))

    def test_cli_admit_worker_remains_compatible(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "manege",
                "admit-worker",
                "--task",
                "pr-review-loop",
                "--worker-output-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
                "--session-ref-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/session-cursor.json",
            ]
        )
        self.assertEqual(args.command, "manege")
        self.assertEqual(args.manege_command, "admit-worker")
        self.assertEqual(args.task, "pr-review-loop")

    def test_workboard_dispatch_requires_policy_gate(self) -> None:
        pool = plan_worker_admission(
            [self.worker_candidate("task-a", priority=3, queue_position=1)],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        mapping = {
            "task_id": "task-a",
            "card_id": "card-a",
            "idempotency_key": "workboard-sync-key-a",
            "contract_sha256": pool.contract_sha256_for("task-a"),
            "workspace": "/tmp/speculoos/task-a",
            "workspace_owner": "speculoos",
        }
        gated = plan_workboard_dispatch(
            pool,
            card_mappings=[mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1),
            now=100,
        )
        self.assertEqual(gated.operation_for("task-a").action, "blocked")
        self.assertIn("policy_dispatch_denied", gated.operation_for("task-a").blockers)

    def test_stale_running_with_completed_observation_suppresses_safe_retry(self) -> None:
        plan = plan_worker_admission(
            [self.worker_candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1, heartbeat_timeout_seconds=50, retry_budget=2),
            now=500,
            active_attempts=[
                self.worker_attempt(
                    "task-a",
                    status="running",
                    lease_id="lease-running",
                    lease_expires_at=400,
                    last_heartbeat_at=350,
                ),
                self.worker_attempt(
                    "task-a",
                    status="completed",
                    lease_id="lease-completed",
                    attempt=1,
                    last_heartbeat_at=150,
                ),
            ],
        )
        self.assertEqual(plan.decision_for("task-a").action, "blocked")
        self.assertEqual(plan.decision_for("task-a").reason, "mixed_attempt_observations")
        self.assertEqual(len(plan.recovery_proposals), 1)
        self.assertFalse(plan.recovery_proposals[0].safe_to_retry)
        self.assertIsNone(plan.recovery_proposals[0].retry_after)

    def test_workboard_dispatch_rejects_future_terminal_attempt_timestamps(self) -> None:
        pool = plan_worker_admission(
            [self.worker_candidate("task-a", priority=3, queue_position=1)],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        policy = WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True)
        mapping = self.workboard_mapping(
            contract_sha256=pool.contract_sha256_for("task-a")
        )
        for status in ("completed", "failed", "cancelled", "running"):
            with self.subTest(status=status):
                with self.assertRaisesRegex(ValueError, "cannot be in the future"):
                    plan_workboard_dispatch(
                        pool,
                        card_mappings=[mapping],
                        observed_attempts=[
                            self.observed_workboard_attempt(
                                "task-a",
                                status=status,
                                started_at=101,
                                last_heartbeat_at=101,
                            )
                        ],
                        policy=policy,
                        now=100,
                    )
                with self.assertRaisesRegex(ValueError, "cannot be in the future"):
                    plan_workboard_dispatch(
                        pool,
                        card_mappings=[mapping],
                        observed_attempts=[
                            self.observed_workboard_attempt(
                                "task-a",
                                status=status,
                                started_at=100,
                                last_heartbeat_at=101,
                                proof_status="passed" if status == "completed" else "missing",
                            )
                        ],
                        policy=policy,
                        now=100,
                    )

    def test_workboard_dispatch_future_completed_attempt_cannot_authorize_closeout(self) -> None:
        pool = plan_worker_admission(
            [self.worker_candidate("task-a", priority=3, queue_position=1)],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        with self.assertRaisesRegex(ValueError, "cannot be in the future"):
            plan_workboard_dispatch(
                pool,
                card_mappings=[
                    self.workboard_mapping(
                        contract_sha256=pool.contract_sha256_for("task-a")
                    )
                ],
                observed_attempts=[
                    self.observed_workboard_attempt(
                        "task-a",
                        status="completed",
                        started_at=100,
                        last_heartbeat_at=101,
                        proof_status="passed",
                    )
                ],
                policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
                now=100,
            )

    def test_explicit_absent_observation_without_remote_head_can_retry(self) -> None:
        action = self.external_action()
        plan = plan_reconciliation(
            [action],
            current_heads={REPOSITORY: HEAD},
            observations=[
                RemoteObservation(
                    idempotency_key=action.idempotency_key,
                    kind=action.kind,
                    status="absent",
                    remote_id="",
                    head_sha="",
                    payload_sha256="",
                )
            ],
            policy=ReconciliationPolicy(max_retry_attempts=2),
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "retry_proposed")
        self.assertNotIn("remote_head_missing", decision.blockers)

    def test_completed_remote_observation_still_requires_remote_head(self) -> None:
        action = self.external_action()
        plan = plan_reconciliation(
            [action],
            current_heads={REPOSITORY: HEAD},
            observations=[
                RemoteObservation(
                    idempotency_key=action.idempotency_key,
                    kind=action.kind,
                    status="completed",
                    remote_id="remote-1",
                    head_sha="",
                    payload_sha256=PAYLOAD,
                )
            ],
        )
        decision = plan.decision_for(action.action_id)
        self.assertEqual(decision.action, "blocked")
        self.assertIn("remote_head_missing", decision.blockers)

    def test_reconcile_only_plan_applies_when_dispatch_denied(self) -> None:
        pool = plan_worker_admission(
            [self.worker_candidate("task-a", priority=3, queue_position=1)],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        plan = plan_workboard_dispatch(
            pool,
            card_mappings=[
                self.workboard_mapping(
                    contract_sha256=pool.contract_sha256_for("task-a")
                )
            ],
            observed_attempts=[
                {
                    **self.observed_workboard_attempt(
                        "task-a",
                        started_at=90,
                        last_heartbeat_at=100,
                    ),
                    "lease_id": pool.decision_for("task-a").lease_id,
                }
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=False),
            now=100,
        )
        self.assertEqual(plan.operation_for("task-a").action, "reconcile")
        self.assertFalse(plan.dispatch_allowed)

        class ReconcileWriter:
            def __init__(self) -> None:
                self.reconciled: list[tuple[str, dict[str, object]]] = []

            def dispatch_card(
                self,
                payload: dict[str, object],
                *,
                workspace: VerifiedWorkspace | None,
            ) -> str:
                raise AssertionError("dispatch should not run for reconcile-only plan")

            def reconcile_attempt(self, attempt_id: str, payload: dict[str, object]) -> None:
                self.reconciled.append((attempt_id, payload))

        writer = ReconcileWriter()
        policy_digest = "b" * 64
        authority = {
            "policy_digest": policy_digest,
            "allowed_actions": [WORKBOARD_RECONCILE_ACTION],
            "allowed_operation_digests": [
                workboard_operation_authorization_digest(
                    policy_digest, plan.plan_sha256, plan.operation_for("task-a")
                )
            ],
        }
        result = apply_workboard_dispatch(plan, writer=writer, policy_authority=authority, confirm=True)
        self.assertEqual(result.reconciled_attempt_ids, ("attempt-a",))
        self.assertEqual(result.dispatched_attempt_ids, ())
        self.assertFalse(result.dispatch_performed)

    def test_mixed_dispatch_plan_still_requires_dispatch_permission(self) -> None:
        pool = plan_worker_admission(
            [
                self.worker_candidate("task-a", priority=3, queue_position=1),
                self.worker_candidate("task-b", priority=2, queue_position=2),
            ],
            policy=WorkerPoolPolicy(max_workers=2),
            now=100,
        )
        allowed_plan = plan_workboard_dispatch(
            pool,
            card_mappings=[
                self.workboard_mapping(
                    "task-a",
                    contract_sha256=pool.contract_sha256_for("task-a"),
                ),
                {
                    **self.workboard_mapping(
                        "task-b",
                        contract_sha256=pool.contract_sha256_for("task-b"),
                    ),
                    "card_id": "card-b",
                    "idempotency_key": "workboard-sync-key-b",
                },
            ],
            observed_attempts=[
                {
                    **self.observed_workboard_attempt(
                        "task-b",
                        started_at=90,
                        last_heartbeat_at=100,
                        attempt_id="attempt-b",
                    ),
                    "card_id": "card-b",
                    "lease_id": pool.decision_for("task-b").lease_id,
                }
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=2, allow_dispatch=True),
            now=100,
        )
        self.assertEqual(allowed_plan.operation_for("task-a").action, "dispatch")
        self.assertEqual(allowed_plan.operation_for("task-b").action, "reconcile")
        policy_digest = "b" * 64
        authority = {
            "policy_digest": policy_digest,
            "allowed_actions": [WORKBOARD_RECONCILE_ACTION],
            "allowed_operation_digests": [
                workboard_operation_authorization_digest(
                    policy_digest, allowed_plan.plan_sha256, allowed_plan.operation_for("task-b")
                )
            ],
        }
        with self.assertRaisesRegex(PermissionError, "workboard_dispatch"):
            apply_workboard_dispatch(allowed_plan, writer=object(), policy_authority=authority, confirm=True)

        denied_payload = {
            "interface_version": WORKBOARD_DISPATCH_INTERFACE_VERSION,
            "operations": [item.canonical_payload for item in allowed_plan.operations],
            "policy": allowed_plan.policy.canonical_payload,
            "frontier_sha256": allowed_plan.frontier_sha256,
            "dispatch_allowed": False,
            "mutation_performed": False,
            "dispatch_performed": False,
        }
        denied_plan = WorkboardDispatchPlan(
            operations=allowed_plan.operations,
            policy=allowed_plan.policy,
            frontier_sha256=allowed_plan.frontier_sha256,
            plan_sha256=canonical_payload_sha256(denied_payload),
            dispatch_allowed=False,
        )
        with self.assertRaisesRegex(PermissionError, "policy-disabled"):
            apply_workboard_dispatch(denied_plan, writer=object(), policy_authority=authority, confirm=True)

    def test_historical_failure_backoff_blocks_zero_retry_count_candidate(self) -> None:
        policy = WorkerPoolPolicy(max_workers=1, retry_budget=2, backoff_base_seconds=30)
        candidate = self.worker_candidate("task-a", retry_count=0)
        failure_evidence = [
            self.worker_attempt(
                "task-a",
                status="failed",
                lease_id="lease-failed",
                lease_expires_at=980,
                last_heartbeat_at=970,
            )
        ]
        blocked = plan_worker_admission(
            [candidate],
            policy=policy,
            now=990,
            active_attempts=failure_evidence,
        )
        self.assertEqual(blocked.decision_for("task-a").action, "queued")
        self.assertEqual(blocked.decision_for("task-a").reason, "retry_backoff")
        self.assertEqual(blocked.decision_for("task-a").retry_after, 1_000)

        admitted = plan_worker_admission(
            [candidate],
            policy=policy,
            now=1_030,
            active_attempts=failure_evidence,
        )
        self.assertEqual(admitted.decision_for("task-a").action, "admit")
        self.assertEqual(admitted.decision_for("task-a").attempt, 2)

    def test_retry_backoff_deadline_is_stable_across_replans(self) -> None:
        policy = WorkerPoolPolicy(max_workers=1, retry_budget=2, backoff_base_seconds=30)
        candidate = self.worker_candidate("task-a", retry_count=1)
        failure_evidence = [
            self.worker_attempt(
                "task-a",
                status="failed",
                lease_id="lease-failed",
                lease_expires_at=980,
                last_heartbeat_at=970,
            )
        ]
        first = plan_worker_admission(
            [candidate],
            policy=policy,
            now=990,
            active_attempts=failure_evidence,
        )
        self.assertEqual(first.decision_for("task-a").action, "queued")
        self.assertEqual(first.decision_for("task-a").reason, "retry_backoff")
        self.assertEqual(first.decision_for("task-a").retry_after, 1_000)

        second = plan_worker_admission(
            [candidate],
            policy=policy,
            now=1_030,
            active_attempts=failure_evidence,
        )
        self.assertEqual(second.decision_for("task-a").action, "admit")
        self.assertEqual(second.decision_for("task-a").reason, "capacity_available")


if __name__ == "__main__":
    unittest.main()
