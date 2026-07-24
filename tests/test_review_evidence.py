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

from speculoos.review_evidence import review_evidence_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ReviewEvidenceTests(unittest.TestCase):
    def make_repo(
        self,
        github_status: str = "passed",
        include_pullfrog: bool = True,
        pullfrog_policy: str = "optional",
        pullfrog_status: str = "optional",
        allow_skipped: bool = False,
        reviewer_group: bool = False,
        include_self_managed: bool = False,
        self_managed_status: str = "approved",
        self_managed_head_sha: str = "a" * 40,
    ) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        sources = {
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
        }
        if include_pullfrog:
            sources["pullfrog"] = {
                "kind": "pullfrog",
                "status": pullfrog_status,
                "summary": "Pullfrog review",
            }
        if include_self_managed:
            sources["self_managed"] = {
                "kind": "self_managed",
                "status": self_managed_status,
                "summary": "Self-managed review",
                "reviewed_head_sha": self_managed_head_sha,
                "provider": "litellm",
                "model": "openkb-qwen",
            }
        requirements = {
            "required_sources": ["local_validation", "github_checks"],
            "optional_sources": [],
            "reviewers": {
                "pullfrog": {
                    "policy": pullfrog_policy,
                    "allow_skipped": allow_skipped,
                }
            },
        }
        if reviewer_group:
            requirements["optional_sources"] = ["pullfrog", "self_managed"]
            requirements["reviewers"]["pullfrog"]["policy"] = "optional"
            requirements["reviewers"]["self_managed"] = {"policy": "optional"}
            requirements["reviewer_groups"] = {
                "required_pr_review": {
                    "policy": "required",
                    "any_of": ["pullfrog", "self_managed"],
                    "summary": "Pullfrog or self-managed review must pass.",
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
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "json": True,
            "pr": "33",
            "expected_head_sha": "a" * 40,
            "expected_base": None,
            "expected_head_branch": "speculoos/pr-033-live-review-evidence",
            "live_check": False,
            "broker_command": "mergeguez",
            "broker_repo": "speculoos",
            "broker_with_project_token": False,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_review_evidence(
        self,
        repo: Path,
        **overrides: object,
    ) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = review_evidence_command(self.args(repo, **overrides))
        return exit_code, json.loads(stdout.getvalue())

    def self_review_artifact(self, repo: Path, head_sha: str = "a" * 40) -> Path:
        path = repo / "tmp-self-review.json"
        path.write_text(
            json.dumps(
                {
                    "schema_version": "0.1",
                    "status": "approved",
                    "provider": "litellm",
                    "model": "openkb-qwen",
                    "route": "litellm/openkb-qwen",
                    "reviewed_head_sha": head_sha,
                    "summary": "Self-managed reviewer found no blocking issues.",
                    "findings": [],
                    "usage": {"input_tokens": 1000, "output_tokens": 200, "cost_usd": 0.01},
                    "latency_ms": 1200,
                }
            ),
            encoding="utf-8",
        )
        return path

    def broker_payload(
        self,
        head_sha: str = "a" * 40,
        pullfrog_status: str | None = None,
        include_pullfrog_reviewer: bool = False,
        include_pullfrog_comment_review: bool = False,
        pullfrog_review_commit_sha: str | None = None,
        include_mergeguez_reviewer: bool = False,
        include_mergeguez_comment_review: bool = False,
        include_mergeguez_check: bool = False,
        mergeguez_review_commit_sha: str | None = None,
        mergeguez_review_include_head: bool = True,
        mergeguez_status: str = "approved",
        mergeguez_blocking_findings: int = 0,
    ) -> dict[str, object]:
        check_runs: list[dict[str, object]] = []
        if include_mergeguez_check:
            check_runs.append(
                {
                    "name": "Mergeguez review",
                    "status": "completed",
                    "conclusion": "success" if mergeguez_status in {"approved", "passed", "success"} else "failure",
                    "html_url": "https://github.com/fr-meyer/speculoos/actions/runs/83",
                    "completed_at": "2026-06-26T12:00:00Z",
                }
            )
        payload: dict[str, object] = {
            "repo": "fr-meyer/speculoos",
            "number": 33,
            "html_url": "https://github.com/fr-meyer/speculoos/pull/33",
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "base": {"ref": "dev", "sha": "b" * 40, "repo": "fr-meyer/speculoos"},
            "head": {
                "ref": "speculoos/pr-033-live-review-evidence",
                "sha": head_sha,
                "repo": "fr-meyer/speculoos",
            },
            "checks": {
                "ready": True,
                "combined_status": {"state": "success", "statuses": []},
                "check_runs": check_runs,
                "errors": [],
            },
            "read_only": True,
            "token_permission_mode": "project_scoped_token_read_only_calls",
        }
        reviewers: dict[str, object] = {}
        if include_pullfrog_reviewer:
            reviewers["pullfrog"] = {
                "status": pullfrog_status or "approved",
                "summary": "Pullfrog completed with no findings.",
                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/33#pullfrog",
                "updated_at": "2026-06-23T12:00:00Z",
            }
        if include_mergeguez_reviewer:
            reviewers["mergeguez_review"] = {
                "status": mergeguez_status,
                "summary": "Mergeguez found no blocking issues.",
                "evidence_ref": "https://github.com/fr-meyer/speculoos/pull/33#mergeguez",
                "updated_at": "2026-06-26T12:00:00Z",
                "blocking_finding_count": str(mergeguez_blocking_findings),
                "finding_count": "0",
                "command_comment_url": "https://github.com/fr-meyer/speculoos/pull/33#issuecomment-1",
                "review_url": "https://github.com/fr-meyer/speculoos/pull/33#pullrequestreview-1",
                "run_id": "mergeguez-review-33",
            }
            if mergeguez_review_include_head:
                reviewers["mergeguez_review"]["reviewed_head_sha"] = mergeguez_review_commit_sha or head_sha
        if reviewers:
            payload["reviewers"] = reviewers
        review_items: list[dict[str, object]] = []
        if include_pullfrog_comment_review:
            review_items.append(
                {
                    "state": "COMMENTED",
                    "body": "> ✅ No new issues found.",
                    "html_url": "https://github.com/fr-meyer/speculoos/pull/33#pullfrog",
                    "submitted_at": "2026-06-23T12:00:00Z",
                    "user_login": "pullfrog[bot]",
                    "commit_id": pullfrog_review_commit_sha or head_sha,
                }
            )
        if include_mergeguez_comment_review:
            review_items.append(
                {
                    "state": "COMMENTED",
                    "body": "Mergeguez review: no blocking findings.",
                    "html_url": "https://github.com/fr-meyer/speculoos/pull/33#mergeguez-review",
                    "submitted_at": "2026-06-26T12:00:00Z",
                    "user_login": "mergeguez[bot]",
                    "commit_id": mergeguez_review_commit_sha or head_sha,
                }
            )
        if review_items:
            payload["reviews"] = {"pull_request_reviews": review_items}
        return payload

    def test_reports_ready_when_required_sources_pass(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo())
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "review-evidence")
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["facts"]["review_evidence_status"], "ready")
        self.assertEqual(report["facts"]["reviewer_policy_pullfrog"], "optional")

    def test_blocks_when_required_source_is_pending(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo(github_status="pending-live-read"))
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("required review evidence source github_checks", " ".join(report["blockers"]))

    def test_optional_source_absence_warns_without_blocking(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo(include_pullfrog=False))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertIn("optional review evidence source not recorded: pullfrog", report["warnings"])

    def test_optional_unavailable_source_warns_without_blocking(self) -> None:
        repo = self.make_repo(include_pullfrog=False)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"].append("ponytail")
        data["sources"]["ponytail"] = {
            "kind": "ponytail",
            "status": "unavailable",
            "summary": "Native Ponytail review evidence missing; install/run Ponytail to populate this source.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_review_evidence(repo)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertIn("optional review evidence source ponytail is unavailable", report["warnings"])

    def test_required_pullfrog_passes_when_approved(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="approved")
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["reviewer_policy_pullfrog"], "required")

    def test_required_pullfrog_blocks_when_pending(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="pending")
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("required review evidence source pullfrog is pending", report["blockers"])

    def test_required_pullfrog_blocks_when_skipped_by_default(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="skipped")
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("required review evidence source pullfrog is skipped", report["blockers"])

    def test_required_pullfrog_can_explicitly_allow_skipped(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(pullfrog_policy="required", pullfrog_status="skipped", allow_skipped=True)
        )
        self.assertEqual(exit_code, 0)
        self.assertIn("required review evidence source pullfrog was explicitly allowed to skip", report["warnings"])

    def test_disabled_pullfrog_ignores_missing_source(self) -> None:
        exit_code, report = self.run_review_evidence(
            self.make_repo(include_pullfrog=False, pullfrog_policy="disabled")
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["facts"]["reviewer_policy_pullfrog"], "disabled")

    def test_invalid_reviewer_policy_blocks(self) -> None:
        exit_code, report = self.run_review_evidence(self.make_repo(pullfrog_policy="sometimes"))
        self.assertEqual(exit_code, 1)
        self.assertIn("reviewer policy pullfrog must be one of", " ".join(report["blockers"]))

    def test_live_check_satisfies_required_pullfrog(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            pullfrog_policy="required",
            pullfrog_status="pending-live-read",
        )
        payload = self.broker_payload(include_pullfrog_reviewer=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pr_state"], "read")
        self.assertEqual(report["facts"]["live_pullfrog_status"], "approved")
        self.assertEqual(report["facts"]["review_evidence_status"], "ready")

    def test_live_check_accepts_empty_github_check_surface(self) -> None:
        repo = self.make_repo(github_status="pending-live-read")
        payload = self.broker_payload()
        payload["checks"] = {
            "ready": False,
            "combined_status": {"state": "pending", "statuses": [], "total_count": 0},
            "check_runs": [],
            "errors": [],
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pr_checks"], "ready")
        self.assertEqual(report["facts"]["review_evidence_status"], "ready")

    def test_live_check_accepts_pullfrog_no_new_issues_comment(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            pullfrog_policy="required",
            pullfrog_status="pending-live-read",
        )
        payload = self.broker_payload(include_pullfrog_comment_review=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "approved")

    def test_live_check_blocks_missing_required_pullfrog(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            pullfrog_policy="required",
            pullfrog_status="pending-live-read",
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(self.broker_payload(), None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "missing")
        self.assertIn("required review evidence source pullfrog is missing", " ".join(report["blockers"]))

    def test_live_check_blocks_stale_required_pullfrog(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            pullfrog_policy="required",
            pullfrog_status="pending-live-read",
        )
        payload = self.broker_payload(
            include_pullfrog_comment_review=True,
            pullfrog_review_commit_sha="b" * 40,
        )
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_pullfrog_status"], "stale")
        self.assertIn("required review evidence source pullfrog is stale", " ".join(report["blockers"]))

    def test_live_check_blocks_head_sha_mismatch(self) -> None:
        with patch(
            "speculoos.github_pr_state._run_broker",
            return_value=(self.broker_payload(head_sha="b" * 40), None),
        ):
            exit_code, report = self.run_review_evidence(self.make_repo(), live_check=True)
        self.assertEqual(exit_code, 1)
        self.assertIn("live PR head SHA mismatch", " ".join(report["blockers"]))

    def test_reviewer_group_accepts_self_managed_evidence(self) -> None:
        repo = self.make_repo(reviewer_group=True, include_pullfrog=False, include_self_managed=True)
        exit_code, report = self.run_review_evidence(repo)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["reviewer_group_required_pr_review"], "ready")
        self.assertEqual(report["reviewer_groups"][0]["ready_sources"], ["self_managed"])

    def test_reviewer_group_accepts_live_pullfrog_evidence(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=True,
            pullfrog_status="pending-live-read",
            include_self_managed=False,
        )
        payload = self.broker_payload(include_pullfrog_reviewer=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["reviewer_groups"][0]["ready_sources"], ["pullfrog"])

    def test_reviewer_group_accepts_live_mergeguez_review_evidence(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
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
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "pending-live-read",
            "summary": "Mergeguez review pending.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_reviewer=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        self.assertEqual(report["reviewer_groups"][0]["ready_sources"], ["mergeguez_review"])
        source = [item for item in report["sources"] if item["name"] == "mergeguez_review"][0]
        self.assertEqual(source["reviewed_head_sha"], "a" * 40)
        self.assertEqual(source["command_comment_url"], "https://github.com/fr-meyer/speculoos/pull/33#issuecomment-1")

    def test_reviewer_group_prefers_primary_mergeguez_review(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=True,
        )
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
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "pending-live-read",
            "summary": "Mergeguez review pending.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_reviewer=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        group = report["reviewer_groups"][0]
        self.assertEqual(group["primary_ready_sources"], ["mergeguez_review"])
        self.assertEqual(group["fallback_ready_sources"], ["self_managed"])
        self.assertFalse(group["used_fallback"])
        self.assertEqual(report["facts"]["reviewer_group_required_pr_review"], "ready")

    def test_reviewer_group_emergency_fallback_warns(self) -> None:
        repo = self.make_repo(reviewer_group=True, include_pullfrog=False, include_self_managed=True)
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
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "missing",
            "summary": "No hosted review evidence found.",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_review_evidence(repo)
        self.assertEqual(exit_code, 0)
        group = report["reviewer_groups"][0]
        self.assertEqual(group["primary_ready_sources"], [])
        self.assertEqual(group["fallback_ready_sources"], ["self_managed"])
        self.assertTrue(group["used_fallback"])
        self.assertEqual(report["facts"]["reviewer_group_required_pr_review"], "fallback")
        self.assertIn("reviewer group required_pr_review used emergency fallback: self_managed", report["warnings"])

    def test_reviewer_group_accepts_mergeguez_pr_review_comment(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review"]
        data["requirements"]["reviewers"] = {"mergeguez_review": {"policy": "optional"}}
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = ["mergeguez_review"]
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_comment_review=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        source = [item for item in report["sources"] if item["name"] == "mergeguez_review"][0]
        self.assertEqual(source["review_url"], "https://github.com/fr-meyer/speculoos/pull/33#mergeguez-review")

    def test_reviewer_group_accepts_mergeguez_check_run(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review"]
        data["requirements"]["reviewers"] = {"mergeguez_review": {"policy": "optional"}}
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = ["mergeguez_review"]
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_check=True)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        source = [item for item in report["sources"] if item["name"] == "mergeguez_review"][0]
        self.assertEqual(source["check_run_url"], "https://github.com/fr-meyer/speculoos/actions/runs/83")

    def test_reviewer_group_accepts_mergeguez_check_run_when_broker_summary_is_missing(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review"]
        data["requirements"]["reviewers"] = {"mergeguez_review": {"policy": "optional"}}
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = ["mergeguez_review"]
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_check=True)
        payload["reviewers"] = {
            "mergeguez_review": {
                "kind": "mergeguez_review",
                "status": "missing",
                "summary": "No Mergeguez review evidence found.",
                "evidence_ref": "",
                "updated_at": "",
            }
        }
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "approved")
        source = [item for item in report["sources"] if item["name"] == "mergeguez_review"][0]
        self.assertEqual(source["check_run_url"], "https://github.com/fr-meyer/speculoos/actions/runs/83")

    def test_live_mergeguez_review_blocks_when_stale(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review"]
        data["requirements"]["reviewers"] = {"mergeguez_review": {"policy": "optional"}}
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = ["mergeguez_review"]
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_reviewer=True, mergeguez_review_commit_sha="b" * 40)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "stale")
        self.assertIn("mergeguez_review=stale", " ".join(report["blockers"]))

    def test_live_mergeguez_review_blocks_without_reviewed_head_sha(self) -> None:
        repo = self.make_repo(
            github_status="pending-live-read",
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["optional_sources"] = ["mergeguez_review"]
        data["requirements"]["reviewers"] = {"mergeguez_review": {"policy": "optional"}}
        data["requirements"]["reviewer_groups"]["required_pr_review"]["any_of"] = ["mergeguez_review"]
        data["sources"]["mergeguez_review"] = {"kind": "mergeguez_review", "status": "pending-live-read"}
        path.write_text(json.dumps(data), encoding="utf-8")
        payload = self.broker_payload(include_mergeguez_reviewer=True, mergeguez_review_include_head=False)
        with patch("speculoos.github_pr_state._run_broker", return_value=(payload, None)):
            exit_code, report = self.run_review_evidence(repo, live_check=True, broker_with_project_token=True)
        self.assertEqual(exit_code, 1)
        self.assertEqual(report["facts"]["live_mergeguez_review_status"], "stale")
        self.assertIn("mergeguez_review=stale", " ".join(report["blockers"]))

    def test_approved_mergeguez_review_blocks_with_blocking_findings(self) -> None:
        repo = self.make_repo(include_pullfrog=False)
        path = repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requirements"]["required_sources"].append("mergeguez_review")
        data["requirements"]["reviewers"] = {"mergeguez_review": {"policy": "required"}}
        data["sources"]["mergeguez_review"] = {
            "kind": "mergeguez_review",
            "status": "approved",
            "summary": "Mergeguez reported blocking findings.",
            "reviewed_head_sha": "a" * 40,
            "blocking_finding_count": "1",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        exit_code, report = self.run_review_evidence(repo)
        self.assertEqual(exit_code, 1)
        self.assertIn("required review evidence source mergeguez_review is blocked", " ".join(report["blockers"]))

    def test_reviewer_group_blocks_when_no_member_is_ready(self) -> None:
        repo = self.make_repo(
            reviewer_group=True,
            include_pullfrog=True,
            pullfrog_status="pending",
            include_self_managed=False,
        )
        exit_code, report = self.run_review_evidence(repo)
        self.assertEqual(exit_code, 1)
        self.assertIn("required reviewer group required_pr_review", " ".join(report["blockers"]))

    def test_reviewer_group_blocks_when_review_request_is_missing(self) -> None:
        repo = self.make_repo(
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=False,
        )
        exit_code, report = self.run_review_evidence(repo)
        self.assertEqual(exit_code, 1)
        self.assertIn("required reviewer group required_pr_review", " ".join(report["blockers"]))

    def test_reviewer_group_blocks_stale_self_managed_evidence(self) -> None:
        repo = self.make_repo(
            reviewer_group=True,
            include_pullfrog=False,
            include_self_managed=True,
            self_managed_head_sha="b" * 40,
        )
        exit_code, report = self.run_review_evidence(repo, expected_head_sha="a" * 40)
        self.assertEqual(exit_code, 1)
        self.assertIn("self_managed=stale", " ".join(report["blockers"]))

    def test_reviewer_group_accepts_ignored_self_review_artifact(self) -> None:
        repo = self.make_repo(
            reviewer_group=True,
            include_pullfrog=True,
            pullfrog_status="pending",
            include_self_managed=False,
        )
        artifact = self.self_review_artifact(repo)
        exit_code, report = self.run_review_evidence(
            repo,
            expected_head_sha="a" * 40,
            self_review_artifact=[str(artifact)],
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["self_review_status"], "approved")
        self.assertEqual(report["reviewer_groups"][0]["ready_sources"], ["self_managed"])
        self_managed = [source for source in report["sources"] if source["name"] == "self_managed"][0]
        self.assertEqual(self_managed["schema_version"], "0.1")
        self.assertEqual(self_managed["input_tokens"], "1000")
        self.assertEqual(self_managed["output_tokens"], "200")
        self.assertEqual(self_managed["total_tokens"], "1200")
        self.assertEqual(self_managed["cost_usd"], "0.01")
        self.assertIn("tokens in/out/total 1000/200/1200", self_managed["human_summary"])


if __name__ == "__main__":
    unittest.main()
