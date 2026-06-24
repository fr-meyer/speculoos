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

from speculoos.auth_status import auth_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class AuthStatusTests(unittest.TestCase):
    def make_repo(self, with_actors: bool = True) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        if with_actors:
            (repo / ".speculoos/actors.json").write_text(
                json.dumps(
                    {
                        "defaults": {"merge_actor": "user_api"},
                        "profiles": {
                            "user_api": {
                                "kind": "github_app_user_access_token",
                                "roles": ["merge_actor"],
                                "status": "planned_private_host_config",
                                "credential_location": "private_host_config",
                                "requires_explicit_approval": True,
                                "secrets_in_repo": False,
                                "attribution": "approving GitHub user recorded by GitHub as merge actor",
                            }
                        },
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
            "repo_slug": None,
            "auth_action": "status",
            "role": "merge_actor",
            "actor": None,
            "broker_command": "mergeguez",
            "broker_repo": None,
            "broker_status_check": False,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_auth(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = auth_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_reports_user_api_without_credential_lookup(self) -> None:
        exit_code, report = self.run_auth(self.args(self.make_repo()))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "auth")
        self.assertEqual(report["facts"]["auth_actor"], "user_api")
        self.assertEqual(report["facts"]["credential_lookup"], "not-performed")
        self.assertEqual(report["facts"]["device_flow"], "not-performed")
        self.assertEqual(report["facts"]["token_mint"], "not-performed")
        self.assertEqual(report["facts"]["merge_execution"], "not-performed")
        self.assertEqual(report["selection"]["profile"]["credential_location"], "private_host_config")

    def test_reports_broker_shape_without_calling_broker(self) -> None:
        exit_code, report = self.run_auth(
            self.args(self.make_repo(), actor="user_api", broker_command="/bridge/mergeguez", broker_repo="speculoos")
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["broker_command"], "/bridge/mergeguez")
        self.assertEqual(report["facts"]["broker_repo"], "speculoos")
        self.assertEqual(report["facts"]["broker_probe"], "not-performed")

    def test_broker_status_check_reports_available_without_paths(self) -> None:
        broker_payload = {
            "token_cache": "/private/host/path/mergeguez-user-token.json",
            "authorized": True,
            "login": "octocat",
            "user_id": 1,
            "token_type": "bearer",
            "seconds_remaining": 3600,
            "refresh_seconds_remaining": 7200,
        }
        with patch("speculoos.auth_status._broker_user_token_status", return_value=(broker_payload, None)) as probe:
            exit_code, report = self.run_auth(
                self.args(self.make_repo(), actor="user_api", broker_status_check=True)
            )
        self.assertEqual(exit_code, 0)
        probe.assert_called_once()
        self.assertEqual(report["facts"]["broker_probe"], "performed")
        self.assertEqual(report["facts"]["broker_user_api_availability"], "available")
        self.assertEqual(report["facts"]["broker_user_api_login"], "octocat")
        self.assertNotIn("token_cache", report["broker_status"])

    def test_broker_status_check_reports_expired_refresh_available(self) -> None:
        broker_payload = {
            "authorized": True,
            "login": "octocat",
            "seconds_remaining": -10,
            "refresh_seconds_remaining": 7200,
        }
        with patch("speculoos.auth_status._broker_user_token_status", return_value=(broker_payload, None)):
            exit_code, report = self.run_auth(
                self.args(self.make_repo(), actor="user_api", broker_status_check=True)
            )
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["facts"]["broker_user_api_availability"], "expired_refresh_available")
        self.assertIn("refresh window", " ".join(report["warnings"]))
        self.assertIn("requires a separate explicit approval", " ".join(report["warnings"]))

    def test_broker_status_check_blocks_on_broker_error(self) -> None:
        with patch(
            "speculoos.auth_status._broker_user_token_status",
            return_value=(None, "broker user-token-status failed: not authorized"),
        ):
            exit_code, report = self.run_auth(
                self.args(self.make_repo(), actor="user_api", broker_status_check=True)
            )
        self.assertEqual(exit_code, 1)
        self.assertIn("broker user-token-status failed", " ".join(report["blockers"]))

    def test_blocks_missing_actor_profiles(self) -> None:
        exit_code, report = self.run_auth(self.args(self.make_repo(with_actors=False)))
        self.assertEqual(exit_code, 1)
        self.assertIn("missing .speculoos/actors.json", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
