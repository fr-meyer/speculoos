# Plan — Integrate autonomy and parallelization into the current project

## Gate 0 — Current reducer closeout (complete)

1. Landed the narrow OpenClaw Mergeguez broker allowlist update for the exact approved semantic branches in PR #303.
2. Obtained fresh exact-head review for PR #301.
3. Merged PR #301 under separate authorization and closed its Project/metadata state.
4. Rebased this planning slice onto the exact PR publication base `dev` commit `272f46f143337877aa89e219baf353baf8b9cf14` before any publication; `c9ca6a255a1adfef23279453eab1dc37f1d9506b` is an earlier merged ancestor.

## Wave 1 — Parallelism-enabling foundation

These slices deliberately precede broad parallel implementation because they freeze interfaces and remove shared-file hotspots.

1. `parallel-module-boundaries-v1`
   - command registration table;
   - separate Ritournelle core, scheduler, execution, integration, and supervisor modules;
   - per-feature test boundaries.
2. `parallel-task-contract-v2`
   - dependency DAG;
   - read/write/generated/resource claims;
   - integration class.
3. Parallel after contract v2:
   - `parallel-conflict-reservations-v1`;
   - `parallel-decomposition-planner-v1`;
   - `autonomy-policy-envelope-v1`.

## Workboard bridge priority

Treat OpenClaw Workboard as the first executor backend for the generic parallel runtime—not a second scheduler or source of truth:

1. `workboard-surface-contract-v1`: no-write mapping, plan, status, and replaceable local card identity.
2. `workboard-card-sync-v1`: idempotently mirror the exact task DAG into cards without dispatch.
3. `workboard-dispatch-reconcile-v1`: dispatch only after Speculoos leases/reservations/runtime admission, then reconcile claims, sessions, attempts, heartbeat, proof, failures, and closeout as evidence.

Speculoos/Manège owns initial worktree creation. Workboard receives an explicit existing workspace path; Workboard-managed worktrees remain a later optional adapter after sandbox and dual-ownership concerns are resolved.

## Wave 2 — Parallel runtime components

Develop concurrently against frozen interfaces:

- validated Moulinette auto-commit;
- exact-head review reconciliation;
- bounded Reprise execution;
- integration/closeout/advance;
- long-run observability;
- lane preparation;
- runtime receipts/executor admission;
- policy-gated publication bridge;
- ready-frontier scheduler.

Each lane uses a separate worktree, task contract, branch, test module, and declared write set. Post-run Manège overlap checks remain mandatory even after reservation.

## Wave 3 — Parallel control and recovery

1. Worker pool/backpressure/heartbeat/orphan recovery after frontier, lane, receipt, and policy primitives; Workboard is the first bounded dispatch backend.
2. Workboard DAG card synchronization, followed by policy-gated dispatch and attempt/evidence reconciliation.
3. Integration train and validation sharding after reservation and integration primitives.
4. Idempotent external reconciliation after publication, review, integration, and policy primitives.
5. Deterministic parallel/recovery simulation after worker pool, integration train, and external reconciliation.

## Wave 4 — One-command composition

Compose the completed graph into `ritournelle run --until blocked`, then dogfood on a non-critical project with at least three independent lanes. Prove:

- concurrent execution without shared-write loss;
- bounded resources and budgets;
- restart recovery;
- no duplicate external actions;
- exact-head review and deterministic `dev` integration;
- safe pause/cancel/gate intervention;
- queue exhaustion rather than one-PR completion.

## Stop gates

- stale base, task, contract, branch, or policy digest;
- unresolved path/resource conflict;
- failed validation or exact-head review;
- exhausted budget, concurrency, retry, transition, or wall-time limit;
- active foreign lease or lost heartbeat requiring recovery;
- indeterminate external state that cannot be reconciled safely;
- stable promotion, release, deployment, credentials, rulesets, app permissions, model routes, broad deletion, or destructive cleanup.
