# Scalable PR Bot Architecture

## Purpose

This document records the target architecture for running Mergeguez review
across many private and public repositories. The current polling listener is a
useful private-repo MVP, but it is not the preferred architecture for public
multi-repository scale.

The target keeps the same core safety rule: review evidence can help a merge
gate, but the review bot never owns merge authority.

## Current MVP

The current Mergeguez listener is host-side operational glue:

1. A user-systemd timer invokes `mergeguez review-listener <repo> --apply`.
2. The listener polls open PRs through the GitHub API.
3. It scans PR comments for `@mergeguez review --sha <head>`.
4. It verifies repo, PR state, base, head branch, head SHA, and commenter
   permission.
5. It reads PR patches through GitHub APIs, runs the review route, and publishes
   a PR review plus optional check run.
6. Speculoos reads sanitized `mergeguez_review` evidence through broker
   `pr-state`.

This is acceptable for a small set of private repositories. It is deliberately
not a promise that the polling MVP is optimal for public multi-repository use.

## Target Architecture

The scalable design is a GitHub App webhook service with a durable queue and a
policy engine.

### Components

1. **Webhook ingress**
   - Receive GitHub App events such as `issue_comment`, `pull_request`,
     `pull_request_review_comment`, `check_suite`, and `installation`.
   - Verify GitHub webhook signatures before parsing payloads.
   - Persist a minimal event envelope for audit and debugging.
   - Do not store raw secrets, auth headers, model prompts, or private runtime
     paths.

2. **Policy engine**
   - Evaluate installation, repository, event type, actor, PR base, head, fork
     state, labels, and repo configuration before any model call.
   - Return one of `ignore`, `acknowledge`, `queue_review`, or `blocked`.
   - Keep public-repo defaults stricter than private-repo defaults.

3. **Durable queue**
   - Enqueue review jobs with an idempotency key:
     `installation_id/repo_id/pr_number/head_sha/trigger_id`.
   - Deduplicate events before workers can spend model tokens.
   - Support retry with backoff for transient GitHub or model failures.

4. **Review claim store**
   - Track job state: `queued`, `running`, `succeeded`, `failed`,
     `cancelled`, `superseded`, or `skipped`.
   - Enforce one active review per repo/PR/head unless a trusted maintainer uses
     an explicit rerun command.
   - Supersede queued or running jobs when the PR head changes.

5. **Reviewer worker**
   - Fetch PR metadata and patches using a short-lived GitHub App installation
     token.
   - Apply path, file-count, patch-size, prompt-size, and model-budget limits.
   - Treat PR content as untrusted input.
   - Produce normalized findings only; do not execute commands from PR content.

6. **Publisher**
   - Publish sanitized PR review comments and GitHub check runs.
   - Record reviewed head SHA, finding counts, run ID, and check URL.
   - Never push commits, merge PRs, publish releases, update secrets, or mutate
     GitHub Projects from a review job.

7. **Speculoos merge gate**
   - Continue reading `mergeguez_review` through broker `pr-state`.
   - Reject stale, pending, failed, missing-head, or blocking evidence.
   - Keep merge execution in the separate `user_api` lane with exact human
     approval.

## Trigger Policy

### Private repositories

Private repositories may allow trusted collaborators to trigger review with:

```text
@mergeguez review --sha <head-sha>
```

The reviewer should still require:

- repository enabled in config;
- base branch allowed;
- same-repository head unless a repo explicitly enables fork review;
- actor allowed by explicit user/team policy;
- supplied SHA equal to the live PR head.

### Public repositories

Public repositories must default to no paid review for outside contributors.

Recommended public trigger modes:

- Maintainer comment: `@mergeguez review --sha <head-sha>`.
- Maintainer label: `mergeguez:review`.
- Maintainer-owned slash command through the GitHub App.

Outside contributors can open PRs and comment, but their comments should not
enqueue paid jobs unless a maintainer opt-in event occurs.

Fork PRs should stay read-only and model-gated. The worker may inspect GitHub
diff APIs, but it must not check out untrusted fork code with secrets available.

## Cost And Abuse Controls

The scalable service should enforce all of these before a model call:

- repo allowlist or installation policy;
- explicit actor or team allowlist for paid triggers;
- per-repository daily/monthly budget;
- per-actor daily/monthly budget;
- per-installation budget;
- global emergency kill switch;
- max files and max patch bytes per review;
- max prompt tokens and max completion tokens;
- one successful review per PR/head by default;
- explicit rerun command that is maintainer-only and rate-limited;
- no model call when the same PR/head already has ready evidence.

Public repositories should also have a conservative default such as:

- outside contributor PRs are acknowledged but not reviewed;
- maintainer opt-in is required for each head SHA;
- large diffs are summarized as unsupported or require manual override;
- suspicious event bursts enter a cooldown state.

## Idempotency Rules

The idempotency key must include:

- installation ID;
- repository ID;
- PR number;
- current head SHA;
- trigger identity, such as comment ID or label event ID.

The claim store should also keep a coarser PR/head key so repeated comments on
the same head can reuse or point to existing evidence instead of starting
another review.

Workers should re-check both the trigger key and PR/head key:

1. before queue insertion;
2. after claiming the job;
3. immediately before model invocation;
4. immediately before publishing review evidence.

This prevents the race observed in the polling MVP where a manual listener run
and scheduled listener run both processed the same command before either had
posted evidence.

## Data Model Sketch

Minimum durable tables or records:

- `installations`: installation ID, owner, enabled state, public/private policy.
- `repositories`: repo ID, full name, enabled state, allowed bases, fork policy,
  budget profile.
- `actors`: GitHub login or team slug, role, allowed trigger modes.
- `review_triggers`: event ID, actor, command, PR, head SHA, policy decision.
- `review_jobs`: idempotency key, state, attempts, model route, budget estimate,
  timestamps.
- `review_results`: status, reviewed head SHA, finding counts, check URL, review
  URL, sanitized summary.
- `budget_ledger`: estimated and actual token/cost records by installation,
  repo, actor, and job.

Retention should be short for raw event envelopes and longer for sanitized
review evidence and budget records.

## Implementation Slices

0. **No-write Tourniquet planner**
   - `speculoos tourniquet plan` emits the local event envelope, review-job
     schema, idempotency key, PR/head duplicate-run key, policy decision, budget
     counters, and dry-run worker boundaries.
   - The command performs no webhook deployment, GitHub App administration,
     queue writes, model calls, PR review publication, push, merge, release,
     ProjectV2 mutation, ruleset mutation, or credential changes.
   - This is the safe code-only skeleton for testing event selection, duplicate
     run handling, public-repo maintainer opt-in policy, fork policy, and budget
     limits before any live service exists.

1. **Harden current polling MVP**
   - Share the same lock between manual and scheduled listener paths.
   - Add local claim files keyed by repo/PR/head/comment URL.
   - Re-check existing evidence after claiming and before publishing.
   - Add stale-claim recovery.
   - Add explicit actor allowlist support, defaulting to Franck-only for
     personal repos until team use is designed.

2. **Add policy and budget preflight**
   - Move repo/base/head/actor/fork rules into a policy object.
   - Add dry-run budget estimates and per-repo/per-actor counters.
   - Add a global kill switch.
   - Keep the `tourniquet plan` report as the no-write acceptance shape for
     policy/budget changes.

3. **Introduce durable queue**
   - Replace direct immediate execution with queued jobs.
   - Keep the worker private and review-only.
   - Keep publishing idempotent.

4. **Move from polling to webhook ingress**
   - Add GitHub webhook signature verification.
   - Store sanitized event envelopes.
   - Route accepted events to the same queue and policy engine.

5. **Public-repo rollout gate**
   - Require maintainer opt-in for outside contributor PRs.
   - Document public fork behavior and cost limits.
   - Run a public-sandbox repository before enabling real public projects.

## Non-Goals

- No autonomous merges.
- No code-fix pushes from review jobs.
- No ProjectV2 mutation from review jobs.
- No release publication from review jobs.
- No secret, environment, app-administration, package, or deployment authority.
- No public-repo enablement until the webhook, queue, idempotency, policy, and
  budget controls are proven.

## Open Questions

- Which durable queue should be used first: Postgres-backed jobs, Redis, Cloud
  Tasks, or another host-local queue?
- Should team allowlists read GitHub teams live, or stay in private host config?
- How much sanitized event metadata should be retained for audit?
- What default public-repo monthly budget should be considered safe?
- Should Speculoos own policy files, or should Mergeguez own them with
  Speculoos consuming only normalized evidence?
