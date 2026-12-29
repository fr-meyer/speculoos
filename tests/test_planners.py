from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from speculoos.planners import (
    close_command,
    cockpit_plan_command,
    debrief_command,
    pr_sync_command,
    release_plan_command,
    start_command,
    surface_sync_command,
)
from speculoos.surfaces import broker_available, default_broker_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class BrokerCommandTests(unittest.TestCase):
    def test_default_uses_path_without_probing_a_host_wrapper(self) -> None:
        with (
            mock.patch("speculoos.surfaces.Path.exists", return_value=True) as exists,
            mock.patch("speculoos.surfaces.shutil.which", return_value=None) as which,
        ):
            self.assertEqual(default_broker_command(), "mergeguez")
            self.assertFalse(broker_available())
            which.assert_called_once_with("mergeguez")
            which.return_value = "/opt/example/bin/mergeguez"
            self.assertTrue(broker_available())
            exists.assert_not_called()

    def test_explicit_broker_path_does_not_fall_back_to_path_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            wrapper = Path(folder) / "custom broker"
            with mock.patch("speculoos.surfaces.shutil.which") as which:
                self.assertFalse(broker_available(wrapper.as_posix()))
                wrapper.touch(mode=0o700)
                self.assertTrue(broker_available(wrapper.as_posix()))
                which.assert_not_called()


class PlannerTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos/surfaces").mkdir(parents=True)
        (repo / ".speculoos/goal.md").write_text("# Goal\n", encoding="utf-8")
        (repo / ".speculoos/manifest.yaml").write_text("project: Test\n", encoding="utf-8")
        (repo / ".speculoos/actors.json").write_text(
            '{"defaults":{},"profiles":{},"branch_policies":['
            '{"name":"feature_to_dev","base_refs":["dev"],'
            '"head_patterns":["speculoos/pr-*"],'
            '"auto_merge":{"enabled":true,"delete_branch_after_merge":true}}]}',
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/github.yaml").write_text("surface: github\n", encoding="utf-8")
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text("surface: vibe\n", encoding="utf-8")
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def base_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "task": "pr-007-example",
            "branch": None,
            "title": "Example",
            "summary": "Example summary",
            "acceptance": ["done"],
            "write_paths": ["src/"],
            "validations": ["python3 --version"],
            "executor": "codex-only",
            "allowed_paths": ["src/"],
            "evidence_dir": "tmp/speculoos/runs/pr-007-example",
            "timeout_seconds": "1800",
            "merge_approval": "strict-user-api",
            "branch_plan": "feature branch",
            "private_data_scan": "required",
            "publish_authority": "approved",
            "issue": "1",
            "pr": "2",
            "project_item": "item",
            "project_item_unavailable": False,
            "vibe_task": "task",
            "close_merged_task": False,
            "sync_github_issue": False,
            "github_issue_state": "closed",
            "github_issue_state_reason": "completed",
            "broker_command": "/opt/example/bin/mergeguez",
            "broker_repo": "test",
            "release_tag": "v0.2.0",
            "release_source_branch": "dev",
            "release_target_branch": "main",
            "previous_tag": "v0.1.0",
            "version_policy": "SemVer",
            "release_notes_source": "RELEASE_NOTES.md",
            "merge_commit": None,
            "apply": False,
            "dry_run": True,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_planner(self, command, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = command(args)
        return exit_code, json.loads(stdout.getvalue())

    def write_active_task_metadata(self, repo: Path) -> None:
        task = "pr-120-plancha-closeout-sync"
        branch = "speculoos/pr-120-plancha-closeout-sync"
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/manifest.yaml").write_text(
            f"""schema_version: 0.1
project: Test
canonical_task: {task}
repository:
  base_branch: dev
  working_branch: {branch}
status:
  phase: implementation
  pret_a_coder: in_progress
surfaces:
  github_pull_request:
    status: open
    head_branch: {branch}
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            f"""surface: github
repository: fr-meyer/speculoos
project:
  number: 4
current_task:
  id: {task}
  issue: 119
  pull_request: 120
  project_item: PVTI_example
  pull_request_project_item: PVTI_example
  branch: {branch}
  status: In Progress
last_closeout_task:
  id: pr-116-v0-5-9-release-closeout
  pull_request: 116
  project_item: PVTI_closeout
  status: Done
pull_request: 120
notes:
  - PR #119-style closeout note must survive targeted metadata writes
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text(
            f"""surface: vibe-kanban
status: local-apply-adapter-available
task:
  status: inprogress
  id: null
  speculoos_task: {task}
  command: plancha-status
notes:
  - PR #112 local Vibe note must survive targeted metadata writes
""",
            encoding="utf-8",
        )
        (repo / f".speculoos/tasks/{task}.yaml").write_text(
            f"""id: {task}
title: Automate Plancha closeout sync
status: implementation
branch: {branch}
base_branch: dev
github:
  issue: 119
  pull_request: 120
  project_item: PVTI_example
  pull_request_project_item: PVTI_example
  project_status: In Progress
scope:
  - close active task metadata after merge
evidence:
  - branch created for test
  - PR #120 opened before closeout
""",
            encoding="utf-8",
        )

    def write_pr_sync_task_metadata(self, repo: Path) -> None:
        task = "pr-140-pr-project-metadata-helper"
        branch = "speculoos/pr-140-pr-project-metadata-helper"
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / ".speculoos/manifest.yaml").write_text(
            f"""schema_version: 0.1
project: Test
canonical_task: {task}
repository:
  base_branch: dev
  working_branch: {branch}
status:
  phase: implementation
  pret_a_coder: in_progress
review_policy:
  mergeguez_review:
    evidence_source: broker pr-state reviewers/reviews/checks normalized by
      review-evidence and merge-plan
surfaces:
  github_pull_request:
    status: none-active
    head_branch: {branch}
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            f"""surface: github
repository: fr-meyer/speculoos
project:
  number: 4
current_task:
  id: {task}
  issue: null
  pull_request: null
  project_item: null
  pull_request_project_item: null
  branch: {branch}
  status: In Progress
notes:
  - Default future merge actor is generic user_api, privately mapped outside the
    repository.
""",
            encoding="utf-8",
        )
        (repo / f".speculoos/tasks/{task}.yaml").write_text(
            f"""id: {task}
title: Add PR metadata helper
status: implementation
branch: {branch}
base_branch: dev
github:
  issue: null
  pull_request: null
  project_item: null
  pull_request_project_item: null
  project_status: In Progress
scope:
  - reduce the post-PR metadata sync dance
evidence:
  - branch created for test
""",
            encoding="utf-8",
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
        git(repo, "commit", "-m", "record stale closeout residue")
        git(repo, "commit", "--allow-empty", "-m", f"Merge pull request #{pr} from fr-meyer/speculoos/{task}")

    def test_start_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(start_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "start")
        self.assertIn("planned_actions", report)

    def test_cockpit_plan_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(cockpit_plan_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "cockpit-plan")
        self.assertEqual(report["facts"]["worker_execution"], "not-performed")
        self.assertFalse(report["executor_contract"]["worker_may_merge"])
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})

    def test_cockpit_plan_blocks_when_boundaries_are_missing(self) -> None:
        args = self.base_args(
            self.make_repo(),
            executor=None,
            allowed_paths=[],
            evidence_dir=None,
            validations=[],
            timeout_seconds=None,
            merge_approval=None,
        )
        exit_code, report = self.run_planner(cockpit_plan_command, args)
        self.assertEqual(exit_code, 1)
        self.assertIn("missing --executor", report["blockers"])
        self.assertIn("missing --allowed-path", report["blockers"])
        self.assertIn("missing --evidence-dir", report["blockers"])
        self.assertIn("missing --validation", report["blockers"])
        self.assertIn("missing positive --timeout-seconds", report["blockers"])
        self.assertIn("missing --merge-approval", report["blockers"])

    def test_surface_sync_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(surface_sync_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "surface-sync")
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})

    def test_surface_sync_close_merged_task_plans_without_writes(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=True,
            apply=False,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "surface-sync")
        self.assertFalse(report["applied"])
        self.assertEqual(report["facts"]["surface_sync_mode"], "close-merged-task")
        self.assertEqual(report["facts"]["write_mode"], "dry-run")
        self.assertEqual(report["changes"][0]["action"], "clear_active_task")
        self.assertIn("canonical_task: pr-120-plancha-closeout-sync", (repo / ".speculoos/manifest.yaml").read_text(encoding="utf-8"))

    def test_surface_sync_close_merged_task_applies_repo_metadata(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        manifest_path = repo / ".speculoos/manifest.yaml"
        manifest_path.write_text(
            manifest_path.read_text(encoding="utf-8").replace(
                "surfaces:\n",
                "current_task:\n"
                "  id: pr-120-plancha-closeout-sync\n"
                "  branch: speculoos/pr-120-plancha-closeout-sync\n"
                "surfaces:\n",
            ),
            encoding="utf-8",
        )
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "synced")
        self.assertTrue(report["applied"])
        manifest_text = (repo / ".speculoos/manifest.yaml").read_text(encoding="utf-8")
        self.assertIn("canonical_task: null", manifest_text)
        self.assertIn("current_task: null", manifest_text)
        github_text = (repo / ".speculoos/surfaces/github.yaml").read_text(encoding="utf-8")
        self.assertIn("current_task: null", github_text)
        self.assertIn("id: pr-116-v0-5-9-release-closeout", github_text)

    def test_surface_sync_close_merged_task_blocks_without_project_item_by_default(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        for path in [
            repo / ".speculoos/surfaces/github.yaml",
            repo / ".speculoos/tasks/pr-120-plancha-closeout-sync.yaml",
        ]:
            text = path.read_text(encoding="utf-8").replace("PVTI_example", "null")
            path.write_text(text, encoding="utf-8")
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=True,
            apply=False,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 1)
        self.assertIn("--project-item-unavailable", " ".join(report["blockers"]))
        check = next(check for check in report["checks"] if check["name"] == "closeout_project_item")
        self.assertEqual(check["status"], "blocked")

    def test_surface_sync_close_merged_task_allows_explicit_unavailable_project_item(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        task_path = repo / ".speculoos/tasks/pr-120-plancha-closeout-sync.yaml"
        for path in [repo / ".speculoos/surfaces/github.yaml", task_path]:
            text = path.read_text(encoding="utf-8").replace("PVTI_example", "null")
            path.write_text(text, encoding="utf-8")
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            project_item_unavailable=True,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "synced")
        self.assertTrue(report["applied"])
        self.assertEqual(report["facts"]["project_item_unavailable"], "true")
        self.assertIn("canonical_task: null", (repo / ".speculoos/manifest.yaml").read_text(encoding="utf-8"))
        task_text = task_path.read_text(encoding="utf-8")
        self.assertIn("status: merged", task_text)
        self.assertIn("project_item: null", task_text)
        self.assertIn("Project item unavailable; closeout recorded without ProjectV2 mutation", task_text)
        github_text = (repo / ".speculoos/surfaces/github.yaml").read_text(encoding="utf-8")
        self.assertNotIn("id: pr-120-plancha-closeout-sync", github_text)
        self.assertIn("pull_request: null", github_text)
        self.assertIn("status: idle", (repo / ".speculoos/surfaces/vibe-kanban.yaml").read_text(encoding="utf-8"))
        task_text = (repo / ".speculoos/tasks/pr-120-plancha-closeout-sync.yaml").read_text(encoding="utf-8")
        self.assertIn("status: merged", task_text)
        self.assertIn("project_status: Done", task_text)
        self.assertIn("merge_commit: " + "b" * 40, task_text)

    def test_surface_sync_close_merged_task_preserves_hash_references(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, _ = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertIn(
            "PR #119-style closeout note must survive targeted metadata writes",
            (repo / ".speculoos/surfaces/github.yaml").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "PR #112 local Vibe note must survive targeted metadata writes",
            (repo / ".speculoos/surfaces/vibe-kanban.yaml").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "PR #120 opened before closeout",
            (repo / ".speculoos/tasks/pr-120-plancha-closeout-sync.yaml").read_text(encoding="utf-8"),
        )

    def test_surface_sync_close_merged_task_clears_current_task_shape_without_legacy_task(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        vibe_path = repo / ".speculoos/surfaces/vibe-kanban.yaml"
        long_note = (
            "This deliberately long Ratelette Vibe note should stay on one line during targeted closeout writes "
            "because noisy wrapping makes metadata closeout reviews much harder than the semantic change requires."
        )
        vibe_path.write_text(
            f"""schema_version: 0.1
project: Ratelette
status: planned
current_task:
  id: pr-120-plancha-closeout-sync
  vibe_task_id: 018f4f6b-0000-7000-8000-000000000001
notes:
  - {long_note}
""",
            encoding="utf-8",
        )
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertTrue(report["applied"])
        vibe_text = vibe_path.read_text(encoding="utf-8")
        self.assertIn("current_task:\n  id: null\n  vibe_task_id: null\n", vibe_text)
        self.assertNotIn("\ntask:\n", vibe_text)
        self.assertIn(f"  - {long_note}\n", vibe_text)

    def test_surface_sync_close_merged_task_preserves_yaml_comments_and_flow_values(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        manifest_path = repo / ".speculoos/manifest.yaml"
        manifest_path.write_text(
            manifest_path.read_text(encoding="utf-8").replace(
                "repository:\n",
                "# retained manifest comment\nrepository:\n  preserved_flow: {owner: Franck, mode: local}\n",
            ),
            encoding="utf-8",
        )
        task_path = repo / ".speculoos/tasks/pr-120-plancha-closeout-sync.yaml"
        task_path.write_text(
            task_path.read_text(encoding="utf-8").replace(
                "scope:\n",
                "# retained task comment\nscope:\n",
            ),
            encoding="utf-8",
        )
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, _ = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        manifest_text = manifest_path.read_text(encoding="utf-8")
        self.assertIn("# retained manifest comment", manifest_text)
        self.assertIn("preserved_flow: {owner: Franck, mode: local}", manifest_text)
        self.assertIn("# retained task comment", task_path.read_text(encoding="utf-8"))

    def test_surface_sync_close_merged_task_preserves_pr132_style_wrapped_blocks(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        manifest_path = repo / ".speculoos/manifest.yaml"
        manifest_path.write_text(
            manifest_path.read_text(encoding="utf-8").replace(
                "surfaces:\n",
                """review_policy:
  mergeguez_review:
    evidence_source: broker pr-state reviewers/reviews/checks normalized by
      review-evidence and merge-plan
validation:
  private_data_check:
    status: passed
    command: /opt/example/workflow-tools/scripts/speculoos-loop validate --repo /srv/example/repositories/sample-project
    result: passed for PR-041 closeout; 179 tests, compileall, diff check, and repo-level Speculoos validation passed
surfaces:
""",
            ),
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            """surface: github
repository: fr-meyer/speculoos
project:
  number: 4
current_task:
  id: pr-120-plancha-closeout-sync
  issue: 119
  pull_request: 120
  project_item: PVTI_example
  pull_request_project_item: PVTI_example
  branch: speculoos/pr-120-plancha-closeout-sync
  status: In Progress
last_closeout_task:
  id: pr-116-v0-5-9-release-closeout
  pull_request: 116
  project_item: PVTI_closeout
  status: Done
pull_request: 120
notes:
  - Default future merge actor is generic user_api, privately mapped outside the
    repository.
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text(
            """surface: vibe-kanban
status: local-apply-adapter-available
current_task:
  id: pr-120-plancha-closeout-sync
  vibe_task_id: null
  status: local-implementation
notes:
  - Plancha task mapping is available as a dry-run CLI surface before a write
    adapter.
""",
            encoding="utf-8",
        )
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertTrue(report["applied"])
        manifest_text = manifest_path.read_text(encoding="utf-8")
        github_text = (repo / ".speculoos/surfaces/github.yaml").read_text(encoding="utf-8")
        vibe_text = (repo / ".speculoos/surfaces/vibe-kanban.yaml").read_text(encoding="utf-8")
        self.assertIn(
            "    evidence_source: broker pr-state reviewers/reviews/checks normalized by\n"
            "      review-evidence and merge-plan\n",
            manifest_text,
        )
        self.assertIn(
            "    command: /opt/example/workflow-tools/scripts/speculoos-loop validate --repo /srv/example/repositories/sample-project\n"
            "    result: passed for PR-041 closeout; 179 tests, compileall, diff check, and repo-level Speculoos validation passed\n",
            manifest_text,
        )
        self.assertIn(
            "  - Default future merge actor is generic user_api, privately mapped outside the\n"
            "    repository.\n",
            github_text,
        )
        self.assertIn("pull_request: null\n", github_text)
        self.assertIn(
            "  - Plancha task mapping is available as a dry-run CLI surface before a write\n"
            "    adapter.\n",
            vibe_text,
        )

    def test_surface_sync_close_merged_task_blocks_without_done_project(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="In Progress",
            github_issue_state="closed",
            dry_run=False,
            apply=True,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 1)
        self.assertIn("needs --github-project-status Done", " ".join(report["blockers"]))

    def test_surface_sync_close_merged_task_blocks_ambiguous_apply_dry_run(self) -> None:
        repo = self.make_repo()
        self.write_active_task_metadata(repo)
        args = self.base_args(
            repo,
            close_merged_task=True,
            task=None,
            pr=None,
            issue=None,
            project_item=None,
            merge_commit="b" * 40,
            github_project_status="Done",
            github_issue_state="closed",
            dry_run=True,
            apply=True,
        )

        exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 1)
        self.assertIn("cannot combine --apply and --dry-run", " ".join(report["blockers"]))

    def test_surface_sync_warns_when_project_item_missing(self) -> None:
        repo = self.make_repo()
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
        exit_code, report = self.run_planner(surface_sync_command, self.base_args(repo))
        self.assertEqual(exit_code, 0)
        self.assertTrue(any("GitHub Project item appears unsynced" in warning for warning in report["warnings"]))

    def test_surface_sync_reads_legacy_project_block(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            "\n".join(
                [
                    "project:",
                    "  number: 4",
                    "current_task:",
                    "  id: pr-044-example",
                    "  issue: 44",
                    "  pull_request: null",
                    "  project_item: PVTI_example",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        exit_code, report = self.run_planner(surface_sync_command, self.base_args(repo))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["github_surface.project_number"], "4")

    def test_surface_sync_can_add_issue_to_project_through_broker(self) -> None:
        repo = self.make_repo()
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
        args = self.base_args(
            repo,
            issue=None,
            pr=None,
            project_item=None,
            sync_github_project=True,
            github_project_number=None,
            github_project_status="In Progress",
            broker_command="/opt/example/bin/mergeguez",
            broker_repo="sample-project",
            dry_run=False,
        )
        with mock.patch("speculoos.planners.add_project_content") as add:
            add.return_value = (
                {
                    "project_number": 3,
                    "item_id": "PVTI_example",
                    "content_url": "https://github.com/example/sample-project/issues/85",
                    "status": "In Progress",
                },
                None,
            )
            exit_code, report = self.run_planner(surface_sync_command, args)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "synced")
        self.assertEqual(report["sync_results"][0]["item_id"], "PVTI_example")
        self.assertEqual(add.call_args.kwargs["content_kind"], "issue")
        self.assertEqual(add.call_args.kwargs["content_number"], "85")
        add.assert_called_once()

    def test_surface_sync_dry_run_does_not_add_issue_to_project(self) -> None:
        repo = self.make_repo()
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
        args = self.base_args(
            repo,
            issue=None,
            pr=None,
            project_item=None,
            sync_github_project=True,
            github_project_number=None,
            github_project_status="In Progress",
            broker_command="/opt/example/bin/mergeguez",
            broker_repo="sample-project",
            dry_run=True,
        )
        with mock.patch("speculoos.planners.add_project_content") as add:
            exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["dry_run"], "true")
        self.assertEqual(report["sync_results"], [])
        check = next(check for check in report["checks"] if check["name"] == "github_project_issue_sync")
        self.assertEqual(check["status"], "planned")
        credential_check = next(check for check in report["checks"] if check["name"] == "credential_boundary")
        self.assertEqual(credential_check["detail"], "dry-run; host-side broker not called")
        add.assert_not_called()

    def test_surface_sync_explicit_pr_overrides_recorded_issue(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            "\n".join(
                [
                    "project_v2:",
                    "  number: 4",
                    "current_task:",
                    "  id: pr-044-example",
                    "  issue: 44",
                    "  pull_request: null",
                    "  project_item: PVTI_issue",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        args = self.base_args(
            repo,
            issue=None,
            pr="45",
            project_item=None,
            sync_github_project=True,
            github_project_number=None,
            github_project_status="In Progress",
            broker_command="/opt/example/bin/mergeguez",
            broker_repo="speculoos",
            dry_run=False,
        )
        with mock.patch("speculoos.planners.add_project_content") as add:
            add.return_value = (
                {
                    "project_number": 4,
                    "item_id": "PVTI_pr",
                    "content_url": "https://github.com/fr-meyer/speculoos/pull/45",
                    "status": "In Progress",
                },
                None,
            )
            exit_code, report = self.run_planner(surface_sync_command, args)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["sync_results"][0]["kind"], "pr")
        self.assertEqual(report["sync_results"][0]["item_id"], "PVTI_pr")
        self.assertEqual(add.call_args.kwargs["content_kind"], "pr")
        self.assertEqual(add.call_args.kwargs["content_number"], "45")

    def test_surface_sync_dry_run_does_not_add_pr_to_project(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            "\n".join(
                [
                    "project_v2:",
                    "  number: 4",
                    "current_task:",
                    "  id: pr-044-example",
                    "  issue: 44",
                    "  pull_request: null",
                    "  project_item: PVTI_issue",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        args = self.base_args(
            repo,
            issue=None,
            pr="45",
            project_item=None,
            sync_github_project=True,
            github_project_number=None,
            github_project_status="In Progress",
            broker_command="/opt/example/bin/mergeguez",
            broker_repo="speculoos",
            dry_run=True,
        )
        with mock.patch("speculoos.planners.add_project_content") as add:
            exit_code, report = self.run_planner(surface_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["dry_run"], "true")
        self.assertEqual(report["sync_results"], [])
        check = next(check for check in report["checks"] if check["name"] == "github_project_pr_sync")
        self.assertEqual(check["status"], "planned")
        add.assert_not_called()

    def test_pr_sync_plans_without_writes_or_broker_call(self) -> None:
        repo = self.make_repo()
        self.write_pr_sync_task_metadata(repo)
        args = self.base_args(
            repo,
            task="pr-140-pr-project-metadata-helper",
            pr="140",
            branch="speculoos/pr-140-pr-project-metadata-helper",
            project_item=None,
            sync_github_project=True,
            github_project_number=None,
            github_project_status="In Progress",
            dry_run=True,
            apply=False,
        )
        with mock.patch("speculoos.planners.add_project_content") as add:
            exit_code, report = self.run_planner(pr_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "pr-sync")
        self.assertFalse(report["applied"])
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["dry_run"], "true")
        self.assertEqual(report["sync_results"], [])
        check = next(check for check in report["checks"] if check["name"] == "github_project_pr_sync")
        self.assertEqual(check["status"], "planned")
        add.assert_not_called()
        self.assertIn(
            "pull_request: null",
            (repo / ".speculoos/tasks/pr-140-pr-project-metadata-helper.yaml").read_text(encoding="utf-8"),
        )

    def test_pr_sync_applies_project_and_repo_metadata(self) -> None:
        repo = self.make_repo()
        self.write_pr_sync_task_metadata(repo)
        args = self.base_args(
            repo,
            task="pr-140-pr-project-metadata-helper",
            pr="140",
            branch="speculoos/pr-140-pr-project-metadata-helper",
            head_sha="a" * 40,
            project_item=None,
            sync_github_project=True,
            github_project_number=None,
            github_project_status="In Progress",
            dry_run=False,
            apply=True,
        )
        with mock.patch("speculoos.planners.add_project_content") as add:
            add.return_value = (
                {
                    "project_number": 4,
                    "item_id": "PVTI_pr_sync",
                    "content_url": "https://github.com/fr-meyer/speculoos/pull/140",
                    "status": "In Progress",
                },
                None,
            )
            exit_code, report = self.run_planner(pr_sync_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "synced")
        self.assertTrue(report["applied"])
        self.assertEqual(report["sync_results"][0]["item_id"], "PVTI_pr_sync")
        add.assert_called_once()
        self.assertEqual(add.call_args.kwargs["content_kind"], "pr")
        self.assertEqual(add.call_args.kwargs["content_number"], "140")
        task_text = (repo / ".speculoos/tasks/pr-140-pr-project-metadata-helper.yaml").read_text(encoding="utf-8")
        github_text = (repo / ".speculoos/surfaces/github.yaml").read_text(encoding="utf-8")
        manifest_text = (repo / ".speculoos/manifest.yaml").read_text(encoding="utf-8")
        self.assertIn("pull_request: 140", task_text)
        self.assertIn("project_item: PVTI_pr_sync", task_text)
        self.assertIn("head_sha: " + "a" * 40, task_text)
        self.assertIn("pull_request: 140", github_text)
        self.assertIn("pull_request_project_item: PVTI_pr_sync", github_text)
        self.assertIn("status: open", manifest_text)
        self.assertIn("phase: in_review", manifest_text)
        self.assertIn(
            "    evidence_source: broker pr-state reviewers/reviews/checks normalized by\n"
            "      review-evidence and merge-plan\n",
            manifest_text,
        )
        self.assertIn(
            "  - Default future merge actor is generic user_api, privately mapped outside the\n"
            "    repository.\n",
            github_text,
        )

    def test_pr_sync_blocks_mismatched_branch(self) -> None:
        repo = self.make_repo()
        self.write_pr_sync_task_metadata(repo)
        args = self.base_args(
            repo,
            task="pr-140-pr-project-metadata-helper",
            pr="140",
            branch="speculoos/wrong-branch",
            project_item="PVTI_known",
            sync_github_project=False,
            dry_run=False,
            apply=True,
        )

        exit_code, report = self.run_planner(pr_sync_command, args)

        self.assertEqual(exit_code, 1)
        self.assertIn("does not match --branch", " ".join(report["blockers"]))

    def test_close_blocks_without_pr(self) -> None:
        exit_code, report = self.run_planner(close_command, self.base_args(self.make_repo(), pr=None))
        self.assertEqual(report["command"], "close")
        self.assertEqual(exit_code, 1)
        self.assertIn("close needs --pr", report["blockers"])

    def test_close_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(close_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "close")
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})

    def test_close_can_update_issue_through_broker(self) -> None:
        args = self.base_args(
            self.make_repo(),
            sync_github_issue=True,
            issue="51",
            broker_repo="speculoos",
            dry_run=False,
        )
        with mock.patch("speculoos.planners.update_issue") as update:
            update.return_value = (
                {
                    "number": 51,
                    "title": "Example",
                    "state": "closed",
                    "html_url": "https://github.com/fr-meyer/speculoos/issues/51",
                },
                None,
            )
            exit_code, report = self.run_planner(close_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "synced")
        self.assertEqual(report["facts"]["dry_run"], "false")
        self.assertEqual(report["sync_results"][0]["kind"], "issue")
        update.assert_called_once_with(
            broker_command="/opt/example/bin/mergeguez",
            broker_repo="speculoos",
            issue_number="51",
            state="closed",
            state_reason="completed",
        )

    def test_close_sync_blocks_without_issue(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            "\n".join(
                [
                    "project:",
                    "  number: 4",
                    "current_task:",
                    "  id: pr-051-example",
                    "  issue: null",
                    "  pull_request: 52",
                    "  project_item: PVTI_example",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        args = self.base_args(repo, sync_github_issue=True, issue=None)

        with mock.patch("speculoos.planners.update_issue") as update:
            exit_code, report = self.run_planner(close_command, args)

        self.assertEqual(exit_code, 1)
        self.assertIn("close --sync-github-issue needs --issue", report["blockers"][0])
        update.assert_not_called()

    def test_close_sync_dry_run_does_not_update_issue(self) -> None:
        args = self.base_args(self.make_repo(), sync_github_issue=True, issue="51", dry_run=True)

        with mock.patch("speculoos.planners.update_issue") as update:
            exit_code, report = self.run_planner(close_command, args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["dry_run"], "true")
        self.assertIn("github_issue_update", {check["name"] for check in report["checks"]})
        credential_check = next(check for check in report["checks"] if check["name"] == "credential_boundary")
        self.assertEqual(credential_check["detail"], "dry-run; host-side broker not called")
        update.assert_not_called()

    def test_debrief_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(debrief_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "debrief")
        self.assertIn("planned_debrief_path", report["facts"])

    def test_release_plan_requires_tag(self) -> None:
        exit_code, report = self.run_planner(release_plan_command, self.base_args(self.make_repo(), release_tag=None))
        self.assertEqual(report["command"], "release-plan")
        self.assertEqual(exit_code, 1)
        self.assertIn("release-plan needs --release-tag", report["blockers"])

    def test_release_plan_plans_without_writes(self) -> None:
        exit_code, report = self.run_planner(release_plan_command, self.base_args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "release-plan")
        self.assertEqual(report["facts"]["release_tag"], "v0.2.0")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["metadata_closeout_residue"], "passed")

    def test_release_plan_blocks_merged_ordinary_closeout_residue(self) -> None:
        repo = self.make_repo()
        self.write_merged_closeout_residue(repo)

        exit_code, report = self.run_planner(release_plan_command, self.base_args(repo))

        self.assertEqual(exit_code, 1)
        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["metadata_closeout_residue"]["status"], "failed")
        self.assertTrue(any("mark them self_finalizing_closeout" in blocker for blocker in report["blockers"]))
