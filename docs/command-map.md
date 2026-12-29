# Command Map

This document maps the current OpenClaw helper surface to the planned Speculoos
CLI surface.

Detailed parity status is tracked in `docs/loop-command-parity.md`.

## Boundary contracts

The CLI exposes a versioned `CommandRegistry` (`interface_version: 1`) so new
command families register parser builders and handlers without editing the root
parser's monolithic command block. Ritournelle's reducer state is exposed by
`ritournelle_core` (`interface_version: 1`), while scheduling, lease execution,
feature-to-`dev` integration, and bounded supervision each have independent
versioned seams in `ritournelle_scheduler`, `ritournelle_execution`,
`ritournelle_integration`, and `ritournelle_supervisor`. These seams preserve
the exact-head plan binding and keep later feature lanes in disjoint modules and
test surfaces.

## First Port

| Current helper | CLI command | Mode |
| --- | --- | --- |
| `scripts/speculoos-loop status` | `speculoos status` | read-only; basic local repo status ported |
| `scripts/speculoos-loop preflight` | `speculoos preflight` / `speculoos ready` | read-only; readiness gates plus current/legacy task-YAML hydration ported; explicit CLI values override metadata |
| `scripts/speculoos-loop validate` | `speculoos validate` | local checks; task-YAML validation hydration when CLI commands are omitted, private-data scan, and commit identity ported |
| manual PR wording gate | `speculoos publish-check` | PR body, commit message, changed-files list, exact PR-numbered or semantic task identity, release-flow wording, and publication-boundary checks |
| legacy publish + review request | `speculoos publish-review` | requires an explicitly enabled legacy review policy before any write, runs publish-check before writes, pushes through broker `push-branch`, creates/selects a PR through broker `create-pr`/`--pr`, requests exact-head Mergeguez review, rereads broker `pr-state`, and stops before merge |
| dependency and live PR-state handling | `speculoos publish-review` | treats any non-accepted or malformed publish-check/request-review report as blocking, validates an existing PR as the expected open non-draft repository/base/head before pushing, and revalidates repo/number/state/draft/base/head after review request |
| committed planning artifacts | `speculoos artifact validate` | read-only YAML/JSON schema and safety validation for Fresque, Croquis, Embranchements, Feuilleton, Ritournelle, Loupe, Épingles, Fil d'Ariane, and Moulinette artifacts |
| broad-objective draft | `speculoos fresque draft` | emits a proposed Fresque artifact without writing it |
| broad-objective critique | `speculoos fresque critique` | reads a Fresque artifact and reports weak points/questions without writing |
| broad-objective revision | `speculoos fresque revise` | emits a revised Fresque artifact proposal from sanitized answers/decisions without writing |
| broad-objective readiness | `speculoos fresque ready` | reads a Fresque artifact and reports PRêt-à-Coder ready/blocked state |
| broad-objective split | `speculoos fresque split` | reads an explicitly ready Fresque artifact and emits bounded candidate tasks/PRs without writing |
| broad-objective status | `speculoos fresque status` | reads and validates an existing Fresque artifact without writing |
| single-PR planning draft | `speculoos croquis draft` | emits a proposed Croquis implementation sketch without writing it |
| single-PR planning critique | `speculoos croquis critique` | reads a Croquis artifact and reports weak points without writing |
| single-PR planning revision | `speculoos croquis revise` | emits a revised Croquis artifact proposal without writing |
| single-PR planning readiness | `speculoos croquis ready` | reads a Croquis artifact and reports PRêt-à-Coder ready/blocked state |
| single-PR planning status | `speculoos croquis status` | reads and validates an existing Croquis artifact without writing |
| multi-PR episode draft | `speculoos feuilleton draft` | emits a proposed ordered Feuilleton episode artifact without writing it |
| multi-PR episode critique | `speculoos feuilleton critique` | reads a Feuilleton artifact and reports ordered-episode weak points without writing |
| multi-PR episode revision | `speculoos feuilleton revise` | emits a revised Feuilleton artifact proposal from sanitized episode patches without writing |
| multi-PR episode readiness | `speculoos feuilleton ready` | reads a Feuilleton artifact and reports multi-episode ready/blocked state |
| deterministic next-feature selection | `speculoos feuilleton next` | returns one dependency-satisfied planned episode with task/base/head identity, or a machine-readable blocked/exhausted reason, without writing |
| multi-PR episode advancement | `speculoos feuilleton advance` | proposes replay-safe claim (`planned -> in_progress`) or completion (`in_progress -> completed`) transitions and can write only the loaded artifact with explicit `--apply` guards |
| multi-PR episode status | `speculoos feuilleton status` | reads and validates an existing Feuilleton artifact, including normalized lifecycle and next-selection projection, without writing |
| deterministic project materialization | `speculoos ritournelle project-init` | rejects raw source parent segments and requires held no-follow descriptor reads of regular stage-0 Fresque/Feuilleton entries whose stable parent/leaf identity, index blob, and bytes match exact HEAD; dry-runs byte-stable per-episode contracts under `.speculoos/task-contracts/<project>/` with unique isolated heads plus run strategies, complete non-identity payload digests, explicit episode/task dependency identity, strict parent/dot/empty-component path rejection plus normalized blocked-path checks, and a mode-`0600` journal under Git-private repository storage, then preflights and applies the complete cross-root output set through held no-follow parent descriptors with nonblocking no-follow leaf reads, staged no-overwrite creation, post-read leaf identity/size/mode rechecks, live-parent/complete-set verification, exact-source gates immediately before commit and after complete-set verification, terminal destination/stage plus apply-state re-verification, and rollback with `--apply --confirm <project_plan_sha256>`; rejects ambiguous/cyclic/path-conflicting/non-dev/stale/overwrite-prone input and never starts workers or Git/PR/review/merge/release/external actions |
| replay-safe reducer step | `speculoos ritournelle step` | replays the Git-private append-only journal into reducer state, recomputes the immutable project plan, verifies the exact bound base commit, revalidates selected task-contract path/bytes/schema/identity/branch bindings, and dry-runs at most one typed transition with `step_plan_sha256`; apply appends exactly one event after `--confirm` while preserving journal mode `0600` and exact prior-byte checks; stops automatic advancement on stale base or contract drift, foreign active lease, pause, cancel, manual gate, timeout, or exhausted limits; rejects malformed/duplicate/out-of-order events during replay and never starts workers, worktrees, branches, publication, review, merge, or external writes |
| bounded Ritournelle supervisor | `speculoos ritournelle run` | plans by default. [Confirmed local execution](local-lane-execution.md) uses one journal, bounded parallel workers, optional feature commits and mandatory detached integration validation. |
| local controls | `speculoos ritournelle run --project ID --control status` | read status or watch one change. Pause, resume, prioritize, cancel and kill switch require a separate confirmation. |
| Workboard recovery | `speculoos ritournelle recover` | [Probe a card or correlate a saved intent and worker owner](workboard-bridge.md) against the installed Gateway. Only correlation may be persisted. |
| review-task draft | `speculoos loupe draft` | emits a proposed Loupe review-task artifact without writing it |
| review-task run | `speculoos loupe run` | reads a Loupe artifact and emits a categorized no-write review report |
| review-task handoff | `speculoos loupe handoff` | selects explicit findings for a no-write future Reprise handoff |
| finding ledger status | `speculoos epingles status` | reads an Épingles artifact and reports selected/resolved/outdated/failing finding counts without writing |
| evidence trail status | `speculoos fil-ariane status` | reads a Fil d'Ariane artifact and reports evidence trail/private-ref counts without writing |
| cockpit-run trail ingestion | `speculoos fil-ariane record-run` | validates private cockpit-run `0.2` evidence and proposes a sanitized entry; explicit confirmation plus an expected digest can write only under a non-symlinked Fil d'Ariane root through a no-follow parent descriptor |
| fix-pass planning | `speculoos reprise plan` | reads selected Épingles and emits an explicit no-write fix plan with target branch/head, allowed paths, validation, and stop conditions |
| fix-pass apply guard | `speculoos reprise apply` | reads selected Épingles and emits a no-write apply guard with approval, plan evidence, target branch/head, allowed paths, validation, and stop conditions |
| fix-pass verification | `speculoos reprise verify` | reads selected Épingles and emits proposed state transitions; optional digest-pinned cockpit-run evidence requires a replacement-object-independent exact-HEAD committed Épingles source, is verified through Compagnonnage, and can append one sanitized Fil d'Ariane entry only after explicit confirmation plus a validated exact-HEAD lock lifecycle |
| fix-pass review request planning | `speculoos reprise request-review` | reads selected Épingles and emits a no-write exact-head Mergeguez review request plan |
| automation-loop planning | `speculoos moulinette plan` | validates ready source artifacts, branch/head, paths, validation, shell policy, limits, profiles, and stop conditions before emitting a no-write loop plan |
| automation-loop local validation | `speculoos moulinette run/status/pause/resume` | records bounded local run state under `.speculoos/moulinettes/runs/`; runs validation commands without shell, push, PR, merge, release, credential, or model-route actions |
| bounded executor planning | `speculoos cockpit-plan` | checks the selected task's exact-HEAD metadata and enforces a declared required direct-evidence runtime gate bound to implementation handoff and the actual executor; no model calls or worker launch |
| bounded executor run evidence | `speculoos cockpit-run` | enforces the selected task's declared required runtime gate and rechecks captured HEAD before launch, runs one explicit argv-only `local-command`, writes the gate result in immutable per-run evidence plus a latest compatibility view, and can start a fresh contract-matched retry with recorded lineage; workers still cannot push, publish, review, or merge |
| model-profile list | `speculoos boussole list` | reads committed Boussole profile metadata without calling models |
| model-profile show | `speculoos boussole show` | resolves one inherited Boussole profile without writes |
| model-profile resolve | `speculoos boussole resolve` | resolves one workflow-step policy and can emit a no-secret, exact-head, policy- and sanitized-context-digested `model-a-la-carte` advisory shape with a recomputable request binding |
| model-profile evidence gate | `speculoos boussole evidence-check` | checks direct runtime evidence or an exact-byte digest-pinned advisory bundle plus externally supplied selection, context-digest, and request-digest pins against the selected profile's strict contract, without model calls or route writes |
| executor-profile list | `speculoos compagnonnage list` | reads committed Compagnonnage profile metadata without running executors |
| executor-profile show | `speculoos compagnonnage show` | resolves one Compagnon profile without private command material |
| executor-profile resolve | `speculoos compagnonnage resolve` | resolves one no-execution handoff policy for a mode, task, and optional Boussole profile |
| executor availability detect | `speculoos compagnonnage detect` | checks adapter availability through no-execution PATH lookup and emits no private command material |
| executor run evidence verification | `speculoos compagnonnage verify-run` | validates one immutable private cockpit-run `0.2` record and digest, resolves one compatible Compagnon/mode, and emits only bounded sanitized evidence without execution or writes |
| runtime contract gate | `speculoos runtime-gate check` | combines Boussole evidence-check (including advisory bundle/context/request correlation and selected executor-to-Compagnon-adapter binding) with Compagnonnage resolve/detect for one workflow step without model calls, executor runs, route writes, PRs, or merges |
| explicit tmux work session | `speculoos tmux-launch --session <id> --workdir <path> [--timeout-seconds <n>] [--confirm-start] -- <argv...>` | plans by default; after explicit confirmation, atomically starts one detached tmux session with one safely quoted, foreground-timeout-bounded command and reports only session plus command/workdir digests and timeout |
| branch/worktree strategy | `speculoos embranchements plan` | inspects git branch/worktree state and emits a no-write execution-location plan |
| review queue admission | `speculoos tourniquet plan` | emits no-write webhook/event, idempotency, duplicate-run, policy, and budget-counter schemas |
| PR-author app setup | `speculoos le-commis plan` | emits approval-gated GitHub App identity, permission, SecretRef, forced-bridge, and dogfood requirements without creating the app |
| GitHub ruleset proposal | `speculoos ruleset plan` | emits dry-run branch/ruleset requirements for Mergeguez review and conversation gates without applying GitHub admin settings |
| reusable workflow command | `speculoos enchainements plan` | emits workflow-command file layout, arguments, steps, next-step suggestions, and safety policy without writing files |
| parallel decomposition proposal | `python -m speculoos.parallel_planner < request.json` | reads schema-0.2 task claims and explicit time/review estimates from JSON, then emits a deterministic dependency/conflict stage proposal with reasons, source digests, and no mutation; requires human review before any materialization |
| parallel worktree coordination | `speculoos manege plan` | emits lane, worktree, evidence, budget, conflict-policy, and merge-sequencing proposals without creating worktrees |
| parallel worktree preparation | `speculoos manege apply` | creates local isolated lane worktrees and sanitized lane manifests only after `--confirm-apply`; no executors, pushes, PRs, merges, releases, or provider calls |
| parallel lane run evidence | `speculoos manege run` | runs explicit argv-only local commands inside one prepared lane worktree after `--confirm-run`, optionally gates the run with a Compagnon profile, writes bounded run evidence, and reports changed files without remote or provider actions |
| parallel lane handoff evidence | `speculoos manege handoff` | writes sanitized non-local Compagnon handoff evidence for Cursor/Codex-style lanes only after `--confirm-handoff`; no executor launch, host shell, provider call, push, PR, merge, or release |
| parallel lane launch gate | `speculoos manege launch` | consumes sanitized handoff evidence, verifies exact head/profile/runtime-gate expectations, and writes launch authorization evidence only after `--confirm-launch`; no Cursor/Codex session, host shell, provider call, push, PR, merge, or release |
| parallel runtime adapter contract | `speculoos manege runtime-adapter` | consumes sanitized launch authorization evidence, applies a supported evidence-only private runtime backend contract, and writes worker output evidence only after `--confirm-runtime-adapter`; role-bound Cursor attestation requires the confirmed `--runtime-invocation-evidence`, its inherited private correlation token, and `--expected-cursor-session-id`, then atomically consumes the token with a create-exclusive digest-only claim; no Cursor/Codex session spawn by Speculoos, host shell, provider call, push, PR, merge, or release |
| parallel private runtime invocation | `speculoos manege runtime-invoke` | consumes sanitized launch authorization evidence and exact lane head; confirmed role-bound Cursor runs require `code_model` or `fix_model`, tmux session identity, exact non-Fast Composer 2.5 catalog evidence, a new absolute private `--cursor-stream-json` path outside the runtime workdir, atomic session creation, a foreground wall-clock timeout, and one valid launched init event; committed evidence stores only private refs plus role/session/token/init digests—including the launched Cursor session-id SHA-256—not generated argv, runner paths, private paths, raw command/output, pushes, PRs, merges, or releases |
| parallel private session lifecycle refs | `speculoos manege session-ref` | records or lists sanitized private session lifecycle evidence for command-profile lanes; supports create, attach, running, complete, fail, cancel, and timeout states behind `--confirm-session-ref`; previous evidence must match the same launch/head/backend/profile, and fail/cancel/timeout require a safe reason code; committed evidence stores lifecycle state and `openclaw-private://` refs only, not raw argv, prompts, transcripts, host paths, provider payloads, model routes, or runtime output |
| parallel runtime worker output | `speculoos manege worker-output` | consumes sanitized launch authorization evidence and writes private-ref worker output plus changed-file evidence only after `--confirm-worker-output`; role-bound Cursor output fails closed unless the private expected session id hashes to the launched session digest committed by confirmed runtime invocation, the init event matches that id, and the inherited runtime token matches; an atomic create-exclusive consumption claim blocks sequential or concurrent token replay; no Cursor/Codex session spawn by Speculoos, host shell, provider call, push, PR, merge, or release |
| parallel multi-attempt worker registry | `speculoos manege worker-registry` | summarizes same-lane launch, session-ref, worker-output, and admitted run evidence into one sanitized task-flow registry after `--confirm-registry`; reports whether the lane is still active, needs a follow-up handoff, is ready for admission, or is already completed without committing prompts, transcripts, host paths, provider payloads, model routes, or raw runtime output |
| parallel follow-up handoff gate | `speculoos manege handoff-gate` | consumes sanitized worker-registry evidence, requires a new handoff id plus a non-local `agent_handoff` Compagnon, and writes follow-up handoff evidence only when the registry shows a terminal non-admittable attempt; blocks active sessions, admission-ready worker output, completed runs, head drift, and id reuse without launching an executor, host shell, provider call, push, PR, merge, or release |
| parallel worker admission | `speculoos manege admit-worker` | consumes reviewed private-ref worker output evidence, optionally requires completed private session lifecycle evidence, rechecks exact lane head and changed files, and writes normal run evidence only after `--confirm-admission`; no Cursor/Codex session spawn, host shell, provider call, push, PR, merge, or release |
| parallel integration gate | `speculoos manege gate` | compares lane run evidence, blocks changed-file overlaps by default, and reports serialized integration requirements without writing, pushing, opening PRs, merging, or calling providers |
| parallel integration sequence | `speculoos manege sequence` | reads lane run evidence and manifests, reports a serial lane order, flags stale lane bases that need rebase, and performs no rebase, push, PR, merge, release, or provider action |
| parallel lane rebase | `speculoos manege rebase` | rebases one stale local lane only after `--confirm-rebase`, exact old-head verification, and dirty-payload checks; writes sanitized rebase evidence and invalidates old run/review evidence until a fresh lane run and exact-head review exist |
| parallel integration reporting | `speculoos manege report` | summarizes batches of lane run evidence, accepts fresh lanes, rejects stale/rebase-invalidated/overlapping lanes with reasons, and performs no rebase, push, PR, merge, release, or provider action |
| parallel lane integration | `speculoos manege integrate` | verifies one completed lane against base freshness, exact PR head SHA, and merge-plan review evidence before optionally delegating to auto-merge and branch-cleanup execution with explicit confirmation |
| parallel worktree lifecycle | `speculoos manege status` / `speculoos manege teardown` | inspects lane manifests/worktrees without writes and removes local lane worktrees only after `--confirm-teardown`, refusing non-evidence changes unless explicitly overridden |

