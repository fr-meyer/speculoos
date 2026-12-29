# Speculoos

Speculoos is a spec-driven agent workflow CLI for PR-gated software work.

The project is bootstrapped from the current OpenClaw `scripts/speculoos-loop`
helper. The first milestone is to extract the stable, repo-neutral workflow
checks into a reusable Python CLI while preserving explicit approval gates,
review evidence, and clear actor attribution.

Initial scope:

- repo-local `.speculoos` metadata;
- readiness and validation checks;
- dry-run workflow planners;
- review and merge evidence recording;
- actor profiles for commit, PR, merge, release, and review actions.

The current dry-run/read-only helper parity is summarized in
`docs/loop-command-parity.md`.

## Run a project locally

On the development branch, [Ritournelle](docs/local-lane-execution.md) can now
reserve a conflict-free batch, start trusted local processes in separate Git
worktrees and test a detached integration candidate. The default is a dry run.
An exact confirmation enables local execution. A successful batch can feed
dependent work without moving `dev`. The final candidate still needs review.

Use [Workboard recovery](docs/workboard-bridge.md) to check verified transport
or correlate a private saved intent. The recovery command never sends another
dispatch or releases capacity.

## Testing pull requests

The [public test workflow](.github/workflows/speculoos-tests.yml) checks the PR
head and GitHub’s temporary merge with `dev` in separate Linux jobs. It verifies
both parents before testing, compiles the code, runs Ruff and requires the full
test suite to pass without skips. The tests run offline in disposable containers.

The [independent CI policy](.ci/README.md) separately tracks which suites and
runtime qualifications are required for automated delivery. A passing public
test run does not register a cloud runtime or grant automatic merge authority.

## Reviewer transition and separate publication authority

Pullfrog is the sole intended AI reviewer. The committed manifest now disables
Mergeguez review and self-managed fallback. The publication/merge broker is not
review authority; publication or merge capability does not authorize an AI review.

The [Pullfrog adapter](docs/pullfrog-review.md) binds the task, repository,
PR, base and head to a broker request. Readback requires an independently
pinned workflow receipt and corroborating live GitHub checks and review. It
grants no merge authority. The host must separately allowlist the repository
and qualify the default-branch workflow. This checkout contains no hosted
qualification or review receipt.

The older Mergeguez request and role schema remain for legacy compatibility.
The manifest blocks their use for review here. The combined legacy
`publish-review` checks reviewer policy before pushing a branch or creating a
PR. Historical protocol and actor aliases confer no publication authority.

## Install

The current release is distributed as a GitHub Release and can be installed from
the repository tag with `pipx`:

```bash
pipx install "git+https://github.com/fr-meyer/speculoos.git@v0.7.0"
speculoos --version
```

Speculoos is not published to PyPI yet. See `docs/install.md` for the current
distribution decision and the package-index deferral policy.

## Development

