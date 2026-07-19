## Summary

Implements `pr-292-task-delivery-policy-guard` so structured task intent and the selected branch policy agree before publication or merge execution.

- adds `delivery_policy.mode: inherit_branch_policy`
- allows `stop_after_review` only with an explicit reason
- blocks ambiguous inherited early-stop wording, including equivalent merge-halt phrases
- fails closed on malformed auto-merge booleans and every unresolved implicit inheritance
- reports the effective delivery boundary and continuation decision
- makes merge-plan continuation actions follow the resolved policy

## Changed Files

- `.speculoos/README.md`
- `.speculoos/manifest.yaml`
- `.speculoos/surfaces/github.yaml`
- `.speculoos/surfaces/vibe-kanban.yaml`
- `.speculoos/tasks/pr-292-task-delivery-policy-guard.yaml`
- `docs/actor-policy.md`
- `docs/loop-command-parity.md`
- `docs/metadata-model.md`
- `specs/pr-292-task-delivery-policy-guard/commit-message.txt`
- `specs/pr-292-task-delivery-policy-guard/pr-body.md`
- `src/speculoos/delivery_merge_plan.py`
- `src/speculoos/delivery_policy.py`
- `src/speculoos/delivery_policy_repo.py`
- `src/speculoos/delivery_policy_schema.py`
- `src/speculoos/delivery_wording.py`
- `src/speculoos/auto_merge_shared.py`
- `src/speculoos/closeout_contract.py`
- `src/speculoos/merge_plan.py`
- `src/speculoos/preflight.py`
- `src/speculoos/publish_check.py`
- `src/speculoos/validation.py`
- `tests/test_delivery_policy.py`
- `tests/test_delivery_policy_validation.py`
- `tests/test_merge_execute.py`
- `tests/test_merge_plan.py`
- `tests/test_planners.py`
- `tests/test_preflight.py`
- `tests/test_publish_check.py`
- `tests/test_validation.py`

## Validation

- focused delivery-policy, validation, publish-check, and merge-plan tests
- full unittest discovery
- compileall and changed-file Ruff
- YAML/JSON parsing and `git diff --check`
- Speculoos validation and publish-check gates

## Release Flow

Feature PRs target `dev`; release/promotion PRs target `main`. The inherited feature policy continues through exact-head review, integration merge, configured cleanup, and closeout. Stable promotion remains separately gated.

## Documentation Impact

Updates `docs/actor-policy.md` and `.speculoos/README.md` with the structured task delivery contract and explicit review-only override.

## Publication Boundary

Code, tests, documentation, and repo-local Speculoos metadata only. No Vibe/Plancha cloud write, credential or model-route change, autonomous loop, GitHub App permission change, stable promotion, release, deployment, unrelated cleanup, or approval bypass. Conflicted PR #288 and its recovery worktrees remain untouched.
