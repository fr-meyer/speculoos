"""Generic, no-write registry primitives for replaceable task surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .task_metadata import HEX_SHA256_RE, TASK_ID_RE, canonical_payload_sha256, task_contract_payload_sha256

SURFACE_REGISTRY_SCHEMA_VERSION = "0.1"
SPECULOOS_AUTHORITY = "speculoos"
_FORBIDDEN_KEY_PARTS = (
    "gateway_token",
    "access_token",
    "api_key",
    "raw_worker_log",
    "raw_transcript",
    "session_transcript",
    "host_private_path",
    "private_path",
    "secret",
)
_FORBIDDEN_VALUE_MARKERS = (
    "-----begin ",
    "openclaw-private://",
    "/home/",
    "/users/",
    "c:\\users\\",
    "ghp_",
    "bearer ",
)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe_surface_name(value: object) -> bool:
    text = _text(value)
    return bool(text and TASK_ID_RE.fullmatch(text))


def _safe_replaceable_id(value: object) -> bool:
    text = _text(value)
    return bool(
        text
        and len(text) <= 256
        and all(character.isalnum() or character in "._:-" for character in text)
    )


def verified_contract_payload_sha256(contract: Mapping[str, Any]) -> str:
    """Derive the contract payload identity and check every supplied digest."""

    payload = {key: value for key, value in contract.items() if key != "contract_sha256"}
    expected = task_contract_payload_sha256(payload)
    supplied: list[object] = []
    if "contract_sha256" in contract:
        supplied.append(contract["contract_sha256"])
    identity = contract.get("identity")
    if identity is not None:
        if not isinstance(identity, Mapping):
            raise ValueError("surface contract identity must be an object")
        for field in ("contract_payload_sha256", "contract_sha256"):
            if field in identity:
                supplied.append(identity[field])
    if not supplied:
        raise ValueError("surface contract requires a declared payload digest")
    for digest in supplied:
        if not isinstance(digest, str) or not HEX_SHA256_RE.fullmatch(digest):
            raise ValueError("surface contract digest is invalid")
        if digest != expected:
            raise ValueError("surface contract digest is not bound to its payload")
    return expected


def validate_surface_payload(payload: object) -> tuple[str, ...]:
    """Reject sensitive fields before a surface record can be persisted."""

    errors: list[str] = []

    def walk(value: object, path: str) -> None:
        if isinstance(value, Mapping):
            for key, child in value.items():
                key_text = _text(key).lower()
                if any(part in key_text for part in _FORBIDDEN_KEY_PARTS):
                    errors.append(f"surface payload contains forbidden field {path}.{key}")
                walk(child, f"{path}.{key}")
        elif isinstance(value, (list, tuple)):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]")
        elif isinstance(value, str):
            lowered = value.lower()
            if any(marker in lowered for marker in _FORBIDDEN_VALUE_MARKERS) or lowered.startswith("sk-"):
                errors.append(f"surface payload contains private material at {path}")

    walk(payload, "surface")
    return tuple(sorted(set(errors)))


@dataclass(frozen=True)
class SurfaceBinding:
    surface_name: str
    project_id: str
    task_id: str
    contract_sha256: str
    stable_key: str
    replaceable_id: str | None
    source_status: str
    authority: str = SPECULOOS_AUTHORITY

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "surface_name": self.surface_name,
            "project_id": self.project_id,
            "task_id": self.task_id,
            "contract_sha256": self.contract_sha256,
            "stable_key": self.stable_key,
            "replaceable_id": self.replaceable_id,
            "source_status": self.source_status,
            "authority": self.authority,
        }


@dataclass(frozen=True)
class SurfaceRegistry:
    schema_version: str
    surface_name: str
    project_id: str
    authority: str
    bindings: tuple[SurfaceBinding, ...]
    registry_sha256: str

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "surface_name": self.surface_name,
            "project_id": self.project_id,
            "authority": self.authority,
            "bindings": [binding.canonical_payload for binding in self.bindings],
        }

    def binding_for(self, task_id: str) -> SurfaceBinding:
        for binding in self.bindings:
            if binding.task_id == task_id:
                return binding
        raise KeyError(task_id)


def stable_surface_key(
    *,
    surface_name: str,
    project_id: str,
    task_id: str,
    contract_sha256: str,
) -> str:
    """Return a stable key independent of a replaceable external card id."""

    digest = canonical_payload_sha256(
        {
            "surface_name": surface_name,
            "project_id": project_id,
            "task_id": task_id,
            "contract_sha256": contract_sha256,
        }
    )
    return f"{surface_name}-{digest[:32]}"


def build_surface_registry(
    *,
    surface_name: str,
    project_id: str,
    bindings: Iterable[SurfaceBinding],
) -> SurfaceRegistry:
    if not _safe_surface_name(surface_name):
        raise ValueError("surface_name must be a safe id")
    if not _safe_surface_name(project_id):
        raise ValueError("project_id must be a safe id")
    ordered = tuple(sorted(bindings, key=lambda binding: binding.task_id))
    task_ids = [binding.task_id for binding in ordered]
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("surface bindings must have unique task ids")
    for binding in ordered:
        if binding.surface_name != surface_name or binding.project_id != project_id:
            raise ValueError("surface binding does not match registry scope")
        if not TASK_ID_RE.fullmatch(binding.task_id):
            raise ValueError("surface binding task_id must be a safe id")
        if not HEX_SHA256_RE.fullmatch(binding.contract_sha256):
            raise ValueError("surface binding contract_sha256 must be lowercase SHA-256")
        if not _safe_replaceable_id(binding.stable_key):
            raise ValueError("surface binding stable_key must be replaceable-safe")
        if binding.stable_key != stable_surface_key(
            surface_name=surface_name,
            project_id=project_id,
            task_id=binding.task_id,
            contract_sha256=binding.contract_sha256,
        ):
            raise ValueError("surface binding stable_key is not bound to its contract")
        if binding.authority != SPECULOOS_AUTHORITY:
            raise ValueError("surface binding authority must be speculoos")
        if not TASK_ID_RE.fullmatch(binding.source_status):
            raise ValueError("surface binding source_status must be a safe id")
        if binding.replaceable_id is not None and not _safe_replaceable_id(binding.replaceable_id):
            raise ValueError("surface binding replaceable_id must be replaceable-safe")
    payload = {
        "schema_version": SURFACE_REGISTRY_SCHEMA_VERSION,
        "surface_name": surface_name,
        "project_id": project_id,
        "authority": SPECULOOS_AUTHORITY,
        "bindings": [binding.canonical_payload for binding in ordered],
    }
    errors = validate_surface_payload(payload)
    if errors:
        raise ValueError("; ".join(errors))
    return SurfaceRegistry(
        schema_version=SURFACE_REGISTRY_SCHEMA_VERSION,
        surface_name=surface_name,
        project_id=project_id,
        authority=SPECULOOS_AUTHORITY,
        bindings=ordered,
        registry_sha256=canonical_payload_sha256(payload),
    )


__all__ = [
    "SPECULOOS_AUTHORITY",
    "SURFACE_REGISTRY_SCHEMA_VERSION",
    "SurfaceBinding",
    "SurfaceRegistry",
    "build_surface_registry",
    "stable_surface_key",
    "validate_surface_payload",
    "verified_contract_payload_sha256",
]
