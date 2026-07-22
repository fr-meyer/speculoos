from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from speculoos.task_metadata import (
    canonical_payload_sha256,
    hydrate_preflight_inputs,
    load_task_metadata,
    task_contract_bytes,
    task_contract_payload_sha256,
    task_contract_sha256,
    task_validation_commands,
    validate_task_contract,
)


class TaskMetadataTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        (repo / ".speculoos/tasks").mkdir(parents=True)
        return repo

    def explicit_inputs(self, **overrides: object) -> dict[str, object]:
        values: dict[str, object] = {
            "branch": None,
            "title": None,
            "summary": None,
            "acceptance": [],
            "write_paths": [],
            "validations": [],
            "executor": None,
            "branch_plan": None,
            "private_data_scan": None,
            "publish_authority": None,
        }
        values.update(overrides)
        return values

    def task_contract(self) -> dict[str, object]:
        scope = {"allowed_paths": ["src/example.py", "tests/test_example.py"]}
        validation = ["python -m unittest tests.test_example -q"]
        dependencies = [{"episode_id": "prerequisite", "task_id": "pr-295-prerequisite"}]
        delivery_policy = {
            "mode": "inherit_branch_policy",
            "policy": "feature_to_dev",
            "target_branch": "dev",
        }
        payload: dict[str, object] = {
            "schema_version": "0.1",
            "kind": "ritournelle_task",
            "id": "pr-296-example",
            "project_id": "project-loop",
            "episode_id": "example",
            "status": "planned",
            "objective": "Build a bounded example.",
            "run_location": {
                "strategy": "new-worktree",
                "branch": "speculoos/pr-296-example",
            },
            "base_branch": "dev",
            "branch": "speculoos/pr-296-example",
            "acceptance_criteria": ["The example passes."],
            "dependencies": dependencies,
            "scope": scope,
            "validation": validation,
            "delivery_policy": delivery_policy,
            "source": {
                "head_sha": "a" * 40,
                "fresque": {
                    "path": ".speculoos/fresques/project-loop.yaml",
                    "blob_sha": "b" * 40,
                    "sha256": "c" * 64,
                },
                "feuilleton": {
                    "path": ".speculoos/feuilletons/project-loop.yaml",
                    "blob_sha": "d" * 40,
                    "sha256": "e" * 64,
                },
                "fresque_task_id": "pr-296-example",
                "feuilleton_episode_id": "example",
            },
            "identity": {
                "task_id": "pr-296-example",
                "base_branch": "dev",
                "head_branch": "speculoos/pr-296-example",
                "source_head_sha": "a" * 40,
                "dependencies_sha256": canonical_payload_sha256(dependencies),
                "scope_sha256": canonical_payload_sha256(scope),
                "validation_sha256": canonical_payload_sha256(validation),
                "delivery_policy_sha256": canonical_payload_sha256(delivery_policy),
            },
        }
        identity = payload["identity"]
        assert isinstance(identity, dict)
        identity["contract_payload_sha256"] = task_contract_payload_sha256(payload)
        return payload

    def test_load_rejects_unsafe_task_id_before_path_resolution(self) -> None:
        metadata = load_task_metadata(self.make_repo(), "../outside")

        self.assertFalse(metadata.exists)
        self.assertIsNone(metadata.path)
        self.assertIn("task id must be path-safe", metadata.errors[0])

    def test_load_blocks_task_id_mismatch(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks/pr-286-example.yaml").write_text(
            "id: pr-999-other\ntitle: Wrong task\n",
            encoding="utf-8",
        )

        metadata = load_task_metadata(repo, "pr-286-example")

        self.assertTrue(metadata.exists)
        self.assertIn("requested pr-286-example, found pr-999-other", metadata.errors[0])

    def test_load_requires_recorded_task_id(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks/pr-286-example.yaml").write_text(
            "title: Missing id\n",
            encoding="utf-8",
        )

        metadata = load_task_metadata(repo, "pr-286-example")

        self.assertEqual(metadata.errors, ("task metadata id is missing: pr-286-example.yaml",))

    def test_load_reports_sanitized_yaml_location_without_source_line(self) -> None:
        repo = self.make_repo()
        secret_source = "id: pr-286-example\nvalidation: [never-show-this-value\n"
        (repo / ".speculoos/tasks/pr-286-example.yaml").write_text(secret_source, encoding="utf-8")

        metadata = load_task_metadata(repo, "pr-286-example")

        self.assertIn("task metadata is not valid YAML: pr-286-example.yaml at line", metadata.errors[0])
        self.assertNotIn("never-show-this-value", metadata.errors[0])

    def test_load_refuses_task_metadata_symlink(self) -> None:
        repo = self.make_repo()
        outside = repo / "outside.yaml"
        outside.write_text("id: pr-286-example\n", encoding="utf-8")
        (repo / ".speculoos/tasks/pr-286-example.yaml").symlink_to(outside)

        metadata = load_task_metadata(repo, "pr-286-example")

        self.assertEqual(metadata.errors, ("task metadata file must not be a symlink: pr-286-example.yaml",))

    def test_hydrates_current_task_shape(self) -> None:
        payload = {
            "title": "Hydrated title",
            "scope": ["first bounded scope", "second bounded scope"],
            "acceptance": ["one", "two"],
            "write_paths": ["src/", "tests/"],
            "validation": ["python -m unittest", "git diff --check"],
            "executor": "codex",
            "branch": "speculoos/pr-286-example",
            "base_branch": "dev",
            "private_data_scan": "required",
            "publish_authority": "approved dev lane",
        }

        values, sources = hydrate_preflight_inputs(payload, **self.explicit_inputs())

        self.assertEqual(values["title"], "Hydrated title")
        self.assertEqual(values["summary"], "first bounded scope; second bounded scope")
        self.assertEqual(values["acceptance"], ["one", "two"])
        self.assertEqual(values["write_paths"], ["src/", "tests/"])
        self.assertEqual(values["validations"], ["python -m unittest", "git diff --check"])
        self.assertEqual(values["executor"], "codex-only")
        self.assertEqual(values["branch_plan"], "use task branch speculoos/pr-286-example from dev")
        self.assertTrue(all(source == "task_metadata" for source in sources.values()))

    def test_hydrates_legacy_chatindex_aliases(self) -> None:
        payload = {
            "title": "Legacy task",
            "objective": "Legacy objective",
            "acceptance_criteria": ["criterion"],
            "write_scope": {"allowed": ["retrieval/", "tests/"]},
            "validation_commands": ["python -m unittest"],
            "executor_lanes": {
                "codex_review": {"status": "required"},
                "cursor_worker": {"status": "not_used"},
            },
            "branch": "feat/legacy",
            "base_branch": "dev",
            "review": {"private_data_check": "required"},
            "authority": {"publish": "approved"},
        }

        values, _ = hydrate_preflight_inputs(payload, **self.explicit_inputs())

        self.assertEqual(values["summary"], "Legacy objective")
        self.assertEqual(values["acceptance"], ["criterion"])
        self.assertEqual(values["write_paths"], ["retrieval/", "tests/"])
        self.assertEqual(values["executor"], "codex-only")
        self.assertEqual(values["private_data_scan"], "task review private-data check: required")
        self.assertEqual(values["publish_authority"], "approved")

    def test_explicit_cli_inputs_override_task_metadata_as_a_set(self) -> None:
        payload = {
            "title": "Task title",
            "acceptance": ["task criterion"],
            "validation": ["task validation"],
        }

        values, sources = hydrate_preflight_inputs(
            payload,
            **self.explicit_inputs(
                title="CLI title",
                acceptance=["CLI criterion"],
                validations=["CLI validation"],
            ),
        )

        self.assertEqual(values["title"], "CLI title")
        self.assertEqual(values["acceptance"], ["CLI criterion"])
        self.assertEqual(values["validations"], ["CLI validation"])
        self.assertEqual(sources["title"], "cli")
        self.assertEqual(sources["acceptance"], "cli")
        self.assertEqual(sources["validations"], "cli")

    def test_validation_commands_support_nested_shape(self) -> None:
        self.assertEqual(
            task_validation_commands({"validation": {"commands": ["one", "two"]}}),
            ["one", "two"],
        )

    def test_ritournelle_task_contract_bytes_and_digest_are_stable(self) -> None:
        payload = self.task_contract()

        first = task_contract_bytes(payload)
        second = task_contract_bytes(payload)

        self.assertEqual(first, second)
        self.assertTrue(first.endswith(b"\n"))
        self.assertEqual(task_contract_sha256(payload), task_contract_sha256(payload))
        self.assertEqual(validate_task_contract(payload), ())

    def test_load_validates_ritournelle_contract_identity(self) -> None:
        repo = self.make_repo()
        payload = self.task_contract()
        payload["identity"]["scope_sha256"] = "0" * 64
        (repo / ".speculoos/tasks/pr-296-example.yaml").write_bytes(task_contract_bytes(payload))

        metadata = load_task_metadata(repo, "pr-296-example")

        self.assertTrue(metadata.exists)
        self.assertIn("identity.scope_sha256 does not match", " ".join(metadata.errors))

    def test_task_contract_requires_self_contained_run_location(self) -> None:
        payload = self.task_contract()
        payload["run_location"]["strategy"] = "unsupported"
        payload["run_location"]["branch"] = "speculoos/pr-999-drifted"
        payload["identity"]["contract_payload_sha256"] = task_contract_payload_sha256(
            payload
        )

        errors = " ".join(validate_task_contract(payload))

        self.assertIn("run_location.strategy", errors)
        self.assertIn("run_location.branch must match branch", errors)

    def test_task_contract_dependency_identity_is_bound(self) -> None:
        payload = self.task_contract()
        payload["dependencies"][0]["task_id"] = "pr-999-drifted"

        errors = " ".join(validate_task_contract(payload))

        self.assertIn("identity.dependencies_sha256 does not match", errors)

    def test_task_contract_rejects_invalid_or_self_dependency(self) -> None:
        payload = self.task_contract()
        payload["dependencies"] = [
            {"episode_id": "unsafe/path", "task_id": "pr-296-example"}
        ]
        payload["identity"]["dependencies_sha256"] = canonical_payload_sha256(
            payload["dependencies"]
        )

        errors = " ".join(validate_task_contract(payload))

        self.assertIn("episode_id must be a path-safe id", errors)
        self.assertIn("must not reference the task itself", errors)

    def test_task_contract_payload_identity_binds_objective_acceptance_and_source(self) -> None:
        mutations = {
            "objective": lambda payload: payload.__setitem__("objective", "Drifted objective."),
            "acceptance": lambda payload: payload.__setitem__(
                "acceptance_criteria", ["Drifted acceptance."]
            ),
            "source": lambda payload: payload["source"]["fresque"].__setitem__(
                "path", ".speculoos/fresques/other-project.yaml"
            ),
        }
        for label, mutate in mutations.items():
            with self.subTest(label=label):
                payload = self.task_contract()
                mutate(payload)
                errors = " ".join(validate_task_contract(payload))
                self.assertIn("identity.contract_payload_sha256 does not match", errors)

    def test_task_contract_rejects_parent_segments_even_at_path_end(self) -> None:
        payload = self.task_contract()
        payload["scope"] = {"allowed_paths": ["src/.."]}
        payload["identity"]["scope_sha256"] = canonical_payload_sha256(payload["scope"])
        payload["source"]["fresque"]["path"] = ".speculoos/fresques/.."
        payload["identity"]["contract_payload_sha256"] = task_contract_payload_sha256(payload)

        errors = " ".join(validate_task_contract(payload))

        self.assertIn("scope.allowed_paths must contain only repo-relative paths", errors)
        self.assertIn("source.fresque.path must be repo-relative", errors)

    def test_task_contract_rejects_dot_or_empty_path_segments(self) -> None:
        for unsafe in (
            "./src/example.py",
            "src/./example.py",
            "src//example.py",
            "src/example.py/",
            ".",
            " src/example.py",
        ):
            with self.subTest(unsafe=unsafe):
                payload = self.task_contract()
                payload["scope"] = {"allowed_paths": [unsafe]}
                payload["identity"]["scope_sha256"] = canonical_payload_sha256(
                    payload["scope"]
                )
                payload["identity"]["contract_payload_sha256"] = (
                    task_contract_payload_sha256(payload)
                )

                errors = " ".join(validate_task_contract(payload))

                self.assertIn(
                    "scope.allowed_paths must contain only repo-relative paths",
                    errors,
                )

    def test_task_contract_rejects_non_dev_delivery(self) -> None:
        payload = self.task_contract()
        payload["base_branch"] = "main"
        payload["delivery_policy"] = {
            "mode": "inherit_branch_policy",
            "policy": "dev_to_stable",
            "target_branch": "main",
        }

        errors = " ".join(validate_task_contract(payload))

        self.assertIn("base_branch must be dev", errors)
        self.assertIn("delivery_policy must bind feature_to_dev", errors)


if __name__ == "__main__":
    unittest.main()