## Dry-Run Planners

| Current helper | CLI command | Mode |
| --- | --- | --- |
| `scripts/speculoos-loop start` | `speculoos start --dry-run` | dry-run planner ported |
| `scripts/speculoos-loop surface-sync` | `speculoos surface-sync --dry-run` | dry-run planner ported |
| `scripts/speculoos-loop close` | `speculoos close --dry-run` | dry-run planner ported |
| `scripts/speculoos-loop debrief` | `speculoos debrief --dry-run` | dry-run planner ported |
| `scripts/speculoos-loop release-plan` | `speculoos release-plan --dry-run` | dry-run planner ported |
| release tag evidence capture | `speculoos release-evidence --release-tag <tag>` | local annotated-tag evidence or explicit broker dry-run readback |
| actor policy selection | `speculoos actors select --role merge_actor` | dry-run actor selection ported |
| user_api merge planning | `speculoos merge-plan --pr <n> --expected-head-sha <sha> --actor user_api` | dry-run merge planner ported; no auth or merge execution |
| review evidence readiness | `speculoos review-evidence --json` | read-only local evidence model ported |
| retired reviewer trigger | `speculoos review-trigger` | disabled compatibility command |
| exact-head review | `speculoos request-review --reviewer pullfrog` | [Inspect live review threads, verify a pinned receipt or submit one confirmed broker request](pullfrog-review.md). The committed policy rejects legacy requests. |
| app-bot review evidence | `@mergeguez review` / `mergeguez_review` | protocol documented in `docs/mergeguez-pr-command-protocol.md`; Speculoos consumes exact-head broker evidence from hosted Mergeguez reviews, check runs, or statuses |
| simplicity review evidence | `speculoos simplicity-check --json` | optional Ponytail-style warn-only over-engineering evidence |
| ready frontier scheduler | `speculoos ritournelle ready-frontier --json` (planned CLI surface) | deterministic dependency/conflict/resource/budget selection with explicit starvation and blocker reasons; no dispatch |
| worker-pool admission/backpressure | `speculoos ritournelle worker-pool --json` (planned CLI surface) | deterministic capacity/queue/lease/heartbeat/retry/recovery proposal; no worker launch, lease mutation, or Workboard dispatch |
| Workboard dispatch/reconciliation | `speculoos ritournelle workboard-dispatch --json` (planned CLI surface) | policy/confirmation-gated dispatch plus claim/session/attempt/heartbeat/proof/closeout reconciliation proposals; no implicit worker launch |
| Workboard launch recovery | `speculoos.workboard_dispatch.reconcile_workboard_dispatch` (Python seam) | private intent + verified installed-Gateway reader or offline injected reader + confirmed reservation-journal correlation; no release, worker-output admission or redispatch |
| Workboard surface plan/status | `speculoos workboard-surface --json` (planned CLI surface) | no-write deterministic task/contract digest mapping; Workboard card ids remain replaceable and Speculoos remains authoritative; see `docs/workboard-bridge.md` |
| local Plancha surface status | `speculoos plancha-status --json` | read-only local Vibe HTTP probe plus SQLite status/mapping report |
| local Plancha task mapping | `speculoos plancha-task --task <id> --title <title> --json` | dry-run local Vibe task/workspace mapping plan; no Vibe writes |
| local Plancha task apply | `speculoos plancha-apply --task <id> --title <title> --apply --json` | explicit local Vibe SQLite project/repo/task write; no GitHub or repo metadata writes |
| repo-local merged task closeout | `speculoos surface-sync --close-merged-task --apply` | explicit repo metadata write after merged PR, Done Project item, and closed issue evidence |
| live PR state check | `speculoos merge-plan --live-check --broker-repo speculoos --broker-with-project-token` | read-only GitHub PR state and checks through broker |
| user_api auth lane status | `speculoos auth status --actor user_api --json` | read-only auth/broker shape report; no credential lookup, device flow, token minting, or merge |
| issue closeout | `speculoos close --sync-github-issue --issue <n>` | guarded live issue update through Mergeguez `issue-update` |

