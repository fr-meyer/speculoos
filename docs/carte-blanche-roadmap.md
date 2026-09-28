# Carte Blanche Roadmap

## Purpose

Carte Blanche is the next Speculoos product expansion after `v0.5.12`.
Speculoos already has useful PR-gated workflow mechanics: repo status,
preflight gates, validation, dry-run planners, Plancha readback, review
evidence, merge gates, release gates, and closeout evidence.

It does not yet provide the higher-level planning and execution surface needed
for large agent-assisted engineering work: broad objective refinement, small
implementation sketches, serialized phases, first-class review tasks, reusable
workflow sequences, model-selection policy, explicit branch/worktree routing,
executor rosters, traceable evidence, findings, and bounded automation.

Carte Blanche names those missing product modes in Speculoos' own vocabulary.
The terms are French-forward but deliberately readable to English-speaking
users.

## Public Vocabulary

Use display names in documentation and UI copy. Use ASCII slugs in commands,
YAML fields, and filenames.

| Area | Display name | Slug |
|---|---|---|
| Product expansion umbrella | Carte Blanche | `carte-blanche` |
| Big objective / epic | Fresque | `fresque` |
| Single-PR planning | Croquis | `croquis` |
| Readiness gate | PRêt-à-Coder | `pret-a-coder` |
| Multi-step phases | Feuilleton | `feuilleton` |
| Review task | Loupe | `loupe` |
| Workflow commands | Enchaînements | `enchainements` |
| Branch/worktree/run location | Embranchements | `embranchements` |
| Model profiles / model choice | Boussole | `boussole` |
| One executor profile | Compagnon | `compagnon` |
| Executor registry / lane system | Compagnonnage | `compagnonnage` |
| Evidence / trace log | Fil d'Ariane | `fil-ariane` |
| Findings / verification comments | Épingles | `epingles` |
| Guarded autonomous loop | Moulinette | `moulinette` |
| Retry / fix pass | Reprise | `reprise` |
| Parallel loop pattern | Manège | `manege` |
| Queue / gate variant | Tourniquet | `tourniquet` |
| Recurring scheduled loop | Ritournelle | `ritournelle` |

## Current Speculoos State

Speculoos currently has the core PR-gated workflow surface:

- `status`, `preflight`, `ready`, and `validate`
- `start`, `cockpit-plan`, and `cockpit-run`
- surface sync, PR sync, Plancha status/apply/readback
- review evidence, Mergeguez review evidence, self-managed fallback evidence
- merge planning/execution gates and post-merge metadata closeout
- release planning/evidence/closeout gates

Carte Blanche MVP surfaces that now exist:

- Fresque draft, critique, revise, ready, split, and status
- Croquis draft, critique, revise, ready, verify-output documentation, and
  status
- Feuilleton draft, critique, revise, ready, advance, and status
- Ritournelle exact-HEAD project initialization with byte-stable task
  contracts in a dedicated non-conflicting namespace, unique isolated heads,
  complete payload and dependency identity, strict parent/dot/empty-component
  path rejection with normalized policy checks, a Git-private journal, and
  descriptor-safe rollback-capable confirmed apply
- Loupe draft, run, and selected-Épingle handoff
- Embranchements branch/worktree planning
- Boussole per-step model-profile metadata resolution
- Compagnonnage executor-profile metadata resolution
- Fil d'Ariane and Épingles status readback
- Reprise plan/apply/verify/request-review no-write lanes
- Moulinette plan plus conservative local run/status/pause/resume validation
  loop
- Tourniquet webhook/queue/policy/budget no-write planning
- Le Commis GitHub App setup no-write planning
- GitHub ruleset/branch-protection no-write planning
- Enchaînements reusable workflow-command no-write planning
- Manège parallel-worktree coordination no-write planning

Remaining depth is no longer the first MVP surface. The important future work
is richer live execution, evidence writing, and admin-gated rollout:

- live webhook service and durable queue after Tourniquet policy/budget
  hardening
- Le Commis GitHub App creation, installation, host config, secrets, webhook,
  and dogfood, all approval-gated
- GitHub ruleset or branch-protection application, approval-gated
- richer Plancha/Vibe cockpit views for artifacts, assignments, timelines,
  execution history, and collaboration
- evidence support for more executor adapters after Compagnonnage and
  Fil d'Ariane proved the shared `cockpit-run` contract with `local-command`
- optional Moulinette auto-commit only after validation passes
- Ritournelle reduction, lane preparation, execution, publication, review,
  integration/closeout continuation, and bounded recurring supervision after
  deterministic project initialization
- future release packaging for the merged closeout, review, Moulinette, and
  planner slices

## Product Principles

1. **No-write first.** New modes start as read-only or proposal-writing
   commands before they can affect branches, worktrees, external surfaces, or
   commits.
2. **Artifact before execution.** Automated work cannot start until a Fresque,
   Croquis, Feuilleton, or Loupe artifact has acceptance criteria, allowed
   paths, validation, Boussole policy, Compagnon policy, Embranchements, and
   stop conditions.
3. **Run location is explicit.** A task must say whether it runs in the current
   branch, a new branch, a new worktree, or an existing worktree.
4. **Model choice is step-specific.** Planning, critique, review, verification,
   orchestration, and implementation handoff may use different models.
   Selection should be profile-backed and may delegate ranking to
   `model-a-la-carte`.
5. **Worker output is evidence, not truth.** Executors can propose code and
   evidence. Speculoos validates and records; the human-approved lane decides
   publish, merge, release, and external writes.
6. **Reviewer and fixer authority are separate.** Mergeguez review evidence can
   block or clear a merge gate, but it does not grant code-writing authority.
   Fixes are a separate Reprise or Moulinette lane with explicit scope,
   validation, commit policy, and fresh review on the new head.
7. **Conversation is owned explicitly.** Speculoos owns workflow state,
   artifacts, gates, and structured blockers. Exactly one conversation owner
   owns human questions for a run and writes sanitized answers back into the
   artifact.
8. **Autonomy is bounded.** A Moulinette run must have max iterations, max
   parallel runs, allowed paths, shell policy, model/cost budget, timeout,
   auto-commit policy, and no auto-push/merge by default.
