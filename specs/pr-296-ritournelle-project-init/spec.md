# Spec — Deterministic Ritournelle project initialization

## Problem

Speculoos can commit a project Fresque and dependency-ordered Feuilleton, but it cannot yet turn those exact planning inputs into a durable, replay-safe project instance. Reconstructing feature tasks by hand risks stale source plans, non-deterministic YAML, identity drift, unsafe path widening, and private runtime state leaking into commits.

## Objective

Add a fail-closed `ritournelle project-init` boundary that:

- consumes committed ready Fresque and Feuilleton artifacts from exact `HEAD`;
- binds their Git blob identities;
- derives one byte-stable task contract per Feuilleton episode;
- writes committed task contracts only behind explicit confirmation;
- initializes private replay journal state only under Git-private repository storage;
- never executes workers or performs GitHub, branch, review, merge, release, or deployment operations.

## Contract

### Exact source identity

Initialization rejects raw source arguments containing any `..` component, resolves each input through held no-follow parent descriptors, and requires a regular stage-0 index entry whose blob id, descriptor-read bytes, parent/leaf identity, and `HEAD` blob all agree. A dirty worktree copy, stale requested digest, missing/untracked input, symlink or swap race, wrong artifact kind, non-ready artifact, or mismatched project identity blocks before any write.

### Deterministic task materialization

Each Feuilleton episode maps to exactly one task contract. The emitted bytes are stable for identical committed inputs and include:

- episode and task identity;
- one canonical payload digest binding every top-level field outside `identity`;
- `base_branch: dev`;
- isolated head branch and required `feature_branch` or `new-worktree` strategy;
- dependency bindings with both episode and task identity;
- allowed/write scope;
- validation commands and acceptance criteria;
- inherited feature-to-dev delivery policy;
- source artifact blob bindings.

Duplicate or unsafe task identities, a head branch reused by multiple episodes, dependency cycles, missing dependencies, non-dev bases, paths with parent, dot, or empty components, normalized path overlap with blocked policy, and output collisions fail closed.

### Write boundary

Dry-run is the default. Confirmed apply may create only:

- deterministic repo-local task contract files; and
- Git-private Ritournelle journal state resolved through Git.

Contracts use `.speculoos/task-contracts/<project-id>/<task-id>.yaml`, separate from conventional PR metadata under `.speculoos/tasks/`. Each standalone contract carries a digest-bound `run_location` with the isolated branch and strategy. The private journal uses the stable logical path `git-private:speculoos/ritournelle/<project-id>/journal.json`; its physical path is resolved through Git so normal repositories and linked worktrees keep it outside the worktree. Existing identical outputs make replay idempotent, but an existing private journal is accepted only while it remains mode `0600`. Preflight traverses both filesystem roots through held no-follow parent descriptors and reads leaves with nonblocking no-follow descriptors, so a raced symlink or FIFO cannot redirect or stall validation. Existing divergent files, insecure journal permissions, unsafe overwrite targets, or stale inputs block before commit. Apply stages the complete cross-root output set, atomically creates destinations without overwrite, and rechecks every leaf inode, required mode, live parent inode, size, and final byte sequence after descriptor reads. It revalidates exact source HEAD/index/descriptor identity after staging immediately before output linking and again after complete-set verification, then re-verifies every destination and retained stage inode and repeats apply-state validation as the terminal transaction gate. It removes every file it created through the same descriptors if any write, source drift, or verification fails. Competing project-init writers use a Git-private exclusive transaction lock held from the first state read through the terminal success decision, so a concurrent parent or leaf replacement, source commit, or output creation by another cooperative writer cannot redirect or falsify verification or leave a successful partial initialization. Uncoordinated external writers remain outside this cooperative lock contract and are detected only when their mutation intersects a verification read. Descriptor-relative preflight/replay/final checks reject an existing or raced journal inode whose mode is not `0600`. No partial materialization is reported as success.

### Private journal

Runtime journal content is operational state, not committed evidence. It records only sanitized project identity, source bindings, task states, and reducer-ready event metadata. Raw prompts, transcripts, provider payloads, credentials, host paths, and model-route secrets are forbidden.

## Non-goals

No transition reducer, executor launch, branch/worktree creation, commit, push, pull request, review request, Reprise run, merge, closeout, scheduler, release, stable promotion, deployment, credential access, or external write.
