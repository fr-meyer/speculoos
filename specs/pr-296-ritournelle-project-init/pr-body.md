## Summary

Implements `pr-296-ritournelle-project-init`, the second feature in the autonomous Speculoos project Feuilleton.

- rejects raw parent-segment source arguments and binds regular Fresque and Feuilleton stage-0 entries to no-follow descriptor reads and their exact committed Git blobs
- materializes deterministic byte-stable, self-contained task contracts with isolated run-location strategy in a namespace separate from conventional PR metadata
- binds every top-level non-identity contract field in one canonical digest, binds every dependency to both Feuilleton episode and task identity, rejects parent/dot/empty path components before normalized policy checks, and rejects a head branch reused across episodes
- preflights and initializes outputs through held no-follow parent descriptors, nonblocking no-follow leaf reads, strict mode-`0600` replay checks, staged no-overwrite creation, and post-read leaf identity/mode/size verification
- stores the mode-`0600` private journal under a Git-resolved private directory and revalidates exact source state before output commit, after initial complete-set verification, and terminally after re-verifying every cross-root destination and retained stage inode
- fails closed on stale, untracked, symlinked, or non-regular source input, ambiguous identity, dependency cycles, unsafe path policy, non-dev delivery, parent or leaf replacement, raced FIFOs, concurrent source/output drift, and write failure
- preserves a strict no-worker, no-branch, no-publication, and no-external-write initialization boundary

## Changed Files

- `.speculoos/croquis/pr-296-ritournelle-project-init.yaml`
- `.speculoos/feuilletons/speculoos-autonomous-project-loop.yaml`
- `.speculoos/manifest.yaml`
- `.speculoos/surfaces/github.yaml`
- `.speculoos/surfaces/vibe-kanban.yaml`
- `.speculoos/tasks/pr-295-feuilleton-queue-contract.yaml`
- `.speculoos/tasks/pr-296-ritournelle-project-init.yaml`
- `docs/artifact-schemas.md`
- `docs/carte-blanche-roadmap.md`
- `docs/command-map.md`
- `specs/pr-296-ritournelle-project-init/commit-message.txt`
- `specs/pr-296-ritournelle-project-init/plan.md`
- `specs/pr-296-ritournelle-project-init/pr-body.md`
- `specs/pr-296-ritournelle-project-init/spec.md`
- `specs/pr-296-ritournelle-project-init/tasks.md`
- `src/speculoos/artifacts.py`
- `src/speculoos/cli.py`
- `src/speculoos/ritournelle.py`
- `src/speculoos/task_metadata.py`
- `tests/test_artifacts.py`
- `tests/test_cli.py`
- `tests/test_ritournelle.py`
- `tests/test_task_metadata.py`

## Validation

- focused Ritournelle, artifact, task-metadata, and CLI tests: 135 passed
- full unittest discovery: 779 passed
- full `compileall`
- `ruff` was unavailable in the repository venv, so no Ruff result is claimed
- Feuilleton artifact validation, PR #296 Croquis readiness, real 11-contract apply/rollback checks, and source/destination FIFO/symlink, parent-symlink, plus post-read leaf-replacement isolation regressions
- Speculoos task validation and publish-check
- private-data scan, write-scope check, and `git diff --check`
- first exact-head Mergeguez review findings remediated: metadata collision, omitted dependency identity, and partial/TOCTOU output risk
- second exact-head Mergeguez review findings remediated: duplicate isolated-head acceptance and parent-directory symlink races
- third exact-head Mergeguez review finding remediated: insecure byte-identical private-journal replay
- fourth exact-head Mergeguez review findings remediated: trailing parent-segment paths and incomplete immutable contract identity
- fifth exact-head Mergeguez review findings remediated: normalized raw parent segments and non-atomic source reads that could follow a symlink or block on a FIFO
- sixth exact-head Mergeguez review findings remediated: dot/empty path-policy bypasses and destination replacement after the initial descriptor identity check
- seventh exact-head Mergeguez review finding remediated: pathname preflight could follow a raced symlink or block on a FIFO before the descriptor-safe transaction
- eighth exact-head Mergeguez review findings remediated: source HEAD/index/bytes could drift after their last checks while output commit still succeeded
- ninth exact-head Mergeguez review finding remediated: a destination leaf could be replaced during the final apply-state gate after the output set had already been verified
- tenth exact-head Mergeguez review findings remediated: the former ignored-worktree journal could become publishable after policy drift, while standalone task contracts omitted their run strategy; the journal is now outside the worktree in Git-private storage

## Release Flow

Feature PRs target `dev`; release/promotion PRs target `main`. This feature uses the configured exact-head Mergeguez review, eligible `dev` merge, branch cleanup, metadata closeout, Feuilleton advancement, and immediate next-episode continuation. No stable promotion is included.

## Documentation Impact

Updated `docs/artifact-schemas.md`, `docs/command-map.md`, and `docs/carte-blanche-roadmap.md` for Git-private Ritournelle journal storage, cross-root transaction semantics, and the no-worker initialization boundary.

## Publication Boundary

This feature changes Ritournelle initialization, tests, documentation, specs, and repo-local metadata only. It does not execute the Ritournelle autonomous loop, perform Vibe/Plancha writes, launch workers, create branches or worktrees from product code, push or merge from worker code, open PRs or request review from product code, execute Reprise, publish releases, deploy services, change credentials or model-route configuration, bypass approval or exact-head review, modify rulesets/branch protection/GitHub App permissions, or perform destructive cleanup.
