from __future__ import annotations

import unittest

from speculoos.task_metadata import task_contract_payload_sha256
from speculoos.workboard_surface import plan_workboard_surface, status_workboard_surface
from speculoos.surface_registry import stable_surface_key


class WorkboardSurfaceTests(unittest.TestCase):
    def contract(self, task_id: str, *, status: str = "planned", digest: str | None = None) -> dict[str, object]:
        contract = {"task_id": task_id, "status": status}
        contract["identity"] = {
            "contract_payload_sha256": digest or task_contract_payload_sha256(contract)
        }
        return contract

    def test_plan_is_no_write_and_speculoos_remains_authoritative(self) -> None:
        plan = plan_workboard_surface(
            project_id="project",
            contracts=[self.contract("b"), self.contract("a", status="completed")],
        )
        self.assertFalse(plan.mutation_performed)
        self.assertEqual(plan.authority, "speculoos")
        self.assertEqual(tuple(binding.task_id for binding in plan.bindings), ("a", "b"))
        self.assertEqual(plan.unmapped_task_ids, ("a", "b"))
        self.assertEqual(
            {item.action for item in plan.reconciliations},
            {"create_plan"},
        )

    def test_existing_card_identity_is_replaceable_and_status_drift_is_reported(self) -> None:
        task_id = "task"
        contract = self.contract(task_id)
        digest = task_contract_payload_sha256(contract)
        mapping_key = stable_surface_key(
            surface_name="workboard",
            project_id="project",
            task_id=task_id,
            contract_sha256=digest,
        )
        plan = plan_workboard_surface(
            project_id="project",
            contracts=[contract],
            existing_card_ids={mapping_key: "card-old"},
            observed_statuses={task_id: "in_progress"},
        )
        self.assertEqual(plan.mapped_task_ids, (task_id,))
        reconciliation = plan.reconciliations[0]
        self.assertEqual(reconciliation.action, "report_status_drift")
        self.assertEqual(reconciliation.source_status, "planned")
        self.assertEqual(reconciliation.observed_status, "in_progress")
        replacement = plan_workboard_surface(
            project_id="project",
            contracts=[contract],
            existing_card_ids={mapping_key: "card-new"},
        )
        self.assertEqual(plan.bindings[0].stable_key, replacement.bindings[0].stable_key)
        self.assertNotEqual(plan.bindings[0].replaceable_id, replacement.bindings[0].replaceable_id)

    def test_status_report_is_read_only_and_digest_stable(self) -> None:
        contracts = [self.contract("a"), self.contract("b")]
        first = plan_workboard_surface(project_id="project", contracts=contracts)
        second = plan_workboard_surface(project_id="project", contracts=list(reversed(contracts)))
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        report = status_workboard_surface(first)
        self.assertFalse(report["mutation_performed"])
        self.assertEqual(report["mapped_count"], 0)
        self.assertEqual(report["unmapped_count"], 2)
        self.assertEqual(report["reconciliation_counts"], {"create_plan": 2})

    def test_contract_digests_and_task_ids_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "digest is invalid"):
            plan_workboard_surface(project_id="project", contracts=[self.contract("a", digest="bad")])
        with self.assertRaisesRegex(ValueError, "unique task ids"):
            plan_workboard_surface(project_id="project", contracts=[self.contract("a"), self.contract("a")])
        with self.assertRaisesRegex(ValueError, "card id"):
            plan_workboard_surface(
                project_id="project",
                contracts=[self.contract("a")],
                existing_card_ids={"a": "/home/private"},
            )

    def test_forged_or_stale_contract_digest_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "not bound"):
            plan_workboard_surface(
                project_id="project", contracts=[self.contract("task", digest="a" * 64)]
            )
        changed = self.contract("task")
        changed["status"] = "completed"
        with self.assertRaisesRegex(ValueError, "not bound"):
            plan_workboard_surface(project_id="project", contracts=[changed])

    def test_duplicate_observed_card_identity_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "card ids must be unique"):
            plan_workboard_surface(
                project_id="project",
                contracts=[self.contract("a"), self.contract("b")],
                existing_card_ids={"a": "same-card", "b": "same-card"},
            )

    def test_observed_statuses_must_be_safe_ids(self) -> None:
        for status in ("/home/private", "token=secret", "in progress", "", "x" * 129):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "status must be a safe id"):
                plan_workboard_surface(
                    project_id="project", contracts=[self.contract("task")],
                    observed_statuses={"task": status},
                )
        with self.assertRaisesRegex(ValueError, "status must be a safe id"):
            plan_workboard_surface(
                project_id="project", contracts=[self.contract("task")],
                observed_statuses={"unknown": "/home/private"},
            )

    def test_no_sensitive_configuration_is_emitted(self) -> None:
        plan = plan_workboard_surface(project_id="project", contracts=[self.contract("a")])
        payload = str(plan.as_dict()).lower()
        self.assertNotIn("token", payload)
        self.assertNotIn("transcript", payload)
        self.assertNotIn("/home/", payload)


if __name__ == "__main__":
    unittest.main()
