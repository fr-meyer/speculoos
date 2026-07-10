# PR-148 Plan: Carte Blanche Product Modes

## Scope

This PR prepares the implementation blueprint for the next Speculoos feature
train. It does not implement new commands.

Write scope:

- `docs/carte-blanche-roadmap.md`
- `specs/pr-148-carte-blanche-product-modes/spec.md`
- `specs/pr-148-carte-blanche-product-modes/plan.md`
- `specs/pr-148-carte-blanche-product-modes/tasks.md`
- `.speculoos/tasks/pr-148-carte-blanche-product-modes.yaml`
- minimal `.speculoos` active-task metadata

## Implementation Strategy

### Slice 1: Planning Packet

Create a roadmap, spec, plan, and task list.

Validation:

- Markdown files are readable and scoped.
- YAML and JSON metadata parse.
- Public PR-148 artifacts avoid direct competitor-reference wording.
- `git diff --check` passes.
- Existing tests still pass.

### Slice 2: Artifact Schemas

Future PR. Add schema and parser support for:

- Fresque
- orchestration ownership metadata
- structured questions and answers
- safe conversation evidence refs
- Croquis
- Feuilleton
- Loupe
- Enchaînements
- Embranchements
- Boussole
- Compagnonnage
- Épingles
- Fil d'Ariane
- Moulinette

The first implementation should be read-only validation:

```bash
speculoos artifact validate --kind fresque --file .speculoos/fresques/example.yaml
speculoos boussole resolve --profile balanced --step planning --dry-run
speculoos embranchements plan --strategy new-worktree --dry-run
```

### Slice 3: Fresque Draft/Critique/Revise/Ready

Future PRs. Add no-write commands that produce proposal artifacts.

Initial behavior:

- inspect repo status and existing `.speculoos`
- accept broad objective and optional context refs
- generate a Fresque artifact draft
- emit weak points and questions
- consume answer files or stdin for revisions
- report readiness and split candidate tickets

The conversational part should be owned by OpenClaw or another wrapper at
first. The CLI should emit structured questions and accept structured answers.
The default metadata for the first lane should be:

```yaml
orchestration:
  workflow_owner: speculoos
  conversation_owner: openclaw
  agent_adapter: codex
  model_profile: boussole/planning
```

Raw conversation transcripts must stay outside the repo. The Fresque artifact
may store sanitized question ids, answer summaries, decisions, assumptions,
risks, ready-state blockers, and a private transcript reference plus checksum
when raw evidence is intentionally retained.

### Slice 4: Boussole

Future PR. Add `.speculoos/boussole.yaml` support.

Profile resolution should support:

- static profile
- custom profile override
- single-model override
- advisory mode that shells out to or consumes output from `model-a-la-carte`

Do not store API keys, provider dashboard IDs, private auth profiles, or secret
route details.

### Slice 5: Embranchements

Future PR. Add read-only planning for run locations.

The first useful commands should:

- detect current branch and worktree cleanliness
- list existing git worktrees
- determine if a branch is already checked out elsewhere
- plan a new worktree path without creating it
- require explicit `--apply` for creation
- keep absolute paths out of committed metadata
- model the release-flow default: feature PRs target `dev`, while only
  release/promotion PRs target `main`

### Slice 6: Croquis and Loupe

Croquis is landing in bounded no-write PRs; Loupe remains a future PR. Add
bounded non-autonomous modes:

- Croquis for single-PR implementation planning
- Loupe for review findings and selected-fix handoff

These should work before Feuilleton and Moulinette, because they define the
smallest useful artifact shape.

### Slice 7: Feuilleton

Future PR. Add episode splitting and advancement after Croquis and Loupe
artifacts are stable.

This should preserve carry-forward decisions and update later episodes when
implementation discoveries change scope.

### Slice 8: Compagnonnage

Future PR. Generalize `cockpit-run` beyond a single `local-command` adapter.

The registry should include:

- Compagnon id
- private adapter key when needed
- compatible modes
- Boussole profile support
- permissions
- shell policy
- timeout
- evidence capture
- resume metadata

### Slice 9: Épingles and Fil d'Ariane

Future PR. Add a normalized finding/comment model and evidence trail for:

- Croquis verification
- Loupe findings
- Moulinette fix tracking
- closeout evidence

Épingle state model:

- `open`
- `selected-for-fix`
- `fixed-pending-verify`
- `resolved`
- `outdated`
- `accepted-risk`

### Slice 10: Moulinette Planning and Execution

Future PRs. Add Moulinette planning before Moulinette running.

`moulinette plan` must report all intended actions and blockers.
`moulinette run` must require:

- ready artifact
- Boussole profile
- Compagnon profile
- Embranchements strategy
- allowed paths
- validation commands
- shell policy
- max iterations
- max parallelism
- timeout
- budget policy
- stop conditions

No auto-push or auto-merge should exist by default.

## Dogfood Order

0. Tighten metadata closeout before release work: add an explicit
   self-finalizing metadata-closeout state, make Plancha readback expose the
   newest closeout as `last_metadata_closeout`, and block release/promotion
   gates when merged closeout PRs still look like ordinary implementation
   tasks.
1. Run the new Fresque/Croquis artifacts on Model a la Carte stale-branch
   recovery.
2. Run the repo-onboarding flow on `zotero-docai-pipeline` for Millefeuille.
3. Use the friction from those two real targets to prioritize command
   implementation.

## Release Strategy

- Do not release for this planning packet alone unless Franck explicitly asks.
- Cut the next release only after a concrete command slice lands and passes a
  real dogfood loop.
- Do not cut `v0.5.13` while metadata closeout PR task files still self-report
  as ordinary `implementation` residue after they have merged and their branches
  have been cleaned up.

## Risks

- Building automation before artifacts are stable will create brittle loops.
- Storing too much model/executor output in repo metadata will leak private
  context.
- Storing raw conversation in repo metadata will leak private context and make
  chat history the wrong source of truth.
- Worktree cleanup can be destructive if it is not planned and exact.
- Per-step model selection can become provider-specific unless Boussole stays
  route-alias based.
- Parallel execution can create merge conflicts unless dependency and path
- Metadata closeout can create infinite follow-up closeouts unless closeout PR
  task files have an explicit self-finalizing terminal state.
  conflict sets are explicit.
- French display names can confuse CLI usage unless ASCII slugs are documented
  consistently.

## Validation Plan

For this PR:

```bash
.venv/bin/python - <<'PY'
import json, pathlib, yaml
for path in pathlib.Path('.speculoos').rglob('*.yaml'):
    yaml.safe_load(path.read_text())
for path in pathlib.Path('.speculoos').rglob('*.json'):
    json.loads(path.read_text())
PY
.venv/bin/python -m compileall src tests
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -q
rg -i "t[r]aycer(-parity)?" docs specs .speculoos src tests
speculoos validate --repo . --task pr-148-carte-blanche-product-modes \
  --validation ".venv/bin/python -m compileall src tests" \
  --validation "PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -q" \
  --validation "git diff --check"
git diff --check
```

The `rg` command above is expected to return no matches before publication.
