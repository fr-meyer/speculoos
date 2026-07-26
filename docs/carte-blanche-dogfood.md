# Carte Blanche Dogfood

This note records no-write Carte Blanche dogfood runs against downstream repos.
It is evidence for planning surfaces only; it is not release, promotion,
runtime-route, credential, or GitHub ruleset evidence.

## 2026-07-16 Compagnonnage Cockpit-Run Verification

Goal: verify one real immutable `cockpit-run` record through the new
Compagnonnage consumer without executing another worker or exposing private run
material.

Readback:

- A bounded `local-command` cockpit run completed the 64 focused tests with
  zero changed files and wrote one immutable successful `0.2` record under the
  ignored private evidence root.
- `compagnonnage verify-run` accepted the matching SHA-256, auto-resolved the
  recorded `local-command` executor to exactly one Compagnon, and confirmed
  `validation` mode plus the profile's structured `run.json` evidence policy.
- The verification report retained only run id, attempt, terminal status,
  resumability, digest, executor, profile, mode, permission tier, evidence
  policy, and denied worker publish/merge authority.
- The report omitted the private evidence path, argv, allowed and changed
  paths, stdout/stderr references, timestamps, and absolute host paths. It
  reported `runs_executor: false` and `writes: false`.
- Initial dogfood found inherited absolute repository-path status fields. They
  were removed from this command and covered by a regression assertion before
  publication.

## 2026-07-16 Fil d'Ariane Cockpit-Run Ingestion

Goal: exercise the new ingestion boundary from a clean PR-283 branch without
committing or dereferencing private run evidence.

Readback:

- `fil-ariane record-run` accepted one synthetic `cockpit-run` `0.2` retry
  record with a matching expected SHA-256 and an opaque
  `openclaw-private://` reference.
- The proposed entry retained only run id, attempt, executor, terminal status,
  resumability, retry lineage, private reference, and evidence digest.
- The proposal omitted argv, allowed and changed paths, stdout/stderr refs,
  timestamps, host paths, prompts, transcripts, provider payloads, and
  credentials.
- The command reported `status: planned`, `applied: false`, and the default
  Fil d'Ariane target remained absent.

## 2026-07-16 Reusable Cockpit Evidence

Goal: exercise the generalized `cockpit-run` evidence contract on its own clean
feature branch before PR publication.

Commands exercised:

- one successful focused executor test run with run id `focused-success`
- one intentional exit-7 run with run id `retry-one`
- one exact-contract fresh rerun with run id `retry-two` and
  `--resume-from-run retry-one`

Readback:

- The successful record remained under `runs/focused-success/` after later
  attempts updated the backward-compatible latest view.
- `retry-one` was recorded as `failed`, attempt 1, and resumable.
- `retry-two` was recorded as `failed`, attempt 2, with fresh-rerun lineage to
  `retry-one` and `restores_process_state=false`.
- All three runs reported zero changed files and preserved
  `worker_may_publish=false` and `worker_may_merge=false`.
- `latest.json` points only to the newest immutable relative run record; the
  persisted JSON contains no absolute host path, credential, SecretRef,
  provider material, or raw private runtime output.

## 2026-07-10 No-Write Readback

### `model-a-la-carte` PR #40

Goal: use the new planning surfaces on the stale branch recovery blocker
without publishing or mutating the downstream repo.

Commands exercised:

- `speculoos embranchements plan`
- `speculoos boussole resolve --advisory`
- `speculoos compagnonnage resolve`

Readback:

- Embranchements modeled the current feature branch for a feature PR to `dev`.
- The planner correctly reported a dirty current worktree with 8 changed entries
  and 3 known worktrees.
- The plan preserved the existing dirty container diff and did not create a
  branch, worktree, commit, push, or merge.
- Boussole emitted a no-secret `model-a-la-carte` advisory request shape for
  planning, with writes disabled.
- Compagnonnage resolved `codex-handoff` for implementation handoff with
  `writes=false`, `runs_commands=false`, and no private command material.

2026-07-11 reconciliation:

- Model a la Carte PR #40 was closed/unmerged/superseded and reconciled through
  PR #52. Future selector work should start from the clean continuation worktree
  on current `dev`, not from the old dirty branch.

### `zotero-docai-pipeline` / Millefeuille

Goal: test whether Croquis and Feuilleton can express a safe first Speculoos
onboarding for Millefeuille/OpenKB/Zotero work.

Commands exercised:

- `speculoos croquis draft`
- `speculoos feuilleton draft`

Readback:

- The target repo was clean on `dev` and had no committed `.speculoos` metadata.
- Croquis produced a no-write bootstrap PR sketch for minimal Speculoos metadata.
- The sketch blocked runtime package code, tests, and provider configuration from
  the first bootstrap slice.
- Feuilleton produced a three-episode onboarding sequence:
  metadata bootstrap, Millefeuille artifact templates, then one no-live-ingest
  OpenKB/Zotero handoff plan.
- Carry-forward constraints explicitly keep Zotero keys, PageIndex/Mistral
  routes, provider credentials, and live ingest behavior out of onboarding.

2026-07-11 reconciliation:

- The real bootstrap path landed through `zotero-docai-pipeline` PR #36 and PR
  #37. PR #38 added the first offline no-live-ingest implementation guard. Later
  PRs should continue with Millefeuille artifact templates and OpenKB/Zotero
  maintenance plans without live Zotero/PDF/OCR/PageIndex/OpenKB writes unless
  separately approved.

## Friction

- Repos that do not yet carry `.speculoos/boussole.yaml` or
  `.speculoos/compagnonnage.yaml` need explicit profile file selection for
  read-only dogfood. A future onboarding helper could copy or propose minimal
  profile files as part of the bootstrap plan.
- No blocking Speculoos product gap was found in these no-write runs.

## 2026-07-26 Parallel Recovery Simulation

Goal: exercise the local recovery and reconciliation seams against deterministic
concurrency failures before any publication or merge.

Scenarios covered by `tests/test_parallel_recovery_simulation.py` and the
versioned fixture under `tests/fixtures/ritournelle/`:

- conflicting claims: exactly one active owner is admitted;
- worker loss: replacement claims are blocked until lease expiry, then admitted;
- base drift and review-after-head-drift: exact-head reconciliation blocks;
- duplicate webhook: duplicate remote observations fail closed;
- ambiguous external write: indeterminate state requires inspection before retry;
- restart/replay: pending journal state produces the same inspect plan on replay;
- completed PR/review/merge/advancement/cleanup-like records never authorize a
  second write.

The harness is provider-free and asserts `mutation_performed: false` and
`external_call_performed: false` for every reconciliation plan. It exercises
the completed local reconciliation head only; no GitHub, Workboard, worker,
publish, review, or merge action is performed.

## 2026-07-26 Ritournelle Supervisor Dogfood

Goal: compose the local recovery/simulation seams into one bounded, machine-
readable supervisor run without granting worker or external authority.

The supervisor dogfood covers:

- three independent lanes selected in one conflict-free cycle;
- dependency completion returning to queue selection;
- shared-write and resource-limit exclusion;
- max-step, max-attempt, external-call, pause, cancel, and kill-switch gates;
- pending/failed lane stop reasons with explicit next-safe actions;
- restart from an identical state fingerprint without duplicate completion events.

All reports retain `workers_started: false`, `writes: false`,
`external_call_performed: false`, and `mutation_performed: false`. The branch is
stacked locally on the simulation head; no publication, review, merge, or
external service call is performed.
