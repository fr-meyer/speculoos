"""Exercise the real merge planner against a local dev-to-main promotion."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.cli import build_parser
from speculoos.merge_execute import collect_merge_execute
from speculoos.merge_plan import collect_merge_plan
from speculoos.promotion_identity import _promotion_checks_ready

SLUG = "example/package"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def ready_checks(head: str) -> dict:
    return {
        "ready": True,
        "errors": [],
        "check_runs": [
            {"name": name, "head_sha": head, "status": "completed", "conclusion": "success"}
            for name in ("Python 3.10", "Python 3.12")
        ],
        "combined_status": {"state": "pending", "total_count": 0, "statuses": []},
    }


class PromotionChecksTests(unittest.TestCase):
    def test_ready_checks_with_or_without_legacy_contexts(self):
        head = "a" * 40
        checks = ready_checks(head)
        self.assertTrue(_promotion_checks_ready(checks, head))
        checks["combined_status"] = {
            "state": "success", "total_count": 1, "statuses": [{"state": "success"}], "sha": head,
        }
        self.assertTrue(_promotion_checks_ready(checks, head))
        self.assertTrue(_promotion_checks_ready({"ready": True, "errors": []}, head))

    def test_ready_cannot_override_malformed_or_unsuccessful_check_runs(self):
        head = "a" * 40
        checks = ready_checks(head)
        run = checks["check_runs"][0]
        self.assertFalse(_promotion_checks_ready({"ready": True}, head))
        for invalid in (None, False, {}, "", ["incomplete"]):
            with self.subTest(errors=invalid):
                self.assertFalse(_promotion_checks_ready({**checks, "errors": invalid}, head))
        for runs in (
            None, {}, ["invalid"], [{"status": "completed", "conclusion": "success"}],
            [{**run, "head_sha": "b" * 40}], [{**run, "status": "queued"}],
            [run, {**run, "conclusion": "failure"}], [{**run, "conclusion": []}],
        ):
            with self.subTest(runs=runs):
                self.assertFalse(_promotion_checks_ready({**checks, "check_runs": runs}, head))

    def test_ready_cannot_override_conflicting_legacy_statuses(self):
        head = "a" * 40
        for combined in (
            None, {}, {"state": "failure"}, {"state": "error"}, {"state": "pending"},
            {"state": "success", "sha": "b" * 40}, {"state": "success", "statuses": {}},
            {"state": "success", "statuses": [{"state": "failure"}]},
            {"state": "success", "statuses": [None]}, {"state": "pending", "total_count": False},
            {"state": "pending", "total_count": 1, "statuses": []},
            {"state": "pending", "total_count": 0, "statuses": [{"state": "success"}]},
            {"state": "pending", "total_count": 1, "statuses": [{"state": "success"}]},
        ):
            with self.subTest(combined=combined):
                self.assertFalse(_promotion_checks_ready({**ready_checks(head), "combined_status": combined}, head))


class PromotionIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.parser = build_parser()
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        repo = cls.template = Path(directory.name)
        git(repo, "init", "-q", "-b", "dev")
        git(repo, "config", "user.name", "Historical author")
        git(repo, "config", "user.email", "legacy@example.invalid")
        metadata = repo / ".speculoos"
        metadata.mkdir()
        (metadata / "manifest.yaml").write_text(
            f"repository:\n  fork: {SLUG}\n"
            "release_policy:\n  integration_branch: dev\n  stable_branch: main\n"
            "commit_identity:\n  human_author:\n    email: owner@users.noreply.github.com\n"
            "  co_authored_by:\n    email: helper@users.noreply.github.com\n",
            encoding="utf-8",
        )
        (metadata / "actors.json").write_text(json.dumps({
            "defaults": {"merge_actor": "user_api"},
            "profiles": {"user_api": {"roles": ["merge_actor"]}},
            "branch_policies": [{
                "name": "release", "base_refs": ["main"], "head_refs": ["dev"],
                "merge_actor": "user_api",
                "auto_merge": {"enabled": False, "delete_branch_after_merge": False},
            }],
        }), encoding="utf-8")
        (metadata / "review-evidence.json").write_text(json.dumps({
            "requirements": {"required_sources": ["local_validation", "github_checks"]},
            "sources": {
                "local_validation": {"kind": "local_validation", "status": "passed"},
                "github_checks": {"kind": "github_checks", "status": "pending-live-read"},
            },
        }), encoding="utf-8")
        git(repo, "add", ".speculoos")
        tree = git(repo, "write-tree")
        initial = git(repo, "commit-tree", tree, "-m", "initial")
        common = cls.common = git(repo, "commit-tree", tree, "-p", initial, "-m", "previous release")
        cls.base = git(repo, "commit-tree", tree, "-p", initial, "-p", common, "-m", "promotion")

        # PR 67's history had 25 integration merges and one old direct commit.
        # The prior promotion was on main only, with a tree identical to its second parent.
        (repo / "feature.txt").write_text("new feature\n", encoding="utf-8")
        git(repo, "add", "feature.txt")
        tree = git(repo, "write-tree")
        tip = common
        for index in range(26):
            if index == 1:
                tip = git(repo, "commit-tree", tree, "-p", tip, "-m", "old direct commit")
            else:
                feature = git(repo, "commit-tree", tree, "-p", tip, "-m", f"feature {index}")
                tip = git(repo, "commit-tree", tree, "-p", tip, "-p", feature, "-m", f"merge {index}")
        cls.head = tip
        git(repo, "update-ref", "refs/remotes/origin/dev", tip)
        git(repo, "update-ref", "refs/remotes/origin/main", cls.base)
        git(repo, "reset", "--hard", tip)
        git(repo, "config", "user.email", "owner@users.noreply.github.com")

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name) / "repo"
        shutil.copytree(self.template, self.repo)
        self.payload = {
            "repo": SLUG, "number": 67, "state": "open", "merged": False, "draft": False,
            "base": {"ref": "main", "sha": self.base, "repo": SLUG},
            "head": {"ref": "dev", "sha": self.head, "repo": SLUG},
            "cross_repository": False, "mergeable": True, "read_only": True,
            "checks": ready_checks(self.head),
        }
        broker = patch("speculoos.github_pr_state._run_broker", return_value=(self.payload, None))
        broker.start()
        self.addCleanup(broker.stop)

    def args(self, command="merge-plan", **overrides):
        values = [
            command, "--repo", str(self.repo), "--repo-slug", SLUG, "--pr", "67",
            "--release-pr", "--expected-base", "main", "--expected-head-branch", "dev",
            "--expected-head-sha", self.head, "--dry-run",
        ]
        if command == "merge-plan":
            values.append("--live-check")
        args = self.parser.parse_args(values)
        vars(args).update(overrides)
        return args

    def assert_blocked(self, **overrides):
        result = collect_merge_plan(self.args(**overrides))
        self.assertEqual(result["status"], "blocked")
        self.assertIn("release attribution blocked", " ".join(result["blockers"]))

    def test_verified_integrated_history_and_fresh_execution_check(self):
        result = collect_merge_plan(self.args())
        self.assertEqual(result["blockers"], [])
        check = next(c for c in result["checks"] if c["name"] == "commit_identity_history")
        self.assertIn("26 first-parent commits already integrated", check["detail"])
        execute = self.args("merge-execute")
        self.assertEqual(collect_merge_execute(execute)["status"], "blocked")
        execute.approval = f"approve user_api merge PR #67 base main head dev sha {self.head} as fr-meyer"
        self.assertEqual(collect_merge_execute(execute)["status"], "ok")
        with patch.dict(self.payload["checks"]["check_runs"][1], conclusion="failure"):
            self.assertEqual(collect_merge_execute(execute)["status"], "blocked")
        self.payload["head"]["sha"] = self.common
        self.assertEqual(collect_merge_execute(execute)["status"], "blocked")

    def test_standard_planning_and_new_feature_commits_still_require_identity(self):
        result = collect_merge_plan(self.args(release_pr=False))
        self.assertIn("commit identity history check failed", result["blockers"])
        git(self.repo, "checkout", "-q", "-b", "feature")
        git(self.repo, "commit", "--allow-empty", "-m", "missing co-author")
        result = collect_merge_plan(self.args(
            release_pr=False, expected_base="dev", live_check=False, expected_head_branch="feature",
            expected_head_sha=git(self.repo, "rev-parse", "HEAD"),
        ))
        self.assertIn("commit identity history check failed", result["blockers"])
        self.assert_blocked()

    def test_live_evidence_and_exact_branch_policy_required(self):
        for values in (
            {"live_check": False}, {"repo_slug": None}, {"actor": "other"},
            {"expected_head_branch": "feature"}, {"expected_base": "dev"},
            {"delete_branch": True}, {"merge_method": "squash"}, {"pr": "68"},
        ):
            with self.subTest(values):
                self.assert_blocked(**values)
        for values in (
            {"merged": True}, {"draft": True}, {"read_only": False}, {"cross_repository": True},
            {"checks": {}}, {"checks": {"ready": True, "errors": ["missing results"]}},
            {"base": {"ref": "main", "repo": SLUG}},
            {"head": {"ref": "dev", "sha": self.head, "repo": "fork/package"}},
        ):
            with self.subTest(values), patch.dict(self.payload, values):
                self.assert_blocked()

    def test_missing_or_stale_remote_refs_do_not_fall_back_to_local_branches(self):
        git(self.repo, "branch", "main", self.base)
        for branch, original in (("dev", self.head), ("main", self.base)):
            with self.subTest(branch):
                ref = f"refs/remotes/origin/{branch}"
                git(self.repo, "update-ref", ref, self.common)
                self.assert_blocked()
                git(self.repo, "update-ref", "-d", ref)
                self.assert_blocked()
                git(self.repo, "update-ref", ref, original)

    def test_local_checkout_must_match_reviewed_dev(self):
        git(self.repo, "checkout", "-q", "--detach", self.head)
        self.assert_blocked()
        git(self.repo, "checkout", "-q", "dev")
        git(self.repo, "commit", "--allow-empty", "-m", "new local work")
        self.assert_blocked()

    def test_identity_configuration_and_clean_worktree_remain_required(self):
        git(self.repo, "config", "user.email", "wrong@example.invalid")
        self.assert_blocked()
        git(self.repo, "config", "user.email", "owner@users.noreply.github.com")
        (self.repo / "uncommitted").touch()
        self.assert_blocked()

    def publish_fixture_metadata(self, relative: str, content: str):
        (self.repo / ".speculoos" / relative).write_text(content, encoding="utf-8")
        git(self.repo, "add", ".speculoos")
        git(self.repo, "commit", "-qm", "update fixture policy")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.payload["head"]["sha"] = self.head
        self.payload["checks"] = ready_checks(self.head)
        git(self.repo, "update-ref", "refs/remotes/origin/dev", self.head)

    def test_committed_metadata_is_required(self):
        self.publish_fixture_metadata("manifest.yaml", "repository: {}\n")
        self.assert_blocked()
        self.publish_fixture_metadata("actors.json", '{"defaults": {}, "profiles": {}}')
        self.assert_blocked(actor="user_api")

    def test_failed_required_validation_still_blocks_verified_history(self):
        path = self.repo / ".speculoos/review-evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["sources"]["local_validation"]["status"] = "failed"
        self.publish_fixture_metadata(path.name, json.dumps(data))
        result = collect_merge_plan(self.args())
        self.assertEqual(result["status"], "blocked")
        self.assertIn("local_validation", " ".join(result["blockers"]))
        self.assertNotIn("release attribution blocked", " ".join(result["blockers"]))

    def test_prior_promotion_or_direct_ancestry_required(self):
        ref = "refs/remotes/origin/main"
        git(self.repo, "update-ref", ref, self.common)
        self.payload["base"]["sha"] = self.common
        self.assertEqual(collect_merge_plan(self.args())["blockers"], [])
        tree = git(self.repo, "rev-parse", "HEAD^{tree}")
        for parents in ([], ["-p", self.common], ["-p", self.head], ["-p", self.base, "-p", self.common]):
            base = git(self.repo, "commit-tree", tree, *parents, "-m", "unrelated or divergent")
            self.payload["base"]["sha"] = base
            git(self.repo, "update-ref", ref, base)
            self.assert_blocked()
