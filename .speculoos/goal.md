# Goal

Build Speculoos as a reusable CLI/package for spec-driven, PR-gated agent
workflows.

The CLI should graduate stable behavior from the OpenClaw workspace helper
`scripts/speculoos-loop` into a repo-neutral tool with clear metadata,
validation, dry-run planning, review evidence, and actor attribution.

Stop conditions:

- do not add live GitHub/Vibe/Project writes without a dry-run and explicit
  approval gate;
- do not store credentials, auth profiles, tokens, or host paths in committed
  files;
- do not make the new CLI responsible for managing itself until it has parity
  for `status`, `preflight`, and `validate`.
