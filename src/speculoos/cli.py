"""Command-line entrypoint for Speculoos."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from . import __version__
from .preflight import preflight_command
from .status import status_command
from .validation import validate_command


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
    preflight_parser.add_argument("--task", help="Task id, such as pr-004-example.")
    preflight_parser.add_argument("--branch", help="Planned implementation branch.")
    preflight_parser.add_argument("--title", help="Task title.")
    preflight_parser.add_argument("--summary", help="Task summary.")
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
    validate_parser.add_argument("--task", help="Task id.")
    validate_parser.add_argument("--validation", "--validation-command", action="append", default=[], dest="validations")
    validate_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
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
    parser.print_help()
    return 0
