# Artifact Schemas

Speculoos artifact validation is a read-only gate for committed YAML planning
artifacts. It checks shape and safety only. It does not draft artifacts, call
models, touch GitHub or Plancha, create worktrees, run executors, or publish.

```bash
speculoos artifact validate --kind fresque --file .speculoos/fresques/example.yaml --json
speculoos artifact validate --kind croquis --file .speculoos/croquis/example.yaml --json
speculoos artifact validate --kind embranchements --file .speculoos/embranchements/example.yaml --json
speculoos artifact validate --kind feuilleton --file .speculoos/feuilletons/example.yaml --json
speculoos artifact validate --kind loupe --file .speculoos/loupes/example.yaml --json
speculoos artifact validate --kind epingles --file .speculoos/epingles/example.yaml --json
speculoos artifact validate --kind fil_ariane --file .speculoos/fil-ariane/example.yaml --json
```

## Canonical plan bundle validation

The canonical plan bundle has a stricter, fail-closed gate than validating
individual artifacts. It checks the exact checked-out HEAD, Fresque/Feuilleton
task and dependency parity, topological ordering, the required
publish → review → reprise → integration prerequisites, publication metadata
consistency, and public-data safety. Pass the expected SHA from the same
checkout; a stale or omitted SHA is rejected:

```bash
HEAD="$(git rev-parse HEAD)"
speculoos canonical validate --expected-head "$HEAD" --json
```

This command is read-only. It does not publish, request review, update GitHub
or Project surfaces, merge, or write artifacts. Fresque is the task-contract
identity source; Feuilleton is the executable episode view; Croquis and task
metadata must point to the same canonical plan.

`fresque draft` can emit a proposed Fresque artifact without writing it:

```bash
speculoos fresque draft \
  --task pr-168-example \
  --objective "Preserve a broad engineering objective" \
  --context docs/carte-blanche-roadmap.md \
  --acceptance "Ready state is explicit" \
  --allowed-path docs/ \
  --validation "python -m unittest discover -s tests" \
  --json
```

`fresque status` reads and validates a committed Fresque artifact:

```bash
speculoos fresque status --task pr-168-example --json
```

`fresque critique`, `fresque revise`, and `fresque ready` extend that no-write
flow:

```bash
speculoos fresque critique --task pr-168-example --json
speculoos fresque revise --task pr-168-example \
  --answer "scope=Keep the first slice no-write." \
  --decision "Commit artifacts only in a later explicit slice." \
  --json
speculoos fresque ready --task pr-168-example --json
```

`critique` reports weak points and proposed questions. `revise` accepts
sanitized answers through `--answer question-id=summary` or `--answer-file`,
then emits a proposed revised artifact/YAML without writing it. `ready` reports
PRêt-à-Coder state and exits blocked when required fields or required questions
are still missing.

`fresque split` reads a committed Fresque artifact and emits bounded
`candidate_tasks` plus `candidate_prs` without writing:

```bash
speculoos fresque split --task pr-168-example --max-tasks 4 --json
```

The split command requires explicit `ready_state.status: ready`. It carries
accepted constraints from the Fresque into each candidate, including allowed
paths, blocked paths, validation commands, acceptance criteria, decisions,
risks, and declared task dependencies.

`croquis draft` emits a proposed single-PR implementation sketch without
writing it:

```bash
speculoos croquis draft \
  --task pr-180-example \
  --objective "Plan one bounded implementation PR" \
  --target-path src/speculoos/croquis.py \
  --read-path docs/carte-blanche-roadmap.md \
  --allowed-path tests/test_croquis.py \
  --acceptance "Draft command emits valid Croquis YAML" \
  --step "Wire CLI support" \
  --validation "python -m unittest tests.test_croquis -q" \
  --json
```

`croquis status` reads and validates a committed Croquis artifact:

```bash
speculoos croquis status --task pr-180-example --json
```

`croquis critique`, `croquis revise`, and `croquis ready` mirror the Fresque
readiness loop for a single PR. They report weak points, emit revised artifact
YAML, and report PRêt-à-Coder state without writing files:

```bash
speculoos croquis critique --task pr-180-example --json
speculoos croquis revise \
  --task pr-180-example \
  --allowed-path src/speculoos/croquis.py \
  --acceptance "Ready command reports PRêt-à-Coder state" \
  --step "Port the Fresque readiness pattern" \
  --validation "python -m unittest tests.test_croquis -q" \
  --json
speculoos croquis ready --task pr-180-example --json
```

## Boussole Metadata

`.speculoos/boussole.yaml` is committed model-profile metadata, not a secret or
runtime route file. It declares required workflow steps, named profiles such as
`balanced`, `cheap`, `frontier`, and `advisory`, and a no-secret
`model-a-la-carte` advisory request/response shape.

```bash
speculoos boussole list --json
speculoos boussole show --profile balanced --json
speculoos boussole resolve \
  --profile balanced \
  --step planning \
  --task pr-287-example \
  --context "safe task summary" \
  --advisory \
  --json
speculoos boussole evidence-check \
  --profile balanced \
  --step planning \
  --task pr-234-example \
  --evidence .speculoos/evidence/boussole/pr-234-planning.json \
  --json
```

Step policies may include a `strict_contract` block. The first supported
runtime evidence envelope is deliberately small and sanitized:

```json
{
  "schema_version": "0.1",
  "kind": "boussole_runtime_evidence",
  "source": "boussole-runtime-evidence.v1",
  "task": "pr-234-example",
  "step": "planning",
  "profile": "balanced",
  "route_class": "current_default",
  "capability": "structured_planning",
  "executor": "codex"
}
```

`evidence-check` validates schema, kind, source, task, step, selected profile,
route class, and optional capability/executor requirements.

Advisory resolution also emits `repo_head_sha`, `policy_digest`,
`context_digest`, and a stable `request_digest` binding. The policy digest
covers the requested profile plus the advertised concrete candidate-profile
policies and strict contracts for that step. `context_digest` binds the exact
ordered sanitized context without placing that context text in the later
bundle. The checker requires the caller to supply both the `context_digest`
and `request_digest` emitted by `boussole resolve`, then recomputes the request
binding from the requested profile, task, step, exact repository HEAD, policy
digest, and that caller-pinned context digest. A bundle-provided context digest
cannot establish correlation on its own. An
`advisory` meta-profile may therefore select one advertised concrete profile,
and the selected recommendation is checked against that profile's current
route, capability, executor, and evidence-source contract. A later no-call
bridge may return this sanitized bundle:

```json
{
  "schema_version": "0.1",
  "kind": "boussole_advisory_bundle",
  "source": "model-a-la-carte-advisory.v1",
  "task": "pr-287-example",
  "step": "planning",
  "repo_head_sha": "1111111111111111111111111111111111111111",
  "context_digest": "4444444444444444444444444444444444444444444444444444444444444444",
  "request_digest": "2222222222222222222222222222222222222222222222222222222222222222",
  "policy_digest": "3333333333333333333333333333333333333333333333333333333333333333",
  "ranked_recommendations": [
    {
      "id": "balanced-default",
      "profile": "balanced",
      "route_class": "current_default",
      "capability": "structured_planning",
      "executor": "codex",
      "model_id": "public-balanced-alias"
    }
  ],
  "rationale": "Sanitized recommendation rationale.",
  "caveats": []
}
```

The bundle does not approve itself. `--context` is transient, bounded, and
rejected when it contains secret-like or host-local material. Only its SHA-256
`context_digest` is stored in advisory evidence and bound into the request; the
context text itself is not. The operator or reviewed caller must pin the
bundle's exact bytes, copy both emitted digests from `boussole resolve`, and
make the selection outside the bundle:

```bash
speculoos boussole evidence-check \
  --profile balanced \
  --step planning \
  --task pr-287-example \
  --evidence .speculoos/evidence/boussole/pr-287-advisory.json \
  --expected-evidence-sha256 <bundle-sha256> \
  --advisory-selection balanced-default \
  --advisory-context-digest <context-digest-from-resolve> \
  --advisory-request-digest <request-digest-from-resolve> \
  --json
```

The checker rejects unknown bundle/recommendation fields, including a
self-asserted `approved` field; secret-like or host-local material; malformed or
duplicate recommendations; wrong task/step/profile/route or selected-profile
capability/executor constraint; a changed candidate policy or recomputed
request binding; a file-digest mismatch; and a `repo_head_sha` that no longer
matches the checked worktree's exact HEAD. Standalone `boussole evidence-check`
validates the executor against the selected Boussole contract; `runtime-gate
check` separately binds that executor to the selected Compagnon's resolved
`adapter_key`. Relative evidence paths must resolve inside the checked
repository. Any advisory correlation input activates strict bundle loading:
the path must be a regular file with no symlink components before any bytes are
read or JSON is parsed. The legacy direct `boussole_runtime_evidence` path,
without advisory inputs, retains in-repository symlink behavior. The checker
opens the Boussole config only as a regular file with no symlink
components, without blocking on special files, and requires the exact config
bytes it parsed to match the immutable blob at that same HEAD. Invalid or
sensitive evidence is not normalized or echoed; successful checks return only
the selected evidence summary, not
rationale, caveats, or raw model output.

The Boussole commands are read-only. They do not call models, change active
model routes, read credentials, touch GitHub or Plancha, create worktrees, or
run executors.

## Embranchements Planning

`embranchements plan` inspects the current git branch, current worktree
dirtiness, and `git worktree list --porcelain` state, then emits a no-write
execution-location plan:

```bash
speculoos embranchements plan \
  --task pr-176-embranchements-plan \
  --strategy new-worktree \
  --branch speculoos/pr-176-embranchements-plan \
  --worktree-path ../worktrees/pr-176-embranchements-plan \
  --json
```

The command models `current-branch`, `new-branch`, `new-worktree`,
`existing-worktree`, and `carry-uncommitted-to-new-worktree`. It does not create
branches or worktrees; creation still needs a later explicit apply-capable
path. The artifact proposal stores branch names, release flow, strategy,
carry/cleanup policy, and a sanitized worktree alias. Absolute host paths are
refused for worktree planning.

The first supported `schema_version` is `0.1`.

## Shared Envelope

Every artifact needs:

- `schema_version`
- `kind`
- `id`
- `task_id`
- `status`

Optional `orchestration` records ownership without credentials:

```yaml
orchestration:
  workflow_owner: speculoos
  conversation_owner: openclaw
  agent_adapter: codex
  model_profile: openkb-qwen-review
```

`conversation_owner` must be exactly one safe owner: `openclaw`, `cli`,
`plancha-ui`, or `openclaw-session:<id>`.

## Safety Rules

Committed artifacts must not embed raw transcripts, prompts, model output,
executor logs, tokens, SecretRefs, host-local paths, or local SQLite paths. Use
safe pointers instead.

Private transcript evidence belongs in `fil_ariane` as a private pointer plus an
optional digest:

```yaml
fil_ariane:
  - private_transcript_ref: openclaw-private://sessions/speculoos/pr-151
    transcript_sha256: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  - path: docs/artifact-schemas.md
```

The digest must be a lowercase 64-character SHA-256 hex string.

## Fresque

`fresque` artifacts require:

- `objective`
- `context`
- `assumptions`
- `questions`
- `answers`
- `decisions`
- `risks`
- `acceptance_criteria`
- `allowed_paths`
- `blocked_paths`
- `validation`
- `artifacts_to_create`
- `tasks`
- `ready_state`

