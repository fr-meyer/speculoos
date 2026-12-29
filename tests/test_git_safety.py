from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.git_safety import (
    GitContext,
    discover_git_context,
    git_command,
    popen_git,
    reject_context_overrides,
    run_git,
    scrubbed_git_environment,
)


class GitSafetyTests(unittest.TestCase):
    def test_journal_allows_isolated_transport_config_but_never_forwards_it(self):
        from speculoos import ritournelle

        ambient = {
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "credential.https://example.invalid/.helper",
            "GIT_CONFIG_VALUE_0": "unused",
            "GIT_CONFIG_KEY_1": "http.https://example.invalid/.followRedirects",
            "GIT_CONFIG_VALUE_1": "false",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        with patch.dict(os.environ, ambient, clear=True), patch("speculoos.ritournelle.subprocess.run") as run:
            reject_context_overrides()
            ritournelle._git(Path("/repo"), "rev-parse", "--git-dir")
        argv = run.call_args.args[0]
        self.assertIn("--no-replace-objects", argv)
        env = run.call_args.kwargs["env"]
        self.assertEqual({key for key in env if key.startswith("GIT_CONFIG_")},
                         {"GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"})
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")

    def test_journal_rejects_redirects_and_unrecognized_or_incomplete_config(self):
        for ambient in (
            {"GIT_CONFIG_GLOBAL": "/other/config"},
            {"GIT_CONFIG_PARAMETERS": "core.worktree=/other"},
            {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.worktree",
             "GIT_CONFIG_VALUE_0": "/other"},
            {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper"},
            {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_1": "http.followRedirects",
             "GIT_CONFIG_VALUE_1": "false"},
            {"GIT_CONFIG_COUNT": "0", "GIT_WORK_TREE": "/other"},
            {"git_common_dir": "/other"},
        ):
            with self.subTest(keys=sorted(ambient)), patch.dict(os.environ, ambient, clear=True):
                with self.assertRaisesRegex(ValueError, "Git context overrides"):
                    reject_context_overrides()

    def make_repo(self) -> Path:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        repo = Path(self.tempdir.name) / "repo"
        subprocess.run(
            ["git", "init", "-b", "dev", str(repo)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return repo.resolve()

    def test_discovery_ignores_ambient_git_overrides(self) -> None:
        repo = self.make_repo()
        ambient = {"GIT_DIR": "/attacker/git", "GIT_WORK_TREE": "/attacker/tree"}

        with patch.dict(os.environ, ambient, clear=False):
            context, error = discover_git_context(repo)

        self.assertIsNone(error)
        self.assertEqual(context, GitContext(repo, repo / ".git"))

    def test_discovery_rejects_subdirectory_alias(self) -> None:
        repo = self.make_repo()
        subdirectory = repo / "nested"
        subdirectory.mkdir()

        context, error = discover_git_context(subdirectory)

        self.assertIsNone(context)
        self.assertEqual(error, "requested repository path resolved to a different repository root")

    def test_discovery_fails_closed_when_git_cannot_launch(self) -> None:
        with patch("speculoos.git_safety.subprocess.run", side_effect=OSError("missing")):
            context, error = discover_git_context(".")

        self.assertIsNone(context)
        self.assertEqual(error, "could not launch Git for repository context discovery")

    def test_discovery_rejects_non_repository(self) -> None:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: directory.rmdir())

        context, error = discover_git_context(directory)

        self.assertIsNone(context)
        self.assertEqual(error, "could not resolve repository root and Git directory")

    def test_context_freezes_relative_paths_as_absolute(self) -> None:
        context = GitContext(Path("repo"), Path("repo/.git"))

        self.assertEqual(context.root, (Path.cwd() / "repo").resolve())
        self.assertEqual(context.git_dir, (Path.cwd() / "repo/.git").resolve())
        command = git_command(context)
        self.assertTrue(all(Path(command[index]).is_absolute() for index in (3, 5, 9)))

    def test_git_command_rejects_context_override_arguments(self) -> None:
        context = GitContext(Path("/repo"), Path("/repo/.git"))

        for argument in (
            "--git-dir",
            "--git-dir=/attacker",
            "--work-tree=/attacker",
            "-C/attacker",
            "-c",
            "--config-env=core.fsmonitor=ATTACKER",
            "--namespace=attacker",
            "--replace-objects",
        ):
            with self.subTest(argument=argument):
                with self.assertRaisesRegex(ValueError, "context override"):
                    git_command(context, argument)

    def test_run_git_owns_command_and_environment(self) -> None:
        context = GitContext(Path("/repo"), Path("/repo/.git"))

        with patch("speculoos.git_safety.subprocess.run") as run:
            run_git(context, "status", check=True, text=True)

        arguments, kwargs = run.call_args
        self.assertEqual(arguments[0], git_command(context, "status"))
        self.assertTrue(kwargs["check"])
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["env"]["GIT_DIR"], "/repo/.git")
        self.assertEqual(kwargs["env"]["GIT_WORK_TREE"], "/repo")

    def test_popen_git_sets_flush_in_owned_environment(self) -> None:
        context = GitContext(Path("/repo"), Path("/repo/.git"))

        with patch("speculoos.git_safety.subprocess.Popen") as popen:
            popen_git(context, "update-ref", "--stdin", flush=True)

        arguments, kwargs = popen.call_args
        self.assertEqual(arguments[0], git_command(context, "update-ref", "--stdin"))
        self.assertEqual(kwargs["env"]["GIT_FLUSH"], "1")

    def test_git_wrappers_reject_subprocess_boundary_overrides(self) -> None:
        context = GitContext(Path("/repo"), Path("/repo/.git"))

        overrides = (
            ("cwd", "/attacker"),
            ("env", {}),
            ("executable", "/attacker/git"),
            ("preexec_fn", lambda: None),
            ("shell", True),
        )
        for wrapper in (run_git, popen_git):
            for key, value in overrides:
                with self.subTest(wrapper=wrapper.__name__, key=key):
                    with self.assertRaisesRegex(ValueError, "boundary kwargs"):
                        wrapper(context, "status", **{key: value})

    def test_scrubbed_environment_replaces_ambient_git_routing(self) -> None:
        context = GitContext(Path("/repo"), Path("/repo/.git"))
        ambient = {
            "PATH": "/bin",
            "GIT_DIR": "/attacker/git",
            "git_work_tree": "/attacker/tree",
            "GIT_CONFIG_GLOBAL": "/attacker/config",
        }
        with patch.dict(os.environ, ambient, clear=True):
            result = scrubbed_git_environment(context, flush=True)

        self.assertEqual(result["PATH"], "/bin")
        self.assertEqual(result["GIT_DIR"], "/repo/.git")
        self.assertEqual(result["GIT_WORK_TREE"], "/repo")
        self.assertEqual(result["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(result["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(result["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(result["GIT_FLUSH"], "1")
        self.assertNotIn("git_work_tree", result)

    def test_git_command_binds_context_and_ignores_replacements(self) -> None:
        context = GitContext(Path("/repo"), Path("/repo/.git"))

        self.assertEqual(
            git_command(context, "rev-parse", "HEAD"),
            [
                "git",
                "--no-replace-objects",
                "--git-dir",
                "/repo/.git",
                "--work-tree",
                "/repo",
                "-c",
                "core.fsmonitor=false",
                "-C",
                "/repo",
                "rev-parse",
                "HEAD",
            ],
        )


if __name__ == "__main__":
    unittest.main()
