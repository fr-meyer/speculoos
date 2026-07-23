from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.actors import actors_command, load_actor_profiles, select_branch_policy


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ActorTests(unittest.TestCase):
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
                        "human_web": {"roles": ["merge_actor"]},
                    },
                }
            ),
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, action: str = "list", **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "action": action,
            "role": None,
            "profile": None,
            "dry_run": True,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_actors(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = actors_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_lists_actor_profiles(self) -> None:
        exit_code, report = self.run_actors(self.args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "actors")
        self.assertIn("user_api", report["profiles"])

    def test_selects_default_merge_actor(self) -> None:
        exit_code, report = self.run_actors(self.args(self.make_repo(), "select", role="merge_actor"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["selection"]["profile"], "user_api")
        self.assertIn("private host config", " ".join(report["warnings"]))

    def test_blocks_unsupported_role_selection(self) -> None:
        exit_code, report = self.run_actors(
            self.args(self.make_repo(), "select", role="review_actor", profile="user_api")
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("does not support role", " ".join(report["blockers"]))

    def test_selects_branch_policy_by_base_and_head(self) -> None:
        repo = self.make_repo()
        path = repo / ".speculoos/actors.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["branch_policies"] = [
            {
                "name": "feature_to_dev",
                "base_refs": ["dev"],
                "head_patterns": ["speculoos/pr-*"],
                "merge_actor": "mergeguez_dev_merge",
            }
        ]
        data["profiles"]["mergeguez_dev_merge"] = {"roles": ["merge_actor"]}
        path.write_text(json.dumps(data), encoding="utf-8")

        loaded, error = load_actor_profiles(repo)
        self.assertIsNone(error)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        policy = select_branch_policy(
            loaded,
            base_ref="dev",
            head_ref="speculoos/pr-155-actor-policy",
        )
        self.assertIsNotNone(policy)
        assert policy is not None
        self.assertEqual(policy["name"], "feature_to_dev")
        self.assertIsNone(select_branch_policy(loaded, base_ref="main", head_ref="speculoos/pr-155-actor-policy"))

    def test_committed_dev_lane_policy_enables_auto_merge_and_cleanup(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        loaded, error = load_actor_profiles(repo)
        self.assertIsNone(error)
        self.assertIsNotNone(loaded)
        assert loaded is not None

        policy_names = [
            policy.get("name")
            for policy in loaded.get("branch_policies", [])
            if isinstance(policy, dict)
        ]
        self.assertNotIn("branch_cleanup_dogfood_pr_163", policy_names)

        feature_policy = select_branch_policy(
            loaded,
            base_ref="dev",
            head_ref="speculoos/pr-164-dev-lane-autonomy-policy",
        )
        self.assertIsNotNone(feature_policy)
        assert feature_policy is not None
        self.assertEqual(feature_policy["name"], "feature_to_dev")
        self.assertEqual(feature_policy["merge_actor"], "mergeguez_dev_merge")
        self.assertEqual(
            feature_policy["auto_merge"],
            {"enabled": True, "delete_branch_after_merge": True},
        )

        for semantic_branch in (
            "speculoos/ritournelle-reducer-v1",
            "speculoos/ritournelle-prepare-lane-v1",
            "speculoos/runtime-receipt-execute-v1",
            "speculoos/moulinette-auto-commit-v1",
            "speculoos/feature-publication-bridge-v1",
            "speculoos/exact-head-review-reconcile-v1",
            "speculoos/reprise-execute-v1",
            "speculoos/integration-closeout-advance-v1",
            "speculoos/ritournelle-supervisor-v1",
        ):
            semantic_policy = select_branch_policy(
                loaded, base_ref="dev", head_ref=semantic_branch
            )
            self.assertIsNotNone(semantic_policy)
            assert semantic_policy is not None
            self.assertEqual(semantic_policy["name"], "feature_to_dev")

        stable_policy = select_branch_policy(
            loaded,
            base_ref="main",
            head_ref="dev",
        )
        self.assertIsNotNone(stable_policy)
        assert stable_policy is not None
        self.assertEqual(stable_policy["name"], "dev_to_stable")
        self.assertEqual(
            stable_policy["auto_merge"],
            {"enabled": False, "delete_branch_after_merge": False},
        )


if __name__ == "__main__":
    unittest.main()
