# Pullfrog requests and evidence

The adapter speaks the protected host broker's `pr-state` and
`user-pullfrog-rereview` protocols. It supports same-repository PRs under
`fr-meyer`. The repository must be allowlisted by the host broker for
dispatch and have a qualified, trusted default-branch
`pullfrog-exact-review.yml` workflow. Local tests use simulated broker
responses. They make no hosted qualification claim.

## Preview a request

Check out the PR head. The committed task must match the selected identifier,
branch, base branch, base commit and PR when those fields are declared.
Task identifiers must be exact. Legacy requests reject an explicit `--task`. The manifest must select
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

## Inspect current review threads

Replace `--dry-run` in the preview command with `--check-review-threads`.
This runs a read-only GitHub GraphQL query through an authenticated `gh` for
`github.com`. It needs neither the broker nor a workflow receipt. Each page
must match the open PR, both repositories, branch names and commit SHAs.
Each page also resolves both branch tips independently under `refs/heads/`.
GitHub can still report a PR's earlier base after the integration branch
moves. If either ref is missing, has moved or disagrees with the PR,
inspection stops. Wait for GitHub to refresh the PR and verify the new
commit pair before repeating the read.
The command accepts up to five pages of 100 threads each, at most 256 KiB
per page, with a 30-second query budget. Missing access, incomplete pages
and changes to the observed refs or thread count block the result.

`review_threads` reports the draft flag, total and unresolved thread counts,
the number of unresolved threads opened by Pullfrog, and a digest of the
thread metadata. The query excludes comment bodies. An unresolved Pullfrog
thread blocks the observation even if GitHub marks the diff outdated.
The root comment must identify the Pullfrog bot by login and account ID
`226033991`. A draft can be inspected. A successful inspection provides
no review verdict or merge permission.

## Check the result

Replace `--dry-run` with both `--pullfrog-receipt "$receipt"` and
`--pullfrog-receipt-sha256 "$verified_digest"`. Obtain the digest independently
from the trusted workflow. The file must be a regular UTF-8 JSON file with
no symlink components and at most 64 KiB. This mode also runs the live
thread inspection above and reads current broker state. It never dispatches.

A passing observation requires all of the following.

- The PR is ready for review and the live inspection finds no unresolved
  Pullfrog threads, including any opened since the workflow ran.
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
