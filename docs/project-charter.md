# Speculoos Project Charter

## Purpose

Speculoos is a reusable CLI/package for spec-driven, PR-gated agent workflows.
It extracts the stable, repo-neutral parts of the current OpenClaw
`scripts/speculoos-loop` helper into a tool that can be used across projects.

Speculoos should make agentic software work boringly reviewable:

- explicit task readiness;
- repo-local metadata;
- dry-run planning before external writes;
- review and validation evidence;
- clear actor attribution;
- merge and release gates that require human approval.

## Initial Product Shape

Speculoos starts as a Python CLI package.

The first useful command set is:

- `speculoos status`
- `speculoos preflight` or `speculoos ready`
- `speculoos validate`
- `speculoos start --dry-run`
- `speculoos surface-sync --dry-run`
- `speculoos close --dry-run`
- `speculoos debrief --dry-run`
- `speculoos release-plan --dry-run`

The current OpenClaw workspace helper remains the bootstrap supervisor until
the new CLI reaches parity for `status`, `preflight`, and `validate`.

## Branch Model

- `main` is the default and stable branch.
- `dev` is the integration branch.
- Feature branches target `dev`.
- Every `dev` to `main` promotion is a release gate and should produce release
  evidence before tag or GitHub Release publication.

## Current Defaults

- Repository: `fr-meyer/speculoos`
- Keep this repository private until the owner approves publication.
- After documentation and red-list checks, seek approval to make the existing
  repository public in place, preserving its history.
- License: MIT
- Runtime: Python package and console script
- Default merge actor: generic `user_api`
- Local current-use binding: private host config maps `user_api` to the approving account
- Bot/app merge: explicit override only

## Non-Goals

- No unattended merges or releases.
- No credential, token, auth profile, SecretRef, refresh token, device code, or
  host path in repo files.
- No hidden state required for core repo checks.
- No mandatory dependency on Vibe, GitHub Projects, Linear, Cursor, or a
  specific IDE.
- No broad non-dry-run write automation in v0.
- No artificial PRs or activity unrelated to real project work; Speculoos should
  support useful changes and honest attribution.

## Acceptance Criteria for PR-001

- Project purpose, branch model, non-goals, and first command set are recorded.
- Metadata model is documented.
- Actor and merge policy is documented with `merge_actor: user_api` as default.
- Self-managed reviewer policy and legacy third-party reviewer boundaries are documented.
- Repo-local `.speculoos` metadata points at PR-001 as the active task.
