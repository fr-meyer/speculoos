from __future__ import annotations

import argparse
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from speculoos.validation import collect_validate


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ValidationTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / ".speculoos/manifest.yaml").write_text(
            "\n".join(
                [
                    "commit_identity:",
                    "  human_author:",
                    "    email: 26621962+fr-meyer@users.noreply.github.com",
                    "  co_authored_by:",
                    "    email: 285669409+mergeguez[bot]@users.noreply.github.com",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (repo / ".speculoos/actors.json").write_text(
            '{"defaults":{},"profiles":{},"branch_policies":['
            '{"name":"feature_to_dev","base_refs":["dev"],"head_patterns":["feature"],'
            '"auto_merge":{"enabled":true,"delete_branch_after_merge":true}}]}',
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        git(repo, "checkout", "-b", "feature")
        (repo / "feature.txt").write_text("feature\n", encoding="utf-8")
        git(repo, "add", "feature.txt")
        git(
            repo,
            "commit",
            "-m",
            "feature",
            "-m",
            "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>",
        )
        return repo

    def args(self, repo: Path, validations: list[str]) -> argparse.Namespace:
        return argparse.Namespace(
            repo=str(repo),
            base="dev",
            repo_slug=None,
            task="pr-004-example",
            validations=validations,
            json=True,
        )

    def write_merged_closeout_residue(self, repo: Path, pr: str = "11") -> None:
        task = f"pr-{pr}-pr-010-closeout-metadata"
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / f".speculoos/tasks/{task}.yaml").write_text(
            f"""id: {task}
title: Close PR 010 metadata
status: implementation
branch: speculoos/{task}
base_branch: dev
github:
  pull_request: {pr}
  project_item: PVTI_closeout
  project_status: In Progress
""",
            encoding="utf-8",
        )
        git(repo, "add", ".speculoos/tasks")
        git(
            repo,
            "commit",
            "-m",
            "record stale closeout residue",
            "-m",
            "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>",
        )
        git(
            repo,
            "commit",
            "--allow-empty",
            "-m",
            f"Merge pull request #{pr} from fr-meyer/speculoos/{task}",
            "-m",
            "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>",
        )

    def test_validate_passes_custom_checks_and_identity(self) -> None:
        report = collect_validate(self.args(self.make_repo(), ["python3 --version"]))
        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["custom_validation_1"], "passed")
        self.assertEqual(statuses["private_data_scan"], "passed")
        self.assertEqual(statuses["commit_identity_history"], "passed")

    def test_validate_prefers_remote_base_for_identity_history(self) -> None:
        repo = self.make_repo()
        git(repo, "checkout", "-b", "remote-base", "dev")
        (repo / "merged.txt").write_text("merged\n", encoding="utf-8")
        git(repo, "add", "merged.txt")
        git(repo, "commit", "-m", "pre-existing merged commit without trailer")
        git(repo, "update-ref", "refs/remotes/origin/dev", "HEAD")
        git(repo, "checkout", "-B", "feature", "refs/remotes/origin/dev")
        (repo / "feature-after-base.txt").write_text("feature\n", encoding="utf-8")
        git(repo, "add", "feature-after-base.txt")
        git(
            repo,
            "commit",
            "-m",
            "feature after remote base",
            "-m",
            "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>",
        )

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["commit_identity_history"], "passed")

    def test_validate_blocks_failed_custom_check(self) -> None:
        report = collect_validate(self.args(self.make_repo(), ["python3 -c 'raise SystemExit(7)'"]))
        self.assertEqual(report["status"], "blocked")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["custom_validation_1"], "failed")

    def test_validate_hydrates_commands_from_task_yaml(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Hydrated validation
documentation_impact:
  status: none
  rationale: Test-only task hydration fixture; no user-facing command change.
validation:
  - python3 --version
""",
            encoding="utf-8",
        )

        report = collect_validate(self.args(repo, []))

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["validation_source"], "task_metadata")
        self.assertEqual(report["facts"]["validation_count"], "1")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["task_metadata"], "passed")
        self.assertEqual(statuses["custom_validation_1"], "passed")

    def test_validate_blocks_task_wording_that_conflicts_with_dev_auto_merge(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/actors.json").write_text(
            '{"defaults":{},"profiles":{},"branch_policies":['
            '{"name":"feature_to_dev","base_refs":["dev"],"head_patterns":["feature"],'
            '"auto_merge":{"enabled":true,"delete_branch_after_merge":true}}]}',
            encoding="utf-8",
        )
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
branch: feature
base_branch: dev
branch_plan: publish and stop before merge
validation:
  - python3 --version
documentation_impact:
  status: none
  rationale: Delivery-policy validation fixture only.
""",
            encoding="utf-8",
        )

        report = collect_validate(self.args(repo, []))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("ambiguous stop-before-merge", " ".join(report["blockers"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["task_delivery_policy_alignment"], "blocked")

    def test_validate_explicit_commands_override_task_yaml(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Hydrated validation
documentation_impact:
  status: none
  rationale: Test-only CLI precedence fixture; no user-facing command change.
validation:
  - python3 -c 'raise SystemExit(9)'
""",
            encoding="utf-8",
        )

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["validation_source"], "cli")
        self.assertEqual(report["facts"]["validation_count"], "1")

    def test_validate_blocks_mismatched_task_metadata_id(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            "id: pr-999-other\nvalidation: [touch should-not-run]\n",
            encoding="utf-8",
        )

        report = collect_validate(self.args(repo, []))

        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("task metadata id mismatch" in blocker for blocker in report["blockers"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["task_metadata"], "failed")
        self.assertNotIn("custom_validation_1", statuses)
        self.assertFalse((repo / "should-not-run").exists())

    def test_commit_identity_checks_first_parent_only_for_backmerge(self) -> None:
        repo = self.make_repo()
        git(repo, "checkout", "dev")
        git(repo, "checkout", "-b", "main-hotfix")
        git(repo, "config", "user.name", "External Bot")
        git(repo, "config", "user.email", "bot@example.com")
        (repo / "hotfix.txt").write_text("hotfix\n", encoding="utf-8")
        git(repo, "add", "hotfix.txt")
        git(repo, "commit", "-m", "hotfix")

        git(repo, "checkout", "feature")
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        subprocess.run(
            ["git", "-C", str(repo), "merge", "--no-ff", "main-hotfix", "--no-commit"],
            check=True,
            stdout=subprocess.PIPE,
        )
        git(
            repo,
            "commit",
            "-m",
            "sync main hotfix",
            "-m",
            "Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>",
        )

        report = collect_validate(self.args(repo, ["python3 --version"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(report["status"], "ok")
        self.assertEqual(statuses["commit_identity_history"], "passed")

    def test_validate_blocks_merged_ordinary_closeout_residue(self) -> None:
        repo = self.make_repo()
        self.write_merged_closeout_residue(repo)

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "blocked")
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["metadata_closeout_residue"]["status"], "failed")
        self.assertIn("pr-11-pr-010-closeout-metadata#11=implementation", statuses["metadata_closeout_residue"]["detail"])
        self.assertTrue(any("mark them self_finalizing_closeout" in blocker for blocker in report["blockers"]))

    def test_validate_blocks_public_surface_changes_without_docs(self) -> None:
        repo = self.make_repo()
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "blocked")
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["documentation_sync"]["status"], "failed")
        self.assertIn("public Speculoos surface changes require README.md or docs/ updates", " ".join(report["blockers"]))

    def test_validate_passes_public_surface_changes_with_docs(self) -> None:
        repo = self.make_repo()
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")
        doc_path = repo / "docs" / "doc-gate.md"
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        doc_path.write_text("# Documentation Gate\n", encoding="utf-8")

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["documentation_sync"]["status"], "passed")

    def test_validate_allows_task_documentation_impact_none_with_rationale(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Internal validation tightening
documentation_impact:
  status: none
  rationale: Internal validation and PR packet enforcement only; no user-facing command contract changed.
""",
            encoding="utf-8",
        )
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["documentation_sync"]["status"], "passed")
        self.assertIn("Internal validation and PR packet enforcement only", statuses["documentation_sync"]["detail"])

    def test_validate_blocks_documentation_impact_none_without_rationale(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Internal validation tightening
documentation_impact:
  status: none
""",
            encoding="utf-8",
        )
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")

        report = collect_validate(self.args(repo, ["python3 --version"]))

        self.assertEqual(report["status"], "blocked")
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["documentation_sync"]["status"], "failed")
        self.assertIn("documentation_impact.status none requires documentation_impact.rationale", " ".join(report["blockers"]))

    def test_validate_warns_when_project_sync_pending_and_broker_exists(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/surfaces").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/tasks/pr-004-example.yaml").write_text(
            """id: pr-004-example
title: Project sync lint fixture
documentation_impact:
  status: none
  rationale: Test-only project sync metadata fixture; no user-facing docs changed.
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            "\n".join(
                [
                    "project_v2:",
                    "  number: 3",
                    "current_task:",
                    "  id: pr-042-example",
                    "  issue: 85",
                    "  pull_request: null",
                    "  project_item: null",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        with (
            mock.patch("speculoos.validation.broker_available", return_value=True),
            mock.patch("speculoos.validation.default_broker_command", return_value="/home/node/.openclaw/bin/mergeguez"),
        ):
            report = collect_validate(self.args(repo, ["python3 --version"]))
        self.assertEqual(report["status"], "ok")
        self.assertTrue(any("GitHub Project item appears unsynced" in warning for warning in report["warnings"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["github_project_sync_lint"], "warning")
