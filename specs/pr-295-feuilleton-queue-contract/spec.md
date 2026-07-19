# Spec — Normalize the Feuilleton project queue contract

## Problem

Feuilleton artifact validation and advancement currently disagree about lifecycle values. Validation accepts `planned`, `in_progress`, `blocked`, `completed`, and `skipped`, while advancement can emit or tolerate `ready` and `pending`. Episodes also lack a schema-backed task/base binding, so a future project controller cannot deterministically select and prepare a safe feature contract.

## Objective

Make Feuilleton a deterministic committed project queue:

- use one lifecycle vocabulary everywhere;
- bind executable episodes to explicit `task_id` and `base_branch` values;
- select exactly one dependency-satisfied planned episode or return a named blocked/exhausted reason;
- claim and complete episodes through idempotent artifact-only transitions;
- keep historical artifacts readable only through an explicit, documented compatibility boundary.

## Contract

### Lifecycle

Canonical episode states:

- `planned`
- `in_progress`
- `blocked`
- `completed`
- `skipped`

No command may emit an unvalidated state.

### Identity

Ready executable episodes carry:

- a safe `task_id`, unique among executable or completed episodes when present;
- `base_branch: dev` for the current feature queue;
- a Git-valid isolated branch under `run_location.branch`, unique among executable or completed episodes when present;
- an approved `feature_branch` or `new-worktree` execution strategy.

A completed episode retains its safe task/base/head execution binding. A
`skipped` episode never executed and therefore releases its tentative task/head
binding for a later planned episode; it cannot carry `evidence_refs`. Invalid identifiers, duplicate task/head
bindings among executable or completed episodes, Git-invalid branch components,
head-equals-base, unknown strategies, unsafe/non-feature bases, forward or
missing dependencies, nonterminal dependencies of `in_progress` or `completed` episodes, and ambiguous selection fail closed.

### Selection and transitions

A read-only selection report returns one of:

- exactly one next eligible planned episode with task/base/head bindings;
- blocked, with machine-readable unmet dependencies or episode state;
- exhausted, when all episodes are completed or skipped.

Claim is `planned -> in_progress`; completion is `in_progress -> completed`. Replaying the same requested state is idempotent. These writes affect only the chosen Feuilleton artifact and never branches, PRs, project surfaces, workers, or external services.

## Compatibility boundary

Historical draft artifacts may omit the new identity fields and remain inspectable/critiqueable, but readiness and executable transitions must return actionable migration blockers. Omission is the only compatibility allowance: any supplied task/base/head binding must be safe, use `dev`, and keep head distinct from base. Missing or legacy `ready`/`pending` statuses return `invalid_episode_status` during selection and must be normalized only through an explicit migration path, never silently during unrelated writes.

## Non-goals

No Ritournelle reducer, worker invocation, feature publication, review request, Reprise, merge, closeout, scheduler, release, stable promotion, or administrative/credential change.
