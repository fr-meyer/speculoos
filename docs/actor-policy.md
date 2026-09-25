# Actor Policy

Speculoos separates workflow roles from concrete credentials.

## Actor Roles

- `commit_actor`: creates branch commits.
- `push_actor`: pushes branches.
- `pr_actor`: opens or updates pull requests.
- `merge_actor`: merges pull requests.
- `release_actor`: publishes tags and releases.
- `review_actor`: provides review evidence.
- `promotion_merge_actor`: merges integration branches to stable branches.

## Branch Policies

`.speculoos/actors.json` may include additive `branch_policies` for branch-pair
routing. A policy matches a PR by base ref and head ref, then records the
expected PR author, reviewer, and merge actor for that lane.

Current intended routes:

- feature or task branches such as `speculoos/pr-*` target `dev`;
- stable promotion PRs use `dev` as the head and `main` or `master` as the
  base.

Native GitHub reviews require the reviewer app to be distinct from the PR
author. For Mergeguez native approval, `mergeguez[bot]` must not be the PR
author. Until a separate Le Commis author app is installed, Speculoos records
`franck_user_pr_author` as the interim PR author lane.

`speculoos le-commis plan` is the no-write setup planner for that future split.
It emits the GitHub App identity, selected-repository install scope,
permissions, host-held SecretRef requirements, forced-bridge command shape, and
dogfood evidence needed before Le Commis-authored PRs can become routine. It
does not create the app, generate keys, install permissions, deploy webhooks, or
open PRs.

## Committed Profiles

Selectable, non-secret actor profiles are recorded in
`.speculoos/actors.json`. The CLI can inspect them with:

```bash
speculoos actors list --json
speculoos actors show --profile user_api --json
speculoos actors select --role merge_actor --json
```

These commands are reports only. They do not create credentials, change GitHub
settings, or perform a merge.

## Default Commit Policy

For current Franck-owned repositories, branch commits should use:

```text
Author/Committer: Franck MEYER <26621962+fr-meyer@users.noreply.github.com>
Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>
```

This records human-approved agent-assisted work without exposing a private
email address.

## Default Merge Policy

Default committed policy:

```yaml
default_merge_actor: user_api
feature_to_dev_merge_actor: mergeguez_dev_merge
stable_promotion_merge_actor: user_api
```

`user_api` is generic. The concrete GitHub user and credential are resolved by
private local config. In a concrete workspace, `user_api` maps to the approving
GitHub account through a host-held GitHub App user access token when
implemented.

`mergeguez_dev_merge` is available only as a policy-gated integration-branch
merge actor. It uses the same exact PR/base/head-branch/head-SHA contract as
the existing `user_api` merge lane, verifies GitHub's post-merge
`merged_by.login`, and must stay disabled by default in branch policy until a
specific opt-in lane is approved.

The default merge flow should be:

1. Validate locally and through CI or equivalent checks.
2. Produce a merge dry-run with exact PR number, base branch, head branch, and
   head SHA.
3. Ask for explicit approval.
4. Merge through `user_api`.
5. Verify that GitHub records the expected user as the merge actor.
6. Record evidence in `.speculoos` metadata.

The detailed lane contract is `docs/user-api-merge-lane.md`. Until that lane is
implemented, selecting `user_api` is policy evidence only and does not create
credentials or perform a live merge.

## Auto-Merge Policy

`auto_merge` is an additive branch-policy field, not a global default. Branch
policies opt in only when their base/head route is narrow enough for exact live
readback.

The first live dogfood used three slices:

- PR #158 landed the `auto-merge-execute` command and proved that it refused to
  merge while `feature_to_dev.auto_merge.enabled=false`.
- PR #159 added a one-branch dogfood policy, reviewed exact head
  `1f095f745a2acf008085ee00c66a00b74aa9b3bb`, and was merged by
  `mergeguez[bot]` at merge commit
  `81aee4794feb24c1abbab85d84708ad5de1ff818` with branch deletion disabled.
- PR #163 proved the same lane with post-merge branch cleanup deferred to
  `branch-cleanup-execute`, then deleted only the expected merged PR branch.

After that proof, Franck approved routine Speculoos feature branches targeting
`dev` to continue through push, PR creation, exact-head Mergeguez review,
policy-gated app merge, and branch-policy-configured cleanup when every live
gate passes. The committed `feature_to_dev` policy is the repo-local expression
of that approval.

Auto-merge still requires exact current head, `dev` as the integration base,
clean mergeability, ready checks, native `APPROVED`, no later
`REQUEST_CHANGES`, zero blocking Mergeguez findings, and the
`mergeguez_dev_merge` actor. `main`, `master`, release, promotion, stable,
protected, fork, and cross-repo routes remain blocked.

