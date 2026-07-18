from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.git_safety import GitContext, git_command, scrubbed_git_environment


class GitSafetyTests(unittest.TestCase):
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
