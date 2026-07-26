# Review Policy

Speculoos review evidence can come from several sources, but no external
reviewer owns merge authority.

## Current Defaults

- Codex/OpenClaw remains the supervising implementation and review lane.
- Self-managed reviewer evidence is the current required PR-review fallback
  when a third-party reviewer is unavailable or intentionally removed.
- Hosted Pullfrog and CodeRabbit are legacy comparison sources only. They should
  not be required, auto-triggered, or kept installed for Speculoos PR gates.
- `mergeguez_review` evidence is the first-party replacement lane under
  dogfood. After three clean hosted runs, it is the primary PR-review source.
  Speculoos can consume sanitized broker PR-state summaries, PR reviews, check
  runs, and commit statuses for this source.
- The hosted Mergeguez-side polling listener can now process
  `@mergeguez review --sha <head>` comments for Speculoos PRs and publish
  sanitized review evidence. The command protocol is defined in
  `docs/mergeguez-pr-command-protocol.md`.
- The listener may be run manually or by a small external scheduler. Scheduling
  is operational glue around the same review-only broker command; it should
  provide locking, logs, and alerts without granting push, merge, release,
  secret, app-admin, or ProjectV2 authority.
- This polling listener is the private, low-volume MVP. The scalable
  multi-repository public/private architecture is documented in
  `docs/scalable-pr-bot-architecture.md` and requires webhook ingress,
  idempotent claims, explicit policy, and budget controls before broad rollout.

## Feature Branch Naming

Feature pull requests targeting `dev` should use a head branch matching
`speculoos/pr-*`. A semantic branch that must remain outside that pattern may
be added as one explicit `head_refs` entry in `.speculoos/actors.json`; do not
replace the allowlist with a broad wildcard. The broker evaluates this policy
from the integration base, so a pull request cannot authorize its own branch.

## Review Evidence

Review evidence is normalized in `.speculoos/review-evidence.json` so merge
planning can produce a clear ready or blocked result before any write command is
considered.

Required merge-ready sources are:

- `local_validation`
- `github_checks`

Reviewer sources have explicit policy modes:

- `required`: block merge planning until the reviewer result is completed and
  clean.
- `optional`: record reviewer evidence when present, but do not block if it is
  missing or pending.
- `disabled`: do not expect this reviewer for the repo or task.

Current Speculoos repository policy:

- `required_pr_review`: requires a primary `mergeguez_review` result when
  hosted exact-head evidence exists
- `mergeguez_review`: the primary PR-review source for new Speculoos PRs
- `self_managed`: exact-head emergency fallback when hosted
  `@mergeguez review` evidence is unavailable; fallback use should be visible as
  a warning/fallback state, not treated as the normal path
- `pullfrog`: disabled/legacy only
- `coderabbit`: disabled/legacy only
- `ponytail`: optional and warn-only

Primary/fallback reviewer groups use this shape:

```json
{
  "required_pr_review": {
    "policy": "required",
    "primary": ["mergeguez_review"],
    "fallback_any_of": ["self_managed"],
    "summary": "Mergeguez review evidence is the primary required PR-review source.",
    "fallback_summary": "Self-managed evidence is accepted only as an emergency fallback."
  }
}
```

Evidence entries should record:

- reviewer or tool name;
- review status;
- relevant run URL or PR review URL;
- high-level finding summary;
- local validation commands and results;
- any fix-forward commits or follow-up tasks.

The default for `allow_skipped` should be `false`. A skipped required reviewer
is not the same as a clean review.

## Legacy Third-Party Reviewer Evidence

Speculoos still understands historical Pullfrog evidence so older task records,
closeout reports, and merge-plan tests remain readable. That legacy reader is
not an active dependency for new Speculoos PRs.

Do not add a new Pullfrog workflow, manually trigger hosted Pullfrog, enable
Pullfrog billing, or treat CodeRabbit as a gate for Speculoos work. If a target
repository already has current Pullfrog or CodeRabbit evidence, it may be
recorded as optional legacy context, but it should not be required for merge.

Mergeguez review output is exposed as a first-class reviewer source named
`mergeguez_review`, replacing the need for hosted reviewer apps once dogfooded.
Speculoos can consume that source from broker reviewer summaries, PR reviews,
check runs, or commit statuses. `mergeguez_review` must include or imply the
current reviewed head SHA, and should include blocking finding count, command
comment URL, and review or check URL when available. It is not ready when the
reviewed head is stale or missing, the run is pending, or blocking findings
remain.