```bash
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m unittest discover -s tests
./.venv/bin/speculoos --version
./.venv/bin/speculoos --help
./.venv/bin/speculoos preflight --task pr-286-example --json
./.venv/bin/speculoos validate --task pr-286-example --json
./.venv/bin/speculoos actors select --role merge_actor --json
./.venv/bin/speculoos auth status --actor user_api --json
./.venv/bin/speculoos auth status --actor user_api --broker-status-check --json
./.venv/bin/speculoos fresque draft --task pr-168-example --objective "Preserve a broad objective" --context docs/carte-blanche-roadmap.md --acceptance "Ready state is explicit" --allowed-path docs/ --validation "python -m unittest discover -s tests" --json
./.venv/bin/speculoos fresque critique --task pr-168-example --json
./.venv/bin/speculoos fresque revise --task pr-168-example --answer "scope=Keep the first slice no-write." --decision "Commit artifacts only in a later explicit slice." --json
./.venv/bin/speculoos fresque ready --task pr-168-example --json
./.venv/bin/speculoos fresque split --task pr-168-example --max-tasks 4 --json
./.venv/bin/speculoos fresque status --task pr-168-example --json
./.venv/bin/speculoos artifact validate --kind fresque --file .speculoos/fresques/example.yaml --json
./.venv/bin/speculoos feuilleton draft --task pr-192-example --objective "Split a larger implementation into verified episodes" --episode "id=validators;objective=Add validators;acceptance=valid artifact passes;path=src/speculoos/artifacts.py;validation=python -m unittest tests.test_artifacts -q" --json
./.venv/bin/speculoos feuilleton critique --task pr-192-example --json
./.venv/bin/speculoos feuilleton revise --task pr-192-example --episode "id=ready-loop;depends=validators;objective=Add readiness commands;acceptance=ready reports ready state;path=src/speculoos/feuilleton.py;validation=python -m unittest tests.test_feuilleton -q" --json
./.venv/bin/speculoos feuilleton ready --task pr-192-example --json
./.venv/bin/speculoos feuilleton advance --task pr-192-example --json
./.venv/bin/speculoos feuilleton status --task pr-192-example --json
./.venv/bin/speculoos artifact validate --kind feuilleton --file .speculoos/feuilletons/example.yaml --json
./.venv/bin/speculoos self-review-evidence --repo . --artifact tmp/speculoos/reviews/pr-072/self-managed-review.json --expected-head-sha <sha> --json
# Current manifest blocks the retired request-review adapter before any broker call.
# See docs/pullfrog-review.md for exact-head request and receipt examples.
# publish-review is a legacy workflow surface; do not request its retired review lane.
# A supported publication path still requires explicit publication authority.
./.venv/bin/speculoos merge-plan --repo . --task pr-222-example --pr 222 --expected-base dev --expected-head-branch speculoos/pr-222-example --expected-head-sha <sha> --self-review-artifact tmp/speculoos/reviews/pr-222/self-managed-review.json --live-check --json
./.venv/bin/speculoos merge-execute --repo . --task pr-222-example --pr 222 --expected-base dev --expected-head-branch speculoos/pr-222-example --expected-head-sha <sha> --approval "approve user_api merge PR #222 base dev head speculoos/pr-222-example sha <sha> as fr-meyer" --post-merge-metadata-commit --json
./.venv/bin/speculoos surface-sync --repo /path/to/repo --sync-github-project --github-project-status "In Progress" --json
./.venv/bin/speculoos surface-sync --repo . --close-merged-task --pr 120 --merge-commit <merge-sha> --project-item <project-item-id> --github-project-status Done --github-issue-state closed --apply --json
./.venv/bin/speculoos simplicity-check --repo . --base dev --ponytail-review-file .speculoos/ponytail-review.md --json
./.venv/bin/speculoos plancha-status --repo . --json
./.venv/bin/speculoos plancha-status --repo /path/to/repo --repo-slug owner/repo --json
./.venv/bin/speculoos plancha-apply --repo . --task pr-110-example --title "Example local Plancha task" --branch speculoos/pr-110-example --status inprogress --json
./.venv/bin/speculoos release-evidence --repo . --release-tag v0.7.0 --expected-target <main-merge-sha> --output tmp/speculoos/releases/v0.7.0.json --json
./.venv/bin/speculoos cockpit-plan --task pr-064-example --title "Example cockpit plan" --executor codex --allowed-path src/ --evidence-dir tmp/speculoos/runs/pr-064-example --validation "python3 -m unittest discover -s tests -q" --timeout-seconds 1800 --merge-approval strict-user-api --json
./.venv/bin/speculoos cockpit-run --task pr-065-example --executor local-command --command "python3 -m unittest discover -s tests -q" --allowed-path src/ --evidence-dir tmp/speculoos/runs/pr-065-example --run-id validation-one --timeout-seconds 1800 --json
./.venv/bin/speculoos cockpit-run --task pr-065-example --executor local-command --command "python3 -m unittest discover -s tests -q" --allowed-path src/ --evidence-dir tmp/speculoos/runs/pr-065-example --run-id validation-two --resume-from-run validation-one --timeout-seconds 1800 --json
./.venv/bin/speculoos compagnonnage verify-run --task pr-065-example --mode validation --run-evidence <private-run-evidence.json> --expected-sha256 <sha256> --json
./.venv/bin/speculoos fil-ariane record-run --task pr-065-example --run-evidence <private-run-evidence.json> --private-ref openclaw-private://runs/speculoos/pr-065-example/validation-two --expected-sha256 <sha256> --json
./.venv/bin/speculoos reprise verify --file .speculoos/epingles/pr-065-example.yaml --select-finding missing-guard --target-branch speculoos/pr-065-example --target-head-sha <sha> --validation "python3 -m unittest discover -s tests -q" --evidence-ref openclaw-private://runs/speculoos/pr-065-example/validation-two --outcome resolved --run-evidence <private-run-evidence.json> --expected-sha256 <sha256> --private-ref openclaw-private://runs/speculoos/pr-065-example/validation-two --json
./.venv/bin/speculoos closeout-evidence --task pr-065-example --pr 65 --merge-commit <merge-sha> --merge-evidence tmp/speculoos/merges/pr-065-example/merge.json --run-evidence tmp/speculoos/runs/pr-065-example/run.json --changed-path src/example.py --validation "./.venv/bin/python -m unittest discover -s tests -q: passed" --project-item <project-item-id> --project-status Done --local-branch-deleted --remote-branch-deleted --json
./.venv/bin/speculoos closeout-evidence --task pr-070-metadata-closeout --pr 70 --merge-commit <merge-sha> --merge-evidence tmp/speculoos/merges/pr-070/merge.json --metadata-only --changed-path .speculoos/manifest.yaml --validation "./.venv/bin/python -m unittest discover -s tests -q: passed" --project-item <project-item-id> --project-status Done --local-branch-deleted --remote-branch-deleted --json
```

