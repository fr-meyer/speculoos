"""Versioned supervision stop-policy seam for bounded Ritournelle runs."""

from __future__ import annotations

from dataclasses import dataclass

SUPERVISOR_INTERFACE_VERSION = "1"


@dataclass(frozen=True)
class StopPolicy:
    """Bounded execution limits evaluated before a journal transition."""

    max_transitions: int
    deadline_unix: int | None = None


def stop_reasons(policy: StopPolicy, *, transition_count: int, now: int) -> list[str]:
    """Return deterministic stop reasons for the current reducer state."""

    reasons: list[str] = []
    if transition_count >= policy.max_transitions:
        reasons.append("ritournelle reducer transition limit is exhausted")
    if policy.deadline_unix is not None and now > policy.deadline_unix:
        reasons.append("ritournelle reducer deadline has elapsed")
    return reasons


__all__ = ["SUPERVISOR_INTERFACE_VERSION", "StopPolicy", "stop_reasons"]