Questions must include `id`, `field`, `reason`, `required_for_ready`, and
`status`. Answers are keyed by question id. `ready_state.status` is `blocked`,
`ready`, or `not_evaluated`; blocked artifacts must include
`ready_state.missing`.

## Croquis

`croquis` artifacts require:

- `objective`
- `target_paths`
- `read_paths`
- `acceptance_criteria`
- `implementation_steps`
- `validation`
- `risk_notes`
- `ready_state`

`target_paths`, `read_paths`, `allowed_paths`, and `blocked_paths` must stay
inside the repository. `acceptance_criteria`, `implementation_steps`, and
`validation` must be lists; they may be empty only when `ready_state.status` is
`blocked`. `ready_state.status` is `blocked`, `ready`, or `not_evaluated`;
blocked artifacts must include `ready_state.missing`.

`croquis ready` requires `objective`, `target_paths`, `allowed_paths`,
`acceptance_criteria`, `implementation_steps`, and `validation` to be
non-empty. `read_paths` and `risk_notes` are critique warnings rather than
readiness blockers.

## Loupe

`loupe draft` emits a proposed first-class review task artifact without
writing it:

```bash
speculoos loupe draft \
  --task pr-186-example \
  --objective "Review one PR and classify findings" \
  --target-kind pull_request \
  --target-ref 185 \
  --base-ref dev \
  --head-ref speculoos/pr-185-pr-184-closeout-metadata \
  --path src/speculoos/loupe.py \
  --evidence-ref https://github.com/fr-meyer/speculoos/pull/185 \
  --validation "python -m unittest tests.test_loupe -q" \
  --json
```

`loupe` artifacts require:

- `objective`
- `review_target`
- `categories`
- `severity_levels`
- `findings`
- `selected_epingles`
- `fix_handoff`
- `verification`
- `verification_state`
- `ready_state`

`review_target.kind` is one of `diff`, `branch`, `pull_request`,
`commit_range`, or `paths`. It must include a safe `ref`, `base_ref` /
`head_ref`, or repo-relative `paths`. `evidence_refs` may point to
repo-relative files, GitHub URLs, check runs, PR reviews, or
`openclaw-private://` references.

Loupe finding categories are `bug`, `performance`, `security`, `clarity`, and
`maintainability`. Severities are `blocker`, `high`, `medium`, `low`, and
`info`. Finding states are `open`, `selected`, `resolved`, `outdated`,
`accepted-risk`, and `still-failing`.

The initial `loupe draft` slice does not run reviews, push fixes, or write
artifacts. `fix_handoff` is only a selected-Épingle handoff shape for a later
Reprise lane, and `verification_state` records whether fixes are not evaluated,
blocked, passed, or failed.

`loupe run` reads a committed Loupe artifact and emits a review report without
writing files:

```bash
speculoos loupe run \
  --task pr-186-example \
  --finding "id=missing-guard;category=bug;severity=high;summary=Missing guard;path=src/speculoos/loupe.py" \
  --json
```

`--finding` accepts sanitized semicolon-separated `key=value` pairs. Supported
keys are `id`, `category`, `severity`, `status`, `summary`, `path`, `paths`,
and `evidence_ref`. Categories are grouped into `bug`, `performance`,
`security`, `clarity`, and `maintainability`; severities are grouped into
`blocker`, `high`, `medium`, `low`, and `info`.

The run report includes category counts, severity counts, selected finding
counts, and proposed `artifact_yaml`. It does not commit the artifact, call
models, select fixes, verify fixes, or push changes.

`loupe handoff` reads a Loupe artifact with findings and emits a selected
Épingle handoff proposal without writing files:

```bash
speculoos loupe handoff \
  --task pr-186-example \
  --select-finding missing-guard \
  --target-lane reprise \
  --note "Fix only after Reprise is explicit." \
  --json
```

The command requires at least one explicit `--select-finding` id. Selected
findings are marked with `status: selected`, `selected_epingles` receives a
sanitized handoff summary for each selected finding, and `fix_handoff.status`
becomes `handoff_ready` when all selected ids exist. The command still does not
commit artifacts, apply fixes, verify fixes, call models, or push changes.

## Épingles

`epingles status` reads and validates a committed Épingles finding ledger
without writing files:

```bash
speculoos epingles status --task pr-202-example --json
```

`epingles` artifacts require:

- `source_loupe`
- `findings`
- `verification`
- `ready_state`

Each finding has an `id`, `source_finding_id`, `category`, `severity`,
`status`, and `summary`. Categories and severities reuse Loupe values. Finding
states include `open`, `selected`, `selected-for-fix`,
`fixed-pending-verify`, `resolved`, `outdated`, `accepted-risk`, and
`still-failing`. Optional `affected_paths`, `evidence_ref`, `evidence_refs`,
and `fil_ariane_refs` must use repo-relative paths, URLs, or
`openclaw-private://` references.

The status report includes total findings, selected-for-Reprise count,
resolved/outdated/still-failing counts, and grouped counts by status, severity,
and category. It never applies fixes or updates the ledger.

## Fil d'Ariane

`fil-ariane status` reads and validates a committed evidence trail without
writing files:

```bash
speculoos fil-ariane status --task pr-202-example --json
```

`fil-ariane record-run` consumes one private immutable `cockpit-run` `0.2`
record and proposes a sanitized `run` entry without writing by default:

```bash
speculoos fil-ariane record-run \
  --task pr-202-example \
  --run-evidence <private-run-evidence.json> \
  --private-ref openclaw-private://runs/speculoos/pr-202-example/run-one \
  --expected-sha256 <sha256> \
  --json
```

Add `--confirm-record` only after checking the proposal. Confirmed writes
require the expected lowercase SHA-256 digest and are restricted to `.yaml`
targets under `.speculoos/fil-ariane/`. The artifact parent is locked before
the existing trail is read and remains locked through validation, append, and
atomic replacement, so concurrent confirmations cannot overwrite one another.
Temporary contents and the replacement directory are fsynced. Automatic
pattern-based stale-temp cleanup is deliberately forbidden. A new destination is
installed with an atomic no-replace rename. An existing destination is atomically
exchanged with the verified temporary inode, then both installed and displaced
inode identities are checked; the displaced prior artifact remains under that
invocation's randomized temporary name because POSIX has no atomic conditional
unlink-by-inode operation. A failed pre-replacement attempt likewise leaves its
randomized temporary file for inspection. This avoids a stat/unlink name-swap
race and keeps tracked or untracked user files with temp-like names untouched.
Platforms without the required no-replace/exchange primitive fail closed. The
live artifact-parent and destination identities are checked around replacement.
If a rename, exact-HEAD lock loss, or directory-fsync failure occurs after
replacement may have happened, the command fails closed with
`write_state: indeterminate` and exposes no passed write/no-write boundary check.
The report records `temporary_residue` as `none`, `preserved`, `unknown`, or
`displaced_preserved`. `preserved` and `unknown` block the write boundary and
require inspection before retrying; `displaced_preserved` confirms only that a
replacement displaced and preserved the prior inode. Overall write confirmation
still requires both `write_state: applied` and `applied: true`; an indeterminate
write may also report `displaced_preserved` while retaining the superseded artifact
for explicit inspection/removal.
Existing artifacts are validated before an append, and
duplicate entry ids, run ids, or evidence digests block. The source evidence
remains read-only, is bounded to 1 MiB of strict JSON, and is never copied into
the repository.

`fil_ariane` artifacts require:

- `trail`
- `ready_state`

Each trail entry has an `id`, `kind`, `ref`, `summary`, and `status`. Kinds are
`artifact`, `pull_request`, `review`, `validation`, `decision`, `private_ref`,
and `run`. Statuses are `current`, `superseded`, `resolved`, `failed`, and
`pending`. Entries with `kind: private_ref` or `kind: run` must use an
`openclaw-private://...` reference; optional `sha256` values must be lowercase
64-character SHA-256 hex strings.

A `run` entry requires `sha256`, `source_kind: speculoos.cockpit-run`,
`source_schema_version: "0.2"`, `run_id`, positive `attempt`, `run_status`,
boolean `resumable`, and a safe executor alias. Supported terminal states are
`succeeded`, `failed`, `timed_out`, `not_started`, and `out_of_scope`.
Non-success states are resumable and map to trail status `failed`; success maps
to `current`. A retry also records `resume_from_run`, differs from its own run
id, and uses attempt 2 or later. Fresh records use attempt 1.

A newly created `reprise verify` run stores transition metadata in a nested
`reprise_verify` object. That object requires:

- `workflow_transition: reprise-verify`
- non-empty, unique, slug-safe `finding_ids`
- a supported `requested_outcome`
- the caller-declared 40-character `target_head_sha`
- the resolved safe `compagnon`
- `mode: validation`
- `validation_sha256`, a domain-separated SHA-256 digest of the exact parsed
  validation argv
- `evidence_ref`, matching the run entry's `openclaw-private://...` `ref`

The raw validation argv is not copied into the Fil d'Ariane artifact or the
runtime-facing Reprise report. Rejected local evidence paths are omitted too;
valid opaque `openclaw-private://` references remain available for binding and
traceability. Reprise accepts runtime evidence only when one declared
`--validation` parses to the same argv digest as the immutable cockpit run and
the runtime `--private-ref` matches exactly one declared private
`--evidence-ref`; additional non-private evidence references may remain.
Outcome and terminal status are
bound as follows: `resolved` and `fixed-pending-verify` require `succeeded`;
`still-failing` requires `failed`; `accepted-risk` permits `succeeded` or
`failed`. Other terminal statuses block the transition.

Schema `0.1` remains backward compatible: an already emitted top-level
transition shape is validated only when it explicitly carries
`workflow_transition: reprise-verify`, and its historical lack of the two new
binding fields remains accepted. A run entry must use either that legacy
shape or the nested `reprise_verify` shape, never both. Generic legacy run
fields such as `mode` or `compagnon` do not by themselves activate Reprise
validation.

The status report includes total entries, private reference count, run-entry
count, and grouped counts by kind, trail status, and run terminal status. It
does not dereference private evidence, call external services, or update other
surfaces.

## Reprise Plan Report

`reprise plan` reads a committed Épingles artifact and emits a no-write fix
plan for one or more explicit selected findings:

```bash
speculoos reprise plan \
  --file .speculoos/epingles/pr-202.yaml \
  --select-finding missing-guard \
  --target-branch speculoos/reprise/missing-guard \
  --target-head-sha bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb \
  --validation ".venv/bin/python -m unittest tests.test_reprise -q" \
  --stop-condition "stop after one bounded fix pass" \
  --json
```

The emitted `reprise_plan` contains:

- `source_epingles`
- `selected_findings`
- `target`
- `scope`
- `policy`

The command requires at least one selected finding, a safe target branch, a
40-character lowercase target head SHA, at least one allowed repo path, at least
one validation command, and at least one stop condition. Allowed paths may come
from `--allowed-path` or the selected Épingles' `affected_paths`; absolute
paths, traversal paths, URL-shaped paths, Windows-drive paths, and backslash
paths are refused.

`policy.no_write` is always true. The plan also records that any later fix pass
requires a future explicit apply-capable command and fresh exact-head review
after fix commits. `reprise plan` never writes files, applies fixes, creates
commits, pushes, merges, releases, changes credentials/model routes, updates
GitHub Projects, or mutates Plancha/Vibe.

## Reprise Apply Guard Report

`reprise apply` reads selected Épingles and previously captured Reprise plan
evidence, then emits a no-write apply guard report:

