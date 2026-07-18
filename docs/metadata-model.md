# Metadata Model

Speculoos uses committed repo-local metadata for durable workflow state and
private local config for credentials and host-specific routing.

## Committed Metadata

Committed metadata belongs under `.speculoos/`:

- `.speculoos/goal.md`
- `.speculoos/manifest.yaml`
- `.speculoos/tasks/<task-id>.yaml`
- `.speculoos/actors.json`
- `.speculoos/review-evidence.json`
- `.speculoos/surfaces/github.yaml`
- `.speculoos/surfaces/vibe-kanban.yaml`
- `.speculoos/releases/<tag>.yaml`
- `.speculoos/lane-contracts/*.md`

Committed metadata may include:

- repository slug and branch model;
- task IDs, titles, scope, acceptance criteria, and status;
- public issue, PR, Project, release, and Vibe IDs;
- expected public actor login for audit evidence;
- validation commands and non-secret results;
- normalized review evidence source names, statuses, summaries, and public
  references;
- release evidence.
- sanitized merge evidence, such as PR number, expected head SHA, merge commit
  SHA, and GitHub `merged_by.login`.

Committed metadata must not include:

- tokens, private keys, refresh tokens, device codes, or SecretRefs;
- auth profile names that reveal credential routing;
- host-only file paths;
- private runtime logs;
- local Vibe SQLite paths;
- raw executor logs unless explicitly sanitized by a task.
- raw merge API request or response dumps that could contain credentials.

## Private Local Config

Private local config resolves generic actor names and adapters:

```yaml
actors:
  user_api:
    provider: github
    login: <github-login>
    auth: github_app_user_access_token
```

For a concrete workspace, `user_api` maps privately to the approving GitHub
account. The mapping itself stays outside the reusable repo unless only a public
expected actor login is needed for audit evidence.

## Actor Profiles

Committed actor profiles live in `.speculoos/actors.json`. This file is
non-secret and records generic profile names, supported roles, default role
selection, attribution expectations, and where credentials would live.

The default merge role is:

```json
{
  "merge_actor": "user_api"
}
```

`user_api` may be selected by the CLI before the private credential lane exists.
That selection is policy evidence only. Live execution still requires private
host config, exact PR/head SHA checks, and explicit approval.

## Review Evidence

Committed review evidence lives in `.speculoos/review-evidence.json`. The file
normalizes local validation, GitHub checks, and reviewer sources into a small
source list:

```json
{
  "requirements": {
    "required_sources": ["local_validation", "github_checks"],
    "optional_sources": ["self_managed"],
    "reviewers": {
      "self_managed": {
        "policy": "optional"
      },
      "pullfrog": {
        "policy": "disabled",
        "allow_skipped": false
      }
    },
    "reviewer_groups": {
      "required_pr_review": {
        "policy": "required",
        "any_of": ["self_managed"],
        "summary": "Self-managed reviewer evidence must pass for the exact PR head."
      }
    }
  },
  "sources": {
    "local_validation": {"status": "passed"},
    "github_checks": {"status": "pending-live-read"},
    "self_managed": {"status": "pending"},
    "pullfrog": {"status": "disabled"}
  }
}
```

Required sources must use a passing status such as `passed`, `success`, or
`approved` before merge planning can report review evidence as ready. Optional
sources are surfaced as evidence or warnings, but do not block by themselves.

Reviewer policies are explicit:

- `required`: the reviewer evidence source becomes required.
- `optional`: the reviewer evidence source is useful, but non-blocking.
- `disabled`: the reviewer evidence source is ignored, even when missing.

Required reviewer evidence does not treat `skipped` as ready unless the task
explicitly sets `allow_skipped: true`. Missing, pending, skipped, unavailable,
or failed required reviewer evidence must block merge planning.

`github_checks` may remain committed as `pending-live-read`. During
`merge-plan --live-check`, a successful broker PR-state read can satisfy that
source in memory for the current dry-run report without writing live API results
back to the repository.

`review-evidence --live-check` uses the same live PR-state reader for a narrower
readiness report. Use it before merge planning when a task needs to wait for
GitHub checks or live reviewer surfaces without producing a merge plan yet.

Historical Pullfrog evidence may still be parsed for old task records or target
repositories that have not yet removed that workflow. New Speculoos PRs should
not require Pullfrog or CodeRabbit. The app-bot replacement uses a first-class
reviewer source named `mergeguez_review`, defined by
`docs/mergeguez-pr-command-protocol.md`, instead of depending on hosted
third-party reviewers.