## Branch Cleanup Policy

Branch cleanup is separate from merge execution. The schema/default posture is
`delete_branch_after_merge: false`; the Speculoos `feature_to_dev` policy opts
in after PR #163 proved the cleanup execution slice end to end.

The current read-only report does not delete anything. It only reports whether
cleanup would be disabled, eligible, or blocked. Eligibility requires post-merge
live PR readback for the exact PR number, base branch, head branch, head SHA,
and merge actor. Cleanup is hard-denied for protected or stable heads including
`dev`, `main`, `master`, `stable`, `production`, `release/*`, `stable/*`,
`production/*`, and `hotfix/*`, and for fork or cross-repo head branches.

`branch-cleanup-execute` is the execution surface. Without
`--confirm-branch-cleanup`, it performs no deletion. With confirmation, it calls
only the bounded broker `delete-merged-pr-branch` path after the
`branch_cleanup` report is eligible, then records sanitized cleanup evidence.
Stable, release, promotion, and `dev_to_stable` policies must keep
`delete_branch_after_merge: false` unless Franck explicitly approves a separate
stable-lane policy change.

## Task Delivery Policy

Bare or unstructured task prose does not override the selected branch policy.
Tasks may record the normal behavior explicitly:

```yaml
delivery_policy:
  mode: inherit_branch_policy
```

For an auto-merge-enabled feature policy, inheritance means continuing after
exact-head review through the integration merge and configured branch cleanup.
Stable promotion remains controlled by its separate policy and approval gate.
A task that intentionally stops after review must use a structured override:

```yaml
delivery_policy:
  mode: stop_after_review
  reason: deliberate human comparison checkpoint
```

`speculoos validate`, `publish-check`, and `merge-plan` resolve this field
against `.speculoos/actors.json`. With inherited enabled auto-merge, ambiguous
bare wording such as “stop before merge”, “do not merge”, “do not auto-merge”,
“hold the merge”, “review-only. No merge.”, or “merge remains excluded” is a
blocker. Implicit
inheritance always blocks when no matching branch policy can prove the effective
boundary; neutral wording does not turn an unresolved policy into a manual pass.
`auto_merge.enabled`, `delete_branch`, and
`delete_branch_after_merge` must be booleans when present; malformed values fail
closed instead of silently disabling the guard. Say “stop before stable
promotion” when that is the intended boundary. The merge plan also blocks
execution when `stop_after_review` is selected.

## Explicit Overrides

- `human_web`: Franck merges in GitHub UI, then Speculoos verifies evidence.
- `mergeguez`: bot/app brokered merge; explicit override only.
- `local_human_authored_merge`: local merge commit with controlled Git metadata;
  higher risk and not a default v0 path.
- `le_commis_app`: future PR author/publisher app; no review or merge
  authority.

Mergeguez may add `Co-authored-by:` trailers to a merge commit message when it
is explicitly selected, but those trailers do not change the real GitHub merge
actor.


## Bounded autonomous project authority

The pure policy envelope in speculoos.policy_envelope describes an opt-in
dev project run. It binds the repository, initial dev head, exact project-plan
digest, actions, repository paths, model and executor profiles, concurrency,
task/attempt/time budgets, expiry, and manual stop gates into one canonical
SHA-256 digest. A policy document or its digest is not an approval.

Before each autonomous action, the execution owner must read a verified,
unexpired approval for that exact policy digest and current counters from the
Speculoos project journal. The journal reader must verify every subsequent dev
head descends through authorized integration events. Every mutation also
requires a trusted scope reader that identifies the action's actual paths and
source digest. The digest must equal the caller's expected source digest. For
push and merge, the reader must inspect the changed paths and source identity
of the exact commit or PR diff, not merely values supplied by the caller.
The trusted reader must also classify all effects of that source. An unknown
classification fails closed; any manual-only effect (including broad deletion,
destructive cleanup, deployment, or release) is denied even under a routine
commit, push, or merge action. authorize_action rejects source drift,
undeclared actions or paths,
profile drift, exhausted budgets, active stop gates, missing approval, missing
or mismatched journal readback, and missing or mismatched action scope. Its
decision includes the observed journal sequence and verified scope digest; a
writer must compare both at its mutation boundary. External writes still
require their own durable intent receipts and reconciliation after
indeterminate results.

Stable promotion, releases, deployment, credentials, rulesets, app permissions,
model routes, broad deletion, and destructive cleanup cannot be placed inside
an autonomous envelope. Routine commit, push, PR publication, review request,
and eligible dev merge require explicit action entries. No live approval
reader, journal usage adapter, or autonomous dispatch is installed by this
contract alone.
