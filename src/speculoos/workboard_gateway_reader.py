"""Read Workboard runs through the installed Gateway's verified CLI transport.

This adapter proves an authenticated connection to one Gateway boot and the
runtime worker namespace before returning operational Workboard data. It does
not authorize worker cleanup, output admission, or redispatch.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Mapping


_IMAGE_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_CONTAINER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_CARD_RE = re.compile(r"[A-Za-z0-9._:-]{1,256}\Z")
_AUTH_METHODS = frozenset({"token", "password", "device-token", "tailscale", "trusted-proxy"})
_MAX_OUTPUT = 2_000_000
_GATEWAY_URL = "ws://127.0.0.1:18789"


def _bounded_identity(value: object) -> str:
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 96
        or value != value.strip()
        or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
    ):
        raise ValueError("Gateway identity is missing or malformed")
    return value


@dataclass(frozen=True)
class AuthenticatedGatewayRead:
    boot_id: str
    worker_namespace: str
    auth_method: str
    image_id: str
    started_at: str


class GatewayReadIncompatible(RuntimeError):
    """The CLI cannot supply the required proof. Never retry without it."""


class VerifiedGatewayRunsReader:
    """Local Docker adapter for the pinned installed Gateway image.

    The CLI chooses its configured credentials inside the container. The
    expected URL checks that selection without replacing its authentication.
    Every invocation checks the exact image and container start identity.
    """

    def __init__(self, *, container: str, image_id: str, expected_boot: str | None = None) -> None:
        if not _CONTAINER_RE.fullmatch(container):
            raise ValueError("Gateway container name is invalid")
        if not _IMAGE_RE.fullmatch(image_id):
            raise ValueError("Gateway image digest is invalid")
        self.container = container
        self.image_id = image_id
        self.expected_boot = None if expected_boot is None else _bounded_identity(expected_boot)
        self.last_evidence: AuthenticatedGatewayRead | None = None

    def _run(self, args: list[str]) -> str:
        try:
            completed = subprocess.run(
                args, check=False, capture_output=True, text=True, timeout=40,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("Gateway read transport failed") from error
        if (
            completed.returncode != 0
            or len(completed.stdout) > _MAX_OUTPUT
            or len(completed.stderr) > _MAX_OUTPUT
        ):
            # Map only the two documented incompatibilities. Never echo CLI output.
            if completed.returncode and len(completed.stdout) <= _MAX_OUTPUT:
                try:
                    failure = json.loads(completed.stdout)
                except ValueError:
                    failure = None
                error = failure.get("error") if isinstance(failure, dict) else None
                if isinstance(error, dict) and error.get("type") == "cli_error":
                    message = error.get("message")
                    if message == "gateway.workerNamespace.get requires --verified-read <boot-id> and --expect-url <url>.":
                        raise GatewayReadIncompatible("independent_gateway_boot_required")
                    if message == "--verified-read is only available for gateway.workerNamespace.get.":
                        raise GatewayReadIncompatible("verified_workboard_runs_unavailable")
            # CLI output can contain operational details; do not include it.
            raise RuntimeError("Gateway read transport failed")
        return completed.stdout

    def _container_state(self) -> tuple[str, str]:
        raw = self._run([
            "docker", "inspect", self.container, "--format",
            "{{.Image}} {{.State.Health.Status}} {{.State.StartedAt}}",
        ])
        fields = raw.strip().split()
        if len(fields) != 3 or fields[0] != self.image_id or fields[1] != "healthy":
            raise RuntimeError("Gateway container identity or health changed")
        _bounded_identity(fields[2])
        return fields[0], fields[2]

    def _call(self, method: str, *, params: Mapping[str, Any], boot_id: str | None = None) -> Any:
        args = [
            "docker", "exec", self.container, "node", "/app/openclaw.mjs",
            "gateway", "call", method,
            "--params", json.dumps(params, separators=(",", ":"), ensure_ascii=False),
            "--expect-url", _GATEWAY_URL, "--json",
        ]
        if boot_id is not None:
            args.extend(("--verified-read", boot_id))
        raw = self._run(args)
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as error:
            raise RuntimeError("Gateway read returned invalid JSON") from error

    @staticmethod
    def _proof(value: object, *, method: str, boot_id: str) -> tuple[Mapping[str, Any], str]:
        if not isinstance(value, Mapping) or value.get("kind") != "gateway-verified-read":
            raise RuntimeError("Gateway read lacks verified transport proof")
        if value.get("method") != method:
            raise RuntimeError("Gateway read method changed")
        connection = value.get("connection")
        if not isinstance(connection, Mapping):
            raise RuntimeError("Gateway connection proof is missing")
        server = connection.get("server")
        auth = connection.get("auth")
        if not isinstance(server, Mapping) or not isinstance(auth, Mapping):
            raise RuntimeError("Gateway connection identity or authentication is missing")
        if (
            server.get("bootId") != boot_id
            or connection.get("bootMatch") is not True
            or connection.get("endpointMatch") is not True
        ):
            raise RuntimeError("Gateway boot or destination changed")
        _bounded_identity(server.get("connId"))
        method_name = auth.get("method")
        if (
            not isinstance(method_name, str)
            or method_name not in _AUTH_METHODS
            or auth.get("role") != "operator"
            or auth.get("scopes") != ["operator.read"]
        ):
            raise RuntimeError("Gateway read lacks the required authentication")
        result = value.get("result")
        if not isinstance(result, Mapping):
            raise RuntimeError("Gateway read result is missing")
        return result, method_name

    def read_card_runs_with_evidence(
        self, card_id: str,
    ) -> tuple[Mapping[str, Any], AuthenticatedGatewayRead]:
        if not isinstance(card_id, str) or not _CARD_RE.fullmatch(card_id):
            raise ValueError("Workboard card id is invalid")
        before = self._container_state()
        boot_id, observed_namespace = self.expected_boot, None
        if boot_id is None:
            plain = self._call("gateway.workerNamespace.get", params={})
            if not isinstance(plain, Mapping):
                raise RuntimeError("Gateway namespace read is missing")
            boot_id = _bounded_identity(plain.get("bootId"))
            observed_namespace = _bounded_identity(plain.get("namespace"))
        namespace_proof, auth_method = self._proof(
            self._call("gateway.workerNamespace.get", params={}, boot_id=boot_id),
            method="gateway.workerNamespace.get", boot_id=boot_id,
        )
        namespace = _bounded_identity(namespace_proof.get("namespace"))
        if namespace_proof.get("bootId") != boot_id or (
            observed_namespace is not None and observed_namespace != namespace
        ):
            raise RuntimeError("Gateway worker namespace changed")
        runs, runs_auth = self._proof(
            self._call("workboard.cards.runs", params={"id": card_id}, boot_id=boot_id),
            method="workboard.cards.runs", boot_id=boot_id,
        )
        if runs_auth != auth_method:
            raise RuntimeError("Gateway authentication method changed")
        card = runs.get("card")
        if not isinstance(card, Mapping) or card.get("id") != card_id:
            raise RuntimeError("Gateway returned a different Workboard card")
        if self._container_state() != before:
            raise RuntimeError("Gateway container changed during readback")
        evidence = AuthenticatedGatewayRead(
            boot_id=boot_id, worker_namespace=namespace,
            auth_method=auth_method, image_id=before[0], started_at=before[1],
        )
        return runs, evidence

    def read_card_runs(self, card_id: str) -> Mapping[str, Any]:
        self.last_evidence = None
        runs, evidence = self.read_card_runs_with_evidence(card_id)
        self.last_evidence = evidence
        return runs


__all__ = ["AuthenticatedGatewayRead", "GatewayReadIncompatible", "VerifiedGatewayRunsReader"]
