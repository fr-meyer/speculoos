# Local Ritournelle workers

The local runner executes **trusted programs** selected by the operator. A Git
worktree isolates file changes, but all worktrees share Git objects, refs and
the same OS account. Use an isolated development repository and workers that
write files only, return an exit code, and never daemonize or change Git state.
The runner is unsuitable for untrusted commands or workers that need provider
credentials. Review both the executable and any scripts or tests it loads.

## Before launching

1. Start on a clean `dev` checkout with explicitly ready, committed Fresque and
   Feuilleton files. Initialize the project with `ritournelle project-init`.
   The generated task contracts may remain untracked at their exact paths.
2. Each planned episode needs an explicit v0.2 contract, a `new-worktree` branch
   named `speculoos/<task_id>`, and exclusive reservations covering every allowed
   path. Set up an existing workspace parent outside all registered worktrees.
   Individual lane directories and branches must be new. After authorization,
   the runner claims each lane or integration directory with exclusive creation
   and verifies its identity across Git worktree setup. An empty directory
   claimed by someone else blocks preparation.
3. Supply worker argv with an absolute executable. Validation entries in the
   reviewed task contract are parsed as argv with POSIX quoting. Shell syntax
   such as pipes and redirects has no special meaning. No provider environment,
   interactive stdin, or command output is forwarded. Workers receive `PATH`,
   `LC_ALL`, `PYTHONDONTWRITEBYTECODE` and `SPECULOOS_TASK_ID`.
4. To create local commits, opt in to `auto_commit`, declare `commit` in the
   policy, and configure a suitable repository-local Git identity. Approval
   binds the selected local programs. Review the intended identity and any
   required project-specific commit trailers before publication.

## Execution and recovery

The supervisor verifies dependencies, budgets, policy and the active lease
throughout an attempt. The lane rebuilds its contract from the original ready
sources. A later batch can start at an approved, validated descendant commit
while `dev` and the original source bindings stay unchanged.

A mode-0600 file named `lane-<digest>.json` in the project's Git-private
Ritournelle directory consumes the project/task/attempt once, before the worker
starts. It records the exact contract and source, candidate base, workspace
identity, lease, profiles, command digest, scope, claims and expiry. It omits
the command text, absolute workspace path and process output. Changing a lease,
profile or workspace cannot reuse the same attempt. An interrupted start
leaves the receipt spent. Preserve the receipt and workspace for reconciliation.

Worker success requires a zero exit status and no remaining members of the
worker process group. Timeout stops the owned process group. Neither a timeout
nor an empty process group proves the state of a different service, detached
session or Workboard worker. The local result never grants remote capacity or
permission to retry an uncertain dispatch.

The executor checks the candidate against the immutable base with a fresh
temporary index, including untracked, non-ignored files. Out-of-scope paths,
staged worker changes, symlinks, submodules and changes during validation
block the candidate. Without auto-commit, validated changes remain unstaged.
With auto-commit, Git builds the validated tree and advances only the feature
branch using a compare-and-swap against the expected base. Failure may leave
an unmerged worktree, index changes or unreachable Git objects. Inspect these
before any explicit cleanup. No local lane requests review, pushes a branch,
merges to `dev`, or advances a project.

## One local Reprise fix

The Python entry point `speculoos.reprise_execute.execute_reprise` reuses the
same lane runner. Its caller supplies an independent review reader, the
operator-approved fixer argv and actor, a fresh reservation, policy digest,
runtime profiles, time limits and a callback that checks current authorization.
The review owner must return a verified snapshot with `head_sha`, `reviewer`,
`epingles`, `prior_fixes` and `max_fixes`. The reader binds the findings to that
review and head. The adapter compares this snapshot and the local feature ref
again before preparation, launch, validation and commit. It rejects a fixer
that is also the reviewer.

Each selected finding needs one explicit decision.

| Decision | Requirement |
| --- | --- |
| `fix` | At least one affected path intersects the task scope and the candidate changes a file in that intersection. |
| `dispositioned` | Review evidence references accompany the finding. |
| `out_of_scope` | No affected path intersects the task scope. |

