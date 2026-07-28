## Unreleased

## Added

- Added read-only `compagnonnage verify-run` resolution for immutable
  `cockpit-run` `0.2` evidence. It requires an exact digest, validates the
  shared run contract, resolves one compatible Compagnon and workflow mode,
  and omits private paths, commands, changed files, and runtime output.
- Added dry-run-by-default `fil-ariane record-run` ingestion for immutable
  `cockpit-run` `0.2` evidence. Confirmed writes require an expected SHA-256,
  stay under `.speculoos/fil-ariane/`, and commit only private refs plus bounded
  run identity, terminal status, and retry lineage. Status readback now groups
  sanitized run entries by terminal state.
- Added reusable `cockpit-run` evidence with safe unique run ids, immutable
  per-attempt records, a backward-compatible latest view, and fail-closed retry
  lineage through `--resume-from-run`. Retry lineage starts a fresh bounded
  rerun; it does not restore worker process state.
- Added opt-in broker-aware `release-evidence` readback for private clones with
  unavailable or stale tags. The command uses only the broker release dry-run,
  verifies the existing tag, GitHub Release, stable branch, and exact expected
  target, and reports whether evidence came from local git, the broker, or both.

## Changed

- Retired active Pullfrog and CodeRabbit reviewer adapters, trigger targets,
  metadata keys, and merge-gate paths. Historical task and release records are
  preserved; new review evidence uses Mergeguez primary review with a
  self-managed emergency fallback.
- Reconciled the Carte Blanche checklist and roadmap after PRs #282 through
  #284 completed generalized run evidence, sanitized Fil d'Ariane ingestion,
  and Compagnonnage verification. Selecting another executor adapter and the
  live Tourniquet architecture remain explicit future product decisions.

## v0.7.0

## Added

- Added Manège private-session lifecycle evidence for private runtime refs,
  including completed, failed, cancelled, and timeout states with safe reason
  codes and private-ref-only boundaries.
- Added Manège worker registries and handoff gates so cancelled, failed, or
  timeout private-session attempts can authorize a follow-up handoff while
  active, admission-ready, or completed attempts block retries.
- Added documentation-sync validation and publish-check gates for public
  Speculoos surface changes, with a task-metadata no-doc-impact rationale path.

## Changed

- Manège reports now carry completed session lifecycle summaries for admitted
  private-ref worker output without committing private transcripts, prompts,
  host paths, provider payloads, model routes, or raw runtime output.
- Release policy now treats this train as the next minor Manège boundary after
  `v0.6.x`, because it packages new command and gate behavior rather than only
  diagnostics.

## Boundaries

- No package-index publication.
- No public repository switch or public runtime exposure.
- No credential, billing, provider-route, or model-route changes.
- No real Cursor Composer, Codex/OpenClaw, provider, or host runtime execution
  is included in the packaged tests or release publication.
- Private session refs remain `openclaw-private://` evidence pointers only;
  raw argv, prompts, transcripts, host paths, provider payloads, model routes,
  and raw runtime output stay outside committed Speculoos metadata.

## v0.6.1

## Fixed

- Made `manege runtime-invoke --command-profile <unknown> --json` reach
  Speculoos workflow validation and return a structured JSON blocker instead of
  failing early through argparse usage output. Unsupported profiles still do not
  execute private runners.

## Changed

- Recorded the v0.6.0 installability smoke and second-round private operator
  dogfood friction evidence in sanitized task metadata.
- Clarified that the next real Manège boundary is private session lifecycle
  refs: create/list/attach private session refs, sanitized state,
  timeout/cancel semantics, and completed/failed/canceled report/admit evidence.

## Boundaries

- No package-index publication.
- No public repository switch or public runtime exposure.
- No credential, billing, provider-route, or model-route changes.
- No private runner behavior, raw argv, prompts, transcripts, host paths,
  provider payloads, model routes, or raw runtime output are embedded in
  Speculoos.
