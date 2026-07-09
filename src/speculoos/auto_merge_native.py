"""Native review checks for read-only auto-merge reporting."""

from __future__ import annotations

from typing import Any

from .auto_merge_shared import check


def _reviews(live_state: dict[str, Any]) -> list[dict[str, Any]]:
    reviews = live_state.get("reviews")
    if isinstance(reviews, dict):
        reviews = reviews.get("pull_request_reviews", reviews.get("items", []))
    return [item for item in reviews if isinstance(item, dict)] if isinstance(reviews, list) else []


def _login(review: dict[str, Any]) -> str:
    user = review.get("user")
    if isinstance(user, dict):
        return str(user.get("login", "")).strip()
    return str(review.get("user_login", "")).strip()


def _matches_actor(review: dict[str, Any], actor_name: str, profile: dict[str, Any]) -> bool:
    login = _login(review).lower()
    bot_login = str(profile.get("bot_login", "")).strip().lower()
    if bot_login:
        return login == bot_login
    label = actor_name.replace("_", "").lower()
    return bool(label and label in login.replace("_", ""))


def native_review_gate(
    *,
    live_state: dict[str, Any],
    expected_head_sha: str | None,
    actor_name: str,
    actor_profile: dict[str, Any],
) -> tuple[list[str], list[dict[str, str]]]:
    reviews = _reviews(live_state)
    if not reviews:
        return ["auto_merge needs native Mergeguez APPROVED review for the exact head"], [
            check("auto_merge_native_review", "blocked", "missing")
        ]

    expected = (expected_head_sha or "").lower()
    approval_index: int | None = None
    for index, review in enumerate(reviews):
        state = str(review.get("state", "")).strip().upper()
        commit_id = str(review.get("commit_id", "")).strip().lower()
        if expected and commit_id and commit_id != expected:
            continue
        if state == "APPROVED" and _matches_actor(review, actor_name, actor_profile):
            approval_index = index

    if approval_index is None:
        return ["auto_merge needs native Mergeguez APPROVED review for the exact head"], [
            check("auto_merge_native_review", "blocked", "missing APPROVED")
        ]

    later = []
    for review in reviews[approval_index + 1 :]:
        state = str(review.get("state", "")).strip().upper()
        commit_id = str(review.get("commit_id", "")).strip().lower()
        if expected and commit_id and commit_id != expected:
            continue
        if state in {"CHANGES_REQUESTED", "REQUEST_CHANGES"}:
            later.append(_login(review) or "unknown reviewer")
    if later:
        reviewers = ", ".join(later)
        return [f"auto_merge blocked by later REQUEST_CHANGES review: {reviewers}"], [
            check("auto_merge_native_review", "blocked", f"later REQUEST_CHANGES: {reviewers}")
        ]
    return [], [check("auto_merge_native_review", "passed", "native APPROVED with no later REQUEST_CHANGES")]
