# Spec — Ritournelle replay-safe single-transition reducer

## Problem

Project initialization materializes deterministic task contracts and a Git-private
journal, but Speculoos cannot yet advance repository project state safely. Without a
replayable reducer, concurrent writers, stale bases, or ambiguous transitions could
mutate project state unpredictably or leak authority into workers and external
surfaces.

## Objective

Add a fail-closed `ritournelle step` boundary that:

- replays the append-only private journal into identical reducer state;
- proposes and optionally applies at most one typed transition per step;
- binds immutable project, source, task, and base identities before advancing;
- stops on stale base, foreign active lease, exhausted limits, timeout, pause,
  cancellation, or manual gate without worker, branch, publication, review, merge,
  or external writes.

## Contract

### Replay

The reducer consumes the Git-private `kind: ritournelle` envelope and rebuilds
state only from ordered journal events. Sequence numbers must be contiguous from 1.
Unknown, malformed, duplicate, or out-of-order events fail closed.

### Single transition

Each step computes one proposed transition or a machine-readable stop reason. Dry-run
is the default. Apply appends exactly one event after `--confirm` matches the dry-run
`step_plan_sha256` and the prior journal bytes still match the replayed state.

### Immutable bindings

`--project-id` must match the journal envelope. Optional `--task-id` must match the
currently selected task binding. The reducer recomputes the immutable project-plan
digest, requires `--base` to remain `dev`, and compares the exact local base commit
to the source HEAD recorded at project initialization. Before selecting a task—and
again on every later step—it revalidates the selected task-contract path, exact byte
digest, schema, identity, and `dev`/feature branch bindings.

### Stop gates

Automatic transitions fail closed when the reducer is paused, cancelled, manually
gated, timed out, transition-limited, bound to a stale base, or blocked by another
owner's active lease.

### Write boundary

Apply may update only the Git-private journal at
`git-private:speculoos/ritournelle/<project-id>/journal.json`, preserving mode `0600`
and exact-byte replace semantics. No worker, worktree, branch, push, PR, review,
merge, release, or external write occurs in this episode.

## Non-goals

No lane preparation, runtime receipts, executor attempts, Moulinette auto-commit,
publication bridge, review reconciliation, Reprise execution, integration closeout,
or recurring supervisor loop.
