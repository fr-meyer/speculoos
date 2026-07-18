# Loop Command Parity

Speculoos CLI has ported the local `scripts/speculoos-loop` read-only and
dry-run command surface needed for the current bootstrap phase.

## Ported Commands

| Workflow step | CLI command | Current mode |
| --- | --- | --- |
| Status | `speculoos status` | read-only |
| Preflight / PRêt-à-Coder | `speculoos preflight` / `speculoos ready` | read-only; hydrates task YAML and checks task/branch delivery alignment |
| Validation | `speculoos validate` | local validation, safety scans, and task/branch delivery alignment |
| Start planner | `speculoos start --dry-run` | dry-run; shares preflight task-YAML hydration |
| Surface sync planner | `speculoos surface-sync --dry-run` | dry-run |
| Repo-local merged task closeout | `speculoos surface-sync --close-merged-task --apply` | explicit repo metadata write after supplied completion evidence |
| Close planner | `speculoos close --dry-run` | dry-run |
| Brokered issue close | `speculoos close --sync-github-issue` | guarded live issue update through Mergeguez |
| Debrief planner | `speculoos debrief --dry-run` | dry-run |
| Release planner | `speculoos release-plan --dry-run` | dry-run |
| Release tag evidence | `speculoos release-evidence --release-tag <tag>` | read-only local annotated-tag evidence with optional broker dry-run fallback |
| Actor selection | `speculoos actors select` | read-only |
| Review evidence | `speculoos review-evidence` | read-only, optional live PR check |
| Merge planning | `speculoos merge-plan` | dry-run; reports and enforces the effective task delivery boundary |
| Auth lane status | `speculoos auth status` | read-only |
| Local Plancha status | `speculoos plancha-status` | read-only local Vibe service/SQLite status |
| Local Plancha task mapping | `speculoos plancha-task` | dry-run Vibe task/workspace mapping plan |
| Local Plancha task apply | `speculoos plancha-apply --apply` | explicit local Vibe project/repo/task write |

## Current Boundary

These commands do not create branches, issues, PRs, project items, Vibe tasks,
tags, releases, credentials, or merges by default. External writes still go
through the host-side Mergeguez broker and require explicit approval.

`preflight`, its `ready` alias, and `start` load matching
`.speculoos/tasks/<task-id>.yaml` metadata for omitted readiness inputs.
`preflight`, `validate`, `publish-check`, and `merge-plan` also resolve
`delivery_policy` against the selected `.speculoos/actors.json` branch policy.
Inherited enabled feature auto-merge cannot be cancelled by ambiguous prose;
`stop_after_review` is the explicit reasoned override and blocks merge planning.
CLI values override metadata as a complete field, task ids and recorded ids
must match, and malformed task YAML fails closed.

`review-evidence --live-check` and `merge-plan --live-check` can call the broker,
and both use a read-only PR-state path. `auth status` reports the future broker
shape but does not call the broker or inspect private host configuration.
`close --sync-github-issue` is the narrow write exception: it calls brokered
`issue-update` only when the flag is present.

`surface-sync --close-merged-task` is the repo-local write exception. It defaults
to a dry-run plan and writes only when `--apply` is present. The command clears
active task metadata only after the caller supplies merged PR evidence, a `Done`
Project item, and closed issue evidence when the task records an issue.

`plancha-status` is also read-only. It may probe the local self-hosted Vibe HTTP
surface and opens the local Vibe SQLite store with SQLite URI `mode=ro`. It does
not create or update Vibe projects, tasks, workspaces, sessions, GitHub issues,
PRs, or repo metadata. Its readback view lines up committed Speculoos task
metadata, GitHub PR/Project fields, committed Vibe surface metadata, and the
matching local Vibe task row when one exists. Drift warnings remain operator
evidence; they do not rewrite canonical task truth.

`plancha-task` is the first local task-surface planner beyond status reporting.
It maps one Speculoos task onto the Vibe project, repository, task, and optional
workspace rows that a future write adapter would create or update. It is still a
dry-run command: Vibe remains a local mirror/cockpit surface, while committed
`.speculoos` metadata and brokered GitHub evidence remain the durable source of
truth.

`plancha-apply` is that first narrow write adapter. It defaults to a dry-run
plan and writes only when `--apply` is present. The write surface is limited to
the local self-hosted Vibe SQLite database: project, repo, project-repo link, and
task rows. It does not create workspaces, sessions, branches, GitHub objects, or
repo metadata. Returned local Vibe IDs are private operator evidence unless a
later task defines a sanitized committed artifact.

`release-evidence` performs no GitHub writes. It reads a local annotated git tag
and returns the tag object SHA plus target commit. With explicit
`--broker-command` / `--broker-repo`, it can instead verify an existing tag,
GitHub Release, stable branch, and exact expected target through the broker's
release dry-run. Broker-only reports leave the local tag object SHA unset.

## Remaining Work

The remaining product work is not another dry-run helper port. It is deliberate
write-capable machinery behind fresh approval gates:

- host-side `user_api` auth setup and status verification;
- live user-authenticated merge execution;
- optional Plancha workspace/session creation after the local Vibe cockpit launch
  contract is verified;
- optional package-index publishing;
- public-readiness scan and repository visibility switch.

Do not implement those as a background continuation of this parity step.
