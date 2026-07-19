# Spec — Autonomous project feature loop

## Problem

Speculoos can plan and complete one bounded PR workflow, but the operator still has to restart the broader project after each feature closeout. That makes a successful PR look like project completion even when a ready queue remains.

## Objective

Commit a project-level Fresque and Feuilleton that preserve one objective across repeated PR-sized cycles. The queue must be able to select the next feature, prepare an isolated lane, invoke an approved executor, validate and record evidence, publish and request exact-head Mergeguez review, merge eligible work to `dev`, close metadata, and continue until exhaustion or a named real gate.

## Product direction

Use the roadmap's existing **Ritournelle** vocabulary for the recurring supervisor. Do not create a second competing workflow language. Reuse:

- Fresque for the broad objective;
- Feuilleton for dependency-ordered feature episodes;
- Embranchements and Manège for isolated lanes;
- Boussole, Compagnonnage, and runtime-gate for executor admission;
- Moulinette for bounded validation/fix loops;
- Fil d'Ariane and Épingles for evidence/findings;
- Mergeguez review and existing `feature_to_dev` policy for exact-head review and eligible merge;
- closeout evidence plus Feuilleton advancement for continuation.

## Invariants

1. One feature completion never means project completion while an eligible episode remains.
2. One controller tick may select at most one feature.
3. Base, branch, task, and head evidence are immutable and exact.
4. Replay is idempotent; leases prevent concurrent ownership.
5. Worker output is evidence, not authority.
6. Raw prompts, transcripts, provider payloads, host paths, credentials, and private runtime commands are not committed.
7. `main` promotion, releases, credentials, rulesets, app permissions, model routes, deployment, broad deletion, and destructive cleanup remain outside autonomous execution.

## Queued features

1. Normalize Feuilleton lifecycle states, explicit task identity, and deterministic selection.
2. Materialize ready Fresque/Feuilleton inputs into byte-stable task contracts and a private project journal.
3. Add a replay-safe reducer with immutable bindings, events, leases, limits, pause, and cancel.
4. Hydrate one PRêt-à-Coder task and prepare its isolated Manège lane.
5. Issue one-time runtime-gate receipts and execute one bounded, scope-checked worker attempt.
6. Add optional exact-scope Moulinette auto-commit after successful validation, never auto-push/merge.
7. Add an idempotent approved-broker feature publication bridge for exact branches and `dev` PRs.
8. Request and reconcile exact-head Mergeguez review across bounded ticks.
9. Execute one bounded Reprise fixer cycle and require fresh review after a new head.
10. Apply eligible `dev` integration, cleanup, closeout, and Feuilleton advancement atomically.
11. Run a bounded recurring supervisor until queue exhaustion or a named gate.

## Acceptance

The committed Fresque and Feuilleton validate and report ready; Fresque split returns eleven bounded candidates; each episode declares dependencies, acceptance, paths, validation, branch strategy, and a safe continuation boundary.
