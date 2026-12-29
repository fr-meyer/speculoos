from __future__ import annotations

import contextlib
import io
import unittest

from speculoos import __version__
from speculoos.cli import build_parser, main


class CliTests(unittest.TestCase):
    def test_version_metadata(self) -> None:
        self.assertEqual(__version__, "0.7.0")

    def test_help_includes_program_name(self) -> None:
        parser = build_parser()
        help_text = parser.format_help()
        self.assertIn("speculoos", help_text)
        self.assertIn("Spec-driven", help_text)

    def test_main_prints_help_by_default(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main([])
        self.assertEqual(exit_code, 0)
        self.assertIn("usage: speculoos", stdout.getvalue())

    def test_status_subcommand_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["status", "--repo", ".", "--json"])
        self.assertEqual(args.command, "status")
        self.assertEqual(args.repo, ".")
        self.assertTrue(args.json)

    def test_preflight_alias_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["ready", "--task", "pr-004-example"])
        self.assertEqual(args.command, "ready")
        self.assertEqual(args.task, "pr-004-example")

    def test_validate_subcommand_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["validate", "--validation", "python3 --version"])
        self.assertEqual(args.command, "validate")
        self.assertEqual(args.validations, ["python3 --version"])

    def test_artifact_validate_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "croquis",
                "--file",
                ".speculoos/croquis/pr-180.yaml",
                "--json",
            ]
        )
        self.assertEqual(args.command, "artifact")
        self.assertEqual(args.artifact_command, "validate")
        self.assertEqual(args.kind, "croquis")
        self.assertEqual(args.artifact_file, ".speculoos/croquis/pr-180.yaml")
        self.assertTrue(args.json)

        loupe = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "loupe",
                "--file",
                ".speculoos/loupes/pr-186.yaml",
                "--json",
            ]
        )
        self.assertEqual(loupe.command, "artifact")
        self.assertEqual(loupe.artifact_command, "validate")
        self.assertEqual(loupe.kind, "loupe")
        self.assertEqual(loupe.artifact_file, ".speculoos/loupes/pr-186.yaml")
        self.assertTrue(loupe.json)

        feuilleton = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "feuilleton",
                "--file",
                ".speculoos/feuilletons/pr-192.yaml",
                "--json",
            ]
        )
        self.assertEqual(feuilleton.command, "artifact")
        self.assertEqual(feuilleton.artifact_command, "validate")
        self.assertEqual(feuilleton.kind, "feuilleton")
        self.assertEqual(feuilleton.artifact_file, ".speculoos/feuilletons/pr-192.yaml")
        self.assertTrue(feuilleton.json)

        ritournelle = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "ritournelle",
                "--file",
                ".speculoos/ritournelle/project/journal.json",
                "--json",
            ]
        )
        self.assertEqual(ritournelle.kind, "ritournelle")
        self.assertEqual(
            ritournelle.artifact_file,
            ".speculoos/ritournelle/project/journal.json",
        )

        epingles = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "epingles",
                "--file",
                ".speculoos/epingles/pr-202.yaml",
                "--json",
            ]
        )
        self.assertEqual(epingles.command, "artifact")
        self.assertEqual(epingles.artifact_command, "validate")
        self.assertEqual(epingles.kind, "epingles")
        self.assertEqual(epingles.artifact_file, ".speculoos/epingles/pr-202.yaml")
        self.assertTrue(epingles.json)

        fil_ariane = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "fil_ariane",
                "--file",
                ".speculoos/fil-ariane/pr-202.yaml",
                "--json",
            ]
        )
        self.assertEqual(fil_ariane.command, "artifact")
        self.assertEqual(fil_ariane.artifact_command, "validate")
        self.assertEqual(fil_ariane.kind, "fil_ariane")
        self.assertEqual(fil_ariane.artifact_file, ".speculoos/fil-ariane/pr-202.yaml")
        self.assertTrue(fil_ariane.json)

        record_run = parser.parse_args(
            [
                "fil-ariane",
                "record-run",
                "--task",
                "pr-283-fil-ariane-cockpit-run-ingest",
                "--run-evidence",
                "tmp/private-run-evidence.json",
                "--private-ref",
                "openclaw-private://runs/speculoos/pr-283/run-one",
                "--expected-sha256",
                "a" * 64,
                "--entry-id",
                "cockpit-run-run-one",
                "--file",
                ".speculoos/fil-ariane/pr-283.yaml",
                "--confirm-record",
                "--json",
            ]
        )
        self.assertEqual(record_run.command, "fil-ariane")
        self.assertEqual(record_run.fil_ariane_command, "record-run")
        self.assertEqual(record_run.task, "pr-283-fil-ariane-cockpit-run-ingest")
        self.assertEqual(record_run.run_evidence, "tmp/private-run-evidence.json")
        self.assertEqual(record_run.private_ref, "openclaw-private://runs/speculoos/pr-283/run-one")
        self.assertEqual(record_run.expected_sha256, "a" * 64)
        self.assertEqual(record_run.entry_id, "cockpit-run-run-one")
        self.assertEqual(record_run.artifact_file, ".speculoos/fil-ariane/pr-283.yaml")
        self.assertTrue(record_run.confirm_record)
        self.assertTrue(record_run.json)

        moulinette = parser.parse_args(
            [
                "artifact",
                "validate",
                "--kind",
                "moulinette",
                "--file",
                ".speculoos/moulinettes/pr-212.yaml",
                "--json",
            ]
        )
        self.assertEqual(moulinette.command, "artifact")
        self.assertEqual(moulinette.artifact_command, "validate")
        self.assertEqual(moulinette.kind, "moulinette")
        self.assertEqual(moulinette.artifact_file, ".speculoos/moulinettes/pr-212.yaml")
        self.assertTrue(moulinette.json)

    def test_fresque_arguments_are_registered(self) -> None:
        parser = build_parser()
        draft = parser.parse_args(
            [
                "fresque",
                "draft",
                "--task",
                "pr-168-fresque-no-write-mvp",
                "--objective",
                "Draft broad-objective artifacts.",
                "--context",
                "docs/carte-blanche-roadmap.md",
                "--allowed-path",
                "src/",
                "--validation",
                "python -m unittest discover -s tests",
                "--json",
            ]
        )
        self.assertEqual(draft.command, "fresque")
        self.assertEqual(draft.fresque_command, "draft")
        self.assertEqual(draft.task, "pr-168-fresque-no-write-mvp")
        self.assertEqual(draft.allowed_paths, ["src/"])
        self.assertTrue(draft.json)

        status = parser.parse_args(
            [
                "fresque",
                "status",
                "--task",
                "pr-168-fresque-no-write-mvp",
                "--json",
            ]
        )
        self.assertEqual(status.command, "fresque")
        self.assertEqual(status.fresque_command, "status")
        self.assertEqual(status.task, "pr-168-fresque-no-write-mvp")
        self.assertTrue(status.json)

        critique = parser.parse_args(
            [
                "fresque",
                "critique",
                "--task",
                "pr-168-fresque-no-write-mvp",
                "--json",
            ]
        )
        self.assertEqual(critique.command, "fresque")
        self.assertEqual(critique.fresque_command, "critique")
        self.assertEqual(critique.task, "pr-168-fresque-no-write-mvp")
        self.assertTrue(critique.json)

        revise = parser.parse_args(
            [
                "fresque",
                "revise",
                "--task",
                "pr-168-fresque-no-write-mvp",
                "--answer",
                "scope=Keep it bounded.",
                "--decision",
                "Use no-write proposals first.",
                "--candidate-task",
                "Add split command later.",
                "--json",
            ]
        )
        self.assertEqual(revise.command, "fresque")
        self.assertEqual(revise.fresque_command, "revise")
        self.assertEqual(revise.answers, ["scope=Keep it bounded."])
        self.assertEqual(revise.decisions, ["Use no-write proposals first."])
        self.assertEqual(revise.candidate_tasks, ["Add split command later."])
        self.assertTrue(revise.json)

        ready = parser.parse_args(
            [
                "fresque",
                "ready",
                "--task",
                "pr-168-fresque-no-write-mvp",
                "--json",
            ]
        )
        self.assertEqual(ready.command, "fresque")
        self.assertEqual(ready.fresque_command, "ready")
        self.assertEqual(ready.task, "pr-168-fresque-no-write-mvp")
        self.assertTrue(ready.json)

        split = parser.parse_args(
            [
                "fresque",
                "split",
                "--task",
                "pr-168-fresque-no-write-mvp",
                "--max-tasks",
                "4",
                "--branch-prefix",
                "speculoos/fresque",
                "--json",
            ]
        )
        self.assertEqual(split.command, "fresque")
        self.assertEqual(split.fresque_command, "split")
        self.assertEqual(split.task, "pr-168-fresque-no-write-mvp")
        self.assertEqual(split.max_tasks, 4)
        self.assertEqual(split.branch_prefix, "speculoos/fresque")
        self.assertTrue(split.json)

    def test_croquis_arguments_are_registered(self) -> None:
        parser = build_parser()
        draft = parser.parse_args(
            [
                "croquis",
                "draft",
                "--task",
                "pr-180-croquis-no-write-mvp",
                "--objective",
                "Plan a bounded single-PR slice.",
                "--target-path",
                "src/speculoos/croquis.py",
                "--read-path",
                "docs/carte-blanche-roadmap.md",
                "--allowed-path",
                "tests/test_croquis.py",
                "--blocked-path",
                "tmp/private",
                "--acceptance",
                "Draft emits valid Croquis YAML.",
                "--step",
                "Wire CLI arguments.",
                "--validation",
                "python -m unittest tests.test_croquis -q",
                "--risk",
                "Later commands stay out of scope.",
                "--json",
            ]
        )
        self.assertEqual(draft.command, "croquis")
        self.assertEqual(draft.croquis_command, "draft")
        self.assertEqual(draft.task, "pr-180-croquis-no-write-mvp")
        self.assertEqual(draft.target_paths, ["src/speculoos/croquis.py"])
        self.assertEqual(draft.read_paths, ["docs/carte-blanche-roadmap.md"])
        self.assertEqual(draft.allowed_paths, ["tests/test_croquis.py"])
        self.assertEqual(draft.blocked_paths, ["tmp/private"])
        self.assertEqual(draft.implementation_steps, ["Wire CLI arguments."])
        self.assertTrue(draft.json)

        critique = parser.parse_args(
            [
                "croquis",
                "critique",
                "--task",
                "pr-180-croquis-no-write-mvp",
                "--json",
            ]
        )
        self.assertEqual(critique.command, "croquis")
        self.assertEqual(critique.croquis_command, "critique")
        self.assertEqual(critique.task, "pr-180-croquis-no-write-mvp")
        self.assertTrue(critique.json)

        revise = parser.parse_args(
            [
                "croquis",
                "revise",
                "--task",
                "pr-180-croquis-no-write-mvp",
                "--target-path",
                "src/speculoos/croquis.py",
                "--allowed-path",
                "tests/test_croquis.py",
                "--acceptance",
                "Ready reports PRêt-à-Coder state.",
                "--step",
                "Port Fresque readiness.",
                "--validation",
                "python -m unittest tests.test_croquis -q",
                "--risk",
                "Keep revise no-write.",
                "--json",
            ]
        )
        self.assertEqual(revise.command, "croquis")
        self.assertEqual(revise.croquis_command, "revise")
        self.assertEqual(revise.target_paths, ["src/speculoos/croquis.py"])
        self.assertEqual(revise.allowed_paths, ["tests/test_croquis.py"])
        self.assertEqual(revise.implementation_steps, ["Port Fresque readiness."])
        self.assertTrue(revise.json)

        ready = parser.parse_args(
            [
                "croquis",
                "ready",
                "--task",
                "pr-180-croquis-no-write-mvp",
                "--json",
            ]
        )
        self.assertEqual(ready.command, "croquis")
        self.assertEqual(ready.croquis_command, "ready")
        self.assertEqual(ready.task, "pr-180-croquis-no-write-mvp")
        self.assertTrue(ready.json)

        status = parser.parse_args(
            [
                "croquis",
                "status",
                "--task",
                "pr-180-croquis-no-write-mvp",
                "--json",
            ]
        )
        self.assertEqual(status.command, "croquis")
        self.assertEqual(status.croquis_command, "status")
        self.assertEqual(status.task, "pr-180-croquis-no-write-mvp")
        self.assertTrue(status.json)

    def test_loupe_arguments_are_registered(self) -> None:
        parser = build_parser()
        draft = parser.parse_args(
            [
                "loupe",
                "draft",
                "--task",
                "pr-186-loupe-no-write-draft",
                "--objective",
                "Review one PR and classify findings.",
                "--target-kind",
                "pull_request",
                "--target-ref",
                "185",
                "--base-ref",
                "dev",
                "--head-ref",
                "speculoos/pr-185-pr-184-closeout-metadata",
                "--path",
                "src/speculoos/loupe.py",
                "--category",
                "bug",
                "--severity",
                "blocker",
                "--evidence-ref",
                "https://github.com/fr-meyer/speculoos/pull/185",
                "--validation",
                "python -m unittest tests.test_loupe -q",
                "--json",
            ]
        )
        self.assertEqual(draft.command, "loupe")
        self.assertEqual(draft.loupe_command, "draft")
        self.assertEqual(draft.task, "pr-186-loupe-no-write-draft")
        self.assertEqual(draft.target_kind, "pull_request")
        self.assertEqual(draft.target_ref, "185")
        self.assertEqual(draft.paths, ["src/speculoos/loupe.py"])
        self.assertEqual(draft.categories, ["bug"])
        self.assertEqual(draft.severities, ["blocker"])
        self.assertEqual(draft.evidence_refs, ["https://github.com/fr-meyer/speculoos/pull/185"])
        self.assertEqual(draft.validations, ["python -m unittest tests.test_loupe -q"])
        self.assertTrue(draft.json)

        run = parser.parse_args(
            [
                "loupe",
                "run",
                "--task",
                "pr-186-loupe-no-write-draft",
                "--finding",
                "id=missing-guard;category=bug;severity=high;summary=Missing guard",
                "--json",
            ]
        )
        self.assertEqual(run.command, "loupe")
        self.assertEqual(run.loupe_command, "run")
        self.assertEqual(run.task, "pr-186-loupe-no-write-draft")
        self.assertEqual(run.findings, ["id=missing-guard;category=bug;severity=high;summary=Missing guard"])
        self.assertTrue(run.json)

        handoff = parser.parse_args(
            [
                "loupe",
                "handoff",
                "--task",
                "pr-186-loupe-no-write-draft",
                "--select-finding",
                "missing-guard",
                "--target-lane",
                "reprise",
                "--note",
                "Fix only after Reprise is explicit.",
                "--json",
            ]
        )
        self.assertEqual(handoff.command, "loupe")
        self.assertEqual(handoff.loupe_command, "handoff")
        self.assertEqual(handoff.task, "pr-186-loupe-no-write-draft")
        self.assertEqual(handoff.selected_findings, ["missing-guard"])
        self.assertEqual(handoff.target_lane, "reprise")
        self.assertEqual(handoff.notes, ["Fix only after Reprise is explicit."])
        self.assertTrue(handoff.json)

    def test_epingles_and_fil_ariane_arguments_are_registered(self) -> None:
        parser = build_parser()
        epingles = parser.parse_args(
            [
                "epingles",
                "status",
                "--task",
                "pr-202-epingles-fil-ariane-status",
                "--file",
                ".speculoos/epingles/pr-202.yaml",
                "--json",
            ]
        )
        self.assertEqual(epingles.command, "epingles")
        self.assertEqual(epingles.epingles_command, "status")
        self.assertEqual(epingles.task, "pr-202-epingles-fil-ariane-status")
        self.assertEqual(epingles.artifact_file, ".speculoos/epingles/pr-202.yaml")
        self.assertTrue(epingles.json)

        fil_ariane = parser.parse_args(
            [
                "fil-ariane",
                "status",
                "--task",
                "pr-202-epingles-fil-ariane-status",
                "--file",
                ".speculoos/fil-ariane/pr-202.yaml",
                "--json",
            ]
        )
        self.assertEqual(fil_ariane.command, "fil-ariane")
        self.assertEqual(fil_ariane.fil_ariane_command, "status")
        self.assertEqual(fil_ariane.task, "pr-202-epingles-fil-ariane-status")
        self.assertEqual(fil_ariane.artifact_file, ".speculoos/fil-ariane/pr-202.yaml")
        self.assertTrue(fil_ariane.json)

    def test_reprise_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "reprise",
                "plan",
                "--task",
                "pr-204-reprise-plan-no-write",
                "--file",
                ".speculoos/epingles/pr-202.yaml",
                "--select-finding",
                "missing-guard",
                "--target-branch",
                "speculoos/reprise/missing-guard",
                "--target-head-sha",
                "b" * 40,
                "--allowed-path",
                "src/speculoos/loupe.py",
                "--validation",
                ".venv/bin/python -m unittest tests.test_reprise -q",
                "--stop-condition",
                "stop after one bounded fix pass",
                "--boussole-profile",
                "balanced",
                "--compagnon",
                "codex-handoff",
                "--json",
            ]
        )
        self.assertEqual(args.command, "reprise")
        self.assertEqual(args.reprise_command, "plan")
        self.assertEqual(args.task, "pr-204-reprise-plan-no-write")
        self.assertEqual(args.artifact_file, ".speculoos/epingles/pr-202.yaml")
        self.assertEqual(args.selected_findings, ["missing-guard"])
        self.assertEqual(args.target_branch, "speculoos/reprise/missing-guard")
        self.assertEqual(args.target_head_sha, "b" * 40)
        self.assertEqual(args.allowed_paths, ["src/speculoos/loupe.py"])
        self.assertEqual(args.validations, [".venv/bin/python -m unittest tests.test_reprise -q"])
        self.assertEqual(args.stop_conditions, ["stop after one bounded fix pass"])
        self.assertEqual(args.boussole_profile, "balanced")
        self.assertEqual(args.compagnon, "codex-handoff")
        self.assertTrue(args.json)

    def test_reprise_apply_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "reprise",
                "apply",
                "--task",
                "pr-210-reprise-apply-guard",
                "--file",
                ".speculoos/epingles/pr-202.yaml",
                "--select-finding",
                "missing-guard",
                "--target-branch",
                "speculoos/reprise/missing-guard",
                "--target-head-sha",
                "e" * 40,
                "--allowed-path",
                "src/speculoos/loupe.py",
                "--validation",
                ".venv/bin/python -m unittest tests.test_reprise -q",
                "--stop-condition",
                "stop after one bounded fix pass",
                "--evidence-ref",
                "tmp/speculoos/reprise/pr-204/plan.json",
                "--approval",
                "approve no-write Reprise apply guard for missing-guard",
                "--boussole-profile",
                "balanced",
                "--compagnon",
                "codex-handoff",
                "--json",
            ]
        )
        self.assertEqual(args.command, "reprise")
        self.assertEqual(args.reprise_command, "apply")
        self.assertEqual(args.task, "pr-210-reprise-apply-guard")
        self.assertEqual(args.artifact_file, ".speculoos/epingles/pr-202.yaml")
        self.assertEqual(args.selected_findings, ["missing-guard"])
        self.assertEqual(args.target_branch, "speculoos/reprise/missing-guard")
        self.assertEqual(args.target_head_sha, "e" * 40)
        self.assertEqual(args.allowed_paths, ["src/speculoos/loupe.py"])
        self.assertEqual(args.validations, [".venv/bin/python -m unittest tests.test_reprise -q"])
        self.assertEqual(args.stop_conditions, ["stop after one bounded fix pass"])
        self.assertEqual(args.evidence_refs, ["tmp/speculoos/reprise/pr-204/plan.json"])
        self.assertEqual(args.approval, "approve no-write Reprise apply guard for missing-guard")
        self.assertEqual(args.boussole_profile, "balanced")
        self.assertEqual(args.compagnon, "codex-handoff")
        self.assertTrue(args.json)

    def test_reprise_verify_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "reprise",
                "verify",
                "--task",
                "pr-206-reprise-verify-no-write",
                "--file",
                ".speculoos/epingles/pr-202.yaml",
                "--select-finding",
                "missing-guard",
                "--target-branch",
                "speculoos/reprise/missing-guard",
                "--target-head-sha",
                "c" * 40,
                "--validation",
                ".venv/bin/python -m unittest tests.test_reprise -q",
                "--evidence-ref",
                "tmp/speculoos/reprise/pr-206/validation.json",
                "--outcome",
                "resolved",
                "--run-evidence",
                "/private/speculoos/run.json",
                "--expected-sha256",
                "a" * 64,
                "--private-ref",
                "openclaw-private://runs/speculoos/pr-206/run-one",
                "--compagnon",
                "local-command",
                "--compagnonnage-config",
                ".speculoos/compagnonnage.yaml",
                "--fil-ariane-file",
                ".speculoos/fil-ariane/pr-206.yaml",
                "--fil-ariane-entry-id",
                "reprise-verify-run-one",
                "--confirm-fil-ariane",
                "--json",
            ]
        )
        self.assertEqual(args.command, "reprise")
        self.assertEqual(args.reprise_command, "verify")
        self.assertEqual(args.task, "pr-206-reprise-verify-no-write")
        self.assertEqual(args.artifact_file, ".speculoos/epingles/pr-202.yaml")
        self.assertEqual(args.selected_findings, ["missing-guard"])
        self.assertEqual(args.target_branch, "speculoos/reprise/missing-guard")
        self.assertEqual(args.target_head_sha, "c" * 40)
        self.assertEqual(args.validations, [".venv/bin/python -m unittest tests.test_reprise -q"])
        self.assertEqual(args.evidence_refs, ["tmp/speculoos/reprise/pr-206/validation.json"])
        self.assertEqual(args.outcome, "resolved")
        self.assertEqual(args.run_evidence, "/private/speculoos/run.json")
        self.assertEqual(args.expected_sha256, "a" * 64)
        self.assertEqual(args.private_ref, "openclaw-private://runs/speculoos/pr-206/run-one")
        self.assertEqual(args.compagnon, "local-command")
        self.assertEqual(args.compagnonnage_config_file, ".speculoos/compagnonnage.yaml")
        self.assertEqual(args.fil_ariane_file, ".speculoos/fil-ariane/pr-206.yaml")
        self.assertEqual(args.fil_ariane_entry_id, "reprise-verify-run-one")
        self.assertTrue(args.confirm_fil_ariane)
        self.assertTrue(args.json)

    def test_reprise_request_review_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "reprise",
                "request-review",
                "--task",
                "pr-208-reprise-request-review-plan",
                "--file",
                ".speculoos/epingles/pr-202.yaml",
                "--select-finding",
                "missing-guard",
                "--pr",
                "206",
                "--target-branch",
                "speculoos/pr-206-reprise-verify-no-write",
                "--target-head-sha",
                "d" * 40,
                "--validation",
                ".venv/bin/python -m unittest tests.test_reprise -q",
                "--evidence-ref",
                "tmp/speculoos/reprise/pr-206/validation.json",
                "--reviewer",
                "mergeguez",
                "--json",
            ]
        )
        self.assertEqual(args.command, "reprise")
        self.assertEqual(args.reprise_command, "request-review")
        self.assertEqual(args.task, "pr-208-reprise-request-review-plan")
        self.assertEqual(args.artifact_file, ".speculoos/epingles/pr-202.yaml")
        self.assertEqual(args.selected_findings, ["missing-guard"])
        self.assertEqual(args.pr, "206")
        self.assertEqual(args.target_branch, "speculoos/pr-206-reprise-verify-no-write")
        self.assertEqual(args.target_head_sha, "d" * 40)
        self.assertEqual(args.validations, [".venv/bin/python -m unittest tests.test_reprise -q"])
        self.assertEqual(args.evidence_refs, ["tmp/speculoos/reprise/pr-206/validation.json"])
        self.assertEqual(args.reviewer, "mergeguez")
        self.assertTrue(args.json)

    def test_moulinette_plan_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "moulinette",
                "plan",
                "--task",
                "pr-212-moulinette-plan-no-write",
                "--objective",
                "Plan one bounded loop.",
                "--source-artifact",
                "croquis:.speculoos/croquis/pr-212.yaml",
                "--fix-target",
                "missing-guard",
                "--target-branch",
                "speculoos/pr-212-moulinette-plan-no-write",
                "--target-head-sha",
                "f" * 40,
                "--allowed-path",
                "src/speculoos/moulinette.py",
                "--validation",
                ".venv/bin/python -m unittest tests.test_moulinette -q",
                "--stop-condition",
                "stop after one no-write planning pass",
                "--shell-policy",
                "argv_only_no_shell",
                "--max-iterations",
                "1",
                "--max-parallelism",
                "1",
                "--embranchements-strategy",
                "new-branch",
                "--boussole-profile",
                "balanced",
                "--compagnon",
                "codex-handoff",
                "--json",
            ]
        )
        self.assertEqual(args.command, "moulinette")
        self.assertEqual(args.moulinette_command, "plan")
        self.assertEqual(args.task, "pr-212-moulinette-plan-no-write")
        self.assertEqual(args.source_artifacts, ["croquis:.speculoos/croquis/pr-212.yaml"])
        self.assertEqual(args.fix_targets, ["missing-guard"])
        self.assertEqual(args.target_branch, "speculoos/pr-212-moulinette-plan-no-write")
        self.assertEqual(args.target_head_sha, "f" * 40)
        self.assertEqual(args.allowed_paths, ["src/speculoos/moulinette.py"])
        self.assertEqual(args.validations, [".venv/bin/python -m unittest tests.test_moulinette -q"])
        self.assertEqual(args.stop_conditions, ["stop after one no-write planning pass"])
        self.assertEqual(args.shell_policy, "argv_only_no_shell")
        self.assertEqual(args.max_iterations, "1")
        self.assertEqual(args.max_parallelism, "1")
        self.assertEqual(args.embranchements_strategy, "new-branch")
        self.assertEqual(args.boussole_profile, "balanced")
        self.assertEqual(args.compagnon, "codex-handoff")

        run = parser.parse_args(
            [
                "moulinette",
                "run",
                "--file",
                ".speculoos/moulinettes/pr-223.yaml",
                "--run-id",
                "pr-223-run",
                "--max-validation-seconds",
                "30",
                "--allow-dirty",
                "--boussole-evidence",
                ".speculoos/evidence/boussole/pr-287-advisory.json",
                "--boussole-evidence-sha256",
                "a" * 64,
                "--boussole-advisory-selection",
                "balanced-validation",
                "--boussole-advisory-context-digest",
                "c" * 64,
                "--boussole-advisory-request-digest",
                "b" * 64,
                "--json",
            ]
        )
        self.assertEqual(run.command, "moulinette")
        self.assertEqual(run.moulinette_command, "run")
        self.assertEqual(run.artifact_file, ".speculoos/moulinettes/pr-223.yaml")
        self.assertEqual(run.run_id, "pr-223-run")
        self.assertEqual(run.max_validation_seconds, "30")
        self.assertTrue(run.allow_dirty)
        self.assertEqual(run.boussole_evidence_file, ".speculoos/evidence/boussole/pr-287-advisory.json")
        self.assertEqual(run.boussole_evidence_sha256, "a" * 64)
        self.assertEqual(run.boussole_advisory_selection, "balanced-validation")
        self.assertEqual(run.boussole_advisory_context_digest, "c" * 64)
        self.assertEqual(run.boussole_advisory_request_digest, "b" * 64)

        status = parser.parse_args(["moulinette", "status", "--run-id", "pr-223-run", "--json"])
        self.assertEqual(status.moulinette_command, "status")
        self.assertEqual(status.run_id, "pr-223-run")

        pause = parser.parse_args(
            ["moulinette", "pause", "--run-id", "pr-223-run", "--reason", "operator review", "--json"]
        )
        self.assertEqual(pause.moulinette_command, "pause")
        self.assertEqual(pause.reason, "operator review")

        resume = parser.parse_args(["moulinette", "resume", "--run-id", "pr-223-run", "--json"])
        self.assertEqual(resume.moulinette_command, "resume")
        self.assertEqual(resume.run_id, "pr-223-run")
        self.assertTrue(args.json)

    def test_feuilleton_arguments_are_registered(self) -> None:
        parser = build_parser()
        draft = parser.parse_args(
            [
                "feuilleton",
                "draft",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--objective",
                "Plan ordered multi-PR episodes.",
                "--episode",
                "id=validators;task_id=pr-192-validators;base_branch=dev;objective=Add validators;path=src/speculoos/artifacts.py;validation=python -m unittest tests.test_artifacts -q",
                "--carry-forward",
                "Keep advancement out of scope.",
                "--adaptation",
                "Initial no-write draft only.",
                "--json",
            ]
        )
        self.assertEqual(draft.command, "feuilleton")
        self.assertEqual(draft.feuilleton_command, "draft")
        self.assertEqual(draft.task, "pr-192-feuilleton-no-write-draft")
        self.assertEqual(
            draft.episodes[0],
            "id=validators;task_id=pr-192-validators;base_branch=dev;objective=Add validators;path=src/speculoos/artifacts.py;validation=python -m unittest tests.test_artifacts -q",
        )
        self.assertEqual(draft.carry_forward, ["Keep advancement out of scope."])
        self.assertEqual(draft.adaptation_history, ["Initial no-write draft only."])
        self.assertTrue(draft.json)

        status = parser.parse_args(
            [
                "feuilleton",
                "status",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--json",
            ]
        )
        self.assertEqual(status.command, "feuilleton")
        self.assertEqual(status.feuilleton_command, "status")
        self.assertEqual(status.task, "pr-192-feuilleton-no-write-draft")
        self.assertTrue(status.json)

        critique = parser.parse_args(
            [
                "feuilleton",
                "critique",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--json",
            ]
        )
        self.assertEqual(critique.command, "feuilleton")
        self.assertEqual(critique.feuilleton_command, "critique")
        self.assertEqual(critique.task, "pr-192-feuilleton-no-write-draft")
        self.assertTrue(critique.json)

        revise = parser.parse_args(
            [
                "feuilleton",
                "revise",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--episode",
                "id=ready-loop;objective=Add ready loop;path=src/speculoos/feuilleton.py",
                "--carry-forward",
                "Do not advance episodes yet.",
                "--adaptation",
                "Added readiness loop.",
                "--json",
            ]
        )
        self.assertEqual(revise.command, "feuilleton")
        self.assertEqual(revise.feuilleton_command, "revise")
        self.assertEqual(revise.episodes[0], "id=ready-loop;objective=Add ready loop;path=src/speculoos/feuilleton.py")
        self.assertEqual(revise.carry_forward, ["Do not advance episodes yet."])
        self.assertEqual(revise.adaptation_history, ["Added readiness loop."])

        ready = parser.parse_args(
            [
                "feuilleton",
                "ready",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--json",
            ]
        )
        self.assertEqual(ready.command, "feuilleton")
        self.assertEqual(ready.feuilleton_command, "ready")
        self.assertEqual(ready.task, "pr-192-feuilleton-no-write-draft")
        self.assertTrue(ready.json)

        next_episode = parser.parse_args(
            [
                "feuilleton",
                "next",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--json",
            ]
        )
        self.assertEqual(next_episode.feuilleton_command, "next")
        self.assertEqual(next_episode.task, "pr-192-feuilleton-no-write-draft")
        self.assertTrue(next_episode.json)

        claim = parser.parse_args(
            [
                "feuilleton",
                "advance",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--claim-episode",
                "validators",
                "--apply",
                "--json",
            ]
        )
        self.assertEqual(claim.claim_episode, "validators")
        self.assertIsNone(claim.complete_episode)
        self.assertTrue(claim.apply)

        advance = parser.parse_args(
            [
                "feuilleton",
                "advance",
                "--task",
                "pr-192-feuilleton-no-write-draft",
                "--complete-episode",
                "validators",
                "--evidence-ref",
                "https://github.com/fr-meyer/speculoos/pull/198",
                "--carry-forward",
                "Validators landed.",
                "--adaptation",
                "Advance apply proposed.",
                "--apply",
                "--json",
            ]
        )
        self.assertEqual(advance.command, "feuilleton")
        self.assertEqual(advance.feuilleton_command, "advance")
        self.assertEqual(advance.task, "pr-192-feuilleton-no-write-draft")
        self.assertEqual(advance.complete_episode, "validators")
        self.assertEqual(advance.evidence_refs, ["https://github.com/fr-meyer/speculoos/pull/198"])
        self.assertEqual(advance.carry_forward, ["Validators landed."])
        self.assertEqual(advance.adaptation_history, ["Advance apply proposed."])
        self.assertTrue(advance.apply)
        self.assertTrue(advance.json)

    def test_ritournelle_project_init_is_dry_run_by_default_and_confirmable(self) -> None:
        parser = build_parser()

        dry_run = parser.parse_args(
            [
                "ritournelle",
                "project-init",
                "--fresque-file",
                ".speculoos/fresques/project.yaml",
                "--feuilleton-file",
                ".speculoos/feuilletons/project.yaml",
                "--expected-head",
                "a" * 40,
                "--expected-fresque-blob",
                "b" * 40,
                "--expected-feuilleton-blob",
                "c" * 40,
                "--json",
            ]
        )
        self.assertEqual(dry_run.command, "ritournelle")
        self.assertEqual(dry_run.ritournelle_command, "project-init")
        self.assertFalse(dry_run.apply)
        self.assertIsNone(dry_run.confirmation)

        apply = parser.parse_args(
            [
                "ritournelle",
                "project-init",
                "--fresque",
                ".speculoos/fresques/project.yaml",
                "--feuilleton",
                ".speculoos/feuilletons/project.yaml",
                "--apply",
                "--confirm-plan",
                "d" * 64,
            ]
        )
        self.assertTrue(apply.apply)
        self.assertEqual(apply.confirmation, "d" * 64)

    def test_ritournelle_step_arguments_are_registered(self) -> None:
        parser = build_parser()
        step = parser.parse_args(
            [
                "ritournelle",
                "step",
                "--project-id",
                "speculoos-autonomous-project-loop",
                "--lease-owner",
                "openclaw",
                "--apply",
                "--confirm",
                "e" * 64,
                "--json",
            ]
        )
        self.assertEqual(step.command, "ritournelle")
        self.assertEqual(step.ritournelle_command, "step")
        self.assertEqual(step.project_id, "speculoos-autonomous-project-loop")
        self.assertEqual(step.lease_owner, "openclaw")
        self.assertTrue(step.apply)
        self.assertEqual(step.confirmation, "e" * 64)
        self.assertTrue(step.json)

    def test_boussole_arguments_are_registered(self) -> None:
        parser = build_parser()
        listed = parser.parse_args(["boussole", "list", "--include-steps", "--json"])
        self.assertEqual(listed.command, "boussole")
        self.assertEqual(listed.boussole_command, "list")
        self.assertTrue(listed.include_steps)
        self.assertTrue(listed.json)

        shown = parser.parse_args(["boussole", "show", "--profile", "balanced", "--json"])
        self.assertEqual(shown.command, "boussole")
        self.assertEqual(shown.boussole_command, "show")
        self.assertEqual(shown.profile, "balanced")
        self.assertTrue(shown.json)

        resolved = parser.parse_args(
            [
                "boussole",
                "resolve",
                "--profile",
                "advisory",
                "--step",
                "review",
                "--task",
                "pr-174-boussole-profile-commands",
                "--context",
                "safe context",
                "--advisory",
                "--json",
            ]
        )
        self.assertEqual(resolved.command, "boussole")
        self.assertEqual(resolved.boussole_command, "resolve")
        self.assertEqual(resolved.profile, "advisory")
        self.assertEqual(resolved.step, "review")
        self.assertTrue(resolved.advisory)
        self.assertTrue(resolved.json)

        checked = parser.parse_args(
            [
                "boussole",
                "evidence-check",
                "--profile",
                "balanced",
                "--step",
                "planning",
                "--task",
                "pr-234-boussole-strict-contracts",
                "--evidence",
                ".speculoos/boussole-evidence.json",
                "--expected-evidence-sha256",
                "a" * 64,
                "--advisory-selection",
                "balanced-default",
                "--advisory-context-digest",
                "c" * 64,
                "--advisory-request-digest",
                "b" * 64,
                "--json",
            ]
        )
        self.assertEqual(checked.command, "boussole")
        self.assertEqual(checked.boussole_command, "evidence-check")
        self.assertEqual(checked.profile, "balanced")
        self.assertEqual(checked.step, "planning")
        self.assertEqual(checked.task, "pr-234-boussole-strict-contracts")
        self.assertEqual(checked.evidence_file, ".speculoos/boussole-evidence.json")
        self.assertEqual(checked.expected_evidence_sha256, "a" * 64)
        self.assertEqual(checked.advisory_selection, "balanced-default")
        self.assertEqual(checked.advisory_context_digest, "c" * 64)
        self.assertEqual(checked.advisory_request_digest, "b" * 64)
        self.assertTrue(checked.json)

    def test_compagnonnage_arguments_are_registered(self) -> None:
        parser = build_parser()
        listed = parser.parse_args(["compagnonnage", "list", "--include-modes", "--json"])
        self.assertEqual(listed.command, "compagnonnage")
        self.assertEqual(listed.compagnonnage_command, "list")
        self.assertTrue(listed.include_modes)
        self.assertTrue(listed.json)

        shown = parser.parse_args(["compagnonnage", "show", "--compagnon", "local-command", "--json"])
        self.assertEqual(shown.command, "compagnonnage")
        self.assertEqual(shown.compagnonnage_command, "show")
        self.assertEqual(shown.compagnon, "local-command")
        self.assertTrue(shown.json)

        resolved = parser.parse_args(
            [
                "compagnonnage",
                "resolve",
                "--compagnon",
                "codex-handoff",
                "--mode",
                "implementation_handoff",
                "--task",
                "pr-200-compagnonnage-profile-commands",
                "--boussole-profile",
                "balanced",
                "--context",
                "safe context",
                "--json",
            ]
        )
        self.assertEqual(resolved.command, "compagnonnage")
        self.assertEqual(resolved.compagnonnage_command, "resolve")
        self.assertEqual(resolved.compagnon, "codex-handoff")
        self.assertEqual(resolved.mode, "implementation_handoff")
        self.assertEqual(resolved.boussole_profile, "balanced")
        self.assertTrue(resolved.json)

        detected = parser.parse_args(
            [
                "compagnonnage",
                "detect",
                "--compagnon",
                "cursor-composer",
                "--mode",
                "review_fix",
                "--dry-run",
                "--json",
            ]
        )
        self.assertEqual(detected.command, "compagnonnage")
        self.assertEqual(detected.compagnonnage_command, "detect")
        self.assertEqual(detected.compagnon, "cursor-composer")
        self.assertEqual(detected.mode, "review_fix")
        self.assertTrue(detected.dry_run)
        self.assertTrue(detected.json)

        verified = parser.parse_args(
            [
                "compagnonnage",
                "verify-run",
                "--compagnon",
                "local-command",
                "--mode",
                "validation",
                "--task",
                "pr-284-compagnonnage-cockpit-run-verification",
                "--run-evidence",
                "/private/evidence/run.json",
                "--expected-sha256",
                "a" * 64,
                "--json",
            ]
        )
        self.assertEqual(verified.command, "compagnonnage")
        self.assertEqual(verified.compagnonnage_command, "verify-run")
        self.assertEqual(verified.compagnon, "local-command")
        self.assertEqual(verified.mode, "validation")
        self.assertEqual(verified.task, "pr-284-compagnonnage-cockpit-run-verification")
        self.assertEqual(verified.run_evidence, "/private/evidence/run.json")
        self.assertEqual(verified.expected_sha256, "a" * 64)
        self.assertTrue(verified.json)

    def test_runtime_gate_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "runtime-gate",
                "check",
                "--task",
                "pr-236-runtime-gate-wiring",
                "--step",
                "verification",
                "--mode",
                "validation",
                "--boussole-profile",
                "balanced",
                "--compagnon",
                "local-command",
                "--boussole-evidence",
                ".speculoos/evidence/boussole/pr-236-verification.json",
                "--boussole-evidence-sha256",
                "a" * 64,
                "--boussole-advisory-selection",
                "balanced-validation",
                "--boussole-advisory-context-digest",
                "c" * 64,
                "--boussole-advisory-request-digest",
                "b" * 64,
                "--require-executor-available",
                "--json",
            ]
        )
        self.assertEqual(args.command, "runtime-gate")
        self.assertEqual(args.runtime_gate_command, "check")
        self.assertEqual(args.task, "pr-236-runtime-gate-wiring")
        self.assertEqual(args.step, "verification")
        self.assertEqual(args.mode, "validation")
        self.assertEqual(args.boussole_profile, "balanced")
        self.assertEqual(args.compagnon, "local-command")
        self.assertEqual(args.boussole_evidence_file, ".speculoos/evidence/boussole/pr-236-verification.json")
        self.assertEqual(args.boussole_evidence_sha256, "a" * 64)
        self.assertEqual(args.boussole_advisory_selection, "balanced-validation")
        self.assertEqual(args.boussole_advisory_context_digest, "c" * 64)
        self.assertEqual(args.boussole_advisory_request_digest, "b" * 64)
        self.assertTrue(args.require_executor_available)
        self.assertTrue(args.json)

    def test_embranchements_arguments_are_registered(self) -> None:
        parser = build_parser()
        plan = parser.parse_args(
            [
                "embranchements",
                "plan",
                "--repo",
                ".",
                "--task",
                "pr-176-embranchements-plan",
                "--strategy",
                "new-worktree",
                "--branch",
                "speculoos/pr-176-embranchements-plan",
                "--pr-kind",
                "feature",
                "--worktree-path",
                "../worktrees/pr-176-embranchements-plan",
                "--json",
            ]
        )
        self.assertEqual(plan.command, "embranchements")
        self.assertEqual(plan.embranchements_command, "plan")
        self.assertEqual(plan.task, "pr-176-embranchements-plan")
        self.assertEqual(plan.strategy, "new-worktree")
        self.assertEqual(plan.branch, "speculoos/pr-176-embranchements-plan")
        self.assertEqual(plan.pr_kind, "feature")
        self.assertEqual(plan.worktree_path, "../worktrees/pr-176-embranchements-plan")
        self.assertTrue(plan.json)

    def test_platform_planner_arguments_are_registered(self) -> None:
        parser = build_parser()
        tourniquet = parser.parse_args(
            [
                "tourniquet",
                "plan",
                "--task",
                "pr-224-platform-product-planners",
                "--repo-alias",
                "speculoos",
                "--installation-id",
                "inst-42",
                "--repository-id",
                "repo-99",
                "--trigger-id",
                "comment-123",
                "--pr",
                "224",
                "--head-sha",
                "a" * 40,
                "--public-repo",
                "--maintainer-opt-in",
                "--json",
            ]
        )
        self.assertEqual(tourniquet.command, "tourniquet")
        self.assertEqual(tourniquet.tourniquet_command, "plan")
        self.assertEqual(tourniquet.repo_alias, "speculoos")
        self.assertEqual(tourniquet.head_sha, "a" * 40)
        self.assertTrue(tourniquet.public_repo)
        self.assertTrue(tourniquet.maintainer_opt_in)
        self.assertTrue(tourniquet.json)

        receiver = parser.parse_args(
            [
                "tourniquet",
                "receiver",
                "--payload-file",
                "payload.json",
                "--signature",
                "sha256=abc",
                "--delivery",
                "delivery-1",
                "--event",
                "issue_comment",
                "--json",
            ]
        )
        self.assertEqual(receiver.command, "tourniquet")
        self.assertEqual(receiver.tourniquet_command, "receiver")
        self.assertEqual(receiver.payload_file, "payload.json")
        self.assertEqual(receiver.signature, "sha256=abc")
        self.assertEqual(receiver.delivery, "delivery-1")
        self.assertTrue(receiver.json)

        worker = parser.parse_args(["tourniquet", "worker", "--once", "--json"])
        self.assertEqual(worker.command, "tourniquet")
        self.assertEqual(worker.tourniquet_command, "worker")
        self.assertEqual(worker.mode, "dry-run")
        self.assertTrue(worker.once)
        self.assertTrue(worker.json)

        le_commis = parser.parse_args(
            [
                "le-commis",
                "plan",
                "--github-repo",
                "fr-meyer/speculoos",
                "--dogfood-repo",
                "fr-meyer/speculoos",
                "--permission",
                "contents:write",
                "--json",
            ]
        )
        self.assertEqual(le_commis.command, "le-commis")
        self.assertEqual(le_commis.le_commis_command, "plan")
        self.assertEqual(le_commis.github_repo, "fr-meyer/speculoos")
        self.assertEqual(le_commis.permission, ["contents:write"])
        self.assertTrue(le_commis.json)

        ruleset = parser.parse_args(
            [
                "ruleset",
                "plan",
                "--branch",
                "dev",
                "--required-check",
                "Mergeguez review",
                "--require-conversation-resolution",
                "--enforcement",
                "active",
                "--json",
            ]
        )
        self.assertEqual(ruleset.command, "ruleset")
        self.assertEqual(ruleset.ruleset_command, "plan")
        self.assertEqual(ruleset.required_check, ["Mergeguez review"])
        self.assertTrue(ruleset.require_conversation_resolution)
        self.assertEqual(ruleset.enforcement, "active")

    def test_workflow_planner_arguments_are_registered(self) -> None:
        parser = build_parser()
        enchainements = parser.parse_args(
            [
                "enchainements",
                "plan",
                "--workflow-id",
                "review-and-fix",
                "--command-name",
                "review-fix-loop",
                "--mode",
                "review",
                "--step",
                "run loupe",
                "--argument",
                "pr=Pull request number",
                "--next-step",
                "request review",
                "--requires-human-approval",
                "--json",
            ]
        )
        self.assertEqual(enchainements.command, "enchainements")
        self.assertEqual(enchainements.enchainements_command, "plan")
        self.assertEqual(enchainements.command_name, "review-fix-loop")
        self.assertEqual(enchainements.step, ["run loupe"])
        self.assertEqual(enchainements.argument, ["pr=Pull request number"])
        self.assertTrue(enchainements.requires_human_approval)

        manege = parser.parse_args(
            [
                "manege",
                "plan",
                "--lane",
                "docs:pr-224-docs",
                "--lane",
                "cli:pr-224-cli:speculoos/pr-224-cli",
                "--max-parallel",
                "2",
                "--conflict-policy",
                "serialize",
                "--allow-dirty-source",
                "--json",
            ]
        )
        self.assertEqual(manege.command, "manege")
        self.assertEqual(manege.manege_command, "plan")
        self.assertEqual(manege.lane, ["docs:pr-224-docs", "cli:pr-224-cli:speculoos/pr-224-cli"])
        self.assertEqual(manege.conflict_policy, "serialize")
        self.assertTrue(manege.allow_dirty_source)

        manege_apply = parser.parse_args(
            [
                "manege",
                "apply",
                "--lane",
                "docs:pr-237-docs:speculoos/pr-237-docs",
                "--max-parallel",
                "1",
                "--worktree-root",
                "../worktrees",
                "--confirm-apply",
                "--json",
            ]
        )
        self.assertEqual(manege_apply.command, "manege")
        self.assertEqual(manege_apply.manege_command, "apply")
        self.assertEqual(manege_apply.lane, ["docs:pr-237-docs:speculoos/pr-237-docs"])
        self.assertTrue(manege_apply.confirm_apply)

        manege_run = parser.parse_args(
            [
                "manege",
                "run",
                "--lane-manifest",
                "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
                "--run-id",
                "smoke",
                "--command",
                "python3 -c 'print(123)'",
                "--compagnon",
                "local-command",
                "--compagnon-mode",
                "validation",
                "--boussole-profile",
                "balanced",
                "--compagnonnage-file",
                ".speculoos/compagnonnage.yaml",
                "--require-compagnon-available",
                "--timeout-seconds",
                "30",
                "--confirm-run",
                "--json",
            ]
        )
        self.assertEqual(manege_run.command, "manege")
        self.assertEqual(manege_run.manege_command, "run")
        self.assertEqual(manege_run.run_id, "smoke")
        self.assertEqual(manege_run.run_command, ["python3 -c 'print(123)'"])
        self.assertEqual(manege_run.compagnon, "local-command")
        self.assertEqual(manege_run.compagnon_mode, "validation")
        self.assertEqual(manege_run.boussole_profile, "balanced")
        self.assertEqual(manege_run.config_file, ".speculoos/compagnonnage.yaml")
        self.assertTrue(manege_run.require_compagnon_available)
        self.assertTrue(manege_run.confirm_run)

        manege_handoff = parser.parse_args(
            [
                "manege",
                "handoff",
                "--lane-manifest",
                "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
                "--handoff-id",
                "cursor",
                "--compagnon",
                "cursor-composer",
                "--compagnon-mode",
                "implementation_handoff",
                "--boussole-profile",
                "balanced",
                "--objective",
                "Implement the docs lane",
                "--context-ref",
                "docs/carte-blanche-roadmap.md",
                "--allowed-path",
                "docs",
                "--validation",
                "python3 -m unittest tests.test_cli -q",
                "--expected-output",
                "private transcript reference",
                "--require-compagnon-available",
                "--confirm-handoff",
                "--json",
            ]
        )
        self.assertEqual(manege_handoff.command, "manege")
        self.assertEqual(manege_handoff.manege_command, "handoff")
        self.assertEqual(manege_handoff.handoff_id, "cursor")
        self.assertEqual(manege_handoff.compagnon, "cursor-composer")
        self.assertEqual(manege_handoff.compagnon_mode, "implementation_handoff")
        self.assertEqual(manege_handoff.boussole_profile, "balanced")
        self.assertEqual(manege_handoff.objective, "Implement the docs lane")
        self.assertEqual(manege_handoff.context_ref, ["docs/carte-blanche-roadmap.md"])
        self.assertEqual(manege_handoff.allowed_paths, ["docs"])
        self.assertEqual(manege_handoff.validations, ["python3 -m unittest tests.test_cli -q"])
        self.assertEqual(manege_handoff.expected_output, ["private transcript reference"])
        self.assertTrue(manege_handoff.require_compagnon_available)
        self.assertTrue(manege_handoff.confirm_handoff)

        manege_worker_registry = parser.parse_args(
            [
                "manege",
                "worker-registry",
                "--task",
                "pr-271-manege-worker-registry-handoff-gate",
                "--registry-id",
                "retry",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
                "--session-ref-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/session-cursor.json",
                "--worker-output-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
                "--run-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-cursor.json",
                "--confirm-registry",
                "--json",
            ]
        )
        self.assertEqual(manege_worker_registry.command, "manege")
        self.assertEqual(manege_worker_registry.manege_command, "worker-registry")
        self.assertEqual(manege_worker_registry.task, "pr-271-manege-worker-registry-handoff-gate")
        self.assertEqual(manege_worker_registry.registry_id, "retry")
        self.assertEqual(
            manege_worker_registry.launch_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json"],
        )
        self.assertEqual(
            manege_worker_registry.session_ref_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/session-cursor.json"],
        )
        self.assertEqual(
            manege_worker_registry.worker_output_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json"],
        )
        self.assertEqual(
            manege_worker_registry.run_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/run-cursor.json"],
        )
        self.assertTrue(manege_worker_registry.confirm_registry)

        manege_handoff_gate = parser.parse_args(
            [
                "manege",
                "handoff-gate",
                "--task",
                "pr-271-manege-worker-registry-handoff-gate",
                "--worker-registry-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/worker-registry-retry.json",
                "--lane-manifest",
                "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
                "--handoff-id",
                "cursor-retry",
                "--compagnon",
                "cursor-composer",
                "--compagnon-mode",
                "implementation_handoff",
                "--boussole-profile",
                "balanced",
                "--objective",
                "Retry the docs lane after a cancelled session",
                "--context-ref",
                "docs/carte-blanche-roadmap.md",
                "--allowed-path",
                "docs",
                "--validation",
                "python3 -m unittest tests.test_workflow_plans -q",
                "--expected-output",
                "follow-up private transcript reference",
                "--require-compagnon-available",
                "--confirm-handoff-gate",
                "--json",
            ]
        )
        self.assertEqual(manege_handoff_gate.command, "manege")
        self.assertEqual(manege_handoff_gate.manege_command, "handoff-gate")
        self.assertEqual(manege_handoff_gate.task, "pr-271-manege-worker-registry-handoff-gate")
        self.assertEqual(
            manege_handoff_gate.worker_registry_evidence,
            "../worktrees/docs/.speculoos/manege/docs/evidence/worker-registry-retry.json",
        )
        self.assertEqual(manege_handoff_gate.handoff_id, "cursor-retry")
        self.assertEqual(manege_handoff_gate.compagnon, "cursor-composer")
        self.assertEqual(manege_handoff_gate.compagnon_mode, "implementation_handoff")
        self.assertEqual(manege_handoff_gate.boussole_profile, "balanced")
        self.assertTrue(manege_handoff_gate.require_compagnon_available)
        self.assertTrue(manege_handoff_gate.confirm_handoff_gate)

        manege_launch = parser.parse_args(
            [
                "manege",
                "launch",
                "--task",
                "pr-247-manege-handoff-launch-gate",
                "--handoff-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/handoff-cursor.json",
                "--launch-id",
                "cursor",
                "--expected-head-sha",
                "1111111111111111111111111111111111111111",
                "--compagnon",
                "cursor-composer",
                "--compagnon-mode",
                "implementation_handoff",
                "--boussole-profile",
                "balanced",
                "--runtime-step",
                "implementation_handoff",
                "--boussole-evidence",
                ".speculoos/evidence/boussole/pr-247-implementation-handoff.json",
                "--boussole-file",
                ".speculoos/boussole.yaml",
                "--compagnonnage-file",
                ".speculoos/compagnonnage.yaml",
                "--require-runtime-gate",
                "--require-compagnon-available",
                "--confirm-launch",
                "--json",
            ]
        )
        self.assertEqual(manege_launch.command, "manege")
        self.assertEqual(manege_launch.manege_command, "launch")
        self.assertEqual(manege_launch.task, "pr-247-manege-handoff-launch-gate")
        self.assertEqual(manege_launch.handoff_evidence, "../worktrees/docs/.speculoos/manege/docs/evidence/handoff-cursor.json")
        self.assertEqual(manege_launch.launch_id, "cursor")
        self.assertEqual(manege_launch.expected_head_sha, "1111111111111111111111111111111111111111")
        self.assertEqual(manege_launch.compagnon, "cursor-composer")
        self.assertEqual(manege_launch.compagnon_mode, "implementation_handoff")
        self.assertEqual(manege_launch.boussole_profile, "balanced")
        self.assertEqual(manege_launch.runtime_step, "implementation_handoff")
        self.assertEqual(manege_launch.boussole_evidence_file, ".speculoos/evidence/boussole/pr-247-implementation-handoff.json")
        self.assertEqual(manege_launch.boussole_config_file, ".speculoos/boussole.yaml")
        self.assertEqual(manege_launch.config_file, ".speculoos/compagnonnage.yaml")
        self.assertTrue(manege_launch.require_runtime_gate)
        self.assertTrue(manege_launch.require_compagnon_available)
        self.assertTrue(manege_launch.confirm_launch)

        manege_worker_output = parser.parse_args(
            [
                "manege",
                "worker-output",
                "--task",
                "pr-248-manege-runtime-worker-output",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
                "--worker-id",
                "cursor",
                "--backend",
                "cursor-composer",
                "--private-output-ref",
                "openclaw-private://sessions/speculoos/pr-248/cursor",
                "--output-sha256",
                "a" * 64,
                "--result",
                "completed",
                "--summary",
                "Worker completed and left one docs change.",
                "--expected-launch-head-sha",
                "1111111111111111111111111111111111111111",
                "--expected-current-head-sha",
                "2222222222222222222222222222222222222222",
                "--runtime-invocation-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/invoke-cursor.json",
                "--confirm-worker-output",
                "--json",
            ]
        )
        self.assertEqual(manege_worker_output.command, "manege")
        self.assertEqual(manege_worker_output.manege_command, "worker-output")
        self.assertEqual(manege_worker_output.task, "pr-248-manege-runtime-worker-output")
        self.assertEqual(manege_worker_output.worker_id, "cursor")
        self.assertEqual(manege_worker_output.backend, "cursor-composer")
        self.assertEqual(manege_worker_output.private_output_ref, "openclaw-private://sessions/speculoos/pr-248/cursor")
        self.assertEqual(manege_worker_output.output_sha256, "a" * 64)
        self.assertEqual(manege_worker_output.result, "completed")
        self.assertEqual(manege_worker_output.summary, "Worker completed and left one docs change.")
        self.assertEqual(
            manege_worker_output.runtime_invocation_evidence,
            "../worktrees/docs/.speculoos/manege/docs/evidence/invoke-cursor.json",
        )
        self.assertTrue(manege_worker_output.confirm_worker_output)

        manege_runtime_adapter = parser.parse_args(
            [
                "manege",
                "runtime-adapter",
                "--task",
                "pr-250-manege-runtime-adapter-contract",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-codex.json",
                "--worker-id",
                "codex",
                "--adapter",
                "codex-openclaw",
                "--private-output-ref",
                "openclaw-private://sessions/speculoos/pr-250/codex",
                "--output-sha256",
                "b" * 64,
                "--result",
                "completed",
                "--summary",
                "Adapter recorded private Codex worker evidence.",
                "--expected-launch-head-sha",
                "1111111111111111111111111111111111111111",
                "--expected-current-head-sha",
                "2222222222222222222222222222222222222222",
                "--runtime-invocation-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/invoke-codex.json",
                "--confirm-runtime-adapter",
                "--json",
            ]
        )
        self.assertEqual(manege_runtime_adapter.command, "manege")
        self.assertEqual(manege_runtime_adapter.manege_command, "runtime-adapter")
        self.assertEqual(manege_runtime_adapter.task, "pr-250-manege-runtime-adapter-contract")
        self.assertEqual(manege_runtime_adapter.worker_id, "codex")
        self.assertEqual(manege_runtime_adapter.backend, "codex-openclaw")
        self.assertEqual(manege_runtime_adapter.private_output_ref, "openclaw-private://sessions/speculoos/pr-250/codex")
        self.assertEqual(manege_runtime_adapter.output_sha256, "b" * 64)
        self.assertEqual(manege_runtime_adapter.result, "completed")
        self.assertEqual(manege_runtime_adapter.summary, "Adapter recorded private Codex worker evidence.")
        self.assertEqual(
            manege_runtime_adapter.runtime_invocation_evidence,
            "../worktrees/docs/.speculoos/manege/docs/evidence/invoke-codex.json",
        )
        self.assertTrue(manege_runtime_adapter.confirm_runtime_adapter)

        manege_runtime_invoke = parser.parse_args(
            [
                "manege",
                "runtime-invoke",
                "--task",
                "pr-252-manege-runtime-invoke-gate",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
                "--invoke-id",
                "cursor",
                "--backend",
                "cursor-composer",
                "--operator-command",
                "cursor --resume private-session",
                "--operator-command-ref",
                "openclaw-private://runtime/speculoos/pr-252/cursor-command",
                "--private-output-ref",
                "openclaw-private://sessions/speculoos/pr-252/cursor",
                "--summary",
                "Invoked private runtime adapter.",
                "--expected-launch-head-sha",
                "1111111111111111111111111111111111111111",
                "--expected-current-head-sha",
                "1111111111111111111111111111111111111111",
                "--timeout-seconds",
                "30",
                "--max-output-bytes",
                "12000",
                "--max-changed-files",
                "10",
                "--cursor-stream-json",
                "/tmp/private-cursor-stream.jsonl",
                "--confirm-invoke",
                "--json",
            ]
        )
        self.assertEqual(manege_runtime_invoke.command, "manege")
        self.assertEqual(manege_runtime_invoke.manege_command, "runtime-invoke")
        self.assertEqual(manege_runtime_invoke.task, "pr-252-manege-runtime-invoke-gate")
        self.assertEqual(manege_runtime_invoke.invoke_id, "cursor")
        self.assertEqual(manege_runtime_invoke.backend, "cursor-composer")
        self.assertEqual(manege_runtime_invoke.operator_command, "cursor --resume private-session")
        self.assertEqual(
            manege_runtime_invoke.operator_command_ref,
            "openclaw-private://runtime/speculoos/pr-252/cursor-command",
        )
        self.assertEqual(manege_runtime_invoke.private_output_ref, "openclaw-private://sessions/speculoos/pr-252/cursor")
        self.assertEqual(manege_runtime_invoke.summary, "Invoked private runtime adapter.")
        self.assertEqual(manege_runtime_invoke.timeout_seconds, "30")
        self.assertEqual(manege_runtime_invoke.max_output_bytes, "12000")
        self.assertEqual(manege_runtime_invoke.max_changed_files, "10")
        self.assertEqual(
            manege_runtime_invoke.cursor_stream_json,
            "/tmp/private-cursor-stream.jsonl",
        )
        self.assertTrue(manege_runtime_invoke.confirm_invoke)

        manege_runtime_profile = parser.parse_args(
            [
                "manege",
                "runtime-invoke",
                "--task",
                "pr-254-manege-runtime-command-profiles",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-codex.json",
                "--invoke-id",
                "codex",
                "--backend",
                "codex-openclaw",
                "--command-profile",
                "codex-openclaw",
                "--profile-runner",
                "speculoos-runtime-profile",
                "--check-profile-runner",
                "--profile-session-ref",
                "openclaw-private://sessions/speculoos/pr-254/codex",
                "--summary",
                "Invoked private Codex runtime profile.",
                "--confirm-invoke",
                "--json",
            ]
        )
        self.assertEqual(manege_runtime_profile.command, "manege")
        self.assertEqual(manege_runtime_profile.manege_command, "runtime-invoke")
        self.assertEqual(manege_runtime_profile.task, "pr-254-manege-runtime-command-profiles")
        self.assertEqual(manege_runtime_profile.invoke_id, "codex")
        self.assertEqual(manege_runtime_profile.backend, "codex-openclaw")
        self.assertEqual(manege_runtime_profile.command_profile, "codex-openclaw")
        self.assertEqual(manege_runtime_profile.profile_runner, "speculoos-runtime-profile")
        self.assertTrue(manege_runtime_profile.check_profile_runner)
        self.assertEqual(
            manege_runtime_profile.profile_session_ref,
            "openclaw-private://sessions/speculoos/pr-254/codex",
        )
        self.assertTrue(manege_runtime_profile.confirm_invoke)

        manege_session_ref = parser.parse_args(
            [
                "manege",
                "session-ref",
                "--task",
                "pr-268-manege-session-lifecycle",
                "--session-action",
                "complete",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-codex.json",
                "--session-id",
                "codex",
                "--session-ref",
                "openclaw-private://sessions/speculoos/pr-268/codex",
                "--backend",
                "codex-openclaw",
                "--command-profile",
                "codex-openclaw",
                "--reason-code",
                "completed",
                "--summary",
                "Codex private session completed.",
                "--expected-launch-head-sha",
                "1111111111111111111111111111111111111111",
                "--timeout-seconds",
                "30",
                "--confirm-session-ref",
                "--json",
            ]
        )
        self.assertEqual(manege_session_ref.command, "manege")
        self.assertEqual(manege_session_ref.manege_command, "session-ref")
        self.assertEqual(manege_session_ref.task, "pr-268-manege-session-lifecycle")
        self.assertEqual(manege_session_ref.session_action, "complete")
        self.assertEqual(manege_session_ref.session_id, "codex")
        self.assertEqual(manege_session_ref.session_ref, "openclaw-private://sessions/speculoos/pr-268/codex")
        self.assertEqual(manege_session_ref.backend, "codex-openclaw")
        self.assertEqual(manege_session_ref.command_profile, "codex-openclaw")
        self.assertTrue(manege_session_ref.confirm_session_ref)

        manege_session_ref_list = parser.parse_args(
            [
                "manege",
                "session-ref",
                "--session-action",
                "list",
                "--session-ref-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/session-codex.json",
                "--json",
            ]
        )
        self.assertEqual(manege_session_ref_list.manege_command, "session-ref")
        self.assertEqual(manege_session_ref_list.session_action, "list")
        self.assertEqual(
            manege_session_ref_list.session_ref_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/session-codex.json"],
        )

        unsupported_runtime_profile = parser.parse_args(
            [
                "manege",
                "runtime-invoke",
                "--task",
                "pr-262-runtime-profile-json-diagnostics",
                "--launch-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/launch-codex.json",
                "--invoke-id",
                "codex",
                "--backend",
                "codex-openclaw",
                "--command-profile",
                "not-a-profile",
                "--confirm-invoke",
                "--json",
            ]
        )
        self.assertEqual(unsupported_runtime_profile.command_profile, "not-a-profile")
        self.assertTrue(unsupported_runtime_profile.json)

        manege_admit_worker = parser.parse_args(
            [
                "manege",
                "admit-worker",
                "--task",
                "pr-249-manege-worker-admission",
                "--worker-output-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
                "--session-ref-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/session-cursor.json",
                "--admission-id",
                "cursor",
                "--expected-launch-head-sha",
                "1111111111111111111111111111111111111111",
                "--expected-head-sha",
                "2222222222222222222222222222222222222222",
                "--max-changed-files",
                "10",
                "--confirm-admission",
                "--json",
            ]
        )
        self.assertEqual(manege_admit_worker.command, "manege")
        self.assertEqual(manege_admit_worker.manege_command, "admit-worker")
        self.assertEqual(manege_admit_worker.task, "pr-249-manege-worker-admission")
        self.assertEqual(
            manege_admit_worker.worker_output_evidence,
            "../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
        )
        self.assertEqual(
            manege_admit_worker.session_ref_evidence,
            "../worktrees/docs/.speculoos/manege/docs/evidence/session-cursor.json",
        )
        self.assertEqual(manege_admit_worker.admission_id, "cursor")
        self.assertEqual(manege_admit_worker.expected_launch_head_sha, "1111111111111111111111111111111111111111")
        self.assertEqual(manege_admit_worker.expected_current_head_sha, "2222222222222222222222222222222222222222")
        self.assertEqual(manege_admit_worker.max_changed_files, "10")
        self.assertTrue(manege_admit_worker.confirm_admission)

        manege_gate = parser.parse_args(
            [
                "manege",
                "gate",
                "--run-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "--run-evidence",
                "../worktrees/cli/.speculoos/manege/cli/evidence/run-smoke.json",
                "--conflict-policy",
                "serialize",
                "--json",
            ]
        )
        self.assertEqual(manege_gate.command, "manege")
        self.assertEqual(manege_gate.manege_command, "gate")
        self.assertEqual(
            manege_gate.run_evidence,
            [
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "../worktrees/cli/.speculoos/manege/cli/evidence/run-smoke.json",
            ],
        )
        self.assertEqual(manege_gate.conflict_policy, "serialize")

        manege_sequence = parser.parse_args(
            [
                "manege",
                "sequence",
                "--run-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "--run-evidence",
                "../worktrees/cli/.speculoos/manege/cli/evidence/run-smoke.json",
                "--conflict-policy",
                "serialize",
                "--json",
            ]
        )
        self.assertEqual(manege_sequence.command, "manege")
        self.assertEqual(manege_sequence.manege_command, "sequence")
        self.assertEqual(
            manege_sequence.run_evidence,
            [
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "../worktrees/cli/.speculoos/manege/cli/evidence/run-smoke.json",
            ],
        )
        self.assertEqual(manege_sequence.conflict_policy, "serialize")

        manege_report = parser.parse_args(
            [
                "manege",
                "report",
                "--run-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "--run-evidence",
                "../worktrees/cli/.speculoos/manege/cli/evidence/run-smoke.json",
                "--expected-base",
                "dev",
                "--conflict-policy",
                "stop-on-overlap",
                "--json",
            ]
        )
        self.assertEqual(manege_report.command, "manege")
        self.assertEqual(manege_report.manege_command, "report")
        self.assertEqual(
            manege_report.run_evidence,
            [
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "../worktrees/cli/.speculoos/manege/cli/evidence/run-smoke.json",
            ],
        )
        self.assertEqual(manege_report.expected_base, "dev")
        self.assertEqual(manege_report.conflict_policy, "stop-on-overlap")

        manege_rebase = parser.parse_args(
            [
                "manege",
                "rebase",
                "--run-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "--rebase-id",
                "docs",
                "--expected-base",
                "dev",
                "--expected-old-head-sha",
                "b" * 40,
                "--max-output-bytes",
                "8000",
                "--confirm-rebase",
                "--json",
            ]
        )
        self.assertEqual(manege_rebase.command, "manege")
        self.assertEqual(manege_rebase.manege_command, "rebase")
        self.assertEqual(
            manege_rebase.run_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json"],
        )
        self.assertEqual(manege_rebase.rebase_id, "docs")
        self.assertEqual(manege_rebase.expected_base, "dev")
        self.assertEqual(manege_rebase.expected_old_head_sha, "b" * 40)
        self.assertTrue(manege_rebase.confirm_rebase)

        manege_integrate = parser.parse_args(
            [
                "manege",
                "integrate",
                "--run-evidence",
                "../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json",
                "--pr",
                "243",
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-243-docs",
                "--expected-head-sha",
                "a" * 40,
                "--actor",
                "mergeguez_dev_merge",
                "--merge-method",
                "merge",
                "--delete-branch",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
                "--evidence-dir",
                "tmp/speculoos/manege-integration",
                "--confirm-merge",
                "--confirm-branch-cleanup",
                "--json",
            ]
        )
        self.assertEqual(manege_integrate.command, "manege")
        self.assertEqual(manege_integrate.manege_command, "integrate")
        self.assertEqual(
            manege_integrate.run_evidence,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/run-smoke.json"],
        )
        self.assertEqual(manege_integrate.pr, "243")
        self.assertEqual(manege_integrate.expected_head_branch, "speculoos/pr-243-docs")
        self.assertEqual(manege_integrate.expected_head_sha, "a" * 40)
        self.assertTrue(manege_integrate.delete_branch)
        self.assertTrue(manege_integrate.confirm_merge)
        self.assertTrue(manege_integrate.confirm_branch_cleanup)

        manege_status = parser.parse_args(
            [
                "manege",
                "status",
                "--lane-manifest",
                "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
                "--json",
            ]
        )
        self.assertEqual(manege_status.command, "manege")
        self.assertEqual(manege_status.manege_command, "status")
        self.assertEqual(
            manege_status.lane_manifest,
            ["../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json"],
        )

        manege_teardown = parser.parse_args(
            [
                "manege",
                "teardown",
                "--lane-manifest",
                "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
                "--confirm-teardown",
                "--allow-dirty-worktree",
                "--json",
            ]
        )
        self.assertEqual(manege_teardown.command, "manege")
        self.assertEqual(manege_teardown.manege_command, "teardown")
        self.assertTrue(manege_teardown.confirm_teardown)
        self.assertTrue(manege_teardown.allow_dirty_worktree)

    def test_publish_check_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "publish-check",
                "--repo",
                ".",
                "--task",
                "pr-149-publish-check-gate",
                "--pr-body",
                "tmp/pr-body.md",
                "--commit-message",
                "tmp/commit-message.txt",
                "--policy",
                ".speculoos/publish-policy.yaml",
                "--json",
            ]
        )
        self.assertEqual(args.command, "publish-check")
        self.assertEqual(args.task, "pr-149-publish-check-gate")
        self.assertEqual(args.pr_body, "tmp/pr-body.md")
        self.assertEqual(args.commit_message, "tmp/commit-message.txt")
        self.assertTrue(args.json)

    def test_publish_review_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "publish-review",
                "--repo",
                ".",
                "--repo-slug",
                "fr-meyer/speculoos",
                "--base",
                "dev",
                "--task",
                "pr-302-fail-closed-publish-review-gate",
                "--branch",
                "speculoos/pr-302-fail-closed-publish-review-gate",
                "--title",
                "feat: add fail-closed publish review gate",
                "--pr-body",
                "tmp/pr-body.md",
                "--commit-message",
                "tmp/commit-message.txt",
                "--expected-head-sha",
                "a" * 40,
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--as-user",
                "--expected-user-login",
                "fr-meyer",
                "--confirm-publish",
                "--confirm-request-review",
                "--json",
            ]
        )
        self.assertEqual(args.command, "publish-review")
        self.assertEqual(args.task, "pr-302-fail-closed-publish-review-gate")
        self.assertEqual(args.branch, "speculoos/pr-302-fail-closed-publish-review-gate")
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.as_user)
        self.assertTrue(args.confirm_publish)
        self.assertTrue(args.confirm_request_review)

    def test_planner_subcommands_are_registered(self) -> None:
        parser = build_parser()
        for command in (
            "publish-check",
            "publish-review",
            "artifact",
            "fresque",
            "croquis",
            "epingles",
            "fil-ariane",
            "boussole",
            "compagnonnage",
            "runtime-gate",
            "embranchements",
            "tourniquet",
            "le-commis",
            "ruleset",
            "enchainements",
            "manege",
            "start",
            "cockpit-plan",
            "cockpit-run",
            "surface-sync",
            "pr-sync",
            "close",
            "debrief",
            "release-plan",
            "release-evidence",
            "actors",
            "auth",
            "merge-plan",
            "merge-execute",
            "auto-merge-execute",
            "branch-cleanup-execute",
            "review-evidence",
            "self-review-evidence",
            "review-trigger",
            "request-review",
            "simplicity-check",
            "closeout-evidence",
            "plancha-status",
            "plancha-task",
            "plancha-apply",
        ):
            args = parser.parse_args([command])
            self.assertEqual(args.command, command)

    def test_surface_sync_closeout_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "surface-sync",
                "--repo",
                ".",
                "--task",
                "pr-120-plancha-closeout-sync",
                "--pr",
                "120",
                "--project-item",
                "PVTI_example",
                "--github-project-status",
                "Done",
                "--github-issue-state",
                "closed",
                "--merge-commit",
                "b" * 40,
                "--close-merged-task",
                "--project-item-unavailable",
                "--apply",
                "--json",
            ]
        )
        self.assertEqual(args.command, "surface-sync")
        self.assertTrue(args.close_merged_task)
        self.assertTrue(args.project_item_unavailable)
        self.assertTrue(args.apply)
        self.assertEqual(args.github_issue_state, "closed")
        self.assertEqual(args.merge_commit, "b" * 40)

    def test_merge_closeout_contract_arguments_are_registered(self) -> None:
        parser = build_parser()
        plan = parser.parse_args(
            [
                "merge-plan",
                "--task",
                "pr-222-inline-closeout-contract",
                "--pr",
                "222",
                "--expected-head-sha",
                "a" * 40,
                "--delete-branch",
                "--json",
            ]
        )
        self.assertEqual(plan.command, "merge-plan")
        self.assertEqual(plan.task, "pr-222-inline-closeout-contract")
        self.assertTrue(plan.delete_branch)

        execute = parser.parse_args(
            [
                "merge-execute",
                "--task",
                "pr-222-inline-closeout-contract",
                "--post-merge-metadata-commit",
                "--post-merge-commit-message",
                "chore: record metadata",
                "--json",
            ]
        )
        self.assertEqual(execute.command, "merge-execute")
        self.assertEqual(execute.task, "pr-222-inline-closeout-contract")
        self.assertTrue(execute.post_merge_metadata_commit)
        self.assertEqual(execute.post_merge_commit_message, "chore: record metadata")

        opt_out = parser.parse_args(
            [
                "merge-execute",
                "--task",
                "pr-222-inline-closeout-contract",
                "--no-post-merge-metadata-commit",
                "--json",
            ]
        )
        self.assertEqual(opt_out.command, "merge-execute")
        self.assertEqual(opt_out.task, "pr-222-inline-closeout-contract")
        self.assertFalse(opt_out.post_merge_metadata_commit)

    def test_pr_sync_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "pr-sync",
                "--repo",
                ".",
                "--task",
                "pr-140-pr-project-metadata-helper",
                "--pr",
                "140",
                "--branch",
                "speculoos/pr-140-pr-project-metadata-helper",
                "--head-sha",
                "a" * 40,
                "--sync-github-project",
                "--github-project-status",
                "In Progress",
                "--apply",
                "--json",
            ]
        )
        self.assertEqual(args.command, "pr-sync")
        self.assertEqual(args.task, "pr-140-pr-project-metadata-helper")
        self.assertEqual(args.pr, "140")
        self.assertEqual(args.head_sha, "a" * 40)
        self.assertEqual(args.broker_command, "mergeguez")
        self.assertTrue(args.sync_github_project)
        self.assertTrue(args.apply)

    def test_release_evidence_arguments_are_registered(self) -> None:
        parser = build_parser()
        self.assertIsNone(parser.parse_args(["release-evidence"]).broker_command)
        args = parser.parse_args(
            [
                "release-evidence",
                "--repo",
                ".",
                "--release-tag",
                "v0.6.0",
                "--expected-target",
                "c" * 40,
                "--broker-command",
                "/opt/example/bin/mergeguez",
                "--broker-repo",
                "speculoos",
                "--output",
                "tmp/speculoos/releases/v0.6.0.json",
                "--json",
            ]
        )
        self.assertEqual(args.command, "release-evidence")
        self.assertEqual(args.release_tag, "v0.6.0")
        self.assertEqual(args.expected_target, "c" * 40)
        self.assertEqual(args.broker_command, "/opt/example/bin/mergeguez")
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.json)

    def test_plancha_status_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "plancha-status",
                "--repo",
                ".",
                "--db",
                "/tmp/vibe.sqlite",
                "--repo-path",
                "/tmp/repo",
                "--project-name",
                "Speculoos",
                "--service-url",
                "http://127.0.0.1:40141",
                "--no-service-probe",
                "--operator-only",
                "--json",
            ]
        )
        self.assertEqual(args.command, "plancha-status")
        self.assertEqual(args.db, "/tmp/vibe.sqlite")
        self.assertEqual(args.repo_path, "/tmp/repo")
        self.assertEqual(args.project_name, "Speculoos")
        self.assertTrue(args.no_service_probe)
        self.assertTrue(args.operator_only)
        self.assertTrue(args.json)

    def test_plancha_task_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "plancha-task",
                "--repo",
                ".",
                "--task",
                "pr-108-plancha-task-mapping",
                "--title",
                "Plan local Vibe task mapping",
                "--summary",
                "Decide how Plancha becomes a local task surface.",
                "--branch",
                "speculoos/pr-108-plancha-task-mapping",
                "--status",
                "inprogress",
                "--issue",
                "108",
                "--pr",
                "109",
                "--project-item",
                "PVTI_example",
                "--vibe-task",
                "vibe-108",
                "--db",
                "/tmp/vibe.sqlite",
                "--repo-path",
                "/tmp/repo",
                "--project-name",
                "Speculoos",
                "--service-url",
                "http://127.0.0.1:40141",
                "--no-service-probe",
                "--json",
            ]
        )
        self.assertEqual(args.command, "plancha-task")
        self.assertEqual(args.task, "pr-108-plancha-task-mapping")
        self.assertEqual(args.title, "Plan local Vibe task mapping")
        self.assertEqual(args.status, "inprogress")
        self.assertEqual(args.vibe_task, "vibe-108")
        self.assertTrue(args.no_service_probe)
        self.assertTrue(args.json)

    def test_plancha_apply_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "plancha-apply",
                "--repo",
                ".",
                "--task",
                "pr-110-plancha-apply-local-task",
                "--title",
                "Apply local Plancha task rows",
                "--summary",
                "Create the local Vibe mirror rows for a Speculoos task.",
                "--branch",
                "speculoos/pr-110-plancha-apply-local-task",
                "--status",
                "inprogress",
                "--issue",
                "110",
                "--pr",
                "111",
                "--project-item",
                "PVTI_example",
                "--vibe-task",
                "vibe-110",
                "--db",
                "/tmp/vibe.sqlite",
                "--repo-path",
                "/tmp/repo",
                "--project-name",
                "Speculoos",
                "--service-url",
                "http://127.0.0.1:40141",
                "--no-service-probe",
                "--apply",
                "--json",
            ]
        )
        self.assertEqual(args.command, "plancha-apply")
        self.assertEqual(args.task, "pr-110-plancha-apply-local-task")
        self.assertEqual(args.title, "Apply local Plancha task rows")
        self.assertEqual(args.status, "inprogress")
        self.assertEqual(args.vibe_task, "vibe-110")
        self.assertTrue(args.no_service_probe)
        self.assertTrue(args.apply)
        self.assertTrue(args.json)

    def test_cockpit_plan_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "cockpit-plan",
                "--repo",
                ".",
                "--task",
                "pr-064-cockpit-executor-dry-run",
                "--title",
                "Cockpit executor dry-run boundary",
                "--executor",
                "codex",
                "--allowed-path",
                "src/speculoos/planners.py",
                "--evidence-dir",
                "tmp/speculoos/runs/pr-064",
                "--validation",
                "python3 -m unittest discover -s tests -q",
                "--timeout-seconds",
                "1800",
                "--merge-approval",
                "strict-user-api",
                "--json",
            ]
        )
        self.assertEqual(args.command, "cockpit-plan")
        self.assertEqual(args.executor, "codex")
        self.assertEqual(args.allowed_paths, ["src/speculoos/planners.py"])
        self.assertEqual(args.evidence_dir, "tmp/speculoos/runs/pr-064")
        self.assertEqual(args.timeout_seconds, "1800")
        self.assertEqual(args.merge_approval, "strict-user-api")

    def test_cockpit_run_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "cockpit-run",
                "--repo",
                ".",
                "--task",
                "pr-065-bounded-executor-run",
                "--executor",
                "local-command",
                "--command",
                "python3 -m unittest discover -s tests -q",
                "--allowed-path",
                "src/speculoos/executors.py",
                "--evidence-dir",
                "tmp/speculoos/runs/pr-065",
                "--run-id",
                "attempt-two",
                "--resume-from-run",
                "attempt-one",
                "--timeout-seconds",
                "1800",
                "--json",
            ]
        )
        self.assertEqual(args.command, "cockpit-run")
        self.assertEqual(args.worker_command, "python3 -m unittest discover -s tests -q")
        self.assertEqual(args.executor, "local-command")
        self.assertEqual(args.allowed_paths, ["src/speculoos/executors.py"])
        self.assertEqual(args.evidence_dir, "tmp/speculoos/runs/pr-065")
        self.assertEqual(args.run_id, "attempt-two")
        self.assertEqual(args.resume_from_run, "attempt-one")
        self.assertEqual(args.timeout_seconds, "1800")

    def test_self_review_evidence_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "self-review-evidence",
                "--repo",
                ".",
                "--artifact",
                "tmp/speculoos/reviews/pr-072/self-managed-review.json",
                "--expected-head-sha",
                "a" * 40,
                "--json",
            ]
        )
        self.assertEqual(args.command, "self-review-evidence")
        self.assertEqual(args.artifact, "tmp/speculoos/reviews/pr-072/self-managed-review.json")
        self.assertEqual(args.expected_head_sha, "a" * 40)
        self.assertTrue(args.json)

    def test_closeout_evidence_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "closeout-evidence",
                "--repo",
                ".",
                "--task",
                "pr-066-closeout-evidence-wiring",
                "--pr",
                "65",
                "--merge-commit",
                "a" * 40,
                "--merge-evidence",
                "tmp/speculoos/merges/pr-065/merge.json",
                "--run-evidence",
                "tmp/speculoos/runs/pr-065/run.json",
                "--metadata-only",
                "--changed-path",
                "src/speculoos/closeout_evidence.py",
                "--validation",
                "python3 -m unittest discover -s tests -q",
                "--project-item",
                "PVTI_example",
                "--project-status",
                "Done",
                "--local-branch-deleted",
                "--remote-branch-deleted",
                "--output",
                "tmp/speculoos/closeout/pr-065.json",
                "--json",
            ]
        )
        self.assertEqual(args.command, "closeout-evidence")
        self.assertEqual(args.pr, "65")
        self.assertEqual(args.merge_commit, "a" * 40)
        self.assertEqual(args.run_evidence, ["tmp/speculoos/runs/pr-065/run.json"])
        self.assertTrue(args.metadata_only)
        self.assertEqual(args.changed_paths, ["src/speculoos/closeout_evidence.py"])
        self.assertEqual(args.project_status, "Done")
        self.assertTrue(args.local_branch_deleted)
        self.assertTrue(args.remote_branch_deleted)

    def test_auth_status_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "auth",
                "status",
                "--actor",
                "user_api",
                "--role",
                "merge_actor",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-status-check",
                "--json",
            ]
        )
        self.assertEqual(args.command, "auth")
        self.assertEqual(args.auth_action, "status")
        self.assertEqual(args.actor, "user_api")
        self.assertEqual(args.role, "merge_actor")
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_status_check)
        self.assertTrue(args.json)

    def test_merge_plan_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "merge-plan",
                "--pr",
                "17",
                "--expected-head-sha",
                "a" * 40,
                "--self-review-artifact",
                "tmp/speculoos/reviews/pr-072/self-managed-review.json",
                "--actor",
                "user_api",
                "--live-check",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
            ]
        )
        self.assertEqual(args.command, "merge-plan")
        self.assertEqual(args.pr, "17")
        self.assertEqual(args.actor, "user_api")
        self.assertEqual(args.self_review_artifact, ["tmp/speculoos/reviews/pr-072/self-managed-review.json"])
        self.assertTrue(args.live_check)
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_with_project_token)

    def test_review_trigger_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "review-trigger",
                "--method",
                "dispatch",
                "--pr",
                "41",
                "--expected-head-sha",
                "a" * 40,
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-041-review-trigger-command",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--confirm-trigger",
            ]
        )
        self.assertEqual(args.command, "review-trigger")
        self.assertFalse(hasattr(args, "reviewer"))
        self.assertEqual(args.method, "dispatch")
        self.assertEqual(args.pr, "41")
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.confirm_trigger)

    def test_request_review_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "request-review",
                "--reviewer",
                "mergeguez",
                "--pr",
                "150",
                "--expected-head-sha",
                "a" * 40,
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-150-mergeguez-review-gate-hardening",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
                "--confirm-request",
            ]
        )
        self.assertEqual(args.command, "request-review")
        self.assertEqual(args.reviewer, "mergeguez")
        self.assertEqual(args.pr, "150")
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_with_project_token)
        self.assertTrue(args.confirm_request)

    def test_merge_execute_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "merge-execute",
                "--pr",
                "39",
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-039-user-api-live-merge-lane",
                "--expected-head-sha",
                "a" * 40,
                "--approval",
                "approve user_api merge PR #39 base dev head speculoos/pr-039-user-api-live-merge-lane "
                + "sha "
                + "a" * 40
                + " as fr-meyer",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
                "--evidence-file",
                "tmp/merge-evidence/pr-039.json",
            ]
        )
        self.assertEqual(args.command, "merge-execute")
        self.assertEqual(args.pr, "39")
        self.assertEqual(args.expected_base, "dev")
        self.assertEqual(args.expected_user_login, "fr-meyer")
        self.assertTrue(args.broker_with_project_token)
        self.assertEqual(args.evidence_file, "tmp/merge-evidence/pr-039.json")

    def test_merge_alias_is_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "merge",
                "--pr",
                "39",
                "--expected-head-branch",
                "speculoos/pr-039-user-api-live-merge-lane",
                "--expected-head-sha",
                "a" * 40,
            ]
        )
        self.assertIn(args.command, {"merge", "merge-execute"})

    def test_auto_merge_execute_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "auto-merge-execute",
                "--pr",
                "158",
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-158-auto-merge-execution-local",
                "--expected-head-sha",
                "a" * 40,
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
                "--confirm-auto-merge",
            ]
        )
        self.assertEqual(args.command, "auto-merge-execute")
        self.assertEqual(args.actor, "mergeguez_dev_merge")
        self.assertEqual(args.pr, "158")
        self.assertTrue(args.broker_with_project_token)
        self.assertTrue(args.confirm_auto_merge)

    def test_branch_cleanup_execute_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "branch-cleanup-execute",
                "--pr",
                "162",
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-162-branch-cleanup-execution-local",
                "--expected-head-sha",
                "a" * 40,
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
                "--confirm-branch-cleanup",
            ]
        )
        self.assertEqual(args.command, "branch-cleanup-execute")
        self.assertEqual(args.actor, "mergeguez_dev_merge")
        self.assertEqual(args.pr, "162")
        self.assertTrue(args.broker_with_project_token)
        self.assertTrue(args.confirm_branch_cleanup)

    def test_review_evidence_live_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "review-evidence",
                "--pr",
                "33",
                "--expected-head-sha",
                "a" * 40,
                "--expected-base",
                "dev",
                "--expected-head-branch",
                "speculoos/pr-033-live-review-evidence",
                "--self-review-artifact",
                "tmp/speculoos/reviews/pr-072/self-managed-review.json",
                "--live-check",
                "--broker-command",
                "mergeguez",
                "--broker-repo",
                "speculoos",
                "--broker-with-project-token",
            ]
        )
        self.assertEqual(args.command, "review-evidence")
        self.assertEqual(args.pr, "33")
        self.assertEqual(args.expected_base, "dev")
        self.assertEqual(args.expected_head_branch, "speculoos/pr-033-live-review-evidence")
        self.assertEqual(args.self_review_artifact, ["tmp/speculoos/reviews/pr-072/self-managed-review.json"])
        self.assertTrue(args.live_check)
        self.assertEqual(args.broker_repo, "speculoos")
        self.assertTrue(args.broker_with_project_token)

    def test_simplicity_check_arguments_are_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "simplicity-check",
                "--repo",
                ".",
                "--base",
                "dev",
                "--ponytail-review-file",
                ".speculoos/ponytail-review.md",
                "--json",
            ]
        )
        self.assertEqual(args.command, "simplicity-check")
        self.assertEqual(args.ponytail_review_file, ".speculoos/ponytail-review.md")
        self.assertTrue(args.json)


if __name__ == "__main__":
    unittest.main()
