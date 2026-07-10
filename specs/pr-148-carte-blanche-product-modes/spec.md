# PR-148 Spec: Carte Blanche Product Modes

## Summary

Speculoos needs a product-level expansion from PR-gated workflow plumbing into
the Carte Blanche mode family: Fresque, Croquis, Feuilleton, Loupe,
Enchaînements, Embranchements, Boussole, Compagnonnage, Fil d'Ariane,
Épingles, and Moulinette.

This PR is planning-only. It defines target behavior and implementation order
for the next Speculoos feature train.

## Problem

Speculoos `v0.5.12` can make PR loops reviewable, but it still relies on the
operator to supply most of the plan:

- task title
- summary
- acceptance criteria
- allowed paths
- branch plan
- validation commands
- executor choice
- private-data policy
- publish authority

It cannot yet take a broad objective, draft a Fresque, ask for weak points,
revise from answers, split the work into bounded tickets, choose per-step
models through Boussole, prepare Embranchements, assign Compagnons, and run a
bounded Moulinette.

That gap blocks downstream work such as Model a la Carte and Millefeuille,
because both need a reliable planning loop before implementation should begin.

## Goals

- Define the Carte Blanche mode family for Speculoos.
- Define branch/worktree run-location strategy as Embranchements.
- Define the conversational bridge contract between Speculoos workflow state
  and a single active conversation owner.
- Define per-step model-profile metadata as Boussole, including future
  `model-a-la-carte` integration.
- Define executor registry and handoff metadata as Compagnonnage.
- Define findings and evidence as Épingles and Fil d'Ariane.
- Define a safe sequence for implementing Moulinette automation.
- Preserve Speculoos safety posture: no unattended push/merge/release, no
  secret-bearing metadata, no raw executor logs in committed files, and no live
  external writes without exact approval.

## Non-Goals

- Implement the commands in this PR.
- Create GitHub issues, Project items, PRs, or Vibe rows from this PR.
- Cut `v0.5.13`.
- Enable unattended autonomous execution.
- Add a model provider credential or route.
- Add Vibe cloud/org API integration.
- Store private model, host, Vibe, token, or executor details in repo metadata.
- Store raw conversation transcripts, raw prompts, raw model output, or raw
  executor logs in committed artifacts.

## Required Modes

### Conversational Bridge

Speculoos should not become a freeform chat system. Speculoos owns workflow
state, repo facts, artifacts, gates, validation, Embranchements, evidence, and
stop conditions. A conversation owner owns the live human interaction and maps
that interaction back into structured artifacts.

Default orchestration metadata:

```yaml
orchestration:
  workflow_owner: speculoos
  conversation_owner: openclaw
  agent_adapter: codex
  model_profile: boussole/planning
```

Required behavior:

- exactly one `conversation_owner` is active for a run
- Speculoos emits structured blockers, weak points, and questions
- the conversation owner asks the human in natural language
- the conversation owner writes sanitized answers back into the artifact
- Speculoos revises, validates, and reports ready or still-blocked state
- ownership handoff is explicit if a CLI, UI, editor extension, or different
  OpenClaw session takes over the conversation

Repo-safe conversation state may include:

- question ids
- fields needing precision
- reasons the field is required
- suggested answers when safe
- sanitized answer summaries and structured values
- decisions
- assumptions
- risks
- acceptance criteria
- allowed and blocked paths
- validation commands
- ready-state blockers
- sanitized Fil d'Ariane references

Raw conversation storage rule:

- raw chat transcripts are optional evidence, not the source of truth
- if retained, raw transcripts stay in private OpenClaw storage outside the
  repo
- committed artifacts may include only a private evidence reference and
  checksum, never raw chat text

Example private reference shape:

```yaml
fil_ariane:
  private_transcript_ref: "openclaw-private://speculoos/<repo>/<task>/<run>"
  transcript_sha256: "<sha256>"
```

The first implementation should use OpenClaw as `conversation_owner` and Codex
as `agent_adapter`. Future implementations may add CLI, Plancha UI, editor, or
MCP/JSON-RPC conversation owners without changing the artifact protocol.

### Fresque

Fresque owns broad-objective refinement and durable artifact structure.

Required behavior:

- draft repo-aware mini-specs and tickets from a broad objective
- ask pointed questions about missing context, weak assumptions, risks, and
  boundaries
- revise artifacts after user answers
- decide readiness
- split ready work into bounded Speculoos tasks or PRs

Initial command surface:

```bash
speculoos fresque draft
speculoos fresque critique
speculoos fresque revise
speculoos fresque ready
speculoos fresque split
speculoos fresque status
```

### Croquis

Croquis owns single-PR implementation planning.

Required behavior:

- inspect target files, symbols, tests, configs, and docs
- produce a single-PR plan with acceptance criteria
- expose weak points and missing context
- revise until ready
- verify implementation against the plan after Compagnon work
- report verification as structured acceptance, path, validation, and finding
  results with evidence references instead of raw execution output

Initial command surface:

```bash
speculoos croquis draft
speculoos croquis critique
speculoos croquis revise
speculoos croquis ready
speculoos croquis verify
```

The first `croquis verify` slice defines only the future report format. The
command should later produce a read-only `kind: croquis_verification` report
with `source_croquis`, `implementation_ref`, `acceptance_results`,
`path_results`, `validation_results`, `findings`, and `ready_state`. The report
must not commit raw stdout, stderr, model output, prompts, transcripts, secrets,
or host-local paths.

### Feuilleton

Feuilleton owns multi-step work that is too large for one PR.

Required behavior:

- ask strategic clarification questions
- split work into ordered episodes
- define episode dependencies and deliverables
- keep episode-level acceptance and validation
- adapt later episodes after implementation discoveries

