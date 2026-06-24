# user_api Merge Lane Contract

The `user_api` merge lane executes a GitHub PR merge only after explicit human
approval and only through private host-side user authorization.

Required boundaries:

- no credential setup without fresh approval;
- no auth/device-flow setup as part of design-only PRs;
- no credential values or private auth paths in repository files;
- no merge without exact PR number, base branch, head branch, and head SHA;
- no merge without a dry-run report and explicit approval;
- no silent fallback to bot/app merge;
- verify GitHub `merged_by.login` after merge;
- record only sanitized evidence;
- treat missing target repo actor profiles or review evidence as blockers;
- treat stale approval as invalid when the PR head SHA changes.

Implemented command path:

```bash
speculoos merge-execute \
  --pr <number> \
  --expected-base <base> \
  --expected-head-branch <head-branch> \
  --expected-head-sha <40-char-sha> \
  --approval "approve user_api merge PR #<number> base <base> head <head-branch> sha <40-char-sha> as fr-meyer" \
  --broker-command mergeguez \
  --broker-repo <repo-alias> \
  --broker-with-project-token \
  --json
```

The command must first run the same live gates as `merge-plan`, then call the
host broker `user-merge-pr` or `user-merge-release-pr`. A release promotion PR
must pass `--release-pr` and exact `--expected-base`/`--expected-head-branch`
values. The broker verifies `merged_by.login` and reports no token material.
