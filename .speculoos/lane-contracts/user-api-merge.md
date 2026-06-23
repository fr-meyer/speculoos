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
- record only sanitized evidence.
- treat missing target repo actor profiles or review evidence as blockers;
- treat stale approval as invalid when the PR head SHA changes.

Until the lane is implemented, `.speculoos/actors.json` may select `user_api`
as the default merge actor for policy evidence only.
