# Plan — Autonomous project feature loop

1. Generate the broad objective with `speculoos fresque draft`.
2. Run `fresque critique` and `fresque ready`; commit the resulting explicitly ready artifact.
3. Generate the eleven dependency-ordered features with `speculoos feuilleton draft`.
4. Run `feuilleton critique` and `feuilleton ready`; commit the resulting explicitly ready queue.
5. Use `fresque split` to verify the bounded candidate PR set and carried constraints.
6. Publish this planning-only feature PR to `dev`, request exact-head Mergeguez review, and use the configured eligible `dev` merge/cleanup policy.
7. Finalize planning metadata and immediately start the current Feuilleton episode `feuilleton-queue-contract` in a new isolated worktree.
8. After every feature merge, advance the Feuilleton with exact evidence and continue to the next episode unless a named stop reason is recorded.

## Stop gates

- stale base/head/task/branch binding;
- failed validation, review, publish-check, merge-plan, or closeout readback;
- active lease owned by another run;
- manual-gated stable promotion, release, deployment, credentials, rulesets, app permissions, model routes, or destructive cleanup;
- exhausted queue.
