# Workboard dispatch and reconciliation boundary

The Workboard bridge is subordinate to Speculoos. The task contract, ready
frontier, conflict/resource reservations, worker-pool admission, journal,
validation, review, integration, and advancement remain Speculoos truth.
Workboard supplies replaceable card identity plus operational evidence.

## Dispatch/reconciliation seam

`workboard_dispatch.py` provides a pure `plan_workboard_dispatch` function.
It accepts an admitted worker-pool plan, a task-to-card/workspace mapping, and
observed Workboard attempts. The result is replay-stable and includes:

- bounded dispatch proposals keyed by the existing card idempotency key;
- explicit missing-card, missing-workspace, and card-identity blockers;
- running/stale attempt reconciliation using heartbeat deadlines;
- duplicate-attempt rejection;
- proof and closeout gates before Speculoos can treat an attempt as complete;
- immutable `plan_sha256`, `mutation_performed: false`, and
  `dispatch_performed: false` fields.

Planning never calls Workboard or starts a worker. The optional
`apply_workboard_dispatch` adapter is a separate boundary requiring an
explicit confirmation, a policy authority that allows the exact action for
every proposed mutation (`workboard_dispatch` for a new attempt and
`workboard_dispatch_reconcile` for an existing-attempt reconciliation), and
a writer implementing only the scoped methods. It must not be used as a substitute for
Speculoos status or closeout verification.

Existing worktrees are required by default. Workboard-managed worktree
creation is intentionally outside this seam so Manège/Speculoos do not create
dual ownership of a workspace.
