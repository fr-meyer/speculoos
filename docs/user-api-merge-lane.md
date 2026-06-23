# user_api Merge Lane

## Purpose

The `user_api` merge lane is for owner-approved automation where a human has
reviewed the PR and explicitly asks Speculoos to execute the GitHub merge API
step. GitHub should record the approving user as the merge actor.

This lane is not unattended automation. It is a deliberate execution path for a
specific PR, branch, and head SHA.

## Status

`speculoos merge-plan` exists as a dry-run planner. It checks the requested PR
number, expected head SHA, merge actor profile, and normalized local review
evidence. With `--live-check`, it also reads live PR state through the broker and
verifies open state, base branch, head branch, head SHA, mergeability, and checks
without writing anything.

No credential setup, device flow, token minting, or live merge implementation is
included yet.

Future auth/device-flow work needs fresh explicit approval before it starts.

## Required Inputs

A live merge run must know:

- repository slug;
- PR number;
- expected base branch;
- expected head branch;
- expected head SHA;
- selected actor profile, normally `user_api`;
- merge method;
- validation evidence;
- explicit approval text or approval event reference.

If any of these are missing, the lane must stop before execution.

## Dry-Run Report

Before any live merge, Speculoos should produce a dry-run report containing:

- PR number and URL;
- base branch and current base SHA;
- head branch and current head SHA;
- selected actor profile;
- merge method;
- mergeability and required checks or review evidence;
- exact approval prompt;
- no credential values, auth headers, device codes, or private host paths.

The dry-run must fail closed if the live PR head SHA differs from the expected
head SHA.

Current dry-run command:

```bash
speculoos merge-plan --pr 123 --expected-head-sha <40-char-sha> --actor user_api
```

The current command reads `.speculoos/review-evidence.json`. A live check can
satisfy `github_checks` for the current dry-run plan when the broker reports
checks ready, but it does not write those live results back to metadata.

## Execution Sequence

1. Re-read live PR state immediately before merge.
2. Verify PR number, base branch, head branch, and head SHA.
3. Verify validation/check evidence required by the repo policy.
4. Verify the selected actor profile supports `merge_actor`.
5. Ask for explicit approval naming the PR number and head SHA.
6. Resolve the `user_api` credential through private host config only.
7. Call the GitHub PR merge API with the expected SHA guard.
8. Re-read the PR and verify GitHub reports the expected `merged_by` login.
9. Record sanitized evidence in `.speculoos` metadata.

The lane must not silently fall back to a bot/app merge. `mergeguez` remains an
explicit override only.

## Evidence

Committed evidence may include:

- PR number and URL;
- base branch;
- head SHA;
- merge commit SHA;
- GitHub `merged_by.login`;
- selected actor profile name;
- timestamp;
- validation summary.

Committed evidence must not include:

- access tokens;
- refresh tokens;
- device codes;
- auth headers;
- private host config paths;
- SecretRefs;
- full request/response dumps that may contain credentials.

## Failure Behavior

Abort before merge if:

- the PR head SHA changed after approval;
- selected actor profile does not support `merge_actor`;
- private host config is missing;
- the GitHub user access token cannot be obtained;
- required checks or validation evidence are missing;
- GitHub reports a different `merged_by` login after merge.

If verification after merge is ambiguous, record the ambiguity and stop. Do not
run corrective merge actions.