- No real Cursor Composer, Codex/OpenClaw, provider, or host runtime execution
  is included in the packaged tests or release publication.

## v0.6.0

## Added

- Added code-only Le Commis/Tourniquet bootstrap commands for config schema,
  GitHub App manifest draft, SecretRef validation, forced-bridge command
  contracts, systemd templates, webhook verification, dry-run worker planning,
  tests, and docs. This still does not create a GitHub App, install secrets, or
  deploy a live webhook service.
- Added the bounded Tourniquet dry-run runtime: signed payload-file receiver,
  sanitized filesystem queue envelopes, duplicate-run idempotency, dry-run-only
  worker claims, real systemd command templates, tests, and docs. Live endpoint,
  SecretRefs, model calls, and PR review publication remain separately gated.
- Added the Manège `runtime-invoke` boundary for private Cursor/Codex-style
  runtime adapters: it consumes launch authorization evidence, verifies the
  adapter contract and exact lane head, and can run one explicit operator-local
  command behind `--confirm-invoke` while committing only private refs, byte
  counts, digests, changed files, and follow-up evidence requirements.
- Added `runtime-invoke --command-profile` helpers for `cursor-composer` and
  `codex-openclaw`, deriving safe private refs and a generic local launcher argv
  without committing generated commands, runner paths, host/session details, raw
  output, credentials, provider payloads, or model routes.
- Added a no-execution `runtime-invoke --check-profile-runner` diagnostic for
  command profiles. It reports sanitized runner availability while keeping raw
  runner commands and resolved host paths out of committed evidence.

## Boundaries

- No package-index publication.
- No public repository switch or public runtime exposure.
- No credential, billing, provider-route, or model-route changes.
- No real Cursor Composer, Codex/OpenClaw, provider, or host runtime execution
  is included in the packaged tests or release publication.
- Private profile runner shims, raw argv, prompts, transcripts, host paths,
  provider payloads, model routes, and raw runtime output remain outside
  committed Speculoos metadata.

## v0.5.14

## Added

- Added original-PR `post_merge_expected` contract validation to `merge-plan`.
  When a matching task file exists, the task must name the PR, base branch, head
  branch, merge actor, delete-branch policy, and exact-head source before merge.
- Added post-merge broker readback to `merge-execute`, verifying the closed
  merged PR, merge commit, merge actor, exact head SHA, and branch-deletion
  evidence after the GitHub merge API returns.
- Added optional `merge-execute --post-merge-metadata-commit` support for a
  strict local `.speculoos`-only metadata commit when the base branch is exactly
  at the merge commit.
- Added the conservative Moulinette local runner MVP with
  `moulinette run/status/pause/resume`, local-only run state, dirty-worktree
  guards, argv-only validation execution, and pause/resume control files.
- Added no-write platform planners for Tourniquet webhook/queue/policy/budget,
  Le Commis setup, and GitHub ruleset proposals.
- Added no-write product planners for Enchainements workflow-command files and
  Manege parallel execution coordination.

## Changed

- Reconciled Speculoos tracking so completed Zotero/Millefeuille bootstrap and
  Model a la Carte PR #40 reconciliation are not shown as open blockers.
- Kept the post-merge closeout path in the original PR/direct metadata lane so
  ordinary follow-up closeout PRs are no longer required for merge metadata.

## Boundaries

- No package-index publication.
- No public repository switch.
- No Vibe cloud/org API migration or new credential route.
- No live Tourniquet webhook, public endpoint, queue worker, or host daemon.
- No Le Commis GitHub App creation, installation, private key, or webhook
  secret setup.
- No GitHub ruleset or branch-protection change. A guarded broker apply was
  attempted for `speculoos` after Franck's 2026-07-11 approval and GitHub
  skipped both `dev` and `main` because branch protection is unavailable for
  this private personal repository on the current account plan.
- Stable promotion, tag creation, and GitHub Release publication are allowed for
  this `v0.5.14` train only by Franck's explicit 2026-07-11 approval.

