# PR-302 — Fail-closed publish review gate

## Objective

Add one canonical Speculoos command that publishes a feature branch, opens or selects the PR, requests Mergeguez review, and rereads live exact-head state without granting merge authority.

## Requirements

- Run the existing `publish-check` packet validation before any write.
- Fail closed before writes when the publish packet, branch, expected head SHA, PR body, or confirmation flags are missing or inconsistent.
- Push only through the configured broker `push-branch` command.
- Create PRs only through the configured broker `create-pr` command, with the current user-authored lane supported by `--as-user --expected-user-login`.
- Request Mergeguez review through the existing `request-review` exact-head path.
- Reread broker `pr-state` after requesting review and fail closed on base, head branch, or head SHA drift.
- Report asynchronous review status as requested/pending without claiming merge readiness.

## Non-goals

- Provisioning Le Commis or changing GitHub App permissions.
- Merging, branch cleanup, ProjectV2 writes, release publication, scheduler changes, or deployment.
- Replacing the existing `publish-check` or `request-review` subcommands.
