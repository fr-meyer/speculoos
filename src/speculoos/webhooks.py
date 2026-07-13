"""Webhook verification helpers for Speculoos-owned GitHub integrations."""

from __future__ import annotations

import hashlib
import hmac

GITHUB_SIGNATURE_HEADER = "X-Hub-Signature-256"
GITHUB_SIGNATURE_PREFIX = "sha256="


def compute_github_signature(payload: bytes, signing_key: str) -> str:
    """Return the GitHub sha256 webhook signature for raw payload bytes."""

    digest = hmac.new(signing_key.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"{GITHUB_SIGNATURE_PREFIX}{digest}"


def verify_github_signature(payload: bytes, signature_header: str | None, signing_key: str | None) -> bool:
    """Verify a GitHub X-Hub-Signature-256 value without exposing secrets."""

    if not payload or not signature_header or not signing_key:
        return False
    if not signature_header.startswith(GITHUB_SIGNATURE_PREFIX):
        return False
    expected = compute_github_signature(payload, signing_key)
    return hmac.compare_digest(signature_header, expected)