## v0.5.13

## Added

- Added the Carte Blanche command surface for broader planning work: Fresque
  draft/status/critique/revise/ready/split, Croquis validation/readiness flows,
  Loupe artifact review basics, Feuilleton phased planning, Boussole and
  Compagnonnage profile commands, Embranchements, Epingles/Fil d'Ariane status,
  Reprise planning/review/apply guards, and a no-write Moulinette planner.
- Added artifact schema and validator coverage for the new planning artifacts.
- Added policy-gated dev-lane automation for exact-head Mergeguez review,
  Mergeguez app auto-merge to `dev`, and post-merge branch cleanup.

## Changed

- Made PR authoring, review, feature-branch merge, and stable-branch promotion
  actor policy explicit in repo-local metadata.
- Hardened publish, review, merge, auto-merge, and branch-cleanup planners so
  they report exact actor, base, head, SHA, and policy evidence before writes.
- Reconciled the Carte Blanche roadmap/checklist so current command coverage and
  remaining downstream dogfood tasks are visible before release.

## Fixed

- Added self-finalizing metadata closeouts so closeout PRs no longer create an
  ordinary `implementation` residue loop after they merge.
- Taught Plancha status to report `last_metadata_closeout` from the newest
  self-finalizing closeout instead of silently falling back to the last
  functional task.
- Added validation/release blockers for merged closeout PRs that still look like
  ordinary implementation residue.
- Dogfooded the closeout fix through the later Carte Blanche closeout/readback
  train so release prep starts from drift `0`.

## Boundaries

- No package-index publication.
- No public repository switch.
- No Vibe cloud/org API migration or new credential route.
- No ruleset, branch-protection, GitHub App permission, credential, model-route,
  or Le Commis setup change.
- Stable promotion, tag creation, and GitHub Release publication are allowed for
  this `v0.5.13` train only by Franck's explicit 2026-07-10 approval.

## v0.5.12

## Added

- Added `speculoos pr-sync` to reconcile already-open PR metadata, GitHub
  Project item state, and repo-local `.speculoos` YAML through one dry-run/apply
  flow.

## Changed

- Made Plancha readback demote clean-base merged closeout residue into last
  completed/closeout context instead of showing stale active work.
- Kept PR publication metadata updates minimal enough to dogfood on PR #140
  without rewrapping unrelated YAML.

## Fixed

- Closed the PR #140 metadata loop through PR #141 so `plancha-status` returns
  to idle before the next release train starts.

## Boundaries

- No package-index publication.
- No public repository switch.
- No Vibe cloud/org API migration or new credential route.
- No autonomous merge, tag creation, or GitHub Release publication; those remain
  gated behind separate approval for the dev-to-main promotion and release.
- Cross-repo runtime wrappers and Mergeguez listener host hardening remain
  OpenClaw/Mergeguez operations, not packaged Speculoos runtime code.

## v0.5.11

## Changed

- Made `plancha-status` lead with an operator summary for active task, stale
  surface state, drift, and the safe next action before the detailed readback.
- Demoted noisy local Vibe HTTP probe warnings when SQLite readback is healthy.
- Updated development-command examples to use the project venv explicitly.

## Fixed

- Made `surface-sync --close-merged-task` clear Vibe surfaces that use
  `current_task:` as well as legacy `task:` metadata.
- Reduced noisy YAML rewrapping during closeout metadata writes.
- Preserved closeout YAML blocks, top-level PR surfaces, and `validation:`
  lines when recording ordinary PR closeout metadata.
- Kept PR-style metadata closeouts classified separately from release closeouts
  so Plancha idle/readback stays clear after closeout trains.

## Boundaries

- No package-index publication.
- No public repository switch.
- No Vibe cloud/org API migration or new credential route.
- No autonomous merge, tag creation, or GitHub Release publication; those remain
  gated behind separate approval for the dev-to-main promotion and release.

