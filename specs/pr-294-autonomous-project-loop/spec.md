# Spec — Autonomous project feature loop

## Problem

Speculoos can complete bounded PR workflows, but a successful PR must not look like project completion while ready work remains. The original plan solved continuity with a serial queue. Franck’s primary product requirements now add a stronger constraint: the project must run for long periods from one CLI trigger and execute the largest safe conflict-free task frontier in parallel.

## Objective

A committed Fresque and Feuilleton preserve one objective across repeated PR-sized cycles. From one bounded trigger, Ritournelle must:

1. reconstruct exact project state;
2. compute dependency-ready tasks;
3. reserve write paths and resources before dispatch;
4. prepare isolated Manège lanes;
5. execute as many conflict-free workers as policy and resources permit;
6. synchronize ready tasks into OpenClaw Workboard and dispatch subordinate worker attempts through policy-gated cards;
7. validate Workboard attempt evidence, capture canonical Speculoos evidence, and optionally commit;
8. publish, reconcile exact-head review, run bounded Reprise, and integrate eligible work to `dev`;
9. advance completed tasks, release reservations, reconcile Workboard cards, recover after interruption, and continue until exhaustion or a named gate.

## Product composition

Reuse existing vocabulary and contracts:

- Fresque and Feuilleton for objective and task DAG;
- Ritournelle for project reduction and supervision;
- Embranchements and Manège for isolated worktrees and integration;
- Boussole, Compagnonnage, and runtime gate for worker admission;
- Moulinette for bounded validation/fix loops;
- Fil d’Ariane and Épingles for evidence/findings;
- Mergeguez for exact-head review and eligible `dev` integration;
- OpenClaw Workboard for local cards, subordinate worker claims, sessions, attempts, heartbeats, proof, and bounded dispatch;
- closeout evidence plus Feuilleton advancement for continuation.

Speculoos artifacts and the private journal remain authoritative. Workboard is a replaceable execution surface: its mutable state is evidence and cannot authorize validation, review, integration, or task advancement.

## Invariants

1. One feature completion never means project completion while eligible work remains.
2. Each journal transition is atomic and replay-safe.
3. A supervisor cycle may coordinate multiple independently leased lane transitions.
4. No worker starts without exact task/base identity, declared write/resource claims, reservation, runtime admission, budget, and stop conditions.
5. Conflicts block before execution; post-run overlap detection remains mandatory.
6. External writes are idempotent and reconciled after restart before retry.
7. Worker output is evidence, not authority.
8. Stable promotion, release, deployment, credentials, rulesets, app permissions, broad deletion, model routes, and destructive cleanup remain outside autonomous execution.

## Acceptance

- One `speculoos ritournelle run --project ... --policy ... --max-parallel N --until blocked` command can continue a ready project.
- Ready-frontier selection is deterministic, dependency-aware, resource-aware, and conflict-aware.
- At least three independent dogfood lanes execute concurrently and integrate without shared-write loss.
- Crash/restart replay produces identical state and no duplicate push, PR, review, merge, cleanup, or advancement.
- Every planned slice has explicit dependencies, acceptance criteria, paths, validation, run location, task identity, and authority boundary.