9. **Private facts stay private.** Do not commit tokens, SecretRefs, host paths,
   raw prompts, raw model output, local Vibe SQLite facts, or raw executor logs.
10. **Documentation ships with the slice.** When commands, evidence schemas, or
    workflow contracts change, the same PR should refresh the developer install
    path plus the relevant command map, artifact schema reference, and roadmap
    or checklist entry.

## Workflow Runtime Enforcement

The current Carte Blanche surface can describe model and executor intent, but
it does not yet enforce every runtime decision end to end. The next enforcement
sequence should make the model, executor, run location, and parallel lane
choice auditable before a worker starts and verifiable after it finishes.

Target progression:

1. **Strict Boussole contracts.** Per-step `strict_contract` metadata and
   `speculoos boussole evidence-check` first gated sanitized direct runtime
   evidence. The next depth slice adds a no-call advisory-bundle path: resolve
   emits exact-head policy, sanitized-context, and recomputable request-binding
   digests, while evidence-check accepts only an immutable bundle digest plus a separately
   supplied recommendation id and request binding. Planning, critique, review,
   verification, summarization, and
   implementation handoff can therefore enforce direct or advisory evidence
   without trusting a bundle's own approval claim. Moulinette already calls the
   shared runtime gate; Cockpit planning and execution now enforce declared
   direct evidence from exact-HEAD task metadata. Automatic model-evidence
   capture, review-request enforcement, and future executor adapters remain.
2. **Cursor Composer Compagnon.** Landed profile metadata records allowed modes,
   compatible Boussole profiles, permission tier, timeout and evidence
   expectations, while private host command material stays outside the repo.
   `manege handoff` can emit sanitized Cursor/Codex handoff evidence, and
   `manege launch` can now gate launch authorization evidence without embedding
   private host commands or worker output.
3. **Execution gate wiring.** First wiring slice landed with
   `speculoos runtime-gate check`, which combines Boussole evidence-check with
   Compagnonnage profile/mode/availability checks, plus `moulinette run`
   enforcement when a committed artifact declares `runtime_gate.required: true`.
   Cockpit planning and execution now call the same gate for required
   `.speculoos/tasks/<task-id>.yaml` declarations, bind the actual executor
   adapter and both implementation-handoff dimensions, and recheck HEAD before
   worker launch even when no gate is required. Remaining work includes
   review-request task/artifact binding, automatic model-evidence capture,
   Cockpit advisory pins, and future executor adapters. Worker output remains
   evidence, not merge authority.
4. **Manège apply.** Landed as `speculoos manege apply`: a dry-run-by-default,
   `--confirm-apply`-gated adapter that creates isolated local worktrees and
   per-lane manifests from a safe lane plan. It avoids executor spawn, push, PR,
   merge, release, credential, ruleset, and provider writes.
5. **Manège run.** Landed as `speculoos manege run`: a dry-run-by-default,
   `--confirm-run`-gated lane runner that executes explicit argv-only local
   commands inside one prepared lane worktree, writes bounded run evidence, and
   reports changed files. Compagnon-backed profile gating also landed here:
   `manege run --compagnon ...` resolves the committed Compagnonnage profile,
   optionally checks adapter availability without executing it, blocks
   mismatched mode/profile usage, and records sanitized executor-profile
   evidence. Live command execution remains limited to the `local-command`
   adapter.
6. **Manège handoff.** Landed as `speculoos manege handoff`: a
   dry-run-by-default, `--confirm-handoff`-gated evidence writer for non-local
   Compagnon adapters such as `codex-handoff` and `cursor-composer`. It validates
   one prepared lane manifest, resolves a compatible Compagnon profile,
   optionally runs no-execution availability detection, and writes sanitized
   `handoff-<id>.json` evidence without launching Cursor, Codex/OpenClaw
   sessions, host shells, providers, pushes, PRs, merges, releases, credentials,
   or rulesets.
7. **Manège launch gate.** Landed as `speculoos manege launch`: a
   dry-run-by-default, `--confirm-launch`-gated authorization evidence writer
   for non-local Compagnon handoffs. It consumes one `handoff-<id>.json`
   artifact, verifies exact lane HEAD, task/lane/profile/runtime-gate
   expectations, and writes sanitized `launch-<id>.json` evidence without
   launching Cursor, Codex/OpenClaw sessions, tmux, host shells, providers,
   pushes, PRs, merges, releases, credentials, or rulesets.
8. **Manège runtime adapter.** Landed as `speculoos manege runtime-adapter`: a
   dry-run-by-default, `--confirm-runtime-adapter`-gated evidence writer for
   supported private runtime backend contracts. It consumes one
   `launch-<id>.json`, verifies the adapter contract and lane state, and writes
   sanitized `worker-<id>.json` evidence with private output refs and changed
   files without launching Cursor, Codex/OpenClaw sessions, tmux, host shells,
   providers, pushes, PRs, merges, releases, credentials, model routes, or
   rulesets.
9. **Manège runtime invocation.** Landed as
   `speculoos manege runtime-invoke`: a dry-run-by-default,
   `--confirm-invoke`-gated private adapter boundary that consumes launch
   evidence, verifies the backend contract and exact lane head, and invokes one
   explicit argv-style operator-local command or a backend-scoped command
   profile. Committed evidence records only private refs, profile metadata, byte
   counts, SHA-256 digests, changed files, and follow-up evidence requirements;
   generated argv, raw command material, raw output, prompts, transcripts, host
   paths, credentials, provider payloads, model routes, pushes, PRs, merges,
   releases, and worker admission remain outside this gate.
10. **Parallel integration gate.** Landed as `speculoos manege gate`: a no-write
   evidence gate that compares lane changed-file evidence before integration,
   blocks overlapping writes unless an explicit conflict policy allows
   serialization, and points the operator back to fresh validation plus
   exact-head review before each accepted lane merge.
