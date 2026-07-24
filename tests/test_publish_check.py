from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from speculoos.publish_check import collect_publish_check


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class PublishCheckTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos/tasks").mkdir(parents=True)
        (repo / ".speculoos/publish-policy.yaml").write_text(
            """schema_version: 0.1
changed_files:
  required: true
  headings:
    - Changed Files
release_flow:
  canonical_phrases:
    - "feature PRs target `dev`"
    - "release/promotion PRs target `main`"
  forbidden_phrases:
    - "release PRs promote `dev` to `main`"
publication_boundary:
  required_terms:
    - Publication Boundary
    - Vibe/Plancha
    - release
    - credential
    - model-route
    - autonomous loop
    - approval
planning_only:
  markers:
    - Planning/docs/metadata only
  forbidden_overclaim_patterns:
    - '\\bimplements? new commands?\\b'
scrub_patterns:
  - name: competitor-reference
    regex: "t[r]aycer(-parity)?"
""",
            encoding="utf-8",
        )
        (repo / ".speculoos/actors.json").write_text(
            '{"defaults":{},"profiles":{},"branch_policies":['
            '{"name":"feature_to_dev","base_refs":["dev"],"head_patterns":["feature"],'
            '"auto_merge":{"enabled":true,"delete_branch_after_merge":true}}]}',
            encoding="utf-8",
        )
        (repo / ".speculoos/tasks/pr-149-publish-check-gate.yaml").write_text(
            """id: pr-149-publish-check-gate
title: Add publish-check gate
branch: feature
base_branch: dev
scope:
  - add publish-check
""",
            encoding="utf-8",
        )
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        git(repo, "checkout", "-b", "feature")
        (repo / "feature.txt").write_text("publish check\n", encoding="utf-8")
        git(repo, "add", "feature.txt")
        git(repo, "commit", "-m", "feature")
        return repo

    def write_packet(self, *, body: str, commit_message: str = "feat: add publish-check gate") -> tuple[Path, Path]:
        packet_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(packet_dir, ignore_errors=True))
        body_path = packet_dir / "body.md"
        commit_path = packet_dir / "commit.txt"
        body_path.write_text(body, encoding="utf-8")
        commit_path.write_text(commit_message + "\n\nTask: pr-149-publish-check-gate\n", encoding="utf-8")
        return body_path, commit_path

    def args(self, repo: Path, body_path: Path, commit_path: Path) -> argparse.Namespace:
        return argparse.Namespace(
            repo=str(repo),
            base="dev",
            repo_slug=None,
            task="pr-149-publish-check-gate",
            pr_body=str(body_path),
            commit_message=str(commit_path),
            policy=".speculoos/publish-policy.yaml",
            json=True,
        )

    def valid_body(self) -> str:
        return """## Summary

- adds `speculoos publish-check`
- enforces feature PRs target `dev` and release/promotion PRs target `main`

## Changed Files

- `feature.txt`

## Publication Boundary

Before this PR is opened, no GitHub issue/Project item, Vibe/Plancha write, release, credential change, model-route change, autonomous loop, or external action requiring approval has been performed.
"""

    def test_publish_check_passes_clean_packet(self) -> None:
        repo = self.make_repo()
        body_path, commit_path = self.write_packet(body=self.valid_body())

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["changed_files_match"], "passed")
        self.assertEqual(statuses["release_flow_canonical"], "passed")
        self.assertEqual(statuses["publication_boundary"], "passed")
        self.assertEqual(statuses["scrub_patterns"], "passed")

    def test_publish_check_accepts_exact_semantic_task_id(self) -> None:
        repo = self.make_repo()
        semantic_task = "ritournelle-reducer-v1"
        git(repo, "checkout", "dev")
        (repo / f".speculoos/tasks/{semantic_task}.yaml").write_text(
            "\n".join(
                [
                    f"id: {semantic_task}",
                    "title: Add Ritournelle reducer",
                    "branch: feature",
                    "base_branch: dev",
                    "scope:",
                    "  - add Ritournelle reducer",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        git(repo, "add", f".speculoos/tasks/{semantic_task}.yaml")
        git(repo, "commit", "-m", "add semantic task metadata")
        git(repo, "checkout", "feature")
        git(repo, "rebase", "dev")
        body_path, commit_path = self.write_packet(
            body=self.valid_body() + f"\nTask: `{semantic_task}`\nAdd Ritournelle reducer.\n"
        )
        commit_path.write_text(
            f"Add Ritournelle reducer\n\nTask: {semantic_task}\n",
            encoding="utf-8",
        )
        args = self.args(repo, body_path, commit_path)
        args.task = semantic_task

        report = collect_publish_check(args)

        self.assertEqual(report["status"], "ok", report["blockers"])
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["task_reference_consistency"], "passed")

    def test_publish_check_rejects_underscored_suffix_as_exact_task_id(self) -> None:
        repo = self.make_repo()
        semantic_task = "foo"
        git(repo, "checkout", "dev")
        (repo / f".speculoos/tasks/{semantic_task}.yaml").write_text(
            "\n".join(
                [
                    f"id: {semantic_task}",
                    "title: Add deterministic reducer",
                    "branch: feature",
                    "base_branch: dev",
                    "scope:",
                    "  - Add deterministic reducer",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        git(repo, "add", f".speculoos/tasks/{semantic_task}.yaml")
        git(repo, "commit", "-m", "add semantic task metadata")
        git(repo, "checkout", "feature")
        git(repo, "rebase", "dev")
        body_path, commit_path = self.write_packet(
            body=self.valid_body() + "\nAdd deterministic reducer for foo_other.\n"
        )
        commit_path.write_text(
            "Add deterministic reducer for foo_other.\n", encoding="utf-8"
        )
        args = self.args(repo, body_path, commit_path)
        args.task = semantic_task

        report = collect_publish_check(args)

        self.assertEqual(report["status"], "blocked")
        self.assertIn("must mention the task id", " ".join(report["blockers"]))

    def test_publish_check_blocks_conflicting_semantic_task_reference(self) -> None:
        repo = self.make_repo()
        semantic_task = "ritournelle-reducer-v1"
        git(repo, "checkout", "dev")
        (repo / f".speculoos/tasks/{semantic_task}.yaml").write_text(
            "\n".join(
                [
                    f"id: {semantic_task}",
                    "title: Add Ritournelle reducer",
                    "branch: feature",
                    "base_branch: dev",
                    "scope:",
                    "  - src/speculoos/ritournelle.py",
                ]
            ),
            encoding="utf-8",
        )
        (repo / ".speculoos/tasks/conflicting-task-v1.yaml").write_text(
            "\n".join(
                [
                    "id: conflicting-task-v1",
                    "title: Conflicting task",
                    "branch: feature",
                    "base_branch: dev",
                    "scope:",
                    "  - src/speculoos/other.py",
                ]
            ),
            encoding="utf-8",
        )
        git(
            repo,
            "add",
            f".speculoos/tasks/{semantic_task}.yaml",
            ".speculoos/tasks/conflicting-task-v1.yaml",
        )
        git(repo, "commit", "-m", "add semantic task metadata")
        git(repo, "checkout", "feature")
        git(repo, "rebase", "dev")
        body_path, commit_path = self.write_packet(
            body=self.valid_body() + f"\nTask: `{semantic_task}`\nAdd Ritournelle reducer.\n"
        )
        commit_path.write_text(
            "Add Ritournelle reducer for ritournelle-reducer-v1 and coordinate "
            "with conflicting-task-v1.\n",
            encoding="utf-8",
        )
        args = self.args(repo, body_path, commit_path)
        args.task = semantic_task

        report = collect_publish_check(args)

        self.assertEqual(report["status"], "blocked")
        self.assertIn("mentions a different task id", " ".join(report["blockers"]))

    def test_publish_check_blocks_unregistered_semantic_task_reference_in_metadata(self) -> None:
        repo = self.make_repo()
        semantic_task = "ritournelle-reducer-v1"
        git(repo, "checkout", "dev")
        (repo / f".speculoos/tasks/{semantic_task}.yaml").write_text(
            f"id: {semantic_task}\ntitle: Add Ritournelle reducer\nbranch: feature\nbase_branch: dev\n",
            encoding="utf-8",
        )
        git(repo, "add", f".speculoos/tasks/{semantic_task}.yaml")
        git(repo, "commit", "-m", "add semantic task metadata")
        git(repo, "checkout", "feature")
        git(repo, "rebase", "dev")
        body_path, commit_path = self.write_packet(
            body=self.valid_body()
            + f"\nTask: `{semantic_task}`\nThe metadata records task_id=conflicting-task-v1.\n"
        )
        args = self.args(repo, body_path, commit_path)
        args.task = semantic_task

        report = collect_publish_check(args)

        self.assertEqual(report["status"], "blocked")
        self.assertIn("mentions a different task id", " ".join(report["blockers"]))

    def test_publish_check_blocks_ambiguous_delivery_wording(self) -> None:
        repo = self.make_repo()
        body_path, commit_path = self.write_packet(body=self.valid_body() + "\nStop before merge.\n")

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("ambiguous stop-before-merge", " ".join(report["blockers"]))
        self.assertEqual(report["facts"]["delivery_effective_boundary"], "integration_closeout")

    def test_publish_check_uses_canonical_task_loader(self) -> None:
        repo = self.make_repo()
        outside = repo / "outside-task.yaml"
        outside.write_text("id: pr-149-publish-check-gate\n", encoding="utf-8")
        task_path = repo / ".speculoos/tasks/pr-149-publish-check-gate.yaml"
        task_path.unlink()
        task_path.symlink_to(outside)
        body_path, commit_path = self.write_packet(body=self.valid_body())

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("task metadata file must not be a symlink", " ".join(report["blockers"]))

    def test_publish_check_blocks_changed_file_drift(self) -> None:
        repo = self.make_repo()
        body_path, commit_path = self.write_packet(body=self.valid_body().replace("feature.txt", "other.txt"))

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("changed-files section does not match git diff", report["blockers"])

    def test_publish_check_ignores_historical_task_ids_in_changed_file_paths(self) -> None:
        repo = self.make_repo()
        historical_spec = repo / "specs/pr-148-carte-blanche-product-modes/tasks.md"
        historical_spec.parent.mkdir(parents=True)
        historical_spec.write_text("# Historical task list\n", encoding="utf-8")
        body = self.valid_body().replace(
            "- `feature.txt`",
            "- `feature.txt`\n- `specs/pr-148-carte-blanche-product-modes/tasks.md`",
        )
        body_path, commit_path = self.write_packet(body=body)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["changed_files_match"], "passed")
        self.assertEqual(statuses["task_reference_consistency"], "passed")

    def test_publish_check_blocks_scrub_hit(self) -> None:
        repo = self.make_repo()
        scrub_hit = "t" + "raycer"
        body_path, commit_path = self.write_packet(body=self.valid_body() + f"\n{scrub_hit}\n")

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("publish-check scrub pattern matched public artifacts", report["blockers"])

    def test_publish_check_blocks_planning_only_overclaim(self) -> None:
        repo = self.make_repo()
        overclaim = self.valid_body() + "\nPlanning/docs/metadata only, but this implements new commands.\n"
        body_path, commit_path = self.write_packet(body=overclaim)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("planning-only packet appears to overclaim implementation behavior", report["blockers"])

    def test_publish_check_blocks_missing_canonical_release_flow(self) -> None:
        repo = self.make_repo()
        body = self.valid_body().replace(
            "- enforces feature PRs target `dev` and release/promotion PRs target `main`\n",
            "",
        )
        body_path, commit_path = self.write_packet(body=body)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("release-flow wording must include the canonical policy phrases", report["blockers"])

    def test_publish_check_blocks_task_scope_drift(self) -> None:
        repo = self.make_repo()
        body_path, commit_path = self.write_packet(
            body=self.valid_body(),
            commit_message="feat: add artifact schemas",
        )

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("PR body and commit message must reflect the task title or scope", report["blockers"])

    def test_publish_check_blocks_missing_documentation_impact_section(self) -> None:
        repo = self.make_repo()
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")
        body = self.valid_body().replace(
            "- `feature.txt`\n",
            "- `feature.txt`\n- `src/speculoos/doc_gate.py`\n",
        )
        body_path, commit_path = self.write_packet(body=body)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("PR body must include a Documentation Impact section", " ".join(report["blockers"]))

    def test_publish_check_passes_when_docs_are_named(self) -> None:
        repo = self.make_repo()
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")
        doc_path = repo / "docs" / "doc-gate.md"
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        doc_path.write_text("# Documentation Gate\n", encoding="utf-8")
        body = self.valid_body().replace(
            "- `feature.txt`\n",
            "- `feature.txt`\n- `src/speculoos/doc_gate.py`\n- `docs/doc-gate.md`\n",
        ) + """

## Documentation Impact

- Updated `docs/doc-gate.md` to explain the new validation gate.
"""
        body_path, commit_path = self.write_packet(body=body)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["documentation_impact"], "passed")

    def test_publish_check_requires_explicit_no_doc_impact_wording(self) -> None:
        repo = self.make_repo()
        (repo / ".speculoos/tasks/pr-149-publish-check-gate.yaml").write_text(
            """id: pr-149-publish-check-gate
title: Add publish-check gate
branch: feature
base_branch: dev
scope:
  - add publish-check
documentation_impact:
  status: none
  rationale: Internal validation and packet wording only; no user-facing docs changed.
""",
            encoding="utf-8",
        )
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")
        body = self.valid_body().replace(
            "- `feature.txt`\n",
            "- `feature.txt`\n- `.speculoos/tasks/pr-149-publish-check-gate.yaml`\n- `src/speculoos/doc_gate.py`\n",
        ) + """

## Documentation Impact

- No user-facing documentation changes required: internal validation and packet wording only.
"""
        body_path, commit_path = self.write_packet(body=body)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "ok")
        statuses = {check["name"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["documentation_impact"], "passed")

    def test_publish_check_blocks_no_doc_impact_without_task_rationale(self) -> None:
        repo = self.make_repo()
        code_path = repo / "src" / "speculoos" / "doc_gate.py"
        code_path.parent.mkdir(parents=True, exist_ok=True)
        code_path.write_text("DOC_GATE = True\n", encoding="utf-8")
        body = self.valid_body().replace(
            "- `feature.txt`\n",
            "- `feature.txt`\n- `src/speculoos/doc_gate.py`\n",
        ) + """

## Documentation Impact

- No user-facing documentation changes required: internal validation and packet wording only.
"""
        body_path, commit_path = self.write_packet(body=body)

        report = collect_publish_check(self.args(repo, body_path, commit_path))

        self.assertEqual(report["status"], "blocked")
        self.assertIn("task metadata must declare documentation_impact.status: none", " ".join(report["blockers"]))


if __name__ == "__main__":
    unittest.main()
