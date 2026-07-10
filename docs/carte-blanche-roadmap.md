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

## Current Speculoos Gap

Speculoos currently has:

- `status`, `preflight`, `ready`, and `validate`
- `start`, `cockpit-plan`, and `cockpit-run`
- surface sync, PR sync, Plancha status/apply/readback
- review evidence, Mergeguez review evidence, self-managed fallback evidence
- merge planning/execution gates
- release planning/evidence/closeout gates

Speculoos lacks:

- Fresque artifacts for broad-objective refinement and task splitting
- Croquis artifacts for single-PR planning and verification
- Feuilleton artifacts for ordered multi-PR work and adaptation
- Loupe as a review task type, separate from merge-gate evidence
- Enchaînements as reusable workflow-command files
- Boussole as per-step model-selection metadata
- Embranchements as first-class branch/worktree run-location contracts
- Compagnonnage as an executor registry and handoff system
- richer Fil d'Ariane evidence trails tied to artifacts and runs beyond the
  initial read-only status view
- richer Épingles with severity, state, and selected-fix handoff beyond the
  initial read-only status view
- Reprise as an explicit fixer lane after review, separate from Mergeguez
  review authority
- Moulinette as a bounded run/review/fix/verify automation loop
- Manège coordination for safe parallel worktrees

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
- `speculoos feuilleton advance`

Outputs:

- episode list with dependencies
- per-episode objective, acceptance, allowed paths, validation, and run
  location
- carry-forward decisions from completed episodes
- adaptation history

Current implemented slices:

- `speculoos artifact validate --kind feuilleton`
- `speculoos feuilleton draft`
- `speculoos feuilleton status`
- `speculoos feuilleton critique`
- `speculoos feuilleton revise`
- `speculoos feuilleton ready`
- `speculoos feuilleton advance`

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
- no-execution handoff policy reporting for a mode/task/profile combination

Remaining Compagnonnage work:

- prepare/apply guards for future executor-profile changes
- integration with Reprise and Fil d'Ariane evidence trails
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
- grouped evidence-trail counts by kind/status and private reference count

Remaining Fil d'Ariane work:

- explicit artifact writers for trail entries
- integration with Loupe, Épingles, Reprise, Compagnonnage, and closeout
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

Remaining Reprise work:

- live apply execution behind an explicit confirmation flag, if/when safe
- Fil d'Ariane evidence capture for each plan/apply/verify transition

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

- `manege`: parallel worktree pattern
- `tourniquet`: queue or admission gate variant
- `ritournelle`: recurring scheduled loop

## Implementation Order

Completed groundwork:

1. **PR #148: planning.** Added the Carte Blanche roadmap, spec, plan, task
   breakdown, conversational bridge contract, and safe conversation storage
   rules.
2. **PR #149: publish-check.** Added the recurrent PR packet wording and
   changed-files guard.
3. **PR #150: review-gate hardening.** Added first-class Mergeguez review
   requests, fail-closed exact-head merge gates, and disabled active
   Pullfrog/CodeRabbit triggers.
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

Next implementation order:

1. **Fresque no-write MVP.** Implement the smallest useful `fresque draft` and
   `fresque status` proposal commands.
2. **Fresque critique/revise/ready.** Add structured weak-point questions,
   sanitized answers, readiness blockers, and PRêt-à-Coder state.
3. **Fresque split.** Produce bounded candidate tasks/PRs only after readiness
   is explicit.
4. **Boussole.** Implement model-profile read/resolve/report commands and a
   future `model-a-la-carte` advisory bridge.
5. **Embranchements.** Implement read-only branch/worktree strategy planning;
   later slices can add explicit prepare/apply and cleanup-plan commands.
6. **Croquis.** Add single-PR draft/status, critique/revise/ready, and the
   future `verify` report format before implementing a verifier command.
7. **Loupe.** Add first-class review task commands.
8. **Feuilleton.** Add phase split/adapt/advance commands. Validators,
   `draft`/`status`, critique/revise/ready, and artifact-only guarded advance
   are implemented; execution handoff remains a later slice.
9. **Compagnonnage.** Implemented read-only profile list/show/resolve and the
   committed no-execution handoff policy file. Remaining work is to connect
   those profiles to Reprise/Fil d'Ariane evidence and later broaden executor
   adapters while keeping strict evidence boundaries.
10. **Épingles and Fil d'Ariane.** Track findings, selected fixes,
   resolved/outdated status, re-verification, and evidence trails.
11. **Reprise commands.** Add explicit fix-plan/apply/verify/request-review
    commands that consume selected Épingles while keeping review and
    code-writing authority separate.
12. **Moulinette.** Add loop planning first, then bounded loop execution.
13. **Dogfood.** Use the flow on `model-a-la-carte` stale-branch recovery and
    `zotero-docai-pipeline` / Millefeuille repo onboarding.

## Release Policy

Do not cut `v0.5.13` only for this roadmap or this reconciliation PR. Cut the
next release only after at least one post-reconciliation command slice lands and
passes real dogfood.
