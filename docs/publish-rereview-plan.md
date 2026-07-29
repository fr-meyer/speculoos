# Guarded publish-and-re-review planner

`publish-rereview-plan` is a provider-free, no-write planner for one bounded repair cycle. It consumes four sanitized JSON receipts:

1. **Pre-publish PR state** — verifies the repository, open/non-draft PR, base branch, head branch, and exact current head.
2. **Publication receipt** — binds the guarded publication to the old exact head, records a different fresh head, and uses a terminal `published` or `pushed` status. Queued/acknowledged statuses such as `accepted` are rejected.
3. **Review-request receipt** — binds the proposed Mergeguez request to the fresh head and requires explicit request evidence.
4. **Post-request PR state** — verifies the same PR scope, fresh head, and an actionable Mergeguez status.

Any missing, malformed, stale, ambiguous, or count-only evidence blocks the plan. The planner never calls GitHub, Mergeguez, Git, or a shell command. It emits proposals only:

- `push-branch` with the expected old and new head SHAs;
- `user-mergeguez-review-comment` with the PR number and exact new head SHA.

Both proposals are marked `manual_approval_required: true`. `writes_performed` is always an empty list. A later executor must re-read live state immediately before each write and must not treat this planner output as approval or as proof that a write occurred.

Example:

```text
speculoos publish-rereview-plan \
  --repo-slug fr-meyer/speculoos \
  --base dev \
  --branch feature/repair \
  --pr 321 \
  --pre-state fixtures/pre.json \
  --publication-receipt fixtures/publication.json \
  --review-request-receipt fixtures/review-request.json \
  --post-state fixtures/post.json \
  --json
```
