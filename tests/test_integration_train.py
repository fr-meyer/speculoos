from __future__ import annotations

import unittest

from speculoos.integration_train import (
    INTEGRATION_TRAIN_INTERFACE_VERSION,
    IntegrationTrainPolicy,
    plan_integration_train,
)

BASE = "a" * 40
HEAD_A = "b" * 40
HEAD_B = "c" * 40
HEAD_C = "d" * 40


def lane(task_id: str, head: str, **overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "task_id": task_id,
        "base_branch": "dev",
        "head_branch": f"speculoos/{task_id}",
        "base_sha": BASE,
        "head_sha": head,
        "review_status": "approved",
        "reviewed_head_sha": head,
        "changed_paths": [f"src/{task_id}.py"],
        "shared_barriers": [],
        "impacted_tests": [f"tests/test_{task_id}.py"],
        "validation_commands": [f"test-{task_id}"],
        "status": "ready",
    }
    value.update(overrides)
    return value


class IntegrationTrainTests(unittest.TestCase):
    def test_interface_and_final_full_validation_gate_are_explicit(self) -> None:
        plan = plan_integration_train([lane("task-a", HEAD_A)], train_base_sha256=BASE)
        self.assertEqual(INTEGRATION_TRAIN_INTERFACE_VERSION, "1")
        self.assertTrue(plan.final_validation_required)
        self.assertEqual(plan.final_validation_commands, ("full-suite",))
        self.assertFalse(plan.mutation_performed)
        self.assertFalse(plan.integration_performed)
        self.assertEqual(plan.accepted_task_ids, ("task-a",))


    def test_ineligible_lifecycle_status_is_blocked_before_batching(self) -> None:
        for status in ("failed", "blocked", "cancelled", "rejected", ""):
            with self.subTest(status=status):
                plan = plan_integration_train(
                    [lane("task-a", HEAD_A, status=status)],
                    train_base_sha256=BASE,
                )
                self.assertEqual(plan.accepted_task_ids, ())
                self.assertEqual(plan.decisions[0].action, "blocked")
                self.assertIn("lane_status_ineligible", plan.decisions[0].blockers)

        ready = plan_integration_train(
            [lane("task-a", HEAD_A, status="accepted")],
            train_base_sha256=BASE,
        )
        self.assertEqual(ready.accepted_task_ids, ("task-a",))

    def test_disjoint_lanes_share_one_deterministic_batch(self) -> None:
        left = plan_integration_train(
            [lane("task-b", HEAD_B, priority=1), lane("task-a", HEAD_A, priority=2)],
            train_base_sha256=BASE,
        )
        right = plan_integration_train(
            [lane("task-a", HEAD_A, priority=2), lane("task-b", HEAD_B, priority=1)],
            train_base_sha256=BASE,
        )
        self.assertEqual(left.plan_sha256, right.plan_sha256)
        self.assertEqual(left.batches[0].task_ids, ("task-a", "task-b"))
        self.assertEqual(left.batches[0].impacted_tests, ("tests/test_task-a.py", "tests/test_task-b.py"))

    def test_overlapping_paths_are_serialized_not_run_in_parallel(self) -> None:
        plan = plan_integration_train(
            [
                lane("task-a", HEAD_A, changed_paths=["src/shared.py"]),
                lane("task-b", HEAD_B, changed_paths=["src/shared.py"]),
            ],
            train_base_sha256=BASE,
        )
        self.assertEqual([batch.task_ids for batch in plan.batches], [("task-a",), ("task-b",)])
        decision = plan.decision_for("task-b")
        self.assertEqual(decision.reason, "serialization_required")
        self.assertIn("path_overlap:src/shared.py", decision.blockers)

    def test_later_compatible_batch_does_not_retain_prior_conflicts(self) -> None:
        plan = plan_integration_train(
            [
                lane("task-a", HEAD_A, priority=3, changed_paths=["src/shared.py"], shared_barriers=["schema"]),
                lane("task-b", HEAD_B, priority=2, changed_paths=["src/task-b.py"], shared_barriers=["schema"]),
                lane("task-c", HEAD_C, priority=1, changed_paths=["src/shared.py"]),
            ],
            train_base_sha256=BASE,
        )
        self.assertEqual([batch.task_ids for batch in plan.batches], [("task-a",), ("task-b", "task-c")])
        decision = plan.decision_for("task-c")
        self.assertEqual(decision.batch_id, "batch-2")
        self.assertEqual(decision.reason, "eligible")
        self.assertEqual(decision.blockers, ())

    def test_hierarchical_paths_are_serialized_not_run_in_parallel(self) -> None:
        plan = plan_integration_train(
            [
                lane("task-a", HEAD_A, changed_paths=["src/shared"]),
                lane("task-b", HEAD_B, changed_paths=["src/shared/module.py"]),
            ],
            train_base_sha256=BASE,
        )
        decision = plan.decision_for("task-b")
        self.assertEqual(decision.reason, "serialization_required")
        self.assertEqual(decision.batch_id, "batch-2")
        self.assertIn("path_overlap:src/shared", decision.blockers)
        self.assertIn("path_overlap:src/shared/module.py", decision.blockers)

    def test_shared_barrier_is_reported_and_batch_size_is_bounded(self) -> None:
        policy = IntegrationTrainPolicy(max_batch_size=1, full_validation_commands=("pytest -q", "ruff"))
        plan = plan_integration_train(
            [
                lane("task-a", HEAD_A, shared_barriers=["schema"]),
                lane("task-b", HEAD_B, shared_barriers=["schema"]),
                lane("task-c", HEAD_C, shared_barriers=["other"]),
            ],
            train_base_sha256=BASE,
            policy=policy,
        )
        self.assertEqual([batch.task_ids for batch in plan.batches], [("task-a",), ("task-b",), ("task-c",)])
        self.assertIn("shared_barrier:schema", plan.decision_for("task-b").blockers)
        self.assertEqual(plan.final_validation_commands, ("pytest -q", "ruff"))

    def test_stale_base_blocks_before_batching(self) -> None:
        plan = plan_integration_train([lane("task-a", HEAD_A, base_sha="e" * 40)], train_base_sha256=BASE)
        decision = plan.decision_for("task-a")
        self.assertEqual(decision.action, "blocked")
        self.assertEqual(decision.reason, "lane_not_eligible")
        self.assertEqual(decision.blockers, ("stale_base",))
        self.assertEqual(plan.batches, ())

    def test_missing_or_stale_exact_head_review_blocks(self) -> None:
        missing = lane("task-a", HEAD_A, review_status="pending", reviewed_head_sha="")
        plan = plan_integration_train([missing], train_base_sha256=BASE)
        self.assertEqual(plan.decision_for("task-a").blockers, ("exact_head_review_required", "review_missing"))

        with self.assertRaisesRegex(ValueError, "review head is stale"):
            plan_integration_train([lane("task-a", HEAD_A, reviewed_head_sha=HEAD_B)], train_base_sha256=BASE)

    def test_serial_lane_forces_a_separate_batch(self) -> None:
        plan = plan_integration_train(
            [lane("task-a", HEAD_A), lane("task-b", HEAD_B, integration_class="serial"), lane("task-c", HEAD_C)],
            train_base_sha256=BASE,
        )
        self.assertEqual([batch.task_ids for batch in plan.batches], [("task-a",), ("task-b",), ("task-c",)])
        self.assertTrue(plan.batches[1].serial)

    def test_invalid_identity_duplicates_and_unsafe_paths_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "head_branch"):
            plan_integration_train([lane("task-a", HEAD_A, head_branch="speculoos/other")], train_base_sha256=BASE)
        with self.assertRaisesRegex(ValueError, "unique task_id"):
            plan_integration_train([lane("task-a", HEAD_A), lane("task-a", HEAD_B)], train_base_sha256=BASE)
        with self.assertRaisesRegex(ValueError, "unsafe path"):
            plan_integration_train([lane("task-a", HEAD_A, changed_paths=["../secret"])], train_base_sha256=BASE)

    def test_validation_evidence_entries_must_be_non_empty_strings(self) -> None:
        valid_entries = {
            "shared_barriers": "schema",
            "impacted_tests": "tests/test_task-a.py",
            "validation_commands": "test-task-a",
        }
        for field, valid_entry in valid_entries.items():
            for invalid_entry in (123, None, "", "   "):
                with self.subTest(field=field, invalid_entry=invalid_entry):
                    with self.assertRaisesRegex(ValueError, "contains empty or non-string values"):
                        plan_integration_train(
                            [lane("task-a", HEAD_A, **{field: [valid_entry, invalid_entry]})],
                            train_base_sha256=BASE,
                        )

    def test_mapping_is_replay_stable_and_contains_all_gates(self) -> None:
        plan = plan_integration_train([lane("task-a", HEAD_A)], train_base_sha256=BASE)
        payload = plan.as_dict()
        self.assertEqual(payload["plan_sha256"], plan.plan_sha256)
        self.assertEqual(payload["interface_version"], "1")
        self.assertIn("batches", payload)
        self.assertIn("final_validation_required", payload)
        self.assertEqual(plan.plan_sha256, plan_integration_train([lane("task-a", HEAD_A)], train_base_sha256=BASE).plan_sha256)


if __name__ == "__main__":
    unittest.main()
