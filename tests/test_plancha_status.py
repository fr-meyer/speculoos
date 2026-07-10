from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.cli import main
from speculoos.plancha_status import collect_plancha_apply, collect_plancha_status, collect_plancha_task_plan


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


def blob(hex_value: str) -> bytes:
    return bytes.fromhex(hex_value)


class PlanchaStatusTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name) / "repo"
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def make_db(self, repo_path: Path | None = None) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db_path = Path(temp.name) / "vibe.sqlite"
        connection = sqlite3.connect(db_path)
        with connection:
            connection.executescript(
                """
                CREATE TABLE projects (
                  id BLOB PRIMARY KEY,
                  name TEXT,
                  remote_project_id BLOB,
                  created_at TEXT,
                  updated_at TEXT,
                  default_agent_working_dir TEXT
                );
                CREATE TABLE repos (
                  id BLOB PRIMARY KEY,
                  path TEXT UNIQUE,
                  name TEXT,
                  display_name TEXT,
                  created_at TEXT,
                  updated_at TEXT,
                  default_target_branch TEXT
                );
                CREATE TABLE project_repos (
                  id BLOB PRIMARY KEY,
                  project_id BLOB,
                  repo_id BLOB
                );
                CREATE TABLE tasks (
                  id BLOB PRIMARY KEY,
                  project_id BLOB,
                  title TEXT,
                  description TEXT,
                  status TEXT,
                  created_at TEXT,
                  updated_at TEXT,
                  parent_workspace_id BLOB
                );
                CREATE TABLE workspaces (
                  id BLOB PRIMARY KEY,
                  task_id BLOB,
                  container_ref TEXT,
                  branch TEXT NOT NULL,
                  created_at TEXT,
                  updated_at TEXT
                );
                CREATE TABLE sessions (
                  id BLOB PRIMARY KEY,
                  workspace_id BLOB,
                  executor TEXT,
                  created_at TEXT,
                  updated_at TEXT
                );
                CREATE TABLE execution_processes (
                  id BLOB PRIMARY KEY,
                  session_id BLOB,
                  executor_action TEXT,
                  status TEXT,
                  started_at TEXT
                );
                CREATE TABLE execution_process_logs (id BLOB PRIMARY KEY);
                CREATE TABLE execution_process_repo_states (id BLOB PRIMARY KEY);
                CREATE TABLE pull_requests (id TEXT PRIMARY KEY);
                CREATE TABLE merges (id BLOB PRIMARY KEY);
                """
            )
            project_id = blob("00000000000000000000000000000001")
            repo_id = blob("00000000000000000000000000000002")
            task_done = blob("00000000000000000000000000000003")
            task_todo = blob("00000000000000000000000000000004")
            workspace_id = blob("00000000000000000000000000000005")
            session_id = blob("00000000000000000000000000000006")
            path = str(repo_path or Path("/tmp/other-repo"))
            connection.execute(
                "INSERT INTO projects VALUES (?, ?, NULL, ?, ?, ?)",
                (project_id, "Test Plancha", "2026-06-25T00:00:00Z", "2026-06-25T00:01:00Z", ""),
            )
            connection.execute(
                "INSERT INTO repos VALUES (?, ?, ?, ?, ?, ?, ?)",
                (repo_id, path, "test-repo", "Test Repo", "2026-06-25T00:00:00Z", "2026-06-25T00:01:00Z", "dev"),
            )
            connection.execute(
                "INSERT INTO project_repos VALUES (?, ?, ?)",
                (blob("00000000000000000000000000000007"), project_id, repo_id),
            )
            connection.execute(
                "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (task_done, project_id, "Done task", "private details omitted", "done", "now", "now"),
            )
            connection.execute(
                "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (task_todo, project_id, "Todo task", "private details omitted", "todo", "now", "now"),
            )
            connection.execute(
                "INSERT INTO workspaces VALUES (?, ?, ?, ?, ?, ?)",
                (workspace_id, task_done, "local", "feature/test", "now", "now"),
            )
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
                (session_id, workspace_id, "codex", "now", "now"),
            )
            connection.execute(
                "INSERT INTO execution_processes VALUES (?, ?, ?, ?, ?)",
                (blob("00000000000000000000000000000008"), session_id, "codingagent", "completed", "now"),
            )
        connection.close()
        return db_path

    def write_speculoos_metadata(
        self,
        repo: Path,
        *,
        task: str = "pr-112-plancha-status-readback",
        title: str = "Show Plancha status readback and drift",
        task_status: str = "local-implementation",
        branch: str = "speculoos/pr-112-plancha-status-readback",
        pull_request: str = "112",
        vibe_task_id: str | None = None,
    ) -> None:
        speculoos_dir = repo / ".speculoos"
        (speculoos_dir / "tasks").mkdir(parents=True)
        (speculoos_dir / "surfaces").mkdir(parents=True)
        (speculoos_dir / "manifest.yaml").write_text(
            f"""schema_version: 0.1
project: Test Plancha
canonical_task: {task}
repository:
  base_branch: dev
  working_branch: {branch}
status:
  phase: plancha-status-readback
  pret_a_coder: in_progress
""",
            encoding="utf-8",
        )
        (speculoos_dir / "surfaces" / "github.yaml").write_text(
            f"""schema_version: 0.1
repository:
  slug: fr-meyer/speculoos
project_v2:
  number: 4
current_task:
  id: {task}
  issue: null
  pull_request: {pull_request}
  project_item: null
  branch: {branch}
  status: local-implementation
""",
            encoding="utf-8",
        )
        vibe_id = vibe_task_id or "null"
        (speculoos_dir / "surfaces" / "vibe-kanban.yaml").write_text(
            f"""schema_version: 0.1
status: local-apply-adapter-available
current_task:
  id: {task}
  vibe_task_id: {vibe_id}
  status: local-implementation
""",
            encoding="utf-8",
        )
        (speculoos_dir / "tasks" / f"{task}.yaml").write_text(
            f"""id: {task}
title: {title}
status: {task_status}
branch: {branch}
base_branch: dev
github:
  issue: null
  pull_request: {pull_request}
  project_item: null
  project_status: In Progress
""",
            encoding="utf-8",
        )

    def write_idle_metadata_with_completed_task_history(self, repo: Path) -> None:
        speculoos_dir = repo / ".speculoos"
        (speculoos_dir / "tasks").mkdir(parents=True)
        (speculoos_dir / "surfaces").mkdir(parents=True)
        (speculoos_dir / "manifest.yaml").write_text(
            """schema_version: 0.1
project: Test Plancha
canonical_task: null
repository:
  base_branch: dev
  working_branch: null
status:
  phase: idle
  pret_a_coder: idle
""",
            encoding="utf-8",
        )
        (speculoos_dir / "surfaces" / "github.yaml").write_text(
            """schema_version: 0.1
repository:
  slug: fr-meyer/speculoos
project_v2:
  number: 4
current_task: null
last_closeout_task:
  id: pr-129-closeout-plancha-usability
  pull_request: 129
  project_item: PVTI_closeout
  status: Done
pull_request: null
""",
            encoding="utf-8",
        )
        (speculoos_dir / "surfaces" / "vibe-kanban.yaml").write_text(
            """schema_version: 0.1
status: local-apply-adapter-available
task:
  status: idle
  id: null
  speculoos_task: null
  command: null
""",
            encoding="utf-8",
        )
        (speculoos_dir / "tasks" / "pr-129-closeout-plancha-usability.yaml").write_text(
            """id: pr-129-closeout-plancha-usability
title: Fix closeout current_task handling and Plancha operator status
status: merged
branch: speculoos/pr-129-closeout-plancha-usability
base_branch: dev
github:
  pull_request: 129
  project_item: PVTI_closeout
  project_status: Done
  merge_commit: 1111111111111111111111111111111111111111
""",
            encoding="utf-8",
        )
        (speculoos_dir / "tasks" / "pr-131-plancha-operator-polish-v2.yaml").write_text(
            """id: pr-131-plancha-operator-polish-v2
title: Plancha operator polish v2
status: merged
branch: speculoos/pr-131-plancha-operator-polish-v2
base_branch: dev
github:
  pull_request: 131
  project_item: PVTI_feature
  project_status: Done
  merge_commit: 2222222222222222222222222222222222222222
""",
            encoding="utf-8",
        )

    def insert_plancha_task(
        self,
        db_path: Path,
        *,
        task: str = "pr-112-plancha-status-readback",
        title: str = "Show Plancha status readback and drift",
        branch: str = "speculoos/pr-112-plancha-status-readback",
        pull_request: str = "112",
        status: str = "inreview",
    ) -> str:
        task_id = blob("00000000000000000000000000000009")
        description = f"Speculoos task: {task}\n\nBranch: {branch}\nGitHub PR: {pull_request}\n"
        connection = sqlite3.connect(db_path)
        with connection:
            connection.execute(
                "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (task_id, blob("00000000000000000000000000000001"), title, description, status, "now", "now"),
            )
        connection.close()
        return "00000000-0000-0000-0000-000000000009"

    def test_collect_plancha_status_reads_local_vibe_db_without_writes(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["vibe_db_exists"], "true")
        self.assertEqual(report["facts"]["count.projects"], "1")
        self.assertEqual(report["facts"]["tasks.status.done"], "1")
        self.assertEqual(report["facts"]["tasks.status.todo"], "1")
        self.assertEqual(report["facts"]["selected.project_name"], "Test Plancha")
        self.assertEqual(report["facts"]["selected.default_target_branch"], "dev")
        self.assertEqual(report["facts"]["selected.count.workspaces"], "1")
        self.assertEqual(report["mapping"]["task_status"], "vibe.tasks.status")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["vibe_db_read_only"], "passed")
        self.assertEqual(statuses["write_boundary"], "passed")

    def test_collect_plancha_status_reports_task_readback_and_missing_vibe_pointer(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(repo)
        local_task_id = self.insert_plancha_task(db_path)

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["readback"]["speculoos"]["task"], "pr-112-plancha-status-readback")
        self.assertEqual(report["readback"]["github"]["pull_request"], "112")
        self.assertEqual(report["readback"]["local_vibe"]["id"], local_task_id)
        self.assertEqual(report["readback"]["local_vibe"]["status"], "inreview")
        self.assertEqual(report["facts"]["readback.local_vibe.task.description_pull_request"], "112")
        drift_codes = {item["code"] for item in report["readback"]["drift"]}
        self.assertEqual(drift_codes, {"metadata_missing_vibe_task_id"})
        self.assertEqual(report["operator"]["active_task"]["id"], "pr-112-plancha-status-readback")
        self.assertEqual(report["operator"]["drift"]["status"], "warning")
        self.assertEqual(report["operator"]["drift"]["count"], 1)
        self.assertTrue(report["operator"]["stale_surface"]["stale"])
        self.assertIn("commit its id only if this task intentionally tracks local Vibe", report["operator"]["safe_next_action"])
        self.assertTrue(any("committed Vibe metadata has no vibe_task_id" in warning for warning in report["warnings"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["readback"], "passed")

    def test_collect_plancha_status_treats_expected_no_local_vibe_row_as_operator_note(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(repo)

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertIsNone(report["readback"]["local_vibe"])
        drift_codes = {item["code"] for item in report["readback"]["drift"]}
        self.assertNotIn("missing_local_vibe_task", drift_codes)
        self.assertEqual(report["operator"]["drift"]["status"], "none")
        self.assertFalse(report["operator"]["stale_surface"]["stale"])
        self.assertIn("local Vibe row is optional", report["operator"]["safe_next_action"])
        readback_notes = report["readback"].get("operator_notes") or []
        operator_notes = report["operator"].get("notes") or []
        self.assertTrue(readback_notes)
        self.assertEqual(operator_notes, readback_notes)
        self.assertIn("no local Vibe task row is recorded", operator_notes[0])
        self.assertFalse(any("Plancha drift" in warning for warning in report["warnings"]))

    def test_collect_plancha_status_warns_when_committed_vibe_task_id_is_missing(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(repo)
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text(
            """schema_version: 0.1
status: local-apply-adapter-available
current_task:
  speculoos_task: pr-112-plancha-status-readback
  vibe_task_id: 11111111-1111-1111-1111-111111111111
  status: inreview
""",
            encoding="utf-8",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        drift_codes = {item["code"] for item in report["readback"]["drift"]}
        self.assertIn("missing_expected_local_vibe_task", drift_codes)
        self.assertEqual(report["operator"]["drift"]["status"], "warning")
        self.assertIn("clear the stale vibe_task_id", report["operator"]["safe_next_action"])
        self.assertTrue(any("committed Vibe task id" in warning for warning in report["warnings"]))

    def test_collect_plancha_status_demotes_http_probe_when_sqlite_readback_is_healthy(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)

        with patch(
            "speculoos.plancha_status._probe_service",
            return_value=(
                {
                    "service_url": "http://127.0.0.1:40141",
                    "http.root.status": "unreachable",
                    "http.api.kind": "URLError",
                },
                ["local Vibe HTTP root probe returned unreachable"],
                {"root": "unreachable", "api_kind": "URLError"},
            ),
        ):
            report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=True)

        statuses = {check["name"]: check for check in report["checks"]}
        self.assertEqual(statuses["service_probe"]["status"], "info")
        self.assertIn("SQLite readback healthy", statuses["service_probe"]["detail"])
        self.assertFalse(any("local Vibe HTTP root probe" in warning for warning in report["warnings"]))
        self.assertIn("local Vibe HTTP root probe returned unreachable", report["operator"]["notes"])

    def test_plancha_status_text_leads_with_operator_summary(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(
                [
                    "plancha-status",
                    "--repo",
                    str(repo),
                    "--db",
                    str(db_path),
                    "--no-service-probe",
                ]
            )

        self.assertEqual(exit_code, 0)
        lines = stdout.getvalue().splitlines()
        self.assertEqual(lines[0], "operator.active_task: none")
        self.assertIn("operator.safe_next_action: no active task; safe to start the next task", lines)

    def test_plancha_status_text_operator_only_skips_detailed_report(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(
                [
                    "plancha-status",
                    "--repo",
                    str(repo),
                    "--db",
                    str(db_path),
                    "--no-service-probe",
                    "--operator-only",
                ]
            )

        self.assertEqual(exit_code, 0)
        lines = stdout.getvalue().splitlines()
        self.assertEqual(lines[0], "operator.active_task: none")
        self.assertIn("operator.safe_next_action: no active task; safe to start the next task", lines)
        self.assertFalse(any(line.startswith("command:") for line in lines))

    def test_collect_plancha_status_idle_prefers_latest_completed_task(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_idle_metadata_with_completed_task_history(repo)

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertIsNone(report["operator"]["active_task"]["id"])
        self.assertEqual(report["readback"]["last_completed_task"]["id"], "pr-131-plancha-operator-polish-v2")
        self.assertEqual(report["operator"]["last_completed_task"]["id"], "pr-131-plancha-operator-polish-v2")
        self.assertEqual(report["operator"]["last_closeout_task"]["id"], "pr-129-closeout-plancha-usability")
        self.assertIn(
            "last completed task is pr-131-plancha-operator-polish-v2",
            report["operator"]["safe_next_action"],
        )
        self.assertNotIn("last closeout is pr-129-closeout-plancha-usability", report["operator"]["safe_next_action"])
        self.assertEqual(
            report["facts"]["readback.last_completed_task.id"],
            "pr-131-plancha-operator-polish-v2",
        )
        self.assertEqual(
            report["facts"]["readback.last_metadata_closeout.id"],
            "pr-129-closeout-plancha-usability",
        )

    def test_collect_plancha_status_treats_closeout_word_feature_as_completed_task(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_idle_metadata_with_completed_task_history(repo)
        task_path = repo / ".speculoos" / "tasks" / "pr-133-yaml-rewrap-plancha-idle.yaml"
        task_path.write_text(
            """id: pr-133-yaml-rewrap-plancha-idle
title: Preserve closeout YAML blocks and clarify Plancha idle status
status: merged
branch: speculoos/pr-133-yaml-rewrap-plancha-idle
base_branch: dev
github:
  pull_request: 133
  project_item: PVTI_feature_133
  project_status: Done
  merge_commit: 3333333333333333333333333333333333333333
""",
            encoding="utf-8",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["readback"]["last_completed_task"]["id"], "pr-133-yaml-rewrap-plancha-idle")
        self.assertEqual(report["operator"]["last_completed_task"]["id"], "pr-133-yaml-rewrap-plancha-idle")
        self.assertEqual(report["operator"]["last_closeout_task"]["id"], "pr-129-closeout-plancha-usability")
        self.assertIn("last completed task is pr-133-yaml-rewrap-plancha-idle", report["operator"]["safe_next_action"])

    def test_plancha_status_text_reports_completed_task_and_metadata_closeout_separately(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_idle_metadata_with_completed_task_history(repo)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(
                [
                    "plancha-status",
                    "--repo",
                    str(repo),
                    "--db",
                    str(db_path),
                    "--no-service-probe",
                    "--operator-only",
                ]
            )

        self.assertEqual(exit_code, 0)
        lines = stdout.getvalue().splitlines()
        self.assertIn("operator.last_completed_task: pr-131-plancha-operator-polish-v2", lines)
        self.assertIn("operator.last_metadata_closeout: pr-129-closeout-plancha-usability", lines)
        self.assertIn(
            "operator.safe_next_action: no active task; last completed task is pr-131-plancha-operator-polish-v2; safe to start the next task",
            lines,
        )

    def test_collect_plancha_status_prefers_newest_self_finalizing_metadata_closeout(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_idle_metadata_with_completed_task_history(repo)
        (repo / ".speculoos/tasks/pr-135-pr-131-closeout-metadata.yaml").write_text(
            """id: pr-135-pr-131-closeout-metadata
title: Close PR 131 metadata
status: self_finalizing_closeout
branch: speculoos/pr-135-pr-131-closeout-metadata
base_branch: dev
github:
  pull_request: 135
  project_item: PVTI_closeout_135
  project_status: Done
  merge_commit: 3333333333333333333333333333333333333333
""",
            encoding="utf-8",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["operator"]["last_metadata_closeout"]["id"], "pr-135-pr-131-closeout-metadata")
        self.assertEqual(report["operator"]["last_closeout_task"]["id"], "pr-135-pr-131-closeout-metadata")
        self.assertEqual(report["readback"]["last_metadata_closeout"]["status"], "self_finalizing_closeout")
        self.assertEqual(report["facts"]["readback.last_metadata_closeout.id"], "pr-135-pr-131-closeout-metadata")
        self.assertEqual(report["facts"]["readback.last_closeout_task.id"], "pr-135-pr-131-closeout-metadata")

    def test_collect_plancha_status_warns_on_local_task_readback_drift(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(repo)
        self.insert_plancha_task(
            db_path,
            title="Different local title",
            branch="speculoos/wrong-branch",
            pull_request="999",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        drift_codes = {item["code"] for item in report["readback"]["drift"]}
        self.assertIn("task_title_mismatch", drift_codes)
        self.assertIn("task_branch_mismatch", drift_codes)
        self.assertIn("github_pr_mismatch", drift_codes)
        self.assertIn("metadata_missing_vibe_task_id", drift_codes)

    def test_collect_plancha_status_reports_cross_surface_drift_categories(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(repo, pull_request="120")
        (repo / ".speculoos/surfaces/github.yaml").write_text(
            """schema_version: 0.1
repository:
  slug: fr-meyer/speculoos
project_v2:
  number: 4
current_task:
  id: pr-999-other-task
  issue: 117
  pull_request: 121
  project_item: PVTI_example
  branch: speculoos/pr-999-other-task
  status: merged
  project_status: Done
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text(
            """schema_version: 0.1
status: local-apply-adapter-available
current_task:
  speculoos_task: pr-998-vibe-other-task
  vibe_task_id: null
  status: done
""",
            encoding="utf-8",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        drift_codes = {item["code"] for item in report["readback"]["drift"]}
        self.assertIn("github_task_identity_mismatch", drift_codes)
        self.assertIn("vibe_metadata_task_mismatch", drift_codes)
        self.assertIn("github_surface_pr_mismatch", drift_codes)
        self.assertIn("github_project_status_mismatch", drift_codes)
        self.assertIn("terminal_task_still_active", drift_codes)

    def test_collect_plancha_status_demotes_merged_closeout_from_current_task(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(
            repo,
            task="pr-116-v0-5-9-release-closeout",
            title="Close v0.5.9 release metadata",
            task_status="merged",
            branch="speculoos/pr-116-v0-5-9-release-closeout",
            pull_request="116",
        )
        task_path = repo / ".speculoos/tasks/pr-116-v0-5-9-release-closeout.yaml"
        task_path.write_text(
            task_path.read_text(encoding="utf-8").replace("project_status: In Progress", "project_status: Done"),
            encoding="utf-8",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertIsNone(report["readback"]["speculoos"]["task"])
        self.assertIsNone(report["readback"]["github"]["current_task"])
        self.assertEqual(report["readback"]["last_closeout_task"]["id"], "pr-116-v0-5-9-release-closeout")
        self.assertEqual(report["readback"]["last_closeout_task"]["status"], "merged")
        self.assertEqual(report["readback"]["last_closeout_task"]["project_status"], "Done")
        self.assertEqual(report["readback"]["last_closeout_task"]["pull_request"], "116")
        drift_codes = {item["code"] for item in report["readback"]["drift"]}
        self.assertNotIn("missing_local_vibe_task", drift_codes)
        self.assertNotIn("readback.github.current_task", report["facts"])
        self.assertEqual(
            report["facts"]["readback.last_closeout_task.id"],
            "pr-116-v0-5-9-release-closeout",
        )

    def test_collect_plancha_status_demotes_clean_base_closeout_residue(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        self.write_speculoos_metadata(
            repo,
            task="pr-139-v0-5-11-release-closeout",
            title="Close v0.5.11 release metadata",
            task_status="in_progress",
            branch="speculoos/pr-139-v0-5-11-release-closeout",
            pull_request="139",
        )
        git(repo, "add", ".speculoos")
        git(repo, "commit", "-m", "record closeout residue")

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertIsNone(report["operator"]["active_task"]["id"])
        self.assertEqual(report["operator"]["last_closeout_task"]["id"], "pr-139-v0-5-11-release-closeout")
        self.assertEqual(report["readback"]["last_closeout_task"]["source"], "demoted_current_task")
        self.assertEqual(report["facts"]["readback.local_git.current_branch"], "dev")
        self.assertEqual(report["facts"]["readback.local_git.clean_base_without_recorded_branch"], "True")
        self.assertFalse(report["operator"]["stale_surface"]["stale"])
        self.assertIn("last metadata closeout is pr-139-v0-5-11-release-closeout", report["operator"]["safe_next_action"])

    def test_collect_plancha_status_rejects_unsafe_task_metadata_path(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        speculoos_dir = repo / ".speculoos"
        (speculoos_dir / "surfaces").mkdir(parents=True)
        (speculoos_dir / "manifest.yaml").write_text(
            """schema_version: 0.1
project: Test Plancha
canonical_task: ../outside
""",
            encoding="utf-8",
        )
        (speculoos_dir / "surfaces" / "github.yaml").write_text(
            """schema_version: 0.1
repository:
  slug: fr-meyer/speculoos
current_task:
  id: ../outside
""",
            encoding="utf-8",
        )
        (speculoos_dir / "surfaces" / "vibe-kanban.yaml").write_text(
            """schema_version: 0.1
status: local-apply-adapter-available
""",
            encoding="utf-8",
        )

        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["readback"]["speculoos"]["task"], "../outside")
        self.assertFalse(report["readback"]["speculoos"]["task_file_exists"])
        self.assertEqual(report["readback"]["speculoos"]["task_file_error"], "unsafe task id")

    def test_collect_plancha_status_warns_when_repo_mapping_is_missing(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db()
        report = collect_plancha_status(repo=repo, db_path=db_path, probe_service=False)

        self.assertEqual(report["status"], "ok")
        self.assertTrue(any("no local Vibe project/repo mapping" in warning for warning in report["warnings"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["repo_mapping"], "warning")

    def test_collect_plancha_status_blocks_when_db_is_missing(self) -> None:
        repo = self.make_repo()
        report = collect_plancha_status(repo=repo, db_path=repo / "missing.sqlite", probe_service=False)

        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("Vibe SQLite database not found" in blocker for blocker in report["blockers"]))

    def test_plancha_status_cli_json(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(
                [
                    "plancha-status",
                    "--repo",
                    str(repo),
                    "--db",
                    str(db_path),
                    "--no-service-probe",
                    "--json",
                ]
            )

        self.assertEqual(exit_code, 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["command"], "plancha-status")
        self.assertEqual(data["facts"]["selected.project_name"], "Test Plancha")

    def test_collect_plancha_task_plan_maps_task_without_writes(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        report = collect_plancha_task_plan(
            repo=repo,
            db_path=db_path,
            probe_service=False,
            task="pr-108-plancha-task-mapping",
            title="Plan local Vibe task mapping",
            summary="Decide how Plancha becomes a local task surface.",
            branch="speculoos/pr-108-plancha-task-mapping",
            status="inprogress",
            pr="108",
        )

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "plancha-task")
        self.assertEqual(report["plancha_task"]["task"], "pr-108-plancha-task-mapping")
        self.assertEqual(report["plancha_task"]["status"], "inprogress")
        self.assertEqual(report["facts"]["write_mode"], "dry-run")
        self.assertEqual(report["facts"]["selected.project_name"], "Test Plancha")
        self.assertTrue(any(action["surface"] == "vibe.tasks" for action in report["planned_actions"]))
        self.assertTrue(any(action["action"] == "record_after_apply" for action in report["planned_actions"]))
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["task_identity"], "passed")
        self.assertEqual(statuses["authority_boundary"], "passed")

    def test_collect_plancha_task_plan_blocks_without_task_identity(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        report = collect_plancha_task_plan(
            repo=repo,
            db_path=db_path,
            probe_service=False,
            title="Missing task id",
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("missing --task", report["blockers"])

    def test_plancha_task_cli_json(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db(repo)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(
                [
                    "plancha-task",
                    "--repo",
                    str(repo),
                    "--db",
                    str(db_path),
                    "--no-service-probe",
                    "--task",
                    "pr-108-plancha-task-mapping",
                    "--title",
                    "Plan local Vibe task mapping",
                    "--branch",
                    "speculoos/pr-108-plancha-task-mapping",
                    "--status",
                    "todo",
                    "--json",
                ]
            )

        self.assertEqual(exit_code, 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["command"], "plancha-task")
        self.assertEqual(data["plancha_task"]["title"], "Plan local Vibe task mapping")

    def test_collect_plancha_apply_plans_without_writes(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db()
        report = collect_plancha_apply(
            repo=repo,
            db_path=db_path,
            probe_service=False,
            task="pr-110-plancha-apply-local-task",
            title="Apply local Plancha task rows",
            summary="Create the local Vibe mirror rows for a Speculoos task.",
            branch="speculoos/pr-110-plancha-apply-local-task",
        )

        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "plancha-apply")
        self.assertFalse(report["applied"])
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["facts"]["write_mode"], "dry-run")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["apply_boundary"], "planned")

        connection = sqlite3.connect(db_path)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM tasks WHERE title = ?",
                ("Apply local Plancha task rows",),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 0)

    def test_collect_plancha_apply_creates_local_vibe_rows(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db()
        report = collect_plancha_apply(
            repo=repo,
            db_path=db_path,
            project_name="Speculoos",
            probe_service=False,
            task="pr-110-plancha-apply-local-task",
            title="Apply local Plancha task rows",
            summary="Create the local Vibe mirror rows for a Speculoos task.",
            branch="speculoos/pr-110-plancha-apply-local-task",
            status="inprogress",
            apply=True,
        )

        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["applied"])
        self.assertEqual(report["facts"]["write_mode"], "apply")
        self.assertEqual(report["plancha_task"]["vibe_task"], report["changes"][3]["id"])
        self.assertEqual(report["changes"][0]["surface"], "vibe.projects")
        self.assertEqual(report["changes"][0]["action"], "created")
        self.assertEqual(report["changes"][1]["surface"], "vibe.repos")
        self.assertEqual(report["changes"][1]["action"], "created")
        self.assertEqual(report["changes"][3]["surface"], "vibe.tasks")
        self.assertEqual(report["changes"][3]["action"], "created")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["vibe_db_write"], "passed")
        self.assertEqual(statuses["apply_boundary"], "passed")

        connection = sqlite3.connect(db_path)
        try:
            row = connection.execute(
                """
                SELECT p.name, r.path, t.title, t.description, t.status
                FROM tasks t
                JOIN projects p ON p.id = t.project_id
                JOIN project_repos pr ON pr.project_id = p.id
                JOIN repos r ON r.id = pr.repo_id
                WHERE t.title = ?
                LIMIT 1
                """,
                ("Apply local Plancha task rows",),
            ).fetchone()
        finally:
            connection.close()

        self.assertIsNotNone(row)
        self.assertEqual(row[0], "Speculoos")
        self.assertEqual(row[1], str(repo.resolve()))
        self.assertEqual(row[2], "Apply local Plancha task rows")
        self.assertIn("Speculoos task: pr-110-plancha-apply-local-task", row[3])
        self.assertEqual(row[4], "inprogress")

    def test_collect_plancha_apply_is_idempotent_for_existing_task(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db()
        first = collect_plancha_apply(
            repo=repo,
            db_path=db_path,
            project_name="Speculoos",
            probe_service=False,
            task="pr-110-plancha-apply-local-task",
            title="Apply local Plancha task rows",
            status="todo",
            apply=True,
        )
        second = collect_plancha_apply(
            repo=repo,
            db_path=db_path,
            project_name="Speculoos",
            probe_service=False,
            task="pr-110-plancha-apply-local-task",
            title="Apply local Plancha task rows",
            status="done",
            apply=True,
        )

        self.assertEqual(first["plancha_task"]["vibe_task"], second["plancha_task"]["vibe_task"])
        self.assertEqual(second["changes"][0]["action"], "reused")
        self.assertEqual(second["changes"][1]["action"], "reused")
        self.assertEqual(second["changes"][2]["action"], "reused")
        self.assertEqual(second["changes"][3]["action"], "updated")

        connection = sqlite3.connect(db_path)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM tasks WHERE title = ?",
                ("Apply local Plancha task rows",),
            ).fetchone()[0]
            status = connection.execute(
                "SELECT status FROM tasks WHERE title = ?",
                ("Apply local Plancha task rows",),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)
        self.assertEqual(status, "done")

    def test_plancha_apply_cli_json(self) -> None:
        repo = self.make_repo()
        db_path = self.make_db()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(
                [
                    "plancha-apply",
                    "--repo",
                    str(repo),
                    "--db",
                    str(db_path),
                    "--project-name",
                    "Speculoos",
                    "--no-service-probe",
                    "--task",
                    "pr-110-plancha-apply-local-task",
                    "--title",
                    "Apply local Plancha task rows",
                    "--branch",
                    "speculoos/pr-110-plancha-apply-local-task",
                    "--status",
                    "todo",
                    "--apply",
                    "--json",
                ]
            )

        self.assertEqual(exit_code, 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["command"], "plancha-apply")
        self.assertTrue(data["applied"])
        self.assertEqual(data["changes"][3]["surface"], "vibe.tasks")


if __name__ == "__main__":
    unittest.main()