`mergeguez_review` evidence must be exact-head evidence. The minimum normalized
fields are reviewer kind, status, reviewed head SHA, summary, blocking finding
count, command comment URL, and review or check URL when available. Merge
planning must reject stale, pending, failed, skipped, unauthorized, or
changes-requested `mergeguez_review` evidence unless a later task explicitly
defines a narrower exception.

During `review-evidence --live-check` or `merge-plan --live-check`, broker
PR-state may override the committed `mergeguez_review` source from any of these
sanitized live surfaces:

- `reviewers.mergeguez_review` or `reviewers.mergeguez` summary objects;
- Pull request reviews by `mergeguez[bot]` or reviews containing a Mergeguez
  marker;
- check runs or commit statuses whose name, app, context, or target URL refers
  to Mergeguez.

Broker reviewer summaries and PR reviews must carry a reviewed head SHA before
an approved result is treated as ready. Check runs and commit statuses are read
from the current PR head check payload, so their head identity comes from the
live PR-state read.

Target repositories that want to use `merge-plan --live-check` should commit
both `.speculoos/actors.json` and `.speculoos/review-evidence.json`. Dogfood on
a real non-Speculoos PR showed that missing files correctly block merge
planning, but the error is only useful if the target repo knows these files are
part of the contract.

Reviewer groups can distinguish a normal primary reviewer from an emergency
fallback. Prefer this shape for new Speculoos PRs:

```json
{
  "required_pr_review": {
    "policy": "required",
    "primary": ["mergeguez_review"],
    "fallback_any_of": ["self_managed"]
  }
}
```

If `mergeguez_review` is unavailable and `self_managed` is the only ready
source, `review-evidence` should still report that fallback state for
diagnosis. `merge-plan --live-check` and `merge-execute` must fail closed until
the primary `mergeguez_review` source is clean for the exact head.

GitHub checks evidence should normalize modern check runs, not only legacy
commit statuses. A PR can have successful GitHub Actions check runs while the
combined status API still reports no successful status contexts. In that case,
the broker and Speculoos should treat required successful check runs as the
primary readiness signal.

## Run Artifacts

Private run artifacts should live outside the repo, for example under
OpenClaw-managed `tmp/speculoos/runs/<repo>/<run-id>/`.

If a future task needs committed evidence, add a narrow sanitized artifact
format first.

## Local Plancha / Vibe Surface

The local Vibe Kanban surface is a private Plancha/cockpit surface, not a
committed source of truth. Committed `.speculoos` metadata may record that the
project uses a local self-hosted Vibe surface and may record public or
non-secret surface IDs when a task deliberately creates them.

Committed metadata must not copy local Vibe SQLite paths, host ports, container
addresses, signing keys, browser/session data, task descriptions from the local
database, or raw executor logs. `speculoos plancha-status` may print those local
runtime facts for the current private operator, but they should remain command
output or private run evidence unless a later task defines a sanitized artifact
format.

The current stable read mapping is:

- Plancha project: Vibe `projects`.
- Repository: Vibe `repos` joined through `project_repos`.
- Task/status: Vibe `tasks.status`.
- Worktree: Vibe `workspaces`.
- Session: Vibe `sessions`.
- Executor run: Vibe `execution_processes`.
- Evidence: Vibe execution logs/repo states plus pull request and merge rows.

`speculoos plancha-status` also emits a structured `readback` object. It
combines the current `.speculoos` task/manifest, GitHub surface metadata,
committed Vibe surface metadata, and the matching local Vibe task row when the
row is discoverable. Matching prefers a committed Vibe task id, then a
`Speculoos task: <id>` marker in the local Vibe task description, then exact
task title. `readback.drift` warns when task title, branch, PR, or Vibe task id
does not line up, when GitHub current-task identity or Project status disagrees
with the task file, when Vibe metadata points at a different Speculoos task, or
when a canonical task has no matching local row. Terminal task or Project state
that is still advertised as the active current task is reported as actionable
drift instead of being silently accepted.
Merged release-closeout metadata may also appear as `readback.last_closeout_task`
so final release bookkeeping stays visible without becoming the active task.

`speculoos plancha-task` turns that read mapping into a dry-run local task plan.
It chooses whether a future explicit write adapter would reuse or create the
local Vibe project/repo mapping, create or update a Vibe task, optionally create
a workspace for the planned branch, and then record returned non-secret IDs in
`.speculoos/surfaces/vibe-kanban.yaml`. The command does not perform those
writes itself.

