# Workboard dispatch and reconciliation boundary

The Workboard bridge is subordinate to Speculoos. The task contract, ready
frontier, conflict/resource reservations, worker-pool admission, journal,
validation, review, integration, and advancement remain Speculoos truth.
Workboard supplies replaceable card identity plus operational evidence.

## Dispatch/reconciliation seam

`workboard_dispatch.py` provides a pure `plan_workboard_dispatch` function.
It accepts an admitted worker-pool plan, a task-to-card/workspace mapping, and
observed Workboard attempts. The result is replay-stable and includes:

- bounded dispatch proposals keyed by the existing card idempotency key;
- explicit missing-card, missing-workspace, and card-identity blockers;
- running attempt reconciliation and stale-heartbeat detection;
- duplicate-attempt rejection;
- fail-closed admission and verified-stop blockers before closeout or retry;
- immutable `plan_sha256`, `mutation_performed: false`, and
  `dispatch_performed: false` fields.

Planning never calls Workboard or starts a worker. The optional
`apply_workboard_dispatch` adapter is a separate boundary requiring an
explicit confirmation and a policy authority that allows every exact proposed
mutation. Each `allowed_operation_digests` entry binds the authority's policy
digest, the immutable plan SHA-256, the action (`workboard_dispatch` for a new
attempt or `workboard_dispatch_reconcile` for an existing-attempt
reconciliation), and the operation's full canonical payload. That payload
includes the task, card, attempt, idempotency key, blockers, reason, and writer
payload, so authority for one operation or plan cannot authorize another. The
authority must also list the matching action in `allowed_actions`.

Application requires a writer implementing only the scoped methods. It must
not be used as a substitute for Speculoos status or closeout verification.
A stale heartbeat is insufficient proof that a worker stopped, so the planner
never marks that attempt failed. A failed or cancelled Workboard status alone
cannot authorize a retry. A `passed` Workboard proof alone cannot close a
completed card, including one whose observed closeout status says `closed`.
The operational adapter must read the Workboard task/run/session ledger and
claim heartbeat, verify the previous worker stopped before retry, and read back
canonical Manège admission evidence before card completion. Until that adapter
exists, these transitions remain blocked rather than issuing writer operations.

Existing worktrees are required by default. Workboard-managed worktree
creation is intentionally outside this seam so Manège/Speculoos do not create
dual ownership of a workspace.

## Private dispatch intent receipt

The dispatch writer now requires a private, owned receipt-directory descriptor
and one exact `DispatchReceiptContext` per proposed dispatch. The context holds
Speculoos's project and reservation ids plus an open Manège launch-evidence
file descriptor. The held launch file must be owned, single-linked, and not
writable by another user. The launch must be ready for the exact task and head,
use the Cursor backend and private-output boundary, and report no provider or
GitHub publication action. The writer receives a fixed-length `wb-<40 hex>` run id,
receipt digest, launch-file digest, launch head, and runtime-profile digest.
Before recording an intent, the seam also checks that the held directory is the
Git worktree root and its live HEAD matches the launch head.
That check invokes an absolute, root-owned system Git binary through a minimal
environment; an inherited `PATH` cannot replace the executable or forge the
head and worktree-root readback.
The receipt itself binds the operation and plan, contract, lease, reservation,
attempt, launch, allowed paths, and live no-follow workspace identity. It
stores a workspace-path digest rather than a host-private path.

The receipt is created with `O_EXCL` and fsynced before the external writer is
called. A second call for the same project/task/card/lease/reservation/attempt
never calls the writer: an identical receipt requires Workboard task-ledger
reconciliation, while changed launch or workspace facts conflict and block.
A partial file after a crash also blocks. A receipt is content identity and an
indeterminate-submission marker, not proof that Workboard started a worker or
that the model and output were attested. The operational adapter must still
bind the real task/run/session, canonical model/output digests, verified stop,
and Manège admission before completion or retry.

`read_dispatch_intent` is the no-write restart readback for one exact run id.
It accepts only a private owned directory and a single regular, owned receipt
with canonical bytes, a closed schema, a matching content digest, and the
deterministic attempt identity. A missing, partial, altered, or unsafe file
cannot be treated as a successful dispatch. The readback returns the recorded
intent only; the operational adapter must compare it with Workboard's actual
card, launch, run, session, and claim ledger before reporting a start or retry.

## Durable launch correlation and restart recovery