```bash
speculoos reprise apply \
  --file .speculoos/epingles/pr-202.yaml \
  --select-finding missing-guard \
  --target-branch speculoos/reprise/missing-guard \
  --target-head-sha eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee \
  --validation ".venv/bin/python -m unittest tests.test_reprise -q" \
  --stop-condition "stop after one bounded fix pass" \
  --evidence-ref tmp/speculoos/reprise/pr-204/plan.json \
  --approval "approve no-write Reprise apply guard for missing-guard" \
  --json
```

The emitted `reprise_apply` contains:

- `source_epingles`
- `selected_findings`
- `target`
- `scope`
- `evidence`
- `approval`
- `policy`

The command requires selected findings that are marked for Reprise, a safe
target branch, a 40-character lowercase target head SHA, at least one allowed
repo path, at least one validation command, at least one stop condition, at
least one sanitized plan evidence reference, and explicit one-line approval
text. Allowed path and evidence sanitization follow the same rules as
`reprise plan` and `reprise verify`.

`policy.no_write` is always true and `policy.live_apply_not_implemented`
records that this command is a guard only. It never modifies source files,
updates Épingles or Fil d'Ariane artifacts, creates commits, pushes, requests
review, merges, releases, changes credentials/model routes, updates GitHub
Projects, or mutates Plancha/Vibe. Any future live apply implementation must
add an explicit confirmation flag and still require verification plus fresh
exact-head review after a fix commit.

## Reprise Verify Report

`reprise verify` reads the same committed Épingles artifact and emits a no-write
verification proposal for explicit selected findings. It can optionally bind
that proposal to one immutable Compagnonnage-verified run and a sanitized Fil
d'Ariane trail entry:

```bash
speculoos reprise verify \
  --file .speculoos/epingles/pr-202.yaml \
  --select-finding missing-guard \
  --target-branch speculoos/reprise/missing-guard \
  --target-head-sha cccccccccccccccccccccccccccccccccccccccc \
  --validation ".venv/bin/python -m unittest tests.test_reprise -q" \
  --evidence-ref tmp/speculoos/reprise/pr-206/validation.json \
  --outcome resolved \
  --run-evidence <private-run-evidence.json> \
  --expected-sha256 <sha256> \
  --private-ref openclaw-private://runs/speculoos/pr-202/run-one \
  --json
```

Omit the last three options for the backward-compatible transition-only flow.
When runtime evidence is supplied, all three are required together. The
caller-declared target head must also equal the exact current repository HEAD.
The Épingles source must be a regular file inside the repository, have no
symlink components, remain within the 1 MiB input limit, and match the committed
blob bytes and executable mode at that captured HEAD. Git replacement objects
are ignored when reading HEAD, its tree and blob, and worktree cleanliness.
Repository-relative and absolute paths to that same file are both accepted;
external, traversing, untracked, modified, symlinked, oversized, and non-regular
sources are refused.
The command validates the private `cockpit-run` `0.2` record and exact digest
through Compagnonnage in `validation` mode, requires a successful terminal
state, and returns only bounded `runtime_evidence.compagnonnage` readback plus a
deterministic `runtime_evidence.fil_ariane.proposed_entry`. The input path,
argv, changed files, output, timestamps, host details, and private payload fields
are omitted. If validation blocks, invalid values and the proposed entry are
redacted rather than echoed.

The emitted `reprise_verification` contains:

- `source_epingles`
- `selected_findings`
- `target`
- `evidence`
- `requested_outcome`
- `proposed_transitions`
- `policy`

The command requires selected findings that are marked for Reprise, a safe
target branch, a 40-character lowercase target head SHA, at least one validation
command, at least one sanitized evidence reference, and an outcome of
`fixed-pending-verify`, `resolved`, `accepted-risk`, or `still-failing`.
Evidence references may be safe repo-relative paths, `http`/`https` URLs, or
bounded segment-only `openclaw-private://...` references; malformed private
scheme attempts, empty or doubled path segments, traversal, query/fragment
suffixes, local absolute paths, Windows-drive paths, backslashes, and unsafe
schemes are refused and omitted from blocked runtime reports.

`reprise_verification.policy.no_write` is always true and the command never
updates Épingles. Runtime integration is also read-only unless
`--confirm-fil-ariane` is supplied. That confirmation revalidates the exact
private input and digest, rechecks that repository HEAD has not changed, rejects
duplicate entry ids/run ids/digests, and may append only the sanitized `run`
entry to a `.yaml` target under `.speculoos/fil-ariane/`. Existing source and
destination components must not be symlinks; confirmed writes create and open
each parent through no-follow directory descriptors, then atomically replace
the target relative to the verified parent descriptor while a prepared Git ref
transaction verifies and holds replacement-independent HEAD through
replacement. The write is accepted only after an exact abort acknowledgement,
zero process exit, bounded exact protocol EOF, and confirmed directory
durability. Binary protocol reads use monotonic deadlines. Failed lock
transactions receive a bounded `SIGTERM` grace period so Git can remove prepared
ref lockfiles before process-group `SIGKILL` escalation; inherited stdout still
cannot make cleanup unbounded. Process loss, timeout, malformed or extra protocol output,
parent/destination-identity drift, or any other unconfirmed post-replacement
state reports `write_state: indeterminate` and requires inspection before retry instead of
claiming rollback or success. Every Reprise or Compagnonnage blocker stops
before that write.
The command never applies fixes,
creates commits, pushes, merges,
requests review, releases, changes credentials/model routes, updates GitHub
Projects, or mutates Plancha/Vibe.

## Reprise Request-Review Report

`reprise request-review` reads selected Épingles plus validation evidence and
emits a no-write exact-head Mergeguez review request plan:

```bash
speculoos reprise request-review \
  --file .speculoos/epingles/pr-202.yaml \
  --select-finding missing-guard \
  --pr 206 \
  --target-branch speculoos/pr-206-reprise-verify-no-write \
  --target-head-sha dddddddddddddddddddddddddddddddddddddddd \
  --validation ".venv/bin/python -m unittest tests.test_reprise -q" \
  --evidence-ref tmp/speculoos/reprise/pr-206/validation.json \
  --reviewer mergeguez \
  --json
```

The emitted `reprise_review_request` contains:

- `source_epingles`
- `selected_findings`
- `target`
- `evidence`
- `reviewer`
- `command_shape`
- `policy`

The command requires selected findings that are marked for Reprise, a positive
pull request number, a safe target branch, a 40-character lowercase target head
SHA, at least one validation command, at least one sanitized evidence reference,
and reviewer `mergeguez`. Evidence references follow the same sanitization rules
as `reprise verify`.

`policy.no_write` is always true. The report only shows the top-level
`speculoos request-review` dry-run and `--confirm-request` command shapes; it
never posts comments, requests review, applies fixes, creates commits, pushes,
merges, releases, changes credentials/model routes, updates GitHub Projects, or
mutates Plancha/Vibe.

## Moulinette Plan Report

`moulinette plan` validates a bounded automation-loop envelope and emits a
no-write loop plan:

```bash
speculoos moulinette plan \
  --source-artifact croquis:.speculoos/croquis/pr-212.yaml \
  --objective "Plan one bounded loop" \
  --fix-target missing-guard \
  --target-branch speculoos/pr-212-moulinette-plan-no-write \
  --target-head-sha ffffffffffffffffffffffffffffffffffffffff \
  --allowed-path src/speculoos/moulinette.py \
  --validation ".venv/bin/python -m unittest tests.test_moulinette -q" \
  --stop-condition "stop after one no-write planning pass" \
  --shell-policy argv_only_no_shell \
  --max-iterations 1 \
  --max-parallelism 1 \
  --embranchements-strategy new-branch \
  --boussole-profile balanced \
  --compagnon codex-handoff \
  --json
```

The emitted `moulinette_plan` contains:

- `objective`
- `fix_targets`
- `source_artifacts`
- `target`
- `scope`
- `limits`
- `profiles`
- `policy`

The command requires at least one ready Fresque, Croquis, Feuilleton, or Loupe
source artifact, an objective or explicit fix target, a safe target branch,
40-character lowercase target head SHA, allowed repo paths, validation commands,
stop conditions, shell policy, positive max iterations, positive max
parallelism, Embranchements strategy, Boussole profile, and Compagnon profile.

The committed `moulinette` artifact validator checks the same bounded state:
source artifacts, objective or fix targets, allowed paths, validation,
shell policy, limits, stop conditions, profile aliases, and ready state.

`policy.no_write` is always true. The planner never runs loops, spawns agents,
applies fixes, creates commits, pushes, requests review, merges, releases,
changes credentials/model routes, updates GitHub Projects, or mutates
Plancha/Vibe.

`moulinette run` is the conservative local runner MVP. It captures one
immutable repository HEAD, resolves the artifact blob from that snapshot, and
opens the worktree artifact through a verified regular non-symlink descriptor
before reading it. The opened file's bytes and normalized executable mode must
match the tracked blob at that exact HEAD. The runner requires
`shell_policy: argv_only_no_shell`, runs the
artifact's validation commands as argument vectors without invoking a shell, and
writes a local state file under `.speculoos/moulinettes/runs/<run-id>.yaml`.
It does not apply fixes, spawn agents, create commits, push, request review,
merge, release, access credentials, change model routes, or update external
surfaces.

A Moulinette artifact may opt into runtime enforcement with a sanitized
`runtime_gate` object:

```yaml
runtime_gate:
  required: true
  task: pr-236-runtime-gate-wiring
  step: verification
  mode: validation
  boussole_profile: balanced
  compagnon: local-command
  boussole_evidence: .speculoos/evidence/boussole/pr-236-verification.json
  require_executor_available: true
```

When `required` is true, `moulinette run` calls `speculoos runtime-gate check`
before running validations. The gate requires matching Boussole runtime evidence
and a compatible Compagnon profile/mode; it can also require a no-execution
availability check. Advisory correlation fields are all-or-none and propagate
the immutable bundle digest plus the caller's external selection, context, and
request pins. Because an exact-head runtime bundle cannot safely commit its own
final digest and HEAD into the same commit, keep only its stable relative path
in the artifact and pass the four dynamic values to `moulinette run`:

```bash
speculoos moulinette run \
  --file .speculoos/moulinettes/pr-287.yaml \
  --run-id pr-287-advisory \
  --boussole-evidence .speculoos/evidence/boussole/pr-287-advisory.json \
  --boussole-evidence-sha256 <bundle-sha256> \
  --boussole-advisory-selection balanced-validation \
  --boussole-advisory-context-digest <context-digest-from-resolve> \
  --boussole-advisory-request-digest <request-digest-from-resolve> \
  --allow-dirty \
  --json
```

The exact-head bundle is generated after the artifact/config commit, so a
repo-relative bundle is necessarily an uncommitted worktree file. Use
`--allow-dirty` for this reviewed, digest-pinned local evidence file; the flag
does not relax the artifact exact-HEAD check or any runtime-gate correlation
check. Missing, stale, or mismatched
evidence blocks the run before validation commands execute.

```bash
speculoos moulinette run \
  --file .speculoos/moulinettes/pr-223.yaml \
  --run-id pr-223-run \
  --max-validation-seconds 120 \
  --json
```

`moulinette status`, `moulinette pause`, and `moulinette resume` read or update
only that local run-state file:

```bash
speculoos moulinette status --run-id pr-223-run --json
speculoos moulinette pause --run-id pr-223-run --reason "operator review" --json
speculoos moulinette resume --run-id pr-223-run --json
```


