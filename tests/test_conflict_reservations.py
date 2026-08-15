from __future__ import annotations

import unittest

from speculoos.conflict_reservations import (
    ResourceClaim,
    TaskClaims,
    build_conflict_graph,
    reserve_conflict_free,
)


class ConflictReservationTests(unittest.TestCase):
    def contract(
        self,
        task_id: str,
        *,
        reads: list[str] | None = None,
        writes: list[str] | None = None,
        generated: list[str] | None = None,
        resources: list[dict[str, str]] | None = None,
    ) -> dict[str, object]:
        return {
            "task_id": task_id,
            "episode_id": task_id,
            "dependencies": [],
            "read_paths": reads or [],
            "exclusive_write_paths": writes or [],
            "generated_namespaces": generated or [],
            "resource_claims": resources or [],
            "integration_class": "parallel_frontier",
        }

    def test_path_conflicts_are_conservative_but_readers_can_share(self) -> None:
        graph = build_conflict_graph(
            [
                self.contract("writer", writes=["src/shared"]),
                self.contract("reader", reads=["src/shared/file.py"]),
                self.contract("reader-two", reads=["src/shared/other.py"]),
            ]
        )
        self.assertEqual(graph.neighbors("writer"), ("reader", "reader-two"))
        self.assertEqual(graph.neighbors("reader"), ("writer",))
        self.assertEqual(len(graph.conflicts_for("reader-two")), 1)

    def test_generated_namespace_overlaps_are_conflicts(self) -> None:
        graph = build_conflict_graph(
            [
                self.contract("generator", generated=[".speculoos/generated"]),
                self.contract("consumer", reads=[".speculoos/generated/item.yaml"]),
            ]
        )
        self.assertEqual(len(graph.conflicts), 1)
        self.assertEqual(graph.conflicts[0].reason, "path-exclusive")

    def test_shared_resources_can_coexist_but_exclusive_claims_cannot(self) -> None:
        shared = {"name": "python", "mode": "shared"}
        graph = build_conflict_graph(
            [
                self.contract("one", resources=[shared]),
                self.contract("two", resources=[shared]),
                self.contract("three", resources=[{"name": "python", "mode": "exclusive"}]),
            ]
        )
        self.assertEqual(graph.neighbors("one"), ("three",))
        self.assertEqual(graph.neighbors("two"), ("three",))
        self.assertEqual(graph.conflicts[0].kind, "resource")

    def test_duplicate_resource_names_fail_closed_before_comparison(self) -> None:
        duplicate_claims = [
            {"name": "python", "mode": "exclusive"},
            {"name": "python", "mode": "shared"},
        ]
        with self.assertRaisesRegex(ValueError, "unique resource names"):
            build_conflict_graph(
                [
                    self.contract("one", resources=duplicate_claims),
                    self.contract(
                        "two",
                        resources=[{"name": "python", "mode": "shared"}],
                    ),
                ]
            )

        with self.assertRaisesRegex(ValueError, "unique resource names"):
            TaskClaims(
                task_id="one",
                read_paths=(),
                exclusive_write_paths=(),
                generated_namespaces=(),
                resource_claims=(
                    ResourceClaim("python", "exclusive"),
                    ResourceClaim("python", "shared"),
                ),
                integration_class="parallel_frontier",
            )

    def test_graph_and_reservation_digests_are_replay_stable(self) -> None:
        contracts = [
            self.contract("b", writes=["src/b.py"]),
            self.contract("a", writes=["src/a.py"]),
        ]
        first = build_conflict_graph(contracts)
        second = build_conflict_graph(list(reversed(contracts)))
        self.assertEqual(first.graph_sha256, second.graph_sha256)
        self.assertEqual(first.tasks[0].task_id, "a")
        first_plan = reserve_conflict_free(first, ["b", "a"], max_parallel=1)
        second_plan = reserve_conflict_free(second, ["a", "b"], max_parallel=1)
        self.assertEqual(first_plan.plan_sha256, second_plan.plan_sha256)
        self.assertEqual(first_plan.reserved_task_ids, ("a",))
        self.assertEqual(first_plan.rejected_task_ids, ("b",))

    def test_reservation_reports_conflict_blockers_and_existing_leases(self) -> None:
        graph = build_conflict_graph(
            [
                self.contract("a", writes=["src/shared.py"]),
                self.contract("b", writes=["src/shared.py"]),
                self.contract("c", writes=["src/c.py"]),
            ]
        )
        plan = reserve_conflict_free(graph, already_reserved=["a"])
        by_id = {decision.task_id: decision for decision in plan.decisions}
        self.assertEqual(by_id["a"].reason, "already_reserved")
        self.assertEqual(by_id["b"].reason, "conflict")
        self.assertEqual(by_id["b"].blocked_by, ("a",))
        self.assertTrue(by_id["c"].reserved)

    def test_invalid_v2_claims_fail_closed_before_graph_creation(self) -> None:
        with self.assertRaisesRegex(ValueError, "claims are incomplete"):
            build_conflict_graph([{"task_id": "bad", "read_paths": []}])

    def test_legacy_contracts_use_scope_writes_deterministically(self) -> None:
        claims = TaskClaims.from_contract(
            {"id": "legacy", "scope": {"allowed_paths": ["src/z.py", "src/a.py"]}}
        )
        self.assertEqual(claims.exclusive_write_paths, ("src/a.py", "src/z.py"))
        self.assertTrue(claims.reservation_id)


if __name__ == "__main__":
    unittest.main()
