# PR-148 Tasks: Carte Blanche Product Modes

## This PR

- [x] Add Carte Blanche roadmap.
- [x] Add product spec for Fresque, Croquis, Feuilleton, Loupe,
      Enchaînements, Embranchements, Boussole, Compagnonnage, Fil d'Ariane,
      Épingles, and Moulinette.
- [x] Add implementation plan.
- [x] Add future PR task breakdown.
- [x] Add repo-local `.speculoos` task metadata.
- [x] Add conversational bridge, ownership metadata, and safe conversation
      storage rules.
- [x] Add Embranchements release-flow rule: feature PRs target `dev`;
      release/promotion PRs target `main`.
- [x] Validate Markdown/YAML/JSON and existing tests.

## Landed Groundwork

### PR-149: Publish-Check Gate

- [x] Add `speculoos publish-check`.
- [x] Add repo-local publish policy metadata.
- [x] Check changed-files drift, canonical release-flow wording, publication
      boundary, planning-only overclaim, task id/scope agreement, and scrub
      patterns.

### PR-150: Mergeguez Review-Gate Hardening

- [x] Add first-class `speculoos request-review --reviewer mergeguez`.
- [x] Make `merge-plan` and `merge-execute` fail closed when required
      exact-head `mergeguez_review` evidence is missing, stale, pending,
      failed, fallback-only, or blocking.
- [x] Disable active Pullfrog/CodeRabbit trigger paths.
- [x] Document the cleaner Mergeguez review-output contract.

### PR-151: Initial Artifact Schemas

- [x] Add validators for Fresque artifacts.
- [x] Add validators for orchestration ownership metadata.
- [x] Add validators for structured questions, answers, decisions, and
      ready-state blockers.
- [x] Add validators for sanitized private transcript refs and checksums.
- [x] Add validators for Embranchements release-flow boundaries.
- [x] Document the first artifact schema slice and command examples.

### PR-152: Reprise Planning

- [x] Record Reprise as the explicit one-pass fixer lane fed by selected
      Épingles.
- [x] Clarify that Mergeguez review jobs do not push fix commits.
- [x] Require explicit apply approval and fresh exact-head review after fix
      commits.

### PR-153: PR-152 Closeout Metadata

- [x] Close PR #152 metadata and return repo-local active surfaces to idle.

### PR-154: Closed Roadmap Reconciliation Attempt

- [x] Record that the first roadmap-reconciliation attempt was closed unmerged
      and superseded by later actor-policy work.

### PR-155 through PR-165: Mergeguez Automation Interlude

- [x] Restore user-authored PR creation for `dev` work.
- [x] Make Mergeguez review evidence exact-head and native-review aware.
- [x] Add policy reports for auto-merge and branch cleanup.
- [x] Add policy-gated `dev` auto-merge through `mergeguez[bot]`.
- [x] Add branch cleanup execution after post-merge readback.
- [x] Enable the `feature_to_dev` policy for normal Speculoos `dev` branches
      while keeping `main`/`master`, release, credentials, rulesets, model
      routes, GitHub App permissions, and broad deletion manual-gated.
- [x] Return repo-local metadata to idle after the automation policy landed.

### PR-166: Roadmap Reconciliation

- [x] Reconcile this task breakdown with the real PR #149-#165 sequence.
- [x] Reset the next implementation slots after the completed groundwork and
      automation interlude.
- [x] Keep the next useful work pointed at a real no-write Fresque slice.

## Future Implementation Slices

### Next Slice: Fresque No-Write MVP

- [x] Implement `speculoos fresque draft`.
- [x] Implement `speculoos fresque status`.
- [x] Accept objective, context files, allowed paths, and base branch.
- [x] Emit a no-write Fresque draft artifact.
- [x] Emit structured weak points and questions.
- [x] Include default `conversation_owner: openclaw` and
      `agent_adapter: codex` orchestration metadata.