## Task YAML Hydration

`preflight` / `ready`, `start`, and `validate` can reuse a matching
`.speculoos/tasks/<task-id>.yaml` file. Explicit CLI values always win. When a
preflight value is omitted, Speculoos can hydrate `title`, `summary` (or legacy
`objective`), `acceptance` / `acceptance_criteria`, allowed write paths,
validation commands, executor, branch plan, private-data scan expectation, and
publish authority from task metadata. `validate --task <id>` uses the task's
`validation` commands only when no explicit `--validation` is supplied.

Task ids are path-safe, the file must be a regular non-symlink YAML mapping with
a recorded `id` matching the requested task, and malformed metadata blocks
rather than silently falling back. Current task
fields and the legacy ChatIndex `write_scope.allowed`, `acceptance_criteria`,
`validation_commands`, and `executor_lanes` shapes are accepted so repositories
can migrate without re-entering the full command envelope.

In OpenClaw, ProjectV2 and other privileged GitHub operations should go through
the host-side Mergeguez broker. Keep container `gh` unauthenticated unless a
separate, time-limited exception is explicitly approved.

The first package milestone is a pre-release skeleton. The first stable release
waits until the CLI has useful `status`, `preflight`, and `validate` commands.

Non-goals for the first version:

- unattended merges or releases;
- hidden credentials in repository files;
- auth/device-flow setup without fresh approval;
- required dependence on any one project manager or IDE;
- broad non-dry-run write automation.

## Cockpit / Executor Boundary

`cockpit-plan` is the dry-run boundary for the cockpit/executor lane. It does
not run a worker. It checks that a future bounded executor run has a task,
executor choice, allowed path list, private evidence directory, validation
commands, timeout, and strict `user_api` merge approval policy. Worker output is
planned as evidence only; workers cannot publish or merge.

`cockpit-run` is the first bounded executor adapter. The initial adapter is
`local-command`: it runs one explicit command without shell expansion, enforces a
timeout, captures stdout/stderr plus structured run evidence, and checks changed
files against the allowed path list. A successful worker run is still evidence,
not acceptance; validation, review, PR publication, and merge remain separate
gates.

Each started attempt now has a safe unique run id. Speculoos writes immutable
evidence under `runs/<run-id>/` and keeps `run.json`, `stdout.txt`, and
`stderr.txt` at the evidence root as a backward-compatible view of the latest
attempt. `latest.json` points to the immutable record without embedding worker
output. An explicit `--resume-from-run` starts a fresh rerun only when the source
record is failed or interrupted and its task, executor, argv, allowed paths, and
timeout match exactly. The new record carries an incremented attempt and lineage;
it does not claim to restore process memory or a suspended worker.

`fil-ariane record-run` turns one private `cockpit-run` `0.2` record into a
bounded committed trail entry. The command is read-only by default and returns
the proposed entry. `--confirm-record` writes only a YAML artifact under
`.speculoos/fil-ariane/` and requires `--expected-sha256` to protect the private
input from drift. The committed entry retains the opaque
`openclaw-private://` reference, evidence digest, run id, attempt, executor,
terminal status, resumability, and optional retry lineage. It omits argv,
allowed and changed paths, stdout, stderr, host paths, prompts, transcripts,
provider payloads, and credentials.

`compagnonnage verify-run` applies the same strict `cockpit-run` `0.2`
validator before resolving the evidence executor to a committed Compagnon. An
omitted `--compagnon` must resolve to exactly one adapter match; an explicit
profile must match the recorded executor. The selected profile must support the
requested mode and require structured evidence. A matching expected SHA-256 is
mandatory. The command runs no executor, writes nothing, and returns only the
bounded run identity, terminal status, retry lineage, digest, profile, mode,
and evidence policy. It omits the private input path, argv, changed files,
stdout/stderr references, timestamps, and host details.

