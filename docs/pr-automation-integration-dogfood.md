# Provider-free integration dogfood

`speculoos.pr-automation-integration/v1` composes the seven changes-requested
lanes without invoking a worker, provider, broker, Git operation, notification,
publication, or merge.

The entrypoint is the pure function
`speculoos.pr_automation_integration.compose_integration_receipt`. It accepts
sanitized JSON-shaped contracts for:

1. changes-requested event admission and cycle idempotency;
2. exact-head Mergeguez readback and sanitized findings;
3. repair scope and local validation gates;
4. Composer 2.5 attestation and bounded worker receipt;
5. the cycle/retry ledger;
6. the guarded publish-and-re-review proposal; and
7. the provider-free non-merge dogfood fixture.

The receipt is deterministic for deterministic inputs. A successful composition
has status `passed`, records every stage as a bounded receipt, sets all
external-action counters to zero, and reports `provider_invoked=false`,
`write_permitted=false`, `publication_allowed=false`, and
`parent_unblock_allowed=false`. It must not be interpreted as permission to
publish, request a live review, or merge. Those are separate approval-gated
operations.

Run the combined checks locally:

```bash
PYTHONPATH=src python3 -m unittest -v \
  tests/test_pr_automation_integration.py \
  tests/test_pr_automation_actual_integration.py \
  tests/test_changes_requested.py \
  tests/test_mergeguez_readback.py \
  tests/test_repair_scope.py \
  tests/test_composer_attestation.py \
  tests/test_publish_rereview_plan.py \
  tests/test_cycle_ledger.py \
  tests/test_pr_automation_dogfood.py
```

The integration receipt is local evidence only. Do not attach live provider
credentials, call Mergeguez, publish changes, request a review, or unblock the
parent solely because this dogfood passes.
