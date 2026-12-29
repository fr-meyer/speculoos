"""Read an independently pinned historical producer export, never a stop receipt."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from .workboard_receipt import _read_private_record, _reject_json_constant, _unique_json_object
from .worker_owner import WorkerAdmission, _digest, _object


@dataclass(frozen=True)
class PinnedOwnerExport:
    """Bridge the retained admission and a single OpenClaw state-reader reply.

    The operator must obtain the digest independently from the trusted producer.
    A pinned historical record cannot demonstrate that a worker is gone.
    """

    directory_fd: int
    run_id: str
    sha256: str

    def _bytes(self) -> bytes:
        expected = _digest(self.sha256)
        raw = _read_private_record(self.directory_fd, self.run_id, owner_export=True)
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("worker owner export changed")
        return raw

    def verify(self) -> None:
        self._bytes()

    def _load(self) -> dict[str, Any]:
        try:
            body = json.loads(
                self._bytes().decode("utf-8"), object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
        except RecursionError:
            raise ValueError("worker owner export exceeds nesting limit") from None
        if (
            not isinstance(body, dict) or set(body) != {"schema_version", "admission", "reply"}
            or body["schema_version"] != "speculoos-worker-owner/v1"
        ):
            raise ValueError("invalid worker owner export")
        return body

    def read_admission(self, launch_key: str) -> WorkerAdmission:
        row = dict(_object(self._load()["admission"]))
        if (
            set(row) != set(WorkerAdmission.__dataclass_fields__)
            or row["launch_key"] != launch_key
            or not isinstance(row["predecessors"], list)
            or len(row["predecessors"]) > 4
        ):
            raise ValueError("invalid producer admission")
        row["predecessors"] = tuple(row["predecessors"])
        return WorkerAdmission(**row)

    def read_snapshot(self, *, turn_id: str, owner_launch_id: str) -> dict[str, Any]:
        reply = _object(self._load()["reply"])
        if (
            set(reply) != {"ok", "type", "sourceAdmitted", "snapshot"}
            or reply["ok"] is not True or reply["sourceAdmitted"] is not True
            or reply["type"] != "nodeWorker.turnJournalSnapshot"
        ):
            raise ValueError("missing admitted journal snapshot")
        snapshot = _object(reply["snapshot"])
        if (
            set(snapshot) != {"turn", "owner"}
            or _object(snapshot["turn"]).get("turnId") != turn_id
            or _object(snapshot["turn"]).get("ownerLaunchId") != owner_launch_id
            or _object(snapshot["owner"]).get("launchId") != owner_launch_id
        ):
            raise ValueError("owner snapshot does not match the admitted turn")
        return dict(snapshot)