`reconcile_workboard_dispatch` is the Python recovery entry in
`speculoos.workboard_dispatch`. It reads one exact private dispatch intent,
calls the required `WorkboardRunsReader.read_card_runs(card_id)` seam, validates
the response with the canonical launch parser, and plans a correlation in the
existing Git-private Ritournelle reservation journal. It never calls the
dispatch writer.

The caller supplies the held durable `reservation_lease_id` separately from
the receipt's worker-admission lease and attempt. The owner reconstructs the
source-bound task, checks its raw file digest and normalized contract digest
separately, and validates the receipt's project, task and reservation against
that held or expired lease. Expiry continues to retain the hold.

A complete prepared launch records its requested session, preparation time and
saved claim owner/generation as pending correlation. Acceptance may advance
that same tuple once, retaining acceptance time, explicit optional accepted
run, effective run and accepted session. A mutable current claim cannot replace
the saved launch identity. Missing or incomplete readback leaves the hold
unchanged; accepted drift, downgrade, another admission attempt or another
reservation lease cannot overwrite the association.

Planning returns an exact content `confirmation` digest. Applying requires
that digest and `apply=True`. The canonical journal transaction revalidates
source, intent and reservation facts immediately before replacement.
An identical recovery is a byte-preserving replay. Legacy reservation schema
v1 is verified before a confirmed binding write migrates it to v2; acquire,
renew and expiry continue to preserve and validate v2 bindings.

The operational seam accepts `VerifiedGatewayRunsReader` for a fresh installed
Gateway read. That reader pins the Docker image and container start, reads the
worker namespace, then uses `gateway call --verified-read` for both namespace
and `workboard.cards.runs` on the same Gateway boot with configured
authentication and exactly `operator.read`. It rejects image, boot, namespace,
destination, card and authentication drift. The resulting reconciliation
reports `authenticated_transport_implemented: true` and the observed boot,
namespace, image and container start for that call; those observations are not
persisted as physical-owner authority. Caller-supplied readers remain offline
evidence and report `authenticated_transport_implemented: false`. Neither
route authorizes release, worker output, or redispatch; persisted JSON, a
terminal status and producer settlement never authenticate a physical cleanup
owner.

## Three-lane recovery validation

The provider-free suite in tests/test_workboard_parallel_recovery.py exercises
three independent tasks through project initialization, conflict reservations,
scheduler admission, three separate temporary Git workspaces, actual private
dispatch receipts, and the canonical journal transaction.

A simulated writer loses its third launch reply after observing the request.
All three intents survive. Out-of-order prepared/accepted readback can recover
that launch without another dispatch. Reopened directory descriptors preserve
byte-identical replay, including after mutable card claims change.

Three fresh recovery processes start together with stale planning confirmations.
Exactly one binding commits; competing owners fail closed and must read and
plan again. Fresh replanning retains the union of all three bindings.
Missing readback or a different card cannot overwrite other lanes.
Cleared execution fields on blocked, review and done cards, expired leases,
and terminal worker attempts still cannot authorize release or retry.
Even three admitted retry proposals remain blocked without verified stop.

These five integration cases use simulated Workboard responses. They validate
persisted recovery and contention; they do not complete the authenticated
Gateway transport, physical owner fencing, or the live three-worker trial.
The older pure claim-ledger simulation is a planning model, not evidence that
an expired real reservation may be released.

## Surface contract v1

`speculoos.workboard_surface` is a no-write adapter contract. Speculoos remains
the authority for project artifacts, task contracts, status, dependencies,
validation, reservations, review, integration, and advancement. Workboard card
state is only a replaceable operational mapping and later evidence surface.

For each project task, the adapter derives one stable `workboard-<digest>` key
from:

- the Workboard surface name;
- the Speculoos project id;
- the task id; and
- the verified task-contract payload SHA-256 digest.

The digest is derived from the contract payload, excluding its self-describing
identity. Every supplied contract digest must match that derived value. A
checksum identifies content; it does not grant write authority. Reusing one
observed card id for multiple tasks is rejected.

An observed Workboard card id is optional and replaceable. Replacing that id
does not change the stable key. `plan_workboard_surface` produces mapping and
reconciliation reports only; `status_workboard_surface` is also read-only.
Neither function calls Workboard, writes a card, dispatches a worker, or
changes source status. A status mismatch is reported as drift, with the
Speculoos status remaining authoritative.

The surface registry rejects Gateway/API tokens, private keys, raw worker logs,
session transcripts, host-private paths, and unsupported sensitive fields.
Committed mappings contain only safe ids, contract digests, statuses, stable
keys, and deterministic report digests.

## Card sync v1

