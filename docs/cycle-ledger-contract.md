# Bounded cycle ledger contract

`speculoos.cycle_ledger` owns accounting for one repair run. It uses caller-
supplied timestamps for deterministic replay and stores only sanitized event
fields and digests.

The policy hard-limits the run to two fix/review cycles, bounds attempts and
budget units, applies deterministic retry backoff, and protects active leases
from a different or expired lease. Expired leases can recover into retry wait;
terminal states cannot be mutated.

Third-cycle requests, budget exhaustion, non-retryable failures, missing
findings, and other blockers become explicit terminal evidence. The ledger does
not invoke workers, providers, brokers, GitHub, or external notifications.
