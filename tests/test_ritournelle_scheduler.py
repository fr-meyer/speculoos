from __future__ import annotations

import unittest

from speculoos.ritournelle_scheduler import (
    SchedulerPolicy,
    select_next_contract,
    select_ready_frontier,
)


class ReadyFrontierSchedulerTests(unittest.TestCase):
    def contract(
        self,
        task_id: str,
        *,
        priority: str | int = "normal",
        dependencies: list[str] | None = None,
        status: str = "planned",
        writes: list[str] | None = None,
        resources: list[str] | None = None,
        budget_cost: int = 1,
        critical_path: int = 0,
        wait_cycles: int = 0,
        integration_class: str = "parallel_frontier",
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "episode_id": task_id,
            "status": status,
            "priority": priority,
            "critical_path_length": critical_path,
            "wait_cycles": wait_cycles,
            "budget_cost": budget_cost,
            "dependencies": [
                {"episode_id": dependency, "task_id": dependency}
                for dependency in (dependencies or [])
            ],
            "read_paths": [],
            "exclusive_write_paths": writes or [],
            "generated_namespaces": [],
            "resource_claims": [
                {"name": resource, "mode": "exclusive"}
                for resource in (resources or [])
            ],
            "integration_class": integration_class,
        }

    def test_priority_critical_path_and_wait_cycles_are_deterministic(self) -> None:
        contracts = [
            self.contract("normal", priority="normal", critical_path=9),
            self.contract("urgent", priority="urgent", critical_path=1),
            self.contract("high-wait", priority="high", wait_cycles=5),
        ]
        first = select_ready_frontier(contracts, policy=SchedulerPolicy(max_parallel=2))
        second = select_ready_frontier(list(reversed(contracts)), policy=SchedulerPolicy(max_parallel=2))
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        self.assertEqual(
            first.decision_for("urgent").contract_sha256,
            second.decision_for("urgent").contract_sha256,
        )
        self.assertEqual(first.selected_task_ids, ("urgent", "high-wait"))
        self.assertEqual(first.decision_for("normal").reason, "max_parallel")
        self.assertTrue(first.decision_for("high-wait").starvation_risk)
        self.assertFalse(first.decision_for("urgent").starvation_risk)
        self.assertEqual(len(first.decision_for("urgent").contract_sha256), 64)

    def test_dependency_readiness_and_blocked_reasons_are_explicit(self) -> None:
        plan = select_ready_frontier(
            [
                self.contract("child", dependencies=["parent"]),
                self.contract("parent", status="in_progress"),
                self.contract("missing", dependencies=["unknown"]),
            ],
            policy=SchedulerPolicy(max_parallel=3),
        )
        self.assertEqual(plan.selected_task_ids, ())
        self.assertEqual(plan.decision_for("child").reason, "dependency_pending")
        self.assertEqual(plan.decision_for("missing").reason, "unknown_dependency")
        self.assertEqual(plan.decision_for("parent").reason, "task_status:in_progress")

    def test_conflict_winner_is_priority_ordered(self) -> None:
        plan = select_ready_frontier(
            [
                self.contract("low", priority="low", writes=["src/shared.py"]),
                self.contract("high", priority="high", writes=["src/shared.py"]),
                self.contract("independent", priority="normal", writes=["src/other.py"]),
            ],
            policy=SchedulerPolicy(max_parallel=3),
        )
        self.assertEqual(plan.selected_task_ids, ("high", "independent"))
        self.assertEqual(plan.decision_for("low").reason, "conflict")
        self.assertEqual(plan.decision_for("low").blockers, ("high",))

    def test_budget_and_resource_constraints_block_without_expanding_parallelism(self) -> None:
        plan = select_ready_frontier(
            [
                self.contract("resource", resources=["gpu"]),
                self.contract("budget", budget_cost=3),
                self.contract("cheap", budget_cost=1),
            ],
            policy=SchedulerPolicy(max_parallel=3, budget_remaining=2, available_resources=("cpu",)),
        )
        self.assertEqual(plan.selected_task_ids, ("cheap",))
        self.assertEqual(plan.budget_used, 1)
        self.assertEqual(plan.decision_for("resource").reason, "resource_unavailable")
        self.assertEqual(plan.decision_for("budget").reason, "budget_exhausted")

    def test_serial_train_and_manual_gate_are_visible(self) -> None:
        serial = select_ready_frontier(
            [self.contract("serial", integration_class="serial_train"), self.contract("parallel")],
            policy=SchedulerPolicy(max_parallel=2),
        )
        self.assertEqual(serial.selected_task_ids, ("serial",))
        self.assertEqual(serial.decision_for("parallel").reason, "serial_frontier")
        self.assertEqual(serial.decision_for("parallel").blockers, ("serial",))
        gate = select_ready_frontier(
            [self.contract("gate", integration_class="manual_gate")],
            policy=SchedulerPolicy(max_parallel=1),
        )
        self.assertEqual(gate.decision_for("gate").reason, "manual_gate_required")

    def test_serial_train_keeps_singleton_frontier_over_higher_priority_parallel(self) -> None:
        plan = select_ready_frontier(
            [
                self.contract("parallel", priority="urgent", critical_path=9),
                self.contract("serial", priority="low", integration_class="serial_train"),
            ],
            policy=SchedulerPolicy(max_parallel=3),
        )
        self.assertEqual(plan.selected_task_ids, ("serial",))
        self.assertFalse(plan.decision_for("parallel").selected)
        self.assertEqual(plan.decision_for("parallel").reason, "serial_frontier")
        self.assertEqual(plan.decision_for("parallel").blockers, ("serial",))

    def test_ineligible_serial_task_does_not_block_parallel_frontier(self) -> None:
        cases = (
            (
                "budget_exhausted",
                self.contract("serial", integration_class="serial_train", budget_cost=2),
                SchedulerPolicy(max_parallel=2, budget_remaining=1),
            ),
            (
                "resource_unavailable",
                self.contract(
                    "serial",
                    integration_class="serial_train",
                    resources=["gpu"],
                ),
                SchedulerPolicy(max_parallel=2, available_resources=("cpu",)),
            ),
        )
        for expected_reason, serial, policy in cases:
            with self.subTest(expected_reason=expected_reason):
                plan = select_ready_frontier(
                    [serial, self.contract("parallel")],
                    policy=policy,
                )
                self.assertEqual(plan.selected_task_ids, ("parallel",))
                self.assertEqual(plan.decision_for("serial").reason, expected_reason)
                self.assertTrue(plan.decision_for("parallel").selected)

    def test_plan_is_read_only_and_legacy_selector_remains_compatible(self) -> None:
        plan = select_ready_frontier([self.contract("task")], policy=SchedulerPolicy(max_parallel=1))
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.dispatch_allowed)
        self.assertEqual(select_next_contract([{"task_id": "task"}], []), {"task_id": "task"})
        self.assertIsNone(select_next_contract([{"task_id": "task"}], ["task"]))

        with self.assertRaisesRegex(ValueError, "explicit schema 0.2 claims"):
            select_ready_frontier([{"task_id": "legacy"}], policy=SchedulerPolicy(max_parallel=1))

    def test_legacy_selector_does_not_skip_unfinished_dependencies(self) -> None:
        contracts = [
            {"task_id": "child", "dependencies": [{"task_id": "parent"}]},
            {"task_id": "independent"},
        ]
        self.assertEqual(select_next_contract(contracts, []), contracts[1])
        self.assertEqual(select_next_contract(contracts, ["parent"]), contracts[0])

    def test_unrestricted_and_empty_resource_policies_have_distinct_identity(self) -> None:
        unrestricted = SchedulerPolicy(max_parallel=1, available_resources=None)
        deny_all = SchedulerPolicy(max_parallel=1, available_resources=())
        self.assertIsNone(unrestricted.canonical_payload["available_resources"])
        self.assertEqual(deny_all.canonical_payload["available_resources"], [])
        self.assertNotEqual(unrestricted.canonical_payload, deny_all.canonical_payload)

        contracts = [self.contract("needs-gpu", resources=["gpu"])]
        open_plan = select_ready_frontier(contracts, policy=unrestricted)
        closed_plan = select_ready_frontier(contracts, policy=deny_all)
        self.assertEqual(open_plan.selected_task_ids, ("needs-gpu",))
        self.assertEqual(closed_plan.decision_for("needs-gpu").reason, "resource_unavailable")
        self.assertNotEqual(open_plan.plan_sha256, closed_plan.plan_sha256)

    def test_invalid_policy_and_contract_values_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "max_parallel"):
            SchedulerPolicy(max_parallel=0)
        with self.assertRaisesRegex(ValueError, "budget_cost"):
            select_ready_frontier(
                [self.contract("bad", budget_cost=-1)], policy=SchedulerPolicy(max_parallel=1)
            )
        with self.assertRaisesRegex(ValueError, "unique task_id"):
            select_ready_frontier(
                [self.contract("same"), self.contract("same")], policy=SchedulerPolicy(max_parallel=1)
            )


if __name__ == "__main__":
    unittest.main()
