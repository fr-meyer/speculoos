from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from typing import Any

import yaml

from speculoos import ritournelle as ritournelle_module
from speculoos.ritournelle import collect_project_init, collect_reducer_step, replay_reducer_state


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


class RitournelleProjectInitTests(unittest.TestCase):
    fresque_file = ".speculoos/fresques/project.yaml"
    feuilleton_file = ".speculoos/feuilletons/project.yaml"

    def make_repo(self, *, object_format: str | None = None) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        init_command = ["git", "init", "-b", "dev"]
        if object_format is not None:
            init_command.append(f"--object-format={object_format}")
        init_command.append(str(repo))
        subprocess.run(init_command, check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Speculoos Test")
        git(repo, "config", "user.email", "speculoos@example.invalid")
        self.write_yaml(repo, self.fresque_file, self.fresque_payload())
        self.write_yaml(repo, self.feuilleton_file, self.feuilleton_payload())
        conventional_task = repo / ".speculoos/tasks/pr-101-first.yaml"
        conventional_task.parent.mkdir(parents=True, exist_ok=True)
        conventional_task.write_text(
            "id: pr-101-first\ntitle: Existing PR metadata\n",
            encoding="utf-8",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "ready project sources")
        return repo

    def orchestration(self) -> dict[str, str]:
        return {
            "workflow_owner": "speculoos",
            "conversation_owner": "openclaw",
            "agent_adapter": "codex",
            "model_profile": "implementation",
        }

    def fresque_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "fresque",
            "id": "project",
            "task_id": "pr-100-project",
            "status": "ready",
            "orchestration": self.orchestration(),
            "objective": "Build two bounded features.",
            "context": ["docs/roadmap.md"],
            "assumptions": ["Routine features target dev."],
            "questions": [],
            "answers": {},
            "decisions": ["Use deterministic task contracts."],
            "risks": ["Source drift must block."],
            "acceptance_criteria": ["Both episodes are materialized."],
            "allowed_paths": ["src", "tests", "docs"],
            "blocked_paths": [".github/workflows"],
            "validation": ["python -m unittest"],
            "artifacts_to_create": [self.fresque_file],
            "tasks": [
                {
                    "id": "pr-101-first",
                    "summary": "Build the first feature.",
                    "allowed_paths": ["src/first.py", "tests/test_first.py"],
                    "acceptance_criteria": ["First feature passes."],
                    "validation": ["python -m unittest tests.test_first -q"],
                },
                {
                    "id": "pr-102-second",
                    "summary": "Build the second feature.",
                    "allowed_paths": ["src/second.py", "tests/test_second.py"],
                    "acceptance_criteria": ["Second feature passes."],
                    "validation": ["python -m unittest tests.test_second -q"],
                    "depends_on": ["pr-101-first"],
                },
            ],
            "ready_state": {"status": "ready"},
        }

    def feuilleton_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "feuilleton",
            "id": "project",
            "task_id": "pr-100-project",
            "status": "ready",
            "orchestration": self.orchestration(),
            "objective": "Run two bounded feature episodes.",
            "episodes": [
                {
                    "id": "first",
                    "status": "planned",
                    "objective": "Build the first feature.",
                    "dependencies": [],
                    "acceptance_criteria": ["First feature passes."],
                    "allowed_paths": ["src/first.py", "tests/test_first.py"],
                    "validation": ["python -m unittest tests.test_first -q"],
                    "run_location": {
                        "strategy": "new-worktree",
                        "branch": "speculoos/pr-101-first",
                    },
                    "task_id": "pr-101-first",
                    "base_branch": "dev",
                },
                {
                    "id": "second",
                    "status": "planned",
                    "objective": "Build the second feature.",
                    "dependencies": ["first"],
                    "acceptance_criteria": ["Second feature passes."],
                    "allowed_paths": ["src/second.py", "tests/test_second.py"],
                    "validation": ["python -m unittest tests.test_second -q"],
                    "run_location": {
                        "strategy": "new-worktree",
                        "branch": "speculoos/pr-102-second",
                    },
                    "task_id": "pr-102-second",
                    "base_branch": "dev",
                },
            ],
            "carry_forward": ["One feature completion does not complete the project."],
            "adaptation_history": [],
            "artifacts_to_create": [self.feuilleton_file],
            "ready_state": {"status": "ready"},
        }

    def write_yaml(self, repo: Path, relative: str, payload: dict[str, Any]) -> None:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    def commit_payload(self, repo: Path, relative: str, payload: dict[str, Any]) -> None:
        self.write_yaml(repo, relative, payload)
        git(repo, "add", relative)
        git(repo, "commit", "-m", f"change {Path(relative).name}")

    def args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, object] = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "fresque_file": self.fresque_file,
            "feuilleton_file": self.feuilleton_file,
            "expected_head": None,
            "expected_fresque_blob": None,
            "expected_feuilleton_blob": None,
            "apply": False,
            "confirmation": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_explicit_parallel_claims_materialize_exact_v02_contracts(self) -> None:
        from speculoos.conflict_reservations import build_conflict_graph

        repo = self.make_repo()
        feuilleton = self.feuilleton_payload()
        for episode in feuilleton["episodes"]:
            episode.update({
                "read_paths": ["docs/roadmap.md"],
                "exclusive_write_paths": list(episode["allowed_paths"]),
                "generated_namespaces": [],
                "resource_claims": [{"name": "provider", "mode": "shared"}],
                "integration_class": "parallel_frontier",
            })
        self.commit_payload(repo, self.feuilleton_file, feuilleton)

        report = collect_project_init(self.args(repo))
        self.assertEqual(report["status"], "ok", report["blockers"])
        contracts = [item["payload"] for item in report["task_contracts"]]
        self.assertEqual([item["schema_version"] for item in contracts], ["0.2", "0.2"])
        self.assertEqual(
            contracts[0]["exclusive_write_paths"],
            ["src/first.py", "tests/test_first.py"],
        )
        self.assertEqual(contracts[1]["dependencies"], [
            {"episode_id": "first", "task_id": "pr-101-first"},
        ])
        graph = build_conflict_graph(contracts)
        self.assertEqual(len(graph.tasks), 2)
        self.assertNotEqual(graph.tasks[0].reservation_id, graph.tasks[1].reservation_id)
        self.assertEqual(
            report["facts"]["project_plan_sha256"],
            collect_project_init(self.args(repo))["facts"]["project_plan_sha256"],
        )

    def test_unreserved_allowed_path_blocks_parallel_project_init(self) -> None:
        repo = self.make_repo()
        feuilleton = self.feuilleton_payload()
        feuilleton["episodes"][0].update({
            "read_paths": [],
            "exclusive_write_paths": ["src/first.py"],
            "generated_namespaces": [],
            "resource_claims": [],
            "integration_class": "parallel_frontier",
        })
        self.commit_payload(repo, self.feuilleton_file, feuilleton)

        report = collect_project_init(self.args(repo))
        self.assertNotEqual(report["status"], "ok")
        self.assertIn(
            "allowed write path lacks a reservation claim: tests/test_first.py",
            " ".join(report["blockers"]),
        )

    def test_incomplete_parallel_claims_block_project_init(self) -> None:
        repo = self.make_repo()
        feuilleton = self.feuilleton_payload()
        feuilleton["episodes"][0]["read_paths"] = ["docs/roadmap.md"]
        self.commit_payload(repo, self.feuilleton_file, feuilleton)

        report = collect_project_init(self.args(repo))
        self.assertNotEqual(report["status"], "ok")
        self.assertIn("v0.2 claims are incomplete", " ".join(report["blockers"]))

    def test_dry_run_accepts_sha256_git_object_format(self) -> None:
        repo = self.make_repo(object_format="sha256")
        head = git(repo, "rev-parse", "HEAD").stdout.strip()
        fresque_blob = git(repo, "rev-parse", f"HEAD:{self.fresque_file}").stdout.strip()
        feuilleton_blob = git(repo, "rev-parse", f"HEAD:{self.feuilleton_file}").stdout.strip()

        report = collect_project_init(
            self.args(
                repo,
                expected_head=head,
                expected_fresque_blob=fresque_blob,
                expected_feuilleton_blob=feuilleton_blob,
            )
        )

        self.assertEqual(git(repo, "rev-parse", "--show-object-format").stdout.strip(), "sha256")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(head), 64)
        contract_source = report["task_contracts"][0]["payload"]["source"]
        self.assertEqual(contract_source["head_sha"], head)
        self.assertEqual(contract_source["fresque"]["blob_sha"], fresque_blob)
        self.assertEqual(contract_source["feuilleton"]["blob_sha"], feuilleton_blob)

    def test_dry_run_is_byte_stable_and_binds_every_identity(self) -> None:
        repo = self.make_repo()

        first = collect_project_init(self.args(repo))
        second = collect_project_init(self.args(repo))

        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["facts"]["ritournelle_mode"], "dry-run")
        self.assertEqual(first["facts"]["files_written"], 0)
        self.assertEqual(first["facts"]["task_contract_count"], 2)
        self.assertEqual(first["facts"]["project_plan_sha256"], second["facts"]["project_plan_sha256"])
        self.assertEqual(
            [contract["yaml"] for contract in first["task_contracts"]],
            [contract["yaml"] for contract in second["task_contracts"]],
        )
        self.assertEqual(first["project_journal"]["json"], second["project_journal"]["json"])
        contract = first["task_contracts"][0]["payload"]
        self.assertEqual(contract["identity"]["task_id"], "pr-101-first")
        self.assertEqual(contract["identity"]["base_branch"], "dev")
        self.assertEqual(contract["identity"]["head_branch"], "speculoos/pr-101-first")
        self.assertEqual(
            contract["run_location"],
            {"strategy": "new-worktree", "branch": "speculoos/pr-101-first"},
        )
        self.assertEqual(contract["dependencies"], [])
        self.assertEqual(len(contract["identity"]["dependencies_sha256"]), 64)
        self.assertEqual(len(contract["identity"]["scope_sha256"]), 64)
        self.assertEqual(len(contract["identity"]["validation_sha256"]), 64)
        self.assertEqual(len(contract["identity"]["delivery_policy_sha256"]), 64)
        second_contract = first["task_contracts"][1]["payload"]
        self.assertEqual(
            second_contract["dependencies"],
            [{"episode_id": "first", "task_id": "pr-101-first"}],
        )
        self.assertEqual(contract["source"]["head_sha"], git(repo, "rev-parse", "HEAD").stdout.strip())
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-101-first.yaml").exists()
        )
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())

    def test_confirmed_apply_writes_only_contracts_and_git_private_journal(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]

        applied = collect_project_init(self.args(repo, apply=True, confirmation=confirmation_digest))

        self.assertEqual(applied["status"], "ok")
        self.assertEqual(applied["facts"]["files_written"], 3)
        expected = {
            ".speculoos/task-contracts/project/pr-101-first.yaml",
            ".speculoos/task-contracts/project/pr-102-second.yaml",
            "git-private:speculoos/ritournelle/project/journal.json",
        }
        self.assertEqual(set(applied["written"]), expected)
        self.assertEqual(
            (repo / ".speculoos/tasks/pr-101-first.yaml").read_text(encoding="utf-8"),
            "id: pr-101-first\ntitle: Existing PR metadata\n",
        )
        private_root = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
        journal = private_root / "speculoos/ritournelle/project/journal.json"
        self.assertTrue(journal.exists())
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())
        self.assertFalse(applied["facts"]["executor_spawned"])
        self.assertFalse(applied["facts"]["git_branch_created"])
        self.assertFalse(applied["facts"]["external_write_performed"])

        replay = collect_project_init(self.args(repo, apply=True, confirmation=confirmation_digest))
        self.assertEqual(replay["status"], "ok")
        self.assertEqual(replay["facts"]["files_written"], 0)
        self.assertEqual(replay["written"], [])

    def test_replay_rejects_insecure_existing_or_raced_journal_mode(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        applied = collect_project_init(
            self.args(repo, apply=True, confirmation=confirmation_digest)
        )
        self.assertEqual(applied["status"], "ok")
        journal = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()) / "speculoos/ritournelle/project/journal.json"
        journal.chmod(0o644)

        insecure = collect_project_init(
            self.args(repo, apply=True, confirmation=confirmation_digest)
        )

        self.assertEqual(insecure["status"], "blocked")
        self.assertIn("must be mode 0600", " ".join(insecure["blockers"]))
        self.assertEqual(journal.stat().st_mode & 0o777, 0o644)
        self.assertEqual(insecure["written"], [])

        journal.chmod(0o600)
        real_stage = ritournelle_module._stage_output

        def weaken_journal_after_staging(
            repo_path: Path,
            output: ritournelle_module.TransactionOutput,
            parents: dict[str, int],
            created_dirs: list[ritournelle_module.CreatedDirectory],
        ) -> ritournelle_module.StagedOutput:
            item = real_stage(repo_path, output, parents, created_dirs)
            if output.required_existing_mode is not None:
                ((output.root or repo_path) / output.path).chmod(0o644)
            return item

        with mock.patch(
            "speculoos.ritournelle._stage_output",
            side_effect=weaken_journal_after_staging,
        ):
            raced = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertEqual(raced["status"], "blocked")
        self.assertIn("must be mode 0600", " ".join(raced["blockers"]))
        self.assertEqual(raced["written"], [])
        self.assertEqual(journal.stat().st_mode & 0o777, 0o644)

    def test_entry_state_rechecks_leaf_identity_and_mode_after_read(self) -> None:
        expected = b'{"status":"initialized"}\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            journal = root / "journal.json"
            backup = root / "journal-backup.json"
            journal.write_bytes(expected)
            journal.chmod(0o600)
            parent = os.open(
                root,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
            )
            self.addCleanup(os.close, parent)
            real_read = os.read
            replaced = False

            def replace_leaf_then_read(descriptor: int, size: int) -> bytes:
                nonlocal replaced
                if not replaced:
                    journal.rename(backup)
                    journal.write_bytes(expected)
                    journal.chmod(0o644)
                    replaced = True
                return real_read(descriptor, size)

            with mock.patch(
                "speculoos.ritournelle.os.read",
                side_effect=replace_leaf_then_read,
            ):
                replaced_state = ritournelle_module._entry_state(
                    parent,
                    journal.name,
                    expected,
                    required_mode=0o600,
                )

            self.assertEqual(replaced_state, "unsafe")
            self.assertEqual(journal.stat().st_mode & 0o777, 0o644)

            journal.unlink()
            backup.rename(journal)
            journal.chmod(0o600)
            weakened = False

            def weaken_leaf_then_read(descriptor: int, size: int) -> bytes:
                nonlocal weakened
                if not weakened:
                    journal.chmod(0o644)
                    weakened = True
                return real_read(descriptor, size)

            with mock.patch(
                "speculoos.ritournelle.os.read",
                side_effect=weaken_leaf_then_read,
            ):
                weakened_state = ritournelle_module._entry_state(
                    parent,
                    journal.name,
                    expected,
                    required_mode=0o600,
                )

            self.assertEqual(weakened_state, "wrong-mode")
            self.assertEqual(journal.stat().st_mode & 0o777, 0o644)

    def test_destination_preflight_cannot_follow_raced_symlink_or_block_on_fifo(self) -> None:
        expected = b"expected contract bytes\n"
        relative = ".speculoos/task-contracts/project/pr-101-first.yaml"
        for replacement in ("symlink", "fifo"):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                destination = repo / relative
                destination.parent.mkdir(parents=True)
                destination.write_bytes(expected)
                outside = repo / "outside.txt"
                outside.write_bytes(b"outside bytes must not be read\n")
                real_open = os.open
                replaced = False

                def replace_leaf_before_open(
                    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
                    flags: int,
                    mode: int = 0o777,
                    *,
                    dir_fd: int | None = None,
                ) -> int:
                    nonlocal replaced
                    if (
                        not replaced
                        and path == destination.name
                        and dir_fd is not None
                        and not flags & getattr(os, "O_DIRECTORY", 0)
                    ):
                        self.assertTrue(flags & getattr(os, "O_NOFOLLOW", 0))
                        self.assertTrue(flags & getattr(os, "O_NONBLOCK", 0))
                        destination.unlink()
                        if replacement == "symlink":
                            destination.symlink_to(outside)
                        else:
                            os.mkfifo(destination)
                        replaced = True
                    return real_open(path, flags, mode, dir_fd=dir_fd)

                blockers: list[str] = []
                with (
                    mock.patch(
                        "speculoos.ritournelle._descriptor_transaction_supported",
                        return_value=True,
                    ),
                    mock.patch(
                        "speculoos.ritournelle.os.open",
                        side_effect=replace_leaf_before_open,
                    ),
                ):
                    ritournelle_module._preflight_destination(
                        repo,
                        relative,
                        expected,
                        blockers,
                    )

                self.assertTrue(replaced)
                self.assertIn("unsafe destination", " ".join(blockers))
                self.assertEqual(outside.read_bytes(), b"outside bytes must not be read\n")

    def test_private_journal_is_git_private_and_report_has_logical_path_only(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        report = collect_project_init(
            self.args(repo, apply=True, confirmation=dry_run["facts"]["project_plan_sha256"])
        )
        self.assertEqual(report["status"], "ok")
        logical = "git-private:speculoos/ritournelle/project/journal.json"
        self.assertEqual(report["project_journal"]["path"], logical)
        self.assertIn(logical, report["written"])
        self.assertFalse((repo / ".speculoos/ritournelle").exists())
        git_dir = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
        self.assertNotIn(str(git_dir), repr(report))
        journal = git_dir / "speculoos/ritournelle/project/journal.json"
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)

    def test_gitignore_changes_do_not_affect_git_private_journal(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        (repo / ".gitignore").write_text("# unrelated policy change\n", encoding="utf-8")
        report = collect_project_init(
            self.args(
                repo,
                apply=True,
                confirmation=dry_run["facts"]["project_plan_sha256"],
            )
        )
        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertFalse((repo / ".speculoos/ritournelle").exists())
        git_dir = Path(
            git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()
        )
        self.assertTrue((git_dir / "speculoos/ritournelle/project/journal.json").exists())

    def test_private_journal_resolves_through_linked_worktree_gitfile(self) -> None:
        repo = self.make_repo()
        linked = repo.parent / (repo.name + "-linked")
        git(repo, "worktree", "add", "--detach", str(linked), "HEAD")
        self.addCleanup(lambda: subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(linked)], check=False))
        dry_run = collect_project_init(self.args(linked))
        report = collect_project_init(self.args(linked, apply=True, confirmation=dry_run["facts"]["project_plan_sha256"]))
        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertFalse((linked / ".speculoos/ritournelle").exists())
        git_dir = Path(git(linked, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
        self.assertTrue((git_dir / "speculoos/ritournelle/project/journal.json").exists())

    def test_apply_requires_exact_dry_run_confirmation(self) -> None:
        repo = self.make_repo()

        report = collect_project_init(self.args(repo, apply=True, confirmation="0" * 64))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("exact dry-run project_plan_sha256", " ".join(report["blockers"]))
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-101-first.yaml").exists()
        )
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())

    def test_rejects_uncommitted_or_stale_source_digest(self) -> None:
        repo = self.make_repo()
        path = repo / self.feuilleton_file
        path.write_text(path.read_text(encoding="utf-8") + "# uncommitted\n", encoding="utf-8")

        dirty = collect_project_init(self.args(repo))

        self.assertEqual(dirty["status"], "blocked")
        self.assertIn("stale or uncommitted bytes", " ".join(dirty["blockers"]))
        git(repo, "checkout", "--", self.feuilleton_file)

        stale = collect_project_init(self.args(repo, expected_fresque_blob="f" * 40))
        self.assertEqual(stale["status"], "blocked")
        self.assertIn("stale fresque source digest", " ".join(stale["blockers"]))

    def test_rejects_parent_segments_in_raw_source_arguments(self) -> None:
        repo = self.make_repo()

        report = collect_project_init(
            self.args(
                repo,
                fresque_file=".speculoos/fresques/../fresques/project.yaml",
            )
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("must not contain parent path segments", " ".join(report["blockers"]))
        self.assertEqual(report["task_contracts"], [])

    def test_source_symlink_swap_cannot_redirect_descriptor_read(self) -> None:
        repo = self.make_repo()
        original = repo / self.fresque_file
        backup = original.with_name("fresque-backup.yaml")
        outside_temp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_temp.cleanup)
        outside = Path(outside_temp.name) / "fresque.yaml"
        outside.write_bytes(original.read_bytes())
        real_read = ritournelle_module._read_source_descriptor
        swapped = False

        def swap_before_descriptor_read(
            repo_path: Path,
            relative: str,
            kind: str,
            blockers: list[str],
        ) -> bytes | None:
            nonlocal swapped
            if kind == "fresque" and not swapped:
                original.rename(backup)
                original.symlink_to(outside)
                swapped = True
            return real_read(repo_path, relative, kind, blockers)

        with mock.patch(
            "speculoos.ritournelle._read_source_descriptor",
            side_effect=swap_before_descriptor_read,
        ):
            report = collect_project_init(self.args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("not a stable regular indexed file", " ".join(report["blockers"]))
        self.assertEqual(report["task_contracts"], [])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO creation is unavailable")
    def test_source_fifo_is_rejected_before_opening(self) -> None:
        repo = self.make_repo()
        source = repo / self.fresque_file
        source.unlink()
        os.mkfifo(source)

        report = collect_project_init(self.args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("not a stable regular indexed file", " ".join(report["blockers"]))
        self.assertEqual(report["task_contracts"], [])

    def test_rejects_ambiguous_binding_and_dependency_cycle(self) -> None:
        repo = self.make_repo()
        fresque = self.fresque_payload()
        fresque["tasks"].append(copy.deepcopy(fresque["tasks"][0]))
        self.commit_payload(repo, self.fresque_file, fresque)

        ambiguous = collect_project_init(self.args(repo))

        self.assertEqual(ambiguous["status"], "blocked")
        self.assertIn("ambiguous Fresque task bindings", " ".join(ambiguous["blockers"]))

        repo = self.make_repo()
        feuilleton = self.feuilleton_payload()
        feuilleton["episodes"][0]["dependencies"] = ["second"]
        feuilleton["episodes"][1]["dependencies"] = ["first"]
        self.commit_payload(repo, self.feuilleton_file, feuilleton)

        cyclic = collect_project_init(self.args(repo))
        self.assertEqual(cyclic["status"], "blocked")
        self.assertIn("dependencies", " ".join(cyclic["blockers"]))

    def test_rejects_duplicate_isolated_head_branches(self) -> None:
        feuilleton_payload = self.feuilleton_payload()
        feuilleton_payload["episodes"][1]["run_location"]["branch"] = (
            "speculoos/pr-101-first"
        )
        fresque = ritournelle_module.SourceBinding(
            kind="fresque",
            path=self.fresque_file,
            blob_sha="a" * 40,
            sha256="b" * 64,
            payload=self.fresque_payload(),
        )
        feuilleton = ritournelle_module.SourceBinding(
            kind="feuilleton",
            path=self.feuilleton_file,
            blob_sha="c" * 40,
            sha256="d" * 64,
            payload=feuilleton_payload,
        )
        blockers: list[str] = []
        checks: list[dict[str, str]] = []

        ritournelle_module._validate_project_binding(
            fresque,
            feuilleton,
            blockers,
            checks,
        )

        self.assertIn("ambiguous isolated head branch", " ".join(blockers))

    def test_rejects_path_policy_conflict_and_non_dev_delivery(self) -> None:
        repo = self.make_repo()
        fresque = self.fresque_payload()
        fresque["tasks"][0]["allowed_paths"] = ["src/different.py"]
        self.commit_payload(repo, self.fresque_file, fresque)

        conflict = collect_project_init(self.args(repo))

        self.assertEqual(conflict["status"], "blocked")
        self.assertIn("scope conflicts", " ".join(conflict["blockers"]))

        repo = self.make_repo()
        feuilleton = self.feuilleton_payload()
        feuilleton["episodes"][0]["base_branch"] = "main"
        self.commit_payload(repo, self.feuilleton_file, feuilleton)

        non_dev = collect_project_init(self.args(repo))
        self.assertEqual(non_dev["status"], "blocked")
        self.assertIn("base_branch must be dev", " ".join(non_dev["blockers"]))

    def test_rejects_dot_or_empty_scope_components_before_policy_comparison(self) -> None:
        for unsafe in (
            "./.github/workflows/unsafe.yaml",
            ".github//workflows/unsafe.yaml",
            ".github/workflows/./unsafe.yaml",
            ".",
        ):
            with self.subTest(unsafe=unsafe):
                repo = self.make_repo()
                fresque = self.fresque_payload()
                feuilleton = self.feuilleton_payload()
                fresque["tasks"][0]["allowed_paths"] = [unsafe]
                feuilleton["episodes"][0]["allowed_paths"] = [unsafe]
                self.commit_payload(repo, self.fresque_file, fresque)
                self.commit_payload(repo, self.feuilleton_file, feuilleton)

                report = collect_project_init(self.args(repo))

                self.assertEqual(report["status"], "blocked")
                blocker_text = " ".join(report["blockers"])
                self.assertIn("unsafe allowed paths", blocker_text)
                self.assertIn("path-policy conflict", blocker_text)
                self.assertNotIn(
                    "pr-101-first",
                    [contract["task_id"] for contract in report["task_contracts"]],
                )

    def test_unsafe_overwrite_is_all_or_blocked(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        destination = repo / ".speculoos/task-contracts/project/pr-101-first.yaml"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("id: pr-101-first\nowner: human\n", encoding="utf-8")

        report = collect_project_init(self.args(repo, apply=True, confirmation=confirmation_digest))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("unsafe overwrite refused", " ".join(report["blockers"]))
        self.assertEqual(destination.read_text(encoding="utf-8"), "id: pr-101-first\nowner: human\n")
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-102-second.yaml").exists()
        )
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())

    def test_apply_fails_closed_without_descriptor_transaction_support(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]

        with mock.patch(
            "speculoos.ritournelle._descriptor_transaction_supported",
            return_value=False,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("no-follow directory descriptor support", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertFalse((repo / ".speculoos/task-contracts").exists())
        self.assertFalse((repo / ".speculoos/ritournelle").exists())

    @unittest.skipIf(ritournelle_module.fcntl is None, "POSIX file locking unavailable")
    def test_apply_fails_closed_while_transaction_lock_is_held(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        lock_descriptor = ritournelle_module._acquire_transaction_lock(repo)
        try:
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )
        finally:
            assert ritournelle_module.fcntl is not None
            ritournelle_module.fcntl.flock(
                lock_descriptor,
                ritournelle_module.fcntl.LOCK_UN,
            )
            os.close(lock_descriptor)

        self.assertEqual(report["status"], "blocked")
        self.assertIn("another Ritournelle project-init transaction", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertFalse((repo / ".speculoos/task-contracts").exists())
        self.assertFalse((repo / ".speculoos/ritournelle").exists())

    def test_output_failure_rolls_back_every_file_created_by_apply(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        real_link = ritournelle_module._link_staged_output
        call_count = 0

        def fail_git_private_journal_link(item: ritournelle_module.StagedOutput) -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 3:
                raise OSError("injected Git-private journal output failure")
            real_link(item)

        with mock.patch(
            "speculoos.ritournelle._link_staged_output",
            side_effect=fail_git_private_journal_link,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("injected Git-private journal output failure", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-101-first.yaml").exists()
        )
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-102-second.yaml").exists()
        )
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())
        git_dir = Path(
            git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()
        )
        self.assertFalse((git_dir / "speculoos/ritournelle/project/journal.json").exists())
        self.assertFalse((repo / ".speculoos/task-contracts").exists())
        self.assertFalse((repo / ".speculoos/ritournelle").exists())

    def test_concurrent_divergent_creation_blocks_and_rolls_back_prior_output(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        real_link = ritournelle_module._link_staged_output
        call_count = 0

        def race_second_link(item: ritournelle_module.StagedOutput) -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                descriptor = os.open(
                    Path(item.output.path).name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o644,
                    dir_fd=item.parent,
                )
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(b"concurrent divergent bytes\n")
            real_link(item)

        with mock.patch(
            "speculoos.ritournelle._link_staged_output",
            side_effect=race_second_link,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        first = repo / ".speculoos/task-contracts/project/pr-101-first.yaml"
        raced = repo / ".speculoos/task-contracts/project/pr-102-second.yaml"
        self.assertEqual(report["status"], "blocked")
        self.assertIn("unsafe overwrite refused", " ".join(report["blockers"]))
        self.assertFalse(first.exists())
        self.assertEqual(raced.read_text(encoding="utf-8"), "concurrent divergent bytes\n")
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())

    def test_source_change_during_staging_blocks_before_output_commit(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        real_stage = ritournelle_module._stage_output
        changed = False

        def change_source_after_first_stage(
            repo_path: Path,
            output: ritournelle_module.TransactionOutput,
            parents: dict[str, int],
            created_dirs: list[ritournelle_module.CreatedDirectory],
        ) -> ritournelle_module.StagedOutput:
            nonlocal changed
            item = real_stage(repo_path, output, parents, created_dirs)
            if not changed:
                source = repo / self.fresque_file
                source.write_text(
                    source.read_text(encoding="utf-8") + "# concurrent worktree change\n",
                    encoding="utf-8",
                )
                changed = True
            return item

        with (
            mock.patch(
                "speculoos.ritournelle._stage_output",
                side_effect=change_source_after_first_stage,
            ),
            mock.patch("speculoos.ritournelle._link_staged_output") as link_output,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertTrue(changed)
        link_output.assert_not_called()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("stale or uncommitted bytes", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertFalse((repo / ".speculoos/task-contracts").exists())
        self.assertFalse((repo / ".speculoos/ritournelle").exists())

    def test_source_head_change_during_commit_rolls_back_all_outputs(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        original_head = git(repo, "rev-parse", "HEAD").stdout.strip()
        real_link = ritournelle_module._link_staged_output
        changed = False

        def change_head_after_first_link(item: ritournelle_module.StagedOutput) -> None:
            nonlocal changed
            real_link(item)
            if changed:
                return
            source = repo / self.fresque_file
            source.write_text(
                source.read_text(encoding="utf-8") + "# concurrent committed change\n",
                encoding="utf-8",
            )
            git(repo, "add", self.fresque_file)
            git(repo, "commit", "-m", "concurrent source change")
            changed = True

        with mock.patch(
            "speculoos.ritournelle._link_staged_output",
            side_effect=change_head_after_first_link,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertTrue(changed)
        self.assertNotEqual(git(repo, "rev-parse", "HEAD").stdout.strip(), original_head)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("stale source HEAD", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertFalse((repo / ".speculoos/task-contracts").exists())
        self.assertFalse((repo / ".speculoos/ritournelle").exists())

    def test_terminal_source_snapshot_catches_drift_during_final_gate(self) -> None:
        for drift in ("head", "index", "worktree"):
            with self.subTest(drift=drift):
                repo = self.make_repo()
                dry_run = collect_project_init(self.args(repo))
                confirmation_digest = dry_run["facts"]["project_plan_sha256"]
                real_link = ritournelle_module._link_staged_output
                real_load = ritournelle_module._load_exact_head_source
                linked = False
                changed = False

                def note_link(item: ritournelle_module.StagedOutput) -> None:
                    nonlocal linked
                    real_link(item)
                    linked = True

                def drift_after_fresque_read(
                    repo_path: Path,
                    kind: str,
                    raw_path: object,
                    head_sha: str,
                    expected_blob: str | None,
                    blockers: list[str],
                    checks: list[dict[str, str]],
                ) -> ritournelle_module.SourceBinding | None:
                    nonlocal changed
                    binding = real_load(
                        repo_path,
                        kind,
                        raw_path,
                        head_sha,
                        expected_blob,
                        blockers,
                        checks,
                    )
                    if linked and kind == "fresque" and not changed:
                        if drift == "head":
                            unrelated = repo / "concurrent.txt"
                            unrelated.write_text("concurrent commit\n", encoding="utf-8")
                            git(repo, "add", unrelated.name)
                            git(repo, "commit", "-m", "concurrent unrelated commit")
                        else:
                            source = repo / self.fresque_file
                            source.write_text(
                                source.read_text(encoding="utf-8")
                                + f"# concurrent {drift} drift\n",
                                encoding="utf-8",
                            )
                            if drift == "index":
                                git(repo, "add", self.fresque_file)
                        changed = True
                    return binding

                with (
                    mock.patch(
                        "speculoos.ritournelle._link_staged_output",
                        side_effect=note_link,
                    ),
                    mock.patch(
                        "speculoos.ritournelle._load_exact_head_source",
                        side_effect=drift_after_fresque_read,
                    ),
                ):
                    report = collect_project_init(
                        self.args(repo, apply=True, confirmation=confirmation_digest)
                    )

                self.assertTrue(changed)
                self.assertEqual(report["status"], "blocked")
                self.assertIn("source", " ".join(report["blockers"]))
                self.assertEqual(report["written"], [])
                self.assertFalse((repo / ".speculoos/task-contracts").exists())
                self.assertFalse((repo / ".speculoos/ritournelle").exists())

    def test_final_apply_gate_leaf_replacement_cannot_report_success(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        destination = repo / ".speculoos/task-contracts/project/pr-101-first.yaml"
        real_validate = ritournelle_module._project_init_apply_state_blockers
        validation_count = 0
        replaced = False

        def replace_output_after_final_apply_state(
            repo_path: Path,
            fresque: ritournelle_module.SourceBinding,
            feuilleton: ritournelle_module.SourceBinding,
            head_sha: str,
        ) -> list[str]:
            nonlocal replaced, validation_count
            blockers = real_validate(
                repo_path,
                fresque,
                feuilleton,
                head_sha,
            )
            validation_count += 1
            if validation_count == 3:
                destination.unlink()
                destination.write_text("concurrent divergent bytes\n", encoding="utf-8")
                replaced = True
            return blockers

        with mock.patch(
            "speculoos.ritournelle._project_init_apply_state_blockers",
            side_effect=replace_output_after_final_apply_state,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertTrue(replaced)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("after final apply-state verification", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertEqual(destination.read_text(encoding="utf-8"), "concurrent divergent bytes\n")
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-102-second.yaml").exists()
        )
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())

    def test_terminal_transaction_gate_rechecks_leaf_after_apply_state_reads(
        self,
    ) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        destination = repo / ".speculoos/task-contracts/project/pr-101-first.yaml"
        real_validate = ritournelle_module._project_init_apply_state_blockers
        validation_count = 0
        replaced = False

        def replace_output_during_terminal_transaction_gate(
            repo_path: Path,
            fresque: ritournelle_module.SourceBinding,
            feuilleton: ritournelle_module.SourceBinding,
            head_sha: str,
        ) -> list[str]:
            nonlocal replaced, validation_count
            blockers = real_validate(
                repo_path,
                fresque,
                feuilleton,
                head_sha,
            )
            validation_count += 1
            if validation_count == 5:
                destination.unlink()
                destination.write_text("concurrent divergent bytes\n", encoding="utf-8")
                replaced = True
            return blockers

        with mock.patch(
            "speculoos.ritournelle._project_init_apply_state_blockers",
            side_effect=replace_output_during_terminal_transaction_gate,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertTrue(replaced)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("during terminal transaction verification", " ".join(report["blockers"]))
        self.assertEqual(report["written"], [])
        self.assertEqual(destination.read_text(encoding="utf-8"), "concurrent divergent bytes\n")
        self.assertFalse(
            (repo / ".speculoos/task-contracts/project/pr-102-second.yaml").exists()
        )
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())

    def test_parent_symlink_replacement_cannot_redirect_transaction(self) -> None:
        repo = self.make_repo()
        dry_run = collect_project_init(self.args(repo))
        confirmation_digest = dry_run["facts"]["project_plan_sha256"]
        real_link = ritournelle_module._link_staged_output
        original_parent = repo / ".speculoos/task-contracts/project"
        moved_parent = repo / ".speculoos/task-contracts/moved-project"
        outside_temp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_temp.cleanup)
        outside = Path(outside_temp.name)
        swapped = False

        def replace_parent_then_link(item: ritournelle_module.StagedOutput) -> None:
            nonlocal swapped
            if not swapped:
                original_parent.rename(moved_parent)
                original_parent.symlink_to(outside, target_is_directory=True)
                swapped = True
            real_link(item)

        with mock.patch(
            "speculoos.ritournelle._link_staged_output",
            side_effect=replace_parent_then_link,
        ):
            report = collect_project_init(
                self.args(repo, apply=True, confirmation=confirmation_digest)
            )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("destination parent changed", " ".join(report["blockers"]))
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(list(moved_parent.iterdir()), [])
        self.assertFalse((repo / ".speculoos/ritournelle/project/journal.json").exists())


class RitournelleReducerTests(unittest.TestCase):
    project_id = "project"

    def step_args(self, repo: Path, **overrides: object) -> argparse.Namespace:
        values: dict[str, object] = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": None,
            "project_id": self.project_id,
            "task_id": None,
            "lease_owner": "test-owner",
            "lease_ttl_seconds": 300,
            "max_transitions": 10_000,
            "deadline_unix": None,
            "now_unix": 1_700_000_000,
            "pause": False,
            "pause_reason": None,
            "clear_pause": False,
            "cancel": False,
            "cancel_reason": None,
            "set_manual_gate": None,
            "manual_gate_detail": None,
            "clear_manual_gate": None,
            "complete_task": False,
            "release_lease": False,
            "release_reason": None,
            "apply": False,
            "confirmation": None,
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def initialized_repo(self) -> Path:
        base = RitournelleProjectInitTests()
        self.addCleanup(base.doCleanups)
        repo = base.make_repo()
        dry_run = collect_project_init(base.args(repo))
        applied = collect_project_init(
            base.args(repo, apply=True, confirmation=dry_run["facts"]["project_plan_sha256"])
        )
        self.assertEqual(applied["status"], "ok", applied["blockers"])
        return repo

    def journal_path(self, repo: Path) -> Path:
        git_dir = Path(
            git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()
        )
        return git_dir / "speculoos/ritournelle/project/journal.json"

    def load_journal(self, repo: Path) -> dict[str, Any]:
        return json.loads(self.journal_path(repo).read_text(encoding="utf-8"))

    def write_journal(self, repo: Path, payload: dict[str, Any]) -> None:
        path = self.journal_path(repo)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        path.chmod(0o600)

    def test_replay_is_deterministic_and_step_selects_one_task(self) -> None:
        repo = self.initialized_repo()
        first = collect_reducer_step(self.step_args(repo))
        second = collect_reducer_step(self.step_args(repo))

        self.assertEqual(first["status"], "ok", first["blockers"])
        self.assertEqual(first["proposed_transition"]["event"], "task_selected")
        self.assertEqual(first["facts"]["transition_event"], "task_selected")
        self.assertEqual(first["facts"]["step_plan_sha256"], second["facts"]["step_plan_sha256"])
        self.assertEqual(first["state"]["transition_count"], 0)

        applied = collect_reducer_step(
            self.step_args(
                repo,
                apply=True,
                confirmation=first["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(applied["status"], "ok", applied["blockers"])
        self.assertEqual(applied["facts"]["files_written"], 1)
        journal = self.load_journal(repo)
        self.assertEqual(len(journal["journal"]["events"]), 2)
        replayed = replay_reducer_state(journal["journal"]["events"], [])
        self.assertEqual(replayed.selected_task.task_id, "pr-101-first")
        self.assertEqual(replayed.transition_count, 1)

    def test_non_object_journal_event_fails_closed(self) -> None:
        repo = self.initialized_repo()
        payload = self.load_journal(repo)
        payload["journal"]["events"].append("malformed-event")
        self.write_journal(repo, payload)

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("event 2 must be an object", " ".join(report["blockers"]))
        self.assertEqual(self.load_journal(repo), payload)

    def test_control_transition_cannot_bypass_tampered_plan_binding(self) -> None:
        repo = self.initialized_repo()
        dry_run = collect_reducer_step(self.step_args(repo, pause=True))
        self.assertEqual(dry_run["status"], "ok", dry_run["blockers"])
        payload = self.load_journal(repo)
        payload["source"]["head_sha"] = "0" * 40
        self.write_journal(repo, payload)

        report = collect_reducer_step(
            self.step_args(
                repo,
                pause=True,
                apply=True,
                confirmation=dry_run["facts"]["step_plan_sha256"],
            )
        )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("immutable source", " ".join(report["blockers"]))
        self.assertEqual(len(self.load_journal(repo)["journal"]["events"]), 1)

    def test_default_clock_lease_confirmation_survives_next_second(self) -> None:
        repo = self.initialized_repo()
        select_dry = collect_reducer_step(self.step_args(repo))
        selected = collect_reducer_step(
            self.step_args(
                repo,
                apply=True,
                confirmation=select_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(selected["status"], "ok", selected["blockers"])

        with mock.patch("speculoos.ritournelle.time.time", return_value=1_700_000_100):
            lease_dry = collect_reducer_step(self.step_args(repo, now_unix=None))
        with mock.patch("speculoos.ritournelle.time.time", return_value=1_700_000_101):
            lease_apply = collect_reducer_step(
                self.step_args(
                    repo,
                    now_unix=None,
                    apply=True,
                    confirmation=lease_dry["facts"]["step_plan_sha256"],
                )
            )

        self.assertEqual(lease_apply["status"], "ok", lease_apply["blockers"])
        self.assertEqual(lease_apply["facts"]["now_unix"], 1_700_000_100)
        self.assertEqual(lease_apply["proposed_transition"]["event"], "lease_acquired")

    def test_default_clock_rejects_confirmation_for_expired_lease(self) -> None:
        repo = self.initialized_repo()
        select_dry = collect_reducer_step(self.step_args(repo))
        selected = collect_reducer_step(
            self.step_args(
                repo,
                apply=True,
                confirmation=select_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(selected["status"], "ok", selected["blockers"])
        before = self.journal_path(repo).read_bytes()

        with mock.patch("speculoos.ritournelle.time.time", return_value=1_700_000_100):
            lease_dry = collect_reducer_step(
                self.step_args(repo, now_unix=None, lease_ttl_seconds=2)
            )
        with mock.patch("speculoos.ritournelle.time.time", return_value=1_700_000_102):
            lease_apply = collect_reducer_step(
                self.step_args(
                    repo,
                    now_unix=None,
                    lease_ttl_seconds=2,
                    apply=True,
                    confirmation=lease_dry["facts"]["step_plan_sha256"],
                )
            )

        self.assertEqual(lease_apply["status"], "blocked")
        self.assertIn("exact dry-run step_plan_sha256", " ".join(lease_apply["blockers"]))
        self.assertEqual(self.journal_path(repo).read_bytes(), before)

    def test_invalid_lease_clock_and_ttl_cannot_poison_journal(self) -> None:
        repo = self.initialized_repo()
        select_dry = collect_reducer_step(self.step_args(repo))
        selected = collect_reducer_step(
            self.step_args(
                repo,
                apply=True,
                confirmation=select_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(selected["status"], "ok", selected["blockers"])
        before = self.journal_path(repo).read_bytes()

        invalid_inputs = (
            ({"now_unix": -1}, "--now-unix must be non-negative"),
            ({"lease_ttl_seconds": 0}, "--lease-ttl-seconds must be greater than zero"),
            ({"lease_ttl_seconds": -1}, "--lease-ttl-seconds must be greater than zero"),
        )
        for overrides, expected_blocker in invalid_inputs:
            with self.subTest(overrides=overrides):
                report = collect_reducer_step(
                    self.step_args(
                        repo,
                        apply=True,
                        confirmation="0" * 64,
                        **overrides,
                    )
                )
                self.assertEqual(report["status"], "blocked")
                self.assertIn(expected_blocker, " ".join(report["blockers"]))
                self.assertIsNone(report["proposed_transition"])
                self.assertEqual(self.journal_path(repo).read_bytes(), before)

                replay_blockers: list[str] = []
                payload = self.load_journal(repo)
                replay_reducer_state(payload["journal"]["events"], replay_blockers)
                self.assertEqual(replay_blockers, [])

    def test_apply_requires_exact_confirmation_and_replay_matches_state(self) -> None:
        repo = self.initialized_repo()
        dry_run = collect_reducer_step(self.step_args(repo))
        blocked = collect_reducer_step(
            self.step_args(repo, apply=True, confirmation="0" * 64)
        )
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("step_plan_sha256", " ".join(blocked["blockers"]))

        applied = collect_reducer_step(
            self.step_args(repo, apply=True, confirmation=dry_run["facts"]["step_plan_sha256"])
        )
        self.assertEqual(applied["status"], "ok", applied["blockers"])
        self.assertEqual(
            applied["facts"]["post_state_fingerprint"],
            applied["state"]["fingerprint"],
        )

    def test_initial_task_binding_selects_only_requested_contract(self) -> None:
        repo = self.initialized_repo()

        report = collect_reducer_step(
            self.step_args(repo, task_id="pr-102-second")
        )

        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertEqual(report["proposed_transition"]["event"], "task_selected")
        self.assertEqual(report["proposed_transition"]["task_id"], "pr-102-second")

    def test_immutable_task_binding_mismatch_blocks(self) -> None:
        repo = self.initialized_repo()
        dry = collect_reducer_step(self.step_args(repo))
        collect_reducer_step(
            self.step_args(
                repo,
                apply=True,
                confirmation=dry["facts"]["step_plan_sha256"],
            )
        )
        report = collect_reducer_step(self.step_args(repo, task_id="pr-102-second"))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("task binding mismatch", " ".join(report["blockers"]))

    def test_replayed_task_selection_must_match_contract_summary(self) -> None:
        repo = self.initialized_repo()
        select_dry = collect_reducer_step(self.step_args(repo))
        collect_reducer_step(
            self.step_args(repo, apply=True, confirmation=select_dry["facts"]["step_plan_sha256"])
        )
        payload = self.load_journal(repo)
        payload["journal"]["events"][1]["head_branch"] = "speculoos/forged-head"
        self.write_journal(repo, payload)

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("does not match immutable contract summary", " ".join(report["blockers"]))

    def test_reducer_completes_first_task_and_selects_second(self) -> None:
        repo = self.initialized_repo()

        def apply_next(**overrides: object) -> dict[str, Any]:
            dry = collect_reducer_step(self.step_args(repo, **overrides))
            self.assertEqual(dry["status"], "ok", dry["blockers"])
            applied = collect_reducer_step(
                self.step_args(
                    repo,
                    apply=True,
                    confirmation=dry["facts"]["step_plan_sha256"],
                    **overrides,
                )
            )
            self.assertEqual(applied["status"], "ok", applied["blockers"])
            return applied

        self.assertEqual(apply_next()["facts"]["transition_event"], "task_selected")
        self.assertEqual(apply_next()["facts"]["transition_event"], "lease_acquired")
        self.assertEqual(apply_next()["facts"]["transition_event"], "lease_released")
        waiting = collect_reducer_step(self.step_args(repo))
        self.assertEqual(waiting["status"], "blocked")
        self.assertIsNone(waiting["proposed_transition"])
        self.assertIn("awaits explicit --complete-task", " ".join(waiting["blockers"]))

        completed = apply_next(complete_task=True)
        self.assertEqual(completed["facts"]["transition_event"], "task_completed")
        self.assertEqual(completed["state"]["completed_task_ids"], ["pr-101-first"])

        second = collect_reducer_step(self.step_args(repo))
        self.assertEqual(second["status"], "ok", second["blockers"])
        self.assertEqual(second["proposed_transition"]["event"], "task_selected")
        self.assertEqual(second["proposed_transition"]["task_id"], "pr-102-second")

    def test_task_completion_cannot_bypass_active_pause(self) -> None:
        repo = self.initialized_repo()

        def apply_next(**overrides: object) -> dict[str, Any]:
            dry = collect_reducer_step(self.step_args(repo, **overrides))
            self.assertEqual(dry["status"], "ok", dry["blockers"])
            return collect_reducer_step(
                self.step_args(
                    repo,
                    apply=True,
                    confirmation=dry["facts"]["step_plan_sha256"],
                    **overrides,
                )
            )

        apply_next()
        apply_next()
        apply_next()
        pause = apply_next(pause=True)
        self.assertEqual(pause["status"], "ok", pause["blockers"])
        before = self.journal_path(repo).read_bytes()

        completion = collect_reducer_step(
            self.step_args(
                repo, complete_task=True, apply=True, confirmation="0" * 64
            )
        )
        self.assertEqual(completion["status"], "blocked")
        self.assertIsNone(completion["proposed_transition"])
        self.assertEqual(self.journal_path(repo).read_bytes(), before)
        replay_blockers: list[str] = []
        replay_reducer_state(self.load_journal(repo)["journal"]["events"], replay_blockers)
        self.assertEqual(replay_blockers, [])

    def test_replay_rejects_reselection_of_completed_task(self) -> None:
        repo = self.initialized_repo()

        def apply_next(**overrides: object) -> None:
            dry = collect_reducer_step(self.step_args(repo, **overrides))
            applied = collect_reducer_step(
                self.step_args(
                    repo,
                    apply=True,
                    confirmation=dry["facts"]["step_plan_sha256"],
                    **overrides,
                )
            )
            self.assertEqual(applied["status"], "ok", applied["blockers"])

        apply_next()
        apply_next()
        apply_next()
        apply_next(complete_task=True)
        payload = self.load_journal(repo)
        duplicate = dict(payload["journal"]["events"][1])
        duplicate["sequence"] = len(payload["journal"]["events"]) + 1
        payload["journal"]["events"].append(duplicate)

        replay_blockers: list[str] = []
        replay_reducer_state(payload["journal"]["events"], replay_blockers)

        self.assertIn("task_selected is not legal", " ".join(replay_blockers))

    def test_replay_rejects_invalid_task_selection_bindings(self) -> None:
        repo = self.initialized_repo()
        initial = self.load_journal(repo)["journal"]["events"][0]
        valid = {
            "sequence": 2,
            "event": "task_selected",
            "task_id": "pr-101-first",
            "episode_id": "first",
            "contract_sha256": "a" * 64,
            "base_branch": "dev",
            "head_branch": "speculoos/pr-101-first",
        }
        cases = (
            ("task_id", "../unsafe", "task or episode id is invalid"),
            ("episode_id", "../unsafe", "task or episode id is invalid"),
            ("base_branch", "main", "base_branch must be dev"),
            ("head_branch", "speculoos/forged", "head_branch binding is invalid"),
        )
        for field, value, expected in cases:
            with self.subTest(field=field):
                event = dict(valid)
                event[field] = value
                blockers: list[str] = []
                replay_reducer_state([initial, event], blockers)
                self.assertIn(expected, " ".join(blockers))

    def test_replay_rejects_boolean_integer_fields(self) -> None:
        repo = self.initialized_repo()
        payload = self.load_journal(repo)
        bool_sequence = [dict(event) for event in payload["journal"]["events"]]
        bool_sequence[0]["sequence"] = True
        blockers: list[str] = []
        replay_reducer_state(bool_sequence, blockers)
        self.assertIn("sequence must be an integer", " ".join(blockers))

        for _ in range(2):
            dry = collect_reducer_step(self.step_args(repo))
            applied = collect_reducer_step(
                self.step_args(
                    repo,
                    apply=True,
                    confirmation=dry["facts"]["step_plan_sha256"],
                )
            )
            self.assertEqual(applied["status"], "ok", applied["blockers"])
        events = [dict(event) for event in self.load_journal(repo)["journal"]["events"]]
        events[-1]["expires_at"] = True
        blockers = []
        replay_reducer_state(events, blockers)
        self.assertIn("expires_at must be a non-negative integer", " ".join(blockers))

    def test_foreign_active_lease_blocks_automatic_transition(self) -> None:
        repo = self.initialized_repo()
        select = collect_reducer_step(
            self.step_args(repo, apply=True, confirmation=collect_reducer_step(self.step_args(repo))["facts"]["step_plan_sha256"])
        )
        self.assertEqual(select["status"], "ok", select["blockers"])
        lease_dry = collect_reducer_step(self.step_args(repo, lease_owner="owner-a"))
        lease_apply = collect_reducer_step(
            self.step_args(
                repo,
                lease_owner="owner-a",
                apply=True,
                confirmation=lease_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(lease_apply["status"], "ok", lease_apply["blockers"])
        blocked = collect_reducer_step(self.step_args(repo, lease_owner="owner-b"))
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("lease is held by owner-a", " ".join(blocked["blockers"]))

    def test_foreign_owner_cannot_release_active_lease(self) -> None:
        repo = self.initialized_repo()
        select_dry = collect_reducer_step(self.step_args(repo))
        collect_reducer_step(
            self.step_args(repo, apply=True, confirmation=select_dry["facts"]["step_plan_sha256"])
        )
        lease_dry = collect_reducer_step(self.step_args(repo, lease_owner="owner-a"))
        lease_apply = collect_reducer_step(
            self.step_args(
                repo,
                lease_owner="owner-a",
                apply=True,
                confirmation=lease_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(lease_apply["status"], "ok", lease_apply["blockers"])
        before = self.journal_path(repo).read_bytes()

        release = collect_reducer_step(
            self.step_args(repo, lease_owner="owner-b", release_lease=True)
        )

        self.assertEqual(release["status"], "blocked")
        self.assertIn("lease is held by owner-a", " ".join(release["blockers"]))
        self.assertEqual(self.journal_path(repo).read_bytes(), before)

    def test_active_manual_gate_cannot_be_overwritten_or_poison_replay(self) -> None:
        repo = self.initialized_repo()
        gate_dry = collect_reducer_step(
            self.step_args(repo, set_manual_gate="review", manual_gate_detail="needs review")
        )
        gate_apply = collect_reducer_step(
            self.step_args(
                repo,
                set_manual_gate="review",
                manual_gate_detail="needs review",
                apply=True,
                confirmation=gate_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(gate_apply["status"], "ok", gate_apply["blockers"])
        before = self.journal_path(repo).read_bytes()

        overwrite = collect_reducer_step(
            self.step_args(
                repo,
                set_manual_gate="other",
                manual_gate_detail="overwrite",
                apply=True,
                confirmation="0" * 64,
            )
        )
        self.assertEqual(overwrite["status"], "blocked")
        self.assertIsNone(overwrite["proposed_transition"])
        self.assertEqual(self.journal_path(repo).read_bytes(), before)

        replay_blockers: list[str] = []
        replay_reducer_state(self.load_journal(repo)["journal"]["events"], replay_blockers)
        self.assertEqual(replay_blockers, [])

    def test_cancelled_reducer_cannot_append_control_event(self) -> None:
        repo = self.initialized_repo()
        cancel_dry = collect_reducer_step(self.step_args(repo, cancel=True))
        cancel_apply = collect_reducer_step(
            self.step_args(
                repo,
                cancel=True,
                apply=True,
                confirmation=cancel_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(cancel_apply["status"], "ok", cancel_apply["blockers"])
        before = self.journal_path(repo).read_bytes()

        pause_after_cancel = collect_reducer_step(self.step_args(repo, pause=True))

        self.assertEqual(pause_after_cancel["status"], "blocked")
        self.assertIn("cancelled", " ".join(pause_after_cancel["blockers"]))
        self.assertEqual(self.journal_path(repo).read_bytes(), before)

    def test_replay_rejects_illegal_transition_sequence(self) -> None:
        repo = self.initialized_repo()
        payload = self.load_journal(repo)
        payload["journal"]["events"].append(
            {
                "sequence": 2,
                "event": "lease_acquired",
                "lease_id": "before-selection",
                "owner": "owner-a",
                "expires_at": 1_700_000_300,
                "task_id": "pr-101-first",
            }
        )
        self.write_journal(repo, payload)

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("lease_acquired is not legal", " ".join(report["blockers"]))

    def test_failed_journal_replacement_restores_exact_prior_bytes(self) -> None:
        repo = self.initialized_repo()
        dry = collect_reducer_step(self.step_args(repo))
        before = self.journal_path(repo).read_bytes()
        real_entry_state = ritournelle_module._entry_state
        calls = 0

        def fail_post_replace(*args: object, **kwargs: object) -> str:
            nonlocal calls
            calls += 1
            if calls == 2:
                return "unsafe"
            return real_entry_state(*args, **kwargs)

        with mock.patch(
            "speculoos.ritournelle._entry_state",
            side_effect=fail_post_replace,
        ):
            report = collect_reducer_step(
                self.step_args(
                    repo,
                    apply=True,
                    confirmation=dry["facts"]["step_plan_sha256"],
                )
            )

        self.assertEqual(report["status"], "blocked")
        self.assertIn("verification failed after replace", " ".join(report["blockers"]))
        self.assertEqual(self.journal_path(repo).read_bytes(), before)
        self.assertEqual(self.journal_path(repo).stat().st_mode & 0o777, 0o600)

    def test_expired_lease_blocks_automatic_transition(self) -> None:
        repo = self.initialized_repo()
        select_dry = collect_reducer_step(self.step_args(repo, now_unix=1_700_000_000))
        collect_reducer_step(
            self.step_args(
                repo,
                now_unix=1_700_000_000,
                apply=True,
                confirmation=select_dry["facts"]["step_plan_sha256"],
            )
        )
        lease_dry = collect_reducer_step(self.step_args(repo, lease_owner="owner-a", now_unix=1_700_000_000))
        collect_reducer_step(
            self.step_args(
                repo,
                lease_owner="owner-a",
                now_unix=1_700_000_000,
                apply=True,
                confirmation=lease_dry["facts"]["step_plan_sha256"],
            )
        )
        blocked = collect_reducer_step(self.step_args(repo, lease_owner="owner-a", now_unix=1_700_000_500))
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("lease has expired", " ".join(blocked["blockers"]))

    def test_pause_cancel_and_manual_gate_stop_automatic_advance(self) -> None:
        repo = self.initialized_repo()
        pause_dry = collect_reducer_step(self.step_args(repo, pause=True))
        pause_apply = collect_reducer_step(
            self.step_args(
                repo,
                pause=True,
                apply=True,
                confirmation=pause_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(pause_apply["status"], "ok", pause_apply["blockers"])
        paused = collect_reducer_step(self.step_args(repo))
        self.assertEqual(paused["status"], "blocked")
        self.assertIn("paused", " ".join(paused["blockers"]))

        cleared = collect_reducer_step(self.step_args(repo, clear_pause=True))
        clear_apply = collect_reducer_step(
            self.step_args(
                repo,
                clear_pause=True,
                apply=True,
                confirmation=cleared["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(clear_apply["status"], "ok", clear_apply["blockers"])

        gate_dry = collect_reducer_step(
            self.step_args(repo, set_manual_gate="operator-review", manual_gate_detail="hold")
        )
        gate_apply = collect_reducer_step(
            self.step_args(
                repo,
                set_manual_gate="operator-review",
                manual_gate_detail="hold",
                apply=True,
                confirmation=gate_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(gate_apply["status"], "ok", gate_apply["blockers"])
        gated = collect_reducer_step(self.step_args(repo))
        self.assertEqual(gated["status"], "blocked")
        self.assertIn("manual gate", " ".join(gated["blockers"]))

        clear_gate_dry = collect_reducer_step(self.step_args(repo, clear_manual_gate="operator-review"))
        clear_gate_apply = collect_reducer_step(
            self.step_args(
                repo,
                clear_manual_gate="operator-review",
                apply=True,
                confirmation=clear_gate_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(clear_gate_apply["status"], "ok", clear_gate_apply["blockers"])

        cancel_dry = collect_reducer_step(self.step_args(repo, cancel=True, cancel_reason="stop"))
        cancel_apply = collect_reducer_step(
            self.step_args(
                repo,
                cancel=True,
                cancel_reason="stop",
                apply=True,
                confirmation=cancel_dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(cancel_apply["status"], "ok", cancel_apply["blockers"])
        cancelled = collect_reducer_step(self.step_args(repo))
        self.assertEqual(cancelled["status"], "blocked")
        self.assertIn("cancelled", " ".join(cancelled["blockers"]))

    def test_timeout_and_transition_limit_stop_without_advancing(self) -> None:
        repo = self.initialized_repo()
        timed = collect_reducer_step(self.step_args(repo, deadline_unix=1_699_999_999))
        self.assertEqual(timed["status"], "blocked")
        self.assertIn("deadline", " ".join(timed["blockers"]))

        limited = collect_reducer_step(self.step_args(repo, max_transitions=0))
        self.assertEqual(limited["status"], "blocked")
        self.assertIn("transition limit", " ".join(limited["blockers"]))

    def test_stale_base_branch_blocks(self) -> None:
        repo = self.initialized_repo()
        report = collect_reducer_step(self.step_args(repo, base="main"))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("stale base branch", " ".join(report["blockers"]))

    def test_exact_base_head_drift_blocks_without_advancing(self) -> None:
        repo = self.initialized_repo()
        before = self.load_journal(repo)
        (repo / "base-drift.txt").write_text("advanced\n", encoding="utf-8")
        git(repo, "add", "base-drift.txt")
        git(repo, "commit", "-m", "advance bound base")

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("stale base branch", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["transition_event"], "none")
        self.assertEqual(self.load_journal(repo), before)

    def test_tampered_project_plan_binding_blocks(self) -> None:
        repo = self.initialized_repo()
        journal = self.load_journal(repo)
        journal["task_contracts"].pop()
        journal["journal"]["events"][0]["plan_sha256"] = (
            ritournelle_module.canonical_payload_sha256(
                {
                    "schema_version": ritournelle_module.PROJECT_SCHEMA_VERSION,
                    "project_id": journal["id"],
                    "source": journal["source"],
                    "task_contracts": journal["task_contracts"],
                }
            )
        )
        self.write_journal(repo, journal)

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("plan binding mismatch", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["transition_event"], "none")

    def test_unselected_task_contract_byte_tamper_blocks_control_and_selection(self) -> None:
        repo = self.initialized_repo()
        journal = self.load_journal(repo)
        second = journal["task_contracts"][1]
        contract_path = repo / second["path"]
        contract_path.write_bytes(contract_path.read_bytes() + b"# tampered\n")

        control = collect_reducer_step(self.step_args(repo, pause=True))
        self.assertEqual(control["status"], "blocked")
        self.assertIn("bytes do not match", " ".join(control["blockers"]))
        self.assertIsNone(control["proposed_transition"])
        self.assertEqual(len(self.load_journal(repo)["journal"]["events"]), 1)

        selection = collect_reducer_step(self.step_args(repo))
        self.assertEqual(selection["status"], "blocked")
        self.assertIn("bytes do not match", " ".join(selection["blockers"]))
        self.assertIsNone(selection["proposed_transition"])
        self.assertEqual(selection["facts"]["transition_event"], "none")

    def test_selected_task_contract_byte_tamper_blocks_future_step(self) -> None:
        repo = self.initialized_repo()
        dry = collect_reducer_step(self.step_args(repo))
        selected = collect_reducer_step(
            self.step_args(
                repo,
                apply=True,
                confirmation=dry["facts"]["step_plan_sha256"],
            )
        )
        self.assertEqual(selected["status"], "ok", selected["blockers"])
        journal = self.load_journal(repo)
        contract_path = repo / journal["task_contracts"][0]["path"]
        contract_path.write_bytes(contract_path.read_bytes() + b"# tampered\n")

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("bytes do not match", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["transition_event"], "none")

    def test_task_contract_path_traversal_summary_fails_closed(self) -> None:
        repo = self.initialized_repo()
        journal = self.load_journal(repo)
        journal["task_contracts"][0]["path"] = "../outside.yaml"
        journal["journal"]["events"][0]["plan_sha256"] = (
            ritournelle_module.canonical_payload_sha256(
                {
                    "schema_version": ritournelle_module.PROJECT_SCHEMA_VERSION,
                    "project_id": journal["id"],
                    "source": journal["source"],
                    "task_contracts": journal["task_contracts"],
                }
            )
        )
        self.write_journal(repo, journal)

        report = collect_reducer_step(self.step_args(repo))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("path-unsafe", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["transition_event"], "none")

    def test_malformed_duplicate_and_out_of_order_events_fail_replay(self) -> None:
        repo = self.initialized_repo()
        journal = self.load_journal(repo)
        events = journal["journal"]["events"]

        malformed = list(events) + [{"sequence": 2, "event": "task_selected"}]
        blockers: list[str] = []
        replay_reducer_state(malformed, blockers)
        self.assertTrue(blockers)

        duplicate = list(events) + [
            {
                "sequence": 2,
                "event": "task_selected",
                "task_id": "pr-101-first",
                "episode_id": "first",
                "contract_sha256": "a" * 64,
                "base_branch": "dev",
                "head_branch": "speculoos/pr-101-first",
            },
            {
                "sequence": 2,
                "event": "pause_set",
                "reason": "dup",
            },
        ]
        blockers = []
        replay_reducer_state(duplicate, blockers)
        self.assertIn("duplicates sequence", " ".join(blockers))

        out_of_order = [
            events[0],
            {
                "sequence": 3,
                "event": "pause_set",
                "reason": "gap",
            },
        ]
        blockers = []
        replay_reducer_state(out_of_order, blockers)
        self.assertIn("contiguous sequence", " ".join(blockers))

    def test_step_json_report_uses_logical_journal_path_only(self) -> None:
        repo = self.initialized_repo()
        report = collect_reducer_step(self.step_args(repo))
        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertEqual(
            report["facts"]["journal_path"],
            "git-private:speculoos/ritournelle/project/journal.json",
        )
        git_dir = git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()
        self.assertNotIn(git_dir, json.dumps(report))


if __name__ == "__main__":
    unittest.main()
