"""Extensible command registration seams for the Speculoos CLI.

The registry keeps command construction separate from the top-level parser. A
feature lane can register a parser builder and handler without adding another
monolithic block to :mod:`speculoos.cli`.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .ritournelle import (
    DEFAULT_LEASE_OWNER,
    DEFAULT_LEASE_TTL_SECONDS,
    DEFAULT_MAX_TRANSITIONS,
    ritournelle_command,
)

COMMAND_REGISTRY_INTERFACE_VERSION = "2"

ParserBuilder = Callable[[argparse.ArgumentParser], None]
CommandHandler = Callable[[argparse.Namespace], int]


@dataclass(frozen=True)
class CommandSpec:
    """One independently registerable top-level command."""

    name: str
    help: str
    build: ParserBuilder
    handle: CommandHandler


class CommandRegistry:
    """Deterministic registry for independently-owned CLI command seams."""

    interface_version = COMMAND_REGISTRY_INTERFACE_VERSION

    def __init__(self) -> None:
        self._specs: dict[str, CommandSpec] = {}

    def register(self, spec: CommandSpec) -> None:
        if not spec.name or not spec.name.strip():
            raise ValueError("command name must be non-empty")
        if spec.name in self._specs:
            raise ValueError(f"command already registered: {spec.name}")
        self._specs[spec.name] = spec

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))

    def install(self, subparsers: Any) -> None:
        """Install registered commands in stable name order."""

        for name in self.names():
            spec = self._specs[name]
            parser = subparsers.add_parser(name, help=spec.help)
            parser.set_defaults(_command_handler=spec.handle)
            spec.build(parser)

    def dispatch(self, args: argparse.Namespace) -> int | None:
        handler = getattr(args, "_command_handler", None)
        if handler is None:
            return None
        return int(handler(args))


def build_default_registry(add_common_repo_options: Callable[[argparse.ArgumentParser], None]) -> CommandRegistry:
    """Return the registry for commands with independently-owned builders."""

    registry = CommandRegistry()
    registry.register(
        CommandSpec(
            name="ritournelle",
            help="Materialize and later supervise one bounded repository project.",
            build=lambda parser: _build_ritournelle_parser(parser, add_common_repo_options),
            handle=ritournelle_command,
        )
    )
    return registry


def build_ritournelle_registry(
    add_common_repo_options: Callable[[argparse.ArgumentParser], None],
) -> CommandRegistry:
    """Return independently registerable Ritournelle subcommands."""

    registry = CommandRegistry()
    registry.register(
        CommandSpec(
            name="project-init",
            help="Materialize exact-HEAD Fresque and Feuilleton inputs; dry-run by default.",
            build=lambda parser: _build_ritournelle_project_init_parser(
                parser,
                add_common_repo_options,
            ),
            handle=ritournelle_command,
        )
    )
    registry.register(
        CommandSpec(
            name="step",
            help="Perform at most one replay-safe reducer transition; dry-run by default.",
            build=lambda parser: _build_ritournelle_step_parser(
                parser,
                add_common_repo_options,
            ),
            handle=ritournelle_command,
        )
    )
    registry.register(
        CommandSpec(
            name="run",
            help="Plan a frontier or run an explicitly confirmed local project.",
            build=lambda parser: _build_ritournelle_run_parser(
                parser,
                add_common_repo_options,
            ),
            handle=ritournelle_command,
        )
    )
    registry.register(
        CommandSpec(
            name="recover",
            help="Inspect verified Gateway compatibility or reconcile a saved Workboard intent.",
            build=lambda parser: _build_recovery_parser(parser, add_common_repo_options),
            handle=ritournelle_command,
        )
    )
    return registry


def _build_recovery_parser(parser, add_common_repo_options):
    add_common_repo_options(parser)
    parser.add_argument("--container", required=True, help="Pinned local Gateway container.")
    parser.add_argument("--image-id", required=True, help="Expected full Docker image digest.")
    parser.add_argument("--expected-boot", help="Independently verified Gateway boot identity.")
    parser.add_argument("--transport", choices=("cli", "sdk"), default="cli", help="Verified Gateway reader (default: cli).")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--probe-card", help="Read-only transport check using a known card.")
    mode.add_argument("--run-id", help="Saved intent run id. Requires project, receipt directory and lease.")
    parser.add_argument("--project", dest="project_id")
    parser.add_argument("--receipt-directory")
    parser.add_argument("--reservation-lease")
    parser.add_argument("--owner-evidence-sha256", help=(
        "Independently verified digest of the producer's private <run-id>.owner.json export."
    ))
    parser.add_argument("--apply", action="store_true", help="Persist verified correlation only.")
    parser.add_argument("--confirm", dest="confirmation")
    parser.add_argument("--json", action="store_true")


def _build_ritournelle_parser(
    parser: argparse.ArgumentParser,
    add_common_repo_options: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Build the Ritournelle command without coupling it to the root CLI."""

    ritournelle_subparsers = parser.add_subparsers(dest="ritournelle_command")
    build_ritournelle_registry(add_common_repo_options).install(ritournelle_subparsers)