### Next Slice: Fresque Critique, Revise, Ready

- [x] Implement `speculoos fresque critique`.
- [x] Implement `speculoos fresque revise`.
- [x] Implement `speculoos fresque ready`.
- [x] Store sanitized answers and decisions.
- [x] Produce readiness blockers and PRêt-à-Coder state.

### Next Slice: Fresque Split

- [x] Implement `speculoos fresque split`.
- [x] Produce bounded candidate tasks/PRs from ready Fresque artifacts.
- [x] Preserve dependencies and accepted constraints.

### Next Slice: Boussole

- [x] Add `.speculoos/boussole.yaml`.
- [x] Implement `speculoos boussole list`.
- [x] Implement `speculoos boussole show`.
- [x] Implement `speculoos boussole resolve`.
- [x] Implement a no-secret advisory bridge shape for `model-a-la-carte`.

### Next Slice: Embranchements

- [x] Implement `speculoos embranchements plan`.
- [x] Detect existing worktrees.
- [x] Detect dirty current worktree.
- [x] Model `current-branch`, `new-branch`, `new-worktree`,
      `existing-worktree`, and `carry-uncommitted-to-new-worktree`.
- [x] Model feature PRs to `dev` and release/promotion PRs to `main`.
- [x] Keep absolute host paths out of committed metadata.

### Completed Hygiene Slice: Self-Finalizing Metadata Closeouts

- [x] Add an explicit `self_finalizing_closeout` or `metadata_closeout` state
      for metadata closeout PR task files, so closeout PRs do not remain as
      ordinary `implementation` residue after merge.
- [x] Teach `plancha-status` to report the newest self-finalizing metadata
      closeout as `last_metadata_closeout`, separately from the last functional
      completed task.
- [x] Add a validation/release gate that blocks `dev` -> `main` promotion and
      release prep when merged or branch-cleaned closeout PRs still look like
      ordinary active implementation tasks.
- [x] Backfill or normalize the PR #169/#171/#173/#175/#177 residue before any
      `v0.5.13` release.
- [x] Keep this slice metadata-only/readback-focused; do not change GitHub
      rulesets, credentials, model routes, app permissions, `main`, tags, or
      releases.

### Next Slice: Croquis

- [x] Add validators for Croquis artifacts.
- [x] Implement `speculoos croquis draft`.
- [x] Implement `speculoos croquis status`.
- [x] Implement `speculoos croquis critique`.
- [x] Implement `speculoos croquis revise`.
- [x] Implement `speculoos croquis ready`.
- [x] Define `speculoos croquis verify` output format.

### Next Slice: Loupe

- [x] Add validators for Loupe artifacts.
- [x] Implement `speculoos loupe draft`.
- [x] Implement `speculoos loupe run`.
- [x] Categorize findings by bug, performance, security, clarity, and
      maintainability.
- [x] Implement selected-Épingle handoff format.

### Completed Slice: Feuilleton

- [x] Add validators for Feuilleton artifacts.
- [x] Implement `speculoos feuilleton draft`.
- [x] Implement `speculoos feuilleton status`.
- [x] Implement `speculoos feuilleton critique`.
- [x] Implement `speculoos feuilleton revise`.
- [x] Implement `speculoos feuilleton ready`.
- [x] Implement `speculoos feuilleton advance`.

### Completed Slice: Embranchements, Compagnonnage, and Generalized Evidence

- [x] Add validators for Embranchements artifacts.
- [x] Add read-only Compagnonnage config and profile validation.
- [x] Define committed Compagnon profile schema.
- [x] Keep private command details out of committed metadata when needed.
- [x] Add timeout, permission-tier, and shell-policy metadata.
- [x] Generalize `cockpit-run` evidence capture with immutable per-attempt
      records and a backward-compatible latest view.