11. **Controlled lane sequencing.** Landed as `speculoos manege sequence`: a
   no-write rebase/merge sequencing report that reads run evidence plus lane
   manifests, detects stale lane bases, emits a serial integration order, and
   keeps actual rebase, branch update, PR, merge, release, ruleset, credential,
   and provider actions out of the sequencing report.
12. **Controlled lane integration.** Landed as `speculoos manege integrate`: a
   dry-run-by-default per-lane integration gate that consumes one completed
   lane run evidence file, verifies the lane branch and base freshness, requires
   an exact PR head SHA plus live `merge-plan` review evidence, and can delegate
   to `auto-merge-execute` plus `branch-cleanup-execute` only behind explicit
   confirmation flags. It blocks stale bases instead of rebasing automatically,
   because rebase changes the exact reviewed head.
13. **Controlled lane rebase.** Landed as `speculoos manege rebase`: a
   dry-run-by-default, `--confirm-rebase`-gated local rebase command for one
   stale lane. It verifies the exact old lane head, refuses non-evidence dirty
   worktree changes, writes sanitized rebase evidence, and marks old run/review
   evidence invalid until a fresh post-rebase run and exact-head review exist.
14. **Integration reporting.** Landed as `speculoos manege report`: a no-write
    batch report that reads lane run evidence plus manifests, accepts fresh
    lanes, rejects stale, missing, overlapping, incomplete, or
    rebase-invalidated lanes with reasons, and points accepted lanes to
    exact-head review plus `manege integrate`.

The process UI can use tmux, OpenClaw sessions, or host-native terminals, but
Speculoos should treat those as adapters. Git worktrees, lane manifests,
evidence refs, and merge sequencing are the durable source of truth.

## Mode Targets

### Conversational Bridge

Goal: let a human conversation feel natural without making chat history the
source of truth.

Speculoos should emit structured blockers, questions, and prompt/context
packets. A conversation owner, initially OpenClaw, asks the human in natural
language, interprets the answer, and writes sanitized structured answers back
to the artifact. The LLM or coding agent is an adapter used by the conversation
owner; it is not the authority for workflow state.

Default orchestration metadata:

```yaml
orchestration:
  workflow_owner: speculoos
  conversation_owner: openclaw
  agent_adapter: codex
  model_profile: boussole/planning
```

Only one `conversation_owner` may be active for a run. Other surfaces may read
the artifact, but they must not ask parallel duplicate questions unless
ownership is handed off explicitly.

Repo-safe artifacts may store sanitized questions, answers, decisions,
assumptions, risks, readiness state, and evidence refs. Raw chat transcripts,
raw prompts, raw model output, executor logs, private host paths, and local
surface details stay outside the repo. If raw conversation evidence is needed,
the committed artifact may include only a sanitized private reference and
checksum.

### Fresque

Goal: preserve broad intent across specs, tickets, plans, executions, and
review comments.

Proposed commands:

- `speculoos fresque draft`
- `speculoos fresque critique`
- `speculoos fresque revise`
- `speculoos fresque ready`
- `speculoos fresque split`
- `speculoos fresque status`

Outputs:

- living mini-specs
- tickets with acceptance criteria
- ticket dependency graph
- execution records
- Épingles and verification state
- implementation-discovery updates
- PRêt-à-Coder report

### Croquis

Goal: convert a bounded user objective into a single-PR implementation sketch.

Proposed commands:

- `speculoos croquis draft`
- `speculoos croquis critique`
- `speculoos croquis revise`
- `speculoos croquis ready`
- `speculoos croquis verify`
- `speculoos croquis status`

Outputs:

- file/symbol/context inventory
- exact scope and non-goals
- implementation steps
- expected tests/validation
- allowed paths
- risks and weak points
- readiness report for Compagnon handoff
- future verification report with acceptance, path, validation, and finding
  results backed by evidence references

### Feuilleton

Goal: split larger work into ordered episodes with verification between them.

Proposed commands:

- `speculoos feuilleton draft`
- `speculoos feuilleton status`
- `speculoos feuilleton critique`
- `speculoos feuilleton revise`
- `speculoos feuilleton ready`
- `speculoos feuilleton next`
- `speculoos feuilleton advance`

Outputs:

- episode list with dependencies and normalized `planned`, `in_progress`,
  `blocked`, `completed`, or `skipped` lifecycle state
- per-episode objective, task/base/head identity, acceptance, allowed paths,
  validation, and run location
- deterministic one-episode next selection or a blocked/exhausted reason
- carry-forward decisions from completed episodes
- adaptation history

Current implemented slices:

- `speculoos artifact validate --kind feuilleton`
- `speculoos feuilleton draft`
- `speculoos feuilleton status`
- `speculoos feuilleton critique`
- `speculoos feuilleton revise`
- `speculoos feuilleton ready`
- `speculoos feuilleton next`
- `speculoos feuilleton advance` with replay-safe artifact-only claim and
  completion transitions

Historical schema `0.1` draft artifacts remain readable without episode task/base
identity, but emit migration warnings and cannot become selectable or executable
until explicit identity and ready state are recorded. Feature execution bases
fail closed unless they are `dev`.

Remaining Feuilleton work:

- external execution handoff for running episode validation and starting follow-up
  work after the artifact-only advancement gate

### Loupe

Goal: make review a first-class task, not only a merge gate.

Proposed commands:

- `speculoos loupe draft`
- `speculoos loupe run`
- `speculoos loupe handoff`
- `speculoos loupe verify-fixes`

Outputs:

- reviewed target: diff, branch, PR, commit range, or paths
- findings categorized as bug, performance, security, clarity, and
  maintainability
- severity, affected paths, and evidence
- selected Épingles for fixer handoff
- resolved, outdated, accepted-risk, or still-failing status after fixes

Loupe and Mergeguez review should never directly push fixes. They produce
findings and review evidence. `loupe run` is no-write: it reads a Loupe artifact
and emits categorized findings plus an updated artifact proposal. `loupe
handoff` is also no-write: it selects explicit findings into a future Reprise
handoff shape. A human or policy-approved workflow must still control which
Épingles enter a fixer lane and when fixes are applied.

### Enchaînements

Goal: allow reusable processes without hard-coding one workflow.