`closeout-evidence` is the local post-merge aggregation step. It reads existing
merge evidence and bounded executor run evidence, records changed paths,
validations, reviewer state, Project status, and branch cleanup facts, and can
write a local JSON closeout artifact. It performs no remote reads, no Project
writes, and no merge/publish action.

For metadata-only closeout PRs that intentionally have no executor run artifact,
pass `--metadata-only`. Without that explicit flag, missing `--run-evidence`
remains a blocker.

## Local Plancha Readback

`plancha-status` is the read-only local Vibe/Plancha view. In addition to table
counts and repo mapping, it now leads with an `operator` section for active
task, stale surface state, drift, and the safe next action. It also emits a
`readback` section that lines up the current `.speculoos` task, GitHub PR/Project
metadata, committed Vibe metadata, and the matching local Vibe task row when one
exists. Drift warnings call out mismatched task title, branch, PR, Vibe task id,
or a local Vibe task that exists only as private run evidence.

Merged release-closeout tasks are reported as `readback.last_closeout_task`
rather than active `current_task`, so a finished release closeout does not look
like the next task still in progress.

`surface-sync --close-merged-task` is the explicit repo-local closeout apply path
for a merged task. In dry-run mode it reports the manifest, GitHub surface, Vibe
surface, and task-file edits it would make. With `--apply`, it clears active task
metadata only when the caller supplies merged PR evidence, a `Done` Project item,
and `--github-issue-state closed` for a recorded issue.

`merge-plan` also understands an original-PR closeout contract in the task file:

```yaml
post_merge_expected:
  pull_request: 222
  base_branch: dev
  head_branch: speculoos/pr-222-example
  head_sha: merge-plan-exact-head
  merge_actor: user_api
  delete_branch_after_merge: true
```

Use `head_sha: merge-plan-exact-head` for committed task metadata: the exact
40-character SHA is supplied to `merge-plan --expected-head-sha` and verified
against broker live PR state immediately before merge. After a real
`merge-execute`, Speculoos re-reads broker PR state and records sanitized
post-merge readback in the command evidence. If `--post-merge-metadata-commit`
is passed or auto-enabled by the task contract, it may create a local commit
touching only `.speculoos/`, and only when the local base branch is exactly at
the verified merge commit. Private clones that cannot directly fetch `origin`
may use the approved broker `sync-branch` fallback, but stale local refs still
block unless they match the broker-verified base SHA or merge commit.

## Release Evidence

`release-evidence` captures post-publish release facts without writing to
GitHub. Its default local path requires an annotated tag and emits both
`<tag>^{tag}` as `tag_object_sha` and `<tag>^{}` as `tag_target_sha`, optionally
checking the target against `--expected-target` and writing a JSON evidence
artifact.

For private repository releases, closeout must first refresh the stable branch
and tags through the approved broker path:

```bash
mergeguez sync-branch speculoos main --json
./.venv/bin/speculoos release-evidence --repo . --release-tag v0.7.0 --expected-target <main-merge-sha> --json
```

When a private clone cannot refresh the tag, enable broker readback explicitly:

```bash
./.venv/bin/speculoos release-evidence --repo . --repo-slug fr-meyer/speculoos \
  --release-tag v0.7.0 --expected-target <main-merge-sha> \
  --broker-command mergeguez --broker-repo speculoos --json
```

This example expects `mergeguez` on a trusted `PATH`. If your installation
uses a wrapper outside `PATH`, pass its full path with `--broker-command`.
Release evidence still requires an explicit command to enable broker reads.

The broker command is always invoked through its release `--dry-run` path.
Broker evidence passes only when the tag and GitHub Release already exist and
the live tag target plus stable branch match the exact expected SHA. A verified
broker result may replace missing or stale local tag state, but it does not
pretend that a local annotated tag object was read: `tag_object_sha` remains
null unless local git supplied a matching tag object, and the report names its
evidence source.

## Self-Managed Reviewer Evidence

This compatibility command is for other policies. Speculoos itself requires
Pullfrog and refuses self-managed review as an alternative.

