from __future__ import annotations

import unittest

from speculoos.cli import build_parser
from speculoos.ritournelle_supervisor import (
    SupervisorPolicy,
    SupervisorState,
    TaskLane,
    collect_supervisor_run,
    run_supervisor,
)


class RitournelleSupervisorTests(unittest.TestCase):
    @staticmethod
    def terminal_result(
        lane: TaskLane, status: str, *, attempt: int = 1
    ) -> dict[str, object]:
        return {
            "status": status,
            "attempt": attempt,
            "lease_id": f"lease:{lane.identity}:{attempt}",
        }

    def exact_results(
        self,
        state: SupervisorState,
        statuses: dict[str, str] | None = None,
    ) -> dict[str, dict[str, object]]:
        statuses = statuses or {}
        return {
            task_id: {
                "status": statuses.get(task_id, "completed"),
                "attempt": state.attempt_map[task_id],
                "lease_id": lease_id,
            }
            for task_id, lease_id in state.lease_map.items()
        }

    def run_until_stable(
        self,
        lanes: list[TaskLane],
        *,
        policy: SupervisorPolicy | None = None,
        fail: set[str] | frozenset[str] = frozenset(),
        max_cycles: int = 8,
        **kwargs: object,
    ):
        policy = policy or SupervisorPolicy()
        report = run_supervisor(lanes, policy=policy, **kwargs)
        for _ in range(max_cycles):
            if report.stop_reason != "pending" or not report.state.lease_map:
                return report
            statuses = {
                task_id: "failed" if task_id in fail else "completed"
                for task_id in report.state.lease_map
            }
            report = run_supervisor(
                lanes,
                policy=policy,
                state=report.state,
                results=self.exact_results(report.state, statuses),
            )
        return report

    def test_three_independent_lanes_dispatch_concurrently_and_exhaust(self) -> None:
        lanes = [TaskLane("lane-a"), TaskLane("lane-b"), TaskLane("lane-c")]
        report = self.run_until_stable(
            lanes,
            policy=SupervisorPolicy(max_parallel=3),
        )
        self.assertEqual(report.status, "ok")
        self.assertEqual(report.stop_reason, "exhausted")
        self.assertEqual(report.state.completed, {"lane-a", "lane-b", "lane-c"})
        self.assertEqual(report.state.steps, 1)
        self.assertEqual(report.state.lease_renewals, 3)
        self.assertEqual(report.selected_task_ids, ())
        self.assertEqual(report.dispatched_task_ids, ("lane-a", "lane-b", "lane-c"))
        self.assertEqual(report.state.active_leases, ())
        self.assertFalse(report.external_call_performed)
        self.assertFalse(report.mutation_performed)

    def test_dependency_completion_returns_to_queue_selection(self) -> None:
        lanes = [TaskLane("first"), TaskLane("second", dependencies=("first",))]
        report = self.run_until_stable(
            lanes,
            policy=SupervisorPolicy(max_parallel=2),
        )
        self.assertEqual(report.stop_reason, "exhausted")
        self.assertEqual(report.state.steps, 2)
        self.assertEqual(report.state.completed, {"first", "second"})
        self.assertEqual(
            [item for item in report.state.history if item.endswith(":reconciled:completed")],
            [
                f"{lanes[0].identity}:attempt:1:reconciled:completed",
                f"{lanes[1].identity}:attempt:1:reconciled:completed",
            ],
        )

    def test_blocked_dependency_cannot_authorize_dependent_lane(self) -> None:
        dependency = TaskLane("dependency")
        lanes = [dependency, TaskLane("dependent", dependencies=("dependency",))]
        first = run_supervisor(lanes)
        report = run_supervisor(
            lanes,
            state=first.state,
            results=self.exact_results(first.state, {dependency.task_id: "blocked"}),
        )
        self.assertEqual(report.stop_reason, "blocked")
        self.assertEqual(report.state.completed, frozenset())
        self.assertEqual(report.state.blocked, {"dependency"})
        self.assertNotIn("dependent", report.dispatched_task_ids)

    def test_read_write_conflict_is_not_dispatched_in_same_cycle(self) -> None:
        lanes = [
            TaskLane("reader", read_paths=("src/shared.py",)),
            TaskLane("writer", write_paths=("src/shared.py",)),
        ]
        policy = SupervisorPolicy(max_parallel=2, max_steps=1)
        dispatched = run_supervisor(lanes, policy=policy)
        self.assertIn("read_write_conflict:writer", dispatched.skipped_conflicts)
        report = run_supervisor(
            lanes,
            policy=policy,
            state=dispatched.state,
            results=self.exact_results(dispatched.state),
        )
        self.assertEqual(report.state.completed, {"reader"})
        self.assertNotIn("writer", report.dispatched_task_ids)

    def test_hierarchical_read_write_conflict_is_not_dispatched(self) -> None:
        lanes = [
            TaskLane("reader", read_paths=("src/shared",)),
            TaskLane("writer", write_paths=("src/shared/module.py",)),
        ]
        policy = SupervisorPolicy(max_parallel=2, max_steps=1)
        dispatched = run_supervisor(lanes, policy=policy)
        self.assertIn("read_write_conflict:writer", dispatched.skipped_conflicts)
        report = run_supervisor(
            lanes,
            policy=policy,
            state=dispatched.state,
            results=self.exact_results(dispatched.state),
        )
        self.assertEqual(report.state.completed, {"reader"})
        self.assertNotIn("writer", report.dispatched_task_ids)

    def test_write_conflict_is_not_dispatched_in_same_cycle(self) -> None:
        lanes = [TaskLane("first", write_paths=("src/shared.py",)), TaskLane("second", write_paths=("src/shared.py",))]
        policy = SupervisorPolicy(max_parallel=2, max_steps=1)
        dispatched = run_supervisor(lanes, policy=policy)
        self.assertIn("write_conflict:second", dispatched.skipped_conflicts)
        report = run_supervisor(
            lanes,
            policy=policy,
            state=dispatched.state,
            results=self.exact_results(dispatched.state),
        )
        self.assertEqual(report.stop_reason, "max_steps")
        self.assertEqual(report.state.completed, {"first"})
        self.assertNotIn("second", report.dispatched_task_ids)

    def test_resource_limit_and_parallel_limit_are_machine_readable(self) -> None:
        lanes = [TaskLane("a", resource_class="cpu"), TaskLane("b", resource_class="cpu")]
        policy = SupervisorPolicy(max_parallel=2, max_steps=1, resource_limits=(("cpu", 1),))
        report = run_supervisor(lanes, policy=policy)
        self.assertEqual(report.stop_reason, "pending")
        self.assertIn("resource_limit:b:cpu", report.skipped_conflicts)

        parallel_lanes = [TaskLane("a"), TaskLane("b"), TaskLane("c")]
        report = run_supervisor(
            parallel_lanes,
            policy=SupervisorPolicy(max_parallel=2, max_steps=1),
        )
        self.assertIn("parallel_limit:c", report.skipped_conflicts)

    def test_pause_cancel_and_kill_switch_stop_before_selection(self) -> None:
        lanes = [TaskLane("lane")]
        for control, reason, status in (
            ("pause", "paused", "paused"),
            ("cancel", "cancelled", "cancelled"),
            ("kill_switch", "kill_switch", "blocked"),
        ):
            report = run_supervisor(lanes, controls=(control,))
            self.assertEqual(report.stop_reason, reason)
            self.assertEqual(report.status, status)
            self.assertEqual(report.state.steps, 0)
            self.assertTrue(report.next_safe_action)

    def test_external_call_budget_and_attempt_budget_fail_closed(self) -> None:
        external = run_supervisor([TaskLane("external", external_actions=1)])
        self.assertEqual(external.stop_reason, "max_external_calls")
        self.assertEqual(external.state.completed, frozenset())
        self.assertFalse(external.external_call_performed)

        exhausted = run_supervisor(
            [TaskLane("retry")],
            state=SupervisorState(attempts=(("retry", 1),)),
            policy=SupervisorPolicy(max_attempts=1),
        )
        self.assertEqual(exhausted.stop_reason, "max_attempts")

    def test_pending_and_failed_lane_results_stop_with_safe_next_action(self) -> None:
        pending = run_supervisor([TaskLane("pending")])
        self.assertEqual(pending.stop_reason, "pending")
        self.assertIn("inspect", pending.next_safe_action)

        failed_lane = TaskLane("failed")
        failed = self.run_until_stable(
            [failed_lane],
            fail={failed_lane.task_id},
            policy=SupervisorPolicy(max_attempts=2),
        )
        self.assertEqual(failed.stop_reason, "max_attempts")
        self.assertNotIn(failed_lane.task_id, failed.state.blocked)
        self.assertIn("inspect", failed.next_safe_action)

    def test_failed_lane_releases_lease_and_retries_until_max_attempts(self) -> None:
        lane = TaskLane("retry")
        policy = SupervisorPolicy(max_attempts=2)
        first = run_supervisor([lane], policy=policy)
        retried = run_supervisor(
            [lane],
            policy=policy,
            state=first.state,
            results=self.exact_results(first.state, {lane.task_id: "failed"}),
        )
        self.assertEqual(retried.stop_reason, "pending")
        self.assertNotIn(lane.task_id, retried.state.blocked)
        self.assertEqual(retried.state.attempt_map[lane.task_id], 2)
        self.assertIn(lane.task_id, retried.state.lease_map)
        self.assertTrue(retried.state.history[-2].endswith(":reconciled:failed"))

        second_failed_result = self.exact_results(
            retried.state,
            {lane.task_id: "failed"},
        )
        exhausted = run_supervisor(
            [lane],
            policy=policy,
            state=retried.state,
            results=second_failed_result,
        )
        self.assertEqual(exhausted.stop_reason, "max_attempts")
        self.assertNotIn(lane.task_id, exhausted.state.blocked)
        self.assertEqual(exhausted.state.attempt_map[lane.task_id], 2)
        self.assertEqual(exhausted.state.active_leases, ())

        replayed = run_supervisor(
            [lane],
            policy=policy,
            state=exhausted.state,
            results=second_failed_result,
        )
        self.assertEqual(replayed.state, exhausted.state)
        self.assertEqual(replayed.stop_reason, "max_attempts")

        dependent = TaskLane("dependent", dependencies=("retry",))
        still_blocked = run_supervisor(
            [lane, dependent],
            policy=policy,
            state=exhausted.state,
        )
        self.assertNotIn("dependent", still_blocked.dispatched_task_ids)
        self.assertNotIn("retry", still_blocked.state.completed)

    def test_pending_lane_cannot_be_readmitted_from_saved_state(self) -> None:
        first = run_supervisor([TaskLane("pending")])
        resumed = run_supervisor([TaskLane("pending")], state=first.state)
        self.assertEqual(resumed.stop_reason, "pending")
        self.assertIn("inspect active leased lanes", resumed.next_safe_action)
        self.assertNotIn("pending", resumed.selected_task_ids)
        self.assertEqual(resumed.state, first.state)

    def test_dependent_lane_waits_for_active_lease_on_resume(self) -> None:
        lanes = [TaskLane("root"), TaskLane("child", dependencies=("root",))]
        first = run_supervisor(lanes)
        resumed = run_supervisor(lanes, state=first.state.canonical_payload)
        self.assertEqual(resumed.stop_reason, "pending")
        self.assertEqual(resumed.selected_task_ids, ())
        self.assertEqual(resumed.state, first.state)
        self.assertNotIn("child", resumed.dispatched_task_ids)

        completed = run_supervisor(
            lanes,
            state=resumed.state,
            results=self.exact_results(resumed.state),
        )
        self.assertEqual(completed.stop_reason, "pending")
        self.assertIn("child", completed.selected_task_ids)

    def test_active_lease_consumes_exact_terminal_result_on_restart(self) -> None:
        lane = TaskLane("pending")
        first = run_supervisor([lane])
        lease_id = first.state.lease_map[lane.task_id]
        exact_result = {
            "status": "completed",
            "attempt": 1,
            "lease_id": lease_id,
        }
        resumed = run_supervisor(
            [lane],
            state=first.state.canonical_payload,
            results={lane.task_id: exact_result},
        )
        self.assertEqual(resumed.stop_reason, "exhausted")
        self.assertEqual(resumed.state.completed, {lane.task_id})
        self.assertEqual(resumed.state.attempt_map[lane.task_id], 1)
        self.assertEqual(resumed.state.active_leases, ())
        self.assertEqual(resumed.state.steps, first.state.steps)
        self.assertTrue(resumed.state.history[-1].endswith(":reconciled:completed"))

        for bad_result in (
            {**exact_result, "attempt": 2},
            {**exact_result, "lease_id": "lease:wrong:1"},
        ):
            with self.subTest(bad_result=bad_result):
                with self.assertRaisesRegex(ValueError, "active result identity mismatch"):
                    run_supervisor(
                        [lane],
                        state=first.state.canonical_payload,
                        results={lane.task_id: bad_result},
                    )

    def test_new_terminal_result_requires_exact_attempt_and_lease(self) -> None:
        dependency = TaskLane("dependency")
        lanes = [dependency, TaskLane("dependent", dependencies=("dependency",))]
        for terminal_status in ("completed", "blocked", "failed"):
            with self.subTest(terminal_status=terminal_status):
                with self.assertRaisesRegex(
                    ValueError, "requires attempt and lease evidence"
                ):
                    run_supervisor(
                        lanes,
                        results={dependency.task_id: terminal_status},
                    )

        report = run_supervisor(lanes)
        self.assertEqual(report.stop_reason, "pending")
        self.assertEqual(report.state.completed, frozenset())
        self.assertEqual(report.state.attempt_map[dependency.task_id], 1)
        self.assertIn(dependency.task_id, report.state.lease_map)
        self.assertNotIn("dependent", report.dispatched_task_ids)

        with self.assertRaisesRegex(
            ValueError, "requires attempt and lease evidence"
        ):
            run_supervisor(
                lanes,
                state=report.state.canonical_payload,
                results={dependency.task_id: "completed"},
            )

        for untrusted_result in (
            {
                "status": "completed",
                "attempt": 2,
                "lease_id": f"lease:{dependency.identity}:2",
            },
            {
                "status": "completed",
                "attempt": 1,
                "lease_id": "lease:stale:1",
            },
        ):
            with self.subTest(untrusted_result=untrusted_result):
                with self.assertRaisesRegex(ValueError, "requires an active lease"):
                    run_supervisor(
                        lanes,
                        results={dependency.task_id: untrusted_result},
                    )

    def test_pending_observation_requires_an_active_lease(self) -> None:
        lane = TaskLane("pending")
        with self.assertRaisesRegex(
            ValueError, "requires attempt and lease evidence"
        ):
            run_supervisor([lane], results={lane.task_id: "pending"})

        with self.assertRaisesRegex(ValueError, "requires an active lease"):
            run_supervisor(
                [lane],
                results={lane.task_id: self.terminal_result(lane, "pending")},
            )

        first = run_supervisor([lane])
        bound = run_supervisor(
            [lane],
            state=first.state,
            results=self.exact_results(first.state, {lane.task_id: "pending"}),
        )
        self.assertEqual(bound.stop_reason, "pending")
        self.assertEqual(bound.state.lease_map, first.state.lease_map)
        self.assertNotIn(lane.task_id, bound.selected_task_ids)

    def test_precomputed_terminal_result_cannot_complete_fresh_dispatch(self) -> None:
        lane = TaskLane("fresh")
        with self.assertRaisesRegex(ValueError, "requires an active lease"):
            run_supervisor(
                [lane],
                results={lane.task_id: self.terminal_result(lane, "completed")},
            )
        dispatched = run_supervisor([lane])
        self.assertEqual(dispatched.stop_reason, "pending")
        self.assertEqual(dispatched.state.completed, frozenset())
        self.assertIn(lane.task_id, dispatched.state.lease_map)

    def test_projected_cycle_cannot_cross_wall_time_before_leasing(self) -> None:
        lane = TaskLane("late")
        state = SupervisorState(elapsed_seconds=3599)
        policy = SupervisorPolicy(max_wall_time_seconds=3600)

        blocked = run_supervisor(
            [lane],
            state=state,
            policy=policy,
            cycle_seconds=10,
        )
        self.assertEqual(blocked.stop_reason, "wall_time")
        self.assertEqual(blocked.selected_task_ids, ())
        self.assertEqual(blocked.dispatched_task_ids, ())
        self.assertEqual(blocked.state, state)
        self.assertEqual(blocked.state.active_leases, ())
        self.assertEqual(blocked.state.steps, 0)

        exact_boundary = run_supervisor(
            [lane],
            state=state,
            policy=policy,
            cycle_seconds=1,
        )
        self.assertEqual(exact_boundary.stop_reason, "pending")
        self.assertEqual(exact_boundary.state.elapsed_seconds, 3600)
        self.assertIn(lane.task_id, exact_boundary.state.lease_map)

    def test_pending_lease_expires_after_observed_time_on_restart(self) -> None:
        lane = TaskLane("pending")
        policy = SupervisorPolicy(lease_ttl_seconds=10)
        first = run_supervisor([lane], policy=policy)
        self.assertEqual(first.state.elapsed_seconds, 1)
        self.assertEqual(first.state.lease_expirations, ((lane.task_id, 10),))

        readmitted = run_supervisor(
            [lane],
            state=first.state.canonical_payload,
            policy=policy,
            observed_elapsed_seconds=10,
        )
        self.assertEqual(readmitted.stop_reason, "pending")
        self.assertEqual(readmitted.state.attempt_map[lane.task_id], 2)
        self.assertIn(lane.task_id, readmitted.state.lease_map)

        resumed = run_supervisor(
            [lane],
            state=readmitted.state.canonical_payload,
            policy=policy,
            results={lane.task_id: self.terminal_result(lane, "completed", attempt=2)},
        )
        self.assertEqual(resumed.stop_reason, "exhausted")
        self.assertEqual(resumed.state.completed, {lane.task_id})
        self.assertEqual(resumed.state.attempt_map[lane.task_id], 2)
        self.assertEqual(resumed.state.active_leases, ())

        with self.assertRaisesRegex(ValueError, "cannot regress"):
            run_supervisor([lane], state=first.state, observed_elapsed_seconds=0)

    def test_terminal_result_at_or_after_lease_expiry_is_rejected(self) -> None:
        lane = TaskLane("lease-race")
        policy = SupervisorPolicy(lease_ttl_seconds=10)
        first = run_supervisor([lane], policy=policy)
        result = {
            "status": "completed",
            "attempt": 1,
            "lease_id": first.state.lease_map[lane.task_id],
        }

        for observed_elapsed in (10, 11):
            with self.subTest(observed_elapsed=observed_elapsed):
                with self.assertRaisesRegex(ValueError, "requires an active lease"):
                    run_supervisor(
                        [lane],
                        state=first.state,
                        policy=policy,
                        results={lane.task_id: result},
                        observed_elapsed_seconds=observed_elapsed,
                    )

    def test_in_progress_lane_cannot_be_selected_again(self) -> None:
        state = SupervisorState(
            active_leases=(("running", "lease:running:1"),),
            lease_expirations=(("running", 300),),
            attempts=(("running", 1),),
        )
        report = run_supervisor([TaskLane("running")], state=state)
        self.assertEqual(report.stop_reason, "pending")
        self.assertNotIn("running", report.selected_task_ids)

    def test_active_leases_consume_admission_capacity_on_resume(self) -> None:
        occupied = TaskLane("running", resource_class="cpu", write_paths=("src/shared.py",))
        extra = TaskLane("extra")
        same_resource = TaskLane("same-cpu", resource_class="cpu")
        conflicting = TaskLane("writer", write_paths=("src/shared.py",))
        state = SupervisorState(
            active_leases=(("running", "lease:running:1"),),
            lease_expirations=(("running", 300),),
            attempts=(("running", 1),),
        )
        parallel = run_supervisor(
            [occupied, extra],
            state=state,
            policy=SupervisorPolicy(max_parallel=1, max_steps=1),
        )
        self.assertNotIn("extra", parallel.dispatched_task_ids)
        self.assertIn("parallel_limit:extra", parallel.skipped_conflicts)

        resource = run_supervisor(
            [occupied, same_resource],
            state=state,
            policy=SupervisorPolicy(max_parallel=2, max_steps=1, resource_limits=(("cpu", 1),)),
        )
        self.assertNotIn("same-cpu", resource.dispatched_task_ids)
        self.assertIn("resource_limit:same-cpu:cpu", resource.skipped_conflicts)

        conflict = run_supervisor(
            [occupied, conflicting],
            state=state,
            policy=SupervisorPolicy(max_parallel=2, max_steps=1),
        )
        self.assertNotIn("writer", conflict.dispatched_task_ids)
        self.assertIn("write_conflict:writer", conflict.skipped_conflicts)

    def test_active_lease_without_matching_lane_fails_closed(self) -> None:
        state = SupervisorState(
            active_leases=(("missing", "lease:missing:1"),),
            lease_expirations=(("missing", 300),),
            attempts=(("missing", 1),),
        )
        with self.assertRaisesRegex(ValueError, "active lease cannot be matched"):
            run_supervisor([TaskLane("other")], state=state)

    def test_replayed_event_without_matching_lease_fails_closed(self) -> None:
        lane = TaskLane("lane-a")
        state = SupervisorState(event_ids=(f"{lane.identity}:attempt:1",))

        with self.assertRaisesRegex(
            ValueError,
            "selected attempt event already exists without an active lease",
        ):
            run_supervisor([lane], state=state)

    def test_expired_lease_is_serialized_and_released_before_readmission(self) -> None:
        lane = TaskLane("lane-a")
        state = SupervisorState(
            attempts=(("lane-a", 1),),
            active_leases=(("lane-a", "lease:lane-a:1"),),
            lease_expirations=(("lane-a", 1),),
            elapsed_seconds=1,
        )
        readmitted = run_supervisor(
            [lane], state=state, policy=SupervisorPolicy(lease_ttl_seconds=10)
        )
        report = run_supervisor(
            [lane],
            state=readmitted.state,
            policy=SupervisorPolicy(lease_ttl_seconds=10),
            results={"lane-a": self.terminal_result(lane, "completed", attempt=2)},
        )
        self.assertEqual(report.stop_reason, "exhausted")
        self.assertEqual(report.state.lease_expirations, ())

    def test_restart_is_identical_and_does_not_duplicate_completion_events(self) -> None:
        lanes = [TaskLane("lane-a"), TaskLane("lane-b")]
        first = self.run_until_stable(lanes)
        results = {
            item.task_id: self.terminal_result(item, "completed") for item in lanes
        }
        resumed = run_supervisor(lanes, state=first.state, results=results)
        self.assertEqual(first.plan_sha256, resumed.plan_sha256)
        self.assertEqual(resumed.stop_reason, "exhausted")
        self.assertEqual(resumed.state.history, first.state.history)
        self.assertEqual(len(resumed.state.event_ids), 2)

        with self.assertRaisesRegex(ValueError, "requires an active lease"):
            run_supervisor(
                lanes,
                state=first.state,
                results={
                    lanes[0].task_id: {
                        "status": "completed",
                        "attempt": 2,
                        "lease_id": f"lease:{lanes[0].identity}:2",
                    }
                },
            )

    def test_serialized_state_round_trips_back_into_the_supervisor(self) -> None:
        lane = TaskLane("lane-a")
        first = self.run_until_stable([lane])
        resumed = run_supervisor([TaskLane("lane-a")], state=first.state.canonical_payload)
        self.assertEqual(resumed.state, first.state)
        self.assertEqual(resumed.stop_reason, "exhausted")

    def test_serialized_state_rejects_duplicate_lease_evidence(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate task ids"):
            SupervisorState.from_mapping(
                {"active_leases": [["lane-a", "lease-1"], ["lane-a", "lease-2"]]}
            )

    def test_serialized_state_rejects_duplicate_terminal_and_event_identities(self) -> None:
        cases = (
            ("completed_task_ids", {"completed_task_ids": ["lane-a", "lane-a"]}),
            ("blocked_task_ids", {"blocked_task_ids": ["lane-a", "lane-a"]}),
            ("event_ids", {"event_ids": ["evt-1", "evt-1"]}),
        )
        for field, payload in cases:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                SupervisorState.from_mapping(payload)

    def test_direct_state_rejects_overlapping_terminals_and_negative_attempts(self) -> None:
        with self.assertRaisesRegex(ValueError, "completed and blocked"):
            SupervisorState(completed_task_ids=("lane-a",), blocked_task_ids=("lane-a",))
        with self.assertRaisesRegex(ValueError, "attempts"):
            SupervisorState(attempts=(("lane-a", -1),))
        for field in ("steps", "external_calls", "elapsed_seconds", "lease_renewals"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                SupervisorState(**{field: -1})

    def test_direct_policy_rejects_duplicate_resource_limits(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate resource names"):
            SupervisorPolicy(resource_limits=(("gpu", 1), ("gpu", 2)))
        with self.assertRaisesRegex(ValueError, "duplicate resource names"):
            SupervisorPolicy(resource_limits=(("gpu", 1), ("gpu", 1)))
        policy = SupervisorPolicy(resource_limits=(("gpu", 1), ("cpu", 2)))
        self.assertEqual(policy.resource_limit_map, {"cpu": 2, "gpu": 1})

    def test_direct_state_canonicalizes_collection_order_for_fingerprints(self) -> None:
        first = SupervisorState(
            completed_task_ids=("lane-b", "lane-a"),
            blocked_task_ids=("lane-d", "lane-c"),
            attempts=(("lane-z", 2), ("lane-y", 1)),
            active_leases=(("lane-n", "lease-n"), ("lane-m", "lease-m")),
            lease_expirations=(("lane-n", 200), ("lane-m", 100)),
            event_ids=("evt-2", "evt-1"),
        )
        second = SupervisorState(
            completed_task_ids=("lane-a", "lane-b"),
            blocked_task_ids=("lane-c", "lane-d"),
            attempts=(("lane-y", 1), ("lane-z", 2)),
            active_leases=(("lane-m", "lease-m"), ("lane-n", "lease-n")),
            lease_expirations=(("lane-m", 100), ("lane-n", 200)),
            event_ids=("evt-1", "evt-2"),
        )
        self.assertEqual(first.completed_task_ids, ("lane-a", "lane-b"))
        self.assertEqual(first.blocked_task_ids, ("lane-c", "lane-d"))
        self.assertEqual(first.attempts, (("lane-y", 1), ("lane-z", 2)))
        self.assertEqual(first.active_leases, (("lane-m", "lease-m"), ("lane-n", "lease-n")))
        self.assertEqual(first.lease_expirations, (("lane-m", 100), ("lane-n", 200)))
        self.assertEqual(first.event_ids, ("evt-1", "evt-2"))
        self.assertEqual(first.fingerprint, second.fingerprint)
        with self.assertRaisesRegex(ValueError, "completed_task_ids"):
            SupervisorState(completed_task_ids=("lane-a", "lane-a"))
        with self.assertRaisesRegex(ValueError, "event_ids"):
            SupervisorState(event_ids=("evt-1", "evt-1"))

    def test_direct_state_rejects_duplicate_task_keyed_pairs(self) -> None:
        cases = (
            (
                "attempts",
                {"attempts": (("lane-a", 1), ("lane-a", 2))},
            ),
            (
                "active_leases",
                {
                    "active_leases": (
                        ("lane-a", "lease-1"),
                        ("lane-a", "lease-2"),
                    ),
                    "lease_expirations": (("lane-a", 100),),
                },
            ),
            (
                "lease_expirations",
                {
                    "active_leases": (("lane-a", "lease-1"),),
                    "lease_expirations": (
                        ("lane-a", 100),
                        ("lane-a", 200),
                    ),
                },
            ),
        )
        for field, kwargs in cases:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                SupervisorState(**kwargs)

    def test_serialized_state_rejects_terminal_tasks_with_active_leases(self) -> None:
        for terminal_field in ("completed_task_ids", "blocked_task_ids"):
            with self.subTest(terminal_field=terminal_field):
                with self.assertRaisesRegex(ValueError, "cannot lease a terminal task"):
                    SupervisorState.from_mapping(
                        {
                            terminal_field: ["lane-a"],
                            "active_leases": [["lane-a", "lease:lane-a:1"]],
                            "lease_expirations": [["lane-a", 100]],
                        }
                    )

        with self.assertRaisesRegex(ValueError, "cannot lease a terminal task"):
            SupervisorState(
                completed_task_ids=("lane-a",),
                active_leases=(("lane-a", "lease:lane-a:1"),),
                lease_expirations=(("lane-a", 100),),
            )

    def test_resumed_state_rejects_one_lease_token_for_multiple_tasks(self) -> None:
        serialized = {
            "active_leases": [
                ["lane-a", "lease:shared:1"],
                ["lane-b", "lease:shared:1"],
            ],
            "lease_expirations": [["lane-a", 100], ["lane-b", 100]],
        }
        with self.assertRaisesRegex(ValueError, "duplicate lease tokens"):
            SupervisorState.from_mapping(serialized)

        with self.assertRaisesRegex(ValueError, "duplicate lease tokens"):
            SupervisorState(
                active_leases=(
                    ("lane-a", "lease:shared:1"),
                    ("lane-b", "lease:shared:1"),
                ),
                lease_expirations=(("lane-a", 100), ("lane-b", 100)),
            )

    def test_missing_execution_results_never_claim_success(self) -> None:
        report = run_supervisor([TaskLane("unexecuted")])
        self.assertEqual(report.status, "blocked")
        self.assertEqual(report.stop_reason, "pending")
        self.assertEqual(report.state.completed, frozenset())
        self.assertNotIn("unexecuted", report.state.completed)

    def test_cli_run_surface_is_machine_readable_and_no_write(self) -> None:
        args = build_parser().parse_args(
            [
                "ritournelle",
                "run",
                "--project",
                "project-loop",
                "--policy",
                ".speculoos/autonomy-policy.yaml",
                "--max-parallel",
                "3",
                "--task-id",
                "lane-a",
                "--json",
            ]
        )
        report = collect_supervisor_run(args)
        self.assertEqual(report["command"], "ritournelle run")
        self.assertEqual(report["project_id"], "project-loop")
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["stop_reason"], "pending")
        self.assertFalse(report["writes"])
        self.assertFalse(report["workers_started"])
        self.assertNotIn("until", report)

        bound = build_parser().parse_args(
            [
                "ritournelle",
                "run",
                "--project",
                "project-loop",
                "--lane",
                '{"task_id":"lane-a","write_paths":["a.txt"]}',
                "--lane",
                '{"task_id":"lane-b","write_paths":["b.txt"]}',
                "--json",
            ]
        )
        bound_report = collect_supervisor_run(bound)
        self.assertFalse(bound_report["writes"])
        self.assertLessEqual(len(set(bound_report.get("selected") or ())), 2)

        with self.assertRaises(SystemExit):
            build_parser().parse_args(
                [
                    "ritournelle",
                    "run",
                    "--project",
                    "project-loop",
                    "--task-id",
                    "lane-a",
                    "--until",
                    "exhausted",
                ]
            )

    def test_duplicate_task_ids_and_unsupported_controls_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique task ids"):
            run_supervisor([TaskLane("same"), TaskLane("same")])
        with self.assertRaisesRegex(ValueError, "control is unsupported"):
            run_supervisor([TaskLane("lane")], controls=("execute",))


    def test_cli_run_rejects_empty_selection(self) -> None:
        class Args:
            task_ids = ()
            project_id = "project-loop"
            policy = None
            lanes = ()
            max_parallel = 4
            max_steps = 100
            max_attempts = 3
            max_external_calls = 0
            max_wall_time_seconds = 3600
            lease_ttl_seconds = 300
            pause = False
            cancel = False
            kill_switch = False

        with self.assertRaisesRegex(ValueError, "at least one --task-id or --lane contract"):
            collect_supervisor_run(Args())

    def test_cli_run_rejects_multiple_bare_task_ids_without_contracts(self) -> None:
        class Args:
            task_ids = ("lane-a", "lane-b")
            project_id = None
            policy = None
            lanes = ()
            max_parallel = 4
            max_steps = 100
            max_attempts = 3
            max_external_calls = 0
            max_wall_time_seconds = 3600
            lease_ttl_seconds = 300
            pause = False
            cancel = False
            kill_switch = False

        with self.assertRaisesRegex(ValueError, "bound task contracts before selecting multiple lanes"):
            collect_supervisor_run(Args())

    def test_cli_run_uses_bound_contracts_for_conflict_selection(self) -> None:
        class Args:
            task_ids = ("lane-a", "lane-b")
            project_id = "project-loop"
            policy = None
            lanes = (
                TaskLane(task_id="lane-a", write_paths=("shared.txt",)),
                TaskLane(task_id="lane-b", write_paths=("shared.txt",)),
            )
            max_parallel = 4
            max_steps = 100
            max_attempts = 3
            max_external_calls = 0
            max_wall_time_seconds = 3600
            lease_ttl_seconds = 300
            pause = False
            cancel = False
            kill_switch = False

        report = collect_supervisor_run(Args())
        self.assertEqual(report["command"], "ritournelle run")
        self.assertFalse(report["writes"])
        selected = set(report.get("selected") or ())
        self.assertLessEqual(len(selected), 1)



if __name__ == "__main__":
    unittest.main()
