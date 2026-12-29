"""Small, replayable model-selection receipts. No provider responses or prompts."""

from __future__ import annotations

from typing import Any

from .boussole import SAFE_MODEL_ID_RE, SHA_RE, SHA256_RE, SENSITIVE_VALUE_RE
from .task_metadata import canonical_payload_sha256


def capture_model_evidence(
    report: dict[str, Any],
    *,
    task: str,
    executor: str,
    step: str,
    operation: dict[str, Any],
) -> dict[str, Any]:
    """Bind the checked selection and exact input bytes to one operation.

    The adapter supplies the operation, never the worker. A selection is not
    proof of provider invocation or of a provider's actual internal model.
    """
    contract = report["task_contract"]
    checked = report["boussole"]
    selected = checked["evidence"]
    head = contract["head_sha"]
    digest = checked["facts"]["boussole_evidence_sha256"]
    if (
        report["status"] != "ok" or report["blockers"]
        or checked["status"] != "ok" or checked["blockers"]
        or contract["task"] != task or contract["path"] != f".speculoos/tasks/{task}.yaml"
        or not SHA_RE.fullmatch(head) or not SHA256_RE.fullmatch(digest)
        or selected["task"] != task or selected["step"] != step
        or report["facts"]["runtime_gate_compagnon_adapter"] != executor
        or selected.get("executor") not in (None, executor)
        or selected["evidence_mode"] not in ("direct_runtime", "advisory_bundle")
        or (selected["evidence_mode"] == "advisory_bundle" and (
            selected["repo_head_sha"] != head or selected["sha256"] != digest
        ))
    ):
        raise ValueError("model selection is not bound to this operation")
    model_id = selected.get("model_id")
    if model_id is not None and (
        not isinstance(model_id, str) or not SAFE_MODEL_ID_RE.fullmatch(model_id)
        or "://" in model_id or SENSITIVE_VALUE_RE.search(model_id)
    ):
        raise ValueError("invalid model alias")
    record = {
        "kind": "speculoos.model-selection.v1",
        "task": task,
        "head_sha": head,
        "step": step,
        "executor": executor,
        "profile": selected["profile"],
        "model_id": model_id,
        "evidence_mode": selected["evidence_mode"],
        "evidence_sha256": digest,
        "selection_id": selected.get("selection_id"),
        "operation": operation,
        "provider_invocation_verified": False,
    }
    return {**record, "sha256": canonical_payload_sha256(record)}