## Cockpit Task Runtime Gate

`cockpit-plan` and `cockpit-run` also enforce a required `runtime_gate`
declared in the selected task's fixed metadata path,
`.speculoos/tasks/<task-id>.yaml`. The file must be a regular, non-symlink
artifact whose bytes and executable mode match the captured repository HEAD.
Its `id` and the gate's `task` must both match `--task`. A Ritournelle task
also has to satisfy its existing task contract.

```yaml
id: pr-236-runtime-gate-wiring
runtime_gate:
  required: true
  task: pr-236-runtime-gate-wiring
  step: implementation_handoff
  mode: implementation_handoff
  boussole_profile: balanced
  compagnon: local-command
  boussole_evidence: .speculoos/evidence/boussole/pr-236-handoff.json
  require_executor_available: true
```

Both `step` and `mode` must be `implementation_handoff`. The shared gate
checks the declared Boussole evidence and Compagnon profile; the resolved
Compagnon adapter must also match Cockpit's actual `--executor`. Missing or
mismatched required evidence blocks planning and worker execution. Planning
performs no model call or executor launch.

Immediately before launching the worker, `cockpit-run` rechecks the captured
HEAD for every task selection, including tasks with no metadata file or no
required gate. A changed HEAD blocks launch. Tasks without a declaration and
committed gates with `required: false` retain the existing behavior when HEAD
is unchanged. A dirty or uncommitted task file cannot remove the committed gate.

For required gates, the report includes the gate result plus the task metadata
path, selected task id and captured HEAD. A launched run records that same
preflight result in its private immutable per-run evidence and latest view.

## Task model evidence

`cockpit-plan`, `cockpit-run` and `request-review --reviewer pullfrog` accept
`--boussole-evidence-sha256`, `--boussole-advisory-selection`,
`--boussole-advisory-context-digest` and `--boussole-advisory-request-digest`
together. The optional `--boussole-evidence` path override requires the same
four pins. Use the context and request digests from `boussole resolve` at
the captured HEAD. A CLI selection cannot override conflicting committed
pins. Store dynamic files in the ignored `tmp/` directory to keep the
Cockpit worktree clean. Direct evidence uses the declared path without CLI
pins. If evidence includes an executor, it must match the actual adapter.

For Pullfrog, place the independent declaration alongside the task's
implementation gate. Both configurations must match their committed files.

```yaml
review_runtime_gate:
  required: true
  task: pr-236-runtime-gate-wiring
  step: review
  mode: review
  boussole_profile: balanced
  compagnon: pullfrog-review
  boussole_evidence: tmp/review.json
```

When the declared gate succeeds, Cockpit records a
`speculoos.model-selection.v1` receipt under `model_evidence` in the immutable
run and latest view. It binds the selected profile, optional public model
alias, selection id, SHA-256 of the checked evidence, task, head, executor,
run id, attempt, command digest and outcome. Run verification recomputes the
receipt against the saved gate and operation. Pullfrog reports bind their
selection to the PR identity and request or readback operation. The
`provider_invocation_verified` field remains false. A provider's actual model
requires separate host attestation. No raw model output or credentials belong
in a selection receipt.

## Compagnonnage Run Verification

`compagnonnage verify-run` consumes one private immutable `cockpit-run` `0.2`
record and resolves its executor against committed Compagnonnage profiles:

```bash
speculoos compagnonnage verify-run \
  --task pr-284-compagnonnage-cockpit-run-verification \
  --mode validation \
  --run-evidence <private-run-evidence.json> \
  --expected-sha256 <sha256> \
  --json
```

The input is bounded to 1 MiB of strict, duplicate-key-safe UTF-8 JSON. The
shared validator checks schema and kind, task, safe run and executor ids,
positive attempt, terminal status, resumability, exit and timeout semantics,
retry lineage, and denial of worker publish/merge authority. The expected
lowercase SHA-256 is mandatory.

With no `--compagnon`, the evidence executor must map to exactly one committed
profile adapter. An explicit profile must use the same adapter key. In both
cases the profile must support `--mode` and require structured evidence. The
report contains only the digest, run id, attempt, terminal status, resumability,
retry predecessor, executor, resolved profile, mode, permission tier, and
bounded evidence-policy fields. It omits the input path, argv, allowed and
changed paths, output references, timestamps, host details, and private
payload fields. The command performs no writes and never runs an executor.

## Runtime Gate

`runtime-gate check` is the reusable enforcement surface for Boussole and
Compagnonnage runtime contracts:

```bash
speculoos runtime-gate check \
  --task pr-236-runtime-gate-wiring \
  --step verification \
  --mode validation \
  --boussole-profile balanced \
  --compagnon local-command \
  --boussole-evidence .speculoos/evidence/boussole/pr-236-verification.json \
  --require-executor-available \
  --json

# Add these four together when --boussole-evidence is an advisory bundle:
speculoos runtime-gate check \
  --task pr-287-example \
  --step verification \
  --mode validation \
  --boussole-profile balanced \
  --compagnon local-command \
  --boussole-evidence .speculoos/evidence/boussole/pr-287-advisory.json \
  --boussole-evidence-sha256 <bundle-sha256> \
  --boussole-advisory-selection balanced-validation \
  --boussole-advisory-context-digest <context-digest-from-resolve> \
  --boussole-advisory-request-digest <request-digest-from-resolve> \
  --json
```

The command performs no model calls, no executor runs, no route writes, no PR
actions, and no merges. It aggregates `boussole evidence-check`,
`compagnonnage resolve`, and `compagnonnage detect`; for path-based adapters the
availability probe is a PATH lookup only and must not return host-local command
paths.

## Manège Handoff Evidence

`manege handoff` writes one sanitized non-local Compagnon handoff artifact only
after `--confirm-handoff`:

```json
{
  "schema_version": "0.1",
  "kind": "manege_compagnon_handoff_evidence",
  "handoff_id": "cursor",
  "status": "handoff_ready",
  "lane": {
    "id": "docs",
    "task": "pr-246-docs",
    "branch": "speculoos/manege/docs"
  },
  "request": {
    "objective": "Implement the docs lane",
    "context_refs": ["docs/carte-blanche-roadmap.md"],
    "allowed_paths": ["docs"],
    "validations": ["python3 -m unittest tests.test_cli -q"],
    "expected_outputs": ["private transcript reference"]
  },
  "executor_profile": {
    "compagnon": "cursor-composer",
    "mode": "implementation_handoff",
    "adapter_key": "cursor-composer",
    "permission_tier": "agent_handoff"
  },
  "safety_boundary": {
    "evidence_written": true,
    "executor_spawned": false,
    "host_session_spawned": false,
    "shell_command_executed": false,
    "provider_call_performed": false,
    "branch_pushed": false,
    "pull_request_opened": false,
    "merge_performed": false,
    "release_performed": false
  }
}
```

The artifact is evidence for a future operator/runtime adapter, not proof that
Cursor, Codex/OpenClaw, a host shell, or a provider ran. It must not contain
private command strings, host-local paths, raw prompts, transcripts, credentials,
provider payloads, or model output.

## Manège Launch Evidence

`manege launch` consumes one `handoff-<id>.json` artifact and writes a separate
launch authorization artifact only after `--confirm-launch`:

```json
{
  "schema_version": "0.1",
  "kind": "manege_compagnon_launch_evidence",
  "launch_id": "cursor",
  "status": "launch_ready",
  "handoff_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/handoff-cursor.json",
  "handoff_id": "cursor",
  "lane": {
    "id": "docs",
    "task": "pr-247-docs",
    "branch": "speculoos/manege/docs"
  },
  "head_sha": "1111111111111111111111111111111111111111",
  "executor_profile": {
    "compagnon": "cursor-composer",
    "mode": "implementation_handoff",
    "adapter_key": "cursor-composer",
    "permission_tier": "agent_handoff"
  },
  "launch_policy": {
    "runtime_backend": "cursor-composer",
    "launch_authorized": true,
    "operator_action_required": true,
    "external_worker_output_expected": "private_ref_only"
  },
  "safety_boundary": {
    "launch_evidence_written": true,
    "executor_spawned": false,
    "host_session_spawned": false,
    "shell_command_executed": false,
    "provider_call_performed": false,
    "branch_pushed": false,
    "pull_request_opened": false,
    "merge_performed": false,
    "release_performed": false
  }
}
```

The launch gate verifies the handoff kind/status, task, lane, exact head SHA,
Compagnon profile, Boussole profile, non-local `agent_handoff` permission tier,
optional `runtime-gate check`, and optional no-execution adapter availability
before writing evidence. The artifact authorizes an operator/runtime adapter to
begin work; it is not worker output and must not include raw prompts,
transcripts, private host paths, private command strings, credentials, provider
payloads, or model output.

## Role Model Contract and Cursor Catalog Evidence

`.speculoos/role-models.yaml` is the committed role intent: `code_model` and
`fix_model` require Cursor Composer 2.5 standard/non-Fast with `tmux`, while
`review_model` points to `manifest.review_policy.mergeguez_review`. It contains
no provider selector, prompt, credential, or host command.

A role-bound Cursor invocation additionally requires a repo-contained sanitized
JSON evidence file captured with `agent --list-models`. The evidence identifies
an exact dated Cursor CLI build, must be no more than seven days old, includes
the sanitized catalog entries, selects exactly one Composer 2.5 standard entry,
records `fast: false`, and binds both the catalog and selected entry to canonical
SHA-256 digests. Top-level evidence and every catalog entry use strict field
allowlists so prompts, credentials, host paths, raw commands, and provider
payloads cannot be smuggled into committed evidence. Missing, stale, generic,
arbitrary, malformed, digest-mismatched, or Fast evidence blocks execution.
Speculoos does not guess a selector when the current CLI catalog has not proved
one.

Role-bound worker output also requires the confirmed repo-safe
`invoke-<id>.json`, the one-shot private correlation token inherited from the
launched tmux runtime, actual-model attestation from exactly one Cursor
`stream-json` `system/init` event, and the private expected Cursor session id
captured from that runtime. The token digest, task, launch, lane, manifest,
head, backend, role, tmux session, and private-output reference must match
before the init session id is compared. A fixed
`correlation-<invoke-id>.json` artifact is then created with atomic
exclusive-create semantics; its prior existence or a concurrent winner blocks
all replay attempts. The private stream, prompt, token,
session id, host paths, API-key
source, assistant output, raw-event digest, stream digest, and session digest
remain private. Committed evidence retains only the verified requested selector,
expected and actual display names, `session_correlated: true`, the selected
catalog-entry digest, and a digest of the minimal sanitized init projection.
Invalid catalog evidence, malformed stream lines, duplicate or missing init
events, missing or unrelated session identity, and an actual model other than
`Composer 2.5` fail closed.

## Manège Runtime Invocation Evidence

`manege runtime-invoke` consumes one `launch-<id>.json` artifact and can invoke
one operator-local private runtime only after `--confirm-invoke`. The command
can be supplied explicitly with `--operator-command` or generated from a
backend-scoped `--command-profile` such as `cursor-composer` or
`codex-openclaw`. A confirmed role-bound Cursor invocation requires a new
absolute operator-local `--cursor-stream-json` output path outside the runtime workdir, captures exactly one
valid launched `system/init` event, and records its sanitized role,
model-evidence digest, tmux session boundary, and Cursor session-id digest. The committed
`invoke-<id>.json` artifact records the invocation boundary, not the generated
argv, private command, runner path, or transcript:

```json
{
  "schema_version": "0.1",
  "kind": "manege_runtime_invocation_evidence",
  "invoke_id": "cursor",
  "status": "runtime_invoked",
  "launch_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
  "backend": {
    "key": "cursor-composer",
    "source": "runtime_invocation_contract",
    "runtime_policy": "operator_local_private_runtime"
  },
  "role_binding": {
    "role": "code_model",
    "model": {
      "family": "composer-2.5",
      "variant": "standard",
      "fast": false
    },
    "session_backend": "tmux",
    "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  },
  "model_evidence": {
    "ref": ".speculoos/cursor-model-catalog.json",
    "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "catalog_verified": true
  },
  "runtime_correlation": {
    "sha256": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
    "environment": "SPECULOOS_RUNTIME_CORRELATION_TOKEN"
  },
  "session": {
    "backend": "tmux",
    "id": "pr-297-code",
    "status": "started",
    "argv_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    "workdir_sha256": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
    "cursor_session_sha256": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
    "cursor_init_attested": true
  },
  "command_profile": {
    "key": "cursor-composer",
    "backend": "cursor-composer",
    "launcher_contract": "speculoos-runtime-profile-v1",
    "operator_command_source": "command_profile",
    "generated_argv": "not_committed",
    "runner_path": "not_committed"
  },
  "profile_runner_check": {
    "checked": true,
    "available": true,
    "argv_count": 1,
    "runner_name": "speculoos-runtime-profile",
    "resolution": "path_lookup_found",
    "runner_path": "not_committed",
    "raw_runner": "not_committed"
  },
  "operator_command": {
    "ref": "openclaw-private://runtime/speculoos/pr-252/cursor-command",
    "source": "command_profile",
    "profile": "cursor-composer",
    "argv_count": 4,
    "status": "passed",
    "returncode": 0,
    "stdout_bytes": 128,
    "stderr_bytes": 0,
    "stdout_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "stderr_sha256": null,
    "stdout_truncated": false,
    "stderr_truncated": false
  },
  "private_output": {
    "ref": "openclaw-private://sessions/speculoos/pr-252/cursor",
    "role": "worker_transcript_private_ref"
  },
  "changed_files": ["docs/example.md"],
  "private_boundary": {
    "committed_command_material": false,
    "generated_operator_command": "not_committed",
    "profile_runner_path": "not_committed",
    "raw_operator_command": "not_committed",
    "raw_stdout": "not_committed",
    "raw_stderr": "not_committed",
    "transcript": "private_ref_only",
    "host_runtime_details": "operator_local_only"
  },
  "next_evidence": {
    "worker_output_required": true,
    "accepted_by_integration": false
  },
  "safety_boundary": {
    "runtime_invocation_evidence_written": true,
    "session_start_confirmed": true,
    "cursor_init_attested": true,
    "speculoos_operator_command_executed": true,
    "speculoos_provider_call_performed": false,
    "operator_runtime_may_call_provider": true,
    "branch_pushed": false,
    "pull_request_opened": false,
    "merge_performed": false,
    "release_performed": false
  }
}
```

`profile_runner_check` appears when operators pass `--check-profile-runner`
with a command profile. It is a no-execution availability diagnostic only. It
may say whether the runner was found through PATH lookup or an explicit
executable path, but it must not record the raw runner command, resolved host
path, private session details, prompts, transcripts, provider payloads, or model
routes.

The command verifies launch kind/status, task, lane manifest, launch head,
supported runtime backend, adapter contract, private refs, and current lane
cleanliness before invocation. For role-bound Cursor work it also verifies the
committed role contract, exact catalog evidence, Cursor backend, tmux backend,
and safe session id. Confirmed tmux execution creates the named session atomically,
injects a one-shot private correlation token, redirects stream-json to the
caller-selected private path outside the runtime workdir, wraps the private command in a foreground
wall-clock timeout, and waits up to 30 seconds for one valid launched init event.
It records only the token digest, environment name, and launched Cursor session-id
SHA-256 without claiming worker-output completion. A later role-bound worker
must hash its privately supplied expected session id and match that invocation
digest before its stream can count. After invocation, it records
payload changed files and enforces launch `request.allowed_paths`. Raw command
material, stdout, stderr,
prompts, transcripts, host-local paths, credentials, provider payloads, and
model output must stay out of committed evidence. Invocation evidence is still
not worker output admission; the lane needs later `worker-output`/
`runtime-adapter` evidence and `admit-worker` before integration.

## Manège Private Session Reference Evidence

`manege session-ref` records sanitized private session lifecycle evidence for a
profile-backed runtime lane. It can write create, attach, running, complete,
fail, cancel, or timeout state after `--confirm-session-ref`, or list existing
`session-<id>.json` evidence with `--session-action list`. Speculoos does not
create, attach, inspect, cancel, or time out the private host session itself;
the artifact is an operator-local evidence boundary:

```json
{
  "schema_version": "0.1",
  "kind": "manege_private_session_ref_evidence",
  "session_id": "cursor",
  "status": "session_ref_recorded",
  "action": "complete",
  "state": "completed",
  "launch_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
  "backend": {
    "key": "cursor-composer",
    "source": "session_lifecycle_contract",
    "runtime_policy": "operator_local_private_session"
  },
  "command_profile": {
    "key": "cursor-composer",
    "backend": "cursor-composer",
    "launcher_contract": "speculoos-runtime-profile-v1",
    "session_ref_role": "private_runtime_session_ref",
    "generated_argv_committed": false,
    "runner_path_committed": false
  },
  "session": {
    "ref": "openclaw-private://sessions/speculoos/pr-268/cursor",
    "state": "completed",
    "state_source": "operator_local_private_runner",
    "terminal": true,
    "attachable": false,
    "cancel_requested": false,
    "timeout_seconds": 120
  },
  "private_boundary": {
    "session_ref": "private_ref_only",
    "raw_prompts": "not_committed",
    "raw_transcripts": "not_committed",
    "host_paths": "not_committed",
    "provider_payloads": "not_committed",
    "model_routes": "not_committed",
    "raw_runtime_output": "not_committed",
    "host_runtime_details": "operator_local_only"
  },
  "safety_boundary": {
    "session_ref_evidence_written": true,
    "speculoos_runtime_executed": false,
    "speculoos_host_session_spawned": false,
    "speculoos_provider_call_performed": false,
    "branch_pushed": false,
    "pull_request_opened": false,
    "merge_performed": false,
    "release_performed": false
  }
}
```

The session reference must use `openclaw-private://`. Optional
`--previous-session-ref-evidence` checks same-session transitions, requires the
previous evidence to match the current launch evidence/head/backend/profile,
refuses duplicate `create` transitions, and refuses to advance from an
already-terminal state. Failed, cancelled, and timeout states require a safe
`--reason-code`; consumers reject terminal session evidence missing that reason.
`manege admit-worker` may consume a completed
`session-<id>.json` with `--session-ref-evidence`; it blocks failed, cancelled,
or timeout session states and carries completed session lifecycle metadata into
admitted run evidence. `manege report` then surfaces that completed lifecycle
on accepted lanes.

## Manège Worker Output Evidence

`manege worker-output` consumes one `launch-<id>.json` artifact and writes a
separate sanitized worker-output artifact only after
`--confirm-worker-output`:

```json
{
  "schema_version": "0.1",
  "kind": "manege_runtime_worker_output_evidence",
  "worker_id": "cursor",
  "status": "worker_output_ready",
  "result": "completed",
  "launch_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
  "launch_id": "cursor",
  "backend": {
    "key": "cursor-composer",
    "runtime_policy": "external_private_runtime"
  },
  "private_output": {
    "ref": "openclaw-private://sessions/speculoos/pr-248/cursor",
    "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "role": "evidence"
  },
  "runtime_correlation": {
    "invocation_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/invoke-cursor.json",
    "consumption_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/correlation-cursor.json",
    "sha256": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
    "verified": true,
    "consumed": true
  },
  "changed_files": ["docs/example.md"],
  "worker_authority": {
    "worker_output_role": "evidence",
    "merge_authority": "none",
    "publish_authority": "none",
    "review_required_before_integration": true
  },
  "safety_boundary": {
    "worker_output_evidence_written": true,
    "speculoos_executor_spawned": false,
    "speculoos_host_session_spawned": false,
    "speculoos_shell_command_executed": false,
    "speculoos_provider_call_performed": false,
    "branch_pushed": false,
    "pull_request_opened": false,
    "merge_performed": false,
    "release_performed": false
  }
}
```

The command verifies the launch kind/status, task, lane manifest, launch head,
authorized runtime backend, private-ref output contract, optional output digest,
and current lane changed files. Role-bound output additionally requires
`--runtime-invocation-evidence`; it verifies the inherited private token against
the invocation digest and binds the confirmed invocation to the same task,
launch, lane, manifest, head, backend, role, tmux session, and private-output
reference. It splits Manège evidence-file changes from
worker payload changes and enforces launch `request.allowed_paths` against the
payload set.

The accompanying `correlation-<invoke-id>.json` stores only the invocation
reference, worker evidence reference, worker id, token digest, timestamp, and
`atomic_single_use_claim: true`. It is opened with create-exclusive semantics
before worker evidence is written. Existing claims and concurrent races fail
closed; the raw token is never stored. If a later worker write fails, the claim
remains consumed rather than reopening a replay window.

`manege runtime-adapter` uses the same worker-output evidence shape but records
an explicit evidence-only private runtime contract before writing:

```json
{
  "kind": "manege_runtime_worker_output_evidence",
  "worker_id": "codex",
  "backend": {
    "key": "codex-openclaw",
    "source": "runtime_adapter_contract",
    "runtime_policy": "external_private_runtime"
  },
  "runtime_adapter": {
    "key": "codex-openclaw",
    "mode": "evidence_only_private_runtime",
    "input_kind": "manege_compagnon_launch_evidence",
    "output_kind": "manege_runtime_worker_output_evidence",
    "supported_compagnons": ["codex-handoff"],
    "requires_private_output_ref": true,
    "committed_command_material": false,
    "speculoos_executes_backend": false,
    "operator_runtime_required": true
  }
}
```

The private output reference must use `openclaw-private://`; raw transcripts,
prompts, model output, host-local paths, private command strings, credentials,
provider payloads, and model routes must stay out of committed evidence. Neither
`worker-output` nor `runtime-adapter` admits the worker output into run evidence;
that still requires the later `manege admit-worker` gate.

## Manège Worker Registry Evidence

`manege worker-registry` consumes same-lane `launch-<id>.json`,
`session-<id>.json`, `worker-<id>.json`, and optional admitted
`run-<id>.json` artifacts and writes one sanitized
`worker-registry-<id>.json` summary only after `--confirm-registry`:

```json
{
  "schema_version": "0.1",
  "kind": "manege_worker_registry_evidence",
  "registry_id": "retry",
  "status": "registry_ready",
  "task": "pr-271-manege-worker-registry-handoff-gate",
  "lane": {
    "id": "docs",
    "task": "pr-271-manege-worker-registry-handoff-gate",
    "branch": "speculoos/pr-271-manege-worker-registry-handoff-gate"
  },
  "manifest": "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
  "head_sha": "1111111111111111111111111111111111111111",
  "attempts": [
    {
      "label": "cursor",
      "launch_id": "cursor",
      "handoff_id": "cursor",
      "session_id": "cursor",
      "state": "handoff_required",
      "next_action": "handoff-gate",
      "reason_code": "operator_cancelled"
    }
  ],
  "flow": {
    "state": "handoff_required",
    "next_action": "handoff-gate",
    "attempt_count": 1,
    "latest_terminal_reason_code": "operator_cancelled",
    "handoff_gate_allowed": true
  },
  "private_boundary": {
    "session_refs": "private_ref_only",
    "raw_prompts": "not_committed",
    "raw_transcripts": "not_committed",
    "host_paths": "not_committed",
    "provider_payloads": "not_committed",
    "model_routes": "not_committed",
    "raw_runtime_output": "not_committed"
  }
}
```

