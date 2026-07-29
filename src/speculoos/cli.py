"""Command-line entrypoint for Speculoos."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from . import __version__
from .actors import actors_command
from .artifacts import SUPPORTED_KINDS, artifact_command
from .auth_status import auth_command
from .auto_merge_execute import auto_merge_execute_command
from .branch_cleanup_execute import branch_cleanup_execute_command
from .boussole import BOUSSOLE_STEPS, boussole_command
from .canonical_plan import canonical_command
from .closeout_evidence import closeout_evidence_command
from .compagnonnage import COMPAGNONNAGE_MODES, compagnonnage_command
from .croquis import croquis_command
from .executors import cockpit_run_command
from .embranchements import (
    EMBRANCHEMENTS_PR_KINDS,
    EMBRANCHEMENTS_STRATEGIES,
    embranchements_command,
)
from .epingles import epingles_command, fil_ariane_command
from .fresque import fresque_command
from .feuilleton import feuilleton_command
from .loupe import loupe_command
from .merge_execute import merge_execute_command
from .merge_plan import merge_plan_command
from .moulinette import moulinette_command
from .plancha_status import (
    DEFAULT_SERVICE_URL,
    plancha_apply_command,
    plancha_status_command,
    plancha_task_command,
)
from .platform_plans import (
    RULESET_ENFORCEMENTS,
    TOURNIQUET_ACTOR_ROLES,
    TOURNIQUET_EVENTS,
    TOURNIQUET_TRIGGER_MODES,
    le_commis_command,
    ruleset_command,
    tourniquet_command,
)
from .planners import (
    close_command,
    cockpit_plan_command,
    debrief_command,
    pr_sync_command,
    release_plan_command,
    start_command,
    surface_sync_command,
)
from .preflight import preflight_command
from .publish_check import publish_check_command
from .publish_review import publish_review_command
from .publish_rereview_plan import publish_rereview_plan_command
from .release_evidence import release_evidence_command
from .request_review import request_review_command
from .reprise import reprise_command
from .review_evidence import review_evidence_command
from .review_trigger import review_trigger_command
from .ritournelle import (
    DEFAULT_LEASE_OWNER,
    DEFAULT_LEASE_TTL_SECONDS,
    DEFAULT_MAX_TRANSITIONS,
    ritournelle_command,
)
from .runtime_gate import runtime_gate_command
from .tmux_runtime import launch_tmux
from .self_review import self_review_evidence_command
from .simplicity import simplicity_check_command
from .status import status_command
from .surfaces import default_broker_command
from .tourniquet_runtime import DEFAULT_QUEUE_ROOT, DEFAULT_SECRET_ENV, DEFAULT_SECRET_FILE_ENV
from .validation import validate_command
from .workflow_plans import (
    ENCHAINEMENTS_MODES,
    MANEGE_CONFLICT_POLICIES,
    MANEGE_RUNTIME_COMMAND_PROFILES,
    MANEGE_RUNTIME_BACKENDS,
    MANEGE_SESSION_ACTIONS,
    MANEGE_WORKER_RESULTS,
    enchainements_command,
    manege_command,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="speculoos",
        description="Spec-driven, PR-gated agent workflow CLI.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    status_parser = subparsers.add_parser(
        "status",
        help="Report local repository and Speculoos metadata status.",
    )
    status_parser.add_argument(
        "--repo",
        default=".",
        help="Repository path. Defaults to the current directory.",
    )
    status_parser.add_argument(
        "--repo-slug",
        help="Optional GitHub repository slug, such as owner/repo.",
    )
    status_parser.add_argument(
        "--base",
        default="dev",
        help="Integration branch to check. Defaults to dev.",
    )
    status_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON.",
    )

    preflight_parser = subparsers.add_parser(
        "preflight",
        aliases=["ready"],
        help="Check whether a task is ready for implementation.",
    )
    add_common_repo_options(preflight_parser)
    preflight_parser.add_argument(
        "--task",
        help="Task id, such as pr-004-example. Matching task YAML hydrates omitted inputs.",
    )
    preflight_parser.add_argument("--branch", help="Planned implementation branch; overrides task YAML.")
    preflight_parser.add_argument("--title", help="Task title; overrides task YAML.")
    preflight_parser.add_argument("--summary", help="Task summary; overrides task YAML.")
    preflight_parser.add_argument("--acceptance", action="append", default=[], help="Acceptance criterion.")
    preflight_parser.add_argument("--write-path", "--allowed-path", action="append", default=[], dest="write_paths")
    preflight_parser.add_argument("--validation", "--validation-command", action="append", default=[], dest="validations")
    preflight_parser.add_argument("--executor", help="Executor lane.")
    preflight_parser.add_argument("--branch-plan", help="Branch/worktree plan.")
    preflight_parser.add_argument("--private-data-scan", help="Private-data scan expectation.")
    preflight_parser.add_argument("--publish-authority", help="Publish authority.")
    preflight_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    validate_parser = subparsers.add_parser(
        "validate",
        help="Run configured validation checks and safety scans.",
    )
    add_common_repo_options(validate_parser)
    validate_parser.add_argument(
        "--task",
        help="Task id. Matching task YAML supplies validation commands when --validation is omitted.",
    )
    validate_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command; repeatable and overrides task YAML when supplied.",
    )
    validate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    artifact_parser = subparsers.add_parser(
        "artifact",
        help="Validate committed Speculoos artifact YAML without writing.",
    )
    add_common_repo_options(artifact_parser)
    artifact_subparsers = artifact_parser.add_subparsers(dest="artifact_command")
    artifact_validate_parser = artifact_subparsers.add_parser(
        "validate",
        help="Validate one committed artifact file.",
    )
    add_common_repo_options(artifact_validate_parser)
    artifact_validate_parser.add_argument(
        "--kind",
        choices=SUPPORTED_KINDS,
        required=True,
    )
    artifact_validate_parser.add_argument("--file", dest="artifact_file", required=True)
    artifact_validate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    canonical_parser = subparsers.add_parser(
        "canonical",
        help="Validate the canonical Fresque/Feuilleton plan bundle fail-closed.",
    )
    canonical_subparsers = canonical_parser.add_subparsers(dest="canonical_command")
    canonical_validate_parser = canonical_subparsers.add_parser(
        "validate",
        help="Check exact-head provenance, contract parity, DAG ordering, and public-data safety.",
    )
    add_common_repo_options(canonical_validate_parser)
    canonical_validate_parser.add_argument("--expected-head", required=True, help="Exact checked-out HEAD SHA.")
    canonical_validate_parser.add_argument("--fresque-file")
    canonical_validate_parser.add_argument("--feuilleton-file")
    canonical_validate_parser.add_argument("--croquis-file")
    canonical_validate_parser.add_argument("--task-file")
    canonical_validate_parser.add_argument("--manifest-file")
    canonical_validate_parser.add_argument("--surface-file")
    canonical_validate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fresque_parser = subparsers.add_parser(
        "fresque",
        help="Draft or inspect no-write Fresque planning artifacts.",
    )
    fresque_subparsers = fresque_parser.add_subparsers(dest="fresque_command")
    fresque_draft_parser = fresque_subparsers.add_parser(
        "draft",
        help="Emit a proposed Fresque artifact without writing it.",
    )
    add_common_repo_options(fresque_draft_parser)
    fresque_draft_parser.add_argument("--task", help="Task id for the draft artifact.")
    fresque_draft_parser.add_argument("--id", dest="artifact_id", help="Artifact id. Defaults to --task.")
    fresque_draft_parser.add_argument("--objective", help="Broad objective to preserve.")
    fresque_draft_parser.add_argument("--context", action="append", default=[], help="Context note or repo path. Repeatable.")
    fresque_draft_parser.add_argument("--assumption", dest="assumptions", action="append", default=[])
    fresque_draft_parser.add_argument("--risk", dest="risks", action="append", default=[])
    fresque_draft_parser.add_argument("--acceptance", action="append", default=[], help="Acceptance criterion. Repeatable.")
    fresque_draft_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path future tasks may touch. Repeatable.",
    )
    fresque_draft_parser.add_argument(
        "--blocked-path",
        action="append",
        default=[],
        dest="blocked_paths",
        help="Repo path future tasks must not touch. Repeatable.",
    )
    fresque_draft_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command future tasks should run. Repeatable.",
    )
    fresque_draft_parser.add_argument(
        "--candidate-task",
        action="append",
        default=[],
        dest="candidate_tasks",
        help="Optional candidate task summary to include in the draft.",
    )
    fresque_draft_parser.add_argument("--artifact-path", help="Planned committed artifact path.")
    fresque_draft_parser.add_argument("--conversation-owner", default="openclaw")
    fresque_draft_parser.add_argument("--agent-adapter", default="codex")
    fresque_draft_parser.add_argument("--model-profile", default="boussole/planning")
    fresque_draft_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fresque_critique_parser = fresque_subparsers.add_parser(
        "critique",
        help="Read a Fresque artifact and report weak points without writing.",
    )
    add_common_repo_options(fresque_critique_parser)
    fresque_critique_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/fresques/<task>.yaml.")
    fresque_critique_parser.add_argument("--file", dest="artifact_file", help="Fresque artifact file to inspect.")
    fresque_critique_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fresque_revise_parser = fresque_subparsers.add_parser(
        "revise",
        help="Emit a revised Fresque artifact proposal without writing it.",
    )
    add_common_repo_options(fresque_revise_parser)
    fresque_revise_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/fresques/<task>.yaml.")
    fresque_revise_parser.add_argument("--file", dest="artifact_file", help="Fresque artifact file to revise.")
    fresque_revise_parser.add_argument(
        "--answer",
        action="append",
        default=[],
        dest="answers",
        help="Sanitized answer in question-id=summary form. Repeatable.",
    )
    fresque_revise_parser.add_argument(
        "--answer-file",
        action="append",
        default=[],
        dest="answer_files",
        help="YAML mapping of question ids to sanitized answer summaries or objects. Repeatable.",
    )
    fresque_revise_parser.add_argument("--decision", action="append", default=[], dest="decisions")
    fresque_revise_parser.add_argument("--assumption", action="append", default=[], dest="assumptions")
    fresque_revise_parser.add_argument("--risk", action="append", default=[], dest="risks")
    fresque_revise_parser.add_argument("--acceptance", action="append", default=[])
    fresque_revise_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path future tasks may touch. Repeatable.",
    )
    fresque_revise_parser.add_argument(
        "--blocked-path",
        action="append",
        default=[],
        dest="blocked_paths",
        help="Repo path future tasks must not touch. Repeatable.",
    )
    fresque_revise_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command future tasks should run. Repeatable.",
    )
    fresque_revise_parser.add_argument(
        "--candidate-task",
        action="append",
        default=[],
        dest="candidate_tasks",
        help="Optional candidate task summary to include in the revised artifact.",
    )
    fresque_revise_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fresque_ready_parser = fresque_subparsers.add_parser(
        "ready",
        help="Read a Fresque artifact and report PRêt-à-Coder readiness.",
    )
    add_common_repo_options(fresque_ready_parser)
    fresque_ready_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/fresques/<task>.yaml.")
    fresque_ready_parser.add_argument("--file", dest="artifact_file", help="Fresque artifact file to inspect.")
    fresque_ready_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fresque_split_parser = fresque_subparsers.add_parser(
        "split",
        help="Read a ready Fresque artifact and emit bounded candidate tasks/PRs without writing.",
    )
    add_common_repo_options(fresque_split_parser)
    fresque_split_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/fresques/<task>.yaml.")
    fresque_split_parser.add_argument("--file", dest="artifact_file", help="Fresque artifact file to split.")
    fresque_split_parser.add_argument(
        "--max-tasks",
        type=int,
        default=12,
        help="Maximum candidate tasks to emit. Defaults to 12.",
    )
    fresque_split_parser.add_argument(
        "--branch-prefix",
        default="speculoos",
        help="Branch prefix for candidate PR heads. Defaults to speculoos.",
    )
    fresque_split_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fresque_status_parser = fresque_subparsers.add_parser(
        "status",
        help="Read and validate an existing Fresque artifact without writing.",
    )
    add_common_repo_options(fresque_status_parser)
    fresque_status_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/fresques/<task>.yaml.")
    fresque_status_parser.add_argument("--file", dest="artifact_file", help="Fresque artifact file to inspect.")
    fresque_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    croquis_parser = subparsers.add_parser(
        "croquis",
        help="Draft or inspect no-write Croquis single-PR planning artifacts.",
    )
    croquis_subparsers = croquis_parser.add_subparsers(dest="croquis_command")
    croquis_draft_parser = croquis_subparsers.add_parser(
        "draft",
        help="Emit a proposed Croquis artifact without writing it.",
    )
    add_common_repo_options(croquis_draft_parser)
    croquis_draft_parser.add_argument("--task", help="Task id for the draft artifact.")
    croquis_draft_parser.add_argument("--id", dest="artifact_id", help="Artifact id. Defaults to --task.")
    croquis_draft_parser.add_argument("--objective", help="Single-PR implementation objective.")
    croquis_draft_parser.add_argument("--target-path", action="append", default=[], dest="target_paths")
    croquis_draft_parser.add_argument("--read-path", action="append", default=[], dest="read_paths")
    croquis_draft_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path the task may modify. Repeatable.",
    )
    croquis_draft_parser.add_argument(
        "--blocked-path",
        action="append",
        default=[],
        dest="blocked_paths",
        help="Repo path the task must not modify. Repeatable.",
    )
    croquis_draft_parser.add_argument("--acceptance", action="append", default=[], help="Acceptance criterion. Repeatable.")
    croquis_draft_parser.add_argument(
        "--step",
        action="append",
        default=[],
        dest="implementation_steps",
        help="Implementation step. Repeatable.",
    )
    croquis_draft_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command future tasks should run. Repeatable.",
    )
    croquis_draft_parser.add_argument("--risk", action="append", default=[], dest="risks")
    croquis_draft_parser.add_argument("--artifact-path", help="Planned committed artifact path.")
    croquis_draft_parser.add_argument("--conversation-owner", default="openclaw")
    croquis_draft_parser.add_argument("--agent-adapter", default="codex")
    croquis_draft_parser.add_argument("--model-profile", default="boussole/implementation_handoff")
    croquis_draft_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    croquis_critique_parser = croquis_subparsers.add_parser(
        "critique",
        help="Read a Croquis artifact and report weak points without writing.",
    )
    add_common_repo_options(croquis_critique_parser)
    croquis_critique_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/croquis/<task>.yaml.")
    croquis_critique_parser.add_argument("--file", dest="artifact_file", help="Croquis artifact file to inspect.")
    croquis_critique_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    croquis_revise_parser = croquis_subparsers.add_parser(
        "revise",
        help="Emit a revised Croquis artifact proposal without writing it.",
    )
    add_common_repo_options(croquis_revise_parser)
    croquis_revise_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/croquis/<task>.yaml.")
    croquis_revise_parser.add_argument("--file", dest="artifact_file", help="Croquis artifact file to revise.")
    croquis_revise_parser.add_argument("--objective", help="Replacement single-PR implementation objective.")
    croquis_revise_parser.add_argument("--target-path", action="append", default=[], dest="target_paths")
    croquis_revise_parser.add_argument("--read-path", action="append", default=[], dest="read_paths")
    croquis_revise_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path the task may modify. Repeatable.",
    )
    croquis_revise_parser.add_argument(
        "--blocked-path",
        action="append",
        default=[],
        dest="blocked_paths",
        help="Repo path the task must not modify. Repeatable.",
    )
    croquis_revise_parser.add_argument("--acceptance", action="append", default=[], help="Acceptance criterion. Repeatable.")
    croquis_revise_parser.add_argument(
        "--step",
        action="append",
        default=[],
        dest="implementation_steps",
        help="Implementation step. Repeatable.",
    )
    croquis_revise_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command future tasks should run. Repeatable.",
    )
    croquis_revise_parser.add_argument("--risk", action="append", default=[], dest="risks")
    croquis_revise_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    croquis_ready_parser = croquis_subparsers.add_parser(
        "ready",
        help="Read a Croquis artifact and report PRêt-à-Coder readiness.",
    )
    add_common_repo_options(croquis_ready_parser)
    croquis_ready_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/croquis/<task>.yaml.")
    croquis_ready_parser.add_argument("--file", dest="artifact_file", help="Croquis artifact file to inspect.")
    croquis_ready_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    croquis_status_parser = croquis_subparsers.add_parser(
        "status",
        help="Read and validate an existing Croquis artifact without writing.",
    )
    add_common_repo_options(croquis_status_parser)
    croquis_status_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/croquis/<task>.yaml.")
    croquis_status_parser.add_argument("--file", dest="artifact_file", help="Croquis artifact file to inspect.")
    croquis_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    feuilleton_parser = subparsers.add_parser(
        "feuilleton",
        help="Draft or inspect no-write Feuilleton multi-episode artifacts.",
    )
    feuilleton_subparsers = feuilleton_parser.add_subparsers(dest="feuilleton_command")
    feuilleton_draft_parser = feuilleton_subparsers.add_parser(
        "draft",
        help="Emit a proposed Feuilleton artifact without writing it.",
    )
    add_common_repo_options(feuilleton_draft_parser)
    feuilleton_draft_parser.add_argument("--task", help="Task id for the draft artifact.")
    feuilleton_draft_parser.add_argument("--id", dest="artifact_id", help="Artifact id. Defaults to --task.")
    feuilleton_draft_parser.add_argument("--objective", help="Multi-PR sequence objective.")
    feuilleton_draft_parser.add_argument(
        "--episode",
        action="append",
        default=[],
        dest="episodes",
        help=(
            "Episode in semicolon-separated key=value form. Supported keys include id, objective, "
            "task_id, base_branch, depends, acceptance, path, validation, strategy, branch, and evidence_ref. "
            "Repeatable."
        ),
    )
    feuilleton_draft_parser.add_argument(
        "--carry-forward",
        action="append",
        default=[],
        dest="carry_forward",
        help="Sanitized decision or constraint to carry between episodes. Repeatable.",
    )
    feuilleton_draft_parser.add_argument(
        "--adaptation",
        action="append",
        default=[],
        dest="adaptation_history",
        help="Sanitized adaptation history entry. Repeatable.",
    )
    feuilleton_draft_parser.add_argument("--artifact-path", help="Planned committed artifact path.")
    feuilleton_draft_parser.add_argument("--conversation-owner", default="openclaw")
    feuilleton_draft_parser.add_argument("--agent-adapter", default="codex")
    feuilleton_draft_parser.add_argument("--model-profile", default="boussole/planning")
    feuilleton_draft_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    feuilleton_critique_parser = feuilleton_subparsers.add_parser(
        "critique",
        help="Read a Feuilleton artifact and report readiness weak points without writing.",
    )
    add_common_repo_options(feuilleton_critique_parser)
    feuilleton_critique_parser.add_argument(
        "--task",
        help="Task id. Defaults file to .speculoos/feuilletons/<task>.yaml.",
    )
    feuilleton_critique_parser.add_argument("--file", dest="artifact_file", help="Feuilleton artifact file to inspect.")
    feuilleton_critique_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    feuilleton_revise_parser = feuilleton_subparsers.add_parser(
        "revise",
        help="Emit revised Feuilleton YAML without writing it.",
    )
    add_common_repo_options(feuilleton_revise_parser)
    feuilleton_revise_parser.add_argument(
        "--task",
        help="Task id. Defaults file to .speculoos/feuilletons/<task>.yaml.",
    )
    feuilleton_revise_parser.add_argument("--file", dest="artifact_file", help="Feuilleton artifact file to revise.")
    feuilleton_revise_parser.add_argument("--objective", help="Replacement multi-episode sequence objective.")
    feuilleton_revise_parser.add_argument(
        "--episode",
        action="append",
        default=[],
        dest="episodes",
        help=(
            "Episode patch in semicolon-separated key=value form. id is required; supported keys include "
            "objective, status, task_id, base_branch, depends, acceptance, path, validation, strategy, branch, "
            "and evidence_ref."
        ),
    )
    feuilleton_revise_parser.add_argument(
        "--carry-forward",
        action="append",
        default=[],
        dest="carry_forward",
        help="Sanitized decision or constraint to carry between episodes. Repeatable.",
    )
    feuilleton_revise_parser.add_argument(
        "--adaptation",
        action="append",
        default=[],
        dest="adaptation_history",
        help="Sanitized adaptation history entry. Repeatable.",
    )
    feuilleton_revise_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    feuilleton_ready_parser = feuilleton_subparsers.add_parser(
        "ready",
        help="Report whether a Feuilleton artifact is ready for future advancement.",
    )
    add_common_repo_options(feuilleton_ready_parser)
    feuilleton_ready_parser.add_argument(
        "--task",
        help="Task id. Defaults file to .speculoos/feuilletons/<task>.yaml.",
    )
    feuilleton_ready_parser.add_argument("--file", dest="artifact_file", help="Feuilleton artifact file to inspect.")
    feuilleton_ready_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    feuilleton_next_parser = feuilleton_subparsers.add_parser(
        "next",
        help="Select one dependency-satisfied planned episode or report a blocked/exhausted reason without writing.",
    )
    add_common_repo_options(feuilleton_next_parser)
    feuilleton_next_parser.add_argument(
        "--task",
        help="Task id. Defaults file to .speculoos/feuilletons/<task>.yaml.",
    )
    feuilleton_next_parser.add_argument("--file", dest="artifact_file", help="Feuilleton artifact file to inspect.")
    feuilleton_next_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    feuilleton_advance_parser = feuilleton_subparsers.add_parser(
        "advance",
        help="Read a Feuilleton artifact and emit or apply a guarded artifact-only advancement.",
    )
    add_common_repo_options(feuilleton_advance_parser)
    feuilleton_advance_parser.add_argument(
        "--task",
        help="Task id. Defaults file to .speculoos/feuilletons/<task>.yaml.",
    )
    feuilleton_advance_parser.add_argument("--file", dest="artifact_file", help="Feuilleton artifact file to inspect.")
    feuilleton_advance_parser.add_argument(
        "--claim-episode",
        help="Selected planned episode id to mark in_progress in the emitted proposal.",
    )
    feuilleton_advance_parser.add_argument(
        "--complete-episode",
        help="Current episode id to mark completed in the emitted proposal.",
    )
    feuilleton_advance_parser.add_argument(
        "--evidence-ref",
        action="append",
        default=[],
        dest="evidence_refs",
        help="Safe evidence reference proving the completed episode. Repeatable.",
    )
    feuilleton_advance_parser.add_argument(
        "--carry-forward",
        action="append",
        default=[],
        dest="carry_forward",
        help="Sanitized decision or constraint to carry into following episodes. Repeatable.",
    )
    feuilleton_advance_parser.add_argument(
        "--adaptation",
        action="append",
        default=[],
        dest="adaptation_history",
        help="Sanitized adaptation history entry. Repeatable.",
    )
    feuilleton_advance_parser.add_argument(
        "--apply",
        action="store_true",
        help="Write only the loaded Feuilleton artifact after all advance guards pass.",
    )
    feuilleton_advance_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    feuilleton_status_parser = feuilleton_subparsers.add_parser(
        "status",
        help="Read and validate an existing Feuilleton artifact without writing.",
    )
    add_common_repo_options(feuilleton_status_parser)
    feuilleton_status_parser.add_argument(
        "--task",
        help="Task id. Defaults file to .speculoos/feuilletons/<task>.yaml.",
    )
    feuilleton_status_parser.add_argument("--file", dest="artifact_file", help="Feuilleton artifact file to inspect.")
    feuilleton_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    ritournelle_parser = subparsers.add_parser(
        "ritournelle",
        help="Materialize and later supervise one bounded repository project.",
    )
    ritournelle_subparsers = ritournelle_parser.add_subparsers(dest="ritournelle_command")
    ritournelle_init_parser = ritournelle_subparsers.add_parser(
        "project-init",
        help="Materialize exact-HEAD Fresque and Feuilleton inputs; dry-run by default.",
    )
    add_common_repo_options(ritournelle_init_parser)
    ritournelle_init_parser.add_argument(
        "--fresque-file",
        "--fresque",
        dest="fresque_file",
        required=True,
        help="Ready Fresque YAML committed at exact HEAD.",
    )
    ritournelle_init_parser.add_argument(
        "--feuilleton-file",
        "--feuilleton",
        dest="feuilleton_file",
        required=True,
        help="Ready Feuilleton YAML committed at exact HEAD.",
    )
    ritournelle_init_parser.add_argument(
        "--expected-head",
        help="Optional full source HEAD pin. A mismatch fails before materialization.",
    )
    ritournelle_init_parser.add_argument(
        "--expected-fresque-blob",
        help="Optional exact Git blob digest pin for the Fresque source.",
    )
    ritournelle_init_parser.add_argument(
        "--expected-feuilleton-blob",
        help="Optional exact Git blob digest pin for the Feuilleton source.",
    )
    ritournelle_init_parser.add_argument(
        "--apply",
        action="store_true",
        help="Write only deterministic task contracts and the ignored private journal.",
    )
    ritournelle_init_parser.add_argument(
        "--confirm",
        "--confirm-plan",
        dest="confirmation",
        help="Exact project_plan_sha256 emitted by a matching dry run; required with --apply.",
    )
    ritournelle_init_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    ritournelle_step_parser = ritournelle_subparsers.add_parser(
        "step",
        help="Perform at most one replay-safe reducer transition; dry-run by default.",
    )
    add_common_repo_options(ritournelle_step_parser)
    ritournelle_step_parser.add_argument(
        "--project-id",
        required=True,
        help="Slug-safe Ritournelle project id bound to the private journal.",
    )
    ritournelle_step_parser.add_argument(
        "--task-id",
        help="Optional immutable task binding for the current reducer step.",
    )
    ritournelle_step_parser.add_argument(
        "--lease-owner",
        default=DEFAULT_LEASE_OWNER,
        help="Caller-supplied reducer lease coordination label (not an authenticated identity).",
    )
    ritournelle_step_parser.add_argument(
        "--lease-ttl-seconds",
        type=int,
        default=DEFAULT_LEASE_TTL_SECONDS,
        help="Lease lifetime in seconds when acquiring a reducer lease.",
    )
    ritournelle_step_parser.add_argument(
        "--max-transitions",
        type=int,
        default=DEFAULT_MAX_TRANSITIONS,
        help="Maximum reducer transitions after initialization.",
    )
    ritournelle_step_parser.add_argument(
        "--deadline-unix",
        type=int,
        help="Optional wall-clock deadline as a Unix timestamp.",
    )
    ritournelle_step_parser.add_argument(
        "--now-unix",
        type=int,
        help="Optional deterministic clock override for tests.",
    )
    ritournelle_step_parser.add_argument("--pause", action="store_true", help="Request a pause transition.")
    ritournelle_step_parser.add_argument("--pause-reason", help="Pause reason recorded in the journal.")
    ritournelle_step_parser.add_argument("--clear-pause", action="store_true", help="Clear a pause gate.")
    ritournelle_step_parser.add_argument("--cancel", action="store_true", help="Request cancellation.")
    ritournelle_step_parser.add_argument("--cancel-reason", help="Cancellation reason recorded in the journal.")
    ritournelle_step_parser.add_argument("--set-manual-gate", help="Set a named manual gate.")
    ritournelle_step_parser.add_argument("--manual-gate-detail", help="Manual gate detail recorded in the journal.")
    ritournelle_step_parser.add_argument("--clear-manual-gate", help="Clear a named manual gate.")
    ritournelle_step_parser.add_argument(
        "--complete-task",
        action="store_true",
        help="Explicitly mark the selected task complete after its lease was released.",
    )
    ritournelle_step_parser.add_argument("--release-lease", action="store_true", help="Release the active lease.")
    ritournelle_step_parser.add_argument("--release-reason", help="Lease release reason recorded in the journal.")
    ritournelle_step_parser.add_argument(
        "--apply",
        action="store_true",
        help="Append one typed transition to the Git-private project journal.",
    )
    ritournelle_step_parser.add_argument(
        "--confirm",
        dest="confirmation",
        help="Exact step_plan_sha256 emitted by a matching dry run; required with --apply.",
    )
    ritournelle_step_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    loupe_parser = subparsers.add_parser(
        "loupe",
        help="Draft or run no-write Loupe review-task artifacts.",
    )
    loupe_subparsers = loupe_parser.add_subparsers(dest="loupe_command")
    loupe_draft_parser = loupe_subparsers.add_parser(
        "draft",
        help="Emit a proposed Loupe artifact without writing it.",
    )
    add_common_repo_options(loupe_draft_parser)
    loupe_draft_parser.add_argument("--task", help="Task id for the draft artifact.")
    loupe_draft_parser.add_argument("--id", dest="artifact_id", help="Artifact id. Defaults to --task.")
    loupe_draft_parser.add_argument("--objective", help="Review objective.")
    loupe_draft_parser.add_argument(
        "--target-kind",
        choices=("diff", "branch", "pull_request", "commit_range", "paths"),
        help="Kind of target to review.",
    )
    loupe_draft_parser.add_argument("--target-ref", help="PR number, branch, diff ref, or commit range alias.")
    loupe_draft_parser.add_argument("--base-ref", help="Optional base ref for branch or commit-range review.")
    loupe_draft_parser.add_argument("--head-ref", help="Optional head ref for branch or commit-range review.")
    loupe_draft_parser.add_argument("--path", action="append", default=[], dest="paths", help="Repo path to review. Repeatable.")
    loupe_draft_parser.add_argument(
        "--category",
        action="append",
        default=[],
        dest="categories",
        help="Allowed finding category. Defaults to all Loupe categories.",
    )
    loupe_draft_parser.add_argument(
        "--severity",
        action="append",
        default=[],
        dest="severities",
        help="Allowed finding severity. Defaults to blocker/high/medium/low/info.",
    )
    loupe_draft_parser.add_argument(
        "--evidence-ref",
        action="append",
        default=[],
        dest="evidence_refs",
        help="Safe evidence reference for the review target. Repeatable.",
    )
    loupe_draft_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Verification command future fix checks should run. Repeatable.",
    )
    loupe_draft_parser.add_argument("--artifact-path", help="Planned committed artifact path.")
    loupe_draft_parser.add_argument("--conversation-owner", default="openclaw")
    loupe_draft_parser.add_argument("--agent-adapter", default="codex")
    loupe_draft_parser.add_argument("--model-profile", default="boussole/review")
    loupe_draft_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    loupe_run_parser = loupe_subparsers.add_parser(
        "run",
        help="Read a Loupe artifact and emit a no-write review report.",
    )
    add_common_repo_options(loupe_run_parser)
    loupe_run_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/loupes/<task>.yaml.")
    loupe_run_parser.add_argument("--file", dest="artifact_file", help="Loupe artifact file to review.")
    loupe_run_parser.add_argument(
        "--finding",
        action="append",
        default=[],
        dest="findings",
        help=(
            "Sanitized finding in semicolon-separated key=value form, for example "
            "category=bug;severity=high;summary=Missing guard;path=src/example.py."
        ),
    )
    loupe_run_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    loupe_handoff_parser = loupe_subparsers.add_parser(
        "handoff",
        help="Emit a no-write selected-finding handoff report.",
    )
    add_common_repo_options(loupe_handoff_parser)
    loupe_handoff_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/loupes/<task>.yaml.")
    loupe_handoff_parser.add_argument("--file", dest="artifact_file", help="Loupe artifact file to hand off.")
    loupe_handoff_parser.add_argument(
        "--select-finding",
        action="append",
        default=[],
        dest="selected_findings",
        help="Finding id to include in the selected Épingle handoff. Repeatable.",
    )
    loupe_handoff_parser.add_argument("--target-lane", default="reprise", help="Future fixer lane. Defaults to reprise.")
    loupe_handoff_parser.add_argument("--note", action="append", default=[], dest="notes", help="Sanitized handoff note.")
    loupe_handoff_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    epingles_parser = subparsers.add_parser(
        "epingles",
        help="Inspect committed Épingles finding ledgers without writing.",
    )
    epingles_subparsers = epingles_parser.add_subparsers(dest="epingles_command")
    epingles_status_parser = epingles_subparsers.add_parser(
        "status",
        help="Read and validate an existing Épingles artifact without writing.",
    )
    add_common_repo_options(epingles_status_parser)
    epingles_status_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/epingles/<task>.yaml.")
    epingles_status_parser.add_argument("--file", dest="artifact_file", help="Épingles artifact file to inspect.")
    epingles_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    fil_ariane_parser = subparsers.add_parser(
        "fil-ariane",
        help="Inspect committed Fil d'Ariane evidence trails without writing.",
    )
    fil_ariane_subparsers = fil_ariane_parser.add_subparsers(dest="fil_ariane_command")
    fil_ariane_status_parser = fil_ariane_subparsers.add_parser(
        "status",
        help="Read and validate an existing Fil d'Ariane artifact without writing.",
    )
    add_common_repo_options(fil_ariane_status_parser)
    fil_ariane_status_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/fil-ariane/<task>.yaml.")
    fil_ariane_status_parser.add_argument("--file", dest="artifact_file", help="Fil d'Ariane artifact file to inspect.")
    fil_ariane_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    fil_ariane_record_run_parser = fil_ariane_subparsers.add_parser(
        "record-run",
        help="Plan or record a sanitized Fil d'Ariane entry from private cockpit-run evidence.",
    )
    add_common_repo_options(fil_ariane_record_run_parser)
    fil_ariane_record_run_parser.add_argument("--task", required=True, help="Task id recorded by cockpit-run.")
    fil_ariane_record_run_parser.add_argument("--run-evidence", required=True, help="Private cockpit-run v0.2 JSON input.")
    fil_ariane_record_run_parser.add_argument(
        "--private-ref",
        required=True,
        help="Opaque openclaw-private:// reference committed instead of the private input path.",
    )
    fil_ariane_record_run_parser.add_argument(
        "--expected-sha256",
        help="Optional expected SHA-256 for fail-closed evidence drift detection.",
    )
    fil_ariane_record_run_parser.add_argument("--entry-id", help="Optional deterministic trail entry id.")
    fil_ariane_record_run_parser.add_argument(
        "--file",
        dest="artifact_file",
        help="Target artifact. Defaults to .speculoos/fil-ariane/<task>.yaml.",
    )
    fil_ariane_record_run_parser.add_argument(
        "--confirm-record",
        action="store_true",
        help="Write the validated artifact. Without this flag the command is read-only.",
    )
    fil_ariane_record_run_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    reprise_parser = subparsers.add_parser(
        "reprise",
        help="Plan explicit fixer passes and optionally record sanitized verification trails.",
    )
    reprise_subparsers = reprise_parser.add_subparsers(dest="reprise_command")
    reprise_plan_parser = reprise_subparsers.add_parser(
        "plan",
        help="Read selected Épingles and emit a no-write fix plan.",
    )
    add_common_repo_options(reprise_plan_parser)
    reprise_plan_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/epingles/<task>.yaml.")
    reprise_plan_parser.add_argument("--file", dest="artifact_file", help="Épingles artifact file to inspect.")
    reprise_plan_parser.add_argument(
        "--select-finding",
        action="append",
        default=[],
        dest="selected_findings",
        help="Épingles finding id to include in the plan. Repeatable.",
    )
    reprise_plan_parser.add_argument("--target-branch", help="Planned fix branch.")
    reprise_plan_parser.add_argument("--target-head-sha", help="Exact target branch head SHA before fixes.")
    reprise_plan_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path the future fix may modify. Repeatable.",
    )
    reprise_plan_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command the future fix must run. Repeatable.",
    )
    reprise_plan_parser.add_argument(
        "--stop-condition",
        action="append",
        default=[],
        dest="stop_conditions",
        help="Condition that stops the future fix pass. Repeatable.",
    )
    reprise_plan_parser.add_argument("--boussole-profile", help="Boussole profile alias for the future fix pass.")
    reprise_plan_parser.add_argument("--compagnon", help="Compagnon profile alias for the future fix pass.")
    reprise_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    reprise_apply_parser = reprise_subparsers.add_parser(
        "apply",
        help="Read selected Épingles and emit a no-write apply guard report.",
    )
    add_common_repo_options(reprise_apply_parser)
    reprise_apply_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/epingles/<task>.yaml.")
    reprise_apply_parser.add_argument("--file", dest="artifact_file", help="Épingles artifact file to inspect.")
    reprise_apply_parser.add_argument(
        "--select-finding",
        action="append",
        default=[],
        dest="selected_findings",
        help="Épingles finding id to include in the apply guard. Repeatable.",
    )
    reprise_apply_parser.add_argument("--target-branch", help="Planned fix branch.")
    reprise_apply_parser.add_argument("--target-head-sha", help="Exact target branch head SHA before fixes.")
    reprise_apply_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path the future fix may modify. Repeatable.",
    )
    reprise_apply_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command the future fix must run. Repeatable.",
    )
    reprise_apply_parser.add_argument(
        "--stop-condition",
        action="append",
        default=[],
        dest="stop_conditions",
        help="Condition that stops the future fix pass. Repeatable.",
    )
    reprise_apply_parser.add_argument(
        "--evidence-ref",
        action="append",
        default=[],
        dest="evidence_refs",
        help="Sanitized Reprise plan evidence reference. Repeatable.",
    )
    reprise_apply_parser.add_argument("--approval", help="Explicit one-line approval text for the apply guard.")
    reprise_apply_parser.add_argument("--boussole-profile", help="Boussole profile alias for the future fix pass.")
    reprise_apply_parser.add_argument("--compagnon", help="Compagnon profile alias for the future fix pass.")
    reprise_apply_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    reprise_verify_parser = reprise_subparsers.add_parser(
        "verify",
        help="Verify selected Épingles and optionally record bound runtime evidence in Fil d'Ariane.",
    )
    add_common_repo_options(reprise_verify_parser)
    reprise_verify_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/epingles/<task>.yaml.")
    reprise_verify_parser.add_argument("--file", dest="artifact_file", help="Épingles artifact file to inspect.")
    reprise_verify_parser.add_argument(
        "--select-finding",
        action="append",
        default=[],
        dest="selected_findings",
        help="Épingles finding id to verify. Repeatable.",
    )
    reprise_verify_parser.add_argument("--target-branch", help="Verified fix branch.")
    reprise_verify_parser.add_argument("--target-head-sha", help="Exact fix branch head SHA being verified.")
    reprise_verify_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command whose result is represented by the evidence. Repeatable.",
    )
    reprise_verify_parser.add_argument(
        "--evidence-ref",
        action="append",
        default=[],
        dest="evidence_refs",
        help="Sanitized validation evidence reference. Repeatable.",
    )
    reprise_verify_parser.add_argument(
        "--outcome",
        help="Requested finding outcome: fixed-pending-verify, resolved, accepted-risk, or still-failing.",
    )
    reprise_verify_parser.add_argument(
        "--run-evidence",
        help="Optional private cockpit-run v0.2 JSON input verified through Compagnonnage.",
    )
    reprise_verify_parser.add_argument(
        "--expected-sha256",
        help="Required exact SHA-256 whenever --run-evidence or Fil d'Ariane recording is requested.",
    )
    reprise_verify_parser.add_argument(
        "--private-ref",
        help="Opaque openclaw-private:// reference stored instead of the private runtime evidence path.",
    )
    reprise_verify_parser.add_argument(
        "--compagnon",
        help="Optional Compagnon profile; otherwise the cockpit-run executor must resolve unambiguously.",
    )
    reprise_verify_parser.add_argument(
        "--compagnonnage-config",
        dest="compagnonnage_config_file",
        help="Optional Compagnonnage config path. Defaults to .speculoos/compagnonnage.yaml.",
    )
    reprise_verify_parser.add_argument(
        "--fil-ariane-file",
        help="Optional target under .speculoos/fil-ariane; defaults from the task id.",
    )
    reprise_verify_parser.add_argument(
        "--fil-ariane-entry-id",
        help="Optional deterministic trail entry id; defaults from the cockpit run id.",
    )
    reprise_verify_parser.add_argument(
        "--confirm-fil-ariane",
        action="store_true",
        help="Append the validated sanitized trail entry. Without this flag the integration is read-only.",
    )
    reprise_verify_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    reprise_review_parser = reprise_subparsers.add_parser(
        "request-review",
        help="Read selected Épingles and emit a no-write exact-head review request plan.",
    )
    add_common_repo_options(reprise_review_parser)
    reprise_review_parser.add_argument("--task", help="Task id. Defaults file to .speculoos/epingles/<task>.yaml.")
    reprise_review_parser.add_argument("--file", dest="artifact_file", help="Épingles artifact file to inspect.")
    reprise_review_parser.add_argument(
        "--select-finding",
        action="append",
        default=[],
        dest="selected_findings",
        help="Épingles finding id to include in the review request plan. Repeatable.",
    )
    reprise_review_parser.add_argument("--pr", help="GitHub pull request number to request review for.")
    reprise_review_parser.add_argument("--target-branch", help="Exact PR head branch to review.")
    reprise_review_parser.add_argument("--target-head-sha", help="Exact PR head SHA to review.")
    reprise_review_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command represented by the evidence. Repeatable.",
    )
    reprise_review_parser.add_argument(
        "--evidence-ref",
        action="append",
        default=[],
        dest="evidence_refs",
        help="Sanitized validation or review evidence reference. Repeatable.",
    )
    reprise_review_parser.add_argument("--reviewer", default="mergeguez", help="Reviewer alias. Supports mergeguez.")
    reprise_review_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    moulinette_parser = subparsers.add_parser(
        "moulinette",
        help="Plan bounded no-write automation loops.",
    )
    moulinette_subparsers = moulinette_parser.add_subparsers(dest="moulinette_command")
    moulinette_plan_parser = moulinette_subparsers.add_parser(
        "plan",
        help="Validate and emit a no-write Moulinette loop plan.",
    )
    add_common_repo_options(moulinette_plan_parser)
    moulinette_plan_parser.add_argument("--task", help="Task id for the plan report.")
    moulinette_plan_parser.add_argument("--objective", help="Explicit loop objective.")
    moulinette_plan_parser.add_argument(
        "--source-artifact",
        action="append",
        default=[],
        dest="source_artifacts",
        help="Ready source artifact in kind:path form. Repeatable.",
    )
    moulinette_plan_parser.add_argument(
        "--fix-target",
        action="append",
        default=[],
        dest="fix_targets",
        help="Selected finding or explicit fix target. Repeatable.",
    )
    moulinette_plan_parser.add_argument("--target-branch", help="Target branch before any future run.")
    moulinette_plan_parser.add_argument("--target-head-sha", help="Exact target branch head SHA before any future run.")
    moulinette_plan_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo path a future run may modify. Repeatable.",
    )
    moulinette_plan_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command a future run must execute. Repeatable.",
    )
    moulinette_plan_parser.add_argument(
        "--stop-condition",
        action="append",
        default=[],
        dest="stop_conditions",
        help="Condition that stops the future loop. Repeatable.",
    )
    moulinette_plan_parser.add_argument(
        "--shell-policy",
        choices=("argv_only_no_shell", "no_shell", "manual_only"),
        help="Shell execution policy for any future runner.",
    )
    moulinette_plan_parser.add_argument("--max-iterations", help="Positive max iteration limit.")
    moulinette_plan_parser.add_argument("--max-parallelism", help="Positive max parallelism limit.")
    moulinette_plan_parser.add_argument("--embranchements-strategy", help="Embranchements strategy alias.")
    moulinette_plan_parser.add_argument("--boussole-profile", help="Boussole profile alias.")
    moulinette_plan_parser.add_argument("--compagnon", help="Compagnon profile alias.")
    moulinette_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    moulinette_run_parser = moulinette_subparsers.add_parser(
        "run",
        help="Run one conservative local Moulinette validation pass and record state.",
    )
    add_common_repo_options(moulinette_run_parser)
    moulinette_run_parser.add_argument("--file", dest="artifact_file", required=True, help="Moulinette artifact YAML file.")
    moulinette_run_parser.add_argument("--run-id", help="Stable run-state id under .speculoos/moulinettes/runs/.")
    moulinette_run_parser.add_argument(
        "--max-validation-seconds",
        default="120",
        help="Per-validation timeout in seconds. Defaults to 120.",
    )
    moulinette_run_parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow local validation against a dirty worktree.",
    )
    moulinette_run_parser.add_argument(
        "--boussole-evidence",
        dest="boussole_evidence_file",
        help="Runtime override for the declared Boussole evidence path.",
    )
    moulinette_run_parser.add_argument(
        "--boussole-evidence-sha256",
        dest="boussole_evidence_sha256",
        help="Runtime expected SHA-256 for immutable Boussole evidence.",
    )
    moulinette_run_parser.add_argument(
        "--boussole-advisory-selection",
        help="Runtime advisory recommendation id selected outside the bundle.",
    )
    moulinette_run_parser.add_argument(
        "--boussole-advisory-context-digest",
        help="Runtime context digest emitted by boussole resolve.",
    )
    moulinette_run_parser.add_argument(
        "--boussole-advisory-request-digest",
        help="Runtime request digest emitted by boussole resolve.",
    )
    moulinette_run_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    moulinette_status_parser = moulinette_subparsers.add_parser(
        "status",
        help="Read a local Moulinette run-state file.",
    )
    add_common_repo_options(moulinette_status_parser)
    moulinette_status_parser.add_argument("--run-id", required=True, help="Run-state id to read.")
    moulinette_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    moulinette_pause_parser = moulinette_subparsers.add_parser(
        "pause",
        help="Pause a local Moulinette run-state file.",
    )
    add_common_repo_options(moulinette_pause_parser)
    moulinette_pause_parser.add_argument("--run-id", required=True, help="Run-state id to pause.")
    moulinette_pause_parser.add_argument("--reason", help="Short pause reason.")
    moulinette_pause_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    moulinette_resume_parser = moulinette_subparsers.add_parser(
        "resume",
        help="Resume a paused local Moulinette run-state file.",
    )
    add_common_repo_options(moulinette_resume_parser)
    moulinette_resume_parser.add_argument("--run-id", required=True, help="Run-state id to resume.")
    moulinette_resume_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    boussole_parser = subparsers.add_parser(
        "boussole",
        help="Inspect read-only Boussole model-profile metadata.",
    )
    boussole_subparsers = boussole_parser.add_subparsers(dest="boussole_command")

    boussole_list_parser = boussole_subparsers.add_parser(
        "list",
        help="List configured Boussole profiles without resolving a step.",
    )
    add_common_repo_options(boussole_list_parser)
    boussole_list_parser.add_argument("--file", dest="config_file", help="Boussole config file.")
    boussole_list_parser.add_argument("--include-steps", action="store_true", help="Include declared step names.")
    boussole_list_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    boussole_show_parser = boussole_subparsers.add_parser(
        "show",
        help="Show one resolved Boussole profile without calling a model.",
    )
    add_common_repo_options(boussole_show_parser)
    boussole_show_parser.add_argument("--file", dest="config_file", help="Boussole config file.")
    boussole_show_parser.add_argument("--profile", help="Profile name. Defaults to default_profile.")
    boussole_show_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    boussole_resolve_parser = boussole_subparsers.add_parser(
        "resolve",
        help="Resolve one Boussole profile step without changing runtime routes.",
    )
    add_common_repo_options(boussole_resolve_parser)
    boussole_resolve_parser.add_argument("--file", dest="config_file", help="Boussole config file.")
    boussole_resolve_parser.add_argument("--profile", help="Profile name. Defaults to default_profile.")
    boussole_resolve_parser.add_argument("--step", choices=BOUSSOLE_STEPS, required=True)
    boussole_resolve_parser.add_argument("--task", help="Optional Speculoos task id for advisory context.")
    boussole_resolve_parser.add_argument("--context", action="append", default=[], help="Safe context note. Repeatable.")
    boussole_resolve_parser.add_argument(
        "--advisory",
        action="store_true",
        help="Emit no-secret model-a-la-carte advisory request shape.",
    )
    boussole_resolve_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    boussole_evidence_parser = boussole_subparsers.add_parser(
        "evidence-check",
        help="Check sanitized runtime evidence against a strict Boussole step contract.",
    )
    add_common_repo_options(boussole_evidence_parser)
    boussole_evidence_parser.add_argument("--file", dest="config_file", help="Boussole config file.")
    boussole_evidence_parser.add_argument("--profile", help="Profile name. Defaults to default_profile.")
    boussole_evidence_parser.add_argument("--step", choices=BOUSSOLE_STEPS, required=True)
    boussole_evidence_parser.add_argument("--task", help="Optional task id that evidence must match.")
    boussole_evidence_parser.add_argument("--evidence", dest="evidence_file", help="Sanitized Boussole evidence JSON file.")
    boussole_evidence_parser.add_argument(
        "--expected-evidence-sha256",
        help="Required lowercase SHA-256 for immutable advisory bundles.",
    )
    boussole_evidence_parser.add_argument(
        "--advisory-selection",
        help="Explicit ranked recommendation id selected outside an advisory bundle.",
    )
    boussole_evidence_parser.add_argument(
        "--advisory-context-digest",
        help="Context digest emitted by boussole resolve; required for advisory bundles.",
    )
    boussole_evidence_parser.add_argument(
        "--advisory-request-digest",
        help="Request digest emitted by boussole resolve; required for advisory bundles.",
    )
    boussole_evidence_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    compagnonnage_parser = subparsers.add_parser(
        "compagnonnage",
        help="Inspect no-execution Compagnonnage executor-profile metadata.",
    )
    compagnonnage_subparsers = compagnonnage_parser.add_subparsers(dest="compagnonnage_command")

    compagnonnage_list_parser = compagnonnage_subparsers.add_parser(
        "list",
        help="List configured Compagnon profiles without running executors.",
    )
    add_common_repo_options(compagnonnage_list_parser)
    compagnonnage_list_parser.add_argument("--file", dest="config_file", help="Compagnonnage config file.")
    compagnonnage_list_parser.add_argument("--include-modes", action="store_true", help="Include supported modes.")
    compagnonnage_list_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    compagnonnage_show_parser = compagnonnage_subparsers.add_parser(
        "show",
        help="Show one configured Compagnon profile without private command material.",
    )
    add_common_repo_options(compagnonnage_show_parser)
    compagnonnage_show_parser.add_argument("--file", dest="config_file", help="Compagnonnage config file.")
    compagnonnage_show_parser.add_argument("--compagnon", help="Compagnon name. Defaults to default_compagnon.")
    compagnonnage_show_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    compagnonnage_resolve_parser = compagnonnage_subparsers.add_parser(
        "resolve",
        help="Resolve one no-execution handoff policy for a mode and task.",
    )
    add_common_repo_options(compagnonnage_resolve_parser)
    compagnonnage_resolve_parser.add_argument("--file", dest="config_file", help="Compagnonnage config file.")
    compagnonnage_resolve_parser.add_argument("--compagnon", help="Compagnon name. Defaults to default_compagnon.")
    compagnonnage_resolve_parser.add_argument("--mode", choices=COMPAGNONNAGE_MODES, required=True)
    compagnonnage_resolve_parser.add_argument("--task", help="Optional Speculoos task id for handoff context.")
    compagnonnage_resolve_parser.add_argument("--boussole-profile", help="Optional Boussole profile compatibility check.")
    compagnonnage_resolve_parser.add_argument("--context", action="append", default=[], help="Safe context note. Repeatable.")
    compagnonnage_resolve_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    compagnonnage_detect_parser = compagnonnage_subparsers.add_parser(
        "detect",
        help="Detect adapter availability without running the executor.",
    )
    add_common_repo_options(compagnonnage_detect_parser)
    compagnonnage_detect_parser.add_argument("--file", dest="config_file", help="Compagnonnage config file.")
    compagnonnage_detect_parser.add_argument("--compagnon", help="Compagnon name. Defaults to default_compagnon.")
    compagnonnage_detect_parser.add_argument("--mode", choices=COMPAGNONNAGE_MODES, help="Optional mode support check.")
    compagnonnage_detect_parser.add_argument("--dry-run", action="store_true", help="Plan detection without PATH lookup.")
    compagnonnage_detect_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    compagnonnage_verify_run_parser = compagnonnage_subparsers.add_parser(
        "verify-run",
        help="Resolve and verify immutable cockpit-run evidence without running an executor.",
    )
    add_common_repo_options(compagnonnage_verify_run_parser)
    compagnonnage_verify_run_parser.add_argument(
        "--file",
        dest="config_file",
        help="Compagnonnage config file.",
    )
    compagnonnage_verify_run_parser.add_argument(
        "--compagnon",
        help="Expected Compagnon. Omit to resolve one unambiguous adapter match.",
    )
    compagnonnage_verify_run_parser.add_argument(
        "--mode",
        choices=COMPAGNONNAGE_MODES,
        required=True,
        help="Expected workflow mode the resolved Compagnon must support.",
    )
    compagnonnage_verify_run_parser.add_argument(
        "--task",
        required=True,
        help="Task id the cockpit-run evidence must match.",
    )
    compagnonnage_verify_run_parser.add_argument(
        "--run-evidence",
        required=True,
        help="Private cockpit-run 0.2 JSON input.",
    )
    compagnonnage_verify_run_parser.add_argument(
        "--expected-sha256",
        required=True,
        help="Expected lowercase SHA-256 digest for the immutable evidence file.",
    )
    compagnonnage_verify_run_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON.",
    )

    tmux_parser = subparsers.add_parser("tmux-launch", help="Plan or start an explicit tmux-per-work runtime session.")
    tmux_parser.add_argument("--session", required=True)
    tmux_parser.add_argument("--workdir", required=True)
    tmux_parser.add_argument("--timeout-seconds", type=int, default=120)
    tmux_parser.add_argument("tmux_argv", nargs=argparse.REMAINDER, help="Command argv after --")
    tmux_parser.add_argument("--confirm-start", action="store_true", help="Confirm live tmux session start.")
    tmux_parser.add_argument("--json", action="store_true")

    runtime_gate_parser = subparsers.add_parser(
        "runtime-gate",
        help="Check Boussole and Compagnonnage runtime evidence before a step counts.",
    )
    runtime_gate_subparsers = runtime_gate_parser.add_subparsers(dest="runtime_gate_command")
    runtime_gate_check_parser = runtime_gate_subparsers.add_parser(
        "check",
        help="Gate one workflow step on model evidence and executor profile compatibility.",
    )
    add_common_repo_options(runtime_gate_check_parser)
    runtime_gate_check_parser.add_argument("--task", required=True, help="Speculoos task id the evidence must match.")
    runtime_gate_check_parser.add_argument("--step", choices=BOUSSOLE_STEPS, required=True)
    runtime_gate_check_parser.add_argument("--mode", choices=COMPAGNONNAGE_MODES, required=True)
    runtime_gate_check_parser.add_argument("--boussole-profile", required=True, help="Required Boussole profile.")
    runtime_gate_check_parser.add_argument("--compagnon", required=True, help="Required Compagnon profile.")
    runtime_gate_check_parser.add_argument("--boussole-evidence", dest="boussole_evidence_file", required=True)
    runtime_gate_check_parser.add_argument(
        "--boussole-evidence-sha256",
        dest="boussole_evidence_sha256",
        help="Required lowercase SHA-256 when Boussole evidence is an advisory bundle.",
    )
    runtime_gate_check_parser.add_argument(
        "--boussole-advisory-selection",
        help="Explicit ranked recommendation id selected outside an advisory bundle.",
    )
    runtime_gate_check_parser.add_argument(
        "--boussole-advisory-context-digest",
        help="Context digest emitted by boussole resolve for an advisory bundle.",
    )
    runtime_gate_check_parser.add_argument(
        "--boussole-advisory-request-digest",
        help="Request digest emitted by boussole resolve for an advisory bundle.",
    )
    runtime_gate_check_parser.add_argument("--boussole-file", dest="boussole_config_file", help="Boussole config file.")
    runtime_gate_check_parser.add_argument("--compagnonnage-file", dest="compagnonnage_config_file", help="Compagnonnage config file.")
    runtime_gate_check_parser.add_argument(
        "--require-executor-available",
        action="store_true",
        help="Require adapter availability to be currently available when checked without running it.",
    )
    runtime_gate_check_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    embranchements_parser = subparsers.add_parser(
        "embranchements",
        help="Plan read-only branch and worktree execution strategy.",
    )
    embranchements_subparsers = embranchements_parser.add_subparsers(dest="embranchements_command")
    embranchements_plan_parser = embranchements_subparsers.add_parser(
        "plan",
        help="Inspect git branch/worktree state and emit a no-write execution-location plan.",
    )
    add_common_repo_options(embranchements_plan_parser)
    embranchements_plan_parser.add_argument("--task", help="Task id for the Embranchements artifact proposal.")
    embranchements_plan_parser.add_argument("--branch", help="Planned execution branch.")
    embranchements_plan_parser.add_argument(
        "--strategy",
        choices=EMBRANCHEMENTS_STRATEGIES,
        default="current-branch",
        help="Execution location strategy to model.",
    )
    embranchements_plan_parser.add_argument(
        "--pr-kind",
        choices=EMBRANCHEMENTS_PR_KINDS,
        default="feature",
        help="PR flow to model. Feature targets dev; release/promotion targets main.",
    )
    embranchements_plan_parser.add_argument(
        "--worktree-path",
        "--worktree",
        help="Relative planned or existing worktree path. Absolute host paths are refused.",
    )
    embranchements_plan_parser.add_argument(
        "--stable-branch",
        default="main",
        help="Stable release branch. Defaults to main.",
    )
    embranchements_plan_parser.add_argument(
        "--carry-uncommitted",
        action="store_true",
        help="Explicitly model carrying current uncommitted changes into a new worktree.",
    )
    embranchements_plan_parser.add_argument(
        "--allow-dirty-current",
        action="store_true",
        help="Allow current-branch/new-branch planning even when the current worktree is dirty.",
    )
    embranchements_plan_parser.add_argument(
        "--cleanup-policy",
        default="delete-merged-remote-branch-after-policy-gated-merge",
        help="Cleanup policy text for the artifact proposal.",
    )
    embranchements_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    tourniquet_parser = subparsers.add_parser(
        "tourniquet",
        help="Plan no-write webhook/queue/policy/budget review admission.",
    )
    tourniquet_subparsers = tourniquet_parser.add_subparsers(dest="tourniquet_command")
    tourniquet_plan_parser = tourniquet_subparsers.add_parser(
        "plan",
        help="Emit event, idempotency, duplicate-run, policy, and budget schemas without deploying a webhook.",
    )
    add_common_repo_options(tourniquet_plan_parser)
    tourniquet_plan_parser.add_argument("--task", help="Task id for this platform planning report.")
    tourniquet_plan_parser.add_argument("--repo-alias", help="Safe broker repository alias.")
    tourniquet_plan_parser.add_argument("--event", choices=TOURNIQUET_EVENTS, default="issue_comment")
    tourniquet_plan_parser.add_argument("--trigger-mode", choices=TOURNIQUET_TRIGGER_MODES, default="maintainer-comment")
    tourniquet_plan_parser.add_argument("--actor-role", choices=TOURNIQUET_ACTOR_ROLES, default="maintainer")
    tourniquet_plan_parser.add_argument("--installation-id", help="GitHub App installation id for the dry-run envelope.")
    tourniquet_plan_parser.add_argument("--repository-id", help="GitHub repository id for the dry-run envelope.")
    tourniquet_plan_parser.add_argument("--trigger-id", help="Comment, label, check, or event id for idempotency.")
    tourniquet_plan_parser.add_argument("--pr", help="Pull request number for the dry-run review job.")
    tourniquet_plan_parser.add_argument("--head-sha", help="Exact PR head SHA for the dry-run review job.")
    tourniquet_plan_parser.add_argument("--budget-profile", default="private-low")
    tourniquet_plan_parser.add_argument("--max-files", default="80")
    tourniquet_plan_parser.add_argument("--max-patch-bytes", default="200000")
    tourniquet_plan_parser.add_argument("--max-prompt-tokens", default="120000")
    tourniquet_plan_parser.add_argument("--max-completion-tokens", default="12000")
    tourniquet_plan_parser.add_argument("--public-repo", action="store_true")
    tourniquet_plan_parser.add_argument("--fork", action="store_true")
    tourniquet_plan_parser.add_argument("--allow-forks", action="store_true")
    tourniquet_plan_parser.add_argument("--maintainer-opt-in", action="store_true")
    tourniquet_plan_parser.add_argument("--global-kill-switch", action="store_true")
    tourniquet_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    tourniquet_bootstrap_parser = tourniquet_subparsers.add_parser(
        "bootstrap",
        help="Emit webhook verification, dry-run queue/worker, and service-template bootstrap artifacts without deploying them.",
    )
    add_common_repo_options(tourniquet_bootstrap_parser)
    tourniquet_bootstrap_parser.add_argument("--task", help="Task id for this bootstrap report.")
    tourniquet_bootstrap_parser.add_argument("--webhook-url", help="Final HTTPS webhook URL; defaults to a blocked placeholder.")
    tourniquet_bootstrap_parser.add_argument("--queue-root", default="state:speculoos-tourniquet/queue")
    tourniquet_bootstrap_parser.add_argument("--budget-profile", default="private-low")
    tourniquet_bootstrap_parser.add_argument("--service-user", default="openclaw")
    tourniquet_bootstrap_parser.add_argument("--config-path", default="/etc/speculoos/le-commis-tourniquet.yaml")
    tourniquet_bootstrap_parser.add_argument(
        "--webhook-secret-ref",
        default="secretref:openclaw/speculoos/le-commis/webhook-secret",
        help="SecretRef name for the GitHub webhook secret; never pass the secret value.",
    )
    tourniquet_bootstrap_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    tourniquet_receiver_parser = tourniquet_subparsers.add_parser(
        "receiver",
        help="Receive signed GitHub webhook events and enqueue sanitized dry-run jobs.",
    )
    add_common_repo_options(tourniquet_receiver_parser)
    tourniquet_receiver_parser.add_argument("--task", help="Task id for this receiver run.")
    tourniquet_receiver_parser.add_argument("--config", help="Le Commis/Tourniquet config path.")
    tourniquet_receiver_parser.add_argument("--queue-root", default=DEFAULT_QUEUE_ROOT)
    tourniquet_receiver_parser.add_argument("--webhook-secret-env", default=DEFAULT_SECRET_ENV)
    tourniquet_receiver_parser.add_argument("--webhook-secret-file-env", default=DEFAULT_SECRET_FILE_ENV)
    tourniquet_receiver_parser.add_argument(
        "--payload-file",
        help="Read one payload file for a bounded dry run; use - for stdin.",
    )
    tourniquet_receiver_parser.add_argument(
        "--signature",
        help="Signature for --payload-file mode, such as sha256=<hex>.",
    )
    tourniquet_receiver_parser.add_argument("--event", default="issue_comment")
    tourniquet_receiver_parser.add_argument("--delivery")
    tourniquet_receiver_parser.add_argument("--host", default="127.0.0.1")
    tourniquet_receiver_parser.add_argument("--port", type=int, default=8765)
    tourniquet_receiver_parser.add_argument("--path", default="/hooks/github")
    tourniquet_receiver_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    tourniquet_worker_parser = tourniquet_subparsers.add_parser(
        "worker",
        help="Process queued Tourniquet jobs in dry-run mode without model calls or PR review publication.",
    )
    add_common_repo_options(tourniquet_worker_parser)
    tourniquet_worker_parser.add_argument("--task", help="Task id for this worker run.")
    tourniquet_worker_parser.add_argument("--config", help="Le Commis/Tourniquet config path.")
    tourniquet_worker_parser.add_argument("--queue-root", default=DEFAULT_QUEUE_ROOT)
    tourniquet_worker_parser.add_argument("--mode", choices=("dry-run", "live"), default="dry-run")
    tourniquet_worker_parser.add_argument("--once", action="store_true")
    tourniquet_worker_parser.add_argument("--max-jobs", type=int, default=1)
    tourniquet_worker_parser.add_argument("--poll-interval-seconds", type=float, default=15)
    tourniquet_worker_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    le_commis_parser = subparsers.add_parser(
        "le-commis",
        help="Plan approval-gated Le Commis GitHub App setup without creating it.",
    )
    le_commis_subparsers = le_commis_parser.add_subparsers(dest="le_commis_command")
    le_commis_plan_parser = le_commis_subparsers.add_parser(
        "plan",
        help="Emit GitHub App identity, permissions, host-config, and dogfood requirements as a no-write proposal.",
    )
    add_common_repo_options(le_commis_plan_parser)
    le_commis_plan_parser.add_argument("--task", help="Task id for this app setup planning report.")
    le_commis_plan_parser.add_argument("--app-name", default="Le Commis")
    le_commis_plan_parser.add_argument("--owner", default="fr-meyer")
    le_commis_plan_parser.add_argument("--github-repo", help="Repository scope for the selected-repos install proposal.")
    le_commis_plan_parser.add_argument("--dogfood-repo", help="Repository to use for the first Le Commis-authored PR proof.")
    le_commis_plan_parser.add_argument(
        "--install-scope",
        choices=("selected-repos", "all-repos"),
        default="selected-repos",
    )
    le_commis_plan_parser.add_argument(
        "--permission",
        action="append",
        default=[],
        help="GitHub App permission such as contents:write. Repeatable.",
    )
    le_commis_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    le_commis_bootstrap_parser = le_commis_subparsers.add_parser(
        "bootstrap",
        help="Emit App manifest, config schema, SecretRefs, bridge contracts, and dry-run service plan without creating the App.",
    )
    add_common_repo_options(le_commis_bootstrap_parser)
    le_commis_bootstrap_parser.add_argument("--task", help="Task id for this bootstrap report.")
    le_commis_bootstrap_parser.add_argument("--app-name", default="Le Commis")
    le_commis_bootstrap_parser.add_argument("--owner", default="fr-meyer")
    le_commis_bootstrap_parser.add_argument("--github-repo", help="Repository scope for the selected-repos install proposal.")
    le_commis_bootstrap_parser.add_argument("--dogfood-repo", help="Repository to use for the first Le Commis-authored PR proof.")
    le_commis_bootstrap_parser.add_argument(
        "--install-scope",
        choices=("selected-repos", "all-repos"),
        default="selected-repos",
    )
    le_commis_bootstrap_parser.add_argument(
        "--permission",
        action="append",
        default=[],
        help="GitHub App permission such as contents:write. Repeatable.",
    )
    le_commis_bootstrap_parser.add_argument(
        "--event",
        action="append",
        default=[],
        help="GitHub App webhook event such as issue_comment. Repeatable.",
    )
    le_commis_bootstrap_parser.add_argument("--webhook-url", help="Final HTTPS webhook URL; defaults to a blocked placeholder.")
    le_commis_bootstrap_parser.add_argument("--callback-url", help="Manifest callback URL; defaults to a blocked placeholder.")
    le_commis_bootstrap_parser.add_argument("--homepage-url", default="https://github.com/fr-meyer/speculoos")
    le_commis_bootstrap_parser.add_argument("--webhook-active", action="store_true")
    le_commis_bootstrap_parser.add_argument("--queue-root", default="state:speculoos-tourniquet/queue")
    le_commis_bootstrap_parser.add_argument("--budget-profile", default="private-low")
    le_commis_bootstrap_parser.add_argument("--service-user", default="openclaw")
    le_commis_bootstrap_parser.add_argument("--config-path", default="/etc/speculoos/le-commis-tourniquet.yaml")
    le_commis_bootstrap_parser.add_argument(
        "--app-id-secret-ref",
        default="secretref:openclaw/speculoos/le-commis/app-id",
        help="SecretRef name for the GitHub App ID; never pass the secret value.",
    )
    le_commis_bootstrap_parser.add_argument(
        "--installation-id-secret-ref",
        default="secretref:openclaw/speculoos/le-commis/installation-id",
        help="SecretRef name for the installation ID; never pass the secret value.",
    )
    le_commis_bootstrap_parser.add_argument(
        "--private-key-secret-ref",
        default="secretref:openclaw/speculoos/le-commis/private-key-pem",
        help="SecretRef name for the private key PEM; never pass the secret value.",
    )
    le_commis_bootstrap_parser.add_argument(
        "--webhook-secret-ref",
        default="secretref:openclaw/speculoos/le-commis/webhook-secret",
        help="SecretRef name for the GitHub webhook secret; never pass the secret value.",
    )
    le_commis_bootstrap_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    ruleset_parser = subparsers.add_parser(
        "ruleset",
        help="Plan GitHub ruleset or branch-protection requirements without applying them.",
    )
    ruleset_subparsers = ruleset_parser.add_subparsers(dest="ruleset_command")
    ruleset_plan_parser = ruleset_subparsers.add_parser(
        "plan",
        help="Emit a dry-run proposal for required review checks and conversation gates.",
    )
    add_common_repo_options(ruleset_plan_parser)
    ruleset_plan_parser.add_argument("--task", help="Task id for this ruleset planning report.")
    ruleset_plan_parser.add_argument("--branch", default="dev", help="Target branch pattern or branch name.")
    ruleset_plan_parser.add_argument(
        "--required-check",
        action="append",
        default=[],
        help="Required check name. Defaults to Mergeguez review if omitted.",
    )
    ruleset_plan_parser.add_argument("--require-conversation-resolution", action="store_true")
    ruleset_plan_parser.add_argument("--require-pr-review", action="store_true")
    ruleset_plan_parser.add_argument("--enforcement", choices=RULESET_ENFORCEMENTS, default="evaluate")
    ruleset_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    enchainements_parser = subparsers.add_parser(
        "enchainements",
        help="Plan reusable workflow command files without writing them.",
    )
    enchainements_subparsers = enchainements_parser.add_subparsers(dest="enchainements_command")
    enchainements_plan_parser = enchainements_subparsers.add_parser(
        "plan",
        help="Emit workflow-command layout, arguments, steps, and safety policy as a no-write proposal.",
    )
    add_common_repo_options(enchainements_plan_parser)
    enchainements_plan_parser.add_argument("--task", help="Task id for this workflow-command planning report.")
    enchainements_plan_parser.add_argument("--workflow-id", help="Workflow id under .speculoos/enchainements/.")
    enchainements_plan_parser.add_argument("--command-name", help="Reusable command name to propose.")
    enchainements_plan_parser.add_argument("--mode", choices=ENCHAINEMENTS_MODES, default="planning")
    enchainements_plan_parser.add_argument("--step", action="append", default=[], help="Workflow step. Repeatable.")
    enchainements_plan_parser.add_argument("--argument", action="append", default=[], help="Argument hint as name=description.")
    enchainements_plan_parser.add_argument("--next-step", action="append", default=[], help="Next-step suggestion. Repeatable.")
    enchainements_plan_parser.add_argument("--output-artifact", default="croquis")
    enchainements_plan_parser.add_argument("--boussole-profile", default="balanced")
    enchainements_plan_parser.add_argument("--requires-human-approval", action="store_true")
    enchainements_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_parser = subparsers.add_parser(
        "manege",
        help="Plan or prepare coordinated parallel worktree execution.",
    )
    manege_subparsers = manege_parser.add_subparsers(dest="manege_command")
    manege_plan_parser = manege_subparsers.add_parser(
        "plan",
        help="Emit lane, worktree, evidence, and merge-sequencing proposals without execution.",
    )
    add_common_repo_options(manege_plan_parser)
    manege_plan_parser.add_argument("--task", help="Task id for this parallel planning report.")
    manege_plan_parser.add_argument("--lane", action="append", default=[], help="Lane spec as id[:task[:branch]]. Repeatable.")
    manege_plan_parser.add_argument("--max-parallel", default="2")
    manege_plan_parser.add_argument("--branch-prefix", default="speculoos/manege")
    manege_plan_parser.add_argument(
        "--conflict-policy",
        choices=MANEGE_CONFLICT_POLICIES,
        default="isolate-and-compare",
    )
    manege_plan_parser.add_argument("--worktree-root", default="../worktrees")
    manege_plan_parser.add_argument("--budget-profile", default="balanced")
    manege_plan_parser.add_argument("--allow-dirty-source", action="store_true")
    manege_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_apply_parser = manege_subparsers.add_parser(
        "apply",
        help="Create isolated local lane worktrees and lane manifests after an explicit write gate.",
    )
    add_common_repo_options(manege_apply_parser)
    manege_apply_parser.add_argument("--task", help="Task id for this parallel apply report.")
    manege_apply_parser.add_argument("--lane", action="append", default=[], help="Lane spec as id[:task[:branch]]. Repeatable.")
    manege_apply_parser.add_argument("--max-parallel", default="2")
    manege_apply_parser.add_argument("--branch-prefix", default="speculoos/manege")
    manege_apply_parser.add_argument(
        "--conflict-policy",
        choices=MANEGE_CONFLICT_POLICIES,
        default="isolate-and-compare",
    )
    manege_apply_parser.add_argument("--worktree-root", default="../worktrees")
    manege_apply_parser.add_argument("--budget-profile", default="balanced")
    manege_apply_parser.add_argument("--allow-dirty-source", action="store_true")
    manege_apply_parser.add_argument("--confirm-apply", action="store_true", help="Actually create local worktrees and lane manifests.")
    manege_apply_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-apply.")
    manege_apply_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_run_parser = manege_subparsers.add_parser(
        "run",
        help="Run bounded local commands inside one prepared lane worktree and write lane evidence.",
    )
    add_common_repo_options(manege_run_parser)
    manege_run_parser.add_argument("--task", help="Task id for this lane run report.")
    manege_run_parser.add_argument("--lane-manifest", help="Repo-safe path to a lane-manifest.json produced by manege apply.")
    manege_run_parser.add_argument("--run-id", default="lane-run")
    manege_run_parser.add_argument("--command", dest="run_command", action="append", default=[], help="Argv-style local command. Repeatable.")
    manege_run_parser.add_argument("--compagnon", "--executor-profile", dest="compagnon", help="Optional Compagnon profile required for this lane run.")
    manege_run_parser.add_argument(
        "--compagnon-mode",
        choices=COMPAGNONNAGE_MODES,
        default="validation",
        help="Compagnonnage mode to require when --compagnon is supplied. Defaults to validation.",
    )
    manege_run_parser.add_argument("--boussole-profile", help="Optional Boussole profile compatibility check for the Compagnon.")
    manege_run_parser.add_argument("--compagnonnage-file", dest="config_file", help="Compagnonnage config file. Defaults to .speculoos/compagnonnage.yaml.")
    manege_run_parser.add_argument(
        "--require-compagnon-available",
        action="store_true",
        help="Run the no-execution Compagnonnage availability check and block unavailable adapters.",
    )
    manege_run_parser.add_argument("--timeout-seconds", default="120")
    manege_run_parser.add_argument("--max-output-bytes", default="12000")
    manege_run_parser.add_argument("--max-changed-files", default="100")
    manege_run_parser.add_argument("--confirm-run", action="store_true", help="Actually run local commands and write lane evidence.")
    manege_run_parser.add_argument("--dry-run", action="store_true", help="Force no-execution reporting even with --confirm-run.")
    manege_run_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_handoff_parser = manege_subparsers.add_parser(
        "handoff",
        help="Write sanitized non-local Compagnon handoff evidence for one prepared lane.",
    )
    add_common_repo_options(manege_handoff_parser)
    manege_handoff_parser.add_argument("--task", help="Task id for this lane handoff report.")
    manege_handoff_parser.add_argument("--lane-manifest", help="Repo-safe path to a lane-manifest.json produced by manege apply.")
    manege_handoff_parser.add_argument("--handoff-id", default="lane-handoff")
    manege_handoff_parser.add_argument("--compagnon", "--executor-profile", dest="compagnon", help="Compagnon profile required for this lane handoff.")
    manege_handoff_parser.add_argument(
        "--compagnon-mode",
        choices=COMPAGNONNAGE_MODES,
        default="implementation_handoff",
        help="Compagnonnage mode to require. Defaults to implementation_handoff.",
    )
    manege_handoff_parser.add_argument("--boussole-profile", help="Optional Boussole profile compatibility check for the Compagnon.")
    manege_handoff_parser.add_argument("--compagnonnage-file", dest="config_file", help="Compagnonnage config file. Defaults to .speculoos/compagnonnage.yaml.")
    manege_handoff_parser.add_argument("--objective", help="Single-line sanitized objective for the handoff.")
    manege_handoff_parser.add_argument("--context-ref", action="append", default=[], help="Reference to already-available context. Repeatable.")
    manege_handoff_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo-relative path the external worker may modify. Repeatable.",
    )
    manege_handoff_parser.add_argument("--validation", "--validation-command", action="append", default=[], dest="validations")
    manege_handoff_parser.add_argument("--expected-output", action="append", default=[], help="Expected handoff output or evidence item. Repeatable.")
    manege_handoff_parser.add_argument(
        "--require-compagnon-available",
        action="store_true",
        help="Run the no-execution Compagnonnage availability check and block unavailable adapters.",
    )
    manege_handoff_parser.add_argument("--max-changed-files", default="100")
    manege_handoff_parser.add_argument("--confirm-handoff", action="store_true", help="Actually write sanitized handoff evidence.")
    manege_handoff_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-handoff.")
    manege_handoff_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_worker_registry_parser = manege_subparsers.add_parser(
        "worker-registry",
        help="Summarize multiple private-session worker attempts into one Manège task-flow registry.",
    )
    add_common_repo_options(manege_worker_registry_parser)
    manege_worker_registry_parser.add_argument("--task", help="Task id for this worker registry evidence.")
    manege_worker_registry_parser.add_argument("--registry-id", default="lane-workers", help="Safe id for the worker registry evidence.")
    manege_worker_registry_parser.add_argument("--launch-evidence", action="append", default=[], help="Repo-safe path to a Manège launch-<id>.json file. Repeatable.")
    manege_worker_registry_parser.add_argument("--session-ref-evidence", action="append", default=[], help="Repo-safe path to a Manège session-<id>.json file. Repeatable.")
    manege_worker_registry_parser.add_argument("--worker-output-evidence", action="append", default=[], help="Repo-safe path to a Manège worker-<id>.json file. Repeatable.")
    manege_worker_registry_parser.add_argument("--run-evidence", action="append", default=[], help="Repo-safe path to a Manège run-<id>.json file. Repeatable.")
    manege_worker_registry_parser.add_argument("--confirm-registry", action="store_true", help="Actually write sanitized worker registry evidence.")
    manege_worker_registry_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-registry.")
    manege_worker_registry_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_handoff_gate_parser = manege_subparsers.add_parser(
        "handoff-gate",
        help="Authorize a follow-up Manège handoff from worker-registry evidence after terminal private sessions.",
    )
    add_common_repo_options(manege_handoff_gate_parser)
    manege_handoff_gate_parser.add_argument("--task", help="Task id for this lane handoff-gate report.")
    manege_handoff_gate_parser.add_argument("--worker-registry-evidence", help="Repo-safe path to a Manège worker-registry-<id>.json file.")
    manege_handoff_gate_parser.add_argument("--lane-manifest", help="Repo-safe path to a lane-manifest.json produced by manege apply.")
    manege_handoff_gate_parser.add_argument("--handoff-id", default="lane-handoff")
    manege_handoff_gate_parser.add_argument("--compagnon", "--executor-profile", dest="compagnon", help="Compagnon profile required for this follow-up handoff.")
    manege_handoff_gate_parser.add_argument(
        "--compagnon-mode",
        choices=COMPAGNONNAGE_MODES,
        default="implementation_handoff",
        help="Compagnonnage mode to require. Defaults to implementation_handoff.",
    )
    manege_handoff_gate_parser.add_argument("--boussole-profile", help="Optional Boussole profile compatibility check for the Compagnon.")
    manege_handoff_gate_parser.add_argument("--compagnonnage-file", dest="config_file", help="Compagnonnage config file. Defaults to .speculoos/compagnonnage.yaml.")
    manege_handoff_gate_parser.add_argument("--objective", help="Single-line sanitized objective for the follow-up handoff.")
    manege_handoff_gate_parser.add_argument("--context-ref", action="append", default=[], help="Reference to already-available context. Repeatable.")
    manege_handoff_gate_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Repo-relative path the external worker may modify. Repeatable.",
    )
    manege_handoff_gate_parser.add_argument("--validation", "--validation-command", action="append", default=[], dest="validations")
    manege_handoff_gate_parser.add_argument("--expected-output", action="append", default=[], help="Expected handoff output or evidence item. Repeatable.")
    manege_handoff_gate_parser.add_argument(
        "--require-compagnon-available",
        action="store_true",
        help="Run the no-execution Compagnonnage availability check and block unavailable adapters.",
    )
    manege_handoff_gate_parser.add_argument("--max-changed-files", default="100")
    manege_handoff_gate_parser.add_argument("--confirm-handoff-gate", action="store_true", help="Actually write sanitized follow-up handoff evidence.")
    manege_handoff_gate_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-handoff-gate.")
    manege_handoff_gate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_launch_parser = manege_subparsers.add_parser(
        "launch",
        help="Gate sanitized non-local Compagnon launch evidence from a prepared handoff.",
    )
    add_common_repo_options(manege_launch_parser)
    manege_launch_parser.add_argument("--task", help="Task id for this lane launch report.")
    manege_launch_parser.add_argument("--handoff-evidence", help="Repo-safe path to a Manège handoff-<id>.json file.")
    manege_launch_parser.add_argument("--launch-id", default="lane-launch")
    manege_launch_parser.add_argument("--expected-head-sha", help="Exact lane HEAD expected from the handoff evidence.")
    manege_launch_parser.add_argument("--compagnon", "--executor-profile", dest="compagnon", help="Compagnon profile required for launch.")
    manege_launch_parser.add_argument(
        "--compagnon-mode",
        choices=COMPAGNONNAGE_MODES,
        default="implementation_handoff",
        help="Compagnonnage mode to require. Defaults to implementation_handoff.",
    )
    manege_launch_parser.add_argument("--boussole-profile", help="Required Boussole profile for the launch gate.")
    manege_launch_parser.add_argument(
        "--runtime-step",
        choices=BOUSSOLE_STEPS,
        default="implementation_handoff",
        help="Boussole step checked when --boussole-evidence is supplied. Defaults to implementation_handoff.",
    )
    manege_launch_parser.add_argument("--boussole-evidence", dest="boussole_evidence_file", help="Sanitized Boussole runtime evidence JSON.")
    manege_launch_parser.add_argument("--boussole-file", dest="boussole_config_file", help="Boussole config file.")
    manege_launch_parser.add_argument("--compagnonnage-file", dest="config_file", help="Compagnonnage config file. Defaults to .speculoos/compagnonnage.yaml.")
    manege_launch_parser.add_argument(
        "--require-runtime-gate",
        action="store_true",
        help="Require the combined Boussole/Compagnonnage runtime gate before launch evidence writes.",
    )
    manege_launch_parser.add_argument(
        "--require-compagnon-available",
        action="store_true",
        help="Run no-execution Compagnonnage availability detection and block unavailable adapters.",
    )
    manege_launch_parser.add_argument("--max-changed-files", default="100")
    manege_launch_parser.add_argument("--confirm-launch", action="store_true", help="Actually write sanitized launch authorization evidence.")
    manege_launch_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-launch.")
    manege_launch_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_worker_output_parser = manege_subparsers.add_parser(
        "worker-output",
        help="Record sanitized runtime worker output evidence after launch authorization.",
    )
    add_common_repo_options(manege_worker_output_parser)
    manege_worker_output_parser.add_argument("--task", help="Task id for this worker output evidence.")
    manege_worker_output_parser.add_argument("--launch-evidence", help="Repo-safe path to a Manège launch-<id>.json file.")
    manege_worker_output_parser.add_argument("--worker-id", default="lane-worker")
    manege_worker_output_parser.add_argument("--backend", choices=MANEGE_RUNTIME_BACKENDS, help="Runtime backend expected by launch evidence.")
    manege_worker_output_parser.add_argument("--private-output-ref", help="Private worker transcript/output reference. Must use openclaw-private://.")
    manege_worker_output_parser.add_argument("--output-sha256", help="Optional SHA-256 digest for private worker output.")
    manege_worker_output_parser.add_argument("--result", choices=MANEGE_WORKER_RESULTS, default="completed")
    manege_worker_output_parser.add_argument("--summary", help="Single-line sanitized worker-output summary.")
    manege_worker_output_parser.add_argument("--expected-launch-head-sha", help="Exact launch HEAD recorded before the worker ran.")
    manege_worker_output_parser.add_argument("--expected-current-head-sha", help="Exact current lane HEAD after the worker ran.")
    manege_worker_output_parser.add_argument("--max-changed-files", default="100")
    manege_worker_output_parser.add_argument(
        "--role",
        choices=("code_model", "fix_model"),
        help="Require actual-model attestation for this role-bound Cursor worker output.",
    )
    manege_worker_output_parser.add_argument(
        "--model-evidence",
        help="Repo-contained current Cursor catalog evidence used for the requested selector.",
    )
    manege_worker_output_parser.add_argument(
        "--cursor-stream-json",
        help="Operator-local private Cursor stream-json path; the path and raw events are never committed.",
    )
    manege_worker_output_parser.add_argument(
        "--expected-cursor-session-id",
        help="Private Cursor session id captured from the launched runtime; compared but never committed.",
    )
    manege_worker_output_parser.add_argument("--runtime-invocation-evidence", help="Repo-safe invoke-<id>.json evidence binding this worker runtime.")
    manege_worker_output_parser.add_argument("--confirm-worker-output", action="store_true", help="Actually write sanitized worker output evidence.")
    manege_worker_output_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-worker-output.")
    manege_worker_output_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_runtime_adapter_parser = manege_subparsers.add_parser(
        "runtime-adapter",
        help="Apply an evidence-only private runtime adapter contract after launch authorization.",
    )
    add_common_repo_options(manege_runtime_adapter_parser)
    manege_runtime_adapter_parser.add_argument("--task", help="Task id for this runtime adapter evidence.")
    manege_runtime_adapter_parser.add_argument("--launch-evidence", help="Repo-safe path to a Manège launch-<id>.json file.")
    manege_runtime_adapter_parser.add_argument("--worker-id", default="lane-worker")
    manege_runtime_adapter_parser.add_argument(
        "--adapter",
        "--backend",
        dest="backend",
        choices=MANEGE_RUNTIME_BACKENDS,
        help="Evidence-only runtime adapter backend expected by launch evidence.",
    )
    manege_runtime_adapter_parser.add_argument("--private-output-ref", help="Private worker transcript/output reference. Must use openclaw-private://.")
    manege_runtime_adapter_parser.add_argument("--output-sha256", help="Optional SHA-256 digest for private worker output.")
    manege_runtime_adapter_parser.add_argument("--result", choices=MANEGE_WORKER_RESULTS, default="completed")
    manege_runtime_adapter_parser.add_argument("--summary", help="Single-line sanitized runtime-adapter summary.")
    manege_runtime_adapter_parser.add_argument("--expected-launch-head-sha", help="Exact launch HEAD recorded before the worker ran.")
    manege_runtime_adapter_parser.add_argument("--expected-current-head-sha", help="Exact current lane HEAD after the worker ran.")
    manege_runtime_adapter_parser.add_argument("--max-changed-files", default="100")
    manege_runtime_adapter_parser.add_argument(
        "--role",
        choices=("code_model", "fix_model"),
        help="Require actual-model attestation for this role-bound Cursor runtime adapter.",
    )
    manege_runtime_adapter_parser.add_argument(
        "--model-evidence",
        help="Repo-contained current Cursor catalog evidence used for the requested selector.",
    )
    manege_runtime_adapter_parser.add_argument(
        "--cursor-stream-json",
        help="Operator-local private Cursor stream-json path; the path and raw events are never committed.",
    )
    manege_runtime_adapter_parser.add_argument(
        "--expected-cursor-session-id",
        help="Private Cursor session id captured from the launched runtime; compared but never committed.",
    )
    manege_runtime_adapter_parser.add_argument("--runtime-invocation-evidence", help="Repo-safe invoke-<id>.json evidence binding this worker runtime.")
    manege_runtime_adapter_parser.add_argument("--confirm-runtime-adapter", action="store_true", help="Actually write sanitized worker output evidence.")
    manege_runtime_adapter_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-runtime-adapter.")
    manege_runtime_adapter_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_runtime_invoke_parser = manege_subparsers.add_parser(
        "runtime-invoke",
        help="Invoke an operator-local private runtime command from launch authorization evidence.",
    )
    add_common_repo_options(manege_runtime_invoke_parser)
    manege_runtime_invoke_parser.add_argument("--task", help="Task id for this runtime invocation evidence.")
    manege_runtime_invoke_parser.add_argument("--launch-evidence", help="Repo-safe path to a Manège launch-<id>.json file.")
    manege_runtime_invoke_parser.add_argument("--invoke-id", default="lane-invoke")
    manege_runtime_invoke_parser.add_argument(
        "--adapter",
        "--backend",
        dest="backend",
        choices=MANEGE_RUNTIME_BACKENDS,
        help="Private runtime adapter backend expected by launch evidence.",
    )
    manege_runtime_invoke_parser.add_argument(
        "--operator-command",
        help="Explicit argv-style local operator command. Parsed with shlex; shell expansion is not used.",
    )
    manege_runtime_invoke_parser.add_argument(
        "--command-profile",
        help=(
            "Backend-scoped private runtime command profile that generates a local launcher argv. "
            f"Supported: {', '.join(MANEGE_RUNTIME_COMMAND_PROFILES)}."
        ),
    )
    manege_runtime_invoke_parser.add_argument(
        "--profile-runner",
        help="Optional local private profile runner command prefix. Defaults to speculoos-runtime-profile.",
    )
    manege_runtime_invoke_parser.add_argument(
        "--check-profile-runner",
        action="store_true",
        help="Check local profile runner availability without executing it; raw runner paths are not reported.",
    )
    manege_runtime_invoke_parser.add_argument(
        "--profile-session-ref",
        help="Optional private session reference passed to the profile launcher. Must use openclaw-private://.",
    )
    manege_runtime_invoke_parser.add_argument("--operator-command-ref", help="Private reference for the operator command/runbook. Must use openclaw-private://.")
    manege_runtime_invoke_parser.add_argument("--private-output-ref", help="Private worker transcript/output reference. Must use openclaw-private://.")
    manege_runtime_invoke_parser.add_argument("--summary", help="Single-line sanitized runtime invocation summary.")
    manege_runtime_invoke_parser.add_argument("--expected-launch-head-sha", help="Exact launch HEAD before invocation.")
    manege_runtime_invoke_parser.add_argument("--expected-current-head-sha", help="Exact lane HEAD before invocation.")
    manege_runtime_invoke_parser.add_argument("--timeout-seconds", default="120")
    manege_runtime_invoke_parser.add_argument("--max-output-bytes", default="12000")
    manege_runtime_invoke_parser.add_argument("--max-changed-files", default="100")
    manege_runtime_invoke_parser.add_argument("--confirm-invoke", action="store_true", help="Actually run the operator command and write sanitized invocation evidence.")
    manege_runtime_invoke_parser.add_argument("--dry-run", action="store_true", help="Force no-execution reporting even with --confirm-invoke.")
    manege_runtime_invoke_parser.add_argument(
        "--role",
        choices=("code_model", "fix_model", "review_model"),
        help="Bind execution to the committed code/fix role contract; review_model is Mergeguez-only.",
    )
    manege_runtime_invoke_parser.add_argument("--session-backend", choices=("local-command", "tmux"))
    manege_runtime_invoke_parser.add_argument("--session-id")
    manege_runtime_invoke_parser.add_argument(
        "--model-evidence",
        help="Repo-contained relative JSON path proving the exact current non-Fast Cursor CLI catalog selector.",
    )
    manege_runtime_invoke_parser.add_argument(
        "--cursor-stream-json",
        help="New absolute operator-local private path that receives launched Cursor stream-json; never committed.",
    )
    manege_runtime_invoke_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_session_ref_parser = manege_subparsers.add_parser(
        "session-ref",
        help="Record or list sanitized private runtime session lifecycle references.",
    )
    add_common_repo_options(manege_session_ref_parser)
    manege_session_ref_parser.add_argument("--task", help="Task id for this private session reference evidence.")
    manege_session_ref_parser.add_argument(
        "--session-action",
        choices=MANEGE_SESSION_ACTIONS,
        default="create",
        help="Lifecycle action to record, or list to summarize existing session evidence.",
    )
    manege_session_ref_parser.add_argument("--launch-evidence", help="Repo-safe path to a Manège launch-<id>.json file.")
    manege_session_ref_parser.add_argument("--session-id", default="lane-session", help="Safe id for the private session reference.")
    manege_session_ref_parser.add_argument("--session-ref", help="Private session reference. Must use openclaw-private://.")
    manege_session_ref_parser.add_argument("--previous-session-ref-evidence", help="Optional previous session-<id>.json evidence for transition checks.")
    manege_session_ref_parser.add_argument("--session-ref-evidence", action="append", default=[], help="Session evidence to list when --session-action list is used. Repeatable.")
    manege_session_ref_parser.add_argument("--backend", choices=MANEGE_RUNTIME_BACKENDS, help="Private runtime backend expected by launch evidence.")
    manege_session_ref_parser.add_argument(
        "--command-profile",
        choices=MANEGE_RUNTIME_COMMAND_PROFILES,
        help="Backend-scoped command profile that owns the private session reference.",
    )
    manege_session_ref_parser.add_argument(
        "--reason-code",
        help="Safe reason code for failed, cancelled, or timeout states; required for fail, cancel, and timeout.",
    )
    manege_session_ref_parser.add_argument("--summary", help="Single-line sanitized session lifecycle summary.")
    manege_session_ref_parser.add_argument("--expected-launch-head-sha", help="Exact launch HEAD recorded before the session lifecycle event.")
    manege_session_ref_parser.add_argument("--timeout-seconds", default="120")
    manege_session_ref_parser.add_argument("--confirm-session-ref", action="store_true", help="Actually write sanitized session reference evidence.")
    manege_session_ref_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-session-ref.")
    manege_session_ref_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_admit_worker_parser = manege_subparsers.add_parser(
        "admit-worker",
        help="Admit reviewed private-ref worker output as lane run evidence.",
    )
    add_common_repo_options(manege_admit_worker_parser)
    manege_admit_worker_parser.add_argument("--task", help="Task id for this worker admission evidence.")
    manege_admit_worker_parser.add_argument("--worker-output-evidence", help="Repo-safe path to a Manège worker-<id>.json file.")
    manege_admit_worker_parser.add_argument("--session-ref-evidence", help="Optional repo-safe path to completed Manège session-<id>.json evidence.")
    manege_admit_worker_parser.add_argument("--admission-id", default="admitted-worker")
    manege_admit_worker_parser.add_argument("--expected-launch-head-sha", help="Exact launch HEAD recorded before the worker ran.")
    manege_admit_worker_parser.add_argument(
        "--expected-head-sha",
        "--expected-current-head-sha",
        dest="expected_current_head_sha",
        help="Exact current lane HEAD after the worker ran.",
    )
    manege_admit_worker_parser.add_argument("--max-changed-files", default="100")
    manege_admit_worker_parser.add_argument("--confirm-admission", action="store_true", help="Actually write admitted run evidence.")
    manege_admit_worker_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-admission.")
    manege_admit_worker_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_gate_parser = manege_subparsers.add_parser(
        "gate",
        help="Compare lane run evidence and block unsafe parallel integration.",
    )
    add_common_repo_options(manege_gate_parser)
    manege_gate_parser.add_argument("--task", help="Task id for this integration-gate report.")
    manege_gate_parser.add_argument("--run-evidence", action="append", default=[], help="Repo-safe path to a Manège run-<id>.json file. Repeatable.")
    manege_gate_parser.add_argument(
        "--conflict-policy",
        choices=MANEGE_CONFLICT_POLICIES,
        default="stop-on-overlap",
    )
    manege_gate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_sequence_parser = manege_subparsers.add_parser(
        "sequence",
        help="Plan controlled lane rebase and merge sequencing from lane run evidence without writes.",
    )
    add_common_repo_options(manege_sequence_parser)
    manege_sequence_parser.add_argument("--task", help="Task id for this lane sequencing report.")
    manege_sequence_parser.add_argument("--run-evidence", action="append", default=[], help="Repo-safe path to a Manège run-<id>.json file. Repeatable.")
    manege_sequence_parser.add_argument(
        "--conflict-policy",
        choices=MANEGE_CONFLICT_POLICIES,
        default="serialize",
    )
    manege_sequence_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_report_parser = manege_subparsers.add_parser(
        "report",
        help="Summarize accepted and rejected Manège lanes from run evidence without writes.",
    )
    add_common_repo_options(manege_report_parser)
    manege_report_parser.add_argument("--task", help="Task id for this lane integration report.")
    manege_report_parser.add_argument("--run-evidence", action="append", default=[], help="Repo-safe path to a Manège run-<id>.json file. Repeatable.")
    manege_report_parser.add_argument("--expected-base", help="Expected base branch. Defaults to --base.")
    manege_report_parser.add_argument(
        "--conflict-policy",
        choices=MANEGE_CONFLICT_POLICIES,
        default="serialize",
    )
    manege_report_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_rebase_parser = manege_subparsers.add_parser(
        "rebase",
        help="Rebase one local Manège lane after stale-base detection and invalidate old run/review evidence.",
    )
    add_common_repo_options(manege_rebase_parser)
    manege_rebase_parser.add_argument("--task", help="Task id for this lane rebase report.")
    manege_rebase_parser.add_argument("--run-evidence", action="append", default=[], help="Repo-safe path to exactly one Manège run-<id>.json file.")
    manege_rebase_parser.add_argument("--rebase-id", default="lane-rebase", help="Stable id for the rebase evidence file.")
    manege_rebase_parser.add_argument("--expected-base", help="Expected base branch. Defaults to --base.")
    manege_rebase_parser.add_argument("--expected-old-head-sha", help="Exact lane HEAD SHA before the local rebase.")
    manege_rebase_parser.add_argument("--max-output-bytes", default="12000")
    manege_rebase_parser.add_argument("--confirm-rebase", action="store_true", help="Actually run the local lane rebase and write rebase evidence.")
    manege_rebase_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-rebase.")
    manege_rebase_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_integrate_parser = manege_subparsers.add_parser(
        "integrate",
        help="Integrate one completed Manège lane through exact-head review and merge evidence.",
    )
    add_common_repo_options(manege_integrate_parser)
    manege_integrate_parser.add_argument("--task", help="Task id for this lane integration report.")
    manege_integrate_parser.add_argument("--run-evidence", action="append", default=[], help="Repo-safe path to exactly one Manège run-<id>.json file.")
    manege_integrate_parser.add_argument("--pr", help="GitHub pull request number for this lane.")
    manege_integrate_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    manege_integrate_parser.add_argument("--expected-head-branch", help="Expected PR head branch. Defaults to the lane branch.")
    manege_integrate_parser.add_argument("--expected-head-sha", help="Expected exact reviewed lane head SHA.")
    manege_integrate_parser.add_argument("--actor", default="mergeguez_dev_merge", help="Merge actor profile. Defaults to mergeguez_dev_merge.")
    manege_integrate_parser.add_argument("--merge-method", default="merge", choices=["merge"], help="GitHub merge method.")
    manege_integrate_parser.add_argument("--delete-branch", action="store_true", help="Require branch cleanup after merge.")
    manege_integrate_parser.add_argument("--broker-command", default="mergeguez", help="Broker command for live PR reads and writes.")
    manege_integrate_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    manege_integrate_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its Project-enabled token profile when available.",
    )
    manege_integrate_parser.add_argument("--self-review-artifact", action="append", default=[], help="Optional emergency fallback self-review artifact.")
    manege_integrate_parser.add_argument("--expected-actor-login", help="Expected GitHub login for the merge actor.")
    manege_integrate_parser.add_argument("--evidence-dir", default="tmp/speculoos/manege-integration", help="Repo-safe directory for sanitized merge evidence.")
    manege_integrate_parser.add_argument("--confirm-merge", action="store_true", help="Actually run brokered auto-merge execution.")
    manege_integrate_parser.add_argument("--confirm-branch-cleanup", action="store_true", help="Actually run brokered branch cleanup after merge.")
    manege_integrate_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-merge.")
    manege_integrate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_status_parser = manege_subparsers.add_parser(
        "status",
        help="Inspect prepared Manège lane worktrees from lane manifests without writes.",
    )
    add_common_repo_options(manege_status_parser)
    manege_status_parser.add_argument("--task", help="Task id for this lifecycle status report.")
    manege_status_parser.add_argument("--lane-manifest", action="append", default=[], help="Repo-safe path to a lane-manifest.json produced by manege apply. Repeatable.")
    manege_status_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    manege_teardown_parser = manege_subparsers.add_parser(
        "teardown",
        help="Remove local Manège lane worktrees after an explicit teardown gate.",
    )
    add_common_repo_options(manege_teardown_parser)
    manege_teardown_parser.add_argument("--task", help="Task id for this lifecycle teardown report.")
    manege_teardown_parser.add_argument("--lane-manifest", action="append", default=[], help="Repo-safe path to a lane-manifest.json produced by manege apply. Repeatable.")
    manege_teardown_parser.add_argument("--confirm-teardown", action="store_true", help="Actually remove local lane worktrees.")
    manege_teardown_parser.add_argument("--dry-run", action="store_true", help="Force no-write reporting even with --confirm-teardown.")
    manege_teardown_parser.add_argument("--allow-dirty-worktree", action="store_true", help="Allow removing a worktree with non-evidence local changes.")
    manege_teardown_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    publish_check_parser = subparsers.add_parser(
        "publish-check",
        help="Check PR publish wording, changed files, and safety boundary.",
    )
    add_common_repo_options(publish_check_parser)
    publish_check_parser.add_argument("--task", help="Task id.")
    publish_check_parser.add_argument("--pr-body", help="Path to the proposed PR body markdown.")
    publish_check_parser.add_argument("--commit-message", help="Path to the proposed commit message text.")
    publish_check_parser.add_argument(
        "--policy",
        default=".speculoos/publish-policy.yaml",
        help="Path to the publish policy YAML. Defaults to .speculoos/publish-policy.yaml.",
    )
    publish_check_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    publish_review_parser = subparsers.add_parser(
        "publish-review",
        help="Push a branch, create or select a PR, request Mergeguez review, and reread exact-head state fail-closed.",
    )
    add_common_repo_options(publish_review_parser)
    publish_review_parser.add_argument("--task", help="Task id.")
    publish_review_parser.add_argument("--branch", help="Branch to push and review. Defaults to the checked-out branch.")
    publish_review_parser.add_argument("--pr", help="Existing PR number or URL. Omit to create the PR.")
    publish_review_parser.add_argument("--title", help="PR title when creating a PR.")
    publish_review_parser.add_argument("--pr-body", help="Path to the proposed PR body markdown.")
    publish_review_parser.add_argument("--commit-message", help="Path to the proposed commit message text.")
    publish_review_parser.add_argument(
        "--policy",
        default=".speculoos/publish-policy.yaml",
        help="Path to the publish policy YAML. Defaults to .speculoos/publish-policy.yaml.",
    )
    publish_review_parser.add_argument("--expected-head-sha", help="Expected branch head SHA. Defaults to the local branch head.")
    publish_review_parser.add_argument("--broker-command", default=default_broker_command(), help="Broker command to use.")
    publish_review_parser.add_argument("--broker-repo", help="Broker repository alias.")
    publish_review_parser.add_argument("--broker-with-project-token", action="store_true")
    publish_review_parser.add_argument("--as-user", action="store_true", help="Create the PR through the user-authored broker lane.")
    publish_review_parser.add_argument("--expected-user-login", help="Expected user login when using --as-user.")
    publish_review_parser.add_argument("--force-with-lease", action="store_true", help="Push with brokered --force-with-lease.")
    publish_review_parser.add_argument("--force-review-request", action="store_true", help="Request review even when current clean evidence exists.")
    publish_review_parser.add_argument("--confirm-publish", action="store_true", help="Actually push/create/select the PR through the broker.")
    publish_review_parser.add_argument("--confirm-request-review", action="store_true", help="Actually request Mergeguez review.")
    publish_review_parser.add_argument("--dry-run", action="store_true", help="Plan without branch push, PR creation, or review request.")
    publish_review_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    publish_rereview_plan_parser = subparsers.add_parser(
        "publish-rereview-plan",
        help="Plan a guarded publish-and-re-review cycle from mocked broker receipts without writes.",
    )
    add_common_repo_options(publish_rereview_plan_parser)
    publish_rereview_plan_parser.add_argument("--branch", help="Expected PR head branch.")
    publish_rereview_plan_parser.add_argument("--pr", help="Expected pull request number.")
    publish_rereview_plan_parser.add_argument("--expected-old-head-sha", help="Expected exact pre-publication head SHA.")
    publish_rereview_plan_parser.add_argument("--pre-state", required=True, help="Mocked pre-publication broker PR-state JSON.")
    publish_rereview_plan_parser.add_argument("--publication-receipt", required=True, help="Mocked guarded-publication receipt JSON.")
    publish_rereview_plan_parser.add_argument("--review-request-receipt", required=True, help="Mocked exact-head review-request receipt JSON.")
    publish_rereview_plan_parser.add_argument("--post-state", required=True, help="Mocked post-request broker PR-state JSON.")
    publish_rereview_plan_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    start_parser = subparsers.add_parser("start", help="Plan a task start without writing.")
    add_common_repo_options(start_parser)
    start_parser.add_argument("--task")
    start_parser.add_argument("--branch")
    start_parser.add_argument("--title")
    start_parser.add_argument("--summary")
    start_parser.add_argument("--acceptance", action="append", default=[])
    start_parser.add_argument("--write-path", "--allowed-path", action="append", default=[], dest="write_paths")
    start_parser.add_argument("--validation", "--validation-command", action="append", default=[], dest="validations")
    start_parser.add_argument("--executor")
    start_parser.add_argument("--branch-plan")
    start_parser.add_argument("--private-data-scan")
    start_parser.add_argument("--publish-authority")
    start_parser.add_argument("--dry-run", action="store_true")
    start_parser.add_argument("--json", action="store_true")

    cockpit_parser = subparsers.add_parser("cockpit-plan", help="Plan a bounded cockpit/executor run without writing.")
    add_common_repo_options(cockpit_parser)
    cockpit_parser.add_argument("--task")
    cockpit_parser.add_argument("--branch")
    cockpit_parser.add_argument("--title")
    cockpit_parser.add_argument("--executor")
    cockpit_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Path the future executor may modify. Repeat for multiple paths.",
    )
    cockpit_parser.add_argument("--evidence-dir", "--evidence-folder", help="Private evidence directory for executor output.")
    cockpit_parser.add_argument("--validation", "--validation-command", action="append", default=[], dest="validations")
    cockpit_parser.add_argument("--timeout-seconds", help="Hard timeout for the future bounded worker run.")
    cockpit_parser.add_argument(
        "--merge-approval",
        help="Required merge approval policy. Current cockpit lane expects strict-user-api.",
    )
    cockpit_parser.add_argument("--dry-run", action="store_true")
    cockpit_parser.add_argument("--json", action="store_true")

    cockpit_run_parser = subparsers.add_parser("cockpit-run", help="Run one bounded executor adapter and capture evidence.")
    add_common_repo_options(cockpit_run_parser)
    cockpit_run_parser.add_argument("--task")
    cockpit_run_parser.add_argument("--executor", choices=("local-command",), help="Executor adapter. First adapter: local-command.")
    cockpit_run_parser.add_argument(
        "--command",
        dest="worker_command",
        help="Explicit argv-style command to run. Parsed with shlex; shell expansion is not used.",
    )
    cockpit_run_parser.add_argument(
        "--allowed-path",
        "--write-path",
        action="append",
        default=[],
        dest="allowed_paths",
        help="Path the worker may modify. Repeat for multiple paths.",
    )
    cockpit_run_parser.add_argument("--evidence-dir", "--evidence-folder", help="Private evidence directory for executor output.")
    cockpit_run_parser.add_argument(
        "--run-id",
        help="Optional unique lowercase run-id slug. Generated when omitted; an existing run-id is never overwritten.",
    )
    cockpit_run_parser.add_argument(
        "--resume-from-run",
        help="Prior resumable run id under the same evidence root. Starts a fresh rerun with validated lineage.",
    )
    cockpit_run_parser.add_argument("--timeout-seconds", help="Hard timeout for the bounded worker run.")
    cockpit_run_parser.add_argument("--json", action="store_true")

    surface_parser = subparsers.add_parser("surface-sync", help="Plan or sync surface consistency checks.")
    add_common_repo_options(surface_parser)
    surface_parser.add_argument("--task")
    surface_parser.add_argument("--issue")
    surface_parser.add_argument("--pr")
    surface_parser.add_argument("--project-item")
    surface_parser.add_argument("--vibe-task")
    surface_parser.add_argument("--github-project-number", help="GitHub ProjectV2 number. Defaults from surfaces/github.yaml.")
    surface_parser.add_argument("--github-project-status", help="Status to set when adding the ProjectV2 item.")
    surface_parser.add_argument("--merge-commit", help="Merged PR commit SHA for repo-local closeout metadata.")
    surface_parser.add_argument(
        "--github-issue-state",
        choices=("open", "closed"),
        help="Observed linked GitHub issue state for repo-local closeout metadata.",
    )
    surface_parser.add_argument(
        "--sync-github-project",
        action="store_true",
        help="Add recorded/supplied issue or PR to the GitHub Project through the host-side broker.",
    )
    surface_parser.add_argument(
        "--close-merged-task",
        action="store_true",
        help="Clear repo-local active task metadata when merged PR, Done Project, and closed issue evidence is supplied.",
    )
    surface_parser.add_argument(
        "--project-item-unavailable",
        action="store_true",
        help=(
            "Allow --close-merged-task to record a deliberate no-Project-item closeout "
            "when ProjectV2 writes/readback are out of scope."
        ),
    )
    surface_parser.add_argument(
        "--broker-command",
        default=default_broker_command(),
        help="Broker command for ProjectV2 sync. Defaults to the OpenClaw host-side wrapper when present.",
    )
    surface_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    surface_parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write repo-local closeout metadata. Without this flag, closeout sync is a dry-run.",
    )
    surface_parser.add_argument("--dry-run", action="store_true")
    surface_parser.add_argument("--json", action="store_true")

    pr_sync_parser = subparsers.add_parser(
        "pr-sync",
        help="Sync already-open PR and Project metadata back into repo-local Speculoos files.",
    )
    add_common_repo_options(pr_sync_parser)
    pr_sync_parser.add_argument("--task", help="Speculoos task id.")
    pr_sync_parser.add_argument("--pr", help="GitHub pull request number.")
    pr_sync_parser.add_argument("--branch", help="Expected PR head branch.")
    pr_sync_parser.add_argument("--head-sha", help="Optional expected 40-character PR head SHA.")
    pr_sync_parser.add_argument("--project-item", help="GitHub Project item id, if already known.")
    pr_sync_parser.add_argument("--github-project-number", help="GitHub ProjectV2 number. Defaults from surfaces/github.yaml.")
    pr_sync_parser.add_argument("--github-project-status", help="Project status to record or request.")
    pr_sync_parser.add_argument(
        "--sync-github-project",
        action="store_true",
        help="Add the PR to the GitHub Project through the host-side broker before writing metadata.",
    )
    pr_sync_parser.add_argument(
        "--broker-command",
        default=default_broker_command(),
        help="Broker command for ProjectV2 sync. Defaults to the OpenClaw host-side wrapper when present.",
    )
    pr_sync_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    pr_sync_parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write repo-local metadata. Without this flag, only prints the plan.",
    )
    pr_sync_parser.add_argument("--dry-run", action="store_true")
    pr_sync_parser.add_argument("--json", action="store_true")

    close_parser = subparsers.add_parser("close", help="Plan post-merge closure or brokered issue closeout.")
    add_common_repo_options(close_parser)
    close_parser.add_argument("--task")
    close_parser.add_argument("--issue")
    close_parser.add_argument("--pr")
    close_parser.add_argument("--project-item")
    close_parser.add_argument("--vibe-task")
    close_parser.add_argument(
        "--sync-github-issue",
        action="store_true",
        help="Close/update the recorded issue through the host-side broker.",
    )
    close_parser.add_argument("--github-issue-state", default="closed", choices=("open", "closed"))
    close_parser.add_argument(
        "--github-issue-state-reason",
        default="completed",
        help="State reason passed to the broker when closing an issue.",
    )
    close_parser.add_argument(
        "--broker-command",
        default=default_broker_command(),
        help="Broker command for issue closeout. Defaults to the OpenClaw host-side wrapper when present.",
    )
    close_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    close_parser.add_argument("--dry-run", action="store_true")
    close_parser.add_argument("--json", action="store_true")

    debrief_parser = subparsers.add_parser("debrief", help="Plan a post-loop debrief without writing.")
    add_common_repo_options(debrief_parser)
    debrief_parser.add_argument("--task")
    debrief_parser.add_argument("--issue")
    debrief_parser.add_argument("--pr")
    debrief_parser.add_argument("--project-item")
    debrief_parser.add_argument("--vibe-task")
    debrief_parser.add_argument("--dry-run", action="store_true")
    debrief_parser.add_argument("--json", action="store_true")

    release_parser = subparsers.add_parser("release-plan", help="Plan a release promotion without writing.")
    add_common_repo_options(release_parser)
    release_parser.add_argument("--release-tag")
    release_parser.add_argument("--release-source-branch", default="dev")
    release_parser.add_argument("--release-target-branch", default="main")
    release_parser.add_argument("--previous-tag")
    release_parser.add_argument("--version-policy", default="SemVer")
    release_parser.add_argument("--release-notes-source", default="RELEASE_NOTES.md")
    release_parser.add_argument("--dry-run", action="store_true")
    release_parser.add_argument("--json", action="store_true")

    release_evidence_parser = subparsers.add_parser(
        "release-evidence",
        help="Capture local annotated release tag object and target evidence.",
    )
    add_common_repo_options(release_evidence_parser)
    release_evidence_parser.add_argument("--release-tag")
    release_evidence_parser.add_argument("--expected-target", help="Expected release target commit SHA.")
    release_evidence_parser.add_argument(
        "--broker-command",
        help="Optional broker executable for read-only release dry-run evidence.",
    )
    release_evidence_parser.add_argument(
        "--broker-repo",
        help="Broker repository alias. Defaults from repo slug/path when broker mode is enabled.",
    )
    release_evidence_parser.add_argument("--output", help="Optional local JSON output path.")
    release_evidence_parser.add_argument("--json", action="store_true")

    actors_parser = subparsers.add_parser("actors", help="Inspect and choose actor profiles without writing.")
    add_common_repo_options(actors_parser)
    actors_parser.add_argument("action", nargs="?", choices=("list", "show", "select"), default="list")
    actors_parser.add_argument("--role", help="Actor role to select, such as merge_actor.")
    actors_parser.add_argument("--profile", help="Actor profile name, such as user_api.")
    actors_parser.add_argument("--dry-run", action="store_true")
    actors_parser.add_argument("--json", action="store_true")

    auth_parser = subparsers.add_parser("auth", help="Inspect auth lane status without credential lookup.")
    add_common_repo_options(auth_parser)
    auth_parser.add_argument("auth_action", nargs="?", choices=("status",), default="status")
    auth_parser.add_argument("--role", default="merge_actor", help="Actor role to inspect. Defaults to merge_actor.")
    auth_parser.add_argument("--actor", help="Actor profile name. Defaults from .speculoos/actors.json.")
    auth_parser.add_argument("--broker-command", default="mergeguez", help="Future broker command shape to report.")
    auth_parser.add_argument("--broker-repo", help="Future broker repository alias shape to report.")
    auth_parser.add_argument(
        "--broker-status-check",
        action="store_true",
        help="Call broker user-token-status read-only and report sanitized user_api availability.",
    )
    auth_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    merge_plan_parser = subparsers.add_parser("merge-plan", help="Plan a PR merge without writing.")
    add_common_repo_options(merge_plan_parser)
    merge_plan_parser.add_argument("--task", help="Speculoos task id containing post_merge_expected metadata.")
    merge_plan_parser.add_argument("--pr", help="GitHub pull request number.")
    merge_plan_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    merge_plan_parser.add_argument("--actor", help="Merge actor profile. Defaults to defaults.merge_actor.")
    merge_plan_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    merge_plan_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    merge_plan_parser.add_argument("--merge-method", choices=("merge", "squash", "rebase"), default="merge")
    merge_plan_parser.add_argument(
        "--delete-branch",
        action="store_true",
        help="Plan for the PR head branch to be deleted after merge.",
    )
    merge_plan_parser.add_argument("--live-check", action="store_true", help="Read live PR state through the broker.")
    merge_plan_parser.add_argument(
        "--self-review-artifact",
        action="append",
        default=[],
        help="Path to ignored self-managed reviewer artifact JSON. Repeat for multiple artifacts.",
    )
    merge_plan_parser.add_argument("--broker-command", default="mergeguez", help="Broker command for live PR reads.")
    merge_plan_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    merge_plan_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    merge_plan_parser.add_argument("--dry-run", action="store_true")
    merge_plan_parser.add_argument("--json", action="store_true")

    merge_execute_parser = subparsers.add_parser(
        "merge-execute",
        aliases=["merge"],
        help="Execute a user_api PR merge after live checks and exact approval.",
    )
    add_common_repo_options(merge_execute_parser)
    merge_execute_parser.add_argument("--task", help="Speculoos task id containing post_merge_expected metadata.")
    merge_execute_parser.add_argument("--pr", help="GitHub pull request number.")
    merge_execute_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    merge_execute_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    merge_execute_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    merge_execute_parser.add_argument("--actor", default="user_api", help="Merge actor profile. Defaults to user_api.")
    merge_execute_parser.add_argument("--expected-user-login", default="fr-meyer")
    merge_execute_parser.add_argument("--merge-method", choices=("merge", "squash", "rebase"), default="merge")
    merge_execute_parser.add_argument("--approval", help="Exact approval phrase emitted by a blocked dry-run.")
    merge_execute_parser.add_argument("--release-pr", action="store_true", help="Use the release promotion broker command.")
    merge_execute_parser.add_argument("--delete-branch", action="store_true")
    merge_execute_parser.add_argument(
        "--self-review-artifact",
        action="append",
        default=[],
        help="Path to ignored self-managed reviewer artifact JSON. Repeat for multiple artifacts.",
    )
    merge_execute_parser.add_argument("--broker-command", default="mergeguez", help="Broker command for live reads and merge.")
    merge_execute_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    merge_execute_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    merge_execute_parser.add_argument("--evidence-file", help="Write sanitized merge evidence JSON.")
    post_merge_metadata_group = merge_execute_parser.add_mutually_exclusive_group()
    post_merge_metadata_group.add_argument(
        "--post-merge-metadata-commit",
        dest="post_merge_metadata_commit",
        action="store_true",
        default=None,
        help=(
            "After verified post-merge readback, create a local .speculoos-only metadata commit "
            "only when the base branch is exactly at the merge commit."
        ),
    )
    post_merge_metadata_group.add_argument(
        "--no-post-merge-metadata-commit",
        dest="post_merge_metadata_commit",
        action="store_false",
        help="Disable the default post-merge metadata commit for tasks with post_merge_expected.",
    )
    merge_execute_parser.add_argument("--post-merge-commit-message", help="Commit message for the metadata commit.")
    merge_execute_parser.add_argument("--dry-run", action="store_true")
    merge_execute_parser.add_argument("--json", action="store_true")

    auto_merge_execute_parser = subparsers.add_parser(
        "auto-merge-execute",
        help="Execute a policy-gated mergeguez_dev_merge PR merge after live checks.",
    )
    add_common_repo_options(auto_merge_execute_parser)
    auto_merge_execute_parser.add_argument("--pr", help="GitHub pull request number.")
    auto_merge_execute_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    auto_merge_execute_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    auto_merge_execute_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    auto_merge_execute_parser.add_argument(
        "--actor",
        default="mergeguez_dev_merge",
        help="Auto-merge actor profile. Defaults to mergeguez_dev_merge.",
    )
    auto_merge_execute_parser.add_argument("--expected-actor-login", help="Expected post-merge GitHub actor login.")
    auto_merge_execute_parser.add_argument("--merge-method", choices=("merge", "squash", "rebase"), default="merge")
    auto_merge_execute_parser.add_argument(
        "--self-review-artifact",
        action="append",
        default=[],
        help="Path to ignored self-managed reviewer artifact JSON. Repeat for multiple artifacts.",
    )
    auto_merge_execute_parser.add_argument(
        "--broker-command",
        default="mergeguez",
        help="Broker command for live reads and app merge.",
    )
    auto_merge_execute_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    auto_merge_execute_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    auto_merge_execute_parser.add_argument("--evidence-file", help="Write sanitized merge evidence JSON.")
    auto_merge_execute_parser.add_argument(
        "--confirm-auto-merge",
        action="store_true",
        help="Perform the brokered app merge when all auto_merge gates pass.",
    )
    auto_merge_execute_parser.add_argument("--json", action="store_true")

    branch_cleanup_execute_parser = subparsers.add_parser(
        "branch-cleanup-execute",
        help="Execute policy-gated cleanup of an already-merged PR head branch.",
    )
    add_common_repo_options(branch_cleanup_execute_parser)
    branch_cleanup_execute_parser.add_argument("--pr", help="GitHub pull request number.")
    branch_cleanup_execute_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    branch_cleanup_execute_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    branch_cleanup_execute_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    branch_cleanup_execute_parser.add_argument(
        "--actor",
        default="mergeguez_dev_merge",
        help="Cleanup policy actor profile. Defaults to mergeguez_dev_merge.",
    )
    branch_cleanup_execute_parser.add_argument(
        "--self-review-artifact",
        action="append",
        default=[],
        help="Path to ignored self-managed reviewer artifact JSON. Repeat for multiple artifacts.",
    )
    branch_cleanup_execute_parser.add_argument(
        "--broker-command",
        default="mergeguez",
        help="Broker command for live reads and branch cleanup.",
    )
    branch_cleanup_execute_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    branch_cleanup_execute_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    branch_cleanup_execute_parser.add_argument("--evidence-file", help="Write sanitized cleanup evidence JSON.")
    branch_cleanup_execute_parser.add_argument(
        "--confirm-branch-cleanup",
        action="store_true",
        help="Delete the merged PR head branch when all cleanup gates pass.",
    )
    branch_cleanup_execute_parser.add_argument("--json", action="store_true")

    review_evidence_parser = subparsers.add_parser(
        "review-evidence",
        help="Report normalized local review evidence readiness.",
    )
    add_common_repo_options(review_evidence_parser)
    review_evidence_parser.add_argument("--pr", help="GitHub pull request number.")
    review_evidence_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    review_evidence_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    review_evidence_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    review_evidence_parser.add_argument("--live-check", action="store_true", help="Read live PR state through the broker.")
    review_evidence_parser.add_argument("--broker-command", default="mergeguez", help="Broker command for live PR reads.")
    review_evidence_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    review_evidence_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    review_evidence_parser.add_argument(
        "--self-review-artifact",
        action="append",
        default=[],
        help="Path to ignored self-managed reviewer artifact JSON. Repeat for multiple artifacts.",
    )
    review_evidence_parser.add_argument("--json", action="store_true")

    self_review_parser = subparsers.add_parser(
        "self-review-evidence",
        help="Validate a self-managed PR-review artifact for review evidence.",
    )
    add_common_repo_options(self_review_parser)
    self_review_parser.add_argument("--artifact", help="Path to self-managed reviewer artifact JSON.")
    self_review_parser.add_argument("--expected-head-sha", help="Expected 40-character reviewed PR head SHA.")
    self_review_parser.add_argument("--json", action="store_true")

    review_trigger_parser = subparsers.add_parser(
        "review-trigger",
        help="Legacy reviewer trigger placeholder; active legacy triggers are disabled.",
    )
    add_common_repo_options(review_trigger_parser)
    review_trigger_parser.add_argument("--method", choices=("dispatch", "comment"), default="dispatch")
    review_trigger_parser.add_argument("--pr", help="GitHub pull request number.")
    review_trigger_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    review_trigger_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    review_trigger_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    review_trigger_parser.add_argument("--ref", help="Workflow dispatch ref. Defaults to expected base.")
    review_trigger_parser.add_argument("--broker-command", default="mergeguez", help="Broker command for live PR reads.")
    review_trigger_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    review_trigger_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    review_trigger_parser.add_argument("--force", action="store_true", help="Trigger even if reviewer evidence is current.")
    review_trigger_parser.add_argument("--confirm-trigger", action="store_true", help="Perform the live reviewer trigger.")
    review_trigger_parser.add_argument("--dry-run", action="store_true")
    review_trigger_parser.add_argument("--json", action="store_true")

    request_review_parser = subparsers.add_parser(
        "request-review",
        help="Request exact-head Mergeguez PR review through the approved broker path.",
    )
    add_common_repo_options(request_review_parser)
    request_review_parser.add_argument("--reviewer", choices=("mergeguez",), default="mergeguez")
    request_review_parser.add_argument("--pr", help="GitHub pull request number.")
    request_review_parser.add_argument("--expected-head-sha", help="Expected 40-character PR head commit SHA.")
    request_review_parser.add_argument("--expected-base", help="Expected PR base branch. Defaults to --base.")
    request_review_parser.add_argument("--expected-head-branch", help="Expected PR head branch.")
    request_review_parser.add_argument("--broker-command", default="mergeguez", help="Broker command for live PR reads.")
    request_review_parser.add_argument("--broker-repo", help="Broker repository alias. Defaults from repo slug/path.")
    request_review_parser.add_argument(
        "--broker-with-project-token",
        action="store_true",
        help="Ask the broker to use its project-scope token for read-only checks.",
    )
    request_review_parser.add_argument("--force", action="store_true", help="Request even if reviewer evidence is current.")
    request_review_parser.add_argument("--confirm-request", action="store_true", help="Perform the live review request.")
    request_review_parser.add_argument("--dry-run", action="store_true")
    request_review_parser.add_argument("--json", action="store_true")

    simplicity_parser = subparsers.add_parser(
        "simplicity-check",
        help="Report optional Ponytail-style over-engineering evidence.",
    )
    add_common_repo_options(simplicity_parser)
    simplicity_parser.add_argument(
        "--ponytail-review-file",
        help="Path to saved /ponytail-review output. Omit to report native Ponytail evidence as unavailable.",
    )
    simplicity_parser.add_argument("--json", action="store_true")

    closeout_evidence_parser = subparsers.add_parser(
        "closeout-evidence",
        help="Aggregate post-merge closeout evidence without remote writes.",
    )
    add_common_repo_options(closeout_evidence_parser)
    closeout_evidence_parser.add_argument("--task")
    closeout_evidence_parser.add_argument("--pr", help="Merged GitHub pull request number.")
    closeout_evidence_parser.add_argument("--merge-commit", help="Expected merge commit SHA.")
    closeout_evidence_parser.add_argument("--merge-evidence", help="Path to merge-execute evidence JSON.")
    closeout_evidence_parser.add_argument(
        "--run-evidence",
        action="append",
        default=[],
        help="Path to cockpit-run evidence JSON. Repeat for multiple runs.",
    )
    closeout_evidence_parser.add_argument(
        "--metadata-only",
        action="store_true",
        help="Allow closeout without run evidence for metadata-only PRs.",
    )
    closeout_evidence_parser.add_argument(
        "--changed-path",
        action="append",
        default=[],
        dest="changed_paths",
        help="Path changed by the PR. Repeat for multiple paths.",
    )
    closeout_evidence_parser.add_argument(
        "--validation",
        "--validation-command",
        action="append",
        default=[],
        dest="validations",
        help="Validation command/result summary to record.",
    )
    closeout_evidence_parser.add_argument("--reviewer", default="mergeguez_review")
    closeout_evidence_parser.add_argument("--review-status")
    closeout_evidence_parser.add_argument("--review-summary")
    closeout_evidence_parser.add_argument("--review-evidence-ref")
    closeout_evidence_parser.add_argument("--project-item")
    closeout_evidence_parser.add_argument("--project-status")
    closeout_evidence_parser.add_argument("--local-branch-deleted", action="store_true")
    closeout_evidence_parser.add_argument("--remote-branch-deleted", action="store_true")
    closeout_evidence_parser.add_argument("--output", help="Optional local JSON output path.")
    closeout_evidence_parser.add_argument("--json", action="store_true")

    plancha_parser = subparsers.add_parser(
        "plancha-status",
        help="Report read-only local Vibe/Plancha surface status.",
    )
    add_common_repo_options(plancha_parser)
    plancha_parser.add_argument(
        "--db",
        help="Path to the local Vibe SQLite database. Defaults to ~/.local/share/vibe-kanban/db.v2.sqlite.",
    )
    plancha_parser.add_argument(
        "--repo-path",
        help="Repository path to match against Vibe repos.path. Defaults to the current repo root.",
    )
    plancha_parser.add_argument(
        "--project-name",
        help="Exact local Vibe project name to inspect when repo path mapping is not available.",
    )
    plancha_parser.add_argument(
        "--service-url",
        default=DEFAULT_SERVICE_URL,
        help=f"Local Vibe service URL to probe. Defaults to {DEFAULT_SERVICE_URL}.",
    )
    plancha_parser.add_argument(
        "--no-service-probe",
        action="store_true",
        help="Skip local HTTP probing and read only the SQLite state.",
    )
    plancha_parser.add_argument(
        "--operator-only",
        action="store_true",
        help="Print only the concise operator summary in text mode.",
    )
    plancha_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    plancha_task_parser = subparsers.add_parser(
        "plancha-task",
        help="Plan local Vibe/Plancha task mapping without writing.",
    )
    add_common_repo_options(plancha_task_parser)
    plancha_task_parser.add_argument("--task", help="Speculoos task id.")
    plancha_task_parser.add_argument("--title", help="Local task title.")
    plancha_task_parser.add_argument("--summary", help="Optional local task summary.")
    plancha_task_parser.add_argument("--branch", help="Planned work branch.")
    plancha_task_parser.add_argument(
        "--status",
        default="todo",
        choices=("todo", "inprogress", "inreview", "done", "cancelled"),
        help="Planned local Vibe task status.",
    )
    plancha_task_parser.add_argument("--issue", help="Linked GitHub issue number.")
    plancha_task_parser.add_argument("--pr", help="Linked GitHub pull request number.")
    plancha_task_parser.add_argument("--project-item", help="Linked GitHub Project item id.")
    plancha_task_parser.add_argument("--vibe-task", help="Existing local Vibe task id to update.")
    plancha_task_parser.add_argument(
        "--db",
        help="Path to the local Vibe SQLite database. Defaults to ~/.local/share/vibe-kanban/db.v2.sqlite.",
    )
    plancha_task_parser.add_argument(
        "--repo-path",
        help="Repository path to match against Vibe repos.path. Defaults to the current repo root.",
    )
    plancha_task_parser.add_argument(
        "--project-name",
        help="Exact local Vibe project name to inspect when repo path mapping is not available.",
    )
    plancha_task_parser.add_argument(
        "--service-url",
        default=DEFAULT_SERVICE_URL,
        help=f"Local Vibe service URL to probe. Defaults to {DEFAULT_SERVICE_URL}.",
    )
    plancha_task_parser.add_argument(
        "--no-service-probe",
        action="store_true",
        help="Skip local HTTP probing and read only the SQLite state.",
    )
    plancha_task_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    plancha_apply_parser = subparsers.add_parser(
        "plancha-apply",
        help="Create or update local Vibe/Plancha task rows behind an explicit apply flag.",
    )
    add_common_repo_options(plancha_apply_parser)
    plancha_apply_parser.add_argument("--task", help="Speculoos task id.")
    plancha_apply_parser.add_argument("--title", help="Local task title.")
    plancha_apply_parser.add_argument("--summary", help="Optional local task summary.")
    plancha_apply_parser.add_argument("--branch", help="Planned work branch.")
    plancha_apply_parser.add_argument(
        "--status",
        default="todo",
        choices=("todo", "inprogress", "inreview", "done", "cancelled"),
        help="Local Vibe task status.",
    )
    plancha_apply_parser.add_argument("--issue", help="Linked GitHub issue number.")
    plancha_apply_parser.add_argument("--pr", help="Linked GitHub pull request number.")
    plancha_apply_parser.add_argument("--project-item", help="Linked GitHub Project item id.")
    plancha_apply_parser.add_argument("--vibe-task", help="Existing local Vibe task id to update.")
    plancha_apply_parser.add_argument(
        "--db",
        help="Path to the local Vibe SQLite database. Defaults to ~/.local/share/vibe-kanban/db.v2.sqlite.",
    )
    plancha_apply_parser.add_argument(
        "--repo-path",
        help="Repository path to match/link in Vibe repos.path. Defaults to the current repo root.",
    )
    plancha_apply_parser.add_argument(
        "--project-name",
        help="Exact local Vibe project name to reuse or create. Defaults to an existing mapping or the repo name.",
    )
    plancha_apply_parser.add_argument(
        "--service-url",
        default=DEFAULT_SERVICE_URL,
        help=f"Local Vibe service URL to probe. Defaults to {DEFAULT_SERVICE_URL}.",
    )
    plancha_apply_parser.add_argument(
        "--no-service-probe",
        action="store_true",
        help="Skip local HTTP probing and apply directly to SQLite state.",
    )
    plancha_apply_parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write local Vibe rows. Without this flag, only prints the plan.",
    )
    plancha_apply_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    return parser


def add_common_repo_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repo",
        default=".",
        help="Repository path. Defaults to the current directory.",
    )
    parser.add_argument(
        "--repo-slug",
        help="Optional GitHub repository slug, such as owner/repo.",
    )
    parser.add_argument(
        "--base",
        default="dev",
        help="Integration branch to check. Defaults to dev.",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "status":
        return status_command(args)
    if args.command in {"preflight", "ready"}:
        return preflight_command(args)
    if args.command == "validate":
        return validate_command(args)
    if args.command == "artifact":
        return artifact_command(args)
    if args.command == "canonical":
        if args.canonical_command != "validate":
            parser.error("canonical command needs a subcommand such as validate")
        return canonical_command(args)
    if args.command == "fresque":
        return fresque_command(args)
    if args.command == "croquis":
        return croquis_command(args)
    if args.command == "feuilleton":
        return feuilleton_command(args)
    if args.command == "ritournelle":
        return ritournelle_command(args)
    if args.command == "loupe":
        return loupe_command(args)
    if args.command == "epingles":
        return epingles_command(args)
    if args.command == "fil-ariane":
        return fil_ariane_command(args)
    if args.command == "reprise":
        return reprise_command(args)
    if args.command == "moulinette":
        return moulinette_command(args)
    if args.command == "boussole":
        return boussole_command(args)
    if args.command == "compagnonnage":
        return compagnonnage_command(args)
    if args.command == "runtime-gate":
        return runtime_gate_command(args)
    if args.command == "tmux-launch":
        report = launch_tmux(
            args.session,
            args.workdir,
            args.tmux_argv,
            timeout_seconds=args.timeout_seconds,
            confirm=args.confirm_start,
        )
        if args.json:
            import json
            print(json.dumps(report, sort_keys=True))
        else:
            print(report.get("status"), report.get("error", ""))
        return 0 if report.get("status") in {"planned", "started"} else 1
    if args.command == "embranchements":
        return embranchements_command(args)
    if args.command == "tourniquet":
        return tourniquet_command(args)
    if args.command == "le-commis":
        return le_commis_command(args)
    if args.command == "ruleset":
        return ruleset_command(args)
    if args.command == "enchainements":
        return enchainements_command(args)
    if args.command == "manege":
        return manege_command(args)
    if args.command == "publish-check":
        return publish_check_command(args)
    if args.command == "publish-review":
        return publish_review_command(args)
    if args.command == "publish-rereview-plan":
        return publish_rereview_plan_command(args)
    if args.command == "start":
        return start_command(args)
    if args.command == "cockpit-plan":
        return cockpit_plan_command(args)
    if args.command == "cockpit-run":
        return cockpit_run_command(args)
    if args.command == "surface-sync":
        return surface_sync_command(args)
    if args.command == "pr-sync":
        return pr_sync_command(args)
    if args.command == "close":
        return close_command(args)
    if args.command == "debrief":
        return debrief_command(args)
    if args.command == "release-plan":
        return release_plan_command(args)
    if args.command == "release-evidence":
        return release_evidence_command(args)
    if args.command == "actors":
        return actors_command(args)
    if args.command == "auth":
        return auth_command(args)
    if args.command == "merge-plan":
        return merge_plan_command(args)
    if args.command in {"merge-execute", "merge"}:
        return merge_execute_command(args)
    if args.command == "auto-merge-execute":
        return auto_merge_execute_command(args)
    if args.command == "branch-cleanup-execute":
        return branch_cleanup_execute_command(args)
    if args.command == "review-evidence":
        return review_evidence_command(args)
    if args.command == "self-review-evidence":
        return self_review_evidence_command(args)
    if args.command == "review-trigger":
        return review_trigger_command(args)
    if args.command == "request-review":
        return request_review_command(args)
    if args.command == "simplicity-check":
        return simplicity_check_command(args)
    if args.command == "closeout-evidence":
        return closeout_evidence_command(args)
    if args.command == "plancha-status":
        return plancha_status_command(args)
    if args.command == "plancha-task":
        return plancha_task_command(args)
    if args.command == "plancha-apply":
        return plancha_apply_command(args)
    parser.print_help()
    return 0