Proposed committed layout:

```text
.speculoos/enchainements/<workflow-id>/workflow.yaml
.speculoos/enchainements/<workflow-id>/commands/<command-id>.md
```

Command metadata should include:

- description
- argument hints
- next-step suggestions
- allowed modes
- default Boussole profile
- output artifact type
- safety policy

Current implemented slice:

- `speculoos enchainements plan` emits the proposed workflow id, command file
  layout, arguments, workflow steps, next-step suggestions, default Boussole
  profile, output artifact, and safety policy without writing files.

Remaining Enchaînements work:

- an explicit artifact writer for approved workflow-command files
- command discovery/status once files exist
- execution-mode routing that can hand off to planner, reviewer, executor, or
  verifier lanes without bypassing approval gates

### Embranchements

Goal: make execution location an explicit, inspectable contract.

Proposed strategies:

- `current-branch`
- `new-branch`
- `new-worktree`
- `existing-worktree`
- `carry-uncommitted-to-new-worktree`

Proposed commands:

- `speculoos embranchements plan`
- `speculoos embranchements prepare`
- `speculoos embranchements status`
- `speculoos embranchements cleanup-plan`

Default policy:

- do not carry uncommitted changes unless explicitly requested
- do not delete worktrees automatically
- do not commit host-specific absolute paths
- record public branch names and relative repo paths only when safe
- keep setup/teardown output in private run evidence unless sanitized
- feature PRs target `dev`
- `main` is the stable release branch
- only release/promotion PRs target `main`
- tags and GitHub Releases are cut from `main`

### Boussole

Goal: specify the model or model-selection policy per workflow step.

Proposed committed layout:

```text
.speculoos/boussole.yaml
```

Profile modes:

- `profile`: use a named profile such as `balanced`, `frontier`, `cheap`, or a
  project-defined profile
- `custom-profile`: inherit from a profile and override selected steps
- `single-model`: use one model route for all steps
- `advisory`: ask `model-a-la-carte` for ranked recommendations before
  resolving the step

Required step keys:

- `orchestration`
- `planning`
- `critique`
- `review`
- `verification`
- `summarization`
- `implementation_handoff`
- `fallback`

Landed Boussole depth:

- strict contracts accept direct `boussole-runtime-evidence.v1` evidence
- a no-call advisory bridge emits stable policy, sanitized-context, and
  recomputable request-binding digests and accepts a sanitized
  `model-a-la-carte-advisory.v1` bundle only
  when the caller pins the exact bundle bytes, current request binding,
  repository head, and an explicit recommendation id outside the bundle
- the shared runtime gate and declared Moulinette runtime gates propagate the
  same advisory correlation without treating model output as approval authority

Remaining Boussole work:

- record runtime model evidence from Cockpit, review request, and selected
  executor adapters without committing provider credentials or raw prompts
- extend the landed Cockpit direct-evidence gate to automatic capture and
  advisory pins; bind review requests and future adapters to the same gate
  before their evidence can count as task evidence

### Compagnonnage

Goal: describe available executors without putting private command details in
committed metadata.

Proposed committed layout:

```text
.speculoos/compagnonnage.yaml
```

Each Compagnon can describe:

- executor id
- supported modes
- compatible Boussole profiles
- permission tier
- shell policy
- timeout policy
- evidence expectations
- private command adapter key, if needed

Current implemented slice:

- committed `.speculoos/compagnonnage.yaml` profile metadata
- `speculoos compagnonnage list`
- `speculoos compagnonnage show`
- `speculoos compagnonnage resolve`
- `cursor-composer` profile metadata for implementation handoff and review-fix
  modes
- `speculoos compagnonnage detect` no-execution adapter availability lookup
- no-execution handoff policy reporting for a mode/task/profile combination
- `speculoos compagnonnage verify-run` shared `cockpit-run` `0.2` validation,
  mandatory digest verification, unambiguous adapter-to-profile resolution,
  mode compatibility, and sanitized no-execution readback
- `reprise verify` reuse of the same validation-mode readback before proposing
  or explicitly recording a sanitized Fil d'Ariane verification entry

Remaining Compagnonnage work:

- prepare/apply guards for future executor-profile changes
- add a live Cursor Composer executor adapter; keep private host command
  material outside the repository
- broader adapters beyond the current local-command and handoff policy shapes
- explicit worker-run selection once profile resolution and evidence storage are stable

### Fil d'Ariane

Goal: keep reviewable evidence trails without committing raw private logs.

Fil d'Ariane records should link artifacts, validations, Épingles, Compagnons,
Moulinette runs, and closeout evidence with sanitized paths or private evidence
references.

Current implemented slice:

- `speculoos artifact validate --kind fil_ariane`
- `speculoos fil-ariane status`
- dry-run-by-default `speculoos fil-ariane record-run`, with explicit confirmed
  writes restricted to `.speculoos/fil-ariane/`
- cockpit-run `0.2` schema, authority, terminal-state, retry-lineage, duplicate,
  private-reference, and expected-digest gates
- grouped evidence-trail counts by kind/status, run terminal status, and private
  reference count
- Reprise verification entries bound to selected finding ids, requested outcome,
  a caller-declared target head that matches current repository HEAD,
  successful Compagnonnage profile/mode readback, private evidence digest, and
  explicit-confirmation-only writes

Remaining Fil d'Ariane work:

- integration with Loupe, Épingles, plan/apply Reprise transitions, and closeout
  evidence
- private evidence readback only through approved private-reference adapters

### Épingles

Goal: normalize findings and verification comments.

State model:

- `open`
- `selected-for-fix`
- `fixed-pending-verify`
- `resolved`
- `outdated`
- `accepted-risk`

Selected Épingles are the handoff unit between review and fixing. Each selected
finding should record the target branch/head, proposed fix scope, allowed paths,
validation commands, and whether the fix should be attempted by a human, a
local coding agent, or a bounded executor.

Current implemented slice:

- `speculoos artifact validate --kind epingles`
- `speculoos epingles status`
- grouped finding counts by status/severity/category, including selected,
  resolved, outdated, and still-failing counts