The registry normalizes one lane's private worker attempts into a single public
task-flow view. `flow.state` may be `active_session`, `handoff_required`,
`admission_ready`, `completed`, or `blocked`. `flow.handoff_gate_allowed` must
only be true when the latest effective state is `handoff_required`. Registry
evidence never commits raw prompts, transcripts, host paths, provider payloads,
model routes, or raw runtime output; it only preserves safe ids, lane
continuity, attempt summaries, private refs, and terminal reason codes needed
for the next public gate.

## Manège Handoff Gate Evidence

`manege handoff-gate` consumes one `worker-registry-<id>.json` plus the lane
manifest and writes a follow-up `handoff-<id>.json` only after
`--confirm-handoff-gate`. It reuses the normal
`manege_compagnon_handoff_evidence` envelope and adds registry continuity:

```json
{
  "schema_version": "0.1",
  "kind": "manege_compagnon_handoff_evidence",
  "handoff_id": "cursor-retry",
  "status": "handoff_ready",
  "task": "pr-271-manege-worker-registry-handoff-gate",
  "manifest": "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
  "head_sha": "1111111111111111111111111111111111111111",
  "worker_registry": {
    "source_worker_registry_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/worker-registry-retry.json",
    "flow_state": "handoff_required",
    "next_action": "handoff-gate",
    "attempt_count": 1,
    "latest_terminal_attempt_label": "cursor",
    "latest_terminal_reason_code": "operator_cancelled"
  },
  "handoff_gate": {
    "source": "worker_registry",
    "allowed": true,
    "required_flow_state": "handoff_required",
    "registry_state": "handoff_required"
  }
}
```

The gate blocks follow-up handoffs when the registry is still `active_session`,
already `admission_ready`, already `completed`, or otherwise not explicitly
`handoff_required`. It also requires the worker registry lane id, branch,
manifest, and recorded lane `HEAD` to match the lane manifest, requires a new
`--handoff-id` that does not reuse an existing launch or handoff id from the
registry, and refuses local-command Compagnons. Like `manege handoff`, it
records intent and compatibility only; it does not launch an executor, shell,
provider call, push, PR, merge, or release.

## Manège Worker Admission Evidence

`manege admit-worker` consumes one `worker-<id>.json` artifact and writes a
normal `manege_lane_run_evidence` artifact only after `--confirm-admission`.
That admitted `run-<id>.json` is the bridge back into `manege report`,
`manege gate`, `manege sequence`, and `manege integrate`:

```json
{
  "schema_version": "0.1",
  "kind": "manege_lane_run_evidence",
  "run_id": "cursor",
  "status": "completed",
  "manifest": "../worktrees/docs/.speculoos/manege/docs/evidence/lane-manifest.json",
  "head_sha": "1111111111111111111111111111111111111111",
  "changed_files": ["docs/example.md"],
  "commands": [],
  "worker_admission": {
    "source_worker_output_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/worker-cursor.json",
    "source_launch_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/launch-cursor.json",
    "worker_id": "cursor",
    "worker_result": "completed",
    "backend": {
      "key": "cursor-composer",
      "runtime_policy": "external_private_runtime"
    },
    "private_output": {
      "ref": "openclaw-private://sessions/speculoos/pr-249/cursor",
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "role": "evidence"
    },
    "session_lifecycle": {
      "source_session_ref_evidence": "../worktrees/docs/.speculoos/manege/docs/evidence/session-cursor.json",
      "session_id": "cursor",
      "state": "completed",
      "terminal": true,
      "ref": "openclaw-private://sessions/speculoos/pr-249/cursor"
    }
  },
  "safety_boundary": {
    "worker_output_admitted": true,
    "executor_spawned": false,
    "host_session_spawned": false,
    "shell_command_executed": false,
    "provider_call_performed": false,
    "branch_pushed": false,
    "pull_request_opened": false,
    "merge_performed": false,
    "release_performed": false
  }
}
```

Admission requires completed `worker_output_ready` evidence, private-ref output,
evidence-only worker authority, supported backend metadata, the original launch
artifact, the lane manifest, an exact lane `HEAD` match, and actual current
changed files matching the worker's recorded payload files. Blocked or cancelled
worker output stays as worker evidence and does not become run evidence.

## Feuilleton

`feuilleton draft` emits a proposed ordered multi-PR episode artifact without
writing it:

```bash
speculoos feuilleton draft \
  --task pr-192-example \
  --objective "Split a larger implementation into verified episodes" \
  --episode "id=validators;task_id=pr-192-validators;base_branch=dev;objective=Add artifact validators;acceptance=valid artifact passes;path=src/speculoos/artifacts.py;validation=python -m unittest tests.test_artifacts -q;strategy=feature_branch;branch=speculoos/pr-192-validators" \
  --episode "id=draft-status;task_id=pr-193-draft-status;base_branch=dev;depends=validators;objective=Add draft and status commands;acceptance=draft emits YAML|status reads it;path=src/speculoos/feuilleton.py;validation=python -m unittest tests.test_feuilleton -q;strategy=feature_branch;branch=speculoos/pr-193-draft-status" \
  --carry-forward "Advance episodes only after explicit later commands." \
  --json
```

`feuilleton status` reads and validates a committed Feuilleton artifact:

```bash
speculoos feuilleton status --task pr-192-example --json
```

`feuilleton critique`, `feuilleton revise`, and `feuilleton ready` add the
no-write readiness loop for ordered episodes:

```bash
speculoos feuilleton critique --task pr-192-example --json
speculoos feuilleton revise \
  --task pr-192-example \
  --episode "id=ready-loop;task_id=pr-194-ready-loop;base_branch=dev;depends=draft-status;objective=Add readiness commands;acceptance=ready reports ready state;path=src/speculoos/feuilleton.py;validation=python -m unittest tests.test_feuilleton -q;strategy=feature_branch;branch=speculoos/pr-194-ready-loop" \
  --carry-forward "Advance remains a later explicit slice." \
  --json
speculoos feuilleton ready --task pr-192-example --json
speculoos feuilleton next --task pr-192-example --json
speculoos feuilleton advance --task pr-192-example --json
speculoos feuilleton advance \
  --task pr-192-example \
  --claim-episode validators \
  --apply \
  --json
speculoos feuilleton advance \
  --task pr-192-example \
  --complete-episode validators \
  --evidence-ref https://github.com/fr-meyer/speculoos/pull/198 \
  --json
speculoos feuilleton advance \
  --task pr-192-example \
  --complete-episode validators \
  --evidence-ref https://github.com/fr-meyer/speculoos/pull/198 \
  --apply \
  --json
```

`critique` reports missing objective, episode fields, dependency order, task/base/head
identity, and run-location weak points. `revise` patches existing episodes by `id` or appends new
episodes from sanitized `--episode id=...;...` inputs, then emits revised
artifact/YAML without writing it. `ready` reports multi-episode readiness and
exits blocked when objective, active episode objective, acceptance criteria,
allowed paths, validation, dependency order, or executable identity is missing.
`next` is read-only and list-order deterministic. It returns one
dependency-satisfied `planned` episode with `task_id`, `base_branch`, and
`head_branch`, or a machine-readable `blocked`/`exhausted` status and reason.
Missing, `pending`, legacy `ready`, or any other unknown episode state reports
`invalid_episode_status` and is never silently treated as `planned`. An
existing `in_progress` episode blocks selection rather than selecting a second
feature.

`advance` emits the current episode, following episode, dependency statuses,
and required evidence. `--claim-episode` applies only `planned -> in_progress`;
`--complete-episode` plus `--evidence-ref` applies only
`in_progress -> completed`. Completion does not implicitly claim the following
episode; callers return to `feuilleton next` and claim it separately. Replaying
the same claim or completion is successful and byte-stable: evidence,
carry-forward entries, and adaptation entries are de-duplicated. `--apply`
requires exactly one claim or completion transition and otherwise fails without
writing. With `--apply`, only the loaded Feuilleton YAML is written. It never creates branches,
opens PRs, changes GitHub/Project/Vibe surfaces, or runs episode validation.

`feuilleton` artifacts require:

- `objective`
- `episodes`
- `carry_forward`
- `adaptation_history`
- `artifacts_to_create`
- `ready_state`

Episodes are ordered by their list position. Each episode has an `id`,
`status`, `objective`, `dependencies`, `acceptance_criteria`, `allowed_paths`,
`validation`, and `run_location`. The only lifecycle values are `planned`,
`in_progress`, `blocked`, `completed`, and `skipped`; at most one episode may be
`in_progress`, and `completed` requires `evidence_refs`. Every `planned` episode
in a ready artifact, and every `in_progress` episode in any artifact, requires
an explicit slug-safe `task_id`, safe `base_branch`, and explicit
`run_location.branch`. Feature strategies (`feature_branch` and `new-worktree`)
must use `base_branch: dev`; its safe Git head branch must differ from that
base and its strategy must be `feature_branch` or `new-worktree`. Branch
validation rejects Git-invalid components such as dot-prefixed names and
`.lock` suffixes. `task_id` and `run_location.branch` values must be unique
across executable or completed episodes. Completed episodes must retain their
safe task, `dev` base, and isolated head bindings, so executed terminal history
cannot reuse identities needed by later execution. A `skipped` episode was
never executed and releases its tentative identity for a later planned episode;
it must not carry `evidence_refs`, which would establish execution. Dependencies
must refer to earlier episode ids. An `in_progress` or `completed` episode may
only depend on terminal (`completed` or `skipped`) episodes; persisted replay
states that violate this fail validation and cannot be advanced.

Compatibility boundary for schema `0.1`: historical `draft` / `not_evaluated`
artifacts with `planned` episodes that omit `task_id` or `base_branch` remain
readable by `artifact validate` and `feuilleton status`, with migration warnings.
They are not ready, selectable, claimable, or completable. The compatibility
exception permits omission only: any supplied task/base binding must be safe,
use `dev`, and keep its head branch distinct from the base. Add explicit episode
identity/head fields, resolve readiness, and set both top-level `status` and
`ready_state.status` to `ready` before `next` or `advance`. `in_progress`
episodes fail closed immediately when identity is missing; this prevents the
compatibility path from becoming an execution bypass.

The Feuilleton readiness and advancement loop remains artifact-bounded and
no-execution. It does not create branches, open follow-up PRs, call models,
push changes, or touch external surfaces.

## Ritournelle Project Initialization

`ritournelle project-init` turns one explicitly ready Fresque and one explicitly
ready Feuilleton into immutable episode task contracts. Raw input arguments may
not contain any `..` component. Both paths must resolve through held no-follow
directory descriptors to regular stage-0 index entries whose blob ids and
descriptor-read bytes exactly match `HEAD`; parent and leaf identities are
rechecked after every read so a symlink swap cannot redirect the source. The
project binding records the full source commit, each Git blob object id, and each
source-byte SHA-256. Fresque task ids and Feuilleton `task_id` values form a one-to-one
binding. Scope, acceptance, validation, dependencies, orchestration, project id,
and project task id must agree. Duplicate bindings, unknown/cyclic dependencies,
unsafe parent, dot, or empty path components, normalized scope or blocked-path
conflicts, non-`dev` delivery, unsafe branches, and a head branch reused by more
than one episode fail before any write.

