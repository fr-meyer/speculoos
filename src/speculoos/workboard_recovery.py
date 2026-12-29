"""Narrow CLI for installed Workboard reader diagnostics and saved-intent recovery."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .artifacts import ID_RE
from .git_safety import reject_context_overrides
from .parallel_reservations import ReservationPolicy
from .ritournelle import _load_project_envelope
from .task_metadata import canonical_payload_sha256
from .workboard_dispatch import reconcile_workboard_dispatch
from .worker_owner_export import PinnedOwnerExport
from .workboard_gateway_reader import GatewayReadIncompatible, VerifiedGatewayRunsReader


def _reconcile(args, reader):
    if (not args.project_id or not ID_RE.fullmatch(args.project_id) or args.base != "dev"
            or not args.reservation_lease or not args.receipt_directory
            or bool(args.confirmation) != args.apply):
        raise ValueError("incomplete recovery tuple")
    reject_context_overrides()
    repo = Path(args.repo).resolve(strict=True)
    loaded = _load_project_envelope(repo, args.project_id, [])
    if loaded is None:
        raise ValueError("missing project")
    saved = loaded[0]["journal"]["parallel_reservations"]["policy"]
    policy = ReservationPolicy(
        max_ttl_seconds=saved["max_ttl_seconds"],
        resource_limits=tuple(tuple(pair) for pair in saved["resource_limits"]),
    )
    path = Path(args.receipt_directory)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("expected canonical receipt directory")
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        owner = None
        if args.owner_evidence_sha256 is not None:
            owner = PinnedOwnerExport(fd, args.run_id, args.owner_evidence_sha256)
            owner.verify()
        result = reconcile_workboard_dispatch(
            repo, project_id=args.project_id, reservation_policy=policy,
            reservation_lease_id=args.reservation_lease, receipt_directory_fd=fd,
            run_id=args.run_id, reader=reader, owner_reader=owner,
            apply=args.apply, confirmation=args.confirmation,
        )
    finally:
        os.close(fd)
    return {key: result[key] for key in (
        "status", "written", "launch_phase", "binding_sha256", "confirmation", "pending", "blockers",
        "worker_owner_correlated",
    ) if key in result}


def collect_recovery(args):
    report = {
        "command": "ritournelle recover", "status": "blocked", "written": False,
        "worker_output_admitted": False, "redispatch_performed": False, "release_authorized": False,
    }
    try:
        reader = VerifiedGatewayRunsReader(
            container=args.container, image_id=args.image_id, expected_boot=args.expected_boot,
            transport=getattr(args, "transport", "cli"),
        )
        if args.probe_card is not None:
            if any((args.apply, args.confirmation, args.project_id, args.receipt_directory,
                    args.reservation_lease, args.run_id, args.owner_evidence_sha256 is not None)):
                raise ValueError("probe cannot apply or use saved-intent arguments")
            _, evidence = reader.read_card_runs_with_evidence(args.probe_card)
            report.update(status="ok", transport_verified=True, correlation_performed=False,
                          transport_sha256=canonical_payload_sha256(vars(evidence)))
        else:
            report.update(_reconcile(args, reader))
            if report.get("worker_owner_correlated"):
                report["owner_evidence"] = "pinned_historical_export"
    except GatewayReadIncompatible as error:
        report["blockers"] = [str(error)]
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, AttributeError):
        report["blockers"] = ["saved_intent_or_verified_transport_unavailable"]
    return report


def recovery_command(args):
    result = collect_recovery(args)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(result["status"], *result.get("blockers", []))
        if result.get("confirmation"):
            print("Confirmation", result["confirmation"])
    return int(result["status"] == "blocked")