## v0.5.10

## Added

- Added a `surface-sync --close-merged-task --apply` path that can clear
  repo-local active task metadata from explicit merged-PR, Project Done, and
  issue-closed evidence.
- Added `speculoos release-evidence` for local post-publication verification of
  annotated tag object SHAs and tag target commits.

## Changed

- Made Plancha status/readback treat merged closeout tasks as
  `last_closeout_task` instead of active `current_task` work.
- Made Plancha drift output more specific across committed Speculoos metadata,
  GitHub task fields, Project status, and the local Vibe mirror.

## Fixed

- Prevented completed release-closeout metadata from reappearing as active
  Plancha work after a release smoke test.
- Preserved YAML comments, quoting, and evidence strings containing `#`
  references when closeout sync updates repo-local metadata.
- Closed the v0.5.9 release metadata, PR #118 metadata, PR #120 metadata, and
  PR #121 metadata loops before preparing this release.

## Boundaries

- No package-index publication.
- No public repository switch.
- No Vibe cloud/org API migration or new credential route.
- No autonomous merge, tag creation, or GitHub Release publication; those remain
  gated behind separate approval for the dev-to-main promotion and release.

## v0.5.9

## Added

- Added `speculoos plancha-apply`, a narrow local Plancha/Vibe adapter that can
  create or reuse local project, repo, project-repo link, and task rows when
  explicitly run with `--apply`.
- Added richer `speculoos plancha-status` readback for committed Speculoos task
  metadata, linked GitHub PR/Project fields, matching local Vibe task rows, and
  drift warnings.

## Changed

- Kept local Plancha/Vibe state as a cockpit mirror while preserving committed
  `.speculoos` metadata and brokered GitHub evidence as canonical task truth.
- Documented that local Vibe row IDs remain private evidence and are not
  committed as durable metadata.

## Fixed

- Replaced ad hoc YAML field parsing in Plancha status paths with `PyYAML`
  backed parsing and declared `PyYAML>=6.0` as the runtime dependency.
- Sanitized task-id-derived local paths used by Plancha status/readback helpers.
- Closed the PR #110 and PR #112 Plancha metadata loops through PR #111 and
  PR #113 before preparing this release.

## Boundaries

- No package-index publication.
- No public repository switch.
- No Vibe cloud/org API migration or new credential route.
- No generalized non-PR write automation or worker-owned merge/publish
  authority.
- No release tag or GitHub Release is created by this release-prep PR; those
  remain gated behind the separate dev-to-main promotion and release approval.

## v0.5.8

## Fixed

- Prevented `surface-sync --dry-run --sync-github-project` from calling the
  GitHub Project broker for both issue and PR Project sync paths.
- Preserved live Project sync behavior when `--sync-github-project` is used
  without `--dry-run`.

## Changed

- Closed the PR #99 metadata loop through PR #100, recording the user_api merge,
  Project Done state, and deleted head branch before this stable tag.
- Hardened validation for main-hotfix backmerges by checking commit identity on
  the branch first-parent path instead of failing on historical commits already
  present on the other parent.

## Boundaries

- No package-index publication.
- No public repository switch.
- No new credential route or broadened GitHub write surface.
- Mergeguez check-run publishing remains host operational opt-in and is not
  required for this package release.

## v0.5.7

## Added

- Added real hosted `@mergeguez review` listener dogfood coverage on multiple
  low-risk Speculoos PRs.
- Added scheduled-listener operating documentation for running the review
  listener as small external service glue around the existing review-only
  broker command.

## Changed

- Made `mergeguez_review` the primary required PR-review source for Speculoos
  merges, with `self_managed` retained only as an emergency fallback.
- Kept `mergeguez_review` evidence anchored to broker-normalized live PR state,
  exact reviewed-head SHA, GitHub checks, review URL, command-comment URL, and
  blocking-finding counts.

## Fixed

