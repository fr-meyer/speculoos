## Summary

- consume the existing `commit_identity_history` validation in `merge-plan`
- fail closed before policy-gated auto-merge when a required co-author trailer is missing
- anchor branch identity history to the tracked remote base before falling back to a local base ref
- add regression coverage for merge planning and confirmed auto-merge execution

## Task

`pr-303-auto-merge-commit-identity-gate`

## Validation

- focused merge-plan and auto-merge tests
- full unittest discovery
- Ruff on changed Python files
- compileall
- `git diff --check`
- private-data scan before publication

## Documentation Impact

No user-facing documentation changes required; the committed identity policy and merge-plan contract already describe this gate.

## Publication Boundary

This PR changes only local validation and merge-gate behavior. It does not read credentials, merge PRs, delete branches, update Project #4, promote releases, deploy services, change model routes, or alter autonomous-loop approval boundaries. Merge remains a separate explicit approval gate.

## Vibe/Plancha

No Vibe/Plancha surface update is required for this focused validation correction.

## Release / credential / model-route / autonomous loop

No release, credential, model-route, or autonomous-loop publication is performed by this change.
