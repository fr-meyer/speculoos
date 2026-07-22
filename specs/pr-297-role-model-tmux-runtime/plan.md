# Plan

## Objective

Bind Speculoos coding and fixing roles to a verified Cursor Composer 2.5 standard/non-Fast selector, preserve Mergeguez as the sole review route, and add an explicit tmux-per-work runtime boundary.

## Implementation

1. [x] Record code, fix, and review roles in a strict repository contract.
2. [x] Require exact, fresh, allowlisted Cursor catalog evidence for role-bound code/fix execution.
3. [x] Add plan-first tmux launch with explicit confirmation, duplicate-session protection, safe argv handling, and digest-only evidence.
4. [x] Project `fix_model` into Reprise plans and guards.
5. [x] Validate `review_model` against the existing Mergeguez review policy.
6. [x] Propagate the verified selector through the private runtime-profile boundary without committing host commands, paths, prompts, output, or credentials.
7. [x] Attest the actual model from exactly one sanitized Cursor initialization event and fail closed on missing, duplicate, malformed, Fast, or mismatched evidence.
8. [x] Validate bounded runtime completion, unchanged repository state, and complete session/process cleanup outside the committed evidence.
9. [x] Pass focused and full test suites, changed-file Ruff, compileall, Croquis, schema parsing, diff hygiene, and public-data checks.

## Runtime architecture

- A trusted operator host owns one tmux session per work item.
- The tmux session wraps one bounded, one-shot worker invocation so client disconnection does not terminate active work.
- Runtime tooling, credentials, raw logs, prompts, and model output remain outside the repository and outside the live Gateway process.
- The worker receives no Git/SSH credential mount by default and cannot commit, push, open pull requests, merge, release, or deploy.
- The Gateway receives no host Docker socket.
- Tmux launch proves process start only; downstream completion and model evidence remain mandatory.

## Publication sequence

1. Run repository validation and public-data checks.
2. Commit the coherent role/model, runtime, and task-surface changes.
3. Publish the dedicated feature branch and open a pull request to `dev`.
4. Link the pull request to the repository's GitHub Project.
5. Request exact-head Mergeguez review and resolve findings.
6. Keep merge as a separate authorization gate.

## Stop conditions

- Stop if current catalog evidence does not prove an exact Composer 2.5 standard/non-Fast selector.
- Stop if post-run evidence cannot attest the actual model without exposing private data.
- Stop if runtime execution requires broad host state, committed credentials, or Gateway Docker-socket access.
- Keep `review_model` on the existing Mergeguez route; do not introduce a second review executor.
