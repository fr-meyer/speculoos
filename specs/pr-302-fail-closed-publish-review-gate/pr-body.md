## Summary

Adds `speculoos publish-review`, a canonical fail-closed wrapper for the current safe interim lane before Le Commis is provisioned.

- runs `publish-check` before any broker write
- pushes the declared branch through broker `push-branch`
- opens or selects the PR through broker `create-pr` / `--pr`
- delegates exact-head Mergeguez review request to the existing `request-review` path
- rereads broker `pr-state` after the request and fails closed on base/head/SHA drift
- reports pending asynchronous Mergeguez review without claiming merge readiness

## Changed Files

- `.speculoos/tasks/pr-302-fail-closed-publish-review-gate.yaml`
- `README.md`
- `docs/command-map.md`
- `specs/pr-302-fail-closed-publish-review-gate/commit-message.txt`
- `specs/pr-302-fail-closed-publish-review-gate/pr-body.md`
- `specs/pr-302-fail-closed-publish-review-gate/spec.md`
- `specs/pr-302-fail-closed-publish-review-gate/tasks.md`
- `src/speculoos/cli.py`
- `src/speculoos/publish_review.py`
- `tests/test_cli.py`
- `tests/test_publish_review.py`

## Validation

- `PYTHONPATH=src /home/node/.openclaw/repos/speculoos/.venv/bin/python -m unittest tests.test_publish_review tests.test_cli.CliTests.test_publish_review_arguments_are_registered tests.test_cli.CliTests.test_planner_subcommands_are_registered`
- `PYTHONPATH=src /home/node/.openclaw/repos/speculoos/.venv/bin/python -m py_compile src/speculoos/publish_review.py src/speculoos/cli.py`
- `PYTHONPATH=src /home/node/.openclaw/repos/speculoos/.venv/bin/python -m unittest tests.test_request_review tests.test_publish_check tests.test_publish_review`

## Release Flow

Feature PRs target `dev`; release/promotion PRs target `main`. This task stops after branch publication, PR creation/selection, exact-head review request, and post-request readback. Merge requires separate user approval.

## Documentation Impact

Updated `README.md` and `docs/command-map.md` for the new `publish-review` command and its non-merge boundary.

## Publication Boundary

This feature changes a Speculoos CLI orchestration wrapper, tests, docs, specs, and repo-local metadata only. It does not provision Le Commis, perform Vibe/Plancha writes, run the autonomous loop, merge PRs, delete branches, publish a release, deploy services, change credentials or model-route configuration, bypass approval or exact-head review, change rulesets/branch protection/GitHub App permissions, or perform destructive cleanup.
