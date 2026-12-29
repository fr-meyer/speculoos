# user_api Merge Lane

## Purpose

The `user_api` merge lane is for owner-approved automation where a human has
reviewed the PR and explicitly asks Speculoos to execute the GitHub merge API
step. GitHub should record the approving user as the merge actor.

This lane is not unattended automation. It is a deliberate execution path for a
specific PR, branch, and head SHA.

## Status

`speculoos merge-plan` is the read-only planner. It checks the requested PR
number, expected head SHA, merge actor profile, and normalized local review
evidence. With `--live-check`, it also reads live PR state through the broker and
verifies open state, base branch, head branch, head SHA, mergeability, and checks
without writing anything.

`speculoos merge-execute` is the live user merge command. It re-runs the same
live gates, requires exact approval text for the PR/base/head/SHA/user tuple,
calls the host broker's GitHub App user-token merge path, verifies
`merged_by.login`, re-reads the broker's post-merge PR state, and emits or
writes sanitized evidence.

When a matching `.speculoos/tasks/<task>.yaml` file is supplied with `--task` or
can be matched from the PR head branch, `merge-plan` requires an original-PR
`post_merge_expected` block before merge:

```yaml
post_merge_expected:
  pull_request: 123
  base_branch: dev
  head_branch: speculoos/pr-123-example
  head_sha: merge-plan-exact-head
  merge_actor: user_api
  delete_branch_after_merge: true
```

`head_sha` may be the exact 40-character SHA, but committed task metadata should
normally use `merge-plan-exact-head`; a commit cannot contain its own final SHA.
The exact SHA still remains mandatory as `--expected-head-sha` and is checked
against live broker PR state immediately before merge.

Credential setup and device flow remain outside this command. They still need a
separate fresh approval gate before any setup starts.

## Design Checkpoint

PR-024 keeps the lane design-only. It defines what later auth and execution
commands must prove, but does not add any auth setup, device flow, credential
lookup, token minting, or merge write.

The intended split is:

- `merge-plan`: read-only readiness report and exact approval prompt.
- `auth status`: read-only report of whether a private host-side
  `user_api` route appears configured, without printing paths or secrets.
- future auth setup: separate fresh approval gate before any device flow or
  user access token setup.
- `merge-execute`: separate fresh approval gate for the exact PR, base, head
  branch, head SHA, expected GitHub user login, and merge method.

Current status command:

```bash
speculoos auth status --actor user_api --json
```

The command reports committed actor profile metadata, selected role, future
broker command shape, and no-write/no-auth boundaries. It does not inspect
private host config.

An explicit read-only broker probe can ask the host broker whether the generic
`user_api` lane currently appears available:

```bash
speculoos auth status \
  --actor user_api \
  --broker-command mergeguez \
  --broker-status-check \
  --json
```

This calls broker `user-token-status --json` only. The CLI sanitizes the result
and omits token values, host paths, auth headers, device codes, private profile
names, and raw broker payloads. It may report coarse states such as
`available`, `expired_refresh_available`, `expired`, or `not_configured`, plus
the public GitHub login when the broker exposes one.

The broker status probe does not refresh tokens. It does not start device flow,
mint access tokens, inspect repository secrets, approve a PR, or merge anything.
If it reports `expired_refresh_available`, a refresh still needs a separate
explicit approval gate before any token operation happens.

The lane must remain useful when the selected target repository is not
Speculoos itself. A dogfood run against a real Model a la Carte PR showed three
portable prerequisites that target repositories must satisfy before a
`user_api` merge can be considered ready:

- committed `.speculoos/actors.json` must define `user_api` as a generic
  `merge_actor` profile;
- committed `.speculoos/review-evidence.json` must define local validation and
  GitHub checks evidence;
- live GitHub check normalization must treat successful required check runs as
  evidence, even when the legacy combined status API has no successful status
  contexts.

## Required Inputs

A live merge run must know:

- repository slug;
- PR number;
- expected base branch;
- expected head branch;
- expected head SHA;
- selected actor profile, normally `user_api`;
- merge method;
- validation evidence;
- explicit approval text or approval event reference.

If any of these are missing, the lane must stop before execution.

The exact approval wording should be concrete enough to be auditable. Default
shape:

```text
I approve user_api merge for <owner>/<repo> PR #<number> into <base>
from <head-branch> at head SHA <40-char-sha> using <merge-method>.
```

Approval must be collected after the final read-only merge plan and before any
credential resolution or merge API call. If the PR head SHA changes after
approval, the approval is stale and the lane must stop.

## Host-Side Auth Boundary

`user_api` credentials belong outside the repository and outside the execution
container logs. The committed repo may name the generic profile only:

```yaml
merge_actor: user_api
```

Private host config maps that generic profile to the approving GitHub account
through a GitHub App user access token lane. The lane should be constrained by
both the GitHub App permissions and the user's own repository access.

The CLI and broker must never print or commit:

- access tokens;
- refresh tokens;
- device codes;
- auth headers;
- SecretRefs;
- private auth profile names;
- private host file paths;
- raw request/response dumps that could include authorization data.

A future `auth status` command may report sanitized states such as
`not_configured`, `configured_unverified`, `available`, or `expired`, but it
must not reveal where or how secrets are stored.

## Dry-Run Report

Before any live merge, Speculoos should produce a dry-run report containing:

- PR number and URL;
- base branch and current base SHA;
- head branch and current head SHA;
- selected actor profile;
- merge method;
- mergeability and required checks or review evidence;
- exact approval prompt;
- no credential values, auth headers, device codes, or private host paths.

The dry-run must fail closed if the live PR head SHA differs from the expected
head SHA.

The dry-run must also fail closed when target repo metadata is incomplete. At a
minimum, it needs:

- an actor profile that supports `merge_actor`;
- local validation evidence;
- GitHub checks evidence from committed review metadata or the live check read;
- reviewer evidence required by repo or task policy;
- a read-only broker result proving the PR state was read without writes.

Current dry-run command:

```bash
speculoos merge-plan --pr 123 --expected-head-sha <40-char-sha> --actor user_api
```

The current command reads `.speculoos/review-evidence.json`. A live check can
satisfy `github_checks` for the current dry-run plan when the broker reports
checks ready, but it does not write those live results back to metadata.
Historical Pullfrog or CodeRabbit mentions are retained only as immutable
context; the active runtime does not read them as evidence. New Speculoos PRs
use exact-head `mergeguez_review` evidence produced by the hosted Mergeguez
listener/runner, with exact-head self-managed evidence retained as a diagnostic
emergency fallback. A required reviewer group whose primary reviewer is
`mergeguez_review` blocks `merge-plan --live-check` and `merge-execute`
until that primary evidence is clean for the exact PR head; fallback-only
evidence is not merge-authorizing.

Current execution command:

```bash
speculoos merge-execute \
  --task pr-123-example \
  --pr 123 \
  --expected-base dev \
  --expected-head-branch feature/example \
  --expected-head-sha <40-char-sha> \
  --approval "approve user_api merge PR #123 base dev head feature/example sha <40-char-sha> as fr-meyer" \
  --broker-command mergeguez \
  --broker-repo speculoos \
  --broker-with-project-token \
  --json
```

### Release promotions

Use `--release-pr` on both the plan and execution. Run the plan from a clean
`dev` checkout with current remote-tracking refs and complete history.

```bash
speculoos merge-plan --release-pr --live-check --dry-run \
  --repo-slug owner/repo --pr 123 --actor user_api \
  --expected-base main --expected-head-branch dev \
  --expected-head-sha <40-char-dev-sha> --json
```

The manifest must identify the same repository, integration branch and stable
branch (`main` or `master`). The matching actor policy must explicitly select
`dev`, the stable base and `user_api`, with automatic merging and branch
deletion disabled. Use a merge commit to preserve integration history.

The read-only broker must confirm the open, same-repository PR and ready
checks with an empty error list. Each reported check run must be complete
on the exact head with a successful, neutral or skipped conclusion. Legacy
commit statuses must agree with the summary. GitHub's pending state for
zero legacy contexts is valid when no contexts are reported.

The checked-out commit and `origin/dev` must match the live head,
and the tracked stable branch must match the live base. The stable tip must
be an ancestor of `dev` or a previous promotion merge whose second parent
is the unique common ancestor and has the same tree as the stable tip.
Missing evidence, local changes or divergence block promotion.