`speculoos plancha-apply` is the explicit local write adapter for the same
mapping. It defaults to planning mode and writes only when `--apply` is present.
The first apply surface is deliberately small: Vibe project, repo,
`project_repos`, and task rows. It does not create workspaces, sessions,
execution processes, GitHub objects, branches, or committed metadata. The
operator can use the returned local Vibe IDs as private run evidence; committing
those IDs should remain a task-specific decision, not an automatic side effect.

`speculoos surface-sync --close-merged-task` is the repo-local closeout write
adapter. It defaults to dry-run and writes only with `--apply`. Its write scope
is limited to clearing the active task pointers in `.speculoos/manifest.yaml`,
`.speculoos/surfaces/github.yaml`, and `.speculoos/surfaces/vibe-kanban.yaml`,
then recording merged/Done evidence in the task file after explicit merge
commit, Project `Done`, and closed issue evidence is supplied.

Task delivery intent is structured and defaults to the selected branch policy:

```yaml
delivery_policy:
  mode: inherit_branch_policy
```

Under inherited enabled feature-to-dev auto-merge, exact-head review is a gate,
not the completion boundary. The effective boundary includes integration merge
and configured branch cleanup. A deliberate review-only task must say so:

```yaml
delivery_policy:
  mode: stop_after_review
  reason: deliberate human comparison checkpoint
```

Only these modes are accepted. `stop_after_review` requires a non-empty string
reason. Unknown keys, null/scalar mappings, malformed branch auto-merge config,
and ambiguous inherited prose such as “stop before merge” fail closed. Stable
promotion remains governed by its separate branch policy and approval gate.

Task files can also carry an original-PR closeout contract:

```yaml
post_merge_expected:
  pull_request: 123
  base_branch: dev
  head_branch: speculoos/pr-123-example
  head_sha: merge-plan-exact-head
  merge_actor: user_api
  delete_branch_after_merge: true
```

`merge-plan` verifies this block before merge when task metadata is present. The
block binds the PR number, base, head branch, merge actor profile, and
delete-branch policy to the original PR. The `head_sha` field may contain a
literal 40-character SHA or the `merge-plan-exact-head` sentinel. The sentinel
is the normal committed form because a commit cannot record its own final SHA;
the actual exact head remains mandatory in the merge-plan input and live broker
readback.

After `merge-execute` succeeds, Speculoos performs post-merge broker readback and
verifies the closed merged PR, merge commit, `merged_by` actor, exact head SHA,
and branch-deletion result. This readback is authoritative command evidence and
does not have to be committed. When the task has a valid `post_merge_expected`
contract, `merge-execute` now requests the local `.speculoos`-only metadata
commit by default to avoid follow-up closeout PRs. `--post-merge-metadata-commit`
can still request that behavior explicitly, and `--no-post-merge-metadata-commit`
is the deliberate opt-out. Before a live merge with inline metadata enabled,
`merge-execute` requires a clean checkout that can fetch, switch to, and
fast-forward the expected base branch. If direct fetch fails in a private clone,
it may use the approved broker `sync-branch` path, then accept only a local base
ref that matches the broker-read live base SHA. Otherwise it blocks before
merging. After post-merge readback, the same checkout path must prove the local
base branch is exactly at the verified merge commit before the metadata commit
is created.

Metadata closeout PRs need a distinct self-finalizing terminal state. A
closeout PR necessarily creates its own task file while the PR is still open;
after that PR merges, creating another closeout PR for that task would create an
infinite closeout chain. The planned model is to let closeout task files record
an explicit `self_finalizing_closeout` or `metadata_closeout` state, expose the
newest one in Plancha readback as `last_metadata_closeout`, and make release or
promotion gates block when merged/branch-cleaned closeout PRs still look like
ordinary `implementation` work.

Vibe/Plancha task rows are treated as a convenience mirror and cockpit launch
surface. They are not the canonical task state. The canonical state remains the
committed `.speculoos` task/manifest/surface metadata plus brokered GitHub issue,
Project, PR, review, and merge evidence. If the local Vibe database or service
is stale, missing, or unmapped, Speculoos should report that as local surface
drift instead of rewriting committed task truth from Vibe.

The local HTTP surface is treated as a browser app unless a stable documented
JSON API is explicitly introduced. Cloud/org Vibe APIs and OAuth are out of
scope for the local self-hosted strategy unless a later approval changes that
boundary.
