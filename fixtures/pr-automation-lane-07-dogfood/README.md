# Provider-free non-merge dogfood

This fixture is a bounded acceptance harness for the changes-requested repair
loop. It is intentionally independent from the live runner and sibling
implementation lanes.

Run it from the repository root:

```bash
python3 fixtures/pr-automation-lane-07-dogfood/acceptance_harness.py \
  --scenario fixtures/pr-automation-lane-07-dogfood/scenario.json --json
```

The command reads one JSON contract and emits one deterministic JSON receipt.
It exits `0` only when every case and global safety assertion passes. The
receipt is not written by the harness; callers may capture it as a local test
artifact.
Workflow-dispatch events are admitted only when they carry the explicit reason
`changes_requested` or `manual`, matching the production event-normalization
boundary.

## Cases

- duplicate and stale event no-ops, followed by a successful bounded cycle;
- missing Composer attestation;
- Composer model mismatch (`composer-2.4` vs required `composer-2.5`);
- changed path outside the accepted finding scope;
- failed validation gate;
- successful cycle with fresh exact-head validation/review evidence;
- two failed cycles with an explicitly validated intervening head transition,
  ending in explicit budget exhaustion.

The Composer receipt is a local policy fixture, not a provider invocation.
Successful cases stop at `awaiting_manual_publication`; the fixture never
commits, pushes, requests review, merges, contacts a broker, sends a
notification, or invokes a model. `not_requested_non_merge` is deliberate
evidence that the final review step remains a separate manual/live gate.

The stable contract is `pr-automation.dogfood.v1`. Keep the seed identity,
cycle identity, exact head SHAs, event decisions, gate reasons, external-action
counters, and manual-gate state when another lane consumes this fixture.
