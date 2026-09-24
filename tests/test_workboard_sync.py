from __future__ import annotations

import unittest
from dataclasses import replace

from speculoos.task_metadata import task_contract_payload_sha256
from speculoos.workboard_sync import (
    WORKBOARD_SYNC_ACTION,
    WorkboardSyncPartialFailure,
    apply_workboard_card_sync,
    card_sync_operation_authorization_digest,
    idempotency_key,
    plan_workboard_card_sync,
)


class FakeWriter:
    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []
        self.updated: list[tuple[str, dict[str, object]]] = []

    def create_card(self, payload: dict[str, object]) -> str:
        self.created.append(payload)
        return f"card-{len(self.created)}"

    def update_card(self, card_id: str, payload: dict[str, object]) -> None:
        self.updated.append((card_id, payload))


class WorkboardSyncTests(unittest.TestCase):
    def contract(
        self,
        task_id: str,
        *,
        dependencies: list[str] | None = None,
        status: str = "planned",
        digest: str | None = None,
    ) -> dict[str, object]:
        contract = {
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
            "integration_class": "parallel_frontier",
        }
        contract["identity"] = {
            "contract_payload_sha256": digest or task_contract_payload_sha256(contract)
        }
        return contract

    def policy(self, plan, policy_digest: str = "b" * 64, operations=None):
        selected = operations if operations is not None else plan.operations
        return {
            "policy_digest": policy_digest,
            "allowed_actions": [WORKBOARD_SYNC_ACTION],
            "allowed_operation_digests": [
                card_sync_operation_authorization_digest(policy_digest, plan.plan_sha256, item)
                for item in selected
                if item.action in {"create", "update"}
            ],
        }

    def test_idempotency_key_binds_all_authority_inputs(self) -> None:
        base = idempotency_key(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            task_id="task",
            contract_sha256="a" * 64,
        )
        self.assertTrue(base.startswith("workboard-sync-"))
        self.assertNotEqual(
            base,
            idempotency_key(
                repo_slug="fr-meyer/speculoos",
                project_id="other",
                task_id="task",
                contract_sha256="a" * 64,
            ),
        )

    def test_plan_mirrors_dependencies_and_is_deterministic(self) -> None:
        contracts = [self.contract("child", dependencies=["parent"]), self.contract("parent")]
        first = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project", contracts=contracts
        )
        second = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project", contracts=list(reversed(contracts))
        )
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        child = next(operation for operation in first.operations if operation.spec.task_id == "child")
        self.assertEqual(child.action, "create")
        self.assertEqual(child.spec.parent_task_ids, ("parent",))
        self.assertEqual(child.spec.payload["status_authority"], "speculoos")
        self.assertFalse(first.dispatch_allowed)
        self.assertFalse(first.mutation_performed)

    def test_missing_current_drift_and_unmanaged_cards_are_reconciled(self) -> None:
        parent = self.contract("parent", status="completed")
        child = self.contract("child", dependencies=["parent"])
        parent_key = idempotency_key(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            task_id="parent",
            contract_sha256=task_contract_payload_sha256(parent),
        )
        child_key = idempotency_key(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            task_id="child",
            contract_sha256=task_contract_payload_sha256(child),
        )
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            contracts=[child, parent],
            observed_cards=[
                {"card_id": "card-parent", "idempotency_key": parent_key, "status": "planned"},
                {"card_id": "card-child", "idempotency_key": child_key, "parents": [], "status": "in_progress"},
                {"card_id": "card-unmanaged", "idempotency_key": "other-key"},
            ],
        )
        by_task = {operation.spec.task_id: operation for operation in plan.operations}
        self.assertEqual(by_task["parent"].action, "update")
        self.assertIn("status drift", by_task["parent"].reason)
        self.assertEqual(by_task["child"].action, "update")
        self.assertIn("dependency parents differ", by_task["child"].reason)
        self.assertEqual(plan.unmanaged_card_ids, ("card-unmanaged",))

    def test_apply_creates_parents_before_dependent_children(self) -> None:
        contracts = [self.contract("child", dependencies=["parent"]), self.contract("parent")]
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project", contracts=contracts,
        )
        self.assertEqual([item.spec.task_id for item in plan.operations], ["parent", "child"])

        class ParentCheckingWriter(FakeWriter):
            def create_card(self, payload: dict[str, object]) -> str:
                created_tasks = {item["task_id"] for item in self.created}
                if not set(payload["parent_task_ids"]).issubset(created_tasks):
                    raise RuntimeError("parent card is missing")
                return super().create_card(payload)

        writer = ParentCheckingWriter()
        result = apply_workboard_card_sync(
            plan, writer=writer, policy_authority=self.policy(plan), confirm=True,
        )
        self.assertEqual([item["task_id"] for item in writer.created], ["parent", "child"])
        self.assertEqual(result.created_card_ids, ("card-1", "card-2"))
        self.assertIsNone(result.indeterminate_operation)

    def test_duplicate_cards_block_sync(self) -> None:
        contract = self.contract("task")
        key = idempotency_key(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            task_id="task",
            contract_sha256=task_contract_payload_sha256(contract),
        )
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            contracts=[contract],
            observed_cards=[
                {"card_id": "card-a", "idempotency_key": key},
                {"card_id": "card-b", "idempotency_key": key},
            ],
        )
        self.assertTrue(plan.blocked)
        self.assertEqual(plan.operations[0].action, "duplicate")
        with self.assertRaisesRegex(RuntimeError, "duplicate"):
            apply_workboard_card_sync(
                plan,
                writer=FakeWriter(),
                policy_authority=self.policy(plan, "a" * 64),
                confirm=True,
            )

    def test_duplicate_unmanaged_keys_block_unrelated_sync(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate unmanaged"):
            plan_workboard_card_sync(
                repo_slug="fr-meyer/speculoos",
                project_id="project",
                contracts=[self.contract("task")],
                observed_cards=[
                    {"card_id": "unmanaged-a", "idempotency_key": "other-key"},
                    {"card_id": "unmanaged-b", "idempotency_key": "other-key"},
                ],
            )

    def test_apply_requires_policy_authority_and_confirmation(self) -> None:
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project", contracts=[self.contract("task")]
        )
        writer = FakeWriter()
        policy = self.policy(plan)
        with self.assertRaisesRegex(PermissionError, "confirmation"):
            apply_workboard_card_sync(plan, writer=writer, policy_authority=policy, confirm=False)
        with self.assertRaisesRegex(PermissionError, "policy authority"):
            apply_workboard_card_sync(
                plan,
                writer=writer,
                policy_authority={"policy_digest": "b" * 64, "allowed_actions": []},
                confirm=True,
            )
        result = apply_workboard_card_sync(plan, writer=writer, policy_authority=policy, confirm=True)
        self.assertEqual(result.created_card_ids, ("card-1",))
        self.assertEqual(result.updated_card_ids, ())
        self.assertTrue(result.mutation_performed)
        self.assertFalse(result.dispatch_performed)
        self.assertEqual(writer.created[0]["source_status"], "planned")

    def test_forged_digest_and_missing_dependency_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "not bound"):
            plan_workboard_card_sync(
                repo_slug="fr-meyer/speculoos",
                project_id="project",
                contracts=[self.contract("task", digest="a" * 64)],
            )
        with self.assertRaisesRegex(ValueError, "dependencies are missing"):
            plan_workboard_card_sync(
                repo_slug="fr-meyer/speculoos",
                project_id="project",
                contracts=[self.contract("child", dependencies=["missing"])],
            )
        with self.assertRaisesRegex(ValueError, "contains a cycle"):
            plan_workboard_card_sync(
                repo_slug="fr-meyer/speculoos",
                project_id="project",
                contracts=[
                    self.contract("a", dependencies=["b"]),
                    self.contract("b", dependencies=["a"]),
                ],
            )

    def test_exact_operation_authority_and_plan_integrity(self) -> None:
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            contracts=[self.contract("a"), self.contract("b")],
        )
        writer = FakeWriter()
        with self.assertRaisesRegex(PermissionError, "exact Workboard"):
            apply_workboard_card_sync(
                plan,
                writer=writer,
                policy_authority=self.policy(plan, operations=plan.operations[:1]),
                confirm=True,
            )
        self.assertEqual(writer.created, [])
        with self.assertRaisesRegex(RuntimeError, "plan integrity mismatch"):
            apply_workboard_card_sync(
                replace(plan, project_id="other"),
                writer=writer,
                policy_authority=self.policy(plan),
                confirm=True,
            )
        with self.assertRaisesRegex(RuntimeError, "must be no-write evidence"):
            apply_workboard_card_sync(
                replace(plan, mutation_performed=True),
                writer=writer,
                policy_authority=self.policy(plan),
                confirm=True,
            )
        self.assertEqual(writer.created, [])

    def test_noop_and_partial_writer_failure_report_truthful_mutation(self) -> None:
        contract = self.contract("task")
        key = idempotency_key(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            task_id="task",
            contract_sha256=task_contract_payload_sha256(contract),
        )
        noop = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            contracts=[contract],
            observed_cards=[{"card_id": "card-current", "idempotency_key": key, "status": "planned"}],
        )
        result = apply_workboard_card_sync(
            noop, writer=FakeWriter(), policy_authority=self.policy(noop), confirm=True
        )
        self.assertFalse(result.mutation_performed)

        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos",
            project_id="project",
            contracts=[self.contract("a"), self.contract("b")],
        )

        class FailingWriter(FakeWriter):
            def create_card(self, payload: dict[str, object]) -> str:
                card_id = super().create_card(payload)
                if len(self.created) == 2:
                    raise OSError("readback failed after write")
                return card_id

        writer = FailingWriter()
        with self.assertRaises(WorkboardSyncPartialFailure) as caught:
            apply_workboard_card_sync(
                plan, writer=writer, policy_authority=self.policy(plan), confirm=True
            )
        self.assertEqual(caught.exception.result.created_card_ids, ("card-1",))
        self.assertTrue(caught.exception.result.mutation_performed)
        self.assertEqual(caught.exception.result.indeterminate_operation.action, "create")
        self.assertEqual(caught.exception.result.indeterminate_operation.spec.task_id, "b")
        self.assertEqual(len(writer.created), 2)

    def test_writer_duplicate_card_id_is_indeterminate(self) -> None:
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project",
            contracts=[self.contract("a"), self.contract("b")],
        )

        class DuplicateWriter(FakeWriter):
            def create_card(self, payload: dict[str, object]) -> str:
                super().create_card(payload)
                return "same-card"

        writer = DuplicateWriter()
        with self.assertRaises(WorkboardSyncPartialFailure) as caught:
            apply_workboard_card_sync(plan, writer=writer, policy_authority=self.policy(plan), confirm=True)
        self.assertIn("duplicate card id", str(caught.exception.__cause__))
        self.assertEqual(caught.exception.result.created_card_ids, ("same-card",))
        self.assertEqual(caught.exception.result.indeterminate_operation.spec.task_id, "b")
        self.assertEqual(len(writer.created), 2)

    def test_writer_cannot_reuse_an_observed_card_id(self) -> None:
        contract_a = self.contract("a")
        contract_b = self.contract("b")
        key_b = idempotency_key(
            repo_slug="fr-meyer/speculoos", project_id="project", task_id="b",
            contract_sha256=task_contract_payload_sha256(contract_b),
        )
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project",
            contracts=[contract_a, contract_b],
            observed_cards=[{"card_id": "existing", "idempotency_key": key_b, "status": "planned"}],
        )

        class ReusingWriter(FakeWriter):
            def create_card(self, payload: dict[str, object]) -> str:
                super().create_card(payload)
                return "existing"

        with self.assertRaises(WorkboardSyncPartialFailure) as caught:
            apply_workboard_card_sync(
                plan, writer=ReusingWriter(), policy_authority=self.policy(plan), confirm=True
            )
        self.assertIn("duplicate card id", str(caught.exception.__cause__))
        self.assertEqual(caught.exception.result.created_card_ids, ())
        self.assertEqual(caught.exception.result.indeterminate_operation.spec.task_id, "a")

    def test_update_failure_identifies_indeterminate_operation(self) -> None:
        contract = self.contract("task")
        key = idempotency_key(
            repo_slug="fr-meyer/speculoos", project_id="project", task_id="task",
            contract_sha256=task_contract_payload_sha256(contract),
        )
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project", contracts=[contract],
            observed_cards=[{"card_id": "card-current", "idempotency_key": key, "status": "blocked"}],
        )

        class FailingUpdateWriter(FakeWriter):
            def update_card(self, card_id: str, payload: dict[str, object]) -> None:
                super().update_card(card_id, payload)
                raise OSError("readback failed after update")

        writer = FailingUpdateWriter()
        with self.assertRaises(WorkboardSyncPartialFailure) as caught:
            apply_workboard_card_sync(plan, writer=writer, policy_authority=self.policy(plan), confirm=True)
        self.assertEqual(caught.exception.result.updated_card_ids, ())
        self.assertEqual(caught.exception.result.indeterminate_operation.action, "update")
        self.assertEqual(caught.exception.result.indeterminate_operation.spec.task_id, "task")
        self.assertEqual(caught.exception.result.indeterminate_operation.card_ids, ("card-current",))
        self.assertEqual(len(writer.updated), 1)

    def test_duplicate_observed_card_identity_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "card ids must be unique"):
            plan_workboard_card_sync(
                repo_slug="fr-meyer/speculoos",
                project_id="project",
                contracts=[self.contract("task")],
                observed_cards=[
                    {"card_id": "same", "idempotency_key": "one"},
                    {"card_id": "same", "idempotency_key": "two"},
                ],
            )

    def test_invalid_contracts_and_writer_ids_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "contract digest"):
            plan_workboard_card_sync(
                repo_slug="fr-meyer/speculoos",
                project_id="project",
                contracts=[self.contract("task", digest="bad")],
            )
        plan = plan_workboard_card_sync(
            repo_slug="fr-meyer/speculoos", project_id="project", contracts=[self.contract("task")]
        )

        class UnsafeWriter(FakeWriter):
            def create_card(self, payload: dict[str, object]) -> str:
                return "/home/private"

        with self.assertRaises(WorkboardSyncPartialFailure) as caught:
            apply_workboard_card_sync(
                plan,
                writer=UnsafeWriter(),
                policy_authority=self.policy(plan, "c" * 64),
                confirm=True,
            )
        self.assertIn("unsafe card id", str(caught.exception.__cause__))
        self.assertTrue(caught.exception.result.mutation_performed)


if __name__ == "__main__":
    unittest.main()
