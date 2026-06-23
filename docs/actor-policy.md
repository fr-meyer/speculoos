# Actor Policy

Speculoos separates workflow roles from concrete credentials.

## Actor Roles

- `commit_actor`: creates branch commits.
- `push_actor`: pushes branches.
- `pr_actor`: opens or updates pull requests.
- `merge_actor`: merges pull requests.
- `release_actor`: publishes tags and releases.
- `review_actor`: provides review evidence.

## Committed Profiles

Selectable, non-secret actor profiles are recorded in
`.speculoos/actors.json`. The CLI can inspect them with:

```bash
speculoos actors list --json
speculoos actors show --profile user_api --json
speculoos actors select --role merge_actor --json
```

These commands are reports only. They do not create credentials, change GitHub
settings, or perform a merge.

## Default Commit Policy

For current Franck-owned repositories, branch commits should use:

```text
Author/Committer: Franck MEYER <26621962+fr-meyer@users.noreply.github.com>
Co-authored-by: mergeguez[bot] <285669409+mergeguez[bot]@users.noreply.github.com>
```

This records human-approved agent-assisted work without exposing a private
email address.

## Default Merge Policy

Default committed policy:

```yaml
merge_actor: user_api
```

`user_api` is generic. The concrete GitHub user and credential are resolved by
private local config. In a concrete workspace, `user_api` maps to the approving
GitHub account through a host-held GitHub App user access token when
implemented.

The default merge flow should be:

1. Validate locally and through CI or equivalent checks.
2. Produce a merge dry-run with exact PR number, base branch, head branch, and
   head SHA.
3. Ask for explicit approval.
4. Merge through `user_api`.
5. Verify that GitHub records the expected user as the merge actor.
6. Record evidence in `.speculoos` metadata.

The detailed lane contract is `docs/user-api-merge-lane.md`. Until that lane is
implemented, selecting `user_api` is policy evidence only and does not create
credentials or perform a live merge.

## Explicit Overrides

- `human_web`: Franck merges in GitHub UI, then Speculoos verifies evidence.
- `mergeguez`: bot/app brokered merge; explicit override only.
- `local_human_authored_merge`: local merge commit with controlled Git metadata;
  higher risk and not a default v0 path.

Mergeguez may add `Co-authored-by:` trailers to a merge commit message when it
is explicitly selected, but those trailers do not change the real GitHub merge
actor.
