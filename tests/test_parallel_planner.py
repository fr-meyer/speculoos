from __future__ import annotations

import unittest

from speculoos.parallel_planner import TaskEstimate, plan_document, plan_parallel_decomposition
from speculoos.task_metadata import (
    canonical_payload_sha256,
    task_contract_payload_sha256,
    validate_task_contract,
)


class ParallelPlannerTests(unittest.TestCase):
    def rebind(self, contract: dict[str, object]) -> dict[str, object]:
        contract["identity"]["contract_payload_sha256"] = task_contract_payload_sha256(contract)
        self.assertEqual(validate_task_contract(contract), ())
        return contract

    def contract(
        self, task_id: str, *,
        deps: tuple[str, ...] = (),
        reads: tuple[str, ...] = (),
        writes: tuple[str, ...] = (),
        validation: tuple[str, ...] = (),
    ) -> dict[str, object]:
        dependencies = [
            {"episode_id": dep, "task_id": dep} for dep in deps
        ]
        allowed = list(writes) or [f"src/{task_id}.py"]
        write_claims = list(writes) or allowed
        branch = f"speculoos/pr-{task_id}"
        scope = {"allowed_paths": allowed}
        validations = list(validation) or ["python -m unittest"]
        delivery = {
            "mode": "inherit_branch_policy",
            "policy": "feature_to_dev",
            "target_branch": "dev",
        }
        source = {
            "head_sha": "a" * 40,
            "fresque": {
                "path": ".speculoos/fresques/project.yaml",
                "blob_sha": "b" * 40,
                "sha256": "c" * 64,
            },
            "feuilleton": {
                "path": ".speculoos/feuilletons/project.yaml",
                "blob_sha": "d" * 40,
                "sha256": "e" * 64,
            },
            "fresque_task_id": task_id,
            "feuilleton_episode_id": task_id,
        }
        payload = {
            "schema_version": "0.2",
            "kind": "ritournelle_task",
            "id": task_id,
            "project_id": "project",
            "episode_id": task_id,
            "status": "planned",
            "objective": f"Implement {task_id}",
            "run_location": {"strategy": "new-worktree", "branch": branch},
            "base_branch": "dev",
            "branch": branch,
            "acceptance_criteria": ["Test passes"],
            "dependencies": dependencies,
            "scope": scope,
            "validation": validations,
            "delivery_policy": delivery,
            "source": source,
            "identity": {
                "task_id": task_id,
                "base_branch": "dev",
                "head_branch": branch,
                "source_head_sha": source["head_sha"],
                "dependencies_sha256": canonical_payload_sha256(dependencies),
                "scope_sha256": canonical_payload_sha256(scope),
                "validation_sha256": canonical_payload_sha256(validations),
                "delivery_policy_sha256": canonical_payload_sha256(delivery),
            },
            "read_paths": list(reads),
            "exclusive_write_paths": write_claims,
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": "parallel_frontier",
        }
        payload["identity"]["contract_payload_sha256"] = task_contract_payload_sha256(payload)
        self.assertEqual(validate_task_contract(payload), ())
        return payload

    def estimates(self, *task_ids: str) -> dict[str, TaskEstimate]:
        return {task_id: TaskEstimate(10, 50) for task_id in task_ids}

    def test_conflict_edges_explain_safe_parallel_stages(self) -> None:
        contracts = [
            self.contract("center", writes=("src/shared",)),
            self.contract("left", reads=("src/shared/left.py",)),
            self.contract("right", reads=("src/shared/right.py",)),
        ]
        plan = plan_parallel_decomposition(contracts, self.estimates("center", "left", "right"), max_parallel=2)
        self.assertEqual(plan.stages[0], ("left", "right"))
        self.assertEqual(plan.stages[1], ("center",))
        self.assertEqual(
            {(edge.before, edge.after) for edge in plan.serialization_edges},
            {("left", "center"), ("right", "center")},
        )
        self.assertTrue(all(edge.reasons for edge in plan.serialization_edges))
        self.assertEqual(plan.critical_path_minutes, 20)
        self.assertTrue(plan.human_review_required)
        self.assertFalse(plan.mutation_performed)

    def test_declared_dependencies_and_critical_path_are_preserved(self) -> None:
        contracts = [
            self.contract("a", validation=("test-shared",)),
            self.contract("b", deps=("a",), validation=("test-shared",)),
            self.contract("c"),
        ]
        estimates = {"a": TaskEstimate(4, 20), "b": TaskEstimate(7, 20), "c": TaskEstimate(2, 10)}
        plan = plan_parallel_decomposition(contracts, estimates, max_parallel=2)
        self.assertEqual(plan.stages, (("a", "c"), ("b",)))
        self.assertEqual(plan.critical_path_minutes, 11)
        self.assertEqual([(edge.before, edge.after) for edge in plan.declared_edges], [("a", "b")])
        self.assertEqual(plan.test_coupling, (
            ("a", "b", (canonical_payload_sha256("test-shared"),)),
        ))

    def test_input_order_and_revised_estimates_produce_reviewable_digests(self) -> None:
        contracts = [self.contract("a", writes=("src/shared",)), self.contract("b", writes=("src/shared",))]
        estimates = self.estimates("a", "b")
        first = plan_parallel_decomposition(contracts, estimates, max_parallel=2)
        second = plan_parallel_decomposition(reversed(contracts), estimates, max_parallel=2)
        self.assertEqual(first, second)
        changed = plan_parallel_decomposition(contracts, {"a": TaskEstimate(11, 50), "b": estimates["b"]}, max_parallel=2)
        self.assertNotEqual(first.proposal_sha256, changed.proposal_sha256)

    def test_shared_resource_capacity_is_required_and_limits_stages(self) -> None:
        contracts = [
            self.contract("a", writes=("src/a.py",)),
            self.contract("b", writes=("src/b.py",)),
        ]
        for contract in contracts:
            contract["resource_claims"] = [{"name": "cpu", "mode": "shared"}]
            self.rebind(contract)
        with self.assertRaisesRegex(ValueError, "explicit capacity"):
            plan_parallel_decomposition(contracts, self.estimates("a", "b"), max_parallel=2)
        plan = plan_parallel_decomposition(
            contracts, self.estimates("a", "b"), max_parallel=2,
            resource_limits={"cpu": 1},
        )
        self.assertEqual(plan.stages, (("a",), ("b",)))
        self.assertEqual(plan.projected_stage_minutes, 20)
        self.assertEqual(
            [(item.task_id, item.reason, item.blocked_by) for item in plan.stage_delays],
            [("b", "resource_capacity", ("cpu",))],
        )

    def test_serial_integration_class_is_alone_in_a_stage(self) -> None:
        serial = self.contract("a")
        serial["integration_class"] = "serial_train"
        self.rebind(serial)
        ordinary = self.contract("b")
        plan = plan_parallel_decomposition(
            [serial, ordinary], self.estimates("a", "b"), max_parallel=2,
        )
        self.assertEqual(plan.stages, (("b",), ("a",)))
        self.assertTrue(any(
            item.reason == "integration_class_serial"
            for item in plan.stage_delays
        ))

    def test_completed_dependencies_are_evidence_not_remaining_stages(self) -> None:
        a = self.contract("a")
        a["status"] = "completed"
        self.rebind(a)
        b = self.contract("b", deps=("a",))
        plan = plan_parallel_decomposition(
            [a, b], {"a": TaskEstimate(5, 10), "b": TaskEstimate(8, 20)},
            max_parallel=2,
        )
        self.assertEqual(plan.completed_task_ids, ("a",))
        self.assertEqual(plan.stages, (("b",),))
        self.assertEqual(plan.critical_path_minutes, 8)
        self.assertEqual(plan.projected_stage_minutes, 8)

    def test_json_report_is_review_only_and_rejects_undeclared_fields(self) -> None:
        document = {
            "contracts": [self.contract("a")],
            "estimates": {"a": {"estimated_minutes": 5, "estimated_review_lines": 10}},
            "max_parallel": 2,
            "resource_limits": {},
        }
        report = plan_document(document)
        self.assertEqual(report["status"], "proposal")
        self.assertEqual(report["stages"], (("a",),))
        self.assertTrue(report["human_review_required"])
        self.assertFalse(report["mutation_performed"])
        with self.assertRaisesRegex(ValueError, "must have"):
            plan_document({**document, "apply": True})

    def test_invalid_dependencies_claims_and_estimates_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown dependency"):
            plan_parallel_decomposition([self.contract("a", deps=("missing",))], self.estimates("a"), max_parallel=2)
        with self.assertRaisesRegex(ValueError, "cycle"):
            plan_parallel_decomposition([
                self.contract("a", deps=("b",)), self.contract("b", deps=("a",)),
            ], self.estimates("a", "b"), max_parallel=2)
        with self.assertRaisesRegex(ValueError, "valid source-bound schema-0.2"):
            plan_parallel_decomposition([{"task_id": "a"}], self.estimates("a"), max_parallel=2)
        with self.assertRaisesRegex(ValueError, "positive integer"):
            plan_parallel_decomposition([self.contract("a")], self.estimates("a"), max_parallel=True)


if __name__ == "__main__":
    unittest.main()
