from __future__ import annotations

import unittest

from speculoos.decomposition_planner import plan_ready_frontier


class DecompositionPlannerTests(unittest.TestCase):
    def contract(
        self,
        task_id: str,
        *,
        dependencies: list[str] | None = None,
        status: str = "planned",
        integration_class: str = "parallel_frontier",
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "episode_id": task_id,
            "status": status,
            "dependencies": [
                {"episode_id": dependency, "task_id": dependency}
                for dependency in (dependencies or [])
            ],
            "read_paths": [],
            "exclusive_write_paths": [],
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": integration_class,
        }

    def test_selects_dependency_ready_frontier_and_keeps_order_stable(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("dependent", dependencies=["done"]),
                self.contract("done", status="completed"),
                self.contract("independent"),
            ]
        )
        self.assertEqual(plan.ready_task_ids, ("dependent", "independent"))
        self.assertEqual(plan.decision_for("dependent").reason, "ready")
        self.assertEqual(plan.decision_for("dependent").blockers, ())

    def test_completed_dependency_is_satisfied(self) -> None:
        plan = plan_ready_frontier(
            [self.contract("done", status="completed"), self.contract("next", dependencies=["done"])]
        )
        self.assertEqual(plan.ready_task_ids, ("next",))

    def test_dependency_episode_identity_must_match_referenced_task(self) -> None:
        done = self.contract("done", status="completed")
        done["episode_id"] = "episode-a"
        child = self.contract("child", dependencies=["done"])
        child["dependencies"] = [{"episode_id": "wrong-episode", "task_id": "done"}]
        mismatched = plan_ready_frontier([done, child])
        self.assertNotIn("child", mismatched.ready_task_ids)
        self.assertEqual(mismatched.decision_for("child").reason, "dependency_episode_mismatch")

        child["dependencies"] = [{"episode_id": "episode-a", "task_id": "done"}]
        matched = plan_ready_frontier([done, child])
        self.assertEqual(matched.ready_task_ids, ("child",))

    def test_in_progress_task_cannot_reenter_ready_frontier(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("active", status="in_progress"),
                self.contract("ready"),
            ]
        )
        self.assertEqual(plan.ready_task_ids, ("ready",))
        self.assertEqual(plan.decision_for("active").reason, "task_status:in_progress")

    def test_unknown_and_failed_dependencies_are_explained(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("unknown", dependencies=["missing"]),
                self.contract("failed-child", dependencies=["failed"]),
                self.contract("failed", status="blocked"),
            ]
        )
        self.assertEqual(plan.decision_for("unknown").reason, "unknown_dependency")
        self.assertEqual(plan.decision_for("failed-child").reason, "dependency_failed")

    def test_cycles_are_blocked_deterministically(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("a", dependencies=["b"]),
                self.contract("b", dependencies=["a"]),
                self.contract("c"),
            ]
        )
        self.assertEqual(plan.ready_task_ids, ("c",))
        self.assertEqual(plan.decision_for("a").reason, "dependency_cycle")
        self.assertEqual(plan.decision_for("b").reason, "dependency_cycle")

    def test_cycle_descendant_is_blocked_by_cycle_not_classified_as_cycle(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("a", dependencies=["b"]),
                self.contract("b", dependencies=["a"]),
                self.contract("descendant", dependencies=["a"]),
            ]
        )
        self.assertEqual(plan.decision_for("a").reason, "dependency_cycle")
        self.assertEqual(plan.decision_for("b").reason, "dependency_cycle")
        self.assertEqual(plan.decision_for("descendant").blockers, ("cycle:a",))
        self.assertNotIn("cycle:descendant", plan.decision_for("descendant").blockers)

    def test_max_parallel_is_a_visible_serializing_reason(self) -> None:
        plan = plan_ready_frontier(
            [self.contract("b"), self.contract("a"), self.contract("c")], max_parallel=2
        )
        self.assertEqual(plan.ready_task_ids, ("a", "b"))
        self.assertEqual(plan.decision_for("c").reason, "max_parallel")

    def test_serial_train_occupies_frontier_alone(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("serial", integration_class="serial_train"),
                self.contract("parallel"),
            ]
        )
        replay = plan_ready_frontier(list(reversed(plan.tasks)))
        self.assertEqual(plan.ready_task_ids, ("serial",))
        self.assertEqual(plan.decision_for("parallel").reason, "serial_frontier")
        self.assertEqual(plan.decision_for("parallel").blockers, ("serial",))
        self.assertEqual(plan.plan_sha256, replay.plan_sha256)

    def test_serial_frontier_can_be_deferred_to_policy_aware_caller(self) -> None:
        contracts = [
            self.contract("serial", integration_class="serial_train"),
            self.contract("parallel"),
        ]
        default = plan_ready_frontier(contracts)
        deferred = plan_ready_frontier(contracts, enforce_serial_frontier=False)
        self.assertEqual(default.ready_task_ids, ("serial",))
        self.assertEqual(deferred.ready_task_ids, ("parallel", "serial"))
        self.assertNotEqual(default.plan_sha256, deferred.plan_sha256)

    def test_manual_gate_requires_explicit_policy_and_is_stable(self) -> None:
        contracts = [self.contract("gate", integration_class="manual_gate")]
        blocked = plan_ready_frontier(contracts)
        allowed = plan_ready_frontier(contracts, allow_manual_gate=True)
        self.assertEqual(blocked.decision_for("gate").reason, "manual_gate_required")
        self.assertEqual(allowed.ready_task_ids, ("gate",))
        self.assertNotEqual(blocked.plan_sha256, allowed.plan_sha256)

    def test_allowed_manual_gate_occupies_frontier_alone(self) -> None:
        plan = plan_ready_frontier(
            [
                self.contract("a-parallel"),
                self.contract("z-gate", integration_class="manual_gate"),
            ],
            allow_manual_gate=True,
        )
        self.assertEqual(plan.ready_task_ids, ("z-gate",))
        self.assertEqual(plan.decision_for("a-parallel").reason, "serial_frontier")
        self.assertEqual(plan.decision_for("a-parallel").blockers, ("z-gate",))

    def test_serial_policy_and_replay_digest_are_deterministic(self) -> None:
        contracts = [self.contract("a"), self.contract("b")]
        first = plan_ready_frontier(contracts, serial_only_task_ids=["b"])
        second = plan_ready_frontier(list(reversed(contracts)), serial_only_task_ids=["b"])
        self.assertEqual(first.graph_sha256, second.graph_sha256)
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        self.assertEqual(first.ready_task_ids, ("b",))
        self.assertEqual(first.decision_for("a").reason, "serial_frontier")
        self.assertEqual(first.decision_for("a").blockers, ("b",))

    def test_legacy_contract_requires_migration_before_parallel_planning(self) -> None:
        with self.assertRaisesRegex(ValueError, "explicit schema 0.2 claims"):
            plan_ready_frontier([{"task_id": "legacy"}])

    def test_duplicate_and_invalid_limits_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique task_id"):
            plan_ready_frontier([self.contract("same"), self.contract("same")])
        with self.assertRaisesRegex(ValueError, "positive"):
            plan_ready_frontier([self.contract("a")], max_parallel=0)


if __name__ == "__main__":
    unittest.main()