`self-review-evidence` validates an ignored local reviewer artifact and returns
the normalized `self_managed` evidence source that `review-evidence` and
`merge-plan` can consume with `--self-review-artifact`. This keeps BYOK model
calls, prompts, raw output, and cost details out of committed metadata while
still requiring exact-head evidence before merge planning reports the reviewer
gate as ready. Reports include a generated `human_summary` plus normalized
schema, cost, latency, and token fields so missing provider accounting is
visible instead of silently dropped.

The artifact should be JSON with at least:

```json
{
  "schema_version": "0.2",
  "status": "approved",
  "provider": "litellm",
  "model": "openkb-qwen",
  "route": "litellm/openkb-qwen",
  "reviewed_head_sha": "<40-character PR head SHA>",
  "summary": "Self-managed reviewer found no blocking issues.",
  "findings": [],
  "usage": {
    "input_tokens": 1000,
    "output_tokens": 200,
    "total_tokens": 1200,
    "cost_usd": 0.01
  },
  "latency_ms": 1200
}
```

Blocking findings use `severity` values `critical`, `high`, or `medium` unless
the finding is explicitly marked `"false_positive": true`. A self-managed
approval with unresolved blocking findings is treated as failed. If
`reviewed_head_sha` does not match `--expected-head-sha`, the source is stale.
Older `0.1` artifacts remain accepted. Token and cost aliases such as
`prompt_tokens`, `completion_tokens`, `total_tokens`, `cost.usd`, `duration_ms`,
`usage.*`, `tokens.*`, and `token_usage.*` are normalized when present.

## Artifact Schema Validation

`artifact validate` checks committed YAML planning artifacts without writing,
calling models, touching GitHub or Plancha, creating worktrees, or running
executors. The first `0.1` schemas cover Fresque, Croquis, Embranchements,
Feuilleton, Loupe, Épingles, Fil d'Ariane, and Moulinette artifacts, including
orchestration ownership, structured questions/answers, ready-state checks, safe
private evidence pointers, finding ledgers, evidence trails, and release-flow
policy. See `docs/artifact-schemas.md` for field details.

`fresque critique`, `fresque revise`, and `fresque ready` inspect committed
Fresque artifacts and emit structured weak points, sanitized answer/decision
proposals, and PRêt-à-Coder readiness. `revise` emits a proposed revised
artifact and YAML only; it does not write `.speculoos/fresques/...`.

`feuilleton critique`, `feuilleton revise`, `feuilleton ready`, and
`feuilleton advance` inspect committed Feuilleton artifacts and emit
ordered-episode weak points, revised artifact YAML, multi-episode readiness, and
the next advancement proposal. `revise` patches episodes from sanitized
`--episode id=...;...` inputs only; `advance` requires readiness and evidence
refs for completed episodes before moving later. `advance` remains no-write by
default, and `--apply` writes only the loaded `.speculoos/feuilletons/...`
artifact after `--complete-episode` and `--evidence-ref` guards pass. It still
does not create branches, open PRs, change external surfaces, or advance
execution outside that artifact.

`epingles status` and `fil-ariane status` inspect committed finding-ledger and
evidence-trail artifacts. They report selected/resolved/outdated/failing
finding counts, evidence entry counts, private-reference counts, and sanitized
cockpit-run terminal-status counts without applying fixes, dereferencing
private evidence, changing external surfaces, or writing files.

`reprise plan` consumes selected Épingles and emits an explicit no-write fix
plan. The report binds the future fix pass to a target branch/head SHA, allowed
repo paths, validation commands, Boussole/Compagnon profiles, and stop
conditions. It does not apply fixes, create commits, push, merge, update
GitHub Projects, release, or change credentials/model routes.

`reprise apply` consumes selected Épingles plus Reprise plan evidence and emits
a no-write apply guard report. It requires explicit approval text, target
branch/head SHA, allowed repo paths, validation commands, stop conditions, and
sanitized evidence refs before a future fix pass is considered ready. It does
not modify source files, update Épingles or Fil d'Ariane artifacts, commit,
push, request review, merge, release, or mutate external surfaces.

