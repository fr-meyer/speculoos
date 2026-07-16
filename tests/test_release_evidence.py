from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from speculoos.release_evidence import _broker_release_readback, _git, release_evidence_command


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE, text=True)
    return result.stdout.strip()


class ReleaseEvidenceTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos/surfaces").mkdir(parents=True)
        (repo / ".speculoos/goal.md").write_text("# Goal\n", encoding="utf-8")
        (repo / ".speculoos/manifest.yaml").write_text("project: Test\n", encoding="utf-8")
        (repo / ".speculoos/surfaces/github.yaml").write_text("surface: github\n", encoding="utf-8")
        (repo / ".speculoos/surfaces/vibe-kanban.yaml").write_text("surface: vibe\n", encoding="utf-8")
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values = {
            "repo": str(repo),
            "base": "main",
            "repo_slug": "fr-meyer/speculoos",
            "release_tag": "v0.6.0",
            "expected_target": None,
            "broker_command": None,
            "broker_repo": None,
            "output": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_release_evidence(self, args: argparse.Namespace) -> tuple[int, dict[str, object]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = release_evidence_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def test_captures_annotated_tag_object_and_target(self) -> None:
        repo = self.make_repo()
        target = git(repo, "rev-parse", "HEAD")
        git(repo, "tag", "-a", "v0.6.0", "-m", "Speculoos v0.6.0")
        tag_object = git(repo, "rev-parse", "v0.6.0^{tag}")

        exit_code, report = self.run_release_evidence(
            self.args(repo, expected_target=target, output="tmp/speculoos/releases/v0.6.0.json")
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["release_evidence"]["tag_object_sha"], tag_object)
        self.assertEqual(report["release_evidence"]["tag_target_sha"], target)
        self.assertTrue((repo / "tmp/speculoos/releases/v0.6.0.json").exists())

    def test_blocks_lightweight_tags_because_object_sha_is_missing(self) -> None:
        repo = self.make_repo()
        git(repo, "tag", "v0.6.0")

        exit_code, report = self.run_release_evidence(self.args(repo))

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("not annotated", " ".join(report["blockers"]))

    def test_blocks_non_semver_tag_names_before_git_resolution(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_release_evidence(self.args(repo, release_tag="--weird"))

        self.assertEqual(exit_code, 1)
        self.assertIn("stable SemVer tag", " ".join(report["blockers"]))

    def test_git_invocations_use_argument_lists_without_shell(self) -> None:
        repo = self.make_repo()
        tag_object = "a" * 40
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=tag_object + "\n", stderr="")

        with mock.patch("speculoos.release_evidence.subprocess.run", return_value=completed) as run_mock:
            output, error = _git(repo, "rev-parse", "--verify", "v0.6.0^{tag}")

        self.assertIsNone(error)
        self.assertEqual(output, tag_object)
        self.assertEqual(run_mock.call_count, 1)
        call = run_mock.call_args_list[0]
        self.assertIsInstance(call.args[0], list)
        self.assertEqual(call.args[0][-3:], ["rev-parse", "--verify", "v0.6.0^{tag}"])
        self.assertNotIn("shell", call.kwargs)

    def test_blocks_when_expected_target_differs(self) -> None:
        repo = self.make_repo()
        git(repo, "tag", "-a", "v0.6.0", "-m", "Speculoos v0.6.0")

        exit_code, report = self.run_release_evidence(self.args(repo, expected_target="c" * 40))

        self.assertEqual(exit_code, 1)
        self.assertIn("does not match expected", " ".join(report["blockers"]))

    def broker_payload(self, target: str, **overrides: object) -> dict[str, object]:
        payload: dict[str, object] = {
            "repo": "fr-meyer/speculoos",
            "tag": "v0.6.0",
            "target_sha": target,
            "release_branch": "main",
            "release_branch_sha": target,
            "tag_exists": True,
            "tag_target_sha": target,
            "release_exists": True,
            "release_url": "https://github.com/fr-meyer/speculoos/releases/tag/v0.6.0",
            "dry_run": True,
            "would_create_tag": False,
            "would_create_release": False,
        }
        payload.update(overrides)
        return payload

    def test_verified_broker_evidence_replaces_missing_local_tag_state(self) -> None:
        repo = self.make_repo()
        target = "a" * 40
        broker_payload = self.broker_payload(target)

        with (
            mock.patch("speculoos.release_evidence._git", return_value=("", "unknown revision")),
            mock.patch(
                "speculoos.release_evidence._broker_release_readback",
                return_value=(broker_payload, None),
            ) as broker_mock,
        ):
            exit_code, report = self.run_release_evidence(
                self.args(
                    repo,
                    expected_target=target,
                    broker_command="/opt/bin/mergeguez",
                    broker_repo="speculoos",
                )
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["release_evidence"]["source"], "broker")
        self.assertIsNone(report["release_evidence"]["tag_object_sha"])
        self.assertEqual(report["release_evidence"]["tag_target_sha"], target)
        self.assertTrue(report["release_evidence"]["release_exists"])
        broker_mock.assert_called_once_with(
            broker_command="/opt/bin/mergeguez",
            broker_repo="speculoos",
            tag="v0.6.0",
            expected_target=target,
        )

    def test_broker_readback_uses_argument_list_without_shell(self) -> None:
        target = "a" * 40
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(self.broker_payload(target)),
            stderr="",
        )

        with mock.patch("speculoos.release_evidence.subprocess.run", return_value=completed) as run_mock:
            payload, error = _broker_release_readback(
                broker_command="/opt/bin/mergeguez",
                broker_repo="speculoos",
                tag="v0.6.0",
                expected_target=target,
            )

        self.assertIsNone(error)
        self.assertEqual(payload["tag_target_sha"], target)
        command = run_mock.call_args.args[0]
        self.assertEqual(
            command,
            [
                "/opt/bin/mergeguez",
                "release",
                "speculoos",
                "--tag",
                "v0.6.0",
                "--target",
                target,
                "--dry-run",
                "--json",
            ],
        )
        self.assertNotIn("shell", run_mock.call_args.kwargs)

    def test_broker_target_mismatch_blocks_closed(self) -> None:
        repo = self.make_repo()
        target = "a" * 40
        broker_payload = self.broker_payload(target, tag_target_sha="b" * 40)

        with (
            mock.patch("speculoos.release_evidence._git", return_value=("", "unknown revision")),
            mock.patch(
                "speculoos.release_evidence._broker_release_readback",
                return_value=(broker_payload, None),
            ),
        ):
            exit_code, report = self.run_release_evidence(
                self.args(repo, expected_target=target, broker_command="mergeguez", broker_repo="speculoos")
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("broker tag target", " ".join(report["blockers"]))

    def test_verified_broker_evidence_replaces_stale_local_tag_without_mixing_object_sha(self) -> None:
        repo = self.make_repo()
        git(repo, "tag", "-a", "v0.6.0", "-m", "Speculoos v0.6.0")
        (repo / "next.txt").write_text("next\n", encoding="utf-8")
        git(repo, "add", "next.txt")
        git(repo, "commit", "-m", "next")
        target = git(repo, "rev-parse", "HEAD")
        broker_payload = self.broker_payload(target)

        with mock.patch(
            "speculoos.release_evidence._broker_release_readback",
            return_value=(broker_payload, None),
        ):
            exit_code, report = self.run_release_evidence(
                self.args(repo, expected_target=target, broker_command="mergeguez", broker_repo="speculoos")
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["release_evidence"]["source"], "broker")
        self.assertIsNone(report["release_evidence"]["tag_object_sha"])
        self.assertEqual(report["release_evidence"]["tag_target_sha"], target)
        self.assertIn("local release tag target is stale", " ".join(report["warnings"]))

    def test_missing_broker_release_blocks_closed(self) -> None:
        repo = self.make_repo()
        target = "a" * 40
        broker_payload = self.broker_payload(target, release_exists=False, release_url=None)

        with (
            mock.patch("speculoos.release_evidence._git", return_value=("", "unknown revision")),
            mock.patch(
                "speculoos.release_evidence._broker_release_readback",
                return_value=(broker_payload, None),
            ),
        ):
            exit_code, report = self.run_release_evidence(
                self.args(repo, expected_target=target, broker_command="mergeguez", broker_repo="speculoos")
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("did not find GitHub Release", " ".join(report["blockers"]))

    def test_broker_mode_requires_expected_target_without_invocation(self) -> None:
        repo = self.make_repo()

        with mock.patch("speculoos.release_evidence._broker_release_readback") as broker_mock:
            exit_code, report = self.run_release_evidence(
                self.args(repo, broker_command="mergeguez", broker_repo="speculoos")
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("needs --expected-target", " ".join(report["blockers"]))
        broker_mock.assert_not_called()

    def test_failed_broker_readback_blocks_even_when_local_evidence_is_valid(self) -> None:
        repo = self.make_repo()
        target = git(repo, "rev-parse", "HEAD")
        git(repo, "tag", "-a", "v0.6.0", "-m", "Speculoos v0.6.0")
        with mock.patch(
            "speculoos.release_evidence._broker_release_readback",
            return_value=({}, "broker release readback failed: broker unavailable"),
        ):
            exit_code, report = self.run_release_evidence(
                self.args(repo, expected_target=target, broker_command="mergeguez", broker_repo="speculoos")
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("broker release readback failed", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
