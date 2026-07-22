# PR-297: role models and tmux runtime

## Objective

Make Speculoos enforce three distinct roles:

- `code_model`: Cursor Composer 2.5 **standard/normal**, never Fast.
- `fix_model`: the same verified non-Fast Cursor model for Reprise corrections.
- `review_model`: the existing primary `mergeguez_review` policy only.

Code and fix work use one explicit tmux session per work item. Tmux is a runtime boundary, not proof of task completion.

## Safety contract

Role-bound Cursor execution fails closed until a repo-contained sanitized JSON evidence file captured with `agent --list-models` records an exact selector, dated CLI build, capture time no more than seven days old, and verified catalog/entry SHA-256 digests. Generic/default/arbitrary selectors and every Fast entry are rejected.

Tmux launch is plan-only by default. Live start requires `--confirm-start` (standalone) or the existing `manege runtime-invoke --confirm-invoke` write gate. Raw commands, output, prompts, credentials, and host paths are not committed; evidence keeps private references and digests.

Reprise remains no-write: its plan/apply guard records `fix_model`, but live apply is still unimplemented. Review remains a Mergeguez request and is never run through the Cursor runtime.
