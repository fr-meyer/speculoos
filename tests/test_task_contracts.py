from __future__ import annotations

import unittest

from speculoos.task_contracts import (
    TASK_CONTRACT_INTERFACE_VERSION,
    TASK_CONTRACT_SCHEMA_VERSION,
    normalize_parallel_task_contract,
    normalize_task_contract,
    validate_task_contract_claims,
)


class TaskContractTests(unittest.TestCase):
    def v2_contract(self) -> dict[str, object]:
        return {
            "task_id": "parallel-task-contract-v2",
            "episode_id": "parallel-task-contract-v2",
            "dependencies": [{"episode_id": "parallel-module-boundaries", "task_id": "parallel-module-boundaries-v1"}],
            "read_paths": ["src/speculoos/artifacts.py", "src/speculoos/task_metadata.py"],
            "exclusive_write_paths": ["src/speculoos/task_contracts.py"],
            "generated_namespaces": [".speculoos/task-contracts"],
            "resource_claims": [{"name": "task-contract-schema", "mode": "exclusive"}],
            "integration_class": "feature_to_dev",
        }

    def test_v2_claims_are_valid_and_versioned(self) -> None:
        payload = self.v2_contract()
        self.assertEqual(validate_task_contract_claims(payload), ())
        normalized = normalize_task_contract(payload)
        self.assertEqual(TASK_CONTRACT_INTERFACE_VERSION, "4")
        self.assertEqual(TASK_CONTRACT_SCHEMA_VERSION, "0.2")
        self.assertFalse(normalized.legacy)
        self.assertFalse(normalized.migration_required)
        self.assertEqual(normalized.payload["exclusive_write_paths"], ["src/speculoos/task_contracts.py"])

    def test_normalization_is_deterministic_and_deduplicates_claims(self) -> None:
        payload = self.v2_contract()
        payload["read_paths"] = ["src/speculoos/task_metadata.py", "src/speculoos/artifacts.py", "src/speculoos/artifacts.py"]
        first = normalize_task_contract(payload)
        second = normalize_task_contract(payload)
        self.assertEqual(first.normalized_sha256, second.normalized_sha256)
        self.assertEqual(first.payload["read_paths"], ["src/speculoos/artifacts.py", "src/speculoos/task_metadata.py"])

    def test_legacy_contracts_remain_readable_with_migration_marker(self) -> None:
        normalized = normalize_task_contract({"task_id": "legacy"})
        self.assertTrue(normalized.legacy)
        self.assertTrue(normalized.migration_required)
        self.assertEqual(validate_task_contract_claims({"task_id": "legacy"}), ())
        self.assertEqual(normalized.payload["integration_class"], "feature_to_dev")
        with self.assertRaisesRegex(ValueError, "explicit schema 0.2 claims"):
            normalize_parallel_task_contract({"task_id": "legacy"})

    def test_declared_v02_contract_cannot_omit_parallel_claims(self) -> None:
        errors = validate_task_contract_claims({"task_id": "v02", "schema_version": "0.2"})
        self.assertIn("task contract v0.2 claims are incomplete", " ".join(errors))

    def test_unknown_schema_version_is_rejected(self) -> None:
        errors = validate_task_contract_claims({"task_id": "future", "schema_version": "0.3"})
        self.assertIn("schema_version", errors[0])
        payload = self.v2_contract()
        payload["schema_version"] = "0.3"
        with self.assertRaisesRegex(ValueError, "schema_version is unsupported"):
            normalize_parallel_task_contract(payload)

    def test_v01_cannot_smuggle_v02_claims(self) -> None:
        payload = {"task_id": "legacy", "schema_version": "0.1", "read_paths": []}
        errors = validate_task_contract_claims(payload)
        self.assertIn("schema 0.1", errors[0])

    def test_partial_v2_claims_fail_with_explicit_migration_gate(self) -> None:
        errors = validate_task_contract_claims({"task_id": "partial", "read_paths": []})
        self.assertEqual(len(errors), 1)
        self.assertIn("claims are incomplete", errors[0])

    def test_invalid_claims_are_rejected(self) -> None:
        payload = self.v2_contract()
        payload["read_paths"] = ["../private"]
        payload["resource_claims"] = [{"name": "unsafe claim", "mode": "exclusive"}]
        payload["integration_class"] = "unknown"
        errors = validate_task_contract_claims(payload)
        self.assertTrue(any("read_paths" in error for error in errors))
        self.assertTrue(any("resource_claims" in error for error in errors))
        self.assertTrue(any("integration_class" in error for error in errors))

    def test_repo_paths_reject_controls_and_noncanonical_spellings(self) -> None:
        for unsafe_path in (
            "src/speculoos/unsafe\x00.py",
            "src/speculoos/unsafe\n.py",
            "src/speculoos/unsafe\r.py",
            "src//speculoos/task_contracts.py",
            "src/./speculoos/task_contracts.py",
            " src/speculoos/task_contracts.py",
        ):
            with self.subTest(unsafe_path=repr(unsafe_path)):
                payload = self.v2_contract()
                payload["read_paths"] = [unsafe_path]
                errors = validate_task_contract_claims(payload)
                self.assertTrue(any("read_paths" in error for error in errors))
                with self.assertRaisesRegex(ValueError, "read_paths"):
                    normalize_parallel_task_contract(payload)

    def test_duplicate_resource_names_are_rejected_before_scheduling(self) -> None:
        for modes in (("shared", "shared"), ("shared", "exclusive")):
            with self.subTest(modes=modes):
                payload = self.v2_contract()
                payload["resource_claims"] = [
                    {"name": "same-resource", "mode": modes[0]},
                    {"name": "same-resource", "mode": modes[1]},
                ]
                errors = validate_task_contract_claims(payload)
                self.assertTrue(
                    any("duplicates resource name: same-resource" in error for error in errors)
                )


if __name__ == "__main__":
    unittest.main()
