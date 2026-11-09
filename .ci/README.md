# Independent CI policy core — C03 source checkpoint

This implements a versioned suite registry, deterministic change selection,
separate head/integration semantics, strict context binding and fail-closed
aggregation. It is not a deployed CI service or an independently authenticated
hosted receipt. Native workflow wiring and hostile-candidate execution remain
blocked until C04 supplies an approved, digest-pinned permissionless runtime.

## Trusted inputs and authentication boundary

Load the registry, planner and aggregate from an independently qualified immutable
controller ref. Candidate source must never select its own policy or supply the
GitHub needs conclusions. The aggregate recomputes the plan and requires exact
repository/run/attempt/base/head/integration/policy identities. A JSON source label
or a locally generated receipt is NOT an authentication mechanism: downstream
acceptance must also verify the actual trusted workflow/check identity and run
conclusion. A candidate-produced artifact or model verdict cannot grant CI authority.

The registry requires both head and integration, positive test floors and explicit
unit/integration/e2e/platform/security classifications. Changed-path inventory must
come from trusted metadata, include renamed old paths, and fail if it is incomplete.
Only a trusted selector may declare not-applicable, with a recorded rationale.
A selected missing/native/external driver blocks; it is never a green skip.

Each admitted runtime must be registered in trusted policy with its C04 qualification
SHA-256 and immutable image digest. An empty registry, missing qualification, unsafe
runtime, zero tests, failed/skipped/cancelled jobs, missing results, forged contexts
or head substituted for integration all block. The product registry deliberately
contains no runtime qualification yet. Neither a boolean assertion nor an input
flag can register one.

## Actual test execution, not an empty stub

The standard-library unittest executor performs discovery, records actual executed
counts and emits JUnit XML, a JSON summary and a log. Skips/expected failures do
not satisfy the positive floor. Its CLI is explicitly trusted-local only today;
without that opt-in it refuses to execute. The local output always says
independent_hosted_ci=false. The opt-in is not a sandbox or a CI qualification and
must not appear in a future untrusted-candidate workflow.

The full existing Speculoos suite is exercised through this executor during local
validation. Coverage/SARIF are not fabricated: no instrumented coverage or static
security adapter is declared implemented. They can be added as independently
qualified suites, never substituted for required unit or integration evidence.

## Bootstrap and acceptance still missing

No workflow was enabled, no check made required, and no hosted success is claimed.
No approved runtime qualification is recorded for this registry. Selecting or
installing a runtime, using a hosted candidate lane, publishing workflows or consuming
paid quota requires its own explicit scope authority.

Next: choose/authorize a qualification lane, bind a C04 profile, then wire a native
workflow with a metadata-only trusted controller, permissionless candidate jobs and
an always-evaluated aggregate. Candidate jobs receive no provider/repository secrets,
write-capable token, stored git credentials or host-control socket. The controller
must derive conclusions from GitHub job results plus a trusted supervisor, not
candidate-uploaded assertions. Run provider-free positive/negative fixtures at exact
head/integration refs before claiming C03 complete. No merge/provider/deploy action
is authorized by this source checkpoint.

## Local checks

Run test_independent_ci.py and test_independent_ci_runner.py. They cover missing,
failed, skipped and cancelled suites, zero/all-skipped execution, unsupported
platforms, policy tampering, attempt/SHA replay, secret-bearing runtime claims,
empty qualification registry, invalid paths/schema and bool/int coercion.
The standalone executor can run only already-trusted local tests until the runtime
boundary is qualified. Never use local success as an independent hosted receipt.
