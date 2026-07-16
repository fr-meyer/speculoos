from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from speculoos.task_metadata import (
    hydrate_preflight_inputs,
    load_task_metadata,
    task_validation_commands,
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


if __name__ == "__main__":
    unittest.main()
