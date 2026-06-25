# Review Policy

Speculoos review evidence can come from several sources, but no external
reviewer owns merge authority.

## Current Defaults

- Codex/OpenClaw remains the supervising implementation and review lane.
- Pullfrog may auto-review useful PRs while it remains available and
  cost-appropriate.
- Manual Pullfrog reruns should be deliberate, not automatic.
- CodeRabbit may remain a comparison signal when available, but it is not a
  required gate.
- Self-managed PR reviewer work remains deferred until cost, privacy, control,
  or accounting concerns justify it.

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

- `pullfrog`: `required`
- `ponytail`: optional and warn-only

Evidence entries should record:

- reviewer or tool name;
- review status;
- relevant run URL or PR review URL;
- high-level finding summary;
- local validation commands and results;
- any fix-forward commits or follow-up tasks.

`pullfrog` evidence is useful when available, but it does not own merge
authority. When a repo or task sets `pullfrog` to `required`, merge planning
must block on pending, missing, unavailable, failed, or skipped Pullfrog
evidence unless the task explicitly allows a skipped result.

The default for `allow_skipped` should be `false`. A skipped required reviewer
is not the same as a clean review.

Live PR reads may satisfy reviewer evidence without committing transient API
results back into the repo. For Pullfrog, Speculoos accepts sanitized evidence
from the broker in this order:

- `reviewers.pullfrog` from the broker PR-state payload;
- Pullfrog-named check runs;
- Pullfrog-named commit status contexts;
- Pullfrog PR review summaries exposed by the broker.

If no Pullfrog evidence is found, the live status is `missing`. That is only a
warning for `optional` Pullfrog, but it blocks when the repo or task policy says
Pullfrog is `required`.

Required Pullfrog evidence must match the current PR head. A clean Pullfrog
review on an older commit is `stale`, and stale required reviewer evidence must
block just like missing or pending evidence.

Required Pullfrog is a live gate. Committed metadata alone must not satisfy it,
because reviewer state can become stale after new commits. `merge-plan` must be
run with `--live-check` when Pullfrog is required.

## Ponytail Simplicity Evidence

`ponytail` is a separate optional evidence source for over-engineering review.
It complements Pullfrog and normal review; it does not replace correctness,
security, accessibility, or CI checks.

The preferred native path is to run Ponytail in the active agent host and save
the `/ponytail-review` output. Speculoos can inspect that saved text:

```bash
speculoos simplicity-check \
  --repo . \
  --base dev \
  --ponytail-review-file .speculoos/ponytail-review.md \
  --json
```

If no native Ponytail output is supplied, Speculoos uses a conservative built-in
fallback scan over the Git diff:

```bash
speculoos simplicity-check --repo . --base dev --json
```

The fallback only reports obvious complexity signals such as newly added
abstract/interface layers, generic factory/provider/adapter indirection, a few
native-platform dependency traps, or very large single-file additions. Its
result is advisory. A `ponytail` source with status `advisory` can warn in
`review-evidence` and `merge-plan`, but it must not block merge planning while
the lane remains optional.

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
`github_checks` and `pullfrog` evidence in memory only. It does not trigger
Pullfrog, write metadata, approve, or merge.

When Pullfrog is missing or stale on the current PR head, use the guarded
trigger command instead of calling the broker directly:

```bash
speculoos review-trigger \
  --reviewer pullfrog \
  --pr 41 \
  --expected-base dev \
  --expected-head-branch speculoos/pr-041-review-trigger-command \
  --expected-head-sha <sha> \
  --confirm-trigger
```

`review-trigger` rereads live PR state first, verifies the exact PR/base/head
branch/head SHA, refuses to retrigger when Pullfrog is already current unless
`--force` is supplied, and defaults to the Pullfrog workflow-dispatch path.

## Boundaries

- Do not open artificial PRs just to exercise reviewers.
- Do not enable billing or paid reviewer paths without explicit approval.
- Do not allow reviewer bots to merge or publish.
- Do not give reviewer tools broad secrets or write access unless a later task
  explicitly designs and approves that path.