`reprise verify` consumes selected Épingles plus validation evidence and emits
no-write proposed finding-state transitions such as `resolved`,
`accepted-risk`, or `still-failing`. It requires a safe target branch, exact
head SHA, validation commands, sanitized evidence refs, and an explicit outcome.
Optionally, the all-or-none `--run-evidence`, `--expected-sha256`, and
`--private-ref` inputs first require the declared target head to equal the
current exact repository HEAD. Runtime-bound verification also requires the
Épingles source to be a bounded regular in-repository file, without symlink
components, whose bytes and executable mode match its blob at that captured
HEAD; Git replacement objects are ignored for HEAD, tree, blob, and cleanliness
checks, while an absolute path to that same in-repository file remains valid.
Private references use bounded path segments only; malformed private-scheme
attempts are rejected and omitted from blocked runtime reports. Reprise
then verifies one successful immutable `cockpit-run` through Compagnonnage in
`validation` mode and emits a deterministic sanitized Fil d'Ariane proposal.
Blocked runtime reports omit invalid private values and proposals.
`--confirm-fil-ariane` rechecks HEAD stability and may append only that validated
entry under `.speculoos/fil-ariane/`; the destination must have no symlink
components, and the atomic replacement is relative to a verified no-follow
parent directory descriptor while a prepared Git ref transaction verifies and
holds exact HEAD through replacement. Success additionally requires the exact
abort acknowledgement, zero process exit, bounded exact protocol EOF, and
confirmed directory durability. Lock-protocol reads have monotonic deadlines;
failed transactions receive a bounded graceful-termination window so Git can
remove prepared ref locks, then their process group is force-cleaned if inherited
stdout still prevents completion. New destinations use an atomic no-replace rename; existing destinations use an
atomic exchange, followed by identity checks for both the installed replacement
and displaced prior artifact. The displaced artifact remains under the
invocation's randomized temporary name for inspection, and failed
pre-replacement attempts likewise preserve their invocation temp because POSIX
cannot conditionally unlink a name by inode without a swap race. No temp-name
pattern is ever cleaned automatically, and platforms without the safe rename
primitives fail closed. Mixed legacy/nested Reprise binding shapes are rejected. A lost,
timed-out, malformed, or otherwise unconfirmed post-replacement lifecycle reports
`write_state: indeterminate`, with no contradictory passed write/no-write
boundary, and requires inspection before retry instead of claiming rollback or
success. Without confirmation the whole integration is
read-only. Reprise never updates the finding ledger, applies
fixes, requests review, pushes, merges, releases, or mutates external surfaces.

`reprise request-review` consumes selected Épingles plus validation evidence and
emits a no-write exact-head Mergeguez review request plan. It binds the selected
findings to a target PR, target branch, target head SHA, reviewer, and evidence,
then shows the equivalent top-level `speculoos request-review` dry-run and
`--confirm-request` command shapes. It does not post comments, request review,
push, merge, release, or mutate external surfaces.

`moulinette plan` validates a bounded automation-loop envelope and emits a
no-write loop plan. It requires a ready Fresque/Croquis/Feuilleton/Loupe source
artifact, an explicit objective or fix target, target branch/head SHA, allowed
paths, validation commands, shell policy, max iterations, max parallelism,
Embranchements strategy, Boussole profile, Compagnon profile, and stop
conditions. It does not run loops, spawn agents, apply fixes, commit, push,
request review, merge, release, change credentials, or alter model routes.

`boussole list`, `boussole show`, `boussole resolve`, and
`boussole evidence-check` inspect committed `.speculoos/boussole.yaml`
model-profile metadata. They resolve abstract profile policy for workflow steps
and can check sanitized per-step runtime evidence against a strict contract
without changing runtime routes, calling models, or carrying secrets. Advisory
resolution emits a no-secret `model-a-la-carte` request shape bound to the
current policy, repository HEAD, and a SHA-256 digest of the sanitized context
by a recomputable binding that never stores context text in the bundle.
`evidence-check` can consume either direct runtime evidence or one
sanitized advisory bundle. An advisory bundle counts only when the caller
separately supplies its exact file digest, emitted context and request binding
digests, and selected recommendation id; a self-asserted `approved` field is
rejected and no
provider or route write occurs.

`compagnonnage list`, `compagnonnage show`, `compagnonnage resolve`,
`compagnonnage detect`, and `compagnonnage verify-run` inspect committed
`.speculoos/compagnonnage.yaml` executor-profile metadata. They report
available Compagnon profiles, resolve no-execution handoff policy for a task and
mode, detect adapter availability with PATH lookup only, and verify immutable
private `cockpit-run` evidence against one compatible profile. The same
sanitized verification is reused by optional `reprise verify` runtime evidence
before any Fil d'Ariane proposal or confirmed append. They do not run executors,
change branches, publish, merge, or emit private adapter command or run
material.

