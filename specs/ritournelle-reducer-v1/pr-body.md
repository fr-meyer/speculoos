## Summary

Implements `ritournelle-reducer-v1`, the replay-safe reducer episode in the autonomous Speculoos project Feuilleton.

- adds a replay-safe Ritournelle reducer that appends at most one typed transition per `ritournelle step`
- recomputes immutable project bindings, verifies the exact base commit, and revalidates task-contract path, bytes, payload, identity, and branches on every relevant step
- fails closed on malformed replay, stale base or contract drift, foreign or expired leases, pause, cancel, manual gate, timeout, or exhausted limits
- reconciles merged PR #296, semantic planned task identities, an exact actor-policy allowlist for the nine declared episode branches, and publish-check support for semantic task ids
- preserves the Git-private mode-`0600` journal and strict no-worker/no-publication product boundary

## Changed Files

- `.speculoos/actors.json`
- `.speculoos/croquis/ritournelle-reducer-v1.yaml`
- `.speculoos/feuilletons/speculoos-autonomous-project-loop.yaml`
- `.speculoos/fresques/speculoos-autonomous-project-loop.yaml`
- `.speculoos/manifest.yaml`
- `.speculoos/surfaces/github.yaml`
- `.speculoos/tasks/ritournelle-reducer-v1.yaml`
- `docs/artifact-schemas.md`
- `docs/carte-blanche-roadmap.md`
- `docs/command-map.md`
- `specs/ritournelle-reducer-v1/commit-message.txt`
- `specs/ritournelle-reducer-v1/plan.md`
- `specs/ritournelle-reducer-v1/pr-body.md`
- `specs/ritournelle-reducer-v1/spec.md`
- `specs/ritournelle-reducer-v1/tasks.md`
- `src/speculoos/cli.py`
- `src/speculoos/publish_check.py`
- `src/speculoos/ritournelle.py`
- `tests/test_actors.py`
- `tests/test_cli.py`
- `tests/test_publish_check.py`
- `tests/test_ritournelle.py`

## Validation

- focused unittest suite (`tests.test_ritournelle`, `tests.test_cli`, `tests.test_actors`, `tests.test_publish_check`): 110 passed
- full unittest discovery: 795 passed
- Ruff 0.15.22 on changed Python files
- full `compileall`
- Speculoos task validation, delivery-policy alignment, and private-data scan
- YAML/JSON metadata parsing and `git diff --check`

## Release Flow

Feature PRs target `dev`; release/promotion PRs target `main`. This task stops after exact-head Mergeguez review; merging into `dev` requires separate user approval. No stable promotion is included.

## Documentation Impact

Updated `docs/artifact-schemas.md`, `docs/command-map.md`, and `docs/carte-blanche-roadmap.md` for exact base-commit binding, contract-integrity revalidation, reducer journal events, stop gates, and the no-worker step boundary.

## Publication Boundary

This feature changes Ritournelle reduction, tests, documentation, specs, and repo-local metadata only. It does not execute the Ritournelle autonomous loop, perform Vibe/Plancha writes, launch workers, create branches or worktrees from product code, push or merge from worker code, open PRs or request review from product code, execute Reprise, publish a release, deploy services, change credentials or model-route configuration, bypass approval or exact-head review, modify rulesets/branch protection/GitHub App permissions, or perform destructive cleanup.
