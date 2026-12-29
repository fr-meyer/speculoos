# Review policy

Pullfrog is the sole AI reviewer for this repository. The manifest disables
Mergeguez review and self-managed fallback. Publication and merge use separate
authority. A reviewer cannot push, publish, merge, change provider settings or
administer repository policy.

## Request and verify a review

Use [the Pullfrog adapter](pullfrog-review.md) to preview or request an
exact-head review through the protected broker, or to check a pinned receipt
against live GitHub state. A confirmed request records a request id. Only
readback can record a clean review observation. The host controls the
repository allowlist, workflow, dispatch journal and credentials.

The task and manifest must match the checked-out PR head. A declared
[review runtime gate](artifact-schemas.md#task-model-evidence) can require
Boussole evidence for the reviewer independently of the worker's handoff.
The workflow gate requires zero findings, zero unresolved Pullfrog threads
and an exact match for both the PR base and head.

## Merge readiness

`.speculoos/review-evidence.json` declares required local validation, GitHub
checks and a single required reviewer group.

```json
{
  "required_pr_review": {
    "policy": "required",
    "primary": ["pullfrog_review"],
    "fallback_any_of": []
  }
}
```

A committed status string, a broker status override or a previously observed
review cannot prove that the base, head and review threads are still current
at merge time. When the manifest requires Pullfrog, `review-evidence` and
`merge-plan` report the missing fresh verification as a blocker. Both merge
execution commands inherit the blocker. The legacy auto-merge adapter cannot
use a native Mergeguez approval to satisfy Pullfrog policy. A worktree edit
or deletion cannot remove the requirement from a committed manifest.

The host must supply fresh review and CI evidence and guard both refs at
the point of integration. The current protected review request and receipt
adapter has no merge operation. Host qualification and human approval remain
separate from local test results. Do not open artificial PRs, enable billing,
or change App grants or branch protection for review tests.

## Feature branches and legacy compatibility

Feature pull requests targeting `dev` should use a branch matching
`speculoos/pr-*`. Additional named branches require a narrow `head_refs`
entry in the integration base's `.speculoos/actors.json`. A PR cannot approve
its own branch.

The older Mergeguez requester is available only to repositories explicitly
configured for that primary. The combined legacy `publish-review` command checks
that policy before its first write. Historical records and the older protocol
remain available for interpreting prior runs. `review-trigger` stays disabled.

## Optional simplicity review

Ponytail can report overengineering independently of correctness and CI.
Capture native feedback through the active agent host and inspect it with
`speculoos simplicity-check --repo . --base dev --ponytail-review-file
.speculoos/ponytail-review.md --json`. Missing native output is advisory.
