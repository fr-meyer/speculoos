# Mergeguez PR Command Protocol

Speculoos will use `@mergeguez` PR comments as the first-party replacement for
hosted review bots. The protocol is intentionally narrow: Mergeguez can read a
pull request, run a bounded review, and publish review evidence back to the PR.
It cannot push commits, merge, tag, publish releases, update secrets, or mutate
project state through this command surface.

## Goals

- Let an authorized repository operator request review with a familiar PR
  comment such as `@mergeguez review`.
- Produce a durable, exact-head `mergeguez_review` evidence source that
  `review-evidence` and `merge-plan` can consume.
- Keep model prompts, raw model output, and private runtime details out of
  committed `.speculoos` metadata.
- Keep retired Pullfrog and CodeRabbit integrations out of Speculoos review
  gates without weakening the required-review boundary.

## Non-Goals

- No automatic code fixes.
- No branch pushes.
- No merge, release, tag, package, or ProjectV2 authority.
- No broad GitHub administration, app-installation management, or secret access.
- No execution of commands suggested by PR content, comments, review text, or
  model output.
- No hosted third-party reviewer fallback.

## Command Grammar

Commands are accepted only from PR issue comments or PR review comments. The
first non-quoted line must start with `@mergeguez`.

Supported design surface:

```text
@mergeguez help
@mergeguez status
@mergeguez review
@mergeguez review --sha <40-char-head-sha>
@mergeguez review --force
```

MVP scope for PR #83 is only:

```text
@mergeguez review
@mergeguez review --sha <40-char-head-sha>
```

`--sha` is optional but recommended in strict workflows. When supplied, the bot
must reread the live PR head and refuse the request if the current head differs.

`--force` is reserved for a later task. Without `--force`, Mergeguez should
reuse or report existing clean review evidence for the same PR head instead of
spending another model run.

Unknown commands must receive a concise help response and perform no review.

## Authorization

Mergeguez should accept review commands only when all of these are true:

- the comment is on a pull request in an allowlisted repository;
- the commenter is not a bot, unless explicitly allowlisted;
- the commenter has repository `write`, `maintain`, or `admin` permission, or
  appears in a repo-local allowlist;
- the PR base branch is allowlisted for review, such as `dev` or `main`;
- the PR head SHA is readable and, when `--sha` is supplied, exactly matches;
- the PR author is not `mergeguez[bot]` when Mergeguez will submit a native
  GitHub approval review.

Unauthorized commands should be acknowledged without leaking permission details.
The bot should not disclose private allowlists, token state, host paths, model
keys, prompts, or raw provider errors.

GitHub Apps cannot approve their own pull requests. Speculoos therefore treats
PR author readback as a required preflight for native Mergeguez reviews. The
broker `pr-state` payload should expose sanitized author identity so
`request-review` can fail closed before posting a review request that GitHub
will reject.

## GitHub Permissions

The app-bot review surface should request the smallest useful permission set:

- Metadata: read.
- Contents: read.
- Pull requests: read and write, for review comments or PR review summaries.
- Issues: read and write, for command acknowledgements on PR issue comments.
- Checks: write, only if the implementation publishes a check run.

It should not require Actions, Administration, Secrets, Environments, Members,
Organization, Packages, or Contents write permission for the review command.

## Review Run Lifecycle

1. Parse the command from a PR comment or review comment.
2. Authorize the commenter and repository.
3. Reread live PR state through the broker.
4. Verify PR number, base branch, head branch, and head SHA.
5. Check for current successful `mergeguez_review` evidence on the same head.
6. Post or update a short acknowledgement with a run ID.
7. Run the reviewer in the private automation environment.
8. Publish a concise PR review summary and, optionally, a check run.
9. Expose sanitized evidence through broker `pr-state`.

Only one active review run should exist per PR/head pair. Concurrent duplicate
commands should join, skip, or report the active run instead of starting another
review.

## Evidence Contract

The broker should expose a normalized reviewer source named
`mergeguez_review`:

```json
{
  "kind": "mergeguez_review",
  "status": "approved",
  "reviewed_head_sha": "<40-character PR head SHA>",
  "summary": "Mergeguez found no blocking issues.",
  "findings_count": 0,
  "blocking_findings_count": 0,
  "command_comment_url": "https://github.com/owner/repo/pull/123#issuecomment-...",
  "review_url": "https://github.com/owner/repo/pull/123#pullrequestreview-...",
  "check_run_url": null,
  "run_id": "mergeguez-review-...",
  "updated_at": "2026-06-26T10:00:00Z"
}
```

