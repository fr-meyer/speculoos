from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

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
