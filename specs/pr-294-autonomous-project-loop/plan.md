# Plan — Autonomous project feature loop

## Current foundation

1. `feuilleton-queue-contract` — completed.
2. `ritournelle-project-init` — completed.
3. `ritournelle-reducer` — PR #301 merged into `dev`; the Ruff baseline cleanup from PR #305 is also merged at `272f46f`. The follow-up planning slice is published as PR #306 and is undergoing exact-head review; merge remains separately gated.

## Parallelism-enabling foundation

4. `parallel-module-boundaries-v1` — split command registration and Ritournelle state/scheduler/execution/integration/supervision hotspots.
5. `parallel-task-contract-v2` — add DAG, read/write/generated/resource claims, and integration class.
6. Run in parallel after contract v2:
   - `parallel-conflict-reservations-v1`;
   - `parallel-decomposition-planner-v1`;
   - `autonomy-policy-envelope-v1`.

## Workboard execution bridge

Use OpenClaw Workboard as the first live backend after contracts and reservations exist:

- `workboard-surface-contract-v1` for no-write mapping/status;
- `workboard-card-sync-v1` for idempotent dependency-card synchronization without dispatch;
- `workboard-dispatch-reconcile-v1` for policy-gated dispatch and attempt/heartbeat/proof/closeout evidence.

Speculoos owns task leases, reservations, worktree preparation, validation, review, integration, and advancement. Workboard claims only subordinate worker attempts. Initial cards use existing Manège-prepared workspaces; Workboard-managed worktrees remain deferred.

## Parallel runtime wave

After the relevant frozen interfaces land, run these feature lanes concurrently where the Feuilleton DAG permits:

- `moulinette-auto-commit`;
- `exact-head-review-reconcile`;
- `reprise-execute`;
- `integration-closeout-advance`;
- `long-run-observability-v1`;
- `ritournelle-prepare-lane`;
- `runtime-receipt-execute`;
- `feature-publication-bridge`;
- `ready-frontier-scheduler-v1`.

## Control and recovery wave

- `worker-pool-backpressure-v1` with Workboard as the first dispatch backend;
- `workboard-card-sync-v1` and later `workboard-dispatch-reconcile-v1`;
- `integration-train-validation-v1`;
- `external-reconciliation-recovery-v1`;
- `parallel-recovery-simulation-v1`.

## Composition

Compose all required gates into `ritournelle-supervisor`. Dogfood one-trigger operation with at least three independent lanes and prove restart recovery, conflict prevention, bounded budgets, exact-head review, deterministic integration, and queue exhaustion.

## Delivery rule

Every implementation lane uses a new isolated worktree, its own task/branch/test module, an exact allowed write set, and the smallest valid dependency set. Shared registry/documentation updates should be generated or handled as explicit barrier work rather than edited independently by every lane.

## Stop gates

- stale task/base/contract/policy identity;
- unresolved write/resource conflict;
- failed validation or exact-head review;
- budget, retry, transition, concurrency, or wall-time exhaustion;
- lost or foreign lease;
- unreconciled external state;
- any stable promotion, release, deployment, credential, ruleset, app-permission, broad-deletion, model-route, or destructive-cleanup request.