## Later Explicit-Write Adapters

Future write-capable commands must follow this pattern:

1. Read repo metadata and live surface state.
2. Produce a dry-run plan with exact target IDs, branch names, and expected
   SHAs.
3. Require explicit approval.
4. Execute through a configured actor profile.
5. Verify live state and record evidence.

Do not make write adapters the default behavior of the first CLI release.

## Local Plancha Apply

`speculoos plancha-apply` is the narrow local write adapter for the self-hosted
Vibe cockpit surface. Without `--apply`, it reports the same kind of plan as
`plancha-task`. With `--apply`, it creates or reuses:

- a local Vibe project;
- a local Vibe repo row and `project_repos` link;
- a local Vibe task row for the Speculoos task.

It does not create GitHub issues, PRs, Project items, branches, workspaces,
sessions, or repo metadata. The returned local Vibe IDs are operator evidence;
committed `.speculoos` metadata and brokered GitHub evidence remain canonical.

`speculoos plancha-status` is the companion readback view. It reads committed
`.speculoos` task/GitHub/Vibe metadata, then opens local Vibe SQLite in read-only
mode and leads with an `operator` summary for active task, stale surface state,
drift, and safe next action. It also reports the matching Vibe task row when the
row can be matched by Vibe task id, Speculoos task id, or task title. The
`readback.drift` list warns on mismatched task title, branch, PR, Vibe task id,
or missing local task row.
Merged release-closeout tasks are exposed separately as
`readback.last_closeout_task` instead of active `current_task`.