`runtime-gate check` combines those two contracts for one workflow step. It
requires sanitized Boussole runtime evidence, checks the selected Compagnon mode
and Boussole-profile compatibility, and can optionally require no-execution
adapter availability. For an advisory bundle it propagates the expected bundle
SHA-256, explicit recommendation id, and caller-pinned context and request
digests into the same Boussole gate. It does not call models, run executors,
change model routes, push, request
review, publish, or merge. `moulinette run` enforces the same gate automatically
when a descriptor-verified regular, non-symlink Moulinette artifact whose bytes
and normalized executable mode match one captured immutable repository HEAD declares
`runtime_gate.required: true`;
legacy artifacts without that gate keep their current behavior.

`embranchements plan` inspects git branch/worktree state and emits a no-write
execution-location plan. It detects dirty current worktrees, existing git
worktrees, branch checkouts elsewhere, supported branch/worktree strategies,
and the default release-flow rule: feature PRs target `dev`, while release and
promotion PRs target `main`.

Cockpit and Pullfrog use separate committed task gates. Each gate accepts
direct evidence or an advisory selection with all four external pins. Runs
capture the checked selection, evidence digest and operation in a
[model receipt](docs/artifact-schemas.md#task-model-evidence).
The legacy `.speculoos/role-models.yaml` contract binds `code_model` and
`fix_model` to Cursor Composer 2.5 standard in tmux sessions. Its old review role
cannot satisfy the current manifest. Cursor execution fails closed
until repo-contained sanitized evidence identifies an exact current CLI catalog
entry, proves `variant: standard` and `fast: false`, and matches the catalog and
entry SHA-256 digests. Private host command material remains outside the
repository. Parallel work should use Manège-isolated git worktrees as the
durable boundary; tmux, OpenClaw sessions, or host terminals are process
adapters, not the source of truth. `manege plan`
stays no-write; `manege apply --confirm-apply` creates local lane worktrees and
sanitized lane manifests only, with no executor spawn, branch push, PR, merge,
release, credential, ruleset, or provider action. `manege run --confirm-run`
then runs explicit argv-only local commands inside one prepared lane worktree,
writes bounded lane evidence, and reports changed files; it still does not push,
open PRs, merge, release, touch credentials or rulesets, or call providers.
When `--compagnon` is supplied, `manege run` resolves the committed
Compagnonnage profile, optionally checks adapter availability without running
the adapter, blocks mismatched mode/profile usage, and records sanitized
executor-profile evidence. Live `--command` execution is allowed only with the
`local-command` Compagnon adapter.
`manege handoff` handles non-local Compagnon adapters such as `codex-handoff`
and `cursor-composer`. It validates one prepared lane manifest and compatible
Compagnon profile, optionally performs no-execution availability detection, and
writes sanitized `handoff-<id>.json` evidence only after `--confirm-handoff`.
The handoff artifact records objective, context refs, allowed paths, validation
commands, expected outputs, and adapter evidence, but does not run Cursor,
Codex/OpenClaw sessions, host shells, providers, pushes, PRs, merges, releases,
credentials, or rulesets.
`manege launch` consumes that handoff evidence and gates launch authorization
for non-local Compagnon adapters. It verifies the handoff artifact, exact lane
HEAD, Compagnon/Boussole profile expectations, optional runtime-gate evidence,
and optional no-execution adapter availability before writing sanitized
`launch-<id>.json` evidence behind `--confirm-launch`. The launch artifact is
permission/evidence plumbing for a later operator or runtime adapter; it still
does not spawn Cursor, Codex/OpenClaw sessions, tmux, host shells, provider
calls, pushes, PRs, merges, releases, credentials, or rulesets.
`manege runtime-adapter` consumes that launch evidence and applies a supported
evidence-only private runtime contract such as `cursor-composer` or
`codex-openclaw`. Behind `--confirm-runtime-adapter`, it writes the same
sanitized `worker-<id>.json` evidence shape as `manege worker-output`, including
a private output reference, changed-file summary, and adapter contract metadata.
It does not invoke Cursor, Codex/OpenClaw, tmux, host shells, providers, pushes,
PRs, merges, releases, credentials, model routes, or rulesets.
`manege runtime-invoke` is the next private boundary. It consumes the same
launch evidence, verifies the runtime adapter contract and exact lane HEAD, then
can run one explicit argv-style operator-local command only with
`--confirm-invoke`. Operators can either pass that command explicitly or select
a backend-scoped `--command-profile` such as `cursor-composer` or
`codex-openclaw`, which builds a generic local launcher argv from launch
evidence and private refs. Cursor invocations may add `--role code_model` or
`--role fix_model`, `--session-backend tmux`, a safe `--session-id`,
`--model-evidence`, and a new absolute operator-local `--cursor-stream-json`
output path outside the runtime workdir; these role-bound runs reject missing,
generic, arbitrary, or Fast
selectors and atomically launch the private runner in one detached tmux session
under the requested foreground wall-clock timeout. The launched stream must emit
exactly one valid `system/init` event before invocation evidence can be confirmed. A session-name
collision fails closed; there is no separate check-then-create acceptance path.
Without `--confirm-invoke`, the command remains plan-only. The standalone
`tmux-launch` command provides the same explicit plan/`--confirm-start` boundary
for an argv after `--`. `--check-profile-runner` can preflight the local runner
without executing it; the report records only sanitized availability status
and keeps the runner path as `not_committed`. The committed `invoke-<id>.json`
evidence stores private refs, role/session metadata, model-evidence, command, and
worktree SHA-256 digests, changed files, and follow-up evidence requirements;
it does not store the generated argv, raw command, stdout, stderr, prompts,
transcripts, host paths, credentials, provider payloads, pushes, PRs, merges,
releases, or worker admission. Subsequent role-bound `worker-output` or
`runtime-adapter` evidence must receive the confirmed `invoke-<id>.json`,
inherit the one-shot private runtime correlation token injected into the
launched tmux process, and receive the private expected Cursor session id
captured directly from that invocation's stream. The invocation commits only
the launched session-id SHA-256; worker attestation hashes the supplied private
session id and requires an exact digest match before accepting its init event.
The token digest, invocation bindings, and launched-session digest must all
match, and an atomic exclusive-create consumption artifact makes the invocation
token single-use even under concurrent attempts. Only digests, consumption
proof, and `session_correlated: true` cross into committed evidence.
`manege gate` compares local lane run evidence, blocks overlapping
changed-file sets by default, and allows them only under an explicit serialized
integration policy. The gate is no-write: it does not create worktrees, spawn
executors, push branches, open PRs, merge, release, touch credentials or
rulesets, or call providers.
`manege sequence` reads the same run evidence plus lane manifests and emits a
controlled serial integration order. It flags lanes whose recorded base SHA is
behind the current base branch, lists the required rebase/validation/review
actions, and remains no-write: it does not rebase, update branches, push, open
PRs, merge, release, touch credentials or rulesets, or call providers.
`manege rebase --confirm-rebase` performs that stale-lane rebase locally after
checking the exact old lane head and refusing non-evidence dirty worktree
changes. It writes sanitized rebase evidence and marks the lane manifest so old
run/review evidence is invalidated until `manege run` records a fresh
post-rebase validation run and `merge-plan` sees exact-head review evidence for
the new head. It never pushes, opens PRs, merges, releases, changes rulesets,
touches credentials, or calls providers.
`manege report` reads batches of lane run evidence and lane manifests, then
classifies lanes as accepted or rejected before integration. It explains stale
bases, missing lane branches, overlap blockers, and rebase-invalidated evidence,
while accepted lanes still require exact-head review plus `manege integrate`.
The report is read-only: no worktree, branch, PR, merge, release, credential,
ruleset, or provider action is performed.
`manege integrate` consumes one completed lane run evidence file and checks the
lane branch, recorded base SHA, exact expected PR head SHA, and live
`merge-plan` review evidence before integration. By default it is no-write; with
`--confirm-merge` it delegates to the existing policy-gated
`auto-merge-execute` path, and with `--confirm-branch-cleanup` it delegates to
the existing branch cleanup path. It blocks stale lane bases instead of
rebasing automatically, and it rejects run evidence invalidated by
`manege rebase` until a fresh validation run records the latest rebase lineage.
`manege status` inspects prepared lane manifests and local worktree state
without writes. `manege teardown --confirm-teardown` removes local lane
worktrees only after an explicit gate; it refuses non-evidence worktree changes
unless `--allow-dirty-worktree` is set, and it never deletes local branches or
performs remote actions.

## Independent CI source checkpoint

The unpublished C03 policy/runner now includes native read-only PR metadata
admission: exact base/head/integration binding, trusted base suite registry and
fail-closed aggregation. It does not execute candidate code or prove hosted CI.
The toolkit callable-only admission workflow has no activated caller or variables.
Runtime/supervisor qualification and authenticated hosted runs remain required;
see [the CI policy and native admission boundary](.ci/README.md).