- [x] Add validated fresh-rerun resume metadata for future executor adapters.
- [x] Ingest private run evidence into a sanitized Fil d'Ariane trail.
- [x] Verify immutable run evidence against one compatible Compagnon profile
      and workflow mode.

### Completed Slice: Épingles and Fil d'Ariane Status

- [x] Define Épingle schema.
- [x] Add validators for Épingles.
- [x] Add validators for Fil d'Ariane records.
- [x] Add severity and category model.
- [x] Add resolution state.
- [x] Add selected-fix handoff.
- [x] Add re-verification result format.
- [x] Add sanitized Fil d'Ariane evidence links.

### Next Slice: Reprise Commands

- [x] Implement `speculoos reprise plan`.
- [x] Implement guarded no-write `speculoos reprise apply`.
- [x] Implement `speculoos reprise verify`.
- [x] Implement `speculoos reprise request-review`.
- [x] Require selected Épingles, explicit apply approval, and fresh exact-head
      review.

### Next Slice: Moulinette Planner

- [x] Add validators for Moulinette state.
- [x] Implement `speculoos moulinette plan`.
- [x] Require ready artifact, Embranchements, Boussole profile, Compagnon
      profile, allowed paths, validation, shell policy, limits, and stop
      conditions.
- [x] Report planned actions and blockers without executing.

### Next Slice: Moulinette Runner

- [x] Implement `speculoos moulinette run`.
- [x] Implement `speculoos moulinette status`.
- [x] Implement `speculoos moulinette pause`.
- [x] Implement `speculoos moulinette resume`.
- [ ] Support optional auto-commit only after validation passes.
- [x] Keep auto-push and auto-merge disabled by default.

### Completed Slice: Platform And Product No-Write Planners

- [x] Implement `speculoos tourniquet plan` for webhook/event, idempotency,
      duplicate-run, policy, and budget-counter schemas.
- [x] Implement `speculoos le-commis plan` for approval-gated GitHub App
      identity, permissions, SecretRef, forced-bridge, and dogfood planning.
- [x] Implement `speculoos ruleset plan` for dry-run GitHub ruleset and branch
      protection proposals.
- [x] Implement `speculoos enchainements plan` for reusable workflow-command
      file layout, arguments, steps, and safety policy.
- [x] Implement `speculoos manege plan` for parallel lane, worktree, evidence,
      conflict-policy, budget, and merge-sequencing proposals.
- [x] Keep all of these commands no-write: no live webhook, no GitHub App
      setup, no ruleset writes, no worktree creation, no executor spawn, no
      push, no merge, no release, no secret, and no model-route mutation.

## Remaining Speculoos Work

- [ ] Add live Tourniquet durable queue, webhook ingress, policy engine, budget
      ledger, and worker claim handling after no-write dogfood.
- [ ] Create/install/configure Le Commis only after explicit approval, app
      identity decisions, host-held SecretRefs, webhook secret handling, and
      forced-bridge command dogfood.
- [ ] Compare/apply GitHub rulesets only through an approved admin lane with
      live readback and rollback evidence.
- [ ] Add richer Plancha/Vibe cockpit views for artifact comments,
      assignments, timelines, execution history, and collaboration.
- [ ] Package a future release after the merged closeout, review, Moulinette,
      and planner slices have stable dogfood evidence.

## Dogfood Tasks

- [x] Run no-write Embranchements, Boussole, and Compagnonnage planning
      readback against the stale `model-a-la-carte` PR #40 branch.
- [x] Publish or otherwise reconcile the validated `model-a-la-carte` PR #40
      container diff through a host-clone sync or API commit/tree path with a
      remote-head lease check.
- [x] Run no-write Croquis and Feuilleton onboarding readback against
      `zotero-docai-pipeline` for Millefeuille.
- [x] Land an actual `zotero-docai-pipeline` Speculoos metadata bootstrap PR
      if Franck wants committed downstream metadata there.
- [x] Record friction and convert only proven Speculoos gaps into follow-up
      PRs.
