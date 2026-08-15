# Provider-free PR automation integration

This worktree composes the seven local lane contracts without invoking a
provider, worker, broker, GitHub, or notification channel. Each lane keeps its
own JSON boundary; the integration layer only validates the presence and
safety of the bounded receipt summaries.

## Required lanes

The receipt requires:

1. `event_idempotency`
2. `mergeguez_readback`
3. `composer_attestation`
4. `repair_scope_validation`
5. `publish_rereview`
6. `cycle_ledger`
7. `dogfood`

Use `speculoos.pr_automation_integration.compose_integration_receipt` with
the actual sanitized producer receipts (or explicit common envelopes) and the
exact repository, PR number, and pre-publication head SHA. The result is
`speculoos.pr-automation-integration/v1` and is safe to serialize as a local
run receipt.

Schema-aware adapters extract identity only from the producer's validated
fields: the admitted event, Mergeguez readback facts, Composer worker receipt,
repair validation receipt, publish/re-review facts, bound cycle-ledger snapshot,
and dogfood identity. The publish/re-review adapter binds its old head to the
integration head while retaining fresh-head validation inside that producer.
Composer worker receipts and cycle-ledger snapshots emit their own durable
repository, PR, and head bindings; no adapter invents missing identity.

An explicit common envelope must use `speculoos.pr-automation-lane/v1` and
include canonical `repository` and positive
integer `pull_request` fields equal to the integration identity, `lane` (or
`lane_id`) equal to its key, and an exact head binding (`head_sha`,
`expected_head_sha`, `fresh_head_sha`, or `reviewed_head_sha`) equal to the
integration head. Its `blockers` field must be an explicit empty list.
Status-only receipts, unsupported producer schemas, malformed or non-empty
blockers, cross-repository or cross-PR evidence, and invalid path/head values
are rejected rather than silently narrowed or inferred.

Successful receipt statuses are lane-specific: `event_idempotency` accepts
`accepted`, `admitted`, or `passed`; `mergeguez_readback` accepts `ok` or
`passed`; `composer_attestation` accepts `accepted`, `attested`, or `passed`;
`repair_scope_validation` accepts `manual_gate_required` or `passed`;
`publish_rereview` and `cycle_ledger` accept `completed` or `passed`; and
`dogfood` accepts `awaiting_manual_publication`, `completed`,
`manual_gate_required`, or `passed`. Terminal or non-executed statuses such as
`exhausted`, `noop`, and `recovered` never satisfy a required lane.

The composer fails closed when a lane is missing, stale, ambiguous, exposes a
write/provider permission, reports non-zero external-action counters, or
requests a cycle above two. Blocked or rejected receipts never satisfy a
required lane, even when they report `all_passed=true`. Permission checks
include nested repair receipts such as `publication.allowed`. Producer schemas
that emit blocker lists must supply an explicit empty list on successful
receipts; any producer that supplies malformed or non-empty blockers is rejected.

## Local validation

From the integration worktree:

```text
PYTHONPATH=src python -m unittest \
  tests.test_pr_automation_integration \
  tests.test_pr_automation_actual_integration \
  tests.test_pr_automation_dogfood -v
PYTHONPATH=src python -m unittest discover -s tests -q
```

The full suite is a local gate only. It does not authorize a commit, push, PR,
review request, merge, deployment, endpoint, notification, or parent status
change.

## Manual gates after local integration

A passing local receipt is not live evidence. Before any external action,
separately verify the repository, branch, base, exact head, permissions,
approval scope, and current broker state. Live publication and re-review remain
explicit approval-gated operations; merge remains a separate manual gate.
