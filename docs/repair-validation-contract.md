# Repair scope and validation-gate contract

`speculoos.repair_scope` is the provider-free boundary for a bounded
changes-requested repair cycle. It consumes sanitized JSON evidence only; it
does not call GitHub, Mergeguez, Cursor, a runner, or any publication API.

## Scope input

`collect_repair_scope(payload)` requires:

- `repository`: canonical `owner/repository` slug;
- `pull_request`: positive integer;
- `head_sha`: exact 40- or 64-character head SHA;
- non-empty `allowed_paths` and `changed_files`, all repository-relative;
- non-empty sanitized `findings`, each with a unique `id`, actionable `status`,
  repository-relative `path`, and the same exact `head_sha`;
- an explicit `acceptance` list mapping every `finding_id` to one or more files;
- `metadata.task_id`, `metadata.status`, and optionally matching
  `metadata.head_sha`.

The scope is blocked when findings are absent, stale, duplicated, ambiguous,
malformed, or outside the declared scope. Changed files and acceptance files
must also remain inside `allowed_paths`. A deterministic `scope_digest` binds
all normalized scope fields.

## Validation receipt

`collect_repair_validation(scope, gates, manual_gate=None)` requires five
provider-free gate receipts: `diff`, `scope`, `metadata`, `compile`, and
`tests`. Every gate must say `status: passed` and carry the exact validated
`head_sha`; the scope gate also carries `scope_digest`.

The result is one of:

- `blocked`: scope or a local gate failed;
- `manual_gate_required`: all local gates passed, but publication approval is
  absent;
- `ready_for_publication`: an explicit approval repeats the repository, exact
  head, and scope digest.

Even the last status has `merge: false` and `review_request: false`. Publication
and re-review remain separate guarded actions. No receipt authorizes a merge,
branch deletion, provider invocation, or scope expansion.
