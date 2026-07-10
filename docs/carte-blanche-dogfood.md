# Carte Blanche Dogfood

This note records no-write Carte Blanche dogfood runs against downstream repos.
It is evidence for planning surfaces only; it is not release, promotion,
runtime-route, credential, or GitHub ruleset evidence.

## 2026-07-10 No-Write Readback

### `model-a-la-carte` PR #40

Goal: use the new planning surfaces on the stale branch recovery blocker
without publishing or mutating the downstream repo.

Commands exercised:

- `speculoos embranchements plan`
- `speculoos boussole resolve --advisory`
- `speculoos compagnonnage resolve`

Readback:

- Embranchements modeled the current feature branch for a feature PR to `dev`.
- The planner correctly reported a dirty current worktree with 8 changed entries
  and 3 known worktrees.
- The plan preserved the existing dirty container diff and did not create a
  branch, worktree, commit, push, or merge.
- Boussole emitted a no-secret `model-a-la-carte` advisory request shape for
  planning, with writes disabled.
- Compagnonnage resolved `codex-handoff` for implementation handoff with
  `writes=false`, `runs_commands=false`, and no private command material.

Remaining downstream work:

- Publish or otherwise reconcile the validated container diff for PR #40 through
  a host-clone sync or API commit/tree path with a remote-head lease check.
- Refresh PR #40 metadata and review evidence after the branch actually moves.

### `zotero-docai-pipeline` / Millefeuille

Goal: test whether Croquis and Feuilleton can express a safe first Speculoos
onboarding for Millefeuille/OpenKB/Zotero work.

Commands exercised:

- `speculoos croquis draft`
- `speculoos feuilleton draft`

Readback:

- The target repo was clean on `dev` and had no committed `.speculoos` metadata.
- Croquis produced a no-write bootstrap PR sketch for minimal Speculoos metadata.
- The sketch blocked runtime package code, tests, and provider configuration from
  the first bootstrap slice.
- Feuilleton produced a three-episode onboarding sequence:
  metadata bootstrap, Millefeuille artifact templates, then one no-live-ingest
  OpenKB/Zotero handoff plan.
- Carry-forward constraints explicitly keep Zotero keys, PageIndex/Mistral
  routes, provider credentials, and live ingest behavior out of onboarding.

Remaining downstream work:

- Open a real `zotero-docai-pipeline` bootstrap PR if/when Franck wants that repo
  to adopt committed Speculoos metadata.
- Keep the first PR metadata-only; use later PRs for Millefeuille artifact
  templates and real OpenKB/Zotero maintenance plans.

## Friction

- Repos that do not yet carry `.speculoos/boussole.yaml` or
  `.speculoos/compagnonnage.yaml` need explicit profile file selection for
  read-only dogfood. A future onboarding helper could copy or propose minimal
  profile files as part of the bootstrap plan.
- No blocking Speculoos product gap was found in these no-write runs.