Remaining Épingles work:

- explicit handoff from Loupe into committed Épingles artifacts
- Reprise planning from selected findings
- verification updates after fixes land
- branch/head/scope/run-location binding for selected-fix attempts

### Reprise

Goal: make a single fix pass explicit, reviewable, and separate from
Mergeguez review authority.

Proposed commands:

- `speculoos reprise plan` (implemented as a no-write planner)
- `speculoos reprise apply` (implemented as a no-write apply guard)
- `speculoos reprise verify`
- `speculoos reprise request-review`

Current implemented slice:

- `speculoos reprise plan` reads committed Épingles, requires explicit selected
  finding ids, target branch/head SHA, allowed paths, validation, Boussole and
  Compagnon profile aliases, and stop conditions, then emits a no-write plan.
  It refuses unsafe branch/path inputs and does not apply fixes, push, merge,
  release, update credentials/model routes, mutate GitHub Projects, or mutate
  Vibe/Plancha.
- `speculoos reprise apply` reads committed Épingles plus plan evidence,
  requires explicit findings already selected for Reprise, approval text, target
  branch/head SHA, allowed paths, validation commands, stop conditions, and
  sanitized evidence refs, then emits a no-write apply guard. It records that
  live apply is not implemented and that any future fix pass must still verify
  and request fresh exact-head review.
- `speculoos reprise verify` reads committed Épingles, requires explicit
  findings already selected for Reprise, target branch/head SHA, validation
  commands, sanitized evidence refs, and a requested outcome, then emits no-write
  proposed Épingles transitions.
- `speculoos reprise request-review` reads committed Épingles, requires explicit
  findings already selected for Reprise, target PR, target branch/head SHA,
  validation commands, sanitized evidence refs, and reviewer `mergeguez`, then
  emits a no-write exact-head review request plan with top-level
  `speculoos request-review` command shapes.

Default flow:

1. Select one or more Épingles for fix.
2. Build a Reprise plan with target branch/head, allowed paths, validation,
   Boussole profile, Compagnon profile, and stop conditions.
3. Guard any apply pass with explicit approval, plan evidence, and a declared
   branch/worktree strategy before a future live apply command can exist.
4. Run validation and update Épingle state to `fixed-pending-verify`,
   `resolved`, `accepted-risk`, or `still-failing`.
5. Build a no-write Reprise request-review plan.
6. Request fresh exact-head Mergeguez review through top-level
   `speculoos request-review --confirm-request` after any fix commit.

Safety policy:

- Mergeguez review jobs do not push fix commits.
- Reprise can create commits only when its apply command is explicitly
  approved.
- Reprise does not auto-push, auto-merge, release, update secrets, or mutate
  GitHub Projects by default.
- Any fix commit invalidates previous review evidence until a fresh exact-head
  review is ready.

Current evidence integration:

- `reprise verify` can optionally require digest-pinned successful cockpit-run
  evidence and an Épingles source that is a bounded, non-symlinked regular file
  matching its exact-HEAD committed blob while ignoring Git replacement objects,
  verify the run through Compagnonnage `validation` mode, and emit a deterministic
  sanitized Fil d'Ariane entry proposal without echoing rejected private values
- explicit `--confirm-fil-ariane` rechecks HEAD stability, then holds the
  verified Git ref locked through replacement and writes only that validated
  trail entry through a no-follow parent directory descriptor; success requires
  the exact abort acknowledgement, zero lock-process exit, completed response
  reader, exact protocol EOF, and confirmed directory durability, while any
  unconfirmed post-replacement lifecycle is reported indeterminate and requires
  inspection before retry; symlinked destination components are refused, while
  transition-only verification remains backward compatible and no-write

Remaining Reprise work:

- live apply execution behind an explicit confirmation flag, if/when safe
- Fil d'Ariane evidence capture for plan/apply transitions

### Moulinette

Goal: add automation only after artifacts, Boussole, Embranchements,
Compagnonnage, Reprise, and verification exist.

Proposed commands:

- `speculoos moulinette plan` (implemented as a no-write planner)
- `speculoos moulinette run`
- `speculoos moulinette resume`
- `speculoos moulinette pause`
- `speculoos moulinette status`

Current implemented slice:

- `speculoos moulinette plan` reads ready Fresque/Croquis/Feuilleton/Loupe
  source artifacts and requires explicit objective or fix targets, target
  branch/head SHA, allowed paths, validation commands, shell policy, max
  iterations, max parallelism, Embranchements strategy, Boussole profile,
  Compagnon profile, and stop conditions. It emits a no-write plan and does not
  run loops, spawn agents, apply fixes, commit, push, request review, merge,
  release, change credentials, or alter model routes.

Hard gates:

- no active Moulinette without a Fresque, Croquis, Feuilleton, or Loupe
  artifact
- selected Épingles or an explicit fix objective required for fix loops
- max iterations required
- max parallelism required
- allowed paths required
- shell policy required
- validation commands required
- Boussole profile required
- Compagnon profile required
- Embranchements strategy required
- stop conditions required
- no auto-push or auto-merge by default

Related future patterns:

- `manege`: parallel worktree pattern, currently available as no-write
  `speculoos manege plan`
- `tourniquet`: queue or admission gate variant, currently available as
  no-write `speculoos tourniquet plan` plus dry-run receiver/worker commands
- `ritournelle`: recurring scheduled loop

### Tourniquet

Goal: model webhook/queue/policy/budget admission before a live Mergeguez review
service exists.

Current implemented slice:

- `speculoos tourniquet plan` emits the event envelope, idempotency key,
  duplicate-run policy, public-repo maintainer opt-in policy, fork policy,
  budget counters, and review-job state model without deploying a webhook,
  writing a queue, calling a model, publishing a review, or mutating GitHub.
- `speculoos tourniquet bootstrap` emits the webhook signature contract,
  dry-run queue/worker plan, service templates, and manual actions without
  installing a receiver or worker.
- `speculoos tourniquet receiver` verifies signed GitHub webhook payloads and
  writes sanitized queue envelopes for dry-run jobs.
