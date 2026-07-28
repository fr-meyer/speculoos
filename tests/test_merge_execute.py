from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.merge_execute import _sanitized_merge_result, merge_execute_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class MergeExecuteTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / ".speculoos/actors.json").write_text(
            json.dumps(
                {
                    "defaults": {"merge_actor": "user_api"},
                    "profiles": {
                        "user_api": {
                            "kind": "github_app_user_access_token",
                            "roles": ["merge_actor"],
                            "credential_location": "private_host_config",
                        }
                    },
                    "branch_policies": [
                        {
                            "name": "feature_to_dev",
                            "base_refs": ["dev"],
                            "head_patterns": ["speculoos/pr-*"],
                            "auto_merge": {
                                "enabled": False,
                                "delete_branch_after_merge": False,
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (repo / ".speculoos/review-evidence.json").write_text(
            json.dumps(
                {
                    "requirements": {
                        "required_sources": ["local_validation", "github_checks"],
                        "reviewers": {"mergeguez_review": {"policy": "required", "allow_skipped": False}},
                    },
                    "sources": {
                        "local_validation": {
                            "kind": "local_validation",
                            "status": "passed",
                            "summary": "unit tests passed",
                        },
                        "github_checks": {
                            "kind": "github_checks",
                            "status": "pending-live-read",
                            "summary": "checks need live read",
                        },
                        "mergeguez_review": {
                            "kind": "mergeguez_review",
                            "status": "pending-live-read",
                            "summary": "Mergeguez needs live read",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def attach_origin(self, repo: Path) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        origin = Path(temp.name) / "origin.git"
        subprocess.run(["git", "init", "--bare", str(origin)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-u", "origin", "dev")
        return origin

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "pr": "39",
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-039-user-api-live-merge-lane",
            "expected_head_sha": "a" * 40,
            "task": None,
            "actor": "user_api",
            "expected_user_login": "fr-meyer",
            "merge_method": "merge",
            "approval": None,
            "release_pr": False,
            "delete_branch": False,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": True,
            "evidence_file": None,
            "post_merge_metadata_commit": None,
            "post_merge_commit_message": None,
            "dry_run": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def approval(self, sha: str = "a" * 40) -> str:
        return (
            "approve user_api merge PR #39 base dev "
            f"head speculoos/pr-039-user-api-live-merge-lane sha {sha} as fr-meyer"
        )

    def broker_payload(self, head_sha: str = "a" * 40, base_sha: str = "b" * 40) -> dict[str, object]:
        return {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/39",
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": base_sha, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-039-user-api-live-merge-lane",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": [], "errors": []},
            "reviewers": {
                "mergeguez_review": {
                    "status": "approved",
                    "summary": "Mergeguez approved.",
                    "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/39#mergeguez",
                    "updated_at": "2026-06-24T01:00:00Z",
                    "reviewed_head_sha": head_sha,
                }
            },
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }

    def post_merge_payload(self, merge_commit: str = "c" * 40, *, deleted_branch: bool | None = None) -> dict[str, object]:
        payload: dict[str, object] = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/39",
            "state": "closed",
            "merged": True,
            "merged_at": "2026-06-24T01:10:00Z",
            "merge_commit_sha": merge_commit,
            "merged_by": {"login": "fr-meyer"},
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-039-user-api-live-merge-lane",
                "sha": "a" * 40,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": [], "errors": []},
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }
        if deleted_branch is not None:
            payload["deleted_branch"] = deleted_branch
        return payload

    def write_task_contract(self, repo: Path) -> str:
        task = "pr-039-user-api-live-merge-lane"
        (repo / ".speculoos/tasks").mkdir(parents=True, exist_ok=True)
        (repo / f".speculoos/tasks/{task}.yaml").write_text(
            f"""id: {task}
title: User API live merge lane
status: implementation
branch: speculoos/pr-039-user-api-live-merge-lane
base_branch: dev
github:
  pull_request: 39
post_merge_expected:
  pull_request: 39
  base_branch: dev
  head_branch: speculoos/pr-039-user-api-live-merge-lane
  head_sha: merge-plan-exact-head
  merge_actor: user_api
  delete_branch_after_merge: false
""",
            encoding="utf-8",
        )
        git(repo, "add", ".speculoos/tasks")
        git(repo, "commit", "-m", "record task contract")
        return task

    def run_merge_execute(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = merge_execute_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_blocks_without_exact_approval(self) -> None:
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.merge_execute._run_user_merge") as merge:
                exit_code, report = self.run_merge_execute(self.args(self.make_repo()))
        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("explicit approval text", " ".join(report["blockers"]))
        self.assertIn("approve user_api merge PR #39", report["approval_prompt"])

    def test_executes_user_merge_and_records_sanitized_evidence(self) -> None:
        repo = self.make_repo()
        evidence_file = repo / "tmp/merge-evidence/pr-039.json"
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": "c" * 40,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }
        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[(self.broker_payload(), None), (self.post_merge_payload(), None)],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)) as merge:
                exit_code, report = self.run_merge_execute(
                    self.args(repo, approval=self.approval(), evidence_file=str(evidence_file))
                )
        self.assertEqual(exit_code, 0)
        merge.assert_called_once()
        self.assertEqual(report["status"], "merged")
        self.assertEqual(report["merge_result"]["merged_by"]["login"], "fr-meyer")
        self.assertEqual(report["merge_result"]["token_material"], "not_reported")
        self.assertEqual(report["post_merge_readback"]["status"], "verified")
        self.assertTrue(evidence_file.exists())
        evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
        self.assertEqual(evidence["status"], "merged")
        self.assertEqual(evidence["merge_result"]["merged_by"]["login"], "fr-meyer")

    def test_records_strict_post_merge_metadata_commit(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        self.attach_origin(repo)
        merge_commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": merge_commit,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }
        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[
                (self.broker_payload(base_sha=merge_commit), None),
                (self.post_merge_payload(merge_commit), None),
            ],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)):
                exit_code, report = self.run_merge_execute(
                    self.args(repo, task=task, approval=self.approval(), post_merge_metadata_commit=True)
                )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "merged_metadata_recorded")
        self.assertEqual(report["post_merge_metadata_commit"]["status"], "committed")
        task_text = (repo / f".speculoos/tasks/{task}.yaml").read_text(encoding="utf-8")
        self.assertIn("post_merge_readback:", task_text)
        self.assertIn(f"merge_commit: {merge_commit}", task_text)

    def test_task_contract_defaults_to_post_merge_metadata_commit(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        self.attach_origin(repo)
        merge_commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": merge_commit,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }
        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[
                (self.broker_payload(base_sha=merge_commit), None),
                (self.post_merge_payload(merge_commit), None),
            ],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)):
                exit_code, report = self.run_merge_execute(self.args(repo, task=task, approval=self.approval()))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "merged_metadata_recorded")
        self.assertEqual(report["facts"]["post_merge_metadata_commit_mode"], "auto-contract")
        self.assertEqual(report["post_merge_metadata_commit"]["status"], "committed")

    def test_task_contract_post_merge_metadata_commit_can_be_disabled(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": "c" * 40,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }
        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[(self.broker_payload(), None), (self.post_merge_payload(), None)],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)):
                exit_code, report = self.run_merge_execute(
                    self.args(
                        repo,
                        task=task,
                        approval=self.approval(),
                        post_merge_metadata_commit=False,
                    )
                )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "merged")
        self.assertEqual(report["facts"]["post_merge_metadata_commit"], "not-requested")
        self.assertEqual(report["facts"]["post_merge_metadata_commit_mode"], "disabled")
        self.assertEqual(report["post_merge_metadata_commit"], {})

    def test_blocks_metadata_commit_before_merge_when_checkout_dirty(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        (repo / "README.md").write_text("# Test\nDirty checkout\n", encoding="utf-8")

        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            with patch("speculoos.merge_execute._run_user_merge") as merge:
                exit_code, report = self.run_merge_execute(self.args(repo, task=task, approval=self.approval()))

        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["facts"]["post_merge_metadata_pre_merge_checkout"], "blocked")
        self.assertIn("clean worktree", " ".join(report["blockers"]))

    def test_switches_to_base_before_inline_metadata_commit(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        self.attach_origin(repo)
        merge_commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        git(repo, "switch", "-c", "speculoos/temporary-clean-checkout")
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": merge_commit,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }

        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[
                (self.broker_payload(base_sha=merge_commit), None),
                (self.post_merge_payload(merge_commit), None),
            ],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)):
                exit_code, report = self.run_merge_execute(self.args(repo, task=task, approval=self.approval()))

        current_branch = subprocess.run(
            ["git", "-C", str(repo), "branch", "--show-current"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "merged_metadata_recorded")
        self.assertEqual(report["facts"]["post_merge_metadata_pre_merge_checkout"], "ready")
        self.assertEqual(report["facts"]["post_merge_metadata_pre_merge_checkout_branch_after"], "dev")
        self.assertEqual(current_branch, "dev")

    def test_inline_metadata_uses_verified_local_ref_when_direct_fetch_fails(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        self.attach_origin(repo)
        merge_commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        git(repo, "remote", "set-url", "origin", str(repo / "missing-origin.git"))
        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": merge_commit,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }

        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[
                (self.broker_payload(base_sha=merge_commit), None),
                (self.post_merge_payload(merge_commit), None),
            ],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)):
                with patch(
                    "speculoos.merge_execute._run_broker_sync_branch",
                    return_value=(None, "broker sync unavailable"),
                ):
                    exit_code, report = self.run_merge_execute(self.args(repo, task=task, approval=self.approval()))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "merged_metadata_recorded")
        self.assertEqual(report["facts"]["post_merge_metadata_pre_merge_checkout"], "ready")
        self.assertTrue(
            any(
                check["name"] == "post_merge_metadata_pre_merge_checkout_local_ref_fallback"
                and check["status"] == "passed"
                for check in report["checks"]
            )
        )

    def test_inline_metadata_uses_broker_sync_when_direct_fetch_fails(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        self.attach_origin(repo)
        base_commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        merge_commit = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "commit-tree",
                "HEAD^{tree}",
                "-p",
                "HEAD",
                "-m",
                "simulated merge",
            ],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        git(repo, "remote", "set-url", "origin", str(repo / "missing-origin.git"))
        sync_calls: list[str] = []

        def broker_sync(**kwargs: object) -> tuple[dict[str, object], None]:
            expected_base = str(kwargs["expected_base"])
            sync_calls.append(expected_base)
            local_after = base_commit
            if len(sync_calls) == 2:
                git(repo, "update-ref", f"refs/remotes/origin/{expected_base}", merge_commit)
                local_after = merge_commit
            return {"remote_sha": local_after, "local_after_sha": local_after}, None

        merge_payload = {
            "repo": "fr-meyer/speculoos",
            "number": 39,
            "merged": True,
            "merge_method": "merge",
            "sha": merge_commit,
            "base": "dev",
            "head_ref": "speculoos/pr-039-user-api-live-merge-lane",
            "head_sha": "a" * 40,
            "token_login": "fr-meyer",
            "expected_user_login": "fr-meyer",
            "merged_by": {"login": "fr-meyer"},
            "actor_verification": "passed",
            "token_material": "not_reported",
        }

        with patch(
            "speculoos.github_pr_state._run_broker",
            side_effect=[
                (self.broker_payload(base_sha=base_commit), None),
                (self.post_merge_payload(merge_commit), None),
            ],
        ):
            with patch("speculoos.merge_execute._run_user_merge", return_value=(merge_payload, None)):
                with patch("speculoos.merge_execute._run_broker_sync_branch", side_effect=broker_sync):
                    exit_code, report = self.run_merge_execute(self.args(repo, task=task, approval=self.approval()))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "merged_metadata_recorded")
        self.assertEqual(sync_calls, ["dev", "dev"])
        self.assertEqual(report["facts"]["post_merge_metadata_post_merge_checkout_broker_sync"], "performed")
        task_text = (repo / f".speculoos/tasks/{task}.yaml").read_text(encoding="utf-8")
        self.assertIn(f"merge_commit: {merge_commit}", task_text)

    def test_blocks_before_merge_when_fetch_fails_and_base_ref_is_stale(self) -> None:
        repo = self.make_repo()
        task = self.write_task_contract(repo)
        self.attach_origin(repo)
        git(repo, "remote", "set-url", "origin", str(repo / "missing-origin.git"))

        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(base_sha="f" * 40), None),
        ):
            with patch("speculoos.merge_execute._run_user_merge") as merge:
                with patch(
                    "speculoos.merge_execute._run_broker_sync_branch",
                    return_value=(None, "broker sync unavailable"),
                ):
                    exit_code, report = self.run_merge_execute(self.args(repo, task=task, approval=self.approval()))

        self.assertEqual(exit_code, 1)
        merge.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["facts"]["post_merge_metadata_pre_merge_checkout"], "blocked")
        self.assertIn("verified base head", " ".join(report["blockers"]))

    def test_sanitized_merge_result_overwrites_token_material(self) -> None:
        result = _sanitized_merge_result(
            {
                "merged": True,
                "merged_by": {"login": "fr-meyer", "extra": "ignored"},
                "token_material": "unexpected broker value",
            }
        )
        self.assertEqual(result["token_material"], "not_reported")
        self.assertEqual(result["merged_by"], {"login": "fr-meyer"})


if __name__ == "__main__":
    unittest.main()
