# Pullfrog requests and evidence

The adapter speaks the protected host broker's `pr-state` and
`user-pullfrog-rereview` protocols. It supports same-repository PRs under
`fr-meyer`. The repository must be allowlisted by the host broker for
dispatch and have a qualified, trusted default-branch
`pullfrog-exact-review.yml` workflow. Local tests use simulated broker
responses. They make no hosted qualification claim.

## Preview a request

Check out the PR head. The committed task must match the selected identifier,
branch, base and PR when those fields are declared. The manifest must select
Pullfrog alone. See [task model evidence](artifact-schemas.md#task-model-evidence)
for the optional `review_runtime_gate`. A required declaration blocks a request
until its profile, adapter and evidence match.

```bash
speculoos request-review --reviewer pullfrog \
  --repo-slug fr-meyer/speculoos --broker-repo speculoos \
  --task "$task" --pr "$pr" --expected-base dev --expected-base-sha "$base_sha" \
  --expected-head-branch "$branch" --expected-head-sha "$head_sha" \
  --dry-run --json
```

Preview reads broker state without requesting a review. An authorized
operator can replace `--dry-run` with `--confirm-request` to submit the exact
identity. The broker owns the durable request journal, credential custody and
author allowlist. Repeating the same identity derives the same request id.
A timeout, malformed response or ambiguous dispatch requires reconciliation
through that journal. There is no forced retry. A broker acceptance returns
`requested` and no review verdict.

## Check the result

Replace `--dry-run` with both `--pullfrog-receipt "$receipt"` and
`--pullfrog-receipt-sha256 "$verified_digest"`. Obtain the digest independently
from the trusted workflow. The file must be a regular UTF-8 JSON file with
no symlink components and at most 64 KiB. This mode never dispatches.

A passing observation requires all of the following.

- The protected `pullfrog-review-authority-gate.v1` receipt contains a clean
  `pullfrog-review-contract.v3` exact-workflow result with no findings,
  blockers or unresolved Pullfrog threads.
- The latest observed `pullfrog-exact-review` and `pullfrog-review-gate`
  check ids, head, successful conclusions and GitHub Actions App identity
  match the receipt. The v4 gate external id must bind the actual repo, PR,
  base and head refs and SHAs, author, policy digest and review freshness digest.
- The latest observed Pullfrog bot review of this head is the receipt's
  exact GitHub review and has state `COMMENTED`.

The CLI reports only a review observation. It never grants merge permission,
changes reviewer configuration, or treats a check as human approval. A later
merge still needs fresh review and thread reconciliation, independent CI
and verification that both refs are unchanged.