- `speculoos tourniquet worker --mode dry-run` claims queued jobs and records
  dry-run completion without model calls, PR review publication, or GitHub
  mutation.

Remaining Tourniquet work:

- live public endpoint deployment and systemd start
- SecretRef-backed webhook secret materialization on the chosen host
- live budget ledger and kill-switch integration
- public-sandbox dogfood before any broad public-repo rollout

### Le Commis

Goal: split PR authorship/publishing from Mergeguez review authority with a
dedicated GitHub App.

Current implemented slice:

- `speculoos le-commis plan` emits approval-gated app identity, installation
  scope, permissions, host SecretRef requirements, forced-bridge commands, and
  dogfood evidence without creating or installing the app.
- `speculoos le-commis bootstrap` emits the config schema, GitHub App manifest
  draft, required events/permissions, SecretRef name validation, forced-bridge
  command contracts, systemd templates, and Tourniquet dry-run worker plan.

Remaining Le Commis work:

- GitHub App creation and installation after explicit approval
- host-held private key and webhook secret configuration
- forced-bridge command implementation and dogfood with a Le Commis-authored PR
- evidence that Mergeguez native review can approve Le Commis-authored PRs

### Rulesets

Goal: make required Mergeguez review and conversation-resolution gates
inspectable before changing GitHub repository admin settings.

Current implemented slice:

- `speculoos ruleset plan` emits a dry-run proposal for required checks,
  pull-request review, conversation resolution, enforcement mode, and rollback
  notes without applying rulesets or branch protection.

Remaining Ruleset work:

- exact maintainer-approved broker path for ruleset/ruleset-readback changes
- dry-run comparison against live GitHub settings
- rollback proof before any active enforcement is applied

### Manège

Goal: coordinate parallel worktree execution without losing isolation,
evidence, or merge ordering.

Current implemented slice:

- `speculoos manege plan` emits lanes, branch names, relative worktree paths,
  per-lane evidence directories, conflict policy, budget profile, and controlled
  merge sequencing without creating worktrees or running executors.
- `speculoos manege apply` is dry-run by default and, with `--confirm-apply`,
  creates local isolated lane worktrees plus sanitized
  `.speculoos/manege/<lane>/evidence/lane-manifest.json` files. It does not
  spawn executors, push branches, open PRs, merge, release, change rulesets,
  touch credentials, or call providers.
- `speculoos manege run` is dry-run by default and, with `--confirm-run`, runs
  explicit argv-only local commands inside one prepared lane worktree, writes
  `.speculoos/manege/<lane>/evidence/run-<id>.json`, captures bounded output,
  and reports changed files without remote or provider actions. With
  `--compagnon`, it resolves and records sanitized Compagnonnage profile
  evidence, can check adapter availability without executing the adapter, and
  allows live `--command` execution only for the `local-command` adapter.
- `speculoos manege gate` reads lane run evidence, compares changed-file sets,
  blocks overlaps by default, allows overlap only under an explicit serialized
  integration policy, and performs no worktree, executor, branch, PR, merge,
  release, ruleset, credential, or provider writes.
- `speculoos manege sequence` reads lane run evidence plus lane manifests,
  verifies local lane branches, detects when a lane's recorded base SHA is stale
  relative to the current base branch, and emits the required serial
  rebase/validation/review/merge actions without performing them.
- `speculoos manege rebase` is dry-run by default and, with
  `--confirm-rebase`, rebases one stale local lane after verifying the exact old
  lane head and refusing dirty payload changes. It writes
  `.speculoos/manege/<lane>/evidence/rebase-<id>.json`, updates the lane
  manifest's base/head lineage, and marks prior run/review evidence invalid
  until a fresh post-rebase `manege run` plus exact-head review exists. It does
  not push, open PRs, merge, release, change rulesets, touch credentials, or
  call providers.
- `speculoos manege report` reads batches of completed lane run evidence plus
  manifests, classifies lanes as accepted or rejected, and explains stale bases,
  missing lane branches, changed-file overlaps, incomplete runs, and
  rebase-invalidated evidence. It performs no worktree, executor, branch, PR,
  merge, release, ruleset, credential, or provider writes; accepted lanes still
  need exact-head review and `manege integrate`.
- `speculoos manege handoff` validates one prepared lane manifest and a
  non-local Compagnon profile, optionally performs no-execution availability
  detection, and writes sanitized `handoff-<id>.json` evidence only after
  `--confirm-handoff`. It records objective, context refs, allowed paths,
  validation commands, expected outputs, and adapter evidence without launching
  Cursor, Codex/OpenClaw sessions, host shells, providers, pushes, PRs, merges,
  releases, credentials, or rulesets.
- `speculoos manege launch` consumes one sanitized handoff artifact, verifies
  exact lane HEAD plus Compagnon/Boussole/runtime-gate expectations, and writes
  sanitized `launch-<id>.json` authorization evidence only after
  `--confirm-launch`. It does not launch Cursor, Codex/OpenClaw sessions, tmux,
  host shells, providers, pushes, PRs, merges, releases, credentials, or
  rulesets; runtime-specific worker output remains separate evidence.
- `speculoos manege worker-output` consumes one sanitized launch authorization
  artifact, verifies backend/task/lane/head/private-ref expectations, and writes
  sanitized `worker-<id>.json` evidence only after
  `--confirm-worker-output`. It records private-ref output and payload
  changed-file evidence while keeping actual Cursor/Codex host/session
  execution outside committed command material.
- `speculoos manege worker-registry` consumes same-lane launch, session-ref,
  worker-output, and optional admitted run evidence, then writes one sanitized
  `worker-registry-<id>.json` task-flow summary only after
  `--confirm-registry`. It reports whether the lane is still active, needs a
  follow-up handoff, is ready for admission, or is already completed without
  committing prompts, transcripts, host paths, provider payloads, model routes,
  or raw runtime output.
