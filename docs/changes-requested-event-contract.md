# Changes-requested event contract

`speculoos.changes_requested` normalizes only sanitized event fields and
provides a deterministic admission reducer. It does not call GitHub, the
Mergeguez broker, a worker, or a notification service.

## Accepted triggers

The envelope accepts:

- `pull_request_review` whose review state is `changes_requested`;
- `check_run` whose check name identifies Mergeguez and whose conclusion is
  `failure`;
- `workflow_dispatch` with an explicit `reason` of `changes_requested` or
  `manual`.

Every accepted event must bind a canonical repository, positive PR number,
base/head branches, exact 40- or 64-character head SHA, and cycle number. A
supplied `current_head_sha`/`observed_head_sha` must match the event head or the
event is rejected as stale. Cycle numbers above two are rejected.

## Idempotency

`reduce_changes_requested_event(state, event)` uses the canonical
`repository + PR + head SHA + cycle + reason` correlation key. Replays are
explicit `noop` results with `duplicate_event` or `stale_cycle`; they do not
start another run. A second cycle may be admitted with a new exact head. The
reducer state is JSON-safe and the input state is never mutated.

No event envelope authorizes a commit, push, review request, merge, branch
delete, or scope expansion.