These checks establish that the promotion introduces no new branch commits.
Earlier integration merges and historical commits retain their recorded
attribution. The configured author still has to match the manifest. Ordinary
feature validation and merge plans keep their existing commit identity checks.
The execution step repeats the live checks and still requires exact approval,
review, CI and the normal post-merge verification.

### Post-merge metadata

When the task has a valid `post_merge_expected` contract, `merge-execute`
requests the repo-local `.speculoos` metadata commit by default so operators do
not accidentally fall back to a follow-up closeout PR. Use
`--no-post-merge-metadata-commit` only when deliberately opting out. The metadata
commit path first requires a clean checkout that can fetch, switch to, and
fast-forward the expected base branch. If direct fetch is unavailable in a
private container clone, it tries the approved broker `sync-branch` path and
only accepts a local ref fallback when that ref matches the broker-verified live
base SHA. If the checkout cannot prove the verified base commit cleanly,
`merge-execute` blocks before calling the live merge command. After verified
post-merge readback, it repeats the same fetch/broker-sync/verified-ref checkout
against the merge commit and still only writes metadata when local `HEAD` is
exactly the verified merge commit and only stages `.speculoos/` paths.
`--post-merge-metadata-commit` remains available as an explicit request when no
task contract is present.

## Execution Sequence

1. Re-read live PR state immediately before merge.
2. Verify PR number, base branch, head branch, and head SHA.
3. Verify the task `post_merge_expected` contract when task metadata is present.
4. Verify validation/check/reviewer evidence required by the repo policy.
5. Verify the selected actor profile supports `merge_actor`.
6. Ask for explicit approval naming the PR number and head SHA.
7. For inline metadata, fetch or broker-sync the local checkout to the clean
   base branch, verified against the live base SHA.
8. Resolve the `user_api` credential through private host config only.
9. Call the GitHub PR merge API with the expected SHA guard.
10. Re-read the PR and verify GitHub reports the expected merge commit,
   `merged_by` login, exact head SHA, and branch-deletion result.
11. Record sanitized evidence in the command report.
12. Fetch or broker-sync the base checkout to the verified merge commit and
    create a `.speculoos`-only metadata commit by default when the task has a
    `post_merge_expected` contract and the local base branch is exactly at that
    commit.

The lane must not silently fall back to a bot/app merge. `mergeguez` remains an
explicit override only.

## Readiness States

The lane should distinguish:

- `blocked`: required PR, head SHA, actor, auth, or evidence is missing or
  mismatched.
- `ready_for_approval`: dry-run checks passed, and the only remaining action is
  explicit human approval for the exact PR/head SHA.
- `approved_pending_execution`: approval exists but execution has not started.
- `merged_verified`: GitHub reports merged and `merged_by.login` matches the
  expected user.
- `merged_unverified`: GitHub reports merged, but actor verification is missing
  or ambiguous.

`merged_unverified` is a stop state. It is not permission to retry a merge.

## Evidence

Committed evidence may include:

- PR number and URL;
- base branch;
- head SHA;
- merge commit SHA;
- GitHub `merged_by.login`;
- selected actor profile name;
- timestamp;
- validation summary.
- approval wording hash or sanitized reference, when available.

Committed evidence must not include:

- access tokens;
- refresh tokens;
- device codes;
- auth headers;
- private host config paths;
- SecretRefs;
- full request/response dumps that may contain credentials.

When storing evidence for a merge, prefer a narrow record:

```yaml
merge:
  actor_profile: user_api
  expected_actor_login: <public-login>
  pr_number: 123
  base_branch: dev
  head_branch: feature/example
  expected_head_sha: <40-char-sha>
  merge_method: merge
  merge_commit_sha: <40-char-sha>
  merged_by_login: <public-login>
  verified_at: <iso8601>
```

## Failure Behavior

Abort before merge if:

- the PR head SHA changed after approval;
- selected actor profile does not support `merge_actor`;
- private host config is missing;
- the GitHub user access token cannot be obtained;
- required checks or validation evidence are missing;
- GitHub reports a different `merged_by` login after merge.

If verification after merge is ambiguous, record the ambiguity and stop. Do not
run corrective merge actions.
