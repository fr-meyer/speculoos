"""Command-line entrypoint for Speculoos."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from . import __version__
from .status import status_command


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "status":
        return status_command(args)
    parser.print_help()
    return 0
