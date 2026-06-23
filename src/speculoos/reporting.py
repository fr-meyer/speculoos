"""Shared report helpers."""

from __future__ import annotations

import json
from typing import Any


def emit_report(report: dict[str, Any], json_output: bool) -> None:
    if json_output:
        print(json.dumps(report, indent=2, sort_keys=True))
        return

    print(f"status: {report['status']}")
    print(f"repo: {report['repo']}")
    task = report.get("task")
    if task:
        print(f"task: {task}")
    for key in sorted(report.get("facts", {})):
        print(f"{key}: {report['facts'][key]}")
    for check in report.get("checks", []):
        detail = f" {check['detail']}" if check.get("detail") else ""
        print(f"check: {check['name']} {check['status']}{detail}")
    for warning in report.get("warnings", []):
        print(f"warning: {warning}")
    for blocker in report.get("blockers", []):
        print(f"blocker: {blocker}")
