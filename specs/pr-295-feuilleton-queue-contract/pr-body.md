## Summary

Implements `pr-295-feuilleton-queue-contract`, the first feature in the autonomous Speculoos project Feuilleton.

- normalizes episode lifecycle states across validation, status, and advancement
- keeps task/head bindings unique for executable or completed episodes; only skipped entries without execution evidence release unused bindings, while executable episodes must declare approved strategies, Git-valid isolated head branches, and `dev` base branches
- exposes deterministic read-only next-feature selection with explicit invalid-lifecycle plus named blocked/exhausted outcomes
- adds replay-safe artifact-only claim and completion transitions, while validation rejects persisted in-progress/completed episodes with nonterminal dependencies
- preserves historical inspection through an explicit compatibility/migration boundary

## Changed Files

- `.speculoos/croquis/pr-295-feuilleton-queue-contract.yaml`
- `.speculoos/manege/implementation/evidence/lane-manifest.json`
- `.speculoos/manifest.yaml`
- `.speculoos/surfaces/github.yaml`
- `.speculoos/tasks/pr-295-feuilleton-queue-contract.yaml`
- `docs/artifact-schemas.md`
- `docs/carte-blanche-roadmap.md`
- `docs/command-map.md`
- `specs/pr-295-feuilleton-queue-contract/commit-message.txt`
- `specs/pr-295-feuilleton-queue-contract/plan.md`
- `specs/pr-295-feuilleton-queue-contract/pr-body.md`
- `specs/pr-295-feuilleton-queue-contract/spec.md`
- `specs/pr-295-feuilleton-queue-contract/tasks.md`
- `src/speculoos/artifacts.py`
- `src/speculoos/cli.py`
- `src/speculoos/feuilleton.py`
- `tests/test_artifacts.py`
- `tests/test_cli.py`
- `tests/test_feuilleton.py`

## Validation

- focused Feuilleton, artifact, and CLI tests
- targeted Ruff on changed Python/test files
- full unittest discovery and compileall
- Feuilleton artifact validation and readiness
- Speculoos task validation and publish-check
- YAML/JSON parse, private-data scan, documentation sync, and `git diff --check`

## Release Flow

Feature PRs target `dev`; release/promotion PRs target `main`. This feature uses the configured exact-head Mergeguez review, eligible `dev` merge, branch cleanup, metadata closeout, Feuilleton advancement, and immediate next-episode continuation. No stable promotion is included.

## Documentation Impact

Updates `docs/artifact-schemas.md`, `docs/command-map.md`, and `docs/carte-blanche-roadmap.md` for the normalized Feuilleton project queue contract.

## Publication Boundary

This feature changes Feuilleton queue contracts, tests, documentation, specs, and repo-local metadata only. It does not execute the Ritournelle autonomous loop, perform Vibe/Plancha writes, push or merge from worker code, launch external workers, publish releases, deploy services, change credentials or model-route configuration, bypass approval or exact-head review, modify rulesets/branch protection/GitHub App permissions, or perform destructive cleanup.
