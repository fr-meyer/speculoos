## Summary

- bind code and fix roles to verified non-Fast Cursor Composer 2.5
- keep review exclusively on the existing Mergeguez policy
- add an explicit, plan-first tmux-per-work runtime backend
- attest the actual runtime model from strictly sanitized initialization evidence
- record only sanitized role, session, model, and digest evidence

## Safety

- missing, stale, generic, arbitrary, malformed, digest-mismatched, Fast, or undeclared model evidence fails closed
- tmux launch requires explicit confirmation and rejects duplicate sessions and unsafe argv
- raw commands, host paths, prompts, credentials, provider payloads, transcripts, model output, and Cursor session IDs remain outside committed artifacts
- role-bound invocation captures exactly one init event from the launched tmux stream and commits only its Cursor session-id SHA-256; later model attestation must match that digest, retain private session-id equality, and prove the inherited private correlation token, while an atomic create-exclusive digest claim makes each invocation token single-use under sequential or concurrent attempts
- the worker receives no Git/SSH credential mount by default and cannot publish or merge repository changes
- Mergeguez remains the sole review executor

## Validation

- focused unittest suite after review fixes: 209 passed
- full unittest discovery after review fixes: 734 passed
- changed Python files: Ruff passed
- compileall: passed
- Croquis artifact validation: passed
- bounded tmux CLI, atomic session creation, duplicate rejection, and cleanup checks: passed
- `git diff --check`: passed
- public-data and credential-like-value scans: passed