- `speculoos manege runtime-invoke` consumes one sanitized launch authorization
  artifact, verifies the private runtime backend contract and exact lane head,
  and can run one explicit argv-style operator-local command or backend-scoped
  command profile only after `--confirm-invoke`. It writes sanitized
  `invoke-<id>.json` evidence with private refs, profile metadata, output byte
  counts and digests, changed files, and follow-up worker-output requirements.
  It does not commit generated argv, raw command/output, prompts, transcripts,
  host paths, credentials, provider payloads, model routes, pushes, PRs, merges,
  releases, or worker admission.
- `speculoos manege admit-worker` consumes one reviewed private-ref worker
  output artifact, rechecks lane `HEAD` plus actual changed files against the
  worker evidence, and writes normal `run-<id>.json` lane evidence only after
  `--confirm-admission`. Blocked/cancelled worker output remains worker
  evidence and cannot enter integration gates.
- `speculoos manege handoff-gate` consumes one sanitized worker registry,
  requires a new handoff id plus a non-local `agent_handoff` Compagnon, and
  writes follow-up `handoff-<id>.json` evidence only when the registry shows a
  terminal non-admittable attempt. It blocks active sessions, admission-ready
  worker evidence, completed runs, head drift, and id reuse without launching
  an executor, shell, provider, push, PR, merge, or release.
- `speculoos manege integrate` consumes one completed lane run evidence file,
  verifies base freshness and exact lane PR head SHA, requires live merge-plan
  review evidence, and can delegate to the existing auto-merge and
  branch-cleanup executors only with explicit confirmation flags. It never
  performs a rebase automatically and refuses run evidence invalidated by a
  later lane rebase.
- `speculoos manege status` inspects lane manifests, registered worktrees,
  branches, heads, and evidence-vs-payload changed files without writes.
- `speculoos manege teardown` is dry-run by default and, with
  `--confirm-teardown`, removes local lane worktrees while refusing non-evidence
  changes unless `--allow-dirty-worktree` is supplied. It does not delete local
  branches, push, open PRs, merge, release, change rulesets, touch credentials,
  or call providers.

Completed Manège runtime boundaries:

- `speculoos manege session-ref` adds the public sanitized lifecycle boundary
  for profile-backed private session refs. It records create, attach, running,
  complete, fail, cancel, and timeout states, lists existing session evidence,
  validates previous-state transitions, and lets `admit-worker` carry completed
  session evidence into run evidence while blocking failed, cancelled, or
  timeout states from admission.
- `speculoos manege worker-registry` and `speculoos manege handoff-gate` bridge
  multiple private worker attempts back into one public lane flow. They expose
  when a lane must wait, retry through a fresh handoff, admit completed worker
  output, or stop because a completed run already exists, while keeping the
  retry continuity in sanitized evidence only.

Remaining Manège work:

- multi-attempt operator dogfood across both `cursor-composer` and
  `codex-openclaw`, including handoff-required retries, admission-ready worker
  outputs, completed-run registries, and conflicting follow-up handoff ids.
- public diagnostics only for friction observed during registry/gate dogfood,
  such as clearer flow-state wording or tighter retry hints. Public Speculoos
  should keep only sanitized profile/session diagnostics, private refs, and
  evidence gates; raw runner paths, argv, prompts, transcripts, provider
  payloads, model routes, credentials, host paths, and concrete session details
  stay operator-local.

## Implementation Order

Completed groundwork:

1. **PR #148: planning.** Added the Carte Blanche roadmap, spec, plan, task
   breakdown, conversational bridge contract, and safe conversation storage
   rules.
2. **PR #149: publish-check.** Added the recurrent PR packet wording and
   changed-files guard.
3. **PR #150: review-gate hardening.** Added first-class Mergeguez review
   requests, fail-closed exact-head merge gates, and retired the active
   Pullfrog/CodeRabbit trigger paths.
4. **PR #151: initial artifact schemas.** Added read-only validation for the
   first Fresque and Embranchements artifact shapes.
5. **PR #152: Reprise planning.** Recorded the separate fixer-lane boundary so
   review authority and code-writing authority stay separate.
6. **PR #153: closeout metadata.** Closed the PR #152 metadata loop.
7. **PR #154: closed reconciliation attempt.** The first reconciliation PR was
   closed unmerged after it was superseded by actor-policy work.
8. **PRs #155-#165: Mergeguez automation interlude.** These PRs were not Carte
   Blanche product-command slices, but they established the user-authored PR
   lane, exact-head Mergeguez review evidence, policy-gated `dev` auto-merge,
   and configured branch cleanup that future Carte Blanche slices can now use.
9. **PR #166: roadmap reconciliation.** Reconcile this roadmap and the task
   breakdown after the real PR sequence diverged from the original sketch.

Landed implementation order after reconciliation:

1. **Fresque.** Draft/status, critique/revise/ready, and split landed.
2. **Boussole.** Model-profile metadata list/show/resolve landed.
3. **Embranchements.** Branch/worktree strategy planning landed.
4. **Croquis.** Draft/status, critique/revise/ready, and verify-output format
   landed.
5. **Loupe.** Review-task draft/run/handoff landed.
6. **Feuilleton.** Draft/status, critique/revise/ready, and advance landed.
7. **Compagnonnage.** Read-only executor-profile metadata list/show/resolve
   landed.
8. **Épingles and Fil d'Ariane.** Status readback and validators landed.
9. **Reprise.** Plan/apply/verify/request-review no-write lanes landed.
10. **Moulinette.** Planning and conservative local run/status/pause/resume
    landed.
11. **Mergeguez review output.** Compact verdict-led summaries and inline
    comments landed in the bridge and were dogfooded.
12. **Closeout contract.** Pre-merge `post_merge_expected`, post-merge
    readback, and optional direct `.speculoos` metadata commit landed.
13. **Platform/product planners.** Tourniquet, Le Commis, ruleset,
    Enchaînements, and Manège no-write planners landed.
14. **Generalized evidence capture.** PR #282 added safe run ids, immutable
    per-attempt `cockpit-run` evidence, a backward-compatible latest view, and
    validated fresh-rerun lineage. PR #283 added sanitized Fil d'Ariane
    ingestion, and PR #284 added read-only Compagnonnage verification against
    one compatible profile and workflow mode.
