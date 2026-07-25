# Tasks — Autonomy and parallelization plan integration

## Planning slice

- [x] Audit current CLI, roadmap, Fresque, Feuilleton, PR #301 reducer, Moulinette, and Manège surfaces.
- [x] Revise the canonical Fresque with one-trigger autonomy and maximum safe parallelization priorities using Speculoos CLI.
- [x] Revise the canonical Feuilleton using Speculoos CLI and topologically order the integrated DAG.
- [x] Preserve completed/in-progress episode identity and evidence.
- [x] Add the parallelism-enabling foundation, runtime, recovery, observability, simulation, and supervisor episodes.
- [x] Add this Croquis and planning packet.
- [x] Synchronize the existing autonomous-project spec/plan/tasks and roadmap.
- [x] Synchronize local manifest/task/surface metadata.
- [x] Run Croquis critique/ready, Fresque critique/ready/split, Feuilleton critique/ready/status, artifact validation, compile, DAG integrity, and diff hygiene.
- [x] Rebase the planning worktree onto merged `dev` at `272f46f143337877aa89e219baf353baf8b9cf14`; stale PR #301 stacked commits and the Ruff cleanup were already present in the base and were skipped safely.
- [x] Validate the rebased planning slice with absolute-path Speculoos CLI checks, artifact validation, compileall, private-data scan, documentation sync, DAG integrity, and diff hygiene.
- [x] Classify remaining gate: the planning artifacts pass locally, but commit/publication, exact-head review, and merge remain separate authorization gates.
- [x] Complete the pre-publication validation checkpoint; the earlier local stop occurred before the later authorized publication of PR #306.
- [x] Publish this planning slice as PR #306 after separate authorization; exact-head review and merge remain separate gates.

## Planned feature graph

### Landed/current

- [x] `feuilleton-queue-contract`
- [x] `ritournelle-project-init`
- [x] `ritournelle-reducer` — PR #301 merged into `dev` at `5197785594dc179cd0c56238b36d787949af0240`

### Foundation

- [ ] `parallel-module-boundaries-v1`
- [ ] `parallel-task-contract-v2`
- [ ] `parallel-conflict-reservations-v1`
- [ ] `parallel-decomposition-planner-v1`
- [ ] `autonomy-policy-envelope-v1`

### Parallel runtime components

- [ ] `moulinette-auto-commit`
- [ ] `exact-head-review-reconcile`
- [ ] `reprise-execute`
- [ ] `integration-closeout-advance`
- [ ] `long-run-observability-v1`
- [ ] `ritournelle-prepare-lane`
- [ ] `runtime-receipt-execute`
- [ ] `feature-publication-bridge`
- [ ] `ready-frontier-scheduler-v1`

### Workboard bridge, control, integration, and recovery

- [ ] `workboard-surface-contract-v1`
- [ ] `workboard-card-sync-v1`
- [ ] `worker-pool-backpressure-v1`
- [ ] `integration-train-validation-v1`
- [ ] `external-reconciliation-recovery-v1`
- [ ] `parallel-recovery-simulation-v1`
- [ ] `workboard-dispatch-reconcile-v1`

### Composition

- [ ] `ritournelle-supervisor`
- [ ] Dogfood one-trigger operation with at least three independent lanes.
