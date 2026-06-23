from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.actors import actors_command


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


if __name__ == "__main__":
    unittest.main()
