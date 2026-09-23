from __future__ import annotations

import unittest

from speculoos.ritournelle_scheduler import SchedulerPolicy, select_ready_frontier
from speculoos.worker_pool import (
    AdmissionCandidate,
    WorkerAttempt,
    WorkerPoolPolicy,
    plan_worker_admission,
)


class WorkerPoolTests(unittest.TestCase):
    def candidate(
        self,
        task_id: str,
        *,
        priority: int = 2,
        critical_path: int = 0,
        wait_cycles: int = 0,
        resources: list[str] | None = None,
        queue_position: int = 0,
        retry_count: int = 0,
        retry_after: int | None = None,
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "priority": priority,
            "critical_path": critical_path,
            "wait_cycles": wait_cycles,
            "resources": resources or [],
            "queue_position": queue_position,
            "retry_count": retry_count,
            "retry_after": retry_after,
        }

    def digest(self, candidate: dict[str, object]) -> str:
        return AdmissionCandidate.from_mapping(candidate).contract_sha256

    def attempt(
        self,
        task_id: str,
        *,
        worker_id: str = "worker-1",
        lease_id: str = "lease-1",
        attempt: int = 1,
        acquired_at: int = 100,
        lease_expires_at: int = 400,
        last_heartbeat_at: int = 300,
        status: str = "running",
        resources: list[str] | None = None,
        contract_sha256: str | None = None,
    ) -> dict[str, object]:
        resources = resources or []
        if contract_sha256 is None:
            contract_sha256 = self.digest(self.candidate(task_id, resources=resources))
        return {
            "task_id": task_id,
            "worker_id": worker_id,
            "lease_id": lease_id,
            "attempt": attempt,
            "acquired_at": acquired_at,
            "lease_expires_at": lease_expires_at,
            "last_heartbeat_at": last_heartbeat_at,
            "status": status,
            "resources": resources,
            "contract_sha256": contract_sha256,
        }

    def test_successful_terminal_attempt_blocks_duplicate_admission(self) -> None:
        first = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt(
                    "task-a",
                    attempt=first.decision_for("task-a").attempt or 1,
                    lease_id=first.decision_for("task-a").lease_id or "lease-1",
                    last_heartbeat_at=150,
                    status="completed",
                )
            ],
        )
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "blocked")
        self.assertEqual(decision.reason, "successful_attempt_observed")
        self.assertEqual(plan.admitted_task_ids, ())

    def test_completed_attempt_from_older_contract_does_not_block_admission(self) -> None:
        current = self.candidate("task-a")
        older = self.candidate("task-a", resources=["cpu"])
        self.assertNotEqual(self.digest(current), self.digest(older))
        plan = plan_worker_admission(
            [current],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt(
                    "task-a",
                    status="completed",
                    last_heartbeat_at=150,
                    resources=["cpu"],
                    contract_sha256=self.digest(older),
                )
            ],
        )
        self.assertEqual(plan.decision_for("task-a").action, "admit")
        self.assertNotEqual(plan.decision_for("task-a").reason, "successful_attempt_observed")

    def test_running_attempt_from_older_contract_fails_closed(self) -> None:
        current = self.candidate("task-a", priority=2)
        older = self.candidate("task-a", priority=3)
        self.assertNotEqual(self.digest(current), self.digest(older))
        plan = plan_worker_admission(
            [current],
            policy=WorkerPoolPolicy(max_workers=2),
            now=200,
            active_attempts=[
                self.attempt(
                    "task-a",
                    last_heartbeat_at=150,
                    contract_sha256=self.digest(older),
                )
            ],
        )
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "blocked")
        self.assertEqual(decision.reason, "contract_identity_mismatch")
        self.assertNotEqual(decision.action, "already_running")
        self.assertNotIn("task-a", plan.admitted_task_ids)

    def test_missing_attempt_contract_digest_cannot_suppress_or_consume_identity(self) -> None:
        running = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt("task-a", last_heartbeat_at=150, contract_sha256="")
            ],
        )
        self.assertEqual(running.decision_for("task-a").action, "blocked")
        self.assertEqual(running.decision_for("task-a").reason, "contract_identity_missing")
        completed = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt(
                    "task-a",
                    status="completed",
                    last_heartbeat_at=150,
                    contract_sha256="",
                )
            ],
        )
        self.assertEqual(completed.decision_for("task-a").action, "admit")
        self.assertNotEqual(completed.decision_for("task-a").reason, "successful_attempt_observed")

    def test_failed_terminal_attempt_can_be_readmitted_with_new_identity(self) -> None:
        first = plan_worker_admission(
            [self.candidate("task-a")], policy=WorkerPoolPolicy(max_workers=1), now=100
        )
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt(
                    "task-a",
                    attempt=first.decision_for("task-a").attempt or 1,
                    lease_id=first.decision_for("task-a").lease_id or "lease-1",
                    status="failed",
                    last_heartbeat_at=150,
                )
            ],
        )
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "admit")
        self.assertEqual(decision.attempt, 2)
        self.assertNotEqual(decision.lease_id, first.decision_for("task-a").lease_id)

    def test_unbound_terminal_failures_do_not_affect_current_contract_retries(self) -> None:
        current = self.candidate("task-a", priority=2)
        older = self.candidate("task-a", priority=3)
        self.assertNotEqual(self.digest(current), self.digest(older))
        observations = (
            self.attempt(
                "task-a",
                attempt=3,
                lease_id="old-failed",
                status="failed",
                last_heartbeat_at=150,
                contract_sha256=self.digest(older),
            ),
            self.attempt(
                "task-a",
                attempt=2,
                lease_id="unbound-cancelled",
                status="cancelled",
                last_heartbeat_at=150,
                contract_sha256="",
            ),
        )
        for observation in observations:
            with self.subTest(
                status=observation["status"],
                contract_sha256=observation["contract_sha256"],
            ):
                plan = plan_worker_admission(
                    [current],
                    policy=WorkerPoolPolicy(
                        max_workers=1,
                        retry_budget=0,
                        backoff_base_seconds=30,
                    ),
                    now=200,
                    active_attempts=[observation],
                )
                decision = plan.decision_for("task-a")
                self.assertEqual(decision.action, "admit")
                self.assertEqual(decision.reason, "capacity_available")
                self.assertEqual(decision.attempt, 1)
                self.assertIsNone(decision.retry_after)

    def test_sequential_unsuccessful_history_can_be_readmitted(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1, retry_budget=2),
            now=500,
            active_attempts=[
                self.attempt(
                    "task-a",
                    attempt=1,
                    lease_id="lease-1",
                    acquired_at=100,
                    last_heartbeat_at=150,
                    status="failed",
                ),
                self.attempt(
                    "task-a",
                    worker_id="worker-2",
                    attempt=2,
                    lease_id="lease-2",
                    acquired_at=200,
                    lease_expires_at=500,
                    last_heartbeat_at=250,
                    status="cancelled",
                ),
            ],
        )
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "admit")
        self.assertEqual(decision.reason, "capacity_available")
        self.assertEqual(decision.attempt, 3)
        self.assertEqual(plan.admitted_task_ids, ("task-a",))

    def test_multi_completed_history_is_replay_stable(self) -> None:
        attempts = [
            self.attempt(
                "task-a",
                attempt=1,
                lease_id="lease-a",
                status="completed",
                acquired_at=100,
                last_heartbeat_at=150,
            ),
            self.attempt(
                "task-a",
                attempt=2,
                lease_id="lease-b",
                status="completed",
                acquired_at=160,
                last_heartbeat_at=180,
            ),
        ]
        first = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=attempts,
        )
        reversed_input = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=list(reversed(attempts)),
        )
        self.assertEqual(first.plan_sha256, reversed_input.plan_sha256)
        self.assertEqual(first.decisions, reversed_input.decisions)
        self.assertEqual(first.decision_for("task-a").action, "blocked")

    def test_terminal_duplicate_lease_history_blocks_reuse(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt("task-a", attempt=1, lease_id="historical", status="completed", last_heartbeat_at=150),
                self.attempt("task-a", attempt=2, lease_id="historical", status="completed", last_heartbeat_at=150),
            ],
        )
        self.assertEqual(plan.decision_for("task-a").action, "blocked")
        self.assertEqual(plan.decision_for("task-a").reason, "duplicate_claim")

    def test_historical_attempts_cannot_bypass_retry_budget(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(max_workers=1, retry_budget=2),
            now=200,
            active_attempts=[
                self.attempt("task-a", attempt=3, lease_id="historical", status="failed", last_heartbeat_at=150),
            ],
        )
        self.assertEqual(plan.decision_for("task-a").action, "blocked")
        self.assertEqual(plan.decision_for("task-a").reason, "retry_budget_exhausted")

    def test_mixed_observations_and_future_terminal_timestamps_block(self) -> None:
        with self.assertRaisesRegex(ValueError, "timestamps are inconsistent"):
            plan_worker_admission(
                [self.candidate("future")],
                policy=WorkerPoolPolicy(max_workers=1),
                now=200,
                active_attempts=[self.attempt("future", status="completed", last_heartbeat_at=300)],
            )
        plan = plan_worker_admission(
            [self.candidate("mixed")],
            policy=WorkerPoolPolicy(max_workers=1),
            now=200,
            active_attempts=[
                self.attempt("mixed", status="failed", lease_id="lease-failed", last_heartbeat_at=150),
                self.attempt("mixed", status="completed", lease_id="lease-completed", attempt=2, last_heartbeat_at=150),
            ],
        )
        self.assertEqual(plan.decision_for("mixed").action, "blocked")
        self.assertEqual(plan.decision_for("mixed").reason, "mixed_attempt_observations")

    def test_ready_frontier_plan_is_admitted_without_mutation(self) -> None:
        contracts = [
            {
                "task_id": "first",
                "episode_id": "first",
                "status": "planned",
                "priority": "high",
                "dependencies": [],
                "read_paths": [],
                "exclusive_write_paths": ["src/first.py"],
                "generated_namespaces": [],
                "resource_claims": [],
                "integration_class": "parallel_frontier",
            },
            {
                "task_id": "second",
                "episode_id": "second",
                "status": "planned",
                "priority": "normal",
                "dependencies": [],
                "read_paths": [],
                "exclusive_write_paths": ["src/second.py"],
                "generated_namespaces": [],
                "resource_claims": [],
                "integration_class": "parallel_frontier",
            },
        ]
        frontier = select_ready_frontier(contracts, policy=SchedulerPolicy(max_parallel=2))
        plan = plan_worker_admission(
            frontier,
            contracts=contracts,
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        self.assertEqual(plan.admitted_task_ids, ("first",))
        self.assertEqual(plan.decision_for("second").reason, "worker_capacity")
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.dispatch_performed)

    def test_scheduler_frontier_admission_ignores_contract_iteration_order(self) -> None:
        contracts = [
            {
                "task_id": task_id,
                "episode_id": task_id,
                "status": "planned",
                "priority": "normal",
                "dependencies": [],
                "read_paths": [],
                "exclusive_write_paths": [f"src/{task_id}.py"],
                "generated_namespaces": [],
                "resource_claims": [],
                "integration_class": "parallel_frontier",
            }
            for task_id in ("first", "second")
        ]
        frontier = select_ready_frontier(
            contracts, policy=SchedulerPolicy(max_parallel=2)
        )
        policy = WorkerPoolPolicy(max_workers=1)
        first = plan_worker_admission(
            frontier,
            contracts=contracts,
            policy=policy,
            now=100,
        )
        reversed_input = plan_worker_admission(
            frontier,
            contracts=list(reversed(contracts)),
            policy=policy,
            now=100,
        )

        self.assertEqual(first.plan_sha256, reversed_input.plan_sha256)
        self.assertEqual(first.decisions, reversed_input.decisions)
        self.assertEqual(first.admitted_task_ids, ("first",))

    def test_scheduler_frontier_lease_is_bound_to_contract_digest(self) -> None:
        contract = {
            "task_id": "bound",
            "episode_id": "bound",
            "status": "planned",
            "priority": "normal",
            "dependencies": [],
            "read_paths": [],
            "exclusive_write_paths": ["src/original.py"],
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": "parallel_frontier",
        }
        frontier = select_ready_frontier(
            [contract], policy=SchedulerPolicy(max_parallel=1)
        )
        original = plan_worker_admission(
            frontier,
            contracts=[contract],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        original_lease = original.decision_for("bound").lease_id
        self.assertIsNotNone(original_lease)
        self.assertEqual(len(original_lease or ""), 64)
        changed_contract = {
            **contract,
            "exclusive_write_paths": ["src/changed.py"],
        }
        with self.assertRaisesRegex(ValueError, "scheduler contract digest mismatch"):
            plan_worker_admission(
                frontier,
                contracts=[changed_contract],
                policy=WorkerPoolPolicy(max_workers=1),
                now=100,
            )
        with self.assertRaisesRegex(ValueError, "scheduler contract set mismatch"):
            plan_worker_admission(
                frontier,
                contracts=[],
                policy=WorkerPoolPolicy(max_workers=1),
                now=100,
            )

        changed_frontier = select_ready_frontier(
            [changed_contract], policy=SchedulerPolicy(max_parallel=1)
        )
        changed = plan_worker_admission(
            changed_frontier,
            contracts=[changed_contract],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        self.assertNotEqual(original.frontier_sha256, changed.frontier_sha256)
        self.assertNotEqual(
            original_lease,
            changed.decision_for("bound").lease_id,
        )

    def test_lease_identity_binds_issuance_and_validity_window(self) -> None:
        candidate = [self.candidate("time-bound")]
        policy = WorkerPoolPolicy(
            max_workers=1,
            lease_ttl_seconds=300,
            heartbeat_timeout_seconds=120,
        )
        first = plan_worker_admission(candidate, policy=policy, now=100)
        replay = plan_worker_admission(candidate, policy=policy, now=100)
        later = plan_worker_admission(candidate, policy=policy, now=101)

        first_decision = first.decision_for("time-bound")
        replay_decision = replay.decision_for("time-bound")
        later_decision = later.decision_for("time-bound")
        self.assertEqual(first_decision.lease_id, replay_decision.lease_id)
        self.assertNotEqual(first_decision.lease_id, later_decision.lease_id)
        self.assertEqual(first_decision.lease_expires_at, 400)
        self.assertEqual(first_decision.heartbeat_deadline, 220)
        self.assertEqual(later_decision.lease_expires_at, 401)
        self.assertEqual(later_decision.heartbeat_deadline, 221)
        self.assertNotEqual(first.plan_sha256, later.plan_sha256)

    def test_priority_and_starvation_are_replay_stable(self) -> None:
        candidates = [
            self.candidate("normal", priority=2, queue_position=2),
            self.candidate("urgent", priority=4, queue_position=3),
            self.candidate("starving", priority=1, wait_cycles=3, queue_position=1),
        ]
        policy = WorkerPoolPolicy(max_workers=2, starvation_threshold=3)
        first = plan_worker_admission(candidates, policy=policy, now=1_000)
        second = plan_worker_admission(list(reversed(candidates)), policy=policy, now=1_000)
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        self.assertEqual(first.admitted_task_ids, ("starving", "urgent"))
        self.assertTrue(first.decision_for("starving").starvation_risk)
        self.assertFalse(first.decision_for("urgent").starvation_risk)
        self.assertEqual(first.decision_for("normal").action, "queued")
        self.assertEqual(first.decision_for("normal").reason, "worker_capacity")

    def test_resource_capacity_names_must_be_canonical(self) -> None:
        with self.assertRaisesRegex(ValueError, "canonical"):
            WorkerPoolPolicy(max_workers=1, resource_capacities=(("gpu ", 1),))
        policy = WorkerPoolPolicy(max_workers=1, resource_capacities=(("gpu", 1),))
        self.assertEqual(policy.capacity_for("gpu"), 1)

    def test_resource_capacity_and_active_leases_prevent_over_admission(self) -> None:
        plan = plan_worker_admission(
            [
                self.candidate("already", resources=["gpu"]),
                self.candidate("second", resources=["gpu"], priority=3),
                self.candidate("cpu", resources=["cpu"], priority=1),
            ],
            policy=WorkerPoolPolicy(
                max_workers=3,
                resource_capacities=(("gpu", 1), ("cpu", 1)),
            ),
            now=300,
            active_attempts=[self.attempt("already", resources=["gpu"])],
        )
        self.assertEqual(plan.decision_for("already").action, "already_running")
        self.assertEqual(plan.decision_for("second").reason, "resource_capacity")
        self.assertEqual(plan.decision_for("cpu").action, "admit")
        self.assertEqual(plan.worker_slots_used, 2)
        self.assertEqual(plan.resource_slots_used, (("cpu", 1), ("gpu", 1)))

    def test_active_attempt_resources_must_match_frontier_claims(self) -> None:
        for observed_resources in ([], ["cpu"]):
            with (
                self.subTest(observed_resources=observed_resources),
                self.assertRaisesRegex(ValueError, "do not match frontier claims"),
            ):
                plan_worker_admission(
                    [
                        self.candidate("running", resources=["gpu"]),
                        self.candidate("second", resources=["gpu"]),
                    ],
                    policy=WorkerPoolPolicy(
                        max_workers=2,
                        resource_capacities=(("gpu", 1),),
                    ),
                    now=300,
                    active_attempts=[
                        self.attempt(
                            "running",
                            resources=observed_resources,
                            contract_sha256=self.digest(
                                self.candidate("running", resources=["gpu"])
                            ),
                        )
                    ],
                )

    def test_lease_expiry_and_heartbeat_timeout_emit_recovery_without_replacement(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("expired", resources=["cpu"]), self.candidate("other")],
            policy=WorkerPoolPolicy(max_workers=2, heartbeat_timeout_seconds=50),
            now=500,
            active_attempts=[
                self.attempt("expired", lease_expires_at=400, last_heartbeat_at=350, resources=["cpu"]),
            ],
        )
        self.assertEqual(plan.decision_for("expired").action, "recover")
        self.assertEqual(plan.decision_for("expired").reason, "lease_expired")
        self.assertEqual(plan.recovery_proposals[0].safe_to_retry, True)
        self.assertEqual(plan.decision_for("other").action, "admit")
        self.assertIn("capacity_recovery_pending", plan.decision_for("expired").blockers)
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.dispatch_performed)

        heartbeat = plan_worker_admission(
            [self.candidate("heartbeat")],
            policy=WorkerPoolPolicy(max_workers=1, heartbeat_timeout_seconds=50),
            now=500,
            active_attempts=[
                self.attempt("heartbeat", lease_expires_at=900, last_heartbeat_at=400),
            ],
        )
        self.assertEqual(heartbeat.decision_for("heartbeat").reason, "heartbeat_timeout")

        at_deadline = plan_worker_admission(
            [self.candidate("at-deadline")],
            policy=WorkerPoolPolicy(max_workers=1, heartbeat_timeout_seconds=50),
            now=500,
            active_attempts=[
                self.attempt(
                    "at-deadline", lease_expires_at=900, last_heartbeat_at=450
                ),
            ],
        )
        self.assertEqual(at_deadline.decision_for("at-deadline").action, "recover")
        self.assertEqual(at_deadline.decision_for("at-deadline").reason, "heartbeat_timeout")

    def test_heartbeat_timeout_cannot_exceed_lease_ttl(self) -> None:
        with self.assertRaisesRegex(ValueError, "heartbeat_timeout_seconds cannot exceed lease_ttl_seconds"):
            WorkerPoolPolicy(max_workers=1, lease_ttl_seconds=50, heartbeat_timeout_seconds=51)
        policy = WorkerPoolPolicy(max_workers=1, lease_ttl_seconds=50, heartbeat_timeout_seconds=50)
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=policy,
            now=100,
        )
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "admit")
        self.assertEqual(decision.heartbeat_deadline, 150)
        self.assertEqual(decision.lease_expires_at, 150)

    def test_stale_attempt_outside_frontier_is_reclaimed_without_retry_authority(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("ready")],
            policy=WorkerPoolPolicy(
                max_workers=2,
                heartbeat_timeout_seconds=50,
                retry_budget=2,
            ),
            now=500,
            active_attempts=[
                self.attempt(
                    "not-ready",
                    lease_expires_at=900,
                    last_heartbeat_at=400,
                )
            ],
        )
        proposal = plan.recovery_proposals[0]
        self.assertEqual(proposal.task_id, "not-ready")
        self.assertFalse(proposal.safe_to_retry)
        self.assertIsNone(proposal.retry_after)
        decision = plan.decision_for("not-ready")
        self.assertEqual(decision.action, "recover")
        self.assertIsNone(decision.retry_after)
        self.assertIn("frontier_admission_missing", decision.blockers)
        self.assertNotIn("not-ready", plan.admitted_task_ids)

    def test_stale_recovery_does_not_retry_after_later_budget_exhaustion(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("task-a", retry_count=3)],
            policy=WorkerPoolPolicy(
                max_workers=1,
                heartbeat_timeout_seconds=50,
                retry_budget=2,
            ),
            now=500,
            active_attempts=[
                self.attempt(
                    "task-a",
                    attempt=1,
                    lease_expires_at=400,
                    last_heartbeat_at=350,
                )
            ],
        )
        proposal = plan.recovery_proposals[0]
        self.assertEqual(proposal.task_id, "task-a")
        self.assertFalse(proposal.safe_to_retry)
        self.assertIsNone(proposal.retry_after)
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "recover")
        self.assertEqual(decision.reason, "lease_expired")
        self.assertEqual(decision.attempt, 4)
        self.assertIsNone(decision.retry_after)
        self.assertNotIn("task-a", plan.admitted_task_ids)

    def test_stale_recovery_uses_later_failed_attempt_for_retry_safety(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("task-a")],
            policy=WorkerPoolPolicy(
                max_workers=1,
                heartbeat_timeout_seconds=50,
                retry_budget=2,
            ),
            now=500,
            active_attempts=[
                self.attempt(
                    "task-a",
                    attempt=1,
                    lease_id="lease-stale",
                    acquired_at=100,
                    lease_expires_at=400,
                    last_heartbeat_at=350,
                ),
                self.attempt(
                    "task-a",
                    worker_id="worker-2",
                    attempt=3,
                    lease_id="lease-exhausted",
                    acquired_at=410,
                    lease_expires_at=500,
                    last_heartbeat_at=420,
                    status="failed",
                ),
            ],
        )
        proposal = plan.recovery_proposals[0]
        self.assertEqual(proposal.task_id, "task-a")
        self.assertFalse(proposal.safe_to_retry)
        self.assertIsNone(proposal.retry_after)
        decision = plan.decision_for("task-a")
        self.assertGreaterEqual(decision.attempt, 4)
        self.assertNotIn("task-a", plan.admitted_task_ids)

    def test_retry_backoff_and_retry_budget_are_explicit(self) -> None:
        plan = plan_worker_admission(
            [
                self.candidate("backoff", retry_count=1, retry_after=1_030),
                self.candidate("exhausted", retry_count=3),
                self.candidate("missing-anchor", retry_count=1),
                self.candidate("ready", retry_count=1, retry_after=900),
            ],
            policy=WorkerPoolPolicy(max_workers=3, retry_budget=2, backoff_base_seconds=30),
            now=1_000,
        )
        self.assertEqual(plan.decision_for("backoff").reason, "retry_backoff")
        self.assertEqual(plan.decision_for("backoff").retry_after, 1_030)
        self.assertEqual(plan.decision_for("exhausted").reason, "retry_budget_exhausted")
        self.assertEqual(plan.decision_for("missing-anchor").action, "blocked")
        self.assertEqual(plan.decision_for("missing-anchor").reason, "retry_anchor_missing")
        self.assertEqual(plan.decision_for("ready").action, "admit")

        replay = plan_worker_admission(
            [self.candidate("backoff", retry_count=1, retry_after=1_030)],
            policy=WorkerPoolPolicy(max_workers=1, retry_budget=2, backoff_base_seconds=30),
            now=1_030,
        )
        self.assertEqual(replay.decision_for("backoff").action, "admit")

    def test_retry_backoff_uses_observed_failure_timestamp_as_fixed_anchor(self) -> None:
        candidate = self.candidate("failed-once")
        failed_attempt = self.attempt(
            "failed-once",
            status="failed",
            last_heartbeat_at=1_000,
            lease_expires_at=1_100,
        )
        policy = WorkerPoolPolicy(
            max_workers=1,
            retry_budget=2,
            backoff_base_seconds=30,
        )
        waiting = plan_worker_admission(
            [candidate],
            policy=policy,
            now=1_020,
            active_attempts=[failed_attempt],
        )
        self.assertEqual(waiting.decision_for("failed-once").reason, "retry_backoff")
        self.assertEqual(waiting.decision_for("failed-once").retry_after, 1_030)
        ready = plan_worker_admission(
            [candidate],
            policy=policy,
            now=1_030,
            active_attempts=[failed_attempt],
        )
        self.assertEqual(ready.decision_for("failed-once").action, "admit")

    def test_duplicate_claims_fail_closed(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("claimed")],
            policy=WorkerPoolPolicy(max_workers=2),
            now=300,
            active_attempts=[
                self.attempt("claimed", lease_id="lease-a"),
                self.attempt("claimed", lease_id="lease-b", worker_id="worker-2"),
            ],
        )
        self.assertEqual(plan.decision_for("claimed").action, "blocked")
        self.assertEqual(plan.decision_for("claimed").reason, "duplicate_claim")
        self.assertIn("lease:lease-a", plan.decision_for("claimed").blockers)
        self.assertIn("lease:lease-b", plan.decision_for("claimed").blockers)

        duplicate_lease = plan_worker_admission(
            [self.candidate("new")],
            policy=WorkerPoolPolicy(max_workers=2),
            now=300,
            active_attempts=[
                self.attempt("other", lease_id="same"),
                self.attempt("new", lease_id="same", worker_id="worker-2"),
            ],
        )
        self.assertEqual(duplicate_lease.decision_for("new").reason, "duplicate_claim")

    def test_legacy_contract_requires_migration_before_worker_admission(self) -> None:
        with self.assertRaisesRegex(ValueError, "explicit schema 0.2 claims"):
            AdmissionCandidate.from_contract({"task_id": "legacy"})

    def test_fifo_breaks_priority_ties_deterministically(self) -> None:
        plan = plan_worker_admission(
            [
                self.candidate("later", priority=2, queue_position=2),
                self.candidate("first", priority=2, queue_position=1),
            ],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        self.assertEqual(plan.admitted_task_ids, ("first",))
        self.assertEqual(plan.decision_for("later").reason, "worker_capacity")

    def test_malformed_resource_claims_fail_closed(self) -> None:
        valid = self.candidate("gpu-task", resources=["gpu"])
        cases = (
            ({**valid, "resources": [""]}, "resource claim name is required"),
            ({**valid, "resources": [" "]}, "resource claim name is required"),
            ({**valid, "resources": [{"name": ""}]}, "resource claim name is required"),
            ({**valid, "resources": [{"name": "   "}]}, "resource claim name is required"),
            ({**valid, "resources": [{}]}, "resource claim name is required"),
            ({**valid, "resources": [123]}, "resource claim is unsupported"),
            ({**valid, "resources": [None]}, "resource claim is unsupported"),
            ({**valid, "resources": [{"name": "gpu"}, ""]}, "resource claim name is required"),
        )
        for payload, message in cases:
            with self.subTest(payload=payload["resources"]):
                with self.assertRaisesRegex(ValueError, message):
                    AdmissionCandidate.from_mapping(payload)

        mixed = AdmissionCandidate.from_mapping(
            {**valid, "resources": [{"name": "gpu"}, "cpu"]}
        )
        self.assertEqual(mixed.resources, ("cpu", "gpu"))
        self.assertEqual(
            mixed.resource_claims,
            (("cpu", "exclusive"), ("gpu", "exclusive")),
        )
        with self.assertRaisesRegex(ValueError, "mode is unsupported"):
            AdmissionCandidate.from_mapping(
                {**valid, "resources": [{"name": "gpu", "mode": "unique"}]}
            )
        with self.assertRaisesRegex(ValueError, "mode is conflicting"):
            AdmissionCandidate.from_mapping(
                {
                    **valid,
                    "resources": [
                        {"name": "gpu", "mode": "exclusive"},
                        {"name": "gpu", "mode": "shared"},
                    ],
                }
            )
        with self.assertRaisesRegex(ValueError, "resource claim is duplicated"):
            AdmissionCandidate.from_mapping(
                {
                    **valid,
                    "resource_claims": [
                        {"name": "gpu", "mode": "shared"},
                        {"name": "gpu", "mode": "shared"},
                    ],
                }
            )

    def test_candidate_digest_is_bound_to_admission_claims(self) -> None:
        candidate = self.candidate("bound", resources=["cpu"])
        baseline = AdmissionCandidate.from_mapping(candidate)
        self.assertNotIn("contract_sha256", baseline.admission_claims_payload())
        for mutable_field in ("wait_cycles", "queue_position", "retry_count", "retry_after"):
            self.assertNotIn(mutable_field, baseline.admission_claims_payload())
            self.assertIn(mutable_field, baseline.canonical_payload())
        self.assertEqual(baseline.contract_sha256, baseline.admission_claims_sha256)
        same = AdmissionCandidate.from_mapping(
            {**candidate, "contract_sha256": baseline.contract_sha256}
        )
        self.assertEqual(same.contract_sha256, baseline.contract_sha256)
        self.assertEqual(same.canonical_payload()["contract_sha256"], baseline.contract_sha256)

        with self.assertRaisesRegex(ValueError, "not bound to admission claims"):
            AdmissionCandidate.from_mapping(
                {
                    **candidate,
                    "resources": ["gpu"],
                    "contract_sha256": baseline.contract_sha256,
                }
            )
        forged = "a" * 64
        with self.assertRaisesRegex(ValueError, "not bound to admission claims"):
            AdmissionCandidate(
                task_id="bound",
                priority=2,
                critical_path=0,
                wait_cycles=0,
                budget_cost=1,
                resources=("cpu",),
                contract_sha256=forged,
            )
        direct = AdmissionCandidate(
            task_id="bound",
            priority=2,
            critical_path=0,
            wait_cycles=0,
            budget_cost=1,
            resources=("cpu",),
        )
        self.assertEqual(direct.contract_sha256, direct.admission_claims_sha256)

    def test_from_contract_keeps_distinct_full_contract_digest(self) -> None:
        contract = {
            "task_id": "bound",
            "episode_id": "bound",
            "status": "planned",
            "priority": "normal",
            "dependencies": [],
            "read_paths": [],
            "exclusive_write_paths": ["src/original.py"],
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": "parallel_frontier",
        }
        candidate = AdmissionCandidate.from_contract(contract)
        self.assertEqual(candidate.contract_sha256, candidate.admission_claims_sha256)
        self.assertTrue(candidate.normalized_contract_sha256)
        self.assertNotEqual(
            candidate.normalized_contract_sha256, candidate.contract_sha256
        )
        with self.assertRaisesRegex(ValueError, "requires verified scheduler contracts"):
            AdmissionCandidate.from_mapping(candidate.canonical_payload())
        changed = AdmissionCandidate.from_contract(
            {**contract, "exclusive_write_paths": ["src/changed.py"]}
        )
        self.assertEqual(changed.contract_sha256, candidate.contract_sha256)
        self.assertNotEqual(
            changed.normalized_contract_sha256, candidate.normalized_contract_sha256
        )

    def test_mutable_queue_metadata_does_not_invalidate_active_lease(self) -> None:
        baseline = self.candidate("task-a", resources=["cpu"])
        later = self.candidate(
            "task-a",
            resources=["cpu"],
            wait_cycles=5,
            queue_position=3,
            retry_count=1,
            retry_after=900,
        )
        self.assertEqual(self.digest(baseline), self.digest(later))
        restored = AdmissionCandidate.from_mapping(
            AdmissionCandidate.from_mapping(later).canonical_payload()
        )
        self.assertEqual(restored.wait_cycles, 5)
        self.assertEqual(restored.queue_position, 3)
        self.assertEqual(restored.retry_count, 1)
        self.assertEqual(restored.retry_after, 900)

        plan = plan_worker_admission(
            [later],
            policy=WorkerPoolPolicy(max_workers=1),
            now=300,
            active_attempts=[
                self.attempt(
                    "task-a",
                    resources=["cpu"],
                    contract_sha256=self.digest(baseline),
                )
            ],
        )
        self.assertEqual(plan.decision_for("task-a").action, "already_running")
        self.assertNotEqual(plan.decision_for("task-a").reason, "contract_identity_mismatch")

        changed_resources = plan_worker_admission(
            [self.candidate("task-a", resources=["gpu"])],
            policy=WorkerPoolPolicy(max_workers=1),
            now=300,
            active_attempts=[
                self.attempt(
                    "task-a",
                    resources=["cpu"],
                    contract_sha256=self.digest(baseline),
                )
            ],
        )
        self.assertEqual(changed_resources.decision_for("task-a").action, "blocked")
        self.assertEqual(
            changed_resources.decision_for("task-a").reason, "contract_identity_mismatch"
        )

    def test_raw_frontier_rejects_unverified_normalized_contract_digest(self) -> None:
        candidate = {
            **self.candidate("task-a"),
            "normalized_contract_sha256": "e" * 64,
        }
        with self.assertRaisesRegex(ValueError, "requires verified scheduler contracts"):
            plan_worker_admission(
                [candidate], policy=WorkerPoolPolicy(max_workers=1), now=100
            )

    def test_mapping_candidates_keep_admission_digest_as_dispatch_identity(self) -> None:
        candidate = self.candidate("task-a")
        plan = plan_worker_admission(
            [candidate],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        self.assertEqual(plan.contract_sha256_for("task-a"), self.digest(candidate))
        self.assertFalse(
            AdmissionCandidate.from_mapping(candidate).normalized_contract_sha256
        )

    def test_dispatch_identity_binds_normalized_contract_not_admission_digest(self) -> None:
        contract = {
            "task_id": "bound",
            "episode_id": "bound",
            "status": "planned",
            "priority": "normal",
            "dependencies": [],
            "read_paths": [],
            "exclusive_write_paths": ["src/original.py"],
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": "parallel_frontier",
        }
        original = AdmissionCandidate.from_contract(contract)
        changed = AdmissionCandidate.from_contract(
            {**contract, "exclusive_write_paths": ["src/changed.py"]}
        )
        self.assertEqual(original.contract_sha256, changed.contract_sha256)
        self.assertNotEqual(
            original.normalized_contract_sha256, changed.normalized_contract_sha256
        )

        policy = WorkerPoolPolicy(max_workers=1)
        original_frontier = select_ready_frontier(
            [contract], policy=SchedulerPolicy(max_parallel=1)
        )
        changed_contract = {**contract, "exclusive_write_paths": ["src/changed.py"]}
        changed_frontier = select_ready_frontier(
            [changed_contract], policy=SchedulerPolicy(max_parallel=1)
        )
        original_plan = plan_worker_admission(
            original_frontier,
            contracts=[contract],
            policy=policy,
            now=100,
        )
        changed_plan = plan_worker_admission(
            changed_frontier,
            contracts=[changed_contract],
            policy=policy,
            now=100,
        )
        self.assertEqual(
            original_plan.contract_sha256_for("bound"),
            original.normalized_contract_sha256,
        )
        self.assertEqual(
            changed_plan.contract_sha256_for("bound"),
            changed.normalized_contract_sha256,
        )
        self.assertNotEqual(
            original_plan.decision_for("bound").lease_id,
            changed_plan.decision_for("bound").lease_id,
        )

        mismatched = plan_worker_admission(
            original_frontier,
            contracts=[contract],
            policy=policy,
            now=300,
            active_attempts=[
                self.attempt("bound", contract_sha256=original.contract_sha256)
            ],
        )
        self.assertEqual(mismatched.decision_for("bound").action, "blocked")
        self.assertEqual(
            mismatched.decision_for("bound").reason, "contract_identity_mismatch"
        )

        matched = plan_worker_admission(
            original_frontier,
            contracts=[contract],
            policy=policy,
            now=300,
            active_attempts=[
                self.attempt(
                    "bound",
                    contract_sha256=original.normalized_contract_sha256,
                )
            ],
        )
        self.assertEqual(matched.decision_for("bound").action, "already_running")

    def test_preconstructed_worker_attempts_enforce_invariants(self) -> None:
        valid = self.attempt("direct")
        attempt = WorkerAttempt(**valid)
        self.assertEqual(attempt.resources, ())

        for overrides, message in (
            ({"status": "unknown"}, "status is unsupported"),
            ({"attempt": 0}, "attempt for direct must be a positive integer"),
            ({"task_id": ""}, "require task_id"),
            ({"acquired_at": 500}, "timestamps are inconsistent"),
            ({"last_heartbeat_at": 450, "lease_expires_at": 400}, "timestamps are inconsistent"),
            ({"contract_sha256": "not-a-digest"}, "contract_sha256 is invalid"),
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(ValueError, message):
                    WorkerAttempt(**{**valid, **overrides})

    def test_worker_attempt_resources_fail_closed(self) -> None:
        valid = self.attempt("active")
        cases = (
            ([123], "entries must be strings"),
            ([""], "entries must be non-empty strings"),
            (["   "], "entries must be non-empty strings"),
            (["gpu", "gpu"], "entries must be unique"),
            ([" gpu ", "gpu"], "entries must be unique"),
        )
        for resources, message in cases:
            with self.subTest(resources=resources):
                with self.assertRaisesRegex(ValueError, message):
                    WorkerAttempt.from_mapping({**valid, "resources": resources})
                with self.assertRaisesRegex(ValueError, message):
                    WorkerAttempt(**{**valid, "resources": resources})

    def test_invalid_observations_and_policy_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "max_workers"):
            WorkerPoolPolicy(max_workers=0)
        with self.assertRaisesRegex(ValueError, "lease_expires_at"):
            plan_worker_admission(
                [self.candidate("bad")],
                policy=WorkerPoolPolicy(max_workers=1),
                now=100,
                active_attempts=[
                    {**self.attempt("bad"), "lease_expires_at": 0},
                ],
            )
        with self.assertRaisesRegex(ValueError, "timestamps are inconsistent"):
            plan_worker_admission(
                [self.candidate("bad-time")],
                policy=WorkerPoolPolicy(max_workers=1),
                now=100,
                active_attempts=[
                    {**self.attempt("bad-time"), "last_heartbeat_at": 500, "lease_expires_at": 400},
                ],
            )
        with self.assertRaisesRegex(ValueError, "timestamps are inconsistent"):
            WorkerAttempt.from_mapping(
                {**self.attempt("mapped-late"), "last_heartbeat_at": 450, "lease_expires_at": 400}
            )
        with self.assertRaisesRegex(ValueError, "duplicate task_id"):
            plan_worker_admission(
                [self.candidate("same"), self.candidate("same")],
                policy=WorkerPoolPolicy(max_workers=1),
                now=100,
            )

    def test_observed_capacity_overage_blocks_new_admission(self) -> None:
        plan = plan_worker_admission(
            [self.candidate("new", resources=["gpu"])],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 1),)),
            now=300,
            active_attempts=[
                self.attempt("old-a", lease_id="lease-a", resources=["gpu"]),
                self.attempt("old-b", lease_id="lease-b", worker_id="worker-2", resources=["gpu"]),
            ],
        )
        self.assertEqual(plan.decision_for("new").action, "blocked")
        self.assertEqual(plan.decision_for("new").reason, "observed_capacity_exceeded")

    def test_exclusive_claims_do_not_share_capacity_greater_than_one(self) -> None:
        first = {
            **self.candidate("first", priority=3),
            "resources": [{"name": "gpu", "mode": "exclusive"}],
        }
        second = {
            **self.candidate("second", priority=2),
            "resources": [{"name": "gpu", "mode": "exclusive"}],
        }
        plan = plan_worker_admission(
            [first, second],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 2),)),
            now=100,
        )
        self.assertEqual(plan.admitted_task_ids, ("first",))
        self.assertEqual(plan.decision_for("second").action, "queued")
        self.assertEqual(plan.decision_for("second").reason, "resource_exclusive")
        self.assertIn("resource:gpu:exclusive", plan.decision_for("second").blockers)

    def test_string_resources_default_to_exclusive(self) -> None:
        plan = plan_worker_admission(
            [
                self.candidate("first", resources=["gpu"], priority=3),
                self.candidate("second", resources=["gpu"], priority=2),
            ],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 2),)),
            now=100,
        )
        self.assertEqual(plan.admitted_task_ids, ("first",))
        self.assertEqual(plan.decision_for("second").reason, "resource_exclusive")

    def test_canonical_shared_claim_round_trips_from_mapping(self) -> None:
        candidate = AdmissionCandidate.from_mapping(
            {
                "task_id": "shared-gpu",
                "resource_claims": [{"name": "gpu", "mode": "shared"}],
            }
        )
        self.assertEqual(candidate.resource_claims, (("gpu", "shared"),))
        self.assertEqual(candidate.resources, ("gpu",))
        restored = AdmissionCandidate.from_mapping(candidate.canonical_payload())
        self.assertEqual(restored.resource_claims, (("gpu", "shared"),))
        self.assertEqual(restored.resources, ("gpu",))
        self.assertEqual(restored, candidate)

        with self.assertRaisesRegex(ValueError, "do not match resource claims"):
            AdmissionCandidate.from_mapping(
                {
                    "task_id": "shared-gpu",
                    "resource_claims": [{"name": "gpu", "mode": "shared"}],
                    "resources": ["cpu"],
                }
            )

    def test_shared_claims_can_share_capacity_greater_than_one(self) -> None:
        first = {
            **self.candidate("first", priority=3),
            "resources": [{"name": "gpu", "mode": "shared"}],
        }
        second = {
            **self.candidate("second", priority=2),
            "resources": [{"name": "gpu", "mode": "shared"}],
        }
        plan = plan_worker_admission(
            [first, second],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 2),)),
            now=100,
        )
        self.assertEqual(plan.admitted_task_ids, ("first", "second"))

    def test_running_shared_attempt_consumes_one_capacity_slot(self) -> None:
        running = {
            **self.candidate("running"),
            "resources": [{"name": "gpu", "mode": "shared"}],
        }
        second = {
            **self.candidate("second", priority=3),
            "resources": [{"name": "gpu", "mode": "shared"}],
        }
        third = {
            **self.candidate("third", priority=1),
            "resources": [{"name": "gpu", "mode": "shared"}],
        }
        plan = plan_worker_admission(
            [running, second, third],
            policy=WorkerPoolPolicy(max_workers=3, resource_capacities=(("gpu", 2),)),
            now=300,
            active_attempts=[
                self.attempt(
                    "running",
                    resources=["gpu"],
                    contract_sha256=self.digest(running),
                )
            ],
        )
        self.assertEqual(plan.decision_for("running").action, "already_running")
        self.assertEqual(plan.admitted_task_ids, ("second",))
        self.assertEqual(plan.decision_for("third").reason, "resource_capacity")
        self.assertIn("resource:gpu:2/2", plan.decision_for("third").blockers)
        self.assertEqual(plan.resource_slots_used, (("gpu", 2),))

    def test_exclusive_and_shared_claims_cannot_coexist(self) -> None:
        exclusive = {
            **self.candidate("exclusive", priority=3),
            "resources": [{"name": "gpu", "mode": "exclusive"}],
        }
        shared = {
            **self.candidate("shared", priority=2),
            "resources": [{"name": "gpu", "mode": "shared"}],
        }
        exclusive_first = plan_worker_admission(
            [exclusive, shared],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 2),)),
            now=100,
        )
        self.assertEqual(exclusive_first.admitted_task_ids, ("exclusive",))
        self.assertEqual(exclusive_first.decision_for("shared").reason, "resource_exclusive")

        shared_first = plan_worker_admission(
            [
                {**shared, "priority": 3},
                {**exclusive, "priority": 2},
            ],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 2),)),
            now=100,
        )
        self.assertEqual(shared_first.admitted_task_ids, ("shared",))
        self.assertEqual(shared_first.decision_for("exclusive").reason, "resource_exclusive")

    def test_running_exclusive_attempt_blocks_another_exclusive_claim(self) -> None:
        running = {
            **self.candidate("running"),
            "resources": [{"name": "gpu", "mode": "exclusive"}],
        }
        incoming = {
            **self.candidate("incoming", priority=3),
            "resources": [{"name": "gpu", "mode": "exclusive"}],
        }
        plan = plan_worker_admission(
            [running, incoming],
            policy=WorkerPoolPolicy(max_workers=2, resource_capacities=(("gpu", 2),)),
            now=300,
            active_attempts=[
                self.attempt(
                    "running",
                    resources=["gpu"],
                    contract_sha256=self.digest(running),
                )
            ],
        )
        self.assertEqual(plan.decision_for("running").action, "already_running")
        self.assertEqual(plan.decision_for("incoming").action, "queued")
        self.assertEqual(plan.decision_for("incoming").reason, "resource_exclusive")

    def test_candidate_digest_is_bound_to_claim_mode(self) -> None:
        exclusive = AdmissionCandidate.from_mapping(
            {
                **self.candidate("gpu-task"),
                "resources": [{"name": "gpu", "mode": "exclusive"}],
            }
        )
        shared = AdmissionCandidate.from_mapping(
            {
                **self.candidate("gpu-task"),
                "resources": [{"name": "gpu", "mode": "shared"}],
            }
        )
        self.assertNotEqual(exclusive.contract_sha256, shared.contract_sha256)

    def _direct_candidate(
        self,
        task_id: str,
        *,
        resources: tuple[str, ...] = (),
        resource_claims: tuple[tuple[str, str], ...] = (),
    ) -> AdmissionCandidate:
        return AdmissionCandidate(
            task_id=task_id,
            priority=2,
            critical_path=0,
            wait_cycles=0,
            budget_cost=1,
            resources=resources,
            resource_claims=resource_claims,
        )

    def test_direct_construction_rejects_invalid_identity_and_numeric_state(self) -> None:
        baseline = {
            "task_id": "task",
            "priority": 2,
            "critical_path": 0,
            "wait_cycles": 0,
            "budget_cost": 1,
        }
        invalid_values = (
            ("task_id", "", "task_id is required"),
            ("task_id", "   ", "task_id is required"),
            ("priority", -1, "priority"),
            ("priority", True, "priority"),
            ("critical_path", -1, "critical_path"),
            ("critical_path", True, "critical_path"),
            ("wait_cycles", -1, "wait_cycles"),
            ("budget_cost", 0, "budget_cost"),
            ("budget_cost", -1, "budget_cost"),
            ("queue_position", -1, "queue_position"),
            ("retry_count", -1, "retry_count"),
            ("retry_after", -1, "retry_after"),
            ("retry_after", True, "retry_after"),
        )
        for field, value, message in invalid_values:
            with self.subTest(field=field, value=value):
                with self.assertRaisesRegex(ValueError, message):
                    AdmissionCandidate(**{**baseline, field: value})

        canonical = AdmissionCandidate(**{**baseline, "task_id": "  task  "})
        self.assertEqual(canonical.task_id, "task")

    def test_direct_construction_rejects_empty_names_and_unsupported_modes(self) -> None:
        with self.assertRaisesRegex(ValueError, "resource claim name is required"):
            self._direct_candidate("gpu-task", resource_claims=(("", "exclusive"),))
        with self.assertRaisesRegex(ValueError, "resource claim name is required"):
            self._direct_candidate("gpu-task", resource_claims=(("   ", "shared"),))
        with self.assertRaisesRegex(ValueError, "resource claim name is required"):
            self._direct_candidate("gpu-task", resources=("",))
        with self.assertRaisesRegex(ValueError, "mode is unsupported"):
            self._direct_candidate("gpu-task", resource_claims=(("gpu", "invalid"),))
        with self.assertRaisesRegex(ValueError, "mode is unsupported"):
            self._direct_candidate("gpu-task", resource_claims=(("gpu", ""),))
        with self.assertRaisesRegex(ValueError, "resource claim is duplicated"):
            self._direct_candidate(
                "gpu-task",
                resource_claims=(
                    ("gpu", "shared"),
                    ("gpu", "shared"),
                ),
            )

        first = self._direct_candidate(
            "first", resource_claims=(("gpu", "exclusive"),)
        )
        second = self._direct_candidate(
            "second", resource_claims=(("gpu", "shared"),)
        )
        self.assertEqual(first.resource_claims, (("gpu", "exclusive"),))
        self.assertEqual(second.resource_claims, (("gpu", "shared"),))


if __name__ == "__main__":
    unittest.main()