- Closed the v0.5.6 release metadata loop before this train.
- Closed the hosted and scheduled listener dogfood metadata loops through
  PR #89, PR #90, and PR #93.

## Boundaries

- The scheduled listener service itself is host/OpenClaw operational glue, not
  packaged Speculoos runtime code.
- `self_managed` remains available only as an emergency fallback.
- No package-index publication.
- No public repository switch.
- No generalized non-PR write automation or worker-owned merge/publish
  authority.
- No Vibe cloud/org API migration or new credential route.

## v0.5.6

## Added

- Added the first-party `@mergeguez review` PR-command protocol for future
  review-only app-bot evidence.
- Added `mergeguez_review` evidence consumption from broker reviewer summaries,
  PR reviews, check runs, and commit statuses.

## Changed

- Removed active Pullfrog and CodeRabbit dependencies from Speculoos policy and
  active workflows; historical evidence parsing remains for old records.
- Made the required PR-review group accept exact-head `mergeguez_review` when
  present while preserving exact-head `self_managed` as the fallback until the
  hosted listener is dogfooded end to end.

## Fixed

- Closed the v0.5.5 release metadata loop before this train.
- Dogfooded the Mergeguez review fallback policy on PR #84 before cutting this
  release.

## Boundaries

- The hosted `@mergeguez review` PR-comment listener remains app-side follow-up
  work; this release ships the Speculoos-side protocol and evidence consumer.
- No active Pullfrog or CodeRabbit dependency; no billing was enabled.
- No public repository switch.
- No package-index publication.
- No generalized non-PR write automation or worker-owned merge/publish
  authority.
- No Vibe cloud/org API migration or new credential route.

## v0.5.5

## Added

- Added explicit metadata-only closeout mode so closeout PRs can record local
  validation and merge evidence without inventing bounded executor artifacts.
- Added self-managed PR reviewer evidence support through ignored local
  artifacts, exact reviewed-head SHA validation, severity/false-positive
  accounting, and `review-evidence` / `merge-plan` / `merge-execute`
  integration.

## Changed

- Made the required PR-review gate satisfiable by either hosted Pullfrog
  evidence or self-managed reviewer evidence for the exact PR head.
- Tightened self-managed reviewer artifact ergonomics with `schema_version`,
  normalized provider/route, token, cost, latency, and generated
  `human_summary` fields while preserving older artifact compatibility.

## Fixed

- Fixed historical PR #66 task metadata so broad `.speculoos` YAML parsing is
  clean again before this release train.
- Closed the self-managed reviewer and YAML hygiene metadata loops through
  PR #73, PR #75, and PR #77.

## Boundaries

- Hosted Pullfrog remains optional evidence only when already available; no
  Pullfrog billing or manual hosted rerun was enabled for this train.
- No public repository switch.
- No package-index publication.
- No generalized non-PR write automation or worker-owned merge/publish
  authority.
- No Vibe cloud/org API migration or new credential route.

## v0.5.4

## Added

- Added optional native Ponytail simplicity-review evidence so advisory review
  output can be recorded without vendoring Ponytail or making it a package
  dependency.
- Added local self-hosted Vibe / Plancha status reporting through
  `speculoos plancha-status`, keeping Vibe cloud/org OAuth out of scope.
- Added `speculoos cockpit-plan` as a dry-run planning boundary for bounded
  executor lanes.
- Added `speculoos cockpit-run` as the first bounded `local-command` executor
  adapter with clean-worktree, allowed-path, timeout, and evidence-capture
  checks.
- Added `speculoos closeout-evidence` to aggregate local post-merge evidence
  from merge execution, cockpit runs, validation, reviewer state, GitHub
  Project state, and branch cleanup.

## Fixed

- Returned the closeout-evidence dogfood metadata to idle after PR #66 and PR
  #67 merged, leaving `dev` clean before the release-prep loop.

## Boundaries

- No public repository switch.
- No package-index publication.
- No generalized non-PR write automation or worker-owned merge/publish
  authority.
