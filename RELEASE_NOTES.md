## v0.4.0

## Added

- Refined the design-only `user_api` merge lane with explicit host-side auth
  boundaries, exact approval wording, readiness states, sanitized evidence
  shape, and dogfood-derived target repository prerequisites.
- Added `speculoos auth status` as a read-only report for the selected actor
  profile and future broker/auth shape. It does not inspect private host config,
  run device flow, mint tokens, probe the broker, or execute a merge.
- Added loop command parity documentation confirming `start`, `surface-sync`,
  `close`, `debrief`, and `release-plan` are already ported as read-only or
  dry-run CLI commands.

## Boundaries

- No user_api auth/device-flow setup.
- No live user-authenticated merge execution.
- No package-index publishing.
- No public repository switch.

## v0.3.0

## Added

- `speculoos merge-plan` dry-run command for PR number, expected head SHA, and
  merge actor profile checks before any future merge execution path.
- `.speculoos/review-evidence.json` plus `speculoos review-evidence` for
  normalized local validation, GitHub checks, and optional Pullfrog evidence.
- `speculoos merge-plan --live-check` for read-only GitHub PR state, head SHA,
  mergeability, and check readiness through the broker.

## v0.2.0

Second Speculoos CLI milestone: dry-run workflow planners, actor profile
selection, and a design-only `user_api` merge lane contract.

## Added

- Dry-run planner command surface for `start`, `surface-sync`, `close`,
  `debrief`, and `release-plan`.
- Non-secret actor profile defaults and `speculoos actors list/show/select`.
- Design-only user_api merge lane contract with exact PR/head SHA checks,
  explicit approval, private-host credential boundary, and `merged_by`
  verification.

## v0.1.0

First installable Speculoos CLI milestone.

## Added

- Python package skeleton with `speculoos` console entrypoint.
- `speculoos --version` and top-level help.
- `speculoos status` for local repository status, `.speculoos` file presence,
  branch/upstream facts, and basic tool availability.
- `speculoos preflight` and `speculoos ready` for local readiness gate checks.
- `speculoos validate` for custom validation commands, changed-file
  private-data scanning, and commit identity checks.
- Pullfrog workflow at `.github/workflows/pullfrog.yml`.
- Release policy documentation.

## Boundaries

- No write-capable workflow planners yet.
- No live GitHub/Vibe surface writes from the CLI yet.
- No `user_api` auth/device-flow setup yet.
- No public-repo switch yet.

## Validation

- Unit tests pass.
- `python3 -m compileall -q src tests` passes.
- `git diff --check` passes.
- Speculoos CLI smoke checks for `status`, `preflight`, and `validate` pass.
