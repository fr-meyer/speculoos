from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from speculoos.artifacts import artifact_command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class ArtifactValidationTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def write_artifact(self, repo: Path, relative: str, payload: dict[str, Any]) -> Path:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
        return path

    def args(self, repo: Path, path: Path, kind: str) -> argparse.Namespace:
        return argparse.Namespace(
            command="artifact",
            artifact_command="validate",
            repo=str(repo),
            base="dev",
            repo_slug="fr-meyer/speculoos",
            kind=kind,
            artifact_file=str(path.relative_to(repo)),
            json=True,
        )

    def run_artifact(self, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = artifact_command(args)
        return exit_code, json.loads(stdout.getvalue())

    def fresque_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "fresque",
            "id": "pr-151-fresque",
            "task_id": "pr-151-artifact-schemas",
            "status": "ready",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "openkb-qwen-review",
            },
            "fil_ariane": [
                {
                    "private_transcript_ref": "openclaw-private://sessions/speculoos/pr-151",
                    "transcript_sha256": "a" * 64,
                },
                {"path": "docs/artifact-schemas.md"},
            ],
            "objective": "Validate committed planning artifacts.",
            "context": "Read-only local YAML validation.",
            "assumptions": ["Artifacts are committed in the repository."],
            "questions": [
                {
                    "id": "scope",
                    "field": "scope",
                    "reason": "Confirm the first slice stays read-only.",
                    "required_for_ready": True,
                    "status": "answered",
                }
            ],
            "answers": {
                "scope": {
                    "summary": "Only validation is in scope.",
                    "value": {"paths": ["src/speculoos/artifacts.py", "tests/test_artifacts.py"]},
                }
            },
            "decisions": ["Use explicit Python validators first."],
            "risks": ["Schema drift may need later versioning."],
            "acceptance_criteria": ["Valid artifacts produce status ok."],
            "allowed_paths": ["src/speculoos/artifacts.py", "tests/test_artifacts.py"],
            "blocked_paths": ["tmp/private"],
            "validation": ["python -m unittest discover -s tests"],
            "artifacts_to_create": [".speculoos/fresques/pr-151.yaml"],
            "tasks": [{"id": "validator", "summary": "Add validator."}],
            "ready_state": {"status": "ready"},
        }

    def embranchements_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "embranchements",
            "id": "pr-151-branching",
            "task_id": "pr-151-artifact-schemas",
            "status": "ready",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "cli",
                "agent_adapter": "codex",
                "model_profile": "openkb-qwen-review",
            },
            "strategy": "Feature branches target dev; releases promote main.",
            "base_branch": "dev",
            "target_branch": "speculoos/pr-151-artifact-schemas",
            "worktree_policy": "Worktrees isolate execution only.",
            "carry_uncommitted": False,
            "cleanup_policy": "Delete merged remote branches.",
            "release_flow": {
                "feature_pr_target": "dev",
                "release_pr_target": "main",
                "tag_source": "main",
                "review_unit": "pull_request",
                "worktree_review_unit": False,
            },
        }

    def croquis_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "croquis",
            "id": "pr-180-croquis",
            "task_id": "pr-180-croquis-no-write-mvp",
            "status": "draft",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/implementation_handoff",
            },
            "objective": "Plan a bounded single-PR implementation slice.",
            "target_paths": ["src/speculoos/croquis.py", "tests/test_croquis.py"],
            "read_paths": ["docs/carte-blanche-roadmap.md"],
            "allowed_paths": ["src/speculoos/croquis.py", "tests/test_croquis.py"],
            "blocked_paths": ["tmp/private"],
            "acceptance_criteria": ["Draft command emits valid Croquis YAML."],
            "implementation_steps": ["Wire CLI support.", "Validate artifact shape."],
            "validation": ["python -m unittest tests.test_croquis -q"],
            "risk_notes": ["Later Croquis critique/revise/ready commands stay out of scope."],
            "ready_state": {"status": "not_evaluated"},
        }

    def loupe_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "loupe",
            "id": "pr-186-loupe",
            "task_id": "pr-186-loupe-no-write-draft",
            "status": "draft",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/review",
            },
            "objective": "Review a PR and classify findings for later fixer handoff.",
            "review_target": {
                "kind": "pull_request",
                "ref": "185",
                "base_ref": "dev",
                "head_ref": "speculoos/pr-185-pr-184-closeout-metadata",
                "paths": ["src/speculoos/loupe.py", "tests/test_loupe.py"],
                "evidence_refs": ["https://github.com/fr-meyer/speculoos/pull/185"],
            },
            "categories": ["bug", "performance", "security", "clarity", "maintainability"],
            "severity_levels": ["blocker", "high", "medium", "low", "info"],
            "findings": [
                {
                    "id": "example-finding",
                    "category": "clarity",
                    "severity": "low",
                    "status": "open",
                    "summary": "Example finding summary.",
                    "affected_paths": ["docs/artifact-schemas.md"],
                    "evidence_ref": "docs/artifact-schemas.md",
                }
            ],
            "selected_epingles": [],
            "fix_handoff": {
                "status": "not_selected",
                "target_lane": "reprise",
                "selected_findings": [],
                "notes": [],
            },
            "verification": ["python -m unittest tests.test_loupe -q"],
            "verification_state": {"status": "not_evaluated", "findings": []},
            "ready_state": {"status": "not_evaluated"},
        }

    def epingles_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "epingles",
            "id": "pr-202-epingles",
            "task_id": "pr-202-epingles-fil-ariane-status",
            "status": "reviewed",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/review",
            },
            "source_loupe": {
                "kind": "loupe",
                "artifact": ".speculoos/loupes/pr-190-loupe.yaml",
                "review_target": "pull_request:200",
            },
            "findings": [
                {
                    "id": "missing-guard",
                    "source_finding_id": "missing-guard",
                    "category": "bug",
                    "severity": "high",
                    "status": "selected",
                    "summary": "Missing guard before applying fixes.",
                    "affected_paths": ["src/speculoos/loupe.py"],
                    "evidence_refs": ["https://github.com/fr-meyer/speculoos/pull/200"],
                    "selected_for_reprise": True,
                    "fil_ariane_refs": [".speculoos/fil-ariane/pr-202.yaml#review"],
                }
            ],
            "verification": ["python -m unittest tests.test_epingles -q"],
            "ready_state": {"status": "not_evaluated"},
        }

    def fil_ariane_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "fil_ariane",
            "id": "pr-202-trail",
            "task_id": "pr-202-epingles-fil-ariane-status",
            "status": "current",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/review",
            },
            "trail": [
                {
                    "id": "review",
                    "kind": "review",
                    "ref": "https://github.com/fr-meyer/speculoos/pull/200#pullrequestreview-4670163377",
                    "summary": "Mergeguez approved the exact head.",
                    "status": "current",
                },
                {
                    "id": "private-session",
                    "kind": "private_ref",
                    "ref": "openclaw-private://sessions/speculoos/pr-202",
                    "summary": "Private session trace retained outside the repository.",
                    "status": "current",
                    "sha256": "a" * 64,
                },
                {
                    "id": "cockpit-run-run-one",
                    "kind": "run",
                    "ref": "openclaw-private://runs/speculoos/pr-202/run-one",
                    "summary": "Cockpit run run-one attempt 1 finished with status succeeded.",
                    "status": "current",
                    "sha256": "b" * 64,
                    "source_kind": "speculoos.cockpit-run",
                    "source_schema_version": "0.2",
                    "run_id": "run-one",
                    "attempt": 1,
                    "run_status": "succeeded",
                    "resumable": False,
                    "executor": "local-command",
                },
            ],
            "ready_state": {"status": "not_evaluated"},
        }

    def feuilleton_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "feuilleton",
            "id": "pr-192-feuilleton",
            "task_id": "pr-192-feuilleton-no-write-draft",
            "status": "ready",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "boussole/planning",
            },
            "objective": "Plan ordered multi-PR work with verification between episodes.",
            "episodes": [
                {
                    "id": "validators",
                    "status": "planned",
                    "objective": "Add Feuilleton artifact validators.",
                    "dependencies": [],
                    "acceptance_criteria": ["Valid Feuilleton artifacts produce status ok."],
                    "allowed_paths": ["src/speculoos/artifacts.py", "tests/test_artifacts.py"],
                    "validation": ["python -m unittest tests.test_artifacts -q"],
                    "run_location": {
                        "strategy": "feature_branch",
                        "branch": "speculoos/pr-192-feuilleton-no-write-draft",
                    },
                    "task_id": "pr-192-feuilleton-no-write-draft",
                    "base_branch": "dev",
                },
                {
                    "id": "draft-status",
                    "status": "planned",
                    "objective": "Add Feuilleton draft and status commands.",
                    "dependencies": ["validators"],
                    "acceptance_criteria": ["Draft emits YAML and status reads it."],
                    "allowed_paths": ["src/speculoos/feuilleton.py", "src/speculoos/cli.py"],
                    "validation": ["python -m unittest tests.test_feuilleton tests.test_cli -q"],
                    "run_location": {
                        "strategy": "feature_branch",
                        "branch": "speculoos/pr-193-feuilleton-ready",
                    },
                    "task_id": "pr-193-feuilleton-ready",
                    "base_branch": "dev",
                },
            ],
            "carry_forward": ["Do not execute episodes in the first slice."],
            "adaptation_history": [],
            "artifacts_to_create": [".speculoos/feuilletons/pr-192.yaml"],
            "ready_state": {"status": "ready"},
        }

    def ritournelle_payload(self) -> dict[str, Any]:
        return {
            "schema_version": "0.1",
            "kind": "ritournelle",
            "id": "project-loop",
            "task_id": "pr-294-project-loop",
            "status": "initialized",
            "orchestration": {
                "workflow_owner": "speculoos",
                "conversation_owner": "openclaw",
                "agent_adapter": "codex",
                "model_profile": "implementation",
            },
            "source": {
                "head_sha": "a" * 40,
                "fresque": {
                    "path": ".speculoos/fresques/project-loop.yaml",
                    "blob_sha": "b" * 40,
                    "sha256": "c" * 64,
                },
                "feuilleton": {
                    "path": ".speculoos/feuilletons/project-loop.yaml",
                    "blob_sha": "d" * 40,
                    "sha256": "e" * 64,
                },
            },
            "task_contracts": [
                {
                    "task_id": "pr-295-first",
                    "episode_id": "first",
                    "path": ".speculoos/task-contracts/project-loop/pr-295-first.yaml",
                    "sha256": "f" * 64,
                }
            ],
            "journal": {
                "schema_version": "0.1",
                "kind": "ritournelle_private_journal",
                "events": [
                    {
                        "sequence": 1,
                        "event": "project_initialized",
                        "plan_sha256": "1" * 64,
                    }
                ],
            },
            "ready_state": {"status": "ready"},
        }

    def test_validates_fresque_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/fresques/pr-151.yaml", self.fresque_payload())
        exit_code, report = self.run_artifact(self.args(repo, path, "fresque"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["command"], "artifact validate")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "fresque")
        self.assertEqual(report["facts"]["artifact_schema_version"], "0.1")
        self.assertEqual(report["facts"]["artifact_task_id"], "pr-151-artifact-schemas")

    def test_validates_ritournelle_project_journal_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/ritournelle/project-loop/journal.json",
            self.ritournelle_payload(),
        )

        exit_code, report = self.run_artifact(self.args(repo, path, "ritournelle"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "ritournelle")

    def test_blocks_ritournelle_journal_with_unsafe_contract_path_or_digest(self) -> None:
        repo = self.make_repo()
        payload = self.ritournelle_payload()
        payload["task_contracts"][0]["path"] = "../private/task.yaml"
        payload["source"]["feuilleton"]["blob_sha"] = "stale"
        path = self.write_artifact(
            repo,
            ".speculoos/ritournelle/project-loop/journal.json",
            payload,
        )

        exit_code, report = self.run_artifact(self.args(repo, path, "ritournelle"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("must stay inside the repository", blockers)
        self.assertIn("blob_sha must be a full Git blob object id", blockers)

    def test_blocks_ritournelle_contract_path_in_conventional_task_namespace(self) -> None:
        repo = self.make_repo()
        payload = self.ritournelle_payload()
        payload["task_contracts"][0]["path"] = ".speculoos/tasks/pr-295-first.yaml"
        path = self.write_artifact(
            repo,
            ".speculoos/ritournelle/project-loop/journal.json",
            payload,
        )

        exit_code, report = self.run_artifact(self.args(repo, path, "ritournelle"))

        self.assertEqual(exit_code, 1)
        self.assertIn(
            ".speculoos/task-contracts/project-loop/pr-295-first.yaml",
            " ".join(report["blockers"]),
        )

    def test_blocks_raw_transcript_content(self) -> None:
        repo = self.make_repo()
        payload = self.fresque_payload()
        payload["answers"]["scope"]["transcript"] = "raw chat transcript should not be committed"
        path = self.write_artifact(repo, ".speculoos/fresques/pr-151.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fresque"))
        self.assertEqual(exit_code, 1)
        self.assertIn("must not embed raw private content", " ".join(report["blockers"]))

    def test_blocks_invalid_private_transcript_checksum(self) -> None:
        repo = self.make_repo()
        payload = self.fresque_payload()
        payload["fil_ariane"][0]["transcript_sha256"] = "abc"
        path = self.write_artifact(repo, ".speculoos/fresques/pr-151.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fresque"))
        self.assertEqual(exit_code, 1)
        self.assertIn("transcript_sha256 must be a 64-character lowercase hex digest", " ".join(report["blockers"]))

    def test_validates_embranchements_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(
            repo,
            ".speculoos/embranchements/pr-151.yaml",
            self.embranchements_payload(),
        )
        exit_code, report = self.run_artifact(self.args(repo, path, "embranchements"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "embranchements")

    def test_validates_croquis_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/croquis/pr-180.yaml", self.croquis_payload())
        exit_code, report = self.run_artifact(self.args(repo, path, "croquis"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "croquis")
        self.assertEqual(report["facts"]["artifact_task_id"], "pr-180-croquis-no-write-mvp")

    def test_validates_loupe_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/loupes/pr-186.yaml", self.loupe_payload())
        exit_code, report = self.run_artifact(self.args(repo, path, "loupe"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "loupe")
        self.assertEqual(report["facts"]["artifact_task_id"], "pr-186-loupe-no-write-draft")

    def test_validates_epingles_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", self.epingles_payload())
        exit_code, report = self.run_artifact(self.args(repo, path, "epingles"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "epingles")
        self.assertEqual(report["facts"]["artifact_task_id"], "pr-202-epingles-fil-ariane-status")

    def test_validates_fil_ariane_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", self.fil_ariane_payload())
        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "fil_ariane")
        self.assertEqual(report["facts"]["artifact_task_id"], "pr-202-epingles-fil-ariane-status")

    def test_blocks_malformed_openclaw_private_refs_in_generic_ref_fields(self) -> None:
        malformed = [
            "openclaw-private://",
            "openclaw-private://runs//run-one",
            "openclaw-private://runs/run-one?opaque=value",
            "openclaw-private://runs/run-one#fragment",
            "openclaw-private:/runs/run-one",
        ]
        for index, value in enumerate(malformed):
            with self.subTest(value=value):
                repo = self.make_repo()
                payload = self.fil_ariane_payload()
                payload["trail"][0]["ref"] = value
                path = self.write_artifact(
                    repo,
                    f".speculoos/fil-ariane/pr-202-{index}.yaml",
                    payload,
                )
                exit_code, report = self.run_artifact(
                    self.args(repo, path, "fil_ariane")
                )
                serialized = json.dumps(report, sort_keys=True)
                self.assertEqual(exit_code, 1)
                self.assertEqual(report["status"], "blocked")
                self.assertIn(
                    "must be a sanitized openclaw-private reference",
                    " ".join(report["blockers"]),
                )
                self.assertNotIn(value, serialized)

    def test_blocks_combined_legacy_and_nested_reprise_verify_bindings(self) -> None:
        for index, legacy_field in enumerate(
            [
                "workflow_transition",
                "finding_ids",
                "requested_outcome",
                "target_head_sha",
                "compagnon",
                "mode",
                "validation_sha256",
                "evidence_ref",
            ]
        ):
            with self.subTest(legacy_field=legacy_field):
                repo = self.make_repo()
                payload = self.fil_ariane_payload()
                entry = payload["trail"][2]
                nested = {
                    "workflow_transition": "reprise-verify",
                    "finding_ids": ["missing-guard"],
                    "requested_outcome": "resolved",
                    "target_head_sha": "c" * 40,
                    "compagnon": "local-command",
                    "mode": "validation",
                    "validation_sha256": "d" * 64,
                    "evidence_ref": entry["ref"],
                }
                entry["reprise_verify"] = nested
                entry[legacy_field] = nested[legacy_field]
                path = self.write_artifact(
                    repo,
                    f".speculoos/fil-ariane/pr-202-{index}.yaml",
                    payload,
                )

                exit_code, report = self.run_artifact(
                    self.args(repo, path, "fil_ariane")
                )

                self.assertEqual(exit_code, 1)
                self.assertIn(
                    "must not combine nested reprise_verify with legacy top-level "
                    "Reprise metadata",
                    " ".join(report["blockers"]),
                )

    def test_blocks_explicit_null_reprise_verify_with_or_without_legacy_fields(
        self,
    ) -> None:
        for with_legacy in (False, True):
            with self.subTest(with_legacy=with_legacy):
                repo = self.make_repo()
                payload = self.fil_ariane_payload()
                entry = payload["trail"][2]
                entry["reprise_verify"] = None
                if with_legacy:
                    entry["workflow_transition"] = "reprise-verify"
                path = self.write_artifact(
                    repo,
                    f".speculoos/fil-ariane/pr-202-null-{with_legacy}.yaml",
                    payload,
                )

                exit_code, report = self.run_artifact(
                    self.args(repo, path, "fil_ariane")
                )
                blockers = " ".join(report["blockers"])

                self.assertEqual(exit_code, 1)
                self.assertIn("reprise_verify must be an object", blockers)
                if with_legacy:
                    self.assertIn(
                        "must not combine nested reprise_verify with legacy top-level "
                        "Reprise metadata",
                        blockers,
                    )

    def test_validates_feuilleton_artifact(self) -> None:
        repo = self.make_repo()
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", self.feuilleton_payload())
        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["facts"]["artifact_declared_kind"], "feuilleton")
        self.assertEqual(report["facts"]["artifact_task_id"], "pr-192-feuilleton-no-write-draft")

    def test_blocks_feuilleton_forward_dependency(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["dependencies"] = ["draft-status"]
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))
        self.assertEqual(exit_code, 1)
        self.assertIn("dependencies must reference earlier episode ids", " ".join(report["blockers"]))

    def test_ready_feuilleton_requires_safe_episode_identity(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0].pop("task_id")
        payload["episodes"][1]["task_id"] = "unsafe task"
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("task_id must be an explicit slug-safe id", blockers)

    def test_ready_feuilleton_blocks_duplicate_executable_identity(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][1]["task_id"] = payload["episodes"][0]["task_id"]
        payload["episodes"][1]["run_location"]["branch"] = payload["episodes"][0]["run_location"]["branch"]
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("task_id must be unique across executable or completed Feuilleton episodes", blockers)
        self.assertIn(
            "run_location.branch must be unique across executable or completed Feuilleton episodes",
            blockers,
        )

    def test_ready_feuilleton_blocks_terminal_duplicate_episode_identity(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["status"] = "completed"
        payload["episodes"][0]["evidence_refs"] = ["https://example.test/pull/192"]
        payload["episodes"][1]["task_id"] = payload["episodes"][0]["task_id"]
        payload["episodes"][1]["run_location"]["branch"] = payload["episodes"][0]["run_location"]["branch"]
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("task_id must be unique across executable or completed Feuilleton episodes", blockers)
        self.assertIn(
            "run_location.branch must be unique across executable or completed Feuilleton episodes",
            blockers,
        )

    def test_active_or_completed_episode_requires_terminal_dependencies(self) -> None:
        for status in ("in_progress", "completed"):
            with self.subTest(status=status):
                repo = self.make_repo()
                payload = self.feuilleton_payload()
                payload["episodes"][0]["status"] = "planned"
                payload["episodes"][1]["status"] = status
                if status == "completed":
                    payload["episodes"][1]["evidence_refs"] = ["https://example.test/pull/192"]
                path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

                exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

                self.assertEqual(exit_code, 1)
                self.assertIn(
                    f"dependencies must be terminal before status {status}: validators",
                    " ".join(report["blockers"]),
                )

    def test_skipped_feuilleton_episode_cannot_retain_execution_evidence(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["status"] = "skipped"
        payload["episodes"][0]["evidence_refs"] = ["https://example.test/pull/192"]
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        self.assertIn("evidence_refs must be empty when status is skipped", " ".join(report["blockers"]))

    def test_completed_feuilleton_episode_must_retain_execution_identity(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["status"] = "completed"
        payload["episodes"][0]["evidence_refs"] = ["https://example.test/pull/192"]
        payload["episodes"][0].pop("task_id")
        payload["episodes"][0].pop("base_branch")
        payload["episodes"][0]["run_location"].pop("branch")
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("task_id must be an explicit slug-safe id for an executable or completed episode", blockers)
        self.assertIn("base_branch must be an explicit safe branch alias for an executable or completed episode", blockers)
        self.assertIn("run_location.branch must be explicit for an executable or completed episode", blockers)

    def test_ready_feuilleton_blocks_invalid_or_nonisolated_head_branch(self) -> None:
        for head_branch in ("foo/.bar", "foo.lock", "foo/bar.lock", "dev"):
            with self.subTest(head_branch=head_branch):
                repo = self.make_repo()
                payload = self.feuilleton_payload()
                payload["episodes"][0]["run_location"]["branch"] = head_branch
                path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

                exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

                self.assertEqual(exit_code, 1)
                blockers = " ".join(report["blockers"])
                if head_branch == "dev":
                    self.assertIn("run_location.branch must differ from base_branch", blockers)
                else:
                    self.assertIn("run_location.branch must be a safe branch alias", blockers)

    def test_ready_feuilleton_blocks_unknown_execution_strategy(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["run_location"]["strategy"] = "serial"
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        self.assertIn("run_location.strategy must be one of", " ".join(report["blockers"]))

    def test_ready_feuilleton_blocks_non_dev_feature_base(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["base_branch"] = "main"
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        self.assertIn("base_branch must be dev for feature execution", " ".join(report["blockers"]))

    def test_historical_feuilleton_draft_identity_boundary_is_warning_only(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["status"] = "draft"
        payload["ready_state"] = {"status": "not_evaluated"}
        for episode in payload["episodes"]:
            episode.pop("task_id")
            episode.pop("base_branch")
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 0)
        self.assertIn("historical draft compatibility boundary", " ".join(report["warnings"]))

    def test_historical_draft_rejects_present_but_unsafe_partial_identity(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["status"] = "draft"
        payload["ready_state"] = {"status": "not_evaluated"}
        payload["episodes"][0]["task_id"] = "unsafe task"
        payload["episodes"][0].pop("base_branch")
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        self.assertIn("task_id must be a slug-safe id", " ".join(report["blockers"]))

    def test_historical_draft_rejects_supplied_non_dev_or_matching_head_binding(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["status"] = "draft"
        payload["ready_state"] = {"status": "not_evaluated"}
        payload["episodes"][0]["base_branch"] = "main"
        payload["episodes"][0]["run_location"]["branch"] = "main"
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("base_branch must be dev for feature execution", blockers)
        self.assertIn("run_location.branch must differ from base_branch", blockers)

    def test_feuilleton_uses_only_normalized_lifecycle_statuses(self) -> None:
        repo = self.make_repo()
        payload = self.feuilleton_payload()
        payload["episodes"][0]["status"] = "pending"
        path = self.write_artifact(repo, ".speculoos/feuilletons/pr-192.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "feuilleton"))

        self.assertEqual(exit_code, 1)
        self.assertIn("planned", " ".join(report["blockers"]))
        self.assertIn("in_progress", " ".join(report["blockers"]))

    def test_blocks_invalid_loupe_finding_category(self) -> None:
        repo = self.make_repo()
        payload = self.loupe_payload()
        payload["findings"][0]["category"] = "style"
        path = self.write_artifact(repo, ".speculoos/loupes/pr-186.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "loupe"))
        self.assertEqual(exit_code, 1)
        self.assertIn("category must be one of", " ".join(report["blockers"]))

    def test_blocks_invalid_epingles_status(self) -> None:
        repo = self.make_repo()
        payload = self.epingles_payload()
        payload["findings"][0]["status"] = "verified-ish"
        path = self.write_artifact(repo, ".speculoos/epingles/pr-202.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "epingles"))
        self.assertEqual(exit_code, 1)
        self.assertIn("status must be one of", " ".join(report["blockers"]))

    def test_validates_fil_ariane_reprise_verify_run_context(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2]["reprise_verify"] = {
            "workflow_transition": "reprise-verify",
            "finding_ids": ["missing-guard"],
            "requested_outcome": "resolved",
            "target_head_sha": "c" * 40,
            "compagnon": "local-command",
            "mode": "validation",
            "validation_sha256": "d" * 64,
            "evidence_ref": payload["trail"][2]["ref"],
        }
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")

    def test_blocks_partial_or_unsafe_fil_ariane_reprise_verify_context(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2]["reprise_verify"] = {
            "workflow_transition": "reprise-verify",
            "finding_ids": ["missing-guard", "missing-guard"],
            "requested_outcome": "merged",
            "target_head_sha": "not-a-sha",
            "compagnon": "https://private.example",
            "validation_sha256": "not-a-digest",
            "evidence_ref": "file:///private/run.json",
        }
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))
        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("reprise_verify is missing mode", blockers)
        self.assertIn("finding_ids must not contain duplicates", blockers)
        self.assertIn("requested_outcome must be one of", blockers)
        self.assertIn("target_head_sha must be a 40-character", blockers)
        self.assertIn("compagnon must be a safe alias", blockers)

    def test_blocks_non_string_fil_ariane_reprise_verify_identifiers(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2]["reprise_verify"] = {
            "workflow_transition": "reprise-verify",
            "finding_ids": [123],
            "requested_outcome": "resolved",
            "target_head_sha": "c" * 40,
            "compagnon": 123,
            "mode": "validation",
            "validation_sha256": "d" * 64,
            "evidence_ref": payload["trail"][2]["ref"],
        }
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))

        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("finding_ids must be a non-empty list", blockers)
        self.assertIn("compagnon must be a safe alias", blockers)

    def test_accepts_failed_fil_ariane_still_failing_transition(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2].update(
            {
                "status": "failed",
                "run_status": "failed",
                "resumable": True,
                "reprise_verify": {
                    "workflow_transition": "reprise-verify",
                    "finding_ids": ["missing-guard"],
                    "requested_outcome": "still-failing",
                    "target_head_sha": "c" * 40,
                    "compagnon": "local-command",
                    "mode": "validation",
                    "validation_sha256": "d" * 64,
                    "evidence_ref": payload["trail"][2]["ref"],
                },
            }
        )
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")

    def test_legacy_reprise_transition_accepts_absent_bindings_but_validates_present_ones(self) -> None:
        cases = [
            (None, None, True),
            ("d" * 64, "matching", True),
            ("not-a-digest", "matching", False),
            ("d" * 64, "mismatched", False),
        ]
        for digest, evidence_ref_mode, expected_valid in cases:
            with self.subTest(
                digest=digest,
                evidence_ref_mode=evidence_ref_mode,
            ):
                repo = self.make_repo()
                payload = self.fil_ariane_payload()
                entry = payload["trail"][2]
                entry.update(
                    {
                        "workflow_transition": "reprise-verify",
                        "finding_ids": ["missing-guard"],
                        "requested_outcome": "resolved",
                        "target_head_sha": "c" * 40,
                        "compagnon": "local-command",
                        "mode": "validation",
                    }
                )
                if digest is not None:
                    entry["validation_sha256"] = digest
                if evidence_ref_mode == "matching":
                    entry["evidence_ref"] = entry["ref"]
                elif evidence_ref_mode == "mismatched":
                    entry["evidence_ref"] = (
                        "openclaw-private://runs/speculoos/pr-202/other-run"
                    )
                path = self.write_artifact(
                    repo,
                    ".speculoos/fil-ariane/pr-202.yaml",
                    payload,
                )

                exit_code, report = self.run_artifact(
                    self.args(repo, path, "fil_ariane")
                )

                self.assertEqual(exit_code, 0 if expected_valid else 1)
                if not expected_valid:
                    self.assertTrue(
                        any(
                            marker in " ".join(report["blockers"])
                            for marker in (
                                "validation_sha256 must be a 64-character",
                                "evidence_ref must match the run entry ref",
                            )
                        )
                    )

    def test_fil_ariane_reprise_outcome_status_matrix(self) -> None:
        cases = [
            ("resolved", "succeeded", True),
            ("resolved", "failed", False),
            ("fixed-pending-verify", "succeeded", True),
            ("fixed-pending-verify", "failed", False),
            ("still-failing", "failed", True),
            ("still-failing", "succeeded", False),
            ("accepted-risk", "succeeded", True),
            ("accepted-risk", "failed", True),
            ("accepted-risk", "timed_out", False),
        ]
        for outcome, run_status, expected_valid in cases:
            with self.subTest(outcome=outcome, run_status=run_status):
                repo = self.make_repo()
                payload = self.fil_ariane_payload()
                entry = payload["trail"][2]
                entry["run_status"] = run_status
                entry["status"] = "current" if run_status == "succeeded" else "failed"
                entry["resumable"] = run_status != "succeeded"
                entry["reprise_verify"] = {
                    "workflow_transition": "reprise-verify",
                    "finding_ids": ["missing-guard"],
                    "requested_outcome": outcome,
                    "target_head_sha": "c" * 40,
                    "compagnon": "local-command",
                    "mode": "validation",
                    "validation_sha256": "d" * 64,
                    "evidence_ref": entry["ref"],
                }
                path = self.write_artifact(
                    repo,
                    ".speculoos/fil-ariane/pr-202.yaml",
                    payload,
                )

                exit_code, report = self.run_artifact(
                    self.args(repo, path, "fil_ariane")
                )

                self.assertEqual(exit_code, 0 if expected_valid else 1)
                if not expected_valid:
                    self.assertIn(
                        "conflicts with requested_outcome",
                        " ".join(report["blockers"]),
                    )

    def test_legacy_fil_ariane_run_metadata_does_not_trigger_reprise_validation(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2]["mode"] = "validation"
        payload["trail"][2]["compagnon"] = "legacy-profile"
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)

        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")

    def test_blocks_fil_ariane_private_ref_without_private_scheme(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][1]["ref"] = "docs/private-session.md"
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))
        self.assertEqual(exit_code, 1)
        self.assertIn("must use openclaw-private://", " ".join(report["blockers"]))

    def test_blocks_inconsistent_fil_ariane_run_entry(self) -> None:
        repo = self.make_repo()
        payload = self.fil_ariane_payload()
        payload["trail"][2]["resumable"] = True
        payload["trail"][2]["attempt"] = 2
        path = self.write_artifact(repo, ".speculoos/fil-ariane/pr-202.yaml", payload)
        exit_code, report = self.run_artifact(self.args(repo, path, "fil_ariane"))
        self.assertEqual(exit_code, 1)
        blockers = " ".join(report["blockers"])
        self.assertIn("resumable conflicts with run_status", blockers)
        self.assertIn("attempt must be 1 without resume_from_run", blockers)

    def test_blocks_feature_prs_that_do_not_target_dev(self) -> None:
        repo = self.make_repo()
        payload = self.embranchements_payload()
        payload["release_flow"]["feature_pr_target"] = "main"
        path = self.write_artifact(
            repo,
            ".speculoos/embranchements/pr-151.yaml",
            payload,
        )
        exit_code, report = self.run_artifact(self.args(repo, path, "embranchements"))
        self.assertEqual(exit_code, 1)
        self.assertIn("release_flow.feature_pr_target must be dev", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
