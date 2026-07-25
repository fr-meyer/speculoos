# Spec — One-trigger autonomy and safe parallel feature delivery

## Problem

The current autonomous-project plan can preserve a project across repeated PR-sized cycles, but its post-reducer queue is serial. One controller transition owns one selected task, every planned episode depends on the preceding episode, and Manège primarily detects overlap after workers have run. Worktree isolation alone therefore cannot maximize useful concurrency.

## Objective

Integrate two primary product requirements into the canonical `speculoos-autonomous-project-loop` Fresque and Feuilleton:

1. one bounded CLI trigger keeps a ready project running until exhaustion or a named real gate;
2. Speculoos computes and executes the largest dependency-ready conflict-free frontier permitted by policy, resources, budgets, and leases;
3. OpenClaw Workboard is the first live execution/coordination backend, while Speculoos remains the authoritative workflow state.

Target composition:

```text
speculoos ritournelle run \
  --project <project-id> \
  --policy .speculoos/autonomy-policy.yaml \
  --max-parallel <N> \
  --until blocked
```

## Required capabilities

- versioned task-contract DAG with read paths, exclusive write paths, generated namespaces, resource claims, and integration class;
- pre-execution conflict graph and path/resource reservations;
- parallel-safe CLI and Ritournelle module boundaries;
- decomposition planner and deterministic ready-frontier scheduler;
- digest-pinned autonomy policy envelope;
- bounded worker pool, backpressure, heartbeat, lease renewal, retry, and orphan recovery;
- an idempotent Workboard bridge for card DAG sync, subordinate worker claims, session/attempt linkage, heartbeat/proof collection, and dispatch reconciliation;
- validated auto-commit, publication, exact-head review reconciliation, Reprise, and deterministic integration train;
- crash-safe idempotent reconciliation of push, PR, review, merge, cleanup, and advancement;
- long-run status/intervention and deterministic concurrency/recovery simulations;
- one-command supervisor dogfood with at least three genuinely independent lanes.

## Authority boundary

Speculoos owns project state, task contracts, ready-frontier selection, path/resource reservations, validation, review, integration, and advancement. Workboard owns local operational cards, worker-attempt claims, sessions, attempts, heartbeats, proof, and dispatch. Workboard state is evidence—not authority—and a card reaching `done` cannot advance or integrate a task without Speculoos verification. Manège prepares worktrees first; the initial bridge points Workboard to those existing workspaces rather than allowing dual worktree ownership.

The policy envelope may authorize ordinary feature commit, push, PR, review request, and eligible `dev` integration within exact bounds. Stable promotion, release, deployment, credentials, rulesets, GitHub App permissions, broad deletion, and model-route changes remain manual.

## Historical continuity

- Keep the existing project id and completed Feuilleton episodes.
- Treat `ritournelle-reducer` as completed with PR #301 merged into `dev`; preserve its evidence and keep all post-reducer work in the planned graph.
- Do not rewrite landed evidence or task identity.
- Treat each reducer event as atomic even when the supervisor coordinates several independently leased lanes.
- Replace only the post-reducer serial delivery graph.

## Non-goals for this planning slice

No runtime implementation, commit, push, PR, Project mutation, review request, merge, deployment, scheduler change, credential change, or external action.
