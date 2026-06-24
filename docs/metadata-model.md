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
normalizes local validation, GitHub checks, and optional review services such as
Pullfrog into a small source list:

```json
{
  "requirements": {
    "required_sources": ["local_validation", "github_checks"],
    "optional_sources": [],
    "reviewers": {
      "pullfrog": {
        "policy": "optional",
        "allow_skipped": false
      }
    }
  },
  "sources": {
    "local_validation": {"status": "passed"},
    "github_checks": {"status": "pending-live-read"},
    "pullfrog": {"status": "optional"}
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
readiness report. Use it before merge planning when a task needs to wait for a
reviewer result such as Pullfrog without producing a merge plan yet.

Reviewer evidence may be satisfied the same way. A live PR read can override
`pullfrog` for the current report when the broker returns sanitized Pullfrog
evidence under `reviewers.pullfrog`, or when Pullfrog-named check/status/review
surfaces are present in the PR-state payload. The override is in-memory only.

Target repositories that want to use `merge-plan --live-check` should commit
both `.speculoos/actors.json` and `.speculoos/review-evidence.json`. Dogfood on
a real non-Speculoos PR showed that missing files correctly block merge
planning, but the error is only useful if the target repo knows these files are
part of the contract.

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