Initial command surface:

```bash
speculoos feuilleton draft
speculoos feuilleton critique
speculoos feuilleton revise
speculoos feuilleton ready
speculoos feuilleton advance
```

### Loupe

Loupe owns review as a first-class task.

Required behavior:

- review a diff, branch, PR, commit range, or path set
- explore related files and dependencies
- classify findings by category and severity
- support selected-Épingle handoff to a fixer
- mark findings resolved, outdated, accepted-risk, or still failing after
  verification

Initial command surface:

```bash
speculoos loupe draft
speculoos loupe run
speculoos loupe handoff
speculoos loupe verify-fixes
```

### Enchaînements

Enchaînements define reusable multi-command processes.

Required behavior:

- discover and validate committed workflow definitions
- expose descriptions, argument hints, next steps, and allowed modes
- support project-specific workflows without code changes

Proposed layout:

```text
.speculoos/enchainements/<workflow-id>/workflow.yaml
.speculoos/enchainements/<workflow-id>/commands/<command-id>.md
```

### Embranchements

Run location strategy must become first-class metadata rather than free text.

Required strategies:

- `current-branch`
- `new-branch`
- `new-worktree`
- `existing-worktree`
- `carry-uncommitted-to-new-worktree`

Initial command surface:

```bash
speculoos embranchements plan
speculoos embranchements prepare
speculoos embranchements status
speculoos embranchements cleanup-plan
```

Safety requirements:

- current branch execution requires a clean worktree unless explicitly waived
- carrying uncommitted changes must be explicit
- absolute host paths must stay private
- setup and teardown scripts must be opt-in
- cleanup is always planned before applied

Release-flow requirements:

- feature branches target `dev`
- `dev` is the active integration branch
- `main` is the stable release branch
- only release or promotion PRs target `main`
- tags and GitHub Releases are cut from `main`
- worktrees isolate active lanes, but PRs remain the review/integration unit

### Boussole

Speculoos needs per-step model profile metadata.

Required selection modes:

- profile
- custom profile
- single model
- advisory via `model-a-la-carte`

Required steps:

- orchestration
- planning
- critique
- review
- verification
- summarization
- implementation handoff
- fallback

Initial command surface:

```bash
speculoos boussole list
speculoos boussole show
speculoos boussole resolve
speculoos boussole estimate
```

### Compagnonnage

Speculoos needs an executor registry. One executor profile is a Compagnon; the
registry/lane system is Compagnonnage.

Required behavior:

- describe compatible modes
- expose non-secret adapter keys
- record model-profile compatibility
- record permissions, timeout, shell policy, and evidence expectations
- keep private command details out of committed metadata when needed

Initial command surface:

```bash
speculoos compagnonnage list
speculoos compagnonnage show
speculoos compagnonnage resolve
```

### Épingles and Fil d'Ariane

Épingles normalize findings and verification comments. Fil d'Ariane records
the sanitized evidence trail.

Épingle state model:

- open
- selected-for-fix
- fixed-pending-verify
- resolved
- outdated
- accepted-risk

### Moulinette

The autonomous loop is last, not first.

Required behavior:

- plan execution from ready artifacts
- run bounded executor steps
- verify after each step
- apply selected fixes when allowed
- update artifacts only through explicit policy
- pause on blockers
- resume from recorded state

Initial command surface:

```bash
speculoos moulinette plan
speculoos moulinette run
speculoos moulinette pause
speculoos moulinette resume
speculoos moulinette status
```

Hard gates:

- max iterations
- max parallelism
- allowed paths
- shell policy
- validation commands
- Boussole profile
- Compagnon profile
- Embranchements strategy
- stop conditions
- no auto-push or auto-merge by default

Related future concepts:

- Reprise: one retry or fix pass
- Manège: parallel worktree pattern
- Tourniquet: queue or admission gate variant
- Ritournelle: recurring scheduled loop

## Metadata Requirements

Future implementation slices should add validators for:

- `.speculoos/fresques/<fresque-id>.yaml`
- `.speculoos/croquis/<croquis-id>.yaml`
- `.speculoos/feuilletons/<feuilleton-id>.yaml`
- `.speculoos/loupes/<loupe-id>.yaml`
- `.speculoos/boussole.yaml`
- `.speculoos/embranchements/<run-id>.yaml`
- `.speculoos/enchainements/<workflow-id>/workflow.yaml`
- `.speculoos/compagnonnage.yaml`
- `.speculoos/epingles/<epingle-id>.yaml`
- `.speculoos/fil-ariane/<evidence-id>.yaml`
- `.speculoos/moulinettes/<run-id>.yaml`

Committed metadata may include:

- task IDs
- artifact IDs
- branch names
- relative paths
- non-secret model route aliases
- non-secret budget policy
- sanitized validation results
- sanitized review findings

Committed metadata must not include:

- tokens or credentials
- SecretRefs
- private host paths
- local Vibe SQLite paths
- raw prompts
- raw conversation transcripts
- raw model output
- raw executor logs
- private provider account details

## Acceptance Criteria

- Carte Blanche roadmap records the product capability gaps and target names.
- Spec document defines target modes, safety constraints, and metadata families.
- Spec document defines the conversational bridge, ownership metadata, safe
  conversation storage, and release-flow branch policy.
- Plan document defines implementation order and validation strategy.
- Tasks document decomposes the work into future PR-sized slices.
- Repo-local Speculoos metadata records this planning task.
- Public PR-148 artifacts have no direct competitor-reference wording.
- Markdown/YAML/JSON parse checks pass.
- Python compile/tests still pass or the reason for any skipped validation is
  recorded.