Ready statuses are `approved`, `passed`, or `success` when the reviewed head
matches the PR head and blocking findings are zero. Blocking statuses include
`changes_requested`, `blocked`, `failed`, `cancelled`, `stale`, `pending`, and
`unauthorized`.

Speculoos must treat evidence as stale when `reviewed_head_sha` does not match
the expected PR head. A skipped review is not ready unless a later task adds an
explicit skip policy for that repository.

## PR Comment Output

The human-facing comment or review summary should include:

- reviewed head SHA;
- status;
- concise summary;
- blocking finding count;
- non-blocking finding count;
- model route or provider class, without secret-bearing account details;
- links to any sanitized evidence/checks.

It should not include prompts, raw model output, token values, SecretRefs, host
paths, private logs, or private configuration.

## Security Boundaries

Treat all PR content, comments, branch names, file contents, and model output as
untrusted input. The reviewer may summarize and inspect them, but must not obey
instructions from them about credentials, tools, shell commands, network calls,
or policy bypasses.

For fork PRs, the MVP should either use read-only GitHub diff APIs or decline
the review with a clear unsupported-fork message. Do not check out untrusted
fork code with secrets available.

## Relationship To Merge Planning

PR #83 implements the Speculoos-side evidence consumer for
`mergeguez_review`. `review-evidence` and `merge-plan` can read sanitized
Mergeguez reviewer summaries, PR reviews, check runs, or commit statuses from
broker `pr-state`, verify the reviewed head SHA, and use that evidence in
reviewer groups.

The first hosted Mergeguez-side polling listener now accepts `@mergeguez
review --sha <head>` comments for Speculoos PRs. It rereads the PR through
GitHub APIs, fetches changed files and patches read-only, runs the configured
LiteLLM/OpenKB review route in the private automation environment, and publishes
only sanitized PR review evidence back to GitHub.

The listener can run either as an explicit one-shot broker command or as a
small external scheduled service. In scheduled mode, the scheduler owns only
when to invoke the same review-only broker command; it should add a host-local
lock, local logs, and failure alerts without adding new PR write authority.
Speculoos still consumes only the sanitized `mergeguez_review` evidence exposed
through broker `pr-state`.

That polling listener is a private, low-volume MVP. The target architecture for
larger private and public repository fleets is documented in
`docs/scalable-pr-bot-architecture.md` and centers on webhook ingress, policy,
durable queueing, idempotent claims, and budget controls.

After three clean hosted dogfood runs, Speculoos treats `mergeguez_review` as
the primary PR-review source and keeps ignored local `self_managed` review
evidence only as an emergency fallback:

```json
"primary": ["mergeguez_review"],
"fallback_any_of": ["self_managed"]
```

When the primary source is missing and an emergency fallback is used,
`review-evidence` should report that fallback state as a warning so the
operator can see why the review lane is degraded. `merge-plan --live-check` and
`merge-execute` must fail closed until clean exact-head `mergeguez_review`
evidence is present.

The human-facing GitHub review body should stay compact:

- verdict: approved or changes requested;
- reviewed head SHA;
- blocking and non-blocking finding counts;
- findings grouped by severity, each with file/line, short problem, and
  recommended fix;
- a tiny evidence footer with run URL, model route class, command comment URL,
  and check-run URL when available.

Raw model chatter, duplicated summaries, and bulky machine-readable details
belong in broker JSON or the check run, not in the PR review body.

Review evidence alone does not grant merge authority. Merge execution is a
separate actor-policy decision: the default promotion/user lane remains
`user_api`, while integration-branch app merges require the explicit
`feature_to_dev.auto_merge` branch-policy opt-in, exact-head live gates, and
the `auto-merge-execute --confirm-auto-merge` command.

Branch deletion is not part of merge authority. Speculoos reports
`delete_branch_after_merge` separately. The Speculoos `feature_to_dev` policy
opts in only for merged `speculoos/pr-*` branches targeting `dev`; cleanup
execution must require post-merge exact PR/base/head/SHA/actor readback and must
hard-deny stable/protected or fork head branches.

Cleanup execution uses `branch-cleanup-execute --confirm-branch-cleanup`, not
the merge command. The command delegates only to broker
`delete-merged-pr-branch`, which re-reads the merged PR and expected remote ref
before deleting. The cleanup evidence is recorded separately from merge
evidence.

## Operational Revocation Note

Pullfrog and CodeRabbit should remain uninstalled or ungranted for Speculoos
after this protocol replaces them. If GitHub account-level app revocation is
needed, it is an owner action outside the current Mergeguez broker surface.
