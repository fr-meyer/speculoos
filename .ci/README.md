# Public pull request tests

The [GitHub workflow](../.github/workflows/speculoos-tests.yml) runs on public
pull requests to `dev`. The two jobs fetch the advertised branch, PR head and
temporary merge from public Git refs and verify the exact event commits and
ordered merge parents. Each job builds the same test image from an immutable
Python base image and checks wheel hashes before it receives project files.
A Git bundle carries the selected commit and its history into the disposable
container, which verifies the commit again before checkout. The
container has no network access, repository token, checkout credentials or
host mounts. The result job requires both jobs to succeed.

To reproduce the test selection in a trusted checkout, install development
dependencies and run `PYTHONPATH=src python scripts/ci/public_tests.py`.
Every test must pass. The minimum counts include the review suites within
the overall count. Failures, skipped tests and incomplete discovery block
the result. See the workflow for the exact Linux environment.

These regression checks provide feedback for human review. They cannot
sign an independent CI receipt, select a trusted controller, qualify a
runtime, request an AI review, dispatch work or merge a pull request.

## Independent CI policy core

This implements a versioned suite registry, deterministic change selection,
separate head/integration semantics, strict context binding and fail-closed
aggregation. It is not a deployed CI service or an independently authenticated
hosted receipt. Native metadata/admission source is now present. Candidate execution,
trusted supervisor measurements and hosted activation remain blocked until C04
supplies an approved, digest-pinned permissionless runtime.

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

No independent controller workflow or required repository check is configured here.
No approved runtime qualification is recorded for this registry. Selecting or
installing a runtime, using a hosted candidate lane, publishing workflows or consuming
paid quota requires its own explicit scope authority.

Next: choose/authorize a qualification lane, bind a C04 profile, then finish the native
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

## Native metadata admission

The callable-only `independent-ci-admission-reusable.yml` is canonical under
`templates/reusable-workflows/` with an identical local runtime copy. No trigger,
consumer caller, configuration variable or GitHub setting was enabled. No ref-sync
binding is added: no caller exists and no published controller SHA is invented.

The aggregate job is always evaluated and always fails in this bootstrap stage,
even if synthetic policy admits a runtime. Metadata is not execution evidence.
The final always-run step preserves failure if configuration, checkout or collection
fails. This is not yet the programme’s always-present PR check: a trusted caller,
qualified supervisor and authenticated hosted execution must still be delivered.

A future separately approved caller must pin the reusable workflow and independently
configure `INDEPENDENT_CI_CONTROLLER_SHA` (immutable toolkit commit) and
`INDEPENDENT_CI_POLICY_BRANCH`. Caller/PR input cannot select controller code.
These variables are absent by default; adding them requires separate configuration
authority. The receipt’s controller SHA is provenance, not an attestation of code
qualification. Independent workflow identity/run verification remains mandatory.

Only that configured controller is checked out, with no stored Git credentials,
submodules or LFS. Candidate source is never checked out or executed. The short
metadata step alone receives the built-in read-only token. There is no elevated
token, provider secret, artifact extraction, cache restoration or write API.

The collector binds current open same-repository PR, configured base branch, exact
base/head, pull merge ref, and the merge commit’s ordered base/head parents. It
reads all changed-file pages (maximum 3000 files), retains rename/copy source
paths, rejects truncated/duplicate inventories, and rereads PR identity before
planning. PR-triggered events must also match that identity; target events are
rejected. `.ci/suites.v1.json` is fetched only at the trusted immutable base SHA.
Missing policy, missing merge candidate, head/base drift or API denial blocks.

REST uses fixed-origin GET only, bounded response sizes, no redirects and no
automatic retry (including 429). Error output does not echo HTTP bodies or tokens.
No local validation invokes this REST client with a real token. The JSON preflight
receipt always says authenticated_hosted_evidence=false and candidate_execution=false;
it deliberately feeds no invented suite results to the existing aggregate.

Tests add exact identities/parents, trusted policy selection, rename and pagination
coverage, replay races, invalid schemas, fork rejection, fixed-origin GET, redirect
refusal and rate-limit handling. Workflow tests cover callable-only activation,
minimal permissions, canonical materialization, immutable checkout and fail-closed
aggregate. Run test_independent_ci_native.py plus the toolkit-only
test_independent_ci_native_workflow.py with the existing policy/executor tests.