`speculoos.workboard_sync` builds an idempotent card DAG from exact task
contracts. Each card key hashes the repository slug, project id, task id, and
contract digest. Dependency task ids become `parent_task_ids`; observed card
status is only evidence, while `source_status` and `status_authority:
speculoos` remain authoritative. A missing card produces a rebuildable
`create` operation, one matching card produces `noop` or `update`, and multiple
cards with a current task key produce a blocking `duplicate` operation.
Duplicate unmanaged keys reject the observed snapshot before any operations
are planned. Unique unmanaged cards are reported without deletion.

Planning rejects forged or stale contract digests, missing dependency tasks,
dependency cycles, and duplicate observed card ids. Operations follow a
deterministic dependency order so parent cards are created before children.

Applying a plan is a separate boundary requiring a policy authority that
allows each exact `workboard_card_sync` operation in the exact plan, plus an
explicit confirmation flag. The authority binds its policy digest, the plan
digest, and each create/update payload through `allowed_operation_digests`.
Plan integrity is checked again before any write. The injected
writer exposes only `create_card` and `update_card`; there is deliberately no
dispatch method. Duplicate mappings, missing authority, missing confirmation,
unsafe or duplicate returned ids, and status ambiguity fail closed. A no-op
result reports no mutation. A writer error after a possible write raises a
partial-failure result with the known created/updated ids and the exact
indeterminate current operation. Observed statuses in read-only surface reports
must be bounded safe IDs. The current implementation uses no live Workboard
client; a later adapter may supply one behind this gate.

The live transport adapter and Manège admission handoff belong to later bridge
slices. Worker success cannot complete a card before successful Speculoos
admission.

## Operational handoff still required

The next adapter belongs to OpenClaw and must use Workboard's existing claim,
heartbeat, release, review, and completion operations. It must use an existing
Manège directory workspace (`kind=dir`) and reject Workboard-managed worktree
creation for the same attempt. This section specifies the pending integration;
the surface and card-sync modules above do not implement it.

1. Speculoos reserves the exact task, lease, resources, and Manège worktree,
   then records launch and runtime evidence before a Workboard dispatch.
2. The adapter stores a durable dispatch receipt binding the project, task,
   contract, reservation, lease, attempt, launch head, workspace identity,
   runtime profile, and Workboard card/run/session identities. A restart reads
   both this receipt and the Workboard task ledger before any retry.
   `apply_workboard_dispatch` passes the receipt's `wb-<40 hex>` run id to the
   writer as `intentRunId`. An exact-card Workboard dispatch derives its
   prepared launch key from `sha256(cardId + NUL + intentRunId)`, prefixed with
   `workboard:intent:`. `inspect_workboard_launch` compares a private receipt
   with one `workboard.cards.runs` readback, rejecting a different card, launch
   key, or inconsistent run/session association. When Workboard supplies
   `metadata.automation.launch.claimOwnerId` and `claimGeneration`, readback
   preserves them as `launch_claim_owner_id` and `launch_claim_generation`.
   The generation is the preparing claim's immutable `claimedAt` timestamp,
   and both fields remain readable after the active claim is released. They
   are distinct from the current `claim_owner_id` and `claim_claimed_at`
   observations. The owner is bounded to 120 UTF-16 code units, matching the
   Gateway, and the generation must be a positive JavaScript-safe integer.
   A partial, malformed, or out-of-bounds snapshot is rejected; older records with neither field never infer it from a current claim.
   A missing launch remains indeterminate. A matching prepared or accepted
   launch identifies an association only; it never proves worker start, verified stop, safe retry,
   or Speculoos admission. The transport must reject an absent or mismatched
   launch key rather than silently falling back to an older dispatch method.
3. Workboard owns the claim token, live task/run/session linkage, heartbeat,
   cancellation, timeout, and verified stop. A missing Gateway is a no-dispatch
   result; it cannot create a running card or consume a new attempt.
4. Terminal worker success moves the claimed card to `review`. It cannot set
   `done`, even if a Workboard proof field says `passed`.
5. The adapter runs `manege admit-worker` in dry-run mode, then with explicit
   confirmation. Manège validates the canonical worker output and completed
   session evidence against the launch, actual worktree HEAD, actual Git diff,
   and allowed paths. The adapter reads back the admitted run evidence and
   exact dispatch identity before attaching a Workboard proof.
6. Only an admitted run may complete the Workboard card. Speculoos validation,
   independent review, integration, and task advancement remain separate later
   transitions. Admission failure leaves the card in review or blocked with a
   precise reason and never turns a worker claim into source authority.
