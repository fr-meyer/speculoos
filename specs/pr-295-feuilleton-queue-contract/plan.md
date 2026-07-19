# Plan — Normalize the Feuilleton project queue contract

1. Centralize the canonical episode lifecycle constants shared by artifact validation and Feuilleton operations.
2. Extend episode parsing, revision, summary, and readiness checks with `task_id` and `base_branch`.
3. Add deterministic eligibility evaluation with explicit selected, blocked, and exhausted outcomes.
4. Expose read-only CLI selection/status output without writes or external calls.
5. Implement idempotent artifact-only claim and completion transitions.
6. Preserve historical draft inspection while requiring explicit migration before readiness/execution.
7. Add focused artifact, Feuilleton, and CLI tests for positive, negative, compatibility, ordering, replay, and idempotency cases.
8. Update artifact schema, command map, and Carte Blanche roadmap.
9. Run focused and full tests, targeted Ruff, compileall, metadata parsing, publish-check, private-data scan, and `git diff --check`.
10. Publish through the approved broker, request exact-head Mergeguez review, merge eligible work to `dev`, clean up, advance the Feuilleton, and launch the next episode.