Each episode produces deterministic UTF-8 YAML at
`.speculoos/task-contracts/<project-id>/<task-id>.yaml`. This dedicated
namespace cannot collide with conventional PR records under `.speculoos/tasks/`.
The contract has this shape:

```yaml
schema_version: '0.1'
kind: ritournelle_task
id: pr-296-example
project_id: project-loop
episode_id: example
status: planned
objective: Build the bounded example.
run_location:
  strategy: new-worktree
  branch: speculoos/pr-296-example
base_branch: dev
branch: speculoos/pr-296-example
acceptance_criteria:
- The example passes.
dependencies:
- episode_id: prerequisite
  task_id: pr-295-prerequisite
scope:
  allowed_paths:
  - src/speculoos/example.py
validation:
- python -m unittest tests.test_example -q
delivery_policy:
  mode: inherit_branch_policy
  policy: feature_to_dev
  target_branch: dev
source:
  head_sha: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  fresque:
    path: .speculoos/fresques/project-loop.yaml
    blob_sha: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
    sha256: cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc
  feuilleton:
    path: .speculoos/feuilletons/project-loop.yaml
    blob_sha: dddddddddddddddddddddddddddddddddddddddd
    sha256: eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee
  fresque_task_id: pr-296-example
  feuilleton_episode_id: example
identity:
  contract_payload_sha256: 0000000000000000000000000000000000000000000000000000000000000000
  task_id: pr-296-example
  base_branch: dev
  head_branch: speculoos/pr-296-example
  source_head_sha: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  dependencies_sha256: 3333333333333333333333333333333333333333333333333333333333333333
  scope_sha256: ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
  validation_sha256: 1111111111111111111111111111111111111111111111111111111111111111
  delivery_policy_sha256: 2222222222222222222222222222222222222222222222222222222222222222
```

The five identity digests are canonical JSON SHA-256 values. The
`contract_payload_sha256` value binds every top-level field except the
self-describing `identity` object, including objective, acceptance criteria,
status, run-location strategy/branch, source paths/digests, dependencies,
scope, validation, and delivery policy. The required `run_location.strategy` is
`feature_branch` or `new-worktree`, and `run_location.branch` must equal the
contract's isolated `branch`. The four focused digests cover the exact `dependencies`, `scope`,
`validation`, and `delivery_policy` values. Dependency entries bind both
Feuilleton episode id and the corresponding task id, so a standalone contract
preserves executable ordering identity. The contract-file digest is
the SHA-256 of the exact deterministic YAML bytes and appears in the project
journal, whose path entries make each namespaced contract discoverable.
`validate_task_contract` revalidates the full immutable identity before a
contract is consumed.

### Parallel task-contract claims (schema 0.2)

The versioned `speculoos.task_contracts` seam extends a contract with:

```yaml
schema_version: '0.2'
dependencies:
- episode_id: prerequisite
  task_id: prerequisite-task
read_paths:
- src/speculoos/artifacts.py
exclusive_write_paths:
- src/speculoos/task_contracts.py
generated_namespaces:
- .speculoos/task-contracts
resource_claims:
- name: task-contract-schema
  mode: exclusive
integration_class: feature_to_dev
```

Normalization sorts and deduplicates path, dependency, namespace, and resource
claims before computing a canonical SHA-256 binding. Supported integration
classes are `feature_to_dev`, `parallel_frontier`, `serial_train`, and
`manual_gate`; resource claims are explicitly `exclusive` or `shared`.
Schema-0.1 contracts remain readable and normalize with empty claims plus the
safe historical `feature_to_dev` default, but expose `migration_required` so a
ready/executable gate can require explicit schema-0.2 claims. Partial schema-0.2
claims fail with an explicit migration error rather than silently receiving
inferred authority. Feuilleton and Ritournelle artifact validation applies the
same claim checks whenever the fields are present.

### Dependency decomposition and ready frontier

`speculoos.decomposition_planner` consumes the normalized schema-0.2 task
contracts and returns a pure `FrontierPlan`. It sorts task ids, validates
unique identities, explains `dependency_pending`, `dependency_failed`,
`unknown_dependency`, and `dependency_cycle` blockers, and retains completed
tasks as evidence rather than silently dropping them. `max_parallel` is a
bounded policy input; tasks beyond it receive a visible `max_parallel` reason.
`serial_train` and explicitly listed serial tasks occupy the frontier alone,
while `manual_gate` tasks remain blocked unless `allow_manual_gate` is
explicitly set. The plan exposes stable graph and plan SHA-256 digests, making
replayed decomposition decisions comparable without dispatching workers or
acquiring leases.

The private project artifact is deterministic JSON at the stable logical path
`git-private:speculoos/ritournelle/<project-id>/journal.json`. Its physical path
is resolved through `git rev-parse --path-format=absolute --git-path`, including
for linked worktrees. It lives outside the worktree in Git-private repository
storage and therefore does not depend on `.gitignore`. Its outer
`kind: ritournelle` envelope carries
the common artifact fields,
the exact source bindings, ordered task-contract paths/digests, and
`ready_state.status: ready`. Its private journal sub-schema is:

```json
{
  "schema_version": "0.1",
  "kind": "ritournelle_private_journal",
  "events": [
    {
      "sequence": 1,
      "event": "project_initialized",
      "plan_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  ]
}
```

Initialization is dry-run by default. The report's `project_plan_sha256` is the
confirmation token for the exact source and ordered task-contract digest set:

```bash
speculoos ritournelle project-init \
  --fresque-file .speculoos/fresques/project-loop.yaml \
  --feuilleton-file .speculoos/feuilletons/project-loop.yaml \
  --json

speculoos ritournelle project-init \
  --fresque-file .speculoos/fresques/project-loop.yaml \
  --feuilleton-file .speculoos/feuilletons/project-loop.yaml \
  --apply \
  --confirm <project_plan_sha256> \
  --json
```

Apply resolves the Git-private journal root and rechecks `HEAD` plus both
source index/descriptor/blob bindings before staging. It repeats the complete gate after staging immediately before output
commit, verifies every output, repeats the apply-state gate, re-verifies every
destination and retained stage inode, and makes one final apply-state check;
drift at any transaction gate rolls back every output created by that apply.
Existing byte-identical outputs are an idempotent replay only when an existing
Git-private journal remains mode `0600`;
any different file, insecure journal mode, symlinked path, stale confirmation,
or stale source blocks the entire preflight. Preflight traverses through held
`O_DIRECTORY|O_NOFOLLOW` parent descriptors and reads each existing leaf with
`O_NOFOLLOW|O_NONBLOCK`, so a raced symlink or FIFO cannot redirect or stall it.
Every output is then staged on its destination filesystem. Staging, atomic
create-if-absent links, final verification, and rollback all resolve names
relative to the same descriptor discipline. The live parent path
must still identify the held directory immediately before creation and final
verification, so replacing a parent with a symlink cannot redirect writes. After
each descriptor read, final verification rechecks that the destination name still
identifies the same regular inode, expected size, and required mode. The
descriptor-relative checks also enforce mode `0600` on every existing or raced
journal inode during preflight, before accepting replay, and again after its final
read. Final apply-state verification also rejects a concurrent source HEAD, index,
or descriptor-byte change after output creation. A
complete destination recheck after that gate rejects a leaf replacement that
interleaves with those final reads instead of reporting modified outputs as
success. The terminal cross-root output check verifies the Git-private journal and every
task contract after the final exact-source pass.
Apply fails closed on platforms without the required directory-descriptor and
no-follow primitives. It rolls back every file whose staged inode was created by
the transaction if any creation or verification fails. This slice writes only the dedicated
`.speculoos/task-contracts/` YAML files and Git-private journal JSON. It does not run
a worker, create a branch, push, open a PR, request review, merge, release, or
perform any external write.

## Ritournelle Reducer Step

`ritournelle step` replays the Git-private append-only journal and performs at most
one typed transition per invocation. Dry-run is the default. The report exposes
`state`, `proposed_transition`, and `step_plan_sha256`; apply requires
`--confirm` with the exact dry-run digest and appends one event without touching
workers, worktrees, branches, publication surfaces, or external systems.

Supported journal events after `project_initialized`:

```json
{
  "sequence": 2,
  "event": "task_selected",
  "task_id": "ritournelle-reducer-v1",
  "episode_id": "ritournelle-reducer",
  "contract_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "base_branch": "dev",
  "head_branch": "speculoos/ritournelle-reducer-v1"
}
```

```json
{
  "sequence": 3,
  "event": "lease_acquired",
  "lease_id": "deadbeef",
  "owner": "openclaw",
  "expires_at": 1700000300,
  "task_id": "ritournelle-reducer-v1"
}
```

Task progression uses `lease_released` followed by an explicit operator-confirmed
`--complete-task` transition; repeated automatic steps alone cannot complete work.
Completion clears the selected task and records its id so the next declared contract
can be selected.
Control and stop events include `pause_set`, `pause_cleared`, `cancel_set`,
`manual_gate_set`, and `manual_gate_cleared`. A `lease_released` event carries the
active lease `owner` coordination label, and normal release requires the caller to
repeat that label. `--lease-owner` is caller-supplied metadata, not an authenticated
identity or authorization boundary; it prevents accidental cross-worker release but
does not protect against a caller that deliberately reuses a visible label.
Every control append still validates immutable project, source, task-contract,
task, branch, and exact base bindings before it may write. Sequence numbers must
remain contiguous from 1, and each event must be legal in the state produced by
its predecessors. Unknown, malformed (including non-object), duplicate, or
out-of-order events fail closed during replay.

Immutable bindings:

- `--project-id` must match the journal envelope `id`.
- the journal's source and ordered task-contract summaries must recompute to the
  `project_initialized.plan_sha256` binding.
- optional `--task-id` must match the currently selected task binding.
- `--base` must remain `dev`, and its exact commit must match the source HEAD
  recorded when the project was initialized.
- task selection and every later step revalidate the selected contract's canonical
  path, exact file-byte SHA-256, schema, task/episode identity, and `dev` plus
  `speculoos/<task-id>` branch bindings; every replayed selected-task field must
  equal the freshly loaded immutable contract summary.

Automatic transitions stop without advancing when the reducer is paused,
cancelled, manually gated, timed out, transition-limited, bound to a stale base,
or blocked by another owner's active lease. Expired leases also stop automatic
advancement until released or replaced by a later episode.

```bash
speculoos ritournelle step \
  --project-id speculoos-autonomous-project-loop \
  --json

speculoos ritournelle step \
  --project-id speculoos-autonomous-project-loop \
  --apply \
  --confirm <step_plan_sha256> \
  --json
```

Apply rewrites only the Git-private journal at
`git-private:speculoos/ritournelle/<project-id>/journal.json`, preserving mode
`0600` and exact prior-byte checks before append. For default-clock lease
acquisition, apply recovers the exact recent dry-run timestamp from the supplied
digest within the bounded lease-confirmation window; the confirmation therefore
continues to bind the precise journal bytes even when dry-run and apply occur in
different seconds.

### Croquis Verification Report Format