An attempt requires at least one in-scope fix. The worker can change only the
union of the selected fix intersections. It runs in a new branch with suffix
`-reprise-N`, starting from the exact reviewed head. The original feature uses
receipt slot 1, so the first fix consumes slot 2. Reusing an attempt, exceeding
the owner’s ceiling or changing the review blocks the operation.

Even after a successful validated local commit, each proposed fix remains
`fixed-pending-verify`. Review owners must verify the new head independently.
Publication, a fresh review request, merge and project advancement remain
separate decisions. The public `reprise apply` command remains a no-write guard.

## Run and inspect an initialized project

Keep the policy and local command files outside the checkout. Use the exact
repository slug, `dev` commit and `project_plan_sha256` from initialization.
The local executor accepts the following policy shape. Replace the placeholders
with the observed values and an expiry in Unix seconds.

```json
{
  "schema_version": "0.1",
  "repository": "owner/project",
  "base_branch": "dev",
  "base_head_sha": "<40 lowercase hex digits>",
  "project_plan_sha256": "<64 lowercase hex digits>",
  "allowed_actions": ["acquire_lease", "prepare_lane", "execute_worker", "validate", "commit"],
  "allowed_paths": ["src", "tests"],
  "max_parallel": 3,
  "budgets": {"max_tasks": 4, "max_attempts": 4, "max_minutes": 15},
  "expires_at": 0,
  "manual_stop_gates": [
    "stable_promotion", "release", "deployment", "credentials", "rulesets",
    "broad_deletion", "model_route", "app_permissions", "destructive_cleanup"
  ],
  "executor_profile": "local",
  "model_profile": "local"
}
```

The local file maps each planned task to one trusted argument array. Provide
each shared resource's capacity under `resource_limits`. Use canonical absolute
paths for the workspace root and executables. Keep scripts immutable throughout
the run. The approval binds argument values and contract bytes. It does not
freeze executable contents or provide an operating-system sandbox.

```json
{
  "workspace_root": "<absolute existing directory>",
  "workers": {
    "pr-101-first": ["<absolute executable>", "first"],
    "pr-102-second": ["<absolute executable>", "second"]
  },
  "full_validation": [["<absolute Python executable>", "-m", "unittest", "discover", "-s", "tests"]],
  "resource_limits": {},
  "auto_commit": true
}
```

From the initialized checkout, run the following plan.

```sh
speculoos ritournelle run --project project --repo-slug owner/project \
  --policy "$POLICY" --local-run "$RUN" --max-attempts 4 --json
```

Inspect the plan, task validation commands, worker arguments, budgets and
checkout. Repeat the same command with `--apply --confirm "$DIGEST"`, using the
returned `confirmation`. The digest covers the complete bounded run, including
subsequent batches. Each batch shares a base and is reserved before launch.
The supervisor validates a detached worktree with every lane commit in task ID
order. A dependent batch sees only that validated candidate. The final
`review_required` state preserves worktrees and leaves the authoritative project
and `dev` unchanged. With auto-commit omitted or false, execution stops after
one validated batch for manual inspection.

```sh
speculoos ritournelle run --project project --control status --json
speculoos ritournelle run --project project --control watch --max-wall-time-seconds 30 --json
speculoos ritournelle run --project project --control pause --json
```

Watch waits for one change or the timeout. Repeat a control with its own
`--apply --confirm "$DIGEST"` to change state. Pause takes effect between
batches. Use `prioritize --priority-task ID` for a pending task or `resume` after
a pause, then confirm the refreshed execution plan. Cancel and `kill_switch`
stop new admissions and interrupt owned foreground groups at the next poll.
Unknown outcomes retain their holds. The deadline and lease remain finite,
and replay never uses elapsed time alone as permission to start another worker.

When a worker attempt fails, inspect `lane_failures` in the JSON report. Each
affected task has a stage and a reason code. For example, `prepare_lane` and
`workspace_conflict` mean another owner claimed the path before Git setup.
An `uncertain` batch retains those codes for subsequent status reads. The
report omits exception messages, command output and workspace paths. Use
`started_task_ids` to see which launches this invocation observed. An empty
list on restart does not establish that earlier workers stopped.
