# Guarded publish-and-re-review planner

`publish-rereview-plan` is a provider-free, no-write verifier for one completed bounded repair cycle. It consumes four sanitized JSON receipts:

1. **Pre-publish PR state** — verifies the repository, open/non-draft PR, base branch, head branch, and exact current head.
2. **Publication receipt** — binds the guarded publication to the old exact head, records a different fresh head, and uses a terminal `published` or `pushed` status. Queued/acknowledged statuses such as `accepted` are rejected.
3. **Review-request receipt** — binds the completed Mergeguez request to the fresh head and requires explicit request evidence.
4. **Post-request PR state** — verifies the same PR scope, fresh head, and an actionable Mergeguez status.

Any missing, malformed, stale, ambiguous, or count-only evidence blocks the result. The verifier never calls GitHub, Mergeguez, Git, or a shell command. Successful publication and review-request receipts describe operations that already happened, so the report emits evidence only:

- `publication_evidence` binds the completed push to the old and new head SHAs;
- `review_request_evidence` binds the completed request to the PR number and exact new head SHA;
- `execution_boundary.proposed_operations` is always empty.

`writes_performed` is always an empty list because this command performs no writes itself. It never emits a future push or review-request proposal from receipts proving those operations already completed. Any later write requires a separate pre-execution plan and a fresh live-state read.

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
