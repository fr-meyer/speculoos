# Mergeguez exact-head readback contract

`speculoos.mergeguez_readback.collect_mergeguez_readback` is a provider-free,
read-only adapter for a broker-shaped PR-state payload. It does not call
Mergeguez, GitHub, Cursor, a runner, or a publication API.

## Required identity

The caller supplies the expected canonical `owner/repository`, positive pull
request number, base branch, head branch, and exact 40-character head SHA. The
payload must prove the same values in its top-level PR identity and in both
base/head repository references. The PR must be explicitly open and
non-draft. A mismatched or missing value is `blocked`; it is never inferred.

## Evidence requirements

The payload must include:

- `checks` with explicit readiness or complete passing check runs;
- a non-empty list of `reviews`, each with status and an exact reviewed head
  SHA; and
- a non-empty list of `sanitized_findings` (or the equivalent structured
  findings key).

A count such as `blocking_findings_count` is not a finding list and is blocked.
A review or finding whose SHA differs from the expected head is stale and is
blocked. `initial_head_sha` is checked when present to catch readback head
drift.

Findings are copied through an allow-list only: `id`, `category`, `severity`,
`status`, repository-relative `path`, optional positive `line`, exact
`head_sha`, and an optional bounded `summary`. Raw bodies, descriptions, and
unknown fields are not returned. Finding IDs must be unique, statuses must be
actionable, and paths cannot escape the repository.

## Result boundary

The report has `status: ok` only when every identity and evidence gate passes.
Otherwise it has `status: blocked` and explicit blockers. Every report carries
`provider_invoked: false` and `write_permitted: false`; even an `ok` report is
not permission to publish, request review, merge, delete a branch, invoke a
model, or widen scope.