The `@mergeguez review` surface is review-only. It may publish comments,
reviews, checks, and sanitized broker evidence; it must not push commits,
merge, release, update secrets, administer GitHub Apps, or update ProjectV2
state through the review command.

For multi-repository or public-repository use, `@mergeguez review` must be
guarded by the policy, idempotency, queue, and cost controls described in
`docs/scalable-pr-bot-architecture.md`; outside-contributor activity should not
trigger paid review by default.

## Ponytail Simplicity Evidence

`ponytail` is a separate optional evidence source for over-engineering review.
It requires native Ponytail output when the lane is used. It complements
normal review; it does not replace correctness, security,
accessibility, or CI checks.

The preferred native path is to run Ponytail in the active agent host and save
the `/ponytail-review` output. Speculoos can inspect that saved text:

```bash
speculoos simplicity-check \
  --repo . \
  --base dev \
  --ponytail-review-file .speculoos/ponytail-review.md \
  --json
```

If no native Ponytail output is supplied, Speculoos reports the source as
unavailable:

```bash
speculoos simplicity-check --repo . --base dev --json
```

The summary is `Native Ponytail review evidence missing; install/run Ponytail
to populate this source.` While the lane remains optional, `unavailable` only
warns in `review-evidence` and `merge-plan`; it must not block merge planning.
If a later task promotes Ponytail to a required gate, unavailable native
Ponytail evidence should block.

`review-evidence` can also perform the same read-only live check when the goal
is to inspect reviewer readiness before planning a merge:

```bash
speculoos review-evidence \
  --pr 33 \
  --expected-head-sha <40-char-sha> \
  --expected-base dev \
  --expected-head-branch speculoos/pr-033-live-review-evidence \
  --broker-command mergeguez \
  --broker-repo speculoos \
  --broker-with-project-token \
  --live-check
```

This command reads PR state through the broker and overrides transient
`github_checks` evidence in memory only. It does not trigger third-party
reviewers, write metadata, approve, or merge.

New Speculoos PRs should request hosted review through the first-class
Mergeguez requester:

```bash
speculoos request-review \
  --reviewer mergeguez \
  --pr 150 \
  --expected-base dev \
  --expected-head-branch speculoos/pr-150-mergeguez-review-gate-hardening \
  --expected-head-sha <sha> \
  --broker-command mergeguez \
  --broker-repo speculoos \
  --broker-with-project-token \
  --confirm-request
```

`request-review` rereads live PR state first, verifies the exact PR, base,
optional head branch, and head SHA, refuses to request another review when
clean exact-head Mergeguez evidence already exists unless `--force` is
supplied, and posts only the broker-owned `@mergeguez review --sha <head>`
request. It does not merge after requesting review.

`review-trigger` remains only as a disabled compatibility placeholder. Active
Pullfrog and CodeRabbit trigger paths are refused; historical Pullfrog evidence
may still be parsed for old records, but it is not an active Speculoos review
request lane.

For merge planning, `review-evidence` may still show emergency fallback state
for diagnosis, but `merge-plan --live-check` and `merge-execute` fail closed
until the required reviewer group has clean primary `mergeguez_review` evidence
for the exact head. A missing, stale, pending, blocked, or fallback-only review
must block the merge.

When Mergeguez publishes a stable check-run name, repository owners may require
that check in GitHub branch protection or rulesets for `dev`. Speculoos should
prepare exact recommended settings, but changing GitHub rulesets remains an
explicit maintainer action.

`speculoos ruleset plan` is the dry-run proposal surface for that action. It
can spell out required Mergeguez review checks, pull-request review settings,
conversation-resolution gates, enforcement mode, and rollback notes without
calling GitHub or mutating repository admin settings.

`speculoos tourniquet plan` is the no-write policy/budget counterpart for the
future webhook queue. It should be used to test public-repo maintainer opt-in,
fork policy, duplicate-run keys, and budget counters before any live webhook
or paid review worker is enabled.

## Boundaries

- Do not open artificial PRs just to exercise reviewers.
- Do not enable billing or paid reviewer paths without explicit approval.
- Do not allow reviewer bots to merge or publish.
- Do not give reviewer tools broad secrets or write access unless a later task
  explicitly designs and approves that path.