`speculoos surface-sync --close-merged-task` is the repo-local closeout write
adapter for the same surfaces. It defaults to a dry-run plan. With `--apply`, it
clears active task pointers from `.speculoos/manifest.yaml`,
`.speculoos/surfaces/github.yaml`, and `.speculoos/surfaces/vibe-kanban.yaml`,
then records merged/Done evidence in the task file. It requires explicit merge
commit, Project `Done`, and closed issue evidence when the task has an issue.

## Release Evidence

`speculoos release-evidence` captures the local git tag facts needed for release
metadata closeout. It requires an annotated tag, records `<tag>^{tag}` as the
tag object SHA, records `<tag>^{}` as the target commit, and can check that
target against `--expected-target`. For a private clone with unavailable or
stale tags, explicit `--broker-command` / `--broker-repo` inputs verify the
existing tag, GitHub Release, stable branch, and exact target through a broker
release dry-run. The broker path never writes release state and never fabricates
a local tag object SHA.

## Brokered Issue Closeout

The same broker lookup also applies to `speculoos publish-review`. Supply
`--broker-command` if your wrapper is outside the trusted `PATH`.

`speculoos close` remains a dry-run planner by default. When explicitly called
with `--sync-github-issue`, it can close or reopen the recorded issue through
the configured host-side broker:

```bash
speculoos close --task pr-051-example --pr 52 --issue 51 \
  --sync-github-issue \
  --broker-command mergeguez \
  --broker-repo speculoos \
  --json
```

Issue closeout and ProjectV2 sync look for `mergeguez` on `PATH`. If you
relied on automatic detection of a host wrapper, add its directory to the
trusted `PATH` or pass `--broker-command "$BROKER"` with `BROKER` set to the
wrapper's absolute path in your local environment. Issue closeout runs
`mergeguez issue-update` through that broker.

`speculoos validate` checks for `mergeguez` on `PATH` before warning about
an unsynced ProjectV2 item.

## user_api Merge Lane

The merge lane is designed around:

```bash
speculoos merge-plan --task pr-123-example --pr 123 --expected-head-sha <sha> --actor user_api
speculoos auth status --actor user_api --json
speculoos merge-execute --task pr-123-example --pr 123 --expected-head-sha <sha> --approval "<exact approval>"
```

`merge-plan` now exists as a no-write command that validates the PR number,
expected head SHA, selected merge actor profile, normalized review evidence,
optional `post_merge_expected` task metadata, and optionally live PR state
through the broker. `auth status` reports which generic actor profile and broker
shape would be used, without inspecting private host config or credentials.
`merge-execute` re-runs the live gates, requires exact approval text, performs
the brokered merge, reads post-merge PR state, and defaults to creating a strict
local `.speculoos`-only metadata commit when a task `post_merge_expected`
contract is present and the base branch is exactly at the verified merge commit.
Use `--no-post-merge-metadata-commit` to opt out deliberately. The design requirement is stable: exact
PR/head-SHA checks first, explicit approval second, private host-side
authorization third, and sanitized evidence after execution.

### Parallel decomposition proposal input

`python -m speculoos.parallel_planner` reads one JSON object from stdin with
`contracts` (the source-bound schema-0.2 task contracts), `estimates` (one
`estimated_minutes` and `estimated_review_lines` object per task id),
`max_parallel`, and `resource_limits` (capacity for each shared resource).
Changing estimates produces a new proposal digest. The report retains every
declared dependency, explains claim conflicts and stage delays, and separately
shows the DAG critical path and the duration of its proposed stages. Selection
uses a deterministic heuristic over critical path, immediate claim overlap,
shared test commands, review size, and integration class; estimates are advisory,
not a guarantee of elapsed time or an optimal schedule. It treats completed
contracts as satisfied evidence and schedules only planned/ready contracts.
Shared test commands are reported by digest rather than copied into the report.
The input validator checks each contract's internal source identity; it does
not read Git to prove current blob freshness. It does not create tasks, change
the Feuilleton, reserve resources, or authorize workers. A reviewer may revise
the JSON and rerun or reject the proposal; a later materialization boundary
must revalidate live source blobs, contract identity, and approval.