15. **Reprise verification trail integration.** The post-reconciliation slice
    reuses the existing current-adapter contract inside `reprise verify`, keeps
    transition-only behavior backward compatible, and permits only an explicit
    sanitized Fil d'Ariane append after all Reprise and Compagnonnage gates pass.
16. **Feuilleton queue contract and Ritournelle initialization.** The project
    queue now uses one lifecycle vocabulary with deterministic dependency-checked
    selection. `ritournelle project-init` consumes only ready Fresque/Feuilleton
    bytes read through no-follow descriptors from stable regular stage-0 index
    entries identical to exact `HEAD`, rejects raw parent-segment source paths
    plus parent/dot/empty policy-path components, and materializes one byte-stable task contract
    per episode in a namespace separate from PR metadata, preserves each
    isolated branch plus `feature_branch`/`new-worktree` strategy, and binds each
    dependency's episode and task identity. Destination preflight and confirmed
    apply hold no-follow parent descriptors and use nonblocking no-follow leaf
    reads; apply stages contracts plus a mode-`0600` private journal resolved into Git-private repository storage,
    outside the worktree and independent of ignore policy; replay rejects an
    existing or raced journal inode that loses mode `0600`,
    creates destinations without overwrite, rechecks leaf identity, size, and mode
    after descriptor reads, and revalidates exact source HEAD/index/descriptor
    identity immediately before output commit and
    after initial complete-set verification, then re-verifies every destination
    and retained stage inode and repeats apply-state validation as the terminal
    gate. It rolls back its files on
    any drift or output failure. It adds no worker, branch,
    push, PR, review, merge, release, or external authority.
17. **Ritournelle replay-safe reducer step.** `ritournelle step` replays the
    Git-private append-only journal, recomputes the immutable project plan, verifies
    the exact bound base commit, and revalidates selected task-contract bytes,
    identity, and branch bindings before advancing. It dry-runs at most one typed
    transition per invocation. Apply appends exactly one event after
    `--confirm <step_plan_sha256>` while preserving journal mode `0600` and exact
    prior-byte checks. Automatic advancement stops on stale base, contract drift,
    foreign active lease, pause, cancel, manual gate, timeout, or exhausted limits.
    This slice still performs no worker, worktree, branch, publication, review,
    merge, or external write.

The shared evidence contract is complete for the current adapter set. This
Reprise stitching does not add an adapter or executor authority. A further
adapter extension begins only after a specific next executor adapter is
selected; that is a product decision rather than unfinished contract work.

Remaining implementation order:

1. **Ritournelle autonomous parallel project loop.** The primary product target
   is one bounded CLI trigger that keeps a ready project running until queue
   exhaustion or a named real gate while executing the largest safe
   dependency-ready frontier in parallel. Queue normalization, deterministic
   project materialization, and the replay-safe reducer are landed; PR #301 is
   merged, and the active frontier begins with the parallel foundation.

   With the reducer complete, do not continue as a strictly serial feature train. First
   land parallel-safe command/Ritournelle module boundaries and task-contract
   v2 with dependency DAG, read/write/generated/resource claims, and integration
   class. Then build conflict reservations, parallel decomposition, and a
   digest-pinned autonomy policy envelope. Against those frozen interfaces,
   develop lane preparation, runtime receipts, validated auto-commit,
   publication, review reconciliation, Reprise, integration/advance,
   observability, and ready-frontier scheduling in independent worktrees where
   their declared write sets permit.

   OpenClaw Workboard is the first live execution backend. Speculoos owns the
   project journal, task contracts, ready frontier, reservations, validation,
   review, integration, and advancement; Workboard owns subordinate operational
   cards, worker claims, linked sessions/attempts, heartbeats, proof, and bounded
   dispatch. Card state is evidence and never authorizes integration. Initial
   cards use Manège-prepared workspaces to avoid dual worktree ownership; local
   Gateway card ids remain replaceable derived mappings.

   The Python Workboard recovery entry now binds a private dispatch intent and
   an injected runs readback to the existing durable reservation journal.
   Prepared-to-accepted correlation preserves the original launch identity,
   keeps reservation and admission lease identities separate, and replays
   without another dispatch. The authenticated live transport, physical
   resource-owner mapping, verified cleanup/fencing and worker-output admission
   remain required before retries or reservation release.

   The final control wave adds worker-pool backpressure and heartbeat recovery,
   deterministic integration trains, idempotent external reconciliation, and
   concurrency/restart simulations before composing `ritournelle run`. Dogfood must
   prove at least three genuinely independent
   lanes execute concurrently without shared-write loss or duplicate external
   actions. Each reducer event remains atomic; a supervisor cycle may coordinate
   several independently leased lanes. Stable promotion, releases, deployment,
   credentials, rulesets, app permissions, model routes, broad deletion, and
   destructive cleanup remain outside the loop.
2. **Tourniquet live service.** Add durable queue, webhook ingress, policy
   engine, budget ledger, and worker claim handling after no-write dogfood.
   Starting this slice requires explicit durable-queue and host selection,
   allowlist and retention policy, budget and kill-switch ownership, plus the
   separately gated deployment and SecretRef work.
3. **Le Commis App.** Create/install/configure only after explicit approval and
   host-held SecretRef setup.
4. **GitHub rulesets.** Compare and apply only through an approved admin lane.
5. **Plancha/Vibe cockpit depth.** Add artifact comments, assignments,
   timelines, execution history, and collaboration views.
6. **Optional release packaging.** Cut a later release once the merged slices
   are stable and dogfood evidence is complete.

## Ritournelle Supervisor Dogfood

The no-write supervisor composes ready-lane selection only after the recovery
and simulation slices. Its bounded controls are max parallelism, steps,
attempts, external calls, wall time, lease lifetime, pause, cancel, and
kill-switch. Each cycle returns to queue selection after local completion and
emits a deterministic stop reason plus next safe action. External adapters,
worker launch, publication, review, merge, and deployment remain separate
manual or policy-gated surfaces.

## Release Policy

Do not cut `v0.5.13` only for this roadmap or this reconciliation PR. Cut the
next release only after at least one post-reconciliation command slice lands and
passes real dogfood.