- No Vibe cloud/org API migration or new credential route.

## v0.5.3

## Added

- Added brokered issue closeout through `speculoos close
  --sync-github-issue`, routing issue state updates through the allowlisted
  host-side Mergeguez `issue-update` path.
- Documented the current GitHub Release / `pipx install
  git+https://github.com/fr-meyer/speculoos.git@v0.5.3` install path while
  keeping package-index publication deferred.

## Fixed

- Let closeout flows close or reopen their GitHub issue without requiring
  container `gh` authentication or a separate GitHub connector.
- Kept issue closeout dry-run by default unless `--sync-github-issue` is
  explicitly supplied.
- Kept `close --sync-github-issue --dry-run` report facts and credential
  boundary checks consistent with the actual no-write path.

## Boundaries

- No package-index publishing.
- No public repository switch.
- No host GitHub config, project token, auth header, or token value is copied
  into Docker or printed in CLI output.

## v0.5.2

## Added

- Added explicit brokered GitHub ProjectV2 sync through
  `speculoos surface-sync --sync-github-project`, including issue/PR content
  selection, host-side Mergeguez broker routing, sanitized Project item
  results, and no token output.
- Added `github_project_sync_lint` during `speculoos validate` so missing
  ProjectV2 item metadata is visible when a broker sync path is available.

## Fixed

- Kept explicit `--pr` ProjectV2 sync from falling back to a recorded issue
  when both are present in local surface metadata.
- Preserved compatibility with older `project:` surface metadata blocks as well
  as newer `project_v2:` blocks.

## Boundaries

- Container `gh` remains unauthenticated by default.
- No host GitHub config, project token, auth header, or token value is copied
  into Docker or printed in CLI output.
- ProjectV2 writes require the explicit `--sync-github-project` flag and route
  through the allowlisted host-side Mergeguez broker.

## v0.5.1

## Added

- Added live `user_api` merge execution through `speculoos merge-execute`,
  including exact PR/base/head/SHA approval text, current-head Pullfrog and
  check gates, host-broker user-token merge execution, sanitized evidence, and
  `merged_by.login` verification.
- Added `speculoos review-trigger --reviewer pullfrog`, a guarded native
  command that re-reads live PR state before triggering Pullfrog through the
  narrow broker dispatch/comment paths.
- Added metadata for the low-risk `user_api` dogfood PR proving GitHub
  attribution to `fr-meyer`.

## Fixed

- Sanitized live merge evidence so token material is never reported.
- Kept Pullfrog retriggers behind exact PR/base/head/SHA checks and explicit
  `--confirm-trigger`.

## Boundaries

- No package-index publishing.
- No public repository switch.
- No token values, auth headers, device codes, or private host paths in repo
  files or CLI output.

## v0.5.0

## Added

- Added explicit Pullfrog reviewer-gate policy support with `required`,
  `optional`, and `disabled` modes.
- Added read-only live Pullfrog evidence normalization from broker PR-state
  payloads, including PR reviews, check runs, and commit statuses.
- Enforced required Pullfrog evidence in `merge-plan`: required Pullfrog now
  needs `--live-check`, must match the current PR head, and blocks on missing,
  pending, skipped, stale, unavailable, or failed evidence.
- Added `review-evidence --live-check` so the same live PR-state and Pullfrog
  evidence reader can be inspected outside merge planning.
- Added the read-only `user_api` broker status probe for sanitized GitHub App
  user-token availability reporting.

## Fixed

- Treat clean Pullfrog `COMMENTED` reviews such as "No new issues found" as
  approved evidence.
- Require clean Pullfrog evidence to belong to the current PR head SHA.
- Keep broker examples portable by avoiding host-local paths in committed docs.

## Boundaries

- No live user-authenticated merge execution.
- No token values, device codes, auth headers, or private host paths in repo
  files or CLI output.
- No package-index publishing.
- No public repository switch.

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
