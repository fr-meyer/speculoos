from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from speculoos.git_safety import GitContext, git_command, scrubbed_git_environment


class GitSafetyTests(unittest.TestCase):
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
