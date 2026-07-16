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
            "status": "draft",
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
                },
                {
                    "id": "draft-status",
                    "status": "planned",
                    "objective": "Add Feuilleton draft and status commands.",
                    "dependencies": ["validators"],
                    "acceptance_criteria": ["Draft emits YAML and status reads it."],
                    "allowed_paths": ["src/speculoos/feuilleton.py", "src/speculoos/cli.py"],
                    "validation": ["python -m unittest tests.test_feuilleton tests.test_cli -q"],
                    "run_location": {"strategy": "feature_branch", "branch": None},
                },
            ],
            "carry_forward": ["Do not execute episodes in the first slice."],
            "adaptation_history": [],
            "artifacts_to_create": [".speculoos/feuilletons/pr-192.yaml"],
            "ready_state": {"status": "not_evaluated"},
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
