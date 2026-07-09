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

from speculoos.merge_plan import merge_plan_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class MergePlanTests(unittest.TestCase):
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
                            "roles": ["merge_actor"],
                            "credential_location": "private_host_config",
                        },
                        "pullfrog_optional": {"roles": ["review_actor"]},
                    },
                }
            ),
            encoding="utf-8",
        )
        self.write_review_evidence(repo)
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def write_review_evidence(
        self,
        repo: Path,
        github_status: str = "passed",
        pullfrog_policy: str = "optional",
        pullfrog_status: str = "optional",
        reviewer_group: bool = False,
        include_self_managed: bool = False,
        self_managed_head_sha: str = "a" * 40,
    ) -> None:
        sources: dict[str, object] = {
            "local_validation": {
                "kind": "local_validation",
                "status": "passed",
                "summary": "unit tests passed",
            },
            "github_checks": {
                "kind": "github_checks",
                "status": github_status,
                "summary": "checks passed",
            },
            "pullfrog": {
                "kind": "pullfrog",
                "status": pullfrog_status,
                "summary": "Pullfrog review",
            },
        }
        requirements: dict[str, object] = {
            "required_sources": ["local_validation", "github_checks"],
            "optional_sources": [],
            "reviewers": {
                "pullfrog": {
                    "policy": pullfrog_policy,
                    "allow_skipped": False,
                }
            },
        }
        if include_self_managed:
            sources["self_managed"] = {
                "kind": "self_managed",
                "status": "approved",
                "summary": "Self-managed review",
                "reviewed_head_sha": self_managed_head_sha,
                "provider": "litellm",
                "model": "openkb-qwen",
            }
        if reviewer_group:
            requirements["optional_sources"] = ["pullfrog", "self_managed"]
            requirements["reviewers"] = {
                "pullfrog": {"policy": "optional", "allow_skipped": False},
                "self_managed": {"policy": "optional"},
            }
            requirements["reviewer_groups"] = {
                "required_pr_review": {
                    "policy": "required",
                    "any_of": ["pullfrog", "self_managed"],
                }
            }
        (repo / ".speculoos/review-evidence.json").write_text(
            json.dumps(
                {
                    "requirements": requirements,
                    "sources": sources,
                }
            ),
            encoding="utf-8",
        )

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "pr": "17",
            "expected_head_sha": "a" * 40,
            "actor": "user_api",
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-017-merge-plan-dry-run",
            "merge_method": "merge",
            "live_check": False,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": False,
            "dry_run": True,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_merge_plan(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = merge_plan_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def broker_payload(
        self,
        head_sha: str = "a" * 40,
        base_ref: str = "dev",
        head_ref: str = "speculoos/pr-017-merge-plan-dry-run",
        pullfrog_status: str | None = None,
        include_pullfrog_reviewer: bool = False,
        include_pullfrog_check: bool = False,
        include_pullfrog_comment_review: bool = False,
        pullfrog_review_commit_sha: str | None = None,
        include_mergeguez_reviewer: bool = False,
        mergeguez_blocking_findings_count: str = "0",
        include_mergeguez_native_review: bool = False,
        mergeguez_native_state: str = "APPROVED",
        later_native_state: str | None = None,
        later_native_user_login: str = "mergeguez[bot]",
    ) -> dict[str, object]:
        check_runs: list[dict[str, object]] = []
        if include_pullfrog_check:
            check_runs.append(
                {
                    "name": "Pullfrog",
                    "status": "completed",
                    "conclusion": "success" if pullfrog_status in {None, "approved", "passed"} else pullfrog_status,
                    "html_url": "https://github.com/fr-meyer/speculoos/actions/runs/1",
                    "completed_at": "2026-06-23T11:00:00Z",
                }
            )
        payload: dict[str, object] = {
            "repo": "fr-meyer/speculoos",
            "number": 17,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/17",
            "author": {"login": "fr-meyer", "type": "User"},
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": base_ref, "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": head_ref,
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {"ready": True, "combined_status": {"state": "success"}, "check_runs": check_runs, "errors": []},
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }
        reviewers: dict[str, object] = {}
        if include_pullfrog_reviewer:
            reviewers["pullfrog"] = {
                "status": pullfrog_status or "approved",
                "summary": "Pullfrog completed with no findings.",
                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/17#pullfrog",
                "updated_at": "2026-06-23T11:00:00Z",
                "commit_id": pullfrog_review_commit_sha or head_sha,
            }
        if include_mergeguez_reviewer:
            reviewers["mergeguez_review"] = {
                "status": "approved",
                "summary": "Mergeguez found no blocking issues.",
                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/17#mergeguez",
                "updated_at": "2026-06-26T12:00:00Z",
                "reviewed_head_sha": head_sha,
                "blocking_finding_count": mergeguez_blocking_findings_count,
            }
        if reviewers:
            payload["reviewers"] = reviewers
        review_items: list[dict[str, object]] = []
        if include_pullfrog_comment_review:
            review_items.append(
                {
                    "state": "COMMENTED",
                    "body": "> ✅ No new issues found.",
                    "html_url": "https://github.com/fr-meyer/speculoos/pull/17#pullfrog",
                    "submitted_at": "2026-06-23T11:00:00Z",
                    "user_login": "pullfrog[bot]",
                    "commit_id": pullfrog_review_commit_sha or head_sha,
                }
            )
        if include_mergeguez_native_review:
            review_items.append(
                {
                    "state": mergeguez_native_state,
                    "html_url": "https://github.com/fr-meyer/speculoos/pull/17#mergeguez-review",
                    "submitted_at": "2026-06-26T12:00:00Z",
                    "user_login": "mergeguez[bot]",
                    "commit_id": head_sha,
                }
            )
        if later_native_state:
            review_items.append(
                {
                    "state": later_native_state,
                    "html_url": "https://github.com/fr-meyer/speculoos/pull/17#later-review",
                    "submitted_at": "2026-06-26T12:30:00Z",
                    "user_login": later_native_user_login,
                    "commit_id": head_sha,
                }
            )
        if review_items:
            payload["reviews"] = {"pull_request_reviews": review_items}
        return payload

    def configure_auto_merge_policy(
        self,
        repo: Path,
        *,
        base_refs: list[str] | None = None,
        head_patterns: list[str] | None = None,
        head_refs: list[str] | None = None,
        merge_actor: str = "mergeguez_dev_merge",
        enabled: bool = True,
    ) -> None:
        path = repo / ".speculoos/actors.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        policy: dict[str, object] = {
            "name": "feature_to_dev",
            "base_refs": base_refs or ["dev"],
            "pr_actor": "franck_user_pr_author",
            "review_actor": "mergeguez_review",
            "merge_actor": merge_actor,
            "auto_merge": {
                "enabled": enabled,
                "delete_branch": False,
            },
        }
        if head_refs is not None:
            policy["head_refs"] = head_refs
        else:
            policy["head_patterns"] = head_patterns or ["speculoos/pr-*"]
        data["branch_policies"] = [policy]
        data["profiles"]["mergeguez_review"] = {
            "roles": ["review_actor"],
            "bot_login": "mergeguez[bot]",
        }
        data["profiles"]["mergeguez_dev_merge"] = {
            "roles": ["merge_actor"],
            "kind": "github_app_installation_broker",
        }
        path.write_text(json.dumps(data), encoding="utf-8")

    def write_mergeguez_review_evidence(self, repo: Path) -> None:
        self.write_review_evidence(repo, github_status="pending-live-read", reviewer_group=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = [
            "mergeguez_review",
            "self_managed",
        ]
        data["requirements"]["reviewer_groups"]["required_pr_review"]["primary"] = ["mergeguez_review"]
        data["sources"].pop("pullfrog", None)
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_plans_merge_without_writes(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "merge-plan")
        self.assertEqual(report["facts"]["merge_actor"], "user_api")
        self.assertEqual(report["facts"]["auth_setup"], "not-performed")
        self.assertEqual(report["facts"]["review_evidence"], "ready")
        self.assertIn("no credential lookup", " ".join(report["warnings"]))
        self.assertIn("dry_run_boundary", {check["name"] for check in report["checks"]})
        self.assertIn("planned_actions", report)

    def test_uses_default_merge_actor(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), actor=None))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["merge_actor"], "user_api")
        self.assertEqual(report["facts"]["merge_actor_source"], "defaults.merge_actor")

    def test_blocks_missing_expected_head_sha(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), expected_head_sha=None))
        self.assertEqual(exit_code, 1)
        self.assertIn("merge-plan needs --expected-head-sha", report["blockers"])

    def test_blocks_missing_pr_number(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), pr=None))
        self.assertEqual(exit_code, 1)
        self.assertIn("merge-plan needs --pr", report["blockers"])

    def test_blocks_missing_review_evidence_file(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/review-evidence.json").unlink()
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertIn("missing .speculoos/review-evidence.json", report["blockers"])

    def test_blocks_pending_required_review_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertIn("required review evidence source github_checks", " ".join(report["blockers"]))

    def test_blocks_pending_required_pullfrog_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertIn("required review evidence source pullfrog", " ".join(report["blockers"]))

    def test_required_pullfrog_needs_live_check_even_when_committed_approved(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="approved")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("required reviewer evidence needs --live-check: pullfrog", report["blockers"])
        self.assertEqual(report["facts"]["required_reviewers"], "pullfrog")

    def test_live_check_satisfies_pending_github_check_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pr_state"], "read")
        self.assertEqual(report["facts"]["live_pr_checks"], "ready")
        self.assertEqual(report["facts"]["live_pr_author_login"], "fr-meyer")
        self.assertEqual(report["facts"]["review_evidence"], "ready")
        self.assertEqual(report["facts"]["live_pullfrog_status"], "missing")

    def test_live_check_accepts_empty_github_check_surface(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read")
        payload = self.broker_payload()
        payload["checks"] = {
            "ready": False,
            "combined_status": {"state": "pending", "statuses": [], "total_count": 0},
            "check_runs": [],
            "errors": [],
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pr_checks"], "ready")
        self.assertEqual(report["facts"]["review_evidence"], "ready")

    def test_live_pullfrog_review_satisfies_required_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        payload = self.broker_payload(include_pullfrog_reviewer=True, pullfrog_status="approved")
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "approved")
        self.assertEqual(report["facts"]["required_reviewers"], "pullfrog")
        pullfrog_sources = [source for source in report["review_evidence"] if source["name"] == "pullfrog"]
        self.assertEqual(pullfrog_sources[0]["status"], "approved")

    def test_live_pullfrog_check_run_can_satisfy_required_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        payload = self.broker_payload(include_pullfrog_check=True, pullfrog_status="approved")
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "approved")

    def test_live_pullfrog_no_new_issues_comment_satisfies_required_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        payload = self.broker_payload(include_pullfrog_comment_review=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "approved")

    def test_required_pullfrog_blocks_when_live_evidence_is_missing(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "missing")
        self.assertIn("required review evidence source pullfrog is missing", " ".join(report["blockers"]))

    def test_required_pullfrog_blocks_when_live_review_is_stale(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        payload = self.broker_payload(
            include_pullfrog_comment_review=True,
            pullfrog_review_commit_sha="b" * 40,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "stale")
        self.assertIn("required review evidence source pullfrog is stale", " ".join(report["blockers"]))

    def test_required_pullfrog_blocks_when_broker_summary_is_stale(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, pullfrog_policy="required", pullfrog_status="pending")
        payload = self.broker_payload(
            include_pullfrog_reviewer=True,
            pullfrog_status="approved",
            pullfrog_review_commit_sha="b" * 40,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "stale")
        self.assertIn("required review evidence source pullfrog is stale", " ".join(report["blockers"]))

    def test_live_check_blocks_head_sha_mismatch(self) -> None:
        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(head_sha="b" * 40), None),
        ):
            exit_code, report = self.run_merge_plan(self.args(self.make_repo(), live_check=True))
        self.assertEqual(exit_code, 1)
        self.assertIn("live PR head SHA mismatch", " ".join(report["blockers"]))

    def test_blocks_unsupported_merge_actor(self) -> None:
        exit_code, report = self.run_merge_plan(self.args(self.make_repo(), actor="pullfrog_optional"))
        self.assertEqual(exit_code, 1)
        self.assertIn("does not support merge_actor", " ".join(report["blockers"]))

    def test_reports_matching_branch_policy_without_switching_actor(self) -> None:
        repo = self.make_repo()
        path = repo / ".speculoos/actors.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["branch_policies"] = [
            {
                "name": "feature_to_dev",
                "base_refs": ["dev"],
                "head_patterns": ["speculoos/pr-*"],
                "pr_actor": "franck_user_pr_author",
                "review_actor": "mergeguez_review",
                "merge_actor": "mergeguez_dev_merge",
            }
        ]
        data["profiles"]["mergeguez_dev_merge"] = {"roles": ["merge_actor"]}
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["branch_policy"], "feature_to_dev")
        self.assertEqual(report["facts"]["branch_policy_merge_actor"], "mergeguez_dev_merge")
        self.assertEqual(report["facts"]["merge_actor"], "user_api")

    def test_auto_merge_defaults_disabled_without_blocking_manual_merge_plan(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(repo, enabled=False)
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["auto_merge_enabled"], "false")
        self.assertEqual(report["facts"]["auto_merge_eligible"], "false")
        self.assertEqual(report["auto_merge"]["status"], "disabled")

    def test_auto_merge_reports_eligible_for_dev_with_exact_head_native_approval(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(repo)
        self.write_mergeguez_review_evidence(repo)
        payload = self.broker_payload(
            include_mergeguez_reviewer=True,
            include_mergeguez_native_review=True,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["auto_merge_enabled"], "true")
        self.assertEqual(report["facts"]["auto_merge_eligible"], "true")
        self.assertEqual(report["auto_merge"]["status"], "eligible")
        self.assertEqual(report["auto_merge"]["actor"], "mergeguez_dev_merge")

    def test_auto_merge_hard_denies_main_even_when_enabled(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(
            repo,
            base_refs=["main"],
            head_refs=["dev"],
        )
        self.write_mergeguez_review_evidence(repo)
        payload = self.broker_payload(
            base_ref="main",
            head_ref="dev",
            include_mergeguez_reviewer=True,
            include_mergeguez_native_review=True,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(
                    repo,
                    base="main",
                    expected_base="main",
                    expected_head_branch="dev",
                    live_check=True,
                    broker_with_project_token=True,
                )
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["auto_merge"]["status"], "blocked")
        self.assertIn("hard-denied", " ".join(report["auto_merge"]["blockers"]))

    def test_auto_merge_blocks_user_api_actor(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(repo, merge_actor="user_api")
        self.write_mergeguez_review_evidence(repo)
        payload = self.broker_payload(
            include_mergeguez_reviewer=True,
            include_mergeguez_native_review=True,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["auto_merge"]["status"], "blocked")
        self.assertIn("user/manual promotion lane", " ".join(report["auto_merge"]["blockers"]))

    def test_auto_merge_blocks_blocking_mergeguez_findings(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(repo)
        self.write_mergeguez_review_evidence(repo)
        payload = self.broker_payload(
            include_mergeguez_reviewer=True,
            include_mergeguez_native_review=True,
            mergeguez_blocking_findings_count="1",
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["review_evidence"], "blocked")
        self.assertEqual(report["auto_merge"]["status"], "blocked")
        self.assertIn("blocking findings: 1", " ".join(report["auto_merge"]["blockers"]))

    def test_auto_merge_blocks_without_native_approved_review(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(repo)
        self.write_mergeguez_review_evidence(repo)
        payload = self.broker_payload(include_mergeguez_reviewer=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["auto_merge"]["status"], "blocked")
        self.assertIn("native Mergeguez APPROVED", " ".join(report["auto_merge"]["blockers"]))

    def test_auto_merge_blocks_later_request_changes_review(self) -> None:
        repo = self.make_repo()
        self.configure_auto_merge_policy(repo)
        self.write_mergeguez_review_evidence(repo)
        payload = self.broker_payload(
            include_mergeguez_reviewer=True,
            include_mergeguez_native_review=True,
            later_native_state="CHANGES_REQUESTED",
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["auto_merge"]["status"], "blocked")
        self.assertIn("later REQUEST_CHANGES", " ".join(report["auto_merge"]["blockers"]))

    def test_required_reviewer_group_can_use_self_managed_evidence_without_pullfrog_live_check(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True)
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["required_reviewer_groups"], "required_pr_review")
        self.assertEqual(report["facts"]["required_reviewers"], "none")

    def test_required_reviewer_group_can_use_live_mergeguez_review_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, github_status="pending-live-read", reviewer_group=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = [
            "mergeguez_review",
            "self_managed",
        ]
        data["sources"].pop("pullfrog", None)
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(include_mergeguez_reviewer=True), None),
        ):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        self.assertEqual(report["reviewer_groups"][0]["ready_sources"], ["mergeguez_review"])

    def test_primary_mergeguez_reviewer_group_blocks_on_emergency_fallback_for_merge(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"] = {
            "policy": "required",
            "primary": ["mergeguez_review"],
            "fallback_any_of": ["self_managed"],
            "summary": "Mergeguez is the primary reviewer.",
            "fallback_summary": "Self-managed review is an emergency fallback.",
        }
        data["sources"].pop("pullfrog", None)
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "missing",
            "summary": "No hosted review evidence found.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["reviewer_group_required_pr_review"], "fallback")
        self.assertEqual(report["facts"]["required_primary_reviewers"], "mergeguez_review")
        self.assertTrue(report["reviewer_groups"][0]["used_fallback"])
        self.assertIn("required reviewer evidence needs --live-check: mergeguez_review", report["blockers"])
        self.assertIn("needs primary mergeguez_review evidence before merge", " ".join(report["blockers"]))
        self.assertIn("reviewer group required_pr_review used emergency fallback: self_managed", report["warnings"])

    def test_primary_mergeguez_reviewer_group_blocks_fallback_even_with_live_check(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review", "self_managed"]
        data["requirements"]["reviewers"] = {
            "mergeguez_review": {"policy": "optional"},
            "self_managed": {"policy": "optional"},
        }
        data["requirements"]["reviewer_groups"]["required_pr_review"] = {
            "policy": "required",
            "primary": ["mergeguez_review"],
            "fallback_any_of": ["self_managed"],
            "summary": "Mergeguez is the primary reviewer.",
            "fallback_summary": "Self-managed review is an emergency fallback.",
        }
        data["sources"].pop("pullfrog", None)
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "pending-live-read",
            "summary": "Mergeguez review pending.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_merge_plan(
                self.args(repo, live_check=True, broker_with_project_token=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["required_primary_reviewers"], "mergeguez_review")
        self.assertIn("needs primary mergeguez_review evidence before merge", " ".join(report["blockers"]))

    def test_required_reviewer_group_blocks_stale_self_managed_evidence(self) -> None:
        repo = self.make_repo()
        self.write_review_evidence(repo, reviewer_group=True, include_self_managed=True, self_managed_head_sha="b" * 40)
        exit_code, report = self.run_merge_plan(self.args(repo))
        self.assertEqual(exit_code, 1)
        self.assertIn("self_managed=stale", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