def _build_ritournelle_project_init_parser(
    parser: argparse.ArgumentParser,
    add_common_repo_options: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Build only the project-init parser owned by the initialization lane."""

    add_common_repo_options(parser)
    parser.add_argument(
        "--fresque-file",
        "--fresque",
        dest="fresque_file",
        required=True,
        help="Ready Fresque YAML committed at exact HEAD.",
    )
    parser.add_argument(
        "--feuilleton-file",
        "--feuilleton",
        dest="feuilleton_file",
        required=True,
        help="Ready Feuilleton YAML committed at exact HEAD.",
    )
    parser.add_argument(
        "--expected-head",
        help="Optional full source HEAD pin. A mismatch fails before materialization.",
    )
    parser.add_argument(
        "--expected-fresque-blob",
        help="Optional exact Git blob digest pin for the Fresque source.",
    )
    parser.add_argument(
        "--expected-feuilleton-blob",
        help="Optional exact Git blob digest pin for the Feuilleton source.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write only deterministic task contracts and the ignored private journal.",
    )
    parser.add_argument(
        "--confirm",
        "--confirm-plan",
        dest="confirmation",
        help="Exact project_plan_sha256 emitted by a matching dry run; required with --apply.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")


def _build_ritournelle_step_parser(
    parser: argparse.ArgumentParser,
    add_common_repo_options: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Build only the reducer-step parser owned by the execution lane."""

    add_common_repo_options(parser)
    parser.add_argument(
        "--project-id",
        required=True,
        help="Slug-safe Ritournelle project id bound to the private journal.",
    )
    parser.add_argument(
        "--task-id",
        help="Optional immutable task binding for the current reducer step.",
    )
    parser.add_argument(
        "--lease-owner",
        default=DEFAULT_LEASE_OWNER,
        help="Caller-supplied reducer lease coordination label (not an authenticated identity).",
    )
    parser.add_argument(
        "--lease-ttl-seconds",
        type=int,
        default=DEFAULT_LEASE_TTL_SECONDS,
        help="Lease lifetime in seconds when acquiring a reducer lease.",
    )
    parser.add_argument(
        "--max-transitions",
        type=int,
        default=DEFAULT_MAX_TRANSITIONS,
        help="Maximum reducer transitions after initialization.",
    )
    parser.add_argument(
        "--deadline-unix",
        type=int,
        help="Optional wall-clock deadline as a Unix timestamp.",
    )
    parser.add_argument("--now-unix", type=int, help="Optional deterministic clock override for tests.")
    parser.add_argument("--pause", action="store_true", help="Request a pause transition.")
    parser.add_argument("--pause-reason", help="Pause reason recorded in the journal.")
    parser.add_argument("--clear-pause", action="store_true", help="Clear a pause gate.")
    parser.add_argument("--cancel", action="store_true", help="Request cancellation.")
    parser.add_argument("--cancel-reason", help="Cancellation reason recorded in the journal.")
    parser.add_argument("--set-manual-gate", help="Set a named manual gate.")
    parser.add_argument("--manual-gate-detail", help="Manual gate detail recorded in the journal.")
    parser.add_argument("--clear-manual-gate", help="Clear a named manual gate.")
    parser.add_argument(
        "--complete-task",
        action="store_true",
        help="Explicitly mark the selected task complete after its lease was released.",
    )
    parser.add_argument("--release-lease", action="store_true", help="Release the active lease.")
    parser.add_argument("--release-reason", help="Lease release reason recorded in the journal.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Append one typed transition to the Git-private project journal.",
    )
    parser.add_argument(
        "--confirm",
        dest="confirmation",
        help="Exact step_plan_sha256 emitted by a matching dry run; required with --apply.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")



def _parse_lane_json(value: str) -> dict[str, object]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"lane must be JSON: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("lane must be a JSON object")
    return parsed


def _build_ritournelle_run_parser(
    parser: argparse.ArgumentParser,
    add_common_repo_options: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Plan by default. Local execution requires a bound plan and confirmation."""

    add_common_repo_options(parser)
    parser.add_argument(
        "--project",
        "--project-id",
        dest="project_id",
        required=True,
        help="Ritournelle project identity used in the machine-readable report.",
    )
    parser.add_argument(
        "--policy",
        help="Policy artifact identity recorded in the report; policy files are not written by this command.",
    )
    parser.add_argument(
        "--task-id",
        action="append",
        default=[],
        dest="task_ids",
        help="Explicit ready task id for a provider-free dogfood run. Repeatable.",
    )
    parser.add_argument(
        "--lane",
        action="append",
        default=[],
        dest="lanes",
        type=_parse_lane_json,
        help="JSON TaskLane contract object. Repeatable. Required when selecting multiple task ids.",
    )
    parser.add_argument("--local-run", metavar="JSON", help="Trusted local worker and integrated validation arguments, pinned by the dry run.")
    parser.add_argument("--apply", action="store_true", help="Apply the exact confirmed local plan.")
    parser.add_argument("--confirm", dest="confirmation", help="Exact approval digest from the dry run.")
    parser.add_argument("--control", choices=("status", "watch", "pause", "resume", "cancel", "kill_switch", "prioritize"),
                        help="Inspect or change durable local execution state.")
    parser.add_argument("--priority-task", help="One pending task to prefer on the next frontier.")
    parser.add_argument("--max-parallel", type=int, default=4)
    parser.add_argument("--max-steps", type=int, default=100)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--max-external-calls", type=int, default=0)
    parser.add_argument("--max-wall-time-seconds", type=int, default=3600)
    parser.add_argument("--lease-ttl-seconds", type=int, default=300)
    parser.add_argument("--pause", action="store_true", help="Pause before selecting a lane.")
    parser.add_argument("--cancel", action="store_true", help="Cancel before selecting a lane.")
    parser.add_argument("--kill-switch", action="store_true", help="Fail closed before selecting a lane.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")


__all__ = [
    "COMMAND_REGISTRY_INTERFACE_VERSION",
    "CommandRegistry",
    "CommandSpec",
    "build_default_registry",
    "build_ritournelle_registry",
]
