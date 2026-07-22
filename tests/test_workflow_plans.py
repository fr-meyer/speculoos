from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from speculoos.workflow_plans import (
    _runtime_command_model_selector,
    enchainements_command,
    manege_command,
)


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


def cursor_catalog_evidence(selector: str = "composer-2.5-standard") -> dict[str, Any]:
    entry = {
        "selector": selector,
        "display_name": "Composer 2.5",
        "family": "composer-2.5",
        "variant": "standard",
        "fast": False,
    }
    entries = [entry]
    digest = lambda value: hashlib.sha256(  # noqa: E731 - compact test fixture helper
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "kind": "cursor_cli_model_catalog_evidence",
        "status": "verified",
        "catalog_verified": True,
        "captured_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "cli_version": "2026.07.21-abcdef0",
        "source_command": "agent --list-models",
        "catalog_sha256": digest(entries),
        "entry_sha256": digest(entry),
        "selector": selector,
        "catalog_entry": entry,
        "catalog_entries": entries,
    }


class WorkflowPlanTests(unittest.TestCase):
    def test_role_bound_runtime_command_requires_verified_selector_at_execution_boundary(self) -> None:
        blockers: list[str] = []
        _runtime_command_model_selector(
            "agent -p --model composer-2.5-standard",
            command_profile=False,
            expected_selector="composer-2.5-standard",
            blockers=blockers,
        )
        self.assertEqual(blockers, [])

        mismatch: list[str] = []
        _runtime_command_model_selector(
            "agent -p --model composer-2.5-fast",
            command_profile=False,
            expected_selector="composer-2.5-standard",
            blockers=mismatch,
        )
        self.assertIn("matching model evidence", " ".join(mismatch))

        profile_missing: list[str] = []
        _runtime_command_model_selector(
            "speculoos-runtime-profile --profile cursor-composer",
            command_profile=True,
            expected_selector="composer-2.5-standard",
            blockers=profile_missing,
        )
        self.assertIn("--model-selector", " ".join(profile_missing))

    def test_code_role_rejects_non_tmux_session_backend(self) -> None:
        repo = self.make_repo()
        shutil.copy(
            Path(__file__).resolve().parents[1] / ".speculoos" / "role-models.yaml",
            repo / ".speculoos" / "role-models.yaml",
        )
        catalog = cursor_catalog_evidence()
        (repo / ".speculoos" / "cursor-model-catalog.json").write_text(
            json.dumps(catalog),
            encoding="utf-8",
        )
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-297-role-model-tmux-runtime",
                launch_evidence=launch_evidence,
                invoke_id="cursor-role-direct",
                backend="cursor-composer",
                role="code_model",
                session_backend="local-command",
                model_evidence=".speculoos/cursor-model-catalog.json",
                operator_command="agent -p --model composer-2.5-standard",
                operator_command_ref="openclaw-private://runtime/speculoos/pr-297/code-command",
                private_output_ref="openclaw-private://sessions/speculoos/pr-297/code",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("requires the committed tmux session backend", " ".join(report["blockers"]))

    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-224-platform-product-planners",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_command(self, command: Any, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_enchainements_plan_emits_reusable_command_shape(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            enchainements_command,
            self.args(
                repo,
                enchainements_command="plan",
                workflow_id="review-and-fix",
                command_name="review-fix-loop",
                mode="review",
                step=["run loupe", "select epingles", "plan reprise"],
                argument=["pr=Pull request number", "head_sha=Exact reviewed head"],
                next_step=["request Mergeguez review after fixes"],
                output_artifact="loupe",
                boussole_profile="balanced",
                requires_human_approval=True,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["writes"])
        proposal = report["proposal"]
        self.assertEqual(proposal["command_name"], "review-fix-loop")
        self.assertIn(".speculoos/enchainements/review-and-fix/workflow.yaml", proposal["layout"]["workflow"])
        self.assertEqual(proposal["arguments"][0]["name"], "pr")
        self.assertTrue(proposal["safety_policy"]["requires_human_approval"])

    def test_enchainements_plan_blocks_missing_steps(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            enchainements_command,
            self.args(
                repo,
                enchainements_command="plan",
                workflow_id="empty",
                command_name="empty",
                mode="planning",
                step=[],
                argument=[],
                next_step=[],
                output_artifact="croquis",
                boussole_profile="balanced",
                requires_human_approval=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("at least one --step", " ".join(report["blockers"]))

    def test_manege_plan_emits_parallel_lane_shape(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="plan",
                lane=["docs:pr-224-docs", "cli:pr-224-cli:speculoos/pr-224-cli"],
                max_parallel="2",
                branch_prefix="speculoos/pr-224",
                conflict_policy="isolate-and-compare",
                worktree_root="../worktrees",
                budget_profile="balanced",
                allow_dirty_source=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["worktrees_created"])
        self.assertEqual(report["proposal"]["effective_parallelism"], 2)
        self.assertEqual(report["proposal"]["lanes"][0]["worktree_path"], "../worktrees/docs")
        self.assertIn("cross-lane overlap report", report["proposal"]["evidence_requirements"])

    def test_manege_plan_blocks_absolute_worktree_root_and_dirty_source(self) -> None:
        repo = self.make_repo()
        (repo / "README.md").write_text("# Dirty\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="plan",
                lane=["docs"],
                max_parallel="1",
                branch_prefix="speculoos/pr-224",
                conflict_policy="serialize",
                worktree_root="/tmp/speculoos-worktrees",
                budget_profile="balanced",
                allow_dirty_source=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("--worktree-root must stay relative", blockers)
        self.assertIn("dirty source worktree", blockers)

    def test_manege_apply_dry_run_keeps_no_write_boundary(self) -> None:
        repo = self.make_repo()
        worktree_root = f"../{repo.name}-worktrees"

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="apply",
                lane=["docs:pr-237-docs"],
                max_parallel="1",
                branch_prefix="speculoos/pr-237",
                conflict_policy="isolate-and-compare",
                worktree_root=worktree_root,
                budget_profile="balanced",
                allow_dirty_source=False,
                confirm_apply=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertFalse(report["write_boundary"]["worktrees_created"])
        self.assertFalse((repo.parent / f"{repo.name}-worktrees" / "docs").exists())
        self.assertEqual(report["proposal"]["kind"], "manege_parallel_apply")
        self.assertIn("no executor spawn", report["proposal"]["non_goals"])

    def test_manege_apply_creates_local_worktrees_and_lane_manifest(self) -> None:
        repo = self.make_repo()
        worktree_root = f"../{repo.name}-worktrees"

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="apply",
                task="pr-237-manege-apply-worktrees",
                lane=["docs:pr-237-docs:speculoos/pr-237-docs"],
                max_parallel="1",
                branch_prefix="speculoos/pr-237",
                conflict_policy="serialize",
                worktree_root=worktree_root,
                budget_profile="balanced",
                allow_dirty_source=False,
                confirm_apply=True,
                dry_run=False,
            ),
        )

        lane_root = repo.parent / f"{repo.name}-worktrees" / "docs"
        manifest_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "lane-manifest.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "applied")
        self.assertTrue(report["write_boundary"]["worktrees_created"])
        self.assertFalse(report["write_boundary"]["executor_spawned"])
        self.assertTrue(lane_root.exists())
        self.assertTrue(manifest_path.exists())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["kind"], "manege_lane_manifest")
        self.assertEqual(manifest["lane"]["branch"], "speculoos/pr-237-docs")
        self.assertEqual(manifest["executor_status"], "not_started")
        self.assertFalse(manifest["safety_boundary"]["branch_pushed"])
        self.assertEqual(
            subprocess.check_output(["git", "-C", str(lane_root), "branch", "--show-current"], text=True).strip(),
            "speculoos/pr-237-docs",
        )

    def test_manege_apply_blocks_existing_path_and_unsafe_branch(self) -> None:
        repo = self.make_repo()
        worktree_root = f"../{repo.name}-worktrees"
        existing = repo.parent / f"{repo.name}-worktrees" / "docs"
        existing.mkdir(parents=True)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="apply",
                lane=["docs:pr-237-docs:bad branch"],
                max_parallel="1",
                branch_prefix="speculoos/pr-237",
                conflict_policy="serialize",
                worktree_root=worktree_root,
                budget_profile="balanced",
                allow_dirty_source=False,
                confirm_apply=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("branch must be a safe branch-like value", blockers)
        self.assertIn("worktree path already exists", blockers)
        self.assertFalse(report["write_boundary"]["worktrees_created"])

    def test_manege_apply_blocks_duplicate_lane_branches_before_writes(self) -> None:
        repo = self.make_repo()
        worktree_root = f"../{repo.name}-worktrees"

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="apply",
                lane=[
                    "docs:pr-237-docs:speculoos/pr-237-shared",
                    "cli:pr-237-cli:speculoos/pr-237-shared",
                ],
                max_parallel="2",
                branch_prefix="speculoos/pr-237",
                conflict_policy="serialize",
                worktree_root=worktree_root,
                budget_profile="balanced",
                allow_dirty_source=False,
                confirm_apply=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("duplicate lane branch: speculoos/pr-237-shared", " ".join(report["blockers"]))
        self.assertFalse((repo.parent / f"{repo.name}-worktrees" / "docs").exists())
        self.assertFalse(report["write_boundary"]["worktrees_created"])

    def make_lane_manifest(self, repo: Path, lane_id: str = "docs") -> tuple[Path, str]:
        worktree_root = f"../{repo.name}-run-worktrees"
        lane_root = repo.parent / f"{repo.name}-run-worktrees" / lane_id
        self.addCleanup(lambda: shutil.rmtree(lane_root.parent, ignore_errors=True))
        git(repo, "worktree", "add", "-b", f"speculoos/pr-238-{lane_id}", str(lane_root), "dev")
        manifest_path = lane_root / ".speculoos" / "manege" / lane_id / "evidence" / "lane-manifest.json"
        manifest_path.parent.mkdir(parents=True)
        manifest = {
            "schema_version": "0.1",
            "kind": "manege_lane_manifest",
            "lane": {
                "id": lane_id,
                "task": f"pr-238-{lane_id}",
                "branch": f"speculoos/pr-238-{lane_id}",
            },
            "base": {
                "branch": "dev",
                "head_sha": subprocess.check_output(["git", "-C", str(repo), "rev-parse", "dev"], text=True).strip(),
            },
            "worktree_path": f"{worktree_root}/{lane_id}",
            "evidence_dir": f".speculoos/manege/{lane_id}/evidence",
            "status": "prepared",
            "executor_status": "not_started",
        }
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return lane_root, f"{worktree_root}/{lane_id}/.speculoos/manege/{lane_id}/evidence/lane-manifest.json"

    def write_compagnonnage(self, repo: Path) -> None:
        config = {
            "schema_version": "0.1",
            "kind": "compagnonnage",
            "status": "active",
            "default_compagnon": "local-command",
            "required_modes": [
                "planning",
                "implementation_handoff",
                "validation",
                "review_fix",
                "fallback",
            ],
            "compagnons": {
                "local-command": {
                    "description": "Local validation adapter.",
                    "modes": ["validation", "fallback"],
                    "compatible_boussole_profiles": ["cheap", "balanced"],
                    "permission_tier": "local_command",
                    "shell_policy": "argv_only_no_shell",
                    "timeout_policy": "bounded_required",
                    "evidence": {
                        "required": True,
                        "default_dir": "tmp/speculoos/runs/{task}",
                        "structured_report": "run.json",
                    },
                    "adapter": {
                        "key": "local-command",
                        "private_command_required": True,
                        "committed_command_material": False,
                    },
                },
                "codex-handoff": {
                    "description": "Codex/OpenClaw handoff profile.",
                    "modes": ["planning", "implementation_handoff", "review_fix"],
                    "compatible_boussole_profiles": ["balanced", "frontier", "advisory"],
                    "permission_tier": "agent_handoff",
                    "shell_policy": "no_direct_shell_from_profile",
                    "timeout_policy": "operator_managed",
                    "evidence": {
                        "required": True,
                        "default_dir": "tmp/speculoos/runs/{task}",
                        "structured_report": "handoff.json",
                    },
                    "adapter": {
                        "key": "codex-openclaw",
                        "private_command_required": False,
                        "committed_command_material": False,
                    },
                },
                "cursor-composer": {
                    "description": "Cursor Composer CLI handoff profile.",
                    "modes": ["implementation_handoff", "review_fix"],
                    "compatible_boussole_profiles": ["balanced", "frontier"],
                    "permission_tier": "agent_handoff",
                    "shell_policy": "no_direct_shell_from_profile",
                    "timeout_policy": "operator_managed",
                    "evidence": {
                        "required": True,
                        "default_dir": "tmp/speculoos/runs/{task}",
                        "structured_report": "cursor-composer-handoff.json",
                    },
                    "adapter": {
                        "key": "cursor-composer",
                        "private_command_required": True,
                        "committed_command_material": False,
                        "availability": {
                            "strategy": "path_lookup",
                            "executable": "cursor",
                            "live_check_runs_executor": False,
                        },
                    },
                },
            },
            "handoff_policy": {
                "writes": False,
                "runs_commands": False,
                "stores_private_commands": False,
                "worker_output_role": "evidence",
                "merge_authority": "none",
                "publish_authority": "none",
            },
        }
        (repo / ".speculoos" / "compagnonnage.yaml").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    def write_boussole(self, repo: Path) -> None:
        steps = [
            "orchestration",
            "planning",
            "critique",
            "review",
            "verification",
            "summarization",
            "implementation_handoff",
            "fallback",
        ]
        config = {
            "schema_version": "0.1",
            "kind": "boussole",
            "status": "active",
            "default_profile": "balanced",
            "required_steps": steps,
            "advisory_bridge": {
                "provider": "model-a-la-carte",
                "mode": "no-secret-advisory",
                "writes": False,
                "request_fields": ["step", "task", "context", "candidate_profiles", "constraints"],
                "response_fields": ["ranked_recommendations", "rationale", "caveats"],
            },
            "profiles": {
                "balanced": {
                    "mode": "profile",
                    "steps": {
                        step: {
                            "route_policy": "current_default",
                            "capability": "handoff" if step == "implementation_handoff" else step,
                            "strict_contract": {
                                "evidence_required": True,
                                "required_route_class": "current_default",
                                "allowed_evidence_sources": ["boussole-runtime-evidence.v1"],
                            },
                        }
                        for step in steps
                    },
                },
            },
        }
        (repo / ".speculoos" / "boussole.yaml").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    def write_boussole_evidence(self, repo: Path, **overrides: object) -> Path:
        payload: dict[str, Any] = {
            "schema_version": "0.1",
            "kind": "boussole_runtime_evidence",
            "source": "boussole-runtime-evidence.v1",
            "task": "pr-247-manege-handoff-launch-gate",
            "step": "implementation_handoff",
            "profile": "balanced",
            "route_class": "current_default",
            "capability": "handoff",
            "executor": "cursor-composer",
        }
        payload.update(overrides)
        path = repo / ".speculoos" / "boussole-evidence.json"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def write_launch_evidence(
        self,
        lane_root: Path,
        manifest_ref: str,
        *,
        task: str = "pr-248-manege-runtime-worker-output",
        launch_id: str = "cursor",
        backend: str = "cursor-composer",
        allowed_paths: list[str] | None = None,
        status: str = "launch_ready",
        launch_authorized: bool = True,
    ) -> str:
        lane_id = lane_root.name
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        payload = {
            "schema_version": "0.1",
            "kind": "manege_compagnon_launch_evidence",
            "launch_id": launch_id,
            "status": status,
            "task": task,
            "handoff_evidence": f"../{lane_root.parent.name}/{lane_id}/.speculoos/manege/{lane_id}/evidence/handoff-{launch_id}.json",
            "handoff_id": launch_id,
            "lane": {
                "id": lane_id,
                "task": task,
                "branch": f"speculoos/pr-238-{lane_id}",
            },
            "manifest": manifest_ref,
            "head_sha": head_sha,
            "current_head_sha": head_sha,
            "request": {
                "objective": "Implement the docs lane",
                "context_refs": ["docs/carte-blanche-roadmap.md"],
                "allowed_paths": allowed_paths if allowed_paths is not None else ["docs"],
                "validations": ["python3 -m unittest tests.test_cli -q"],
                "expected_outputs": ["private transcript reference"],
            },
            "executor_profile": {
                "compagnon": "cursor-composer" if backend == "cursor-composer" else "codex-handoff",
                "mode": "implementation_handoff",
                "adapter_key": backend,
                "boussole_profile": "balanced",
                "permission_tier": "agent_handoff",
                "status": "passed",
            },
            "handoff_executor_profile": {
                "compagnon": "cursor-composer" if backend == "cursor-composer" else "codex-handoff",
                "mode": "implementation_handoff",
                "adapter_key": backend,
                "boussole_profile": "balanced",
                "permission_tier": "agent_handoff",
                "status": "passed",
            },
            "launch_policy": {
                "runtime_backend": backend,
                "launch_authorized": launch_authorized,
                "operator_action_required": True,
                "external_worker_output_expected": "private_ref_only",
                "next_evidence": "worker output and changed files must be reviewed separately before lane run/integration",
            },
            "changed_files": [],
            "limits": {"max_changed_files": 100},
            "private_boundary": {
                "committed_command_material": False,
                "transcript": "private_ref_only",
                "host_runtime_details": "operator_local_only",
                "worker_output_role": "evidence",
            },
            "safety_boundary": {
                "launch_evidence_written": True,
                "executor_spawned": False,
                "host_session_spawned": False,
                "shell_command_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "provider_call_performed": False,
            },
        }
        path = lane_root / ".speculoos" / "manege" / lane_id / "evidence" / f"launch-{launch_id}.json"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return f"../{lane_root.parent.name}/{lane_id}/.speculoos/manege/{lane_id}/evidence/launch-{launch_id}.json"

    def write_runtime_invocation_evidence(
        self,
        lane_root: Path,
        launch_ref: str,
        manifest_ref: str,
        *,
        task: str,
        token: str,
        private_output_ref: str,
        invoke_id: str = "cursor-runtime",
        launch_id: str = "cursor",
        role: str = "code_model",
        session_id: str = "pr-297-code",
        cursor_session_id: str = "private-session-id",
    ) -> str:
        lane_id = lane_root.name
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True
        ).strip()
        payload = {
            "schema_version": "0.1",
            "kind": "manege_runtime_invocation_evidence",
            "invoke_id": invoke_id,
            "status": "runtime_invoked",
            "task": task,
            "launch_evidence": launch_ref,
            "launch_id": launch_id,
            "lane": {
                "id": lane_id,
                "task": task,
                "branch": f"speculoos/pr-238-{lane_id}",
            },
            "manifest": manifest_ref,
            "launch_head_sha": head_sha,
            "backend": {"key": "cursor-composer"},
            "role_binding": {"role": role},
            "runtime_correlation": {"sha256": hashlib.sha256(token.encode()).hexdigest()},
            "session": {
                "backend": "tmux",
                "id": session_id,
                "status": "started",
                "cursor_session_sha256": hashlib.sha256(
                    cursor_session_id.encode()
                ).hexdigest(),
                "cursor_init_attested": True,
            },
            "private_output": {"ref": private_output_ref},
            "safety_boundary": {
                "runtime_invocation_evidence_written": True,
                "session_start_confirmed": True,
                "cursor_init_attested": True,
            },
        }
        path = (
            lane_root
            / ".speculoos"
            / "manege"
            / lane_id
            / "evidence"
            / f"invoke-{invoke_id}.json"
        )
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return f"../{lane_root.parent.name}/{lane_id}/.speculoos/manege/{lane_id}/evidence/invoke-{invoke_id}.json"

    def write_run_evidence(
        self,
        lane_root: Path,
        lane_id: str,
        *,
        changed_files: list[str],
        status: str = "completed",
        run_id: str = "smoke",
    ) -> str:
        path = lane_root / ".speculoos" / "manege" / lane_id / "evidence" / f"run-{run_id}.json"
        manifest_path = lane_root / ".speculoos" / "manege" / lane_id / "evidence" / "lane-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_ref = f"../{lane_root.parent.name}/{lane_id}/.speculoos/manege/{lane_id}/evidence/lane-manifest.json"
        evidence = {
            "schema_version": "0.1",
            "kind": "manege_lane_run_evidence",
            "run_id": run_id,
            "lane": manifest["lane"],
            "manifest": manifest_ref,
            "status": status,
            "commands": [{"command": "python3 -m unittest", "status": "passed", "returncode": 0}],
            "changed_files": changed_files,
            "safety_boundary": {
                "executor_spawned": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "provider_call_performed": False,
            },
        }
        path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        return f"../{lane_root.parent.name}/{lane_id}/.speculoos/manege/{lane_id}/evidence/run-{run_id}.json"

    def commit_lane_payload(self, lane_root: Path, relative_path: str = "docs/usage.md") -> str:
        target = lane_root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("lane payload\n", encoding="utf-8")
        git(lane_root, "add", relative_path)
        git(lane_root, "commit", "-m", "lane payload")
        return subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

    def test_manege_run_dry_run_keeps_no_execution_boundary(self) -> None:
        repo = self.make_repo()
        _lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                lane_manifest=manifest,
                run_id="smoke",
                run_command=["python3 -c 'print(123)'"],
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertFalse(report["write_boundary"]["evidence_written"])
        self.assertEqual(report["command_results"], [])

    def test_manege_run_executes_command_and_writes_lane_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                lane_manifest=manifest,
                run_id="write-file",
                run_command=["python3 -c \"from pathlib import Path; Path('lane.txt').write_text('ok')\""],
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-write-file.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "completed")
        self.assertTrue(report["write_boundary"]["evidence_written"])
        self.assertFalse(report["write_boundary"]["branch_pushed"])
        self.assertIn("lane.txt", report["changed_files"])
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["kind"], "manege_lane_run_evidence")
        self.assertEqual(evidence["commands"][0]["status"], "passed")
        self.assertIn("lane.txt", evidence["changed_files"])

    def test_manege_run_records_compagnon_profile_evidence(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                task="pr-242-manege-compagnon-run-adapter",
                lane_manifest=manifest,
                run_id="compagnon",
                run_command=["python3 -c \"from pathlib import Path; Path('lane.txt').write_text('ok')\""],
                compagnon="local-command",
                compagnon_mode="validation",
                boussole_profile="balanced",
                config_file=None,
                require_compagnon_available=True,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-compagnon.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["executor_profile"]["compagnon"], "local-command")
        self.assertEqual(report["executor_profile"]["adapter_key"], "local-command")
        self.assertEqual(report["executor_profile"]["availability"]["status"], "not_applicable")
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["executor_profile"]["compagnon"], "local-command")
        self.assertEqual(evidence["executor_profile"]["boussole_profile"], "balanced")
        self.assertNotIn("raw_command", json.dumps(evidence["executor_profile"]))

    def test_manege_run_blocks_incompatible_compagnon_mode(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        _lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                task="pr-242-manege-compagnon-run-adapter",
                lane_manifest=manifest,
                run_id="bad-mode",
                run_command=["python3 -c 'print(123)'"],
                compagnon="cursor-composer",
                compagnon_mode="validation",
                boussole_profile="balanced",
                config_file=None,
                require_compagnon_available=False,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("does not support mode validation", " ".join(report["blockers"]))
        self.assertEqual(report["command_results"], [])

    def test_manege_run_blocks_non_local_compagnon_live_commands(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        _lane_root, manifest = self.make_lane_manifest(repo)

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor"):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="run",
                    task="pr-242-manege-compagnon-run-adapter",
                    lane_manifest=manifest,
                    run_id="cursor",
                    run_command=["python3 -c 'print(123)'"],
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    require_compagnon_available=True,
                    timeout_seconds="30",
                    max_output_bytes="12000",
                    max_changed_files="10",
                    confirm_run=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["executor_profile"]["adapter_key"], "cursor-composer")
        self.assertIn("local-command Compagnon adapter", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["evidence_written"])

    def test_manege_handoff_writes_cursor_evidence_without_executor_launch(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        lane_root, manifest = self.make_lane_manifest(repo)

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor"):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="handoff",
                    task="pr-246-manege-handoff-adapters",
                    lane_manifest=manifest,
                    handoff_id="cursor",
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    require_compagnon_available=True,
                    objective="Implement the docs lane",
                    context_ref=["docs/carte-blanche-roadmap.md"],
                    allowed_paths=["docs"],
                    validations=["python3 -m unittest tests.test_cli -q"],
                    expected_output=["private transcript reference"],
                    max_changed_files="10",
                    confirm_handoff=True,
                    dry_run=False,
                ),
            )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "handoff-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "handoff_ready")
        self.assertTrue(report["write_boundary"]["evidence_written"])
        self.assertFalse(report["write_boundary"]["executor_spawned"])
        self.assertFalse(report["write_boundary"]["provider_call_performed"])
        self.assertEqual(report["executor_profile"]["adapter_key"], "cursor-composer")
        self.assertEqual(report["executor_profile"]["availability"]["status"], "available")
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["kind"], "manege_compagnon_handoff_evidence")
        self.assertEqual(evidence["status"], "handoff_ready")
        self.assertEqual(evidence["request"]["objective"], "Implement the docs lane")
        self.assertFalse(evidence["safety_boundary"]["executor_spawned"])
        self.assertFalse(evidence["safety_boundary"]["provider_call_performed"])
        self.assertNotIn("raw_command", json.dumps(evidence))
        self.assertNotIn("/usr/bin/cursor", json.dumps(evidence))

    def test_manege_handoff_blocks_unavailable_required_adapter(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        lane_root, manifest = self.make_lane_manifest(repo)

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value=None):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="handoff",
                    task="pr-246-manege-handoff-adapters",
                    lane_manifest=manifest,
                    handoff_id="cursor",
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    require_compagnon_available=True,
                    objective="Implement the docs lane",
                    context_ref=[],
                    allowed_paths=["docs"],
                    validations=[],
                    expected_output=[],
                    max_changed_files="10",
                    confirm_handoff=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("availability is unavailable", " ".join(report["blockers"]))
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "handoff-cursor.json").exists())
        self.assertFalse(report["write_boundary"]["evidence_written"])

    def test_manege_handoff_plans_codex_handoff_without_writes(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        _lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="handoff",
                task="pr-246-manege-handoff-adapters",
                lane_manifest=manifest,
                handoff_id="codex",
                compagnon="codex-handoff",
                compagnon_mode="implementation_handoff",
                boussole_profile="frontier",
                config_file=None,
                require_compagnon_available=False,
                objective="Implement the CLI lane",
                context_ref=[".speculoos/tasks/pr-246-manege-handoff-adapters.yaml"],
                allowed_paths=["src/speculoos"],
                validations=["python3 -m unittest tests.test_workflow_plans -q"],
                expected_output=["private Codex handoff evidence"],
                max_changed_files="10",
                confirm_handoff=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertFalse(report["write_boundary"]["evidence_written"])
        self.assertEqual(report["executor_profile"]["adapter_key"], "codex-openclaw")
        self.assertEqual(report["executor_profile"]["permission_tier"], "agent_handoff")

    def test_manege_handoff_rejects_local_command_adapter(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        _lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="handoff",
                task="pr-246-manege-handoff-adapters",
                lane_manifest=manifest,
                handoff_id="local",
                compagnon="local-command",
                compagnon_mode="fallback",
                boussole_profile="balanced",
                config_file=None,
                require_compagnon_available=False,
                objective="Run a local validation",
                context_ref=[],
                allowed_paths=["src"],
                validations=[],
                expected_output=[],
                max_changed_files="10",
                confirm_handoff=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("use manege run for local-command", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["evidence_written"])

    def test_manege_handoff_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_handoff/handoff-cursor.json")
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        serialized = json.dumps(payload)

        self.assertEqual(payload["kind"], "manege_compagnon_handoff_evidence")
        self.assertEqual(payload["executor_profile"]["adapter_key"], "cursor-composer")
        self.assertFalse(payload["safety_boundary"]["executor_spawned"])
        self.assertFalse(payload["safety_boundary"]["provider_call_performed"])
        self.assertFalse(payload["private_boundary"]["committed_command_material"])

    def test_manege_launch_writes_cursor_launch_gate_without_executor_spawn(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        self.write_boussole(repo)
        lane_root, manifest = self.make_lane_manifest(repo)
        boussole_evidence = self.write_boussole_evidence(repo)
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor"):
            handoff_exit, handoff_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="handoff",
                    task="pr-247-manege-handoff-launch-gate",
                    lane_manifest=manifest,
                    handoff_id="cursor",
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    require_compagnon_available=True,
                    objective="Implement the docs lane",
                    context_ref=["docs/carte-blanche-roadmap.md"],
                    allowed_paths=["docs"],
                    validations=["python3 -m unittest tests.test_cli -q"],
                    expected_output=["private transcript reference"],
                    max_changed_files="10",
                    confirm_handoff=True,
                    dry_run=False,
                ),
            )
            launch_exit, launch_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="launch",
                    task="pr-247-manege-handoff-launch-gate",
                    handoff_evidence=handoff_report["evidence_file"],
                    launch_id="cursor",
                    expected_head_sha=head_sha,
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    runtime_step="implementation_handoff",
                    boussole_evidence_file=str(boussole_evidence),
                    boussole_config_file=None,
                    config_file=None,
                    require_runtime_gate=True,
                    require_compagnon_available=True,
                    max_changed_files="10",
                    confirm_launch=True,
                    dry_run=False,
                ),
            )

        launch_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "launch-cursor.json"
        self.assertEqual(handoff_exit, 0)
        self.assertEqual(launch_exit, 0)
        self.assertEqual(launch_report["status"], "launch_ready")
        self.assertEqual(launch_report["runtime_gate"]["status"], "ok")
        self.assertTrue(launch_report["write_boundary"]["launch_evidence_written"])
        self.assertFalse(launch_report["write_boundary"]["executor_spawned"])
        self.assertFalse(launch_report["write_boundary"]["provider_call_performed"])
        self.assertEqual(launch_report["launch_policy"]["runtime_backend"], "cursor-composer")
        self.assertTrue(launch_path.exists())
        evidence = json.loads(launch_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["kind"], "manege_compagnon_launch_evidence")
        self.assertEqual(evidence["status"], "launch_ready")
        self.assertTrue(evidence["launch_policy"]["launch_authorized"])
        self.assertFalse(evidence["safety_boundary"]["executor_spawned"])
        self.assertFalse(evidence["safety_boundary"]["provider_call_performed"])
        self.assertNotIn("/usr/bin/cursor", json.dumps(evidence))

    def test_manege_launch_blocks_stale_lane_head(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        lane_root, manifest = self.make_lane_manifest(repo)

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor"):
            handoff_exit, handoff_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="handoff",
                    task="pr-247-manege-handoff-launch-gate",
                    lane_manifest=manifest,
                    handoff_id="cursor",
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    require_compagnon_available=True,
                    objective="Implement the docs lane",
                    context_ref=[],
                    allowed_paths=["docs"],
                    validations=[],
                    expected_output=[],
                    max_changed_files="10",
                    confirm_handoff=True,
                    dry_run=False,
                ),
            )
        self.commit_lane_payload(lane_root, "docs/new-page.md")

        launch_exit, launch_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="launch",
                task="pr-247-manege-handoff-launch-gate",
                handoff_evidence=handoff_report["evidence_file"],
                launch_id="cursor",
                expected_head_sha=handoff_report["head_sha"],
                compagnon="cursor-composer",
                compagnon_mode="implementation_handoff",
                boussole_profile="balanced",
                runtime_step="implementation_handoff",
                boussole_evidence_file=None,
                boussole_config_file=None,
                config_file=None,
                require_runtime_gate=False,
                require_compagnon_available=False,
                max_changed_files="10",
                confirm_launch=True,
                dry_run=False,
            ),
        )

        self.assertEqual(handoff_exit, 0)
        self.assertEqual(launch_exit, 1)
        self.assertEqual(launch_report["status"], "blocked")
        self.assertIn("lane worktree HEAD must match", " ".join(launch_report["blockers"]))
        self.assertFalse(launch_report["write_boundary"]["launch_evidence_written"])
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "launch-cursor.json").exists())

    def test_manege_launch_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_handoff/launch-cursor.json")
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        serialized = json.dumps(payload)

        self.assertEqual(payload["kind"], "manege_compagnon_launch_evidence")
        self.assertEqual(payload["executor_profile"]["adapter_key"], "cursor-composer")
        self.assertFalse(payload["safety_boundary"]["executor_spawned"])
        self.assertFalse(payload["safety_boundary"]["provider_call_performed"])
        self.assertFalse(payload["private_boundary"]["committed_command_material"])
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("OPENAI_API_KEY", serialized)
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("raw_command", serialized)
        self.assertNotIn("api_key", serialized)
        self.assertNotIn("transcript_text", serialized)

    def test_manege_worker_output_writes_private_ref_changed_file_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(lane_root, manifest)
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        docs_path = lane_root / "docs" / "usage.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Usage\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-248-manege-runtime-worker-output",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-248/cursor",
                output_sha256="a" * 64,
                result="completed",
                summary="Worker completed and left one docs change.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "worker_output_ready")
        self.assertTrue(report["write_boundary"]["worker_output_evidence_written"])
        self.assertFalse(report["write_boundary"]["speculoos_executor_spawned"])
        self.assertEqual(report["backend"]["key"], "cursor-composer")
        self.assertEqual(report["private_output"]["ref"], "openclaw-private://sessions/speculoos/pr-248/cursor")
        self.assertEqual(report["changed_files"], ["docs/usage.md"])
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["kind"], "manege_runtime_worker_output_evidence")
        self.assertEqual(evidence["status"], "worker_output_ready")
        self.assertEqual(evidence["private_output"]["sha256"], "a" * 64)
        self.assertEqual(evidence["worker_authority"]["worker_output_role"], "evidence")
        self.assertEqual(evidence["worker_authority"]["merge_authority"], "none")
        self.assertEqual(evidence["changed_files"], ["docs/usage.md"])
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("transcript_text", serialized)

    def test_manege_worker_output_normalizes_allowed_paths(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(lane_root, manifest, allowed_paths=["./docs/."])
        docs_path = lane_root / "docs" / "usage.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Usage\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-248-manege-runtime-worker-output",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-248/cursor",
                output_sha256="a" * 64,
                result="completed",
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "worker_output_ready")
        self.assertEqual(report["changed_files"], ["docs/usage.md"])
        self.assertNotIn("outside launch allowed paths", " ".join(report["blockers"]))

    def test_manege_worker_output_blocks_public_ref_and_out_of_scope_changes(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(lane_root, manifest, allowed_paths=["docs"])
        (lane_root / "README.md").write_text("# Changed outside scope\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-248-manege-runtime-worker-output",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="https://example.com/raw-transcript",
                output_sha256="a" * 64,
                result="completed",
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("openclaw-private://", " ".join(report["blockers"]))
        self.assertIn("outside launch allowed paths", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["worker_output_evidence_written"])
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-cursor.json").exists())

    def test_manege_worker_output_blocks_backend_mismatch(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(lane_root, manifest, backend="codex-openclaw")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-248-manege-runtime-worker-output",
                launch_evidence=launch_evidence,
                worker_id="codex",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-248/codex",
                output_sha256="a" * 64,
                result="completed",
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("runtime_backend", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["worker_output_evidence_written"])

    def test_manege_runtime_adapter_writes_cursor_worker_evidence_with_contract(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-250-manege-runtime-adapter-contract",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        docs_path = lane_root / "docs" / "adapter.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Adapter\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-adapter",
                task="pr-250-manege-runtime-adapter-contract",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-250/cursor",
                output_sha256="b" * 64,
                result="completed",
                summary="Runtime adapter recorded private worker evidence.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_runtime_adapter=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "worker_output_ready")
        self.assertTrue(report["write_boundary"]["worker_output_evidence_written"])
        self.assertTrue(report["write_boundary"]["runtime_adapter_evidence_written"])
        self.assertFalse(report["write_boundary"]["speculoos_executor_spawned"])
        self.assertEqual(report["backend"]["source"], "runtime_adapter_contract")
        self.assertEqual(report["runtime_adapter"]["key"], "cursor-composer")
        self.assertFalse(report["runtime_adapter"]["speculoos_executes_backend"])
        self.assertEqual(report["changed_files"], ["docs/adapter.md"])
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["kind"], "manege_runtime_worker_output_evidence")
        self.assertEqual(evidence["runtime_adapter"]["output_kind"], "manege_runtime_worker_output_evidence")
        self.assertEqual(evidence["backend"]["source"], "runtime_adapter_contract")
        self.assertFalse(evidence["runtime_adapter"]["committed_command_material"])
        self.assertTrue(evidence["safety_boundary"]["runtime_adapter_evidence_written"])
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("transcript_text", serialized)

    def test_manege_runtime_adapter_attests_exact_cursor_model_without_private_stream(self) -> None:
        repo = self.make_repo()
        shutil.copy(
            Path(__file__).resolve().parents[1] / ".speculoos" / "role-models.yaml",
            repo / ".speculoos" / "role-models.yaml",
        )
        (repo / ".speculoos" / "cursor-model-catalog.json").write_text(
            json.dumps(cursor_catalog_evidence("composer-2.5")),
            encoding="utf-8",
        )
        private_stream = repo / "private-cursor-stream.jsonl"
        private_stream.write_text(
            json.dumps(
                {
                    "type": "system",
                    "subtype": "init",
                    "model": "Composer 2.5",
                    "session_id": "private-session-id",
                    "cwd": "/private/worktree",
                    "apiKeySource": "env",
                }
            )
            + "\n"
            + json.dumps({"type": "assistant", "message": "private answer"})
            + "\n",
            encoding="utf-8",
        )
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        correlation_token = "private-runtime-correlation-token"
        private_output_ref = "openclaw-private://sessions/speculoos/pr-297/cursor"
        invocation_evidence = self.write_runtime_invocation_evidence(
            lane_root,
            launch_evidence,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            token=correlation_token,
            private_output_ref=private_output_ref,
        )

        with mock.patch.dict(
            "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": correlation_token}
        ):
            mismatch_exit, mismatch_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-unrelated-session",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="c" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="unrelated-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )
        self.assertEqual(mismatch_exit, 1)
        self.assertIn(
            "does not match confirmed runtime invocation",
            " ".join(mismatch_report["blockers"]),
        )
        self.assertFalse(
            (
                lane_root
                / ".speculoos"
                / "manege"
                / "docs"
                / "evidence"
                / "correlation-cursor-runtime.json"
            ).exists()
        )

        with mock.patch.dict(
            "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": correlation_token}
        ):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-attested",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="d" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="private-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )

        evidence_path = (
            lane_root
            / ".speculoos"
            / "manege"
            / "docs"
            / "evidence"
            / "worker-cursor-attested.json"
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "worker_output_ready")
        self.assertEqual(report["role_binding"]["role"], "code_model")
        self.assertEqual(report["model_evidence"]["selector"], "composer-2.5")
        self.assertEqual(report["model_attestation"]["actual_model"], "Composer 2.5")
        self.assertTrue(report["model_attestation"]["session_correlated"])
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["model_attestation"]["status"], "verified")
        self.assertTrue(evidence["runtime_correlation"]["verified"])
        self.assertEqual(
            evidence["runtime_correlation"]["sha256"],
            hashlib.sha256(correlation_token.encode()).hexdigest(),
        )
        self.assertTrue(evidence["runtime_correlation"]["consumed"])
        claim_path = (
            lane_root
            / ".speculoos"
            / "manege"
            / "docs"
            / "evidence"
            / "correlation-cursor-runtime.json"
        )
        claim = json.loads(claim_path.read_text(encoding="utf-8"))
        self.assertEqual(claim["kind"], "manege_runtime_correlation_consumption_evidence")
        self.assertEqual(claim["status"], "consumed")
        self.assertTrue(claim["safety_boundary"]["atomic_single_use_claim"])
        self.assertNotIn(correlation_token, json.dumps(claim))
        self.assertNotIn(correlation_token, serialized)
        self.assertNotIn(str(private_stream), serialized)
        self.assertNotIn("private-session-id", serialized)
        self.assertNotIn("/private/worktree", serialized)
        self.assertNotIn("private answer", serialized)
        self.assertNotIn("apiKeySource", serialized)

        with mock.patch.dict(
            "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": correlation_token}
        ):
            replay_code, replay_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-token-replay",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="d" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="private-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )
        self.assertEqual(replay_code, 1)
        self.assertIn("already been consumed", " ".join(replay_report["blockers"]))
        self.assertFalse(
            (
                lane_root
                / ".speculoos"
                / "manege"
                / "docs"
                / "evidence"
                / "worker-cursor-token-replay.json"
            ).exists()
        )

        claim_path.unlink()
        with (
            mock.patch.dict(
                "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": correlation_token}
            ),
            mock.patch("speculoos.workflow_plans.os.open", side_effect=FileExistsError),
        ):
            race_code, race_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-token-race",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="d" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="private-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )
        self.assertEqual(race_code, 1)
        self.assertIn("already been consumed", " ".join(race_report["blockers"]))
        self.assertFalse(
            (
                lane_root
                / ".speculoos"
                / "manege"
                / "docs"
                / "evidence"
                / "worker-cursor-token-race.json"
            ).exists()
        )

        with mock.patch.dict(
            "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": "unrelated-token"}
        ):
            mismatch_code, mismatch_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-token-mismatch",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="d" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="private-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )
        self.assertEqual(mismatch_code, 1)
        self.assertIn("does not match invocation evidence", " ".join(mismatch_report["blockers"]))

        invocation_path = repo / invocation_evidence
        unrelated = json.loads(invocation_path.read_text(encoding="utf-8"))
        unrelated["task"] = "unrelated-task"
        invocation_path.write_text(json.dumps(unrelated), encoding="utf-8")
        with mock.patch.dict(
            "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": correlation_token}
        ):
            unrelated_code, unrelated_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-unrelated-invocation",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="d" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="private-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )
        self.assertEqual(unrelated_code, 1)
        self.assertIn("unrelated to launch/task", " ".join(unrelated_report["blockers"]))

    def test_manege_runtime_adapter_blocks_cursor_actual_model_mismatch(self) -> None:
        repo = self.make_repo()
        shutil.copy(
            Path(__file__).resolve().parents[1] / ".speculoos" / "role-models.yaml",
            repo / ".speculoos" / "role-models.yaml",
        )
        (repo / ".speculoos" / "cursor-model-catalog.json").write_text(
            json.dumps(cursor_catalog_evidence("composer-2.5")),
            encoding="utf-8",
        )
        private_stream = repo / "private-cursor-stream.jsonl"
        private_stream.write_text(
            json.dumps(
                {
                    "type": "system",
                    "subtype": "init",
                    "model": "Composer 2.5 Fast",
                    "session_id": "private-session-id",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        correlation_token = "private-runtime-correlation-token"
        private_output_ref = "openclaw-private://sessions/speculoos/pr-297/cursor"
        invocation_evidence = self.write_runtime_invocation_evidence(
            lane_root,
            launch_evidence,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            token=correlation_token,
            private_output_ref=private_output_ref,
        )

        with mock.patch.dict(
            "os.environ", {"SPECULOOS_RUNTIME_CORRELATION_TOKEN": correlation_token}
        ):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-adapter",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    runtime_invocation_evidence=invocation_evidence,
                    worker_id="cursor-mismatch",
                    backend="cursor-composer",
                    private_output_ref=private_output_ref,
                    output_sha256="e" * 64,
                    result="completed",
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    max_changed_files="10",
                    role="code_model",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    cursor_stream_json=str(private_stream.resolve()),
                    expected_cursor_session_id="private-session-id",
                    confirm_runtime_adapter=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("does not match", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["worker_output_evidence_written"])

    def test_manege_runtime_adapter_writes_codex_worker_evidence_with_contract(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-250-manege-runtime-adapter-contract",
            launch_id="codex",
            backend="codex-openclaw",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-adapter",
                task="pr-250-manege-runtime-adapter-contract",
                launch_evidence=launch_evidence,
                worker_id="codex",
                backend="codex-openclaw",
                private_output_ref="openclaw-private://sessions/speculoos/pr-250/codex",
                output_sha256="c" * 64,
                result="completed",
                summary="Runtime adapter recorded private Codex worker evidence.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_runtime_adapter=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-codex.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "worker_output_ready")
        self.assertEqual(report["runtime_adapter"]["key"], "codex-openclaw")
        self.assertEqual(report["runtime_adapter"]["supported_compagnons"], ["codex-handoff"])
        self.assertEqual(report["changed_files"], [])
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["executor_profile"]["compagnon"], "codex-handoff")
        self.assertEqual(evidence["runtime_adapter"]["key"], "codex-openclaw")
        self.assertFalse(evidence["safety_boundary"]["speculoos_provider_call_performed"])

    def test_manege_runtime_invoke_dry_run_keeps_no_execution_boundary(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-252-manege-runtime-invoke-gate",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-252-manege-runtime-invoke-gate",
                launch_evidence=launch_evidence,
                invoke_id="cursor",
                backend="cursor-composer",
                operator_command="python3 -c \"from pathlib import Path; Path('docs/invoked.md').write_text('nope')\"",
                operator_command_ref="openclaw-private://runtime/speculoos/pr-252/cursor-command",
                private_output_ref="openclaw-private://sessions/speculoos/pr-252/cursor",
                summary="Plan private runtime invocation.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=False,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "invoke-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertFalse(report["write_boundary"]["runtime_invocation_evidence_written"])
        self.assertFalse((lane_root / "docs" / "invoked.md").exists())
        self.assertFalse(evidence_path.exists())

    def test_manege_runtime_invoke_command_profile_dry_run_derives_private_refs(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-254-manege-runtime-command-profiles",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-254-manege-runtime-command-profiles",
                launch_evidence=launch_evidence,
                invoke_id="cursor",
                backend="cursor-composer",
                command_profile="cursor-composer",
                profile_runner=sys.executable,
                check_profile_runner=True,
                summary="Plan private runtime profile invocation.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=False,
                dry_run=False,
            ),
        )

        expected_ref = (
            "openclaw-private://runtime/fr-meyer/speculoos/"
            "pr-254-manege-runtime-command-profiles/docs/cursor/"
            "cursor-composer/cursor-composer-command"
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["command_profile"]["key"], "cursor-composer")
        self.assertTrue(report["command_profile"]["operator_command_ref_defaulted"])
        self.assertTrue(report["command_profile"]["private_output_ref_defaulted"])
        self.assertTrue(report["profile_runner_check"]["checked"])
        self.assertTrue(report["profile_runner_check"]["available"])
        self.assertEqual(report["profile_runner_check"]["resolution"], "explicit_path_executable")
        self.assertEqual(report["profile_runner_check"]["runner_path"], "not_committed")
        self.assertEqual(report["operator_command"]["source"], "command_profile")
        self.assertEqual(report["operator_command"]["ref"], expected_ref)
        self.assertNotIn(sys.executable, json.dumps(report))
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertFalse((lane_root / "docs" / "profile-invoked.md").exists())

    def test_manege_runtime_invoke_role_bound_plan_requires_exact_catalog_evidence(self) -> None:
        repo = self.make_repo()
        shutil.copy(
            Path(__file__).resolve().parents[1] / ".speculoos" / "role-models.yaml",
            repo / ".speculoos" / "role-models.yaml",
        )
        catalog = cursor_catalog_evidence()
        (repo / ".speculoos" / "cursor-model-catalog.json").write_text(
            json.dumps(catalog),
            encoding="utf-8",
        )
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-297-role-model-tmux-runtime",
                launch_evidence=launch_evidence,
                invoke_id="cursor-role-plan",
                backend="cursor-composer",
                role="code_model",
                session_backend="tmux",
                session_id="pr-297-code",
                model_evidence=".speculoos/cursor-model-catalog.json",
                operator_command="cursor-agent --model composer-2.5-standard",
                operator_command_ref="openclaw-private://runtime/speculoos/pr-297/code-command",
                private_output_ref="openclaw-private://sessions/speculoos/pr-297/code",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertEqual(report["role_binding"]["role"], "code_model")
        self.assertEqual(report["role_binding"]["session_backend"], "tmux")
        self.assertFalse(report["role_binding"]["model"]["fast"])
        self.assertTrue(report["model_evidence"]["catalog_verified"])
        self.assertEqual(report["session"]["id"], "pr-297-code")
        self.assertEqual(report["session"]["status"], "not_started")
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])

    def test_manege_runtime_invoke_role_bound_tmux_enforces_runtime_timeout(self) -> None:
        repo = self.make_repo()
        shutil.copy(
            Path(__file__).resolve().parents[1] / ".speculoos" / "role-models.yaml",
            repo / ".speculoos" / "role-models.yaml",
        )
        (repo / ".speculoos" / "cursor-model-catalog.json").write_text(
            json.dumps(cursor_catalog_evidence()),
            encoding="utf-8",
        )
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        tmux_evidence = {
            "status": "started",
            "argv_sha256": "a" * 64,
            "workdir_sha256": "b" * 64,
            "timeout_seconds": 30,
        }

        def launch_with_stream(*args: Any, **kwargs: Any) -> dict[str, Any]:
            Path(kwargs["output_path"]).write_text(
                json.dumps(
                    {
                        "type": "system",
                        "subtype": "init",
                        "model": "Composer 2.5",
                        "session_id": "private-session-id",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            return tmux_evidence

        with mock.patch(
            "speculoos.workflow_plans.launch_tmux", side_effect=launch_with_stream
        ) as launcher:
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="runtime-invoke",
                    task="pr-297-role-model-tmux-runtime",
                    launch_evidence=launch_evidence,
                    invoke_id="cursor-role-live",
                    backend="cursor-composer",
                    role="code_model",
                    session_backend="tmux",
                    session_id="pr-297-code",
                    model_evidence=".speculoos/cursor-model-catalog.json",
                    operator_command="cursor-agent --model composer-2.5-standard",
                    operator_command_ref="openclaw-private://runtime/speculoos/pr-297/code-command",
                    private_output_ref="openclaw-private://sessions/speculoos/pr-297/code",
                    cursor_stream_json=str((repo / "private-runtime-stream.jsonl").resolve()),
                    expected_launch_head_sha=head_sha,
                    expected_current_head_sha=head_sha,
                    timeout_seconds="30",
                    max_output_bytes="12000",
                    max_changed_files="10",
                    confirm_invoke=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "runtime_invoked")
        self.assertEqual(report["session"]["timeout_seconds"], 30)
        launcher.assert_called_once()
        launch_args, launch_kwargs = launcher.call_args
        self.assertEqual(launch_args[0], "pr-297-code")
        self.assertEqual(Path(launch_args[1]).resolve(), lane_root.resolve())
        self.assertEqual(launch_args[2], ["cursor-agent", "--model", "composer-2.5-standard"])
        self.assertEqual(launch_kwargs["timeout_seconds"], 30)
        self.assertTrue(launch_kwargs["confirm"])
        self.assertTrue(Path(launch_kwargs["output_path"]).is_absolute())
        correlation_token = launch_kwargs["environment"]["SPECULOOS_RUNTIME_CORRELATION_TOKEN"]
        self.assertGreaterEqual(len(correlation_token), 32)
        invocation_path = (
            lane_root
            / ".speculoos"
            / "manege"
            / "docs"
            / "evidence"
            / "invoke-cursor-role-live.json"
        )
        invocation = json.loads(invocation_path.read_text(encoding="utf-8"))
        self.assertTrue(invocation["safety_boundary"]["session_start_confirmed"])
        self.assertEqual(
            invocation["runtime_correlation"]["sha256"],
            hashlib.sha256(correlation_token.encode()).hexdigest(),
        )
        self.assertEqual(
            invocation["session"]["cursor_session_sha256"],
            hashlib.sha256("private-session-id".encode()).hexdigest(),
        )
        self.assertTrue(invocation["session"]["cursor_init_attested"])
        serialized = json.dumps({"report": report, "invocation": invocation})
        self.assertNotIn(correlation_token, serialized)

    def test_manege_runtime_invoke_role_bound_plan_rejects_generic_selector(self) -> None:
        repo = self.make_repo()
        shutil.copy(
            Path(__file__).resolve().parents[1] / ".speculoos" / "role-models.yaml",
            repo / ".speculoos" / "role-models.yaml",
        )
        catalog = cursor_catalog_evidence("default")
        (repo / ".speculoos" / "cursor-model-catalog.json").write_text(
            json.dumps(catalog),
            encoding="utf-8",
        )
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-297-role-model-tmux-runtime",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(
            ["git", "-C", str(lane_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-297-role-model-tmux-runtime",
                launch_evidence=launch_evidence,
                invoke_id="cursor-role-plan",
                backend="cursor-composer",
                role="code_model",
                session_backend="tmux",
                session_id="pr-297-code",
                model_evidence=".speculoos/cursor-model-catalog.json",
                operator_command="cursor-agent --model default",
                operator_command_ref="openclaw-private://runtime/speculoos/pr-297/code-command",
                private_output_ref="openclaw-private://sessions/speculoos/pr-297/code",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("generic/default", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])

    def test_manege_runtime_invoke_executes_operator_command_with_sanitized_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-252-manege-runtime-invoke-gate",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-252-manege-runtime-invoke-gate",
                launch_evidence=launch_evidence,
                invoke_id="cursor",
                backend="cursor-composer",
                operator_command=(
                    "python3 -c \"from pathlib import Path; "
                    "Path('docs').mkdir(exist_ok=True); "
                    "Path('docs/invoked.md').write_text('ok'); "
                    "print('PRIVATE OUTPUT')\""
                ),
                operator_command_ref="openclaw-private://runtime/speculoos/pr-252/cursor-command",
                private_output_ref="openclaw-private://sessions/speculoos/pr-252/cursor",
                summary="Invoked private runtime adapter.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "invoke-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "runtime_invoked")
        self.assertTrue(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertTrue(report["write_boundary"]["runtime_invocation_evidence_written"])
        self.assertFalse(report["write_boundary"]["speculoos_provider_call_performed"])
        self.assertEqual(report["changed_files"], ["docs/invoked.md"])
        self.assertEqual(report["operator_command"]["status"], "passed")
        self.assertIsNotNone(report["operator_command"]["stdout_sha256"])
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["kind"], "manege_runtime_invocation_evidence")
        self.assertEqual(evidence["backend"]["key"], "cursor-composer")
        self.assertEqual(evidence["operator_command"]["ref"], "openclaw-private://runtime/speculoos/pr-252/cursor-command")
        self.assertEqual(evidence["private_output"]["ref"], "openclaw-private://sessions/speculoos/pr-252/cursor")
        self.assertEqual(evidence["changed_files"], ["docs/invoked.md"])
        self.assertTrue(evidence["next_evidence"]["worker_output_required"])
        self.assertFalse(evidence["private_boundary"]["committed_command_material"])
        self.assertEqual(evidence["private_boundary"]["raw_operator_command"], "not_committed")
        self.assertEqual(evidence["private_boundary"]["raw_stdout"], "not_committed")
        self.assertNotIn("PRIVATE OUTPUT", serialized)
        self.assertNotIn("Path('docs/invoked.md')", serialized)

    def test_manege_runtime_invoke_command_profile_executes_generated_launcher(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-254-manege-runtime-command-profiles",
            backend="cursor-composer",
        )
        helper_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "profile_runner.py"
        helper_path.write_text(
            "\n".join(
                [
                    "import argparse",
                    "from pathlib import Path",
                    "parser = argparse.ArgumentParser()",
                    "parser.add_argument('--contract')",
                    "parser.add_argument('--profile')",
                    "parser.add_argument('--backend')",
                    "parser.add_argument('--launch-evidence')",
                    "parser.add_argument('--task')",
                    "parser.add_argument('--lane')",
                    "parser.add_argument('--invoke-id')",
                    "parser.add_argument('--operator-command-ref')",
                    "parser.add_argument('--private-output-ref')",
                    "parser.add_argument('--session-ref')",
                    "args = parser.parse_args()",
                    "Path('docs').mkdir(exist_ok=True)",
                    "Path('docs/profile-invoked.md').write_text(f'{args.profile}:{args.backend}', encoding='utf-8')",
                    "print('PRIVATE PROFILE OUTPUT')",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-254-manege-runtime-command-profiles",
                launch_evidence=launch_evidence,
                invoke_id="cursor",
                backend="cursor-composer",
                command_profile="cursor-composer",
                profile_runner=f"{sys.executable} {helper_path}",
                profile_session_ref="openclaw-private://sessions/speculoos/pr-254/cursor",
                summary="Invoked private runtime profile.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "invoke-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "runtime_invoked")
        self.assertEqual(report["command_profile"]["key"], "cursor-composer")
        self.assertEqual(report["command_profile"]["session_ref"], "openclaw-private://sessions/speculoos/pr-254/cursor")
        self.assertEqual(report["operator_command"]["source"], "command_profile")
        self.assertEqual(report["operator_command"]["profile"], "cursor-composer")
        self.assertTrue(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertEqual(report["changed_files"], ["docs/profile-invoked.md"])
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["command_profile"]["launcher_contract"], "speculoos-runtime-profile-v1")
        self.assertEqual(evidence["private_boundary"]["generated_operator_command"], "not_committed")
        self.assertEqual(evidence["private_boundary"]["profile_runner_path"], "not_committed")
        self.assertNotIn("PRIVATE PROFILE OUTPUT", serialized)
        self.assertNotIn(str(helper_path), serialized)

    def test_manege_runtime_invoke_check_profile_runner_blocks_missing_runner(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-256-manege-runtime-profile-runner-dogfood",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-256-manege-runtime-profile-runner-dogfood",
                launch_evidence=launch_evidence,
                invoke_id="cursor",
                backend="cursor-composer",
                command_profile="cursor-composer",
                profile_runner="definitely-missing-speculoos-runtime-profile-runner",
                check_profile_runner=True,
                profile_session_ref="openclaw-private://sessions/speculoos/pr-256/cursor",
                summary="Check private runtime profile runner availability.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "invoke-cursor.json"
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("profile runner availability check failed", report["blockers"])
        self.assertTrue(report["profile_runner_check"]["checked"])
        self.assertFalse(report["profile_runner_check"]["available"])
        self.assertEqual(report["profile_runner_check"]["resolution"], "path_lookup_missing")
        self.assertEqual(report["profile_runner_check"]["runner_path"], "not_committed")
        self.assertEqual(report["operator_command"]["status"], "not_executed")
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertFalse(evidence_path.exists())
        self.assertFalse((lane_root / "docs" / "profile-invoked.md").exists())

    def test_manege_runtime_invoke_reports_unsupported_command_profile_as_json_blocker(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-262-runtime-profile-json-diagnostics",
            backend="codex-openclaw",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-262-runtime-profile-json-diagnostics",
                launch_evidence=launch_evidence,
                invoke_id="codex",
                backend="codex-openclaw",
                command_profile="not-a-profile",
                profile_runner="speculoos-runtime-profile",
                check_profile_runner=True,
                profile_session_ref="openclaw-private://sessions/speculoos/pr-262/codex",
                summary="Check unsupported runtime profile diagnostics.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "invoke-codex.json"
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("--command-profile must be supported", report["blockers"])
        self.assertEqual(report["operator_command"]["status"], "not_executed")
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertFalse(evidence_path.exists())

    def test_manege_runtime_invoke_blocks_dirty_payload_before_operator_command(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-252-manege-runtime-invoke-gate",
            backend="cursor-composer",
        )
        dirty_path = lane_root / "docs" / "preexisting.md"
        dirty_path.parent.mkdir(parents=True, exist_ok=True)
        dirty_path.write_text("dirty", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-invoke",
                task="pr-252-manege-runtime-invoke-gate",
                launch_evidence=launch_evidence,
                invoke_id="cursor",
                backend="cursor-composer",
                operator_command="python3 -c \"from pathlib import Path; Path('docs/invoked.md').write_text('nope')\"",
                operator_command_ref="openclaw-private://runtime/speculoos/pr-252/cursor-command",
                private_output_ref="openclaw-private://sessions/speculoos/pr-252/cursor",
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_invoke=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("clean payload", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["speculoos_operator_command_executed"])
        self.assertFalse((lane_root / "docs" / "invoked.md").exists())

    def test_manege_session_ref_writes_sanitized_completed_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-268-manege-session-lifecycle",
            launch_id="codex",
            backend="codex-openclaw",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-268-manege-session-lifecycle",
                session_action="complete",
                launch_evidence=launch_evidence,
                session_id="codex",
                session_ref="openclaw-private://sessions/speculoos/pr-268/codex",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="codex-openclaw",
                command_profile="codex-openclaw",
                reason_code="completed",
                summary="Codex private session completed.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "session-codex.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "session_ref_recorded")
        self.assertEqual(report["state"], "completed")
        self.assertTrue(report["write_boundary"]["session_ref_evidence_written"])
        self.assertFalse(report["write_boundary"]["host_session_spawned"])
        self.assertEqual(report["session"]["ref"], "openclaw-private://sessions/speculoos/pr-268/codex")
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["kind"], "manege_private_session_ref_evidence")
        self.assertEqual(evidence["state"], "completed")
        self.assertTrue(evidence["session"]["terminal"])
        self.assertEqual(evidence["backend"]["runtime_policy"], "operator_local_private_session")
        self.assertFalse(evidence["command_profile"]["generated_argv_committed"])
        self.assertEqual(evidence["private_boundary"]["raw_transcripts"], "not_committed")
        self.assertNotIn("/usr/bin/codex", serialized)
        self.assertNotIn("OPENAI_API_KEY", serialized)
        self.assertNotIn("transcript_text", serialized)

        list_exit, list_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-268-manege-session-lifecycle",
                session_action="list",
                session_ref_evidence=[f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/session-codex.json"],
            ),
        )
        self.assertEqual(list_exit, 0)
        self.assertEqual(list_report["status"], "ok")
        self.assertEqual(list_report["sessions"][0]["state"], "completed")

    def test_manege_session_ref_blocks_stale_previous_launch_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        original_launch = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-269-manege-session-ref-dogfood",
            launch_id="cursor",
            backend="cursor-composer",
        )
        refreshed_launch = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-269-manege-session-ref-dogfood",
            launch_id="cursor-refresh",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        seed_exit, seed_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="create",
                launch_evidence=original_launch,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-269/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code=None,
                summary="Cursor private session created.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(seed_exit, 0)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="running",
                launch_evidence=refreshed_launch,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-269/cursor",
                previous_session_ref_evidence=seed_report["session_ref_evidence_file"],
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code=None,
                summary="Cursor private session running from stale previous evidence.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("launch_evidence must match", " ".join(report["blockers"]))

    def test_manege_session_ref_blocks_create_after_previous_state(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-269-manege-session-ref-dogfood",
            launch_id="cursor",
            backend="cursor-composer",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        seed_exit, seed_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="running",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-269/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code=None,
                summary="Cursor private session running.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(seed_exit, 0)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="create",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-269/cursor",
                previous_session_ref_evidence=seed_report["session_ref_evidence_file"],
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code=None,
                summary="Cursor private session duplicate create.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("session action create cannot use", " ".join(report["blockers"]))

    def test_manege_session_ref_requires_reason_for_cancel_timeout_or_fail(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-269-manege-session-ref-dogfood",
            launch_id="codex",
            backend="codex-openclaw",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="timeout",
                launch_evidence=launch_evidence,
                session_id="codex",
                session_ref="openclaw-private://sessions/speculoos/pr-269/codex",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="codex-openclaw",
                command_profile="codex-openclaw",
                reason_code=None,
                summary="Codex private session timed out.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("--session-action timeout needs --reason-code", " ".join(report["blockers"]))
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "session-codex.json").exists())

    def test_manege_session_ref_list_rejects_terminal_evidence_without_reason(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-269-manege-session-ref-dogfood",
            launch_id="codex",
            backend="codex-openclaw",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        session_exit, session_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="timeout",
                launch_evidence=launch_evidence,
                session_id="codex",
                session_ref="openclaw-private://sessions/speculoos/pr-269/codex",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="codex-openclaw",
                command_profile="codex-openclaw",
                reason_code="runner_timeout",
                summary="Codex private session timed out.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(session_exit, 0)
        self.assertEqual(session_report["state"], "timeout")
        self.assertEqual(session_report["reason_code"], "runner_timeout")

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "session-codex.json"
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        del evidence["reason_code"]
        evidence_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        list_exit, list_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-269-manege-session-ref-dogfood",
                session_action="list",
                session_ref_evidence=[f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/session-codex.json"],
            ),
        )

        self.assertEqual(list_exit, 1)
        self.assertEqual(list_report["status"], "blocked")
        self.assertIn("reason_code is required for timeout", " ".join(list_report["blockers"]))

    def test_manege_admit_worker_carries_completed_session_lifecycle_to_report(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-268-manege-session-lifecycle",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        docs_path = lane_root / "docs" / "session.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Session\n", encoding="utf-8")

        worker_exit, _worker_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-268-manege-session-lifecycle",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-268/cursor",
                output_sha256="d" * 64,
                result="completed",
                summary="Worker completed with a private session ref.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )
        self.assertEqual(worker_exit, 0)

        session_exit, session_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-268-manege-session-lifecycle",
                session_action="complete",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-268/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code="completed",
                summary="Cursor private session completed.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(session_exit, 0)
        self.assertEqual(session_report["state"], "completed")

        worker_evidence = f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/worker-cursor.json"
        session_evidence = f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/session-cursor.json"
        admit_exit, admit_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="admit-worker",
                task="pr-268-manege-session-lifecycle",
                worker_output_evidence=worker_evidence,
                session_ref_evidence=session_evidence,
                admission_id="cursor",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_admission=True,
                dry_run=False,
            ),
        )

        run_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-cursor.json"
        self.assertEqual(admit_exit, 0)
        self.assertEqual(admit_report["status"], "admitted")
        self.assertEqual(admit_report["session_lifecycle"]["state"], "completed")
        run_evidence = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(run_evidence["worker_admission"]["session_lifecycle"]["state"], "completed")
        self.assertEqual(
            run_evidence["worker_admission"]["session_lifecycle"]["ref"],
            "openclaw-private://sessions/speculoos/pr-268/cursor",
        )

        report_exit, integration_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="report",
                task="pr-268-manege-session-lifecycle",
                run_evidence=[f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/run-cursor.json"],
                expected_base="dev",
                conflict_policy="serialize",
            ),
        )
        self.assertEqual(report_exit, 0)
        self.assertEqual(integration_report["status"], "ready")
        self.assertEqual(integration_report["lanes"][0]["session_lifecycle"]["state"], "completed")
        self.assertEqual(integration_report["integration_report"]["accepted_lanes"], ["docs"])

    def test_manege_admit_worker_blocks_cancelled_session_lifecycle(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-268-manege-session-lifecycle",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        docs_path = lane_root / "docs" / "cancelled.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Cancelled\n", encoding="utf-8")

        worker_exit, _worker_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-268-manege-session-lifecycle",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-268/cursor",
                output_sha256="e" * 64,
                result="completed",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )
        self.assertEqual(worker_exit, 0)

        session_exit, session_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-268-manege-session-lifecycle",
                session_action="cancel",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-268/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code="operator_cancelled",
                summary="Cursor private session was cancelled.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(session_exit, 0)
        self.assertEqual(session_report["state"], "cancelled")

        admit_exit, admit_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="admit-worker",
                task="pr-268-manege-session-lifecycle",
                worker_output_evidence=f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
                session_ref_evidence=f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/session-cursor.json",
                admission_id="cursor",
                max_changed_files="10",
                confirm_admission=True,
                dry_run=False,
            ),
        )

        self.assertEqual(admit_exit, 1)
        self.assertEqual(admit_report["status"], "blocked")
        self.assertIn("state must be completed before worker admission (got cancelled)", " ".join(admit_report["blockers"]))
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-cursor.json").exists())

    def test_manege_worker_registry_reports_handoff_required_after_cancelled_session(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-271-manege-worker-registry-handoff-gate",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        session_exit, session_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-271-manege-worker-registry-handoff-gate",
                session_action="cancel",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-271/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code="operator_cancelled",
                summary="Cursor private session was cancelled.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(session_exit, 0)

        registry_exit, registry_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-registry",
                task="pr-271-manege-worker-registry-handoff-gate",
                registry_id="retry",
                launch_evidence=[],
                session_ref_evidence=[session_report["session_ref_evidence_file"]],
                worker_output_evidence=[],
                run_evidence=[],
                confirm_registry=True,
                dry_run=False,
            ),
        )

        registry_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-registry-retry.json"
        self.assertEqual(registry_exit, 0)
        self.assertEqual(registry_report["status"], "registry_ready")
        self.assertEqual(registry_report["flow"]["state"], "handoff_required")
        self.assertEqual(registry_report["flow"]["next_action"], "handoff-gate")
        self.assertTrue(registry_report["flow"]["handoff_gate_allowed"])
        self.assertTrue(registry_path.exists())
        registry_evidence = json.loads(registry_path.read_text(encoding="utf-8"))
        self.assertEqual(registry_evidence["kind"], "manege_worker_registry_evidence")
        self.assertEqual(registry_evidence["flow"]["latest_terminal_reason_code"], "operator_cancelled")
        self.assertEqual(registry_evidence["attempts"][0]["reason_code"], "operator_cancelled")

    def test_manege_handoff_gate_writes_followup_handoff_after_terminal_session(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-271-manege-worker-registry-handoff-gate",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()

        session_exit, session_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-271-manege-worker-registry-handoff-gate",
                session_action="cancel",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-271/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code="operator_cancelled",
                summary="Cursor private session was cancelled.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(session_exit, 0)

        registry_exit, registry_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-registry",
                task="pr-271-manege-worker-registry-handoff-gate",
                registry_id="retry",
                launch_evidence=[],
                session_ref_evidence=[session_report["session_ref_evidence_file"]],
                worker_output_evidence=[],
                run_evidence=[],
                confirm_registry=True,
                dry_run=False,
            ),
        )
        self.assertEqual(registry_exit, 0)

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor"):
            handoff_exit, handoff_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="handoff-gate",
                    task="pr-271-manege-worker-registry-handoff-gate",
                    worker_registry_evidence=registry_report["worker_registry_evidence_file"],
                    lane_manifest=manifest,
                    handoff_id="cursor-retry",
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    objective="Retry the docs lane after a cancelled session.",
                    context_ref=["docs/carte-blanche-roadmap.md"],
                    allowed_paths=["docs"],
                    validations=["python3 -m unittest tests.test_workflow_plans -q"],
                    expected_output=["follow-up private transcript reference"],
                    require_compagnon_available=True,
                    max_changed_files="10",
                    confirm_handoff_gate=True,
                    dry_run=False,
                ),
            )

        handoff_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "handoff-cursor-retry.json"
        self.assertEqual(handoff_exit, 0)
        self.assertEqual(handoff_report["status"], "handoff_ready")
        self.assertEqual(handoff_report["worker_registry"]["flow_state"], "handoff_required")
        self.assertTrue(handoff_report["handoff_gate"]["allowed"])
        self.assertTrue(handoff_path.exists())
        handoff_evidence = json.loads(handoff_path.read_text(encoding="utf-8"))
        self.assertEqual(
            handoff_evidence["worker_registry"]["source_worker_registry_evidence"],
            registry_report["worker_registry_evidence_file"],
        )
        self.assertEqual(handoff_evidence["handoff_gate"]["source"], "worker_registry")
        self.assertTrue(handoff_evidence["handoff_gate"]["allowed"])

    def test_manege_handoff_gate_blocks_admission_ready_worker_registry(self) -> None:
        repo = self.make_repo()
        self.write_compagnonnage(repo)
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-271-manege-worker-registry-handoff-gate",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        docs_path = lane_root / "docs" / "registry.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Registry\n", encoding="utf-8")

        worker_exit, _worker_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-271-manege-worker-registry-handoff-gate",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-271/cursor",
                output_sha256="f" * 64,
                result="completed",
                summary="Worker completed with private output.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )
        self.assertEqual(worker_exit, 0)

        session_exit, session_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="session-ref",
                task="pr-271-manege-worker-registry-handoff-gate",
                session_action="complete",
                launch_evidence=launch_evidence,
                session_id="cursor",
                session_ref="openclaw-private://sessions/speculoos/pr-271/cursor",
                previous_session_ref_evidence=None,
                session_ref_evidence=[],
                backend="cursor-composer",
                command_profile="cursor-composer",
                reason_code="completed",
                summary="Cursor private session completed.",
                expected_launch_head_sha=head_sha,
                timeout_seconds="30",
                confirm_session_ref=True,
                dry_run=False,
            ),
        )
        self.assertEqual(session_exit, 0)

        registry_exit, registry_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-registry",
                task="pr-271-manege-worker-registry-handoff-gate",
                registry_id="ready",
                launch_evidence=[],
                session_ref_evidence=[session_report["session_ref_evidence_file"]],
                worker_output_evidence=[f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/worker-cursor.json"],
                run_evidence=[],
                confirm_registry=True,
                dry_run=False,
            ),
        )
        self.assertEqual(registry_exit, 0)
        self.assertEqual(registry_report["flow"]["state"], "admission_ready")

        with mock.patch("speculoos.compagnonnage.shutil.which", return_value="/usr/bin/cursor"):
            handoff_exit, handoff_report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="handoff-gate",
                    task="pr-271-manege-worker-registry-handoff-gate",
                    worker_registry_evidence=registry_report["worker_registry_evidence_file"],
                    lane_manifest=manifest,
                    handoff_id="cursor-retry",
                    compagnon="cursor-composer",
                    compagnon_mode="implementation_handoff",
                    boussole_profile="balanced",
                    config_file=None,
                    objective="Retry the docs lane after a ready worker output.",
                    context_ref=["docs/carte-blanche-roadmap.md"],
                    allowed_paths=["docs"],
                    validations=["python3 -m unittest tests.test_workflow_plans -q"],
                    expected_output=["follow-up private transcript reference"],
                    require_compagnon_available=True,
                    max_changed_files="10",
                    confirm_handoff_gate=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(handoff_exit, 1)
        self.assertEqual(handoff_report["status"], "blocked")
        self.assertIn("flow state must be handoff_required", " ".join(handoff_report["blockers"]))

    def test_manege_runtime_adapter_blocks_tampered_launch_profile(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-250-manege-runtime-adapter-contract",
            launch_id="codex",
            backend="codex-openclaw",
        )
        launch_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "launch-codex.json"
        launch_payload = json.loads(launch_path.read_text(encoding="utf-8"))
        launch_payload["executor_profile"]["compagnon"] = "cursor-composer"
        launch_path.write_text(json.dumps(launch_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-adapter",
                task="pr-250-manege-runtime-adapter-contract",
                launch_evidence=launch_evidence,
                worker_id="codex",
                backend="codex-openclaw",
                private_output_ref="openclaw-private://sessions/speculoos/pr-250/codex",
                output_sha256="c" * 64,
                result="completed",
                max_changed_files="10",
                confirm_runtime_adapter=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("support the launch Compagnon", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["worker_output_evidence_written"])
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-codex.json").exists())

    def test_manege_runtime_adapter_blocks_missing_launch_profile_fields(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-250-manege-runtime-adapter-contract",
            launch_id="codex",
            backend="codex-openclaw",
        )
        launch_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "launch-codex.json"
        launch_payload = json.loads(launch_path.read_text(encoding="utf-8"))
        del launch_payload["executor_profile"]["adapter_key"]
        del launch_payload["executor_profile"]["permission_tier"]
        launch_path.write_text(json.dumps(launch_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="runtime-adapter",
                task="pr-250-manege-runtime-adapter-contract",
                launch_evidence=launch_evidence,
                worker_id="codex",
                backend="codex-openclaw",
                private_output_ref="openclaw-private://sessions/speculoos/pr-250/codex",
                output_sha256="c" * 64,
                result="completed",
                max_changed_files="10",
                confirm_runtime_adapter=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        blocker_text = " ".join(report["blockers"])
        self.assertIn("executor_profile.adapter_key", blocker_text)
        self.assertIn("executor_profile.permission_tier", blocker_text)
        self.assertFalse(report["write_boundary"]["worker_output_evidence_written"])

    def test_manege_worker_output_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_handoff/worker-cursor.json")
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        serialized = json.dumps(payload)

        self.assertEqual(payload["kind"], "manege_runtime_worker_output_evidence")
        self.assertEqual(payload["backend"]["key"], "cursor-composer")
        self.assertTrue(payload["private_output"]["ref"].startswith("openclaw-private://"))
        self.assertFalse(payload["private_boundary"]["committed_command_material"])
        self.assertFalse(payload["safety_boundary"]["speculoos_executor_spawned"])
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("OPENAI_API_KEY", serialized)
        self.assertNotIn("transcript_text", serialized)

    def test_manege_runtime_adapter_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_handoff/runtime-adapter-codex-worker.json")
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        serialized = json.dumps(payload)

        self.assertEqual(payload["kind"], "manege_runtime_worker_output_evidence")
        self.assertEqual(payload["backend"]["key"], "codex-openclaw")
        self.assertEqual(payload["backend"]["source"], "runtime_adapter_contract")
        self.assertEqual(payload["runtime_adapter"]["key"], "codex-openclaw")
        self.assertTrue(payload["private_output"]["ref"].startswith("openclaw-private://"))
        self.assertFalse(payload["runtime_adapter"]["committed_command_material"])
        self.assertFalse(payload["safety_boundary"]["speculoos_executor_spawned"])
        self.assertNotIn("/usr/bin/codex", serialized)
        self.assertNotIn("OPENAI_API_KEY", serialized)
        self.assertNotIn("transcript_text", serialized)

    def test_manege_admit_worker_writes_run_evidence_for_report_flow(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-249-manege-worker-admission",
        )
        head_sha = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        docs_path = lane_root / "docs" / "usage.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Usage\n", encoding="utf-8")

        worker_exit, worker_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-249-manege-worker-admission",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-249/cursor",
                output_sha256="a" * 64,
                result="completed",
                summary="Worker completed and left one docs change.",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )
        self.assertEqual(worker_exit, 0)
        self.assertEqual(worker_report["status"], "worker_output_ready")

        worker_evidence = f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/worker-cursor.json"
        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="admit-worker",
                task="pr-249-manege-worker-admission",
                worker_output_evidence=worker_evidence,
                admission_id="cursor",
                expected_launch_head_sha=head_sha,
                expected_current_head_sha=head_sha,
                max_changed_files="10",
                confirm_admission=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-cursor.json"
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "admitted")
        self.assertTrue(report["write_boundary"]["run_evidence_written"])
        self.assertFalse(report["write_boundary"]["executor_spawned"])
        self.assertFalse(report["write_boundary"]["provider_call_performed"])
        self.assertEqual(report["changed_files"], ["docs/usage.md"])
        self.assertTrue(evidence_path.exists())
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        serialized = json.dumps(evidence)
        self.assertEqual(evidence["kind"], "manege_lane_run_evidence")
        self.assertEqual(evidence["status"], "completed")
        self.assertEqual(evidence["run_id"], "cursor")
        self.assertEqual(evidence["head_sha"], head_sha)
        self.assertEqual(evidence["changed_files"], ["docs/usage.md"])
        self.assertEqual(evidence["commands"], [])
        self.assertEqual(evidence["worker_admission"]["source_worker_output_evidence"], worker_evidence)
        self.assertEqual(evidence["worker_admission"]["private_output"]["ref"], "openclaw-private://sessions/speculoos/pr-249/cursor")
        self.assertTrue(evidence["safety_boundary"]["worker_output_admitted"])
        self.assertFalse(evidence["safety_boundary"]["merge_performed"])
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("transcript_text", serialized)

        report_exit, integration_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="report",
                task="pr-249-manege-worker-admission",
                run_evidence=[f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/run-cursor.json"],
                expected_base="dev",
                conflict_policy="serialize",
            ),
        )
        self.assertEqual(report_exit, 0)
        self.assertEqual(integration_report["status"], "ready")
        self.assertEqual(integration_report["integration_report"]["accepted_lanes"], ["docs"])
        self.assertEqual(integration_report["lanes"][0]["run_id"], "cursor")

    def test_manege_admit_worker_blocks_changed_file_tampering(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-249-manege-worker-admission",
        )
        docs_path = lane_root / "docs" / "usage.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Usage\n", encoding="utf-8")

        worker_exit, _worker_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-249-manege-worker-admission",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-249/cursor",
                output_sha256="a" * 64,
                result="completed",
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )
        self.assertEqual(worker_exit, 0)
        worker_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "worker-cursor.json"
        worker_payload = json.loads(worker_path.read_text(encoding="utf-8"))
        worker_payload["changed_files"] = []
        worker_path.write_text(json.dumps(worker_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="admit-worker",
                task="pr-249-manege-worker-admission",
                worker_output_evidence=f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
                admission_id="cursor",
                max_changed_files="10",
                confirm_admission=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("actual lane changed files must match", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["run_evidence_written"])
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-cursor.json").exists())

    def test_manege_admit_worker_blocks_head_mismatch(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)
        launch_evidence = self.write_launch_evidence(
            lane_root,
            manifest,
            task="pr-249-manege-worker-admission",
        )
        docs_path = lane_root / "docs" / "usage.md"
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text("# Usage\n", encoding="utf-8")

        worker_exit, _worker_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="worker-output",
                task="pr-249-manege-worker-admission",
                launch_evidence=launch_evidence,
                worker_id="cursor",
                backend="cursor-composer",
                private_output_ref="openclaw-private://sessions/speculoos/pr-249/cursor",
                output_sha256="a" * 64,
                result="completed",
                max_changed_files="10",
                confirm_worker_output=True,
                dry_run=False,
            ),
        )
        self.assertEqual(worker_exit, 0)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="admit-worker",
                task="pr-249-manege-worker-admission",
                worker_output_evidence=f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
                admission_id="cursor",
                expected_current_head_sha="b" * 40,
                max_changed_files="10",
                confirm_admission=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("current_head_sha must match", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["run_evidence_written"])

    def test_manege_admit_worker_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_handoff/admitted-worker-cursor.json")
        payload = json.loads(fixture.read_text(encoding="utf-8"))
        serialized = json.dumps(payload)

        self.assertEqual(payload["kind"], "manege_lane_run_evidence")
        self.assertEqual(payload["worker_admission"]["source_worker_output_evidence"], "../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json")
        self.assertTrue(payload["worker_admission"]["private_output"]["ref"].startswith("openclaw-private://"))
        self.assertFalse(payload["private_boundary"]["committed_command_material"])
        self.assertFalse(payload["safety_boundary"]["executor_spawned"])
        self.assertNotIn("/usr/bin/cursor", serialized)
        self.assertNotIn("OPENAI_API_KEY", serialized)
        self.assertNotIn("transcript_text", serialized)

    def test_manege_run_blocks_timeout_and_writes_blocked_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                lane_manifest=manifest,
                run_id="timeout",
                run_command=["python3 -c 'import time; time.sleep(2)'"],
                timeout_seconds="1",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=True,
                dry_run=False,
            ),
        )

        evidence_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "run-timeout.json"
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["command_results"][0]["status"], "timeout")
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(evidence["status"], "blocked")
        self.assertFalse(evidence["safety_boundary"]["provider_call_performed"])

    def test_manege_gate_passes_non_overlapping_lane_evidence(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        cli_root, _cli_manifest = self.make_lane_manifest(repo, "cli")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["docs/usage.md"])
        cli_evidence = self.write_run_evidence(cli_root, "cli", changed_files=["src/speculoos/cli.py"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="gate",
                task="pr-239-manege-integration-gate",
                run_evidence=[docs_evidence, cli_evidence],
                conflict_policy="stop-on-overlap",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["merge_performed"])
        self.assertEqual(report["overlaps"], [])
        self.assertTrue(report["integration_gate"]["can_integrate_without_serialization"])
        self.assertFalse(report["integration_gate"]["requires_serialization"])

    def test_manege_gate_blocks_overlapping_lane_evidence_without_serialization(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        cli_root, _cli_manifest = self.make_lane_manifest(repo, "cli")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["README.md"])
        cli_evidence = self.write_run_evidence(cli_root, "cli", changed_files=["README.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="gate",
                task="pr-239-manege-integration-gate",
                run_evidence=[docs_evidence, cli_evidence],
                conflict_policy="stop-on-overlap",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["overlaps"], [{"path": "README.md", "lanes": ["cli", "docs"]}])
        self.assertIn("changed-file overlap", " ".join(report["blockers"]))
        self.assertFalse(report["integration_gate"]["can_integrate_without_serialization"])

    def test_manege_gate_allows_explicit_serialization_for_overlap(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        cli_root, _cli_manifest = self.make_lane_manifest(repo, "cli")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["README.md"])
        cli_evidence = self.write_run_evidence(cli_root, "cli", changed_files=["README.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="gate",
                task="pr-239-manege-integration-gate",
                run_evidence=[docs_evidence, cli_evidence],
                conflict_policy="serialize",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "serialization_required")
        self.assertTrue(report["integration_gate"]["requires_serialization"])
        self.assertTrue(report["integration_gate"]["can_integrate_with_serialization"])
        self.assertIn("serialized integration", " ".join(report["warnings"]))

    def test_manege_gate_blocks_unsafe_run_evidence_path(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="gate",
                task="pr-239-manege-integration-gate",
                run_evidence=["../../outside/.speculoos/manege/docs/evidence/run-smoke.json"],
                conflict_policy="stop-on-overlap",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("--run-evidence must stay relative and repo-safe", " ".join(report["blockers"]))

    def test_manege_gate_blocks_incomplete_lane_evidence(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["README.md"], status="blocked")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="gate",
                task="pr-239-manege-integration-gate",
                run_evidence=[docs_evidence],
                conflict_policy="stop-on-overlap",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("status must be completed", " ".join(report["blockers"]))

    def test_manege_sequence_plans_ready_serial_integration(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        cli_root, _cli_manifest = self.make_lane_manifest(repo, "cli")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["docs/usage.md"])
        cli_evidence = self.write_run_evidence(cli_root, "cli", changed_files=["src/speculoos/cli.py"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="sequence",
                task="pr-241-manege-sequence-gate",
                run_evidence=[docs_evidence, cli_evidence],
                conflict_policy="serialize",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertFalse(report["write_boundary"]["rebase_performed"])
        self.assertFalse(report["write_boundary"]["merge_performed"])
        self.assertEqual([step["lane"] for step in report["integration_sequence"]], ["docs", "cli"])
        self.assertFalse(report["integration_sequence"][0]["rebase_required"])
        self.assertTrue(report["sequence_gate"]["ready_for_serial_integration"])

    def test_manege_sequence_reports_rebase_required_when_base_advanced(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["docs/usage.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="sequence",
                task="pr-241-manege-sequence-gate",
                run_evidence=[docs_evidence],
                conflict_policy="serialize",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "rebase_required")
        self.assertEqual(report["facts"]["manege_sequence_rebase_required_count"], "1")
        self.assertTrue(report["integration_sequence"][0]["rebase_required"])
        self.assertIn("rebase lane branch", " ".join(report["integration_sequence"][0]["required_actions"]))
        self.assertFalse(report["write_boundary"]["branch_updated"])

    def test_manege_sequence_blocks_overlap_without_serialization(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        cli_root, _cli_manifest = self.make_lane_manifest(repo, "cli")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["README.md"])
        cli_evidence = self.write_run_evidence(cli_root, "cli", changed_files=["README.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="sequence",
                task="pr-241-manege-sequence-gate",
                run_evidence=[docs_evidence, cli_evidence],
                conflict_policy="stop-on-overlap",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["overlaps"], [{"path": "README.md", "lanes": ["cli", "docs"]}])
        self.assertIn("--conflict-policy serialize", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["merge_performed"])

    def test_manege_rebase_dry_run_keeps_lane_unchanged(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-244-manege-lane-rebase-execution",
                run_evidence=[evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=False,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertTrue(report["rebase_required"])
        self.assertEqual(report["old_head_sha"], old_head)
        self.assertEqual(report["new_head_sha"], old_head)
        self.assertFalse(report["write_boundary"]["rebase_performed"])
        self.assertFalse((lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "rebase-docs.json").exists())

    def test_manege_rebase_updates_lane_head_and_invalidates_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, manifest_ref = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        current_base = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "dev"], text=True).strip()
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-244-manege-lane-rebase-execution",
                run_evidence=[evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=True,
                dry_run=False,
            ),
        )

        rebase_path = lane_root / ".speculoos" / "manege" / "docs" / "evidence" / "rebase-docs.json"
        new_head = subprocess.check_output(["git", "-C", str(lane_root), "rev-parse", "HEAD"], text=True).strip()
        manifest = json.loads((repo / manifest_ref).read_text(encoding="utf-8"))
        rebase_evidence = json.loads(rebase_path.read_text(encoding="utf-8"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "rebased")
        self.assertNotEqual(new_head, old_head)
        self.assertEqual(report["new_head_sha"], new_head)
        self.assertTrue(report["write_boundary"]["rebase_performed"])
        self.assertTrue(report["write_boundary"]["branch_updated"])
        self.assertFalse(report["write_boundary"]["branch_pushed"])
        self.assertTrue(rebase_path.exists())
        self.assertEqual(rebase_evidence["kind"], "manege_lane_rebase_evidence")
        self.assertEqual(rebase_evidence["head"]["old_sha"], old_head)
        self.assertEqual(rebase_evidence["head"]["new_sha"], new_head)
        self.assertTrue(rebase_evidence["invalidated_evidence"]["fresh_run_required"])
        self.assertEqual(manifest["base"]["head_sha"], current_base)
        self.assertEqual(manifest["executor_status"], "invalidated_by_rebase")
        self.assertEqual(manifest["rebase"]["source_run_evidence"], evidence)
        self.assertTrue(manifest["rebase"]["fresh_exact_head_review_required"])

    def test_manege_rebase_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_lane_rebase/rebase-evidence.json")
        evidence = json.loads(fixture.read_text(encoding="utf-8"))

        self.assertEqual(evidence["kind"], "manege_lane_rebase_evidence")
        self.assertTrue(evidence["invalidated_evidence"]["fresh_run_required"])
        self.assertTrue(evidence["invalidated_evidence"]["fresh_exact_head_review_required"])
        serialized = json.dumps(evidence).lower()
        self.assertNotIn("token", serialized)
        self.assertNotIn("secret", serialized)
        self.assertNotIn("provider_payload", serialized)

    def test_manege_report_rejects_rebase_invalidated_run_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        exit_code, _rebase_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-245-manege-integration-reporting",
                run_evidence=[evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=True,
                dry_run=False,
            ),
        )
        self.assertEqual(exit_code, 0)

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="report",
                task="pr-245-manege-integration-reporting",
                run_evidence=[evidence],
                expected_base="dev",
                conflict_policy="serialize",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "attention_required")
        self.assertEqual(report["kind"], "manege_integration_report")
        self.assertEqual(report["integration_report"]["accepted_lane_count"], 0)
        self.assertEqual(report["integration_report"]["classification_counts"]["invalidated"], 1)
        self.assertEqual(report["lanes"][0]["classification"], "invalidated")
        self.assertFalse(report["lanes"][0]["rebase_lineage"]["satisfied"])
        self.assertIn("invalidated by lane rebase", " ".join(report["lanes"][0]["rejection_reasons"]))
        self.assertFalse(report["write_boundary"]["merge_performed"])

    def test_manege_report_accepts_fresh_run_after_rebase(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        old_evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        exit_code, rebase_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-245-manege-integration-reporting",
                run_evidence=[old_evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=True,
                dry_run=False,
            ),
        )
        self.assertEqual(exit_code, 0)
        exit_code, _run_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                lane_manifest=manifest,
                run_id="after-rebase",
                run_command=["python3 -c 'print(123)'"],
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=True,
                dry_run=False,
            ),
        )
        self.assertEqual(exit_code, 0)
        fresh_evidence = f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/run-after-rebase.json"

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="report",
                task="pr-245-manege-integration-reporting",
                run_evidence=[fresh_evidence],
                expected_base="dev",
                conflict_policy="serialize",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["integration_report"]["accepted_lane_count"], 1)
        self.assertEqual(report["integration_report"]["rejected_lane_count"], 0)
        self.assertEqual(report["lanes"][0]["classification"], "accepted")
        self.assertTrue(report["lanes"][0]["rebase_lineage"]["satisfied"])
        self.assertEqual(report["lanes"][0]["run_head_sha"], rebase_report["new_head_sha"])
        self.assertIn("exact-head review", " ".join(report["lanes"][0]["required_actions"]))

    def test_manege_report_rejects_overlapping_lanes_without_serialization(self) -> None:
        repo = self.make_repo()
        docs_root, _docs_manifest = self.make_lane_manifest(repo, "docs")
        cli_root, _cli_manifest = self.make_lane_manifest(repo, "cli")
        docs_evidence = self.write_run_evidence(docs_root, "docs", changed_files=["README.md"])
        cli_evidence = self.write_run_evidence(cli_root, "cli", changed_files=["README.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="report",
                task="pr-245-manege-integration-reporting",
                run_evidence=[docs_evidence, cli_evidence],
                expected_base="dev",
                conflict_policy="stop-on-overlap",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "attention_required")
        self.assertEqual(report["overlaps"], [{"path": "README.md", "lanes": ["cli", "docs"]}])
        self.assertEqual(report["integration_report"]["accepted_lane_count"], 0)
        self.assertEqual(report["integration_report"]["classification_counts"]["overlap_blocked"], 2)
        self.assertEqual({lane["classification"] for lane in report["lanes"]}, {"overlap_blocked"})
        self.assertFalse(report["write_boundary"]["branch_pushed"])

    def test_manege_report_fixture_is_sanitized(self) -> None:
        fixture = Path("tests/fixtures/manege_integration_report/report.json")
        report = json.loads(fixture.read_text(encoding="utf-8"))

        self.assertEqual(report["kind"], "manege_integration_report")
        self.assertEqual(report["integration_report"]["classification_counts"]["invalidated"], 1)
        self.assertEqual(report["integration_report"]["classification_counts"]["accepted"], 1)
        serialized = json.dumps(report).lower()
        self.assertNotIn("token", serialized)
        self.assertNotIn("secret", serialized)
        self.assertNotIn("provider_payload", serialized)

    def test_manege_rebase_blocks_payload_dirty_worktree(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        (lane_root / "dirty.txt").write_text("uncommitted payload\n", encoding="utf-8")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-244-manege-lane-rebase-execution",
                run_evidence=[evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=True,
                dry_run=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("non-evidence changes", " ".join(report["blockers"]))
        self.assertIn("dirty.txt", report["payload_changed_files"])
        self.assertFalse(report["write_boundary"]["rebase_performed"])

    def test_manege_integrate_blocks_rebase_invalidated_run_evidence(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        exit_code, rebase_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-244-manege-lane-rebase-execution",
                run_evidence=[evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=True,
                dry_run=False,
            ),
        )
        self.assertEqual(exit_code, 0)

        with mock.patch("speculoos.workflow_plans.collect_merge_plan") as plan:
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="integrate",
                    task="pr-244-manege-lane-rebase-execution",
                    run_evidence=[evidence],
                    pr="244",
                    expected_head_sha=rebase_report["new_head_sha"],
                    expected_base="dev",
                    expected_head_branch=None,
                    actor="mergeguez_dev_merge",
                    merge_method="merge",
                    delete_branch=True,
                    broker_command="mergeguez",
                    broker_repo="speculoos",
                    broker_with_project_token=True,
                    self_review_artifact=[],
                    expected_actor_login=None,
                    evidence_dir="tmp/speculoos/manege-integration",
                    confirm_merge=False,
                    confirm_branch_cleanup=False,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("invalidated by lane rebase", " ".join(report["blockers"]))
        self.assertFalse(report["rebase_lineage"]["satisfied"])
        plan.assert_not_called()

    def test_manege_run_after_rebase_satisfies_integration_lineage(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo, "docs")
        old_head = self.commit_lane_payload(lane_root)
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        exit_code, rebase_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="rebase",
                task="pr-244-manege-lane-rebase-execution",
                run_evidence=[evidence],
                rebase_id="docs",
                expected_base="dev",
                expected_old_head_sha=old_head,
                max_output_bytes="12000",
                confirm_rebase=True,
                dry_run=False,
            ),
        )
        self.assertEqual(exit_code, 0)

        exit_code, run_report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="run",
                lane_manifest=manifest,
                run_id="after-rebase",
                run_command=["python3 -c 'print(123)'"],
                timeout_seconds="30",
                max_output_bytes="12000",
                max_changed_files="10",
                confirm_run=True,
                dry_run=False,
            ),
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(run_report["rebase_evidence"]["evidence_file"], rebase_report["rebase_evidence_file"])
        fresh_evidence = f"../{lane_root.parent.name}/docs/.speculoos/manege/docs/evidence/run-after-rebase.json"
        merge_plan = {
            "status": "ok",
            "facts": {"review_evidence": "ready"},
            "warnings": [],
            "blockers": [],
            "checks": [],
            "auto_merge": {"eligible": True, "status": "eligible"},
        }

        with mock.patch("speculoos.workflow_plans.collect_merge_plan", return_value=merge_plan):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="integrate",
                    task="pr-244-manege-lane-rebase-execution",
                    run_evidence=[fresh_evidence],
                    pr="244",
                    expected_head_sha=rebase_report["new_head_sha"],
                    expected_base="dev",
                    expected_head_branch=None,
                    actor="mergeguez_dev_merge",
                    merge_method="merge",
                    delete_branch=True,
                    broker_command="mergeguez",
                    broker_repo="speculoos",
                    broker_with_project_token=True,
                    self_review_artifact=[],
                    expected_actor_login=None,
                    evidence_dir="tmp/speculoos/manege-integration",
                    confirm_merge=False,
                    confirm_branch_cleanup=False,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertTrue(report["rebase_lineage"]["satisfied"])
        self.assertEqual(report["run_head_sha"], rebase_report["new_head_sha"])

    def test_manege_integrate_plans_exact_head_lane_merge_without_writes(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        head_sha = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "refs/heads/speculoos/pr-238-docs"],
            text=True,
        ).strip()
        merge_plan = {
            "status": "ok",
            "facts": {"review_evidence": "ready"},
            "warnings": [],
            "blockers": [],
            "checks": [],
            "auto_merge": {"eligible": True, "status": "eligible"},
        }

        with mock.patch("speculoos.workflow_plans.collect_merge_plan", return_value=merge_plan) as plan:
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="integrate",
                    task="pr-243-manege-integrate-execution",
                    run_evidence=[evidence],
                    pr="243",
                    expected_head_sha=head_sha,
                    expected_base="dev",
                    expected_head_branch=None,
                    actor="mergeguez_dev_merge",
                    merge_method="merge",
                    delete_branch=True,
                    broker_command="mergeguez",
                    broker_repo="speculoos",
                    broker_with_project_token=True,
                    self_review_artifact=[],
                    expected_actor_login=None,
                    evidence_dir="tmp/speculoos/manege-integration",
                    confirm_merge=False,
                    confirm_branch_cleanup=False,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["lane"]["id"], "docs")
        self.assertEqual(report["integration_execution"]["expected_head_branch"], "speculoos/pr-238-docs")
        self.assertFalse(report["rebase_required"])
        self.assertFalse(report["write_boundary"]["merge_performed"])
        self.assertFalse(report["write_boundary"]["branch_cleanup_performed"])
        plan.assert_called_once()

    def test_manege_integrate_blocks_stale_lane_base_before_review_merge_plan(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        (repo / "base.txt").write_text("new base\n", encoding="utf-8")
        git(repo, "add", "base.txt")
        git(repo, "commit", "-m", "advance base")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        head_sha = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "refs/heads/speculoos/pr-238-docs"],
            text=True,
        ).strip()

        with mock.patch("speculoos.workflow_plans.collect_merge_plan") as plan:
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="integrate",
                    task="pr-243-manege-integrate-execution",
                    run_evidence=[evidence],
                    pr="243",
                    expected_head_sha=head_sha,
                    expected_base="dev",
                    expected_head_branch=None,
                    actor="mergeguez_dev_merge",
                    merge_method="merge",
                    delete_branch=True,
                    broker_command="mergeguez",
                    broker_repo="speculoos",
                    broker_with_project_token=True,
                    self_review_artifact=[],
                    expected_actor_login=None,
                    evidence_dir="tmp/speculoos/manege-integration",
                    confirm_merge=True,
                    confirm_branch_cleanup=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(report["rebase_required"])
        self.assertIn("rebase", " ".join(report["blockers"]))
        self.assertFalse(report["write_boundary"]["merge_performed"])
        plan.assert_not_called()

    def test_manege_integrate_confirm_delegates_merge_and_cleanup_executors(self) -> None:
        repo = self.make_repo()
        lane_root, _manifest = self.make_lane_manifest(repo, "docs")
        evidence = self.write_run_evidence(lane_root, "docs", changed_files=["docs/usage.md"])
        head_sha = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "refs/heads/speculoos/pr-238-docs"],
            text=True,
        ).strip()
        merge_plan = {
            "status": "ok",
            "facts": {"review_evidence": "ready"},
            "warnings": [],
            "blockers": [],
            "checks": [],
            "auto_merge": {"eligible": True, "status": "eligible"},
        }

        with (
            mock.patch("speculoos.workflow_plans.collect_merge_plan", return_value=merge_plan),
            mock.patch("speculoos.workflow_plans.collect_auto_merge_execute", return_value={"status": "merged"}) as merge,
            mock.patch("speculoos.workflow_plans.collect_branch_cleanup_execute", return_value={"status": "deleted"}) as cleanup,
        ):
            exit_code, report = self.run_command(
                manege_command,
                self.args(
                    repo,
                    manege_command="integrate",
                    task="pr-243-manege-integrate-execution",
                    run_evidence=[evidence],
                    pr="243",
                    expected_head_sha=head_sha,
                    expected_base="dev",
                    expected_head_branch=None,
                    actor="mergeguez_dev_merge",
                    merge_method="merge",
                    delete_branch=True,
                    broker_command="mergeguez",
                    broker_repo="speculoos",
                    broker_with_project_token=True,
                    self_review_artifact=[],
                    expected_actor_login=None,
                    evidence_dir="tmp/speculoos/manege-integration",
                    confirm_merge=True,
                    confirm_branch_cleanup=True,
                    dry_run=False,
                ),
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "integrated")
        self.assertTrue(report["write_boundary"]["merge_performed"])
        self.assertTrue(report["write_boundary"]["branch_cleanup_performed"])
        self.assertTrue(report["write_boundary"]["broker_write_performed"])
        self.assertIn("branch-cleanup.json", report["integration_execution"]["branch_cleanup_evidence_file"])
        merge.assert_called_once()
        cleanup.assert_called_once()

    def test_manege_status_reports_prepared_lane_worktree(self) -> None:
        repo = self.make_repo()
        _lane_root, manifest = self.make_lane_manifest(repo, "docs")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="status",
                task="pr-240-manege-worktree-lifecycle",
                lane_manifest=[manifest],
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["worktrees_removed"])
        self.assertEqual(report["lanes"][0]["lane"]["id"], "docs")
        self.assertEqual(report["lanes"][0]["status"], "evidence_only")
        self.assertEqual(report["lanes"][0]["payload_changed_files"], [])
        self.assertTrue(report["lanes"][0]["worktree_registered"])

    def test_manege_teardown_dry_run_keeps_worktree(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo, "docs")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="teardown",
                task="pr-240-manege-worktree-lifecycle",
                lane_manifest=[manifest],
                confirm_teardown=False,
                dry_run=False,
                allow_dirty_worktree=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "planned")
        self.assertTrue(report["dry_run"])
        self.assertTrue(lane_root.exists())
        self.assertFalse(report["write_boundary"]["worktrees_removed"])
        self.assertEqual(report["planned_teardowns"][0]["action"], "remove_worktree")

    def test_manege_teardown_removes_evidence_only_worktree(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo, "docs")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="teardown",
                task="pr-240-manege-worktree-lifecycle",
                lane_manifest=[manifest],
                confirm_teardown=True,
                dry_run=False,
                allow_dirty_worktree=False,
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "teardown_complete")
        self.assertFalse(lane_root.exists())
        self.assertTrue(report["write_boundary"]["worktrees_removed"])
        self.assertTrue(report["removed_worktrees"][0]["removed"])
        self.assertFalse(report["write_boundary"]["local_branch_deleted"])

    def test_manege_teardown_blocks_payload_dirty_worktree(self) -> None:
        repo = self.make_repo()
        lane_root, manifest = self.make_lane_manifest(repo, "docs")
        (lane_root / "lane.txt").write_text("payload change\n", encoding="utf-8")

        exit_code, report = self.run_command(
            manege_command,
            self.args(
                repo,
                manege_command="teardown",
                task="pr-240-manege-worktree-lifecycle",
                lane_manifest=[manifest],
                confirm_teardown=True,
                dry_run=False,
                allow_dirty_worktree=False,
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(lane_root.exists())
        self.assertIn("non-evidence changes", " ".join(report["blockers"]))
        self.assertEqual(report["planned_teardowns"][0]["payload_changed_files"], ["lane.txt"])


if __name__ == "__main__":
    unittest.main()