`croquis verify` is a future command. Its first implementation should emit a
read-only report that compares an implementation against one ready Croquis
artifact. The report is evidence-oriented and must be safe to commit when saved
by a later explicit writer.

Top-level shape:

```yaml
schema_version: "0.1"
kind: croquis_verification
source_croquis: pr-180-example
implementation_ref:
  pull_request: 184
  head_sha: 0123456789abcdef0123456789abcdef01234567
  merge_commit: null
status: blocked
summary: "Verification is blocked because validation evidence is missing."
acceptance_results:
  - id: acceptance-1
    criterion: "Ready command reports PRêt-à-Coder state."
    status: not_checked
    evidence_ref: null
path_results:
  - path: src/speculoos/croquis.py
    status: touched
    reason: "Path is in allowed_paths."
validation_results:
  - command: "python -m unittest tests.test_croquis -q"
    status: not_run
    exit_code: null
    evidence_ref: null
findings:
  - id: missing-validation-evidence
    severity: blocker
    category: validation
    path: null
    summary: "Validation evidence has not been supplied."
    required_for_pass: true
ready_state:
  status: blocked
  missing:
    - validation_results
```

Allowed verification statuses are `blocked`, `passed`, and `failed`.
Per-item statuses are:

- acceptance results: `passed`, `failed`, or `not_checked`
- path results: `touched`, `untouched`, `unexpected`, or `not_checked`
- validation results: `passed`, `failed`, `not_run`, or `not_checked`
- findings: `blocker`, `warning`, or `info`

Committed verification output must not embed raw stdout, stderr, prompts,
model output, private transcripts, credentials, local SQLite paths, or
host-local paths. Use bounded `evidence_ref` values such as a repo-relative
file, PR review URL, check-run URL, or `openclaw-private://` reference.

## Embranchements

`embranchements` artifacts require:

- `strategy`
- `base_branch`
- `target_branch`
- `worktree_policy`
- `carry_uncommitted`
- `cleanup_policy`
- `release_flow`

Release flow is intentionally strict:

```yaml
release_flow:
  feature_pr_target: dev
  release_pr_target: main
  tag_source: main
  review_unit: pull_request
  worktree_review_unit: false
```

Feature PRs target `dev`; release and promotion PRs target `main`; tags and
releases come from `main`; worktrees are execution isolation, not review units.

## Ritournelle supervisor report

The no-write `ritournelle run` surface emits a bounded supervisor report with
`status`, `stop_reason`, `next_safe_action`, `state`, `selected_task_ids`,
`skipped_conflicts`, and `plan_sha256`. The state records completed and blocked
lanes, attempts, leases, steps, external-call count, elapsed budget, lease
renewals, event ids, and replay history. `external_call_performed` and
`mutation_performed` must remain false for this planning-only surface.
Dispatch planning without an explicit execution result is `pending`, not
successful completion; only supplied `completed` results may authorize a
dependent lane. Task contracts that declare schema `0.2` must include every
parallel-execution claim field. Integration batching treats both exact and
ancestor/descendant path relationships as conflicts, so directory claims are
not bypassed by narrower child-path claims. Production lease ownership remains
fail-closed for foreign owners and expired claims.
The supervisor applies the same ancestor/descendant rule to lane read/write
paths. Dependency-cycle reports identify only cycle members; descendants are
blocked by the cycle without being mislabeled as cycle members. Unknown schema
versions and v0.1 payloads that smuggle v0.2 claims are rejected, and terminal
worker attempts do not continue to consume active admission capacity.
When a task is readmitted after any observed terminal attempt, the planner
advances the attempt number and derives a new lease identity from it; terminal
history therefore cannot silently reuse an earlier execution identity.
Supervisor lanes with an active lease are not ready for selection, including
lanes resumed from a pending or in-progress state. External action keys are
recomputed from repository, project, task, kind, expected head, and payload;
caller-supplied keys that do not match that immutable identity are rejected.
Historical duplicate lease IDs remain blocking evidence even when every
matching attempt is terminal. Serialized supervisor state accepts the same
canonical pair-list form emitted by reports, rejects duplicate task keys, and
rejects terminal tasks that still carry active leases, so restart parsing cannot
silently lose or collapse attempts or active leases. Workboard mappings require globally unique
idempotency identities. Worker admission rejects inconsistent or future running
attempt timestamps, refuses new work when observed capacity already exceeds the
policy, applies the retry budget to historical attempt numbers as well as
caller-reported retry counts, and never re-admits a task after an observed
successful attempt. Failed or cancelled attempts may be retried with a new
monotonic identity. Workboard application recomputes the plan digest before any
writer call, and Workboard observations reject inverted or future running
timestamps. Supervisor state persists lease expiry timestamps and releases expired leases before selecting work; missing or mismatched expiry evidence is rejected. Journal replay binds each action id to exactly one idempotency key. Worker observations with mixed statuses for one task or future terminal timestamps are blocked rather than selected.
Dependency readiness requires successful completion; blocked or unknown
dependencies never authorize a dependent lane. Reservations reject both
write/write and read/write path overlap. Exact-head reconciliation blocks when
the expected, local, or observed head is missing or mismatched rather than
assuming an absent value is safe.

## Parallel path and resource lease ledger

`speculoos.parallel_reservations` reduces explicit acquire, renew, expire,
and release events against one immutable conflict graph and resource policy.
Each lease binds the task's reservation digest, a derived lease id, acquisition
time, and bounded expiry. A replayed event with identical content is a no-op;
reuse of its id with changed content, a stale timestamp, a different graph or
policy, or a different lease id is rejected. Shared resource claims consume
one configured slot; path and exclusive-resource conflicts come from the
pre-execution conflict graph.

Expiry marks a lease stale but **does not free** its path or resource hold.
The worker owner must verify that the old worker stopped before recording a
release with the digest of that canonical stop evidence. The digest records
identity only; it is not proof by itself, and this pure reducer does not inspect
the worker or write the project journal. An adapter must persist and replay the
events in order, validate the referenced stop evidence, and only then admit a
conflicting worker. This lease ledger does not dispatch workers or change task
status.

### Explicit parallel claims in Feuilleton episodes

An episode may declare all five execution claims: `read_paths`,
`exclusive_write_paths`, `generated_namespaces`, `resource_claims`, and
`integration_class`. Project initialization preserves these exact claims in
a schema 0.2 task contract, binds them to the existing source commit and task
identity, and rejects an incomplete or invalid set. Episode `dependencies`
remain episode ids in Feuilleton and become exact episode/task bindings in the
task contract. Episodes without these claims continue to materialize schema
0.1 contracts; parallel planning rejects them until the source supplies
explicit claims. Allowed paths alone never imply write or resource ownership.

### Private parallel reservation journal

`collect_parallel_reservation_step` appends acquire, renew, or expiry events
inside the existing Git-private Ritournelle project journal. It reconstructs
the graph from the exact source-bound schema 0.2 task contracts, replays the
saved events and state digest, and requires the exact dry-run content digest
before its atomic apply. A duplicate event is a no-write replay. The serial
Ritournelle step refuses a project once this parallel journal exists.

Every path in a task's allowed write scope must be covered by an exclusive
write or generated namespace claim. An expired lease keeps its path and
resource hold. Release, worker dispatch, and task advancement remain blocked
until the operational adapter verifies worker stop and admission evidence.

### Durable Workboard launch correlations

The existing private parallel reservation section accepts verified legacy
schema `1` without a binding. A confirmed correlation write uses schema `2`,
which adds an ordered `launch_bindings` list and its
`launch_bindings_sha256`. Legacy events, ledger digest, leases and held or
expired status remain intact. The existing reservation writer validates and
preserves these fields during later acquire, renew and expiry operations.

Each closed binding records the project, task and reservation; the durable
reservation lease separately from the worker-admission lease and attempt;
private intent/run and receipt identity; the raw task-file digest separately
from its normalized contract digest; and the immutable Workboard launch tuple.
The tuple includes requested session, preparation time, saved launch claim
owner/generation, and, after acceptance, acceptance time, optional accepted run,
effective run and accepted session. Current active claim observations are
excluded from this immutable record.

A prepared binding is pending correlation only and may advance to acceptance
with the original prepared tuple unchanged. An accepted binding cannot be
replaced or downgraded. Exact replay leaves journal bytes unchanged. Missing,
malformed, conflicting or stale evidence cannot release or replace the held
reservation. The readback owner uses the same exact-byte journal transaction,
with source/intent/reservation checks at its replacement boundary.

`reconcile_workboard_dispatch` requires an injected operational runs reader.
It does not implement authenticated Gateway transport and does not accept
stored JSON as live authority. Its result explicitly reports correlation only,
no release authorization, no worker-output admission and no redispatch.
Physical owner mapping and authenticated cleanup/fencing remain required.

### Exact-run worker-stop candidate (read-only)

`inspect_worker_stop_candidate` compares one private dispatch receipt, its
accepted Workboard launch readback, and a proposed owner stop claim. The claim
must bind the project, task, card, reservation, lease, attempt, receipt digest,
launch key, run, and session. It also names an owner instance, claim and fence
generations, ordered stop/read times, a stopped session, a released claim, and
no active run or session. Drift or malformed fields fail closed. An incomplete
claim has no candidate digest. A complete claim gets a stable candidate digest
for review, while `release_authorized` remains false.

A `workboard.cards.runs` readback may now contain the saved preparing claim
owner and generation. If present, the proposed owner and claim generation must
match that snapshot, the stop time cannot predate it, and a replacement current
claim cannot stand in for the original launch claim. The snapshot survives
active-claim removal; current claim observations remain separate. Older launches
without the complete pair still report
`immutable_launch_claim_generation_required`. A matching snapshot removes
that correlation blocker, while `trusted_owner_authentication_required` and
`owner_fence_readback_required` remain.

This readback is supplied operational data, not authenticated session-stop/fence
evidence. A caller can construct the proposed claim, so it is not trusted stop
evidence. The worker owner must expose a durable, authenticated exact-run stop/fence record and bind its
claim generation to the accepted launch. A live adapter must verify that
record against the owner at release time and on journal replay. Until then
`collect_parallel_reservation_step` rejects every release event, including
one carrying the candidate digest.


### Bounded autonomy policy envelope

speculoos.policy_envelope validates a schema-0.1 policy with an exact
repository, base_branch of dev, base_head_sha, project_plan_sha256,
allowed_actions, allowed_paths, max_parallel, positive budgets
(max_tasks, max_attempts, max_minutes), expires_at, manual_stop_gates,
model_profile, and executor_profile. Normalized actions, paths, and gates
produce a canonical policy_digest; a supplied digest must match exactly.
Stable promotion, release, deployment, credentials, rulesets, app permissions,
model routes, broad deletion, and destructive cleanup are manual-only actions.

authorize_action reads approval evidence from a trusted approval owner,
current usage from the project journal, and verified action scope for each
proposed mutation. ActionIntent pins an expected source digest, which must
match the trusted reader's digest of the actual action source and paths. Push
and merge scope comes from the exact commit or PR diff. The reader must
classify all effects of the exact source; unknown classes fail closed and
manual-only effects remain blocked under routine action names. It requires
matching policy, source-plan digest, verified dev-head lineage,
unexpired approval, declared action/path/profile, available budgets and
parallel capacity, and no active stop gate. It returns the observed journal
sequence and verified scope digest so the eventual writer can recheck both at
its mutation boundary. The policy payload and this read-only decision never
perform or independently authorize an external write.
