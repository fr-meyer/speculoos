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

- [ ] Implement `speculoos fresque critique`.
- [ ] Implement `speculoos fresque revise`.
- [ ] Implement `speculoos fresque ready`.
- [ ] Store sanitized answers and decisions.
- [ ] Produce readiness blockers and PRêt-à-Coder state.

### Next Slice: Fresque Split

- [ ] Implement `speculoos fresque split`.
- [ ] Produce bounded candidate tasks/PRs from ready Fresque artifacts.
- [ ] Preserve dependencies and accepted constraints.

### Next Slice: Boussole

- [ ] Add `.speculoos/boussole.yaml`.
- [ ] Implement `speculoos boussole list`.
- [ ] Implement `speculoos boussole show`.
- [ ] Implement `speculoos boussole resolve`.
- [ ] Implement a no-secret advisory bridge shape for `model-a-la-carte`.

### Next Slice: Embranchements

- [ ] Implement `speculoos embranchements plan`.
- [ ] Detect existing worktrees.
- [ ] Detect dirty current worktree.
- [ ] Model `current-branch`, `new-branch`, `new-worktree`,
      `existing-worktree`, and `carry-uncommitted-to-new-worktree`.
- [ ] Model feature PRs to `dev` and release/promotion PRs to `main`.
- [ ] Keep absolute host paths out of committed metadata.

### Next Slice: Croquis

- [ ] Add validators for Croquis artifacts.
- [ ] Implement `speculoos croquis draft`.
- [ ] Implement `speculoos croquis critique`.
- [ ] Implement `speculoos croquis revise`.
- [ ] Implement `speculoos croquis ready`.
- [ ] Define `speculoos croquis verify` output format.

### Next Slice: Loupe

- [ ] Add validators for Loupe artifacts.
- [ ] Implement `speculoos loupe draft`.
- [ ] Implement `speculoos loupe run`.
- [ ] Categorize findings by bug, performance, security, clarity, and
      maintainability.
- [ ] Implement selected-Épingle handoff format.

### Next Slice: Feuilleton

- [ ] Add validators for Feuilleton artifacts.
- [ ] Implement `speculoos feuilleton draft`.
- [ ] Implement `speculoos feuilleton critique`.
- [ ] Implement `speculoos feuilleton revise`.
- [ ] Implement `speculoos feuilleton ready`.
- [ ] Implement `speculoos feuilleton advance`.

### Next Slice: Enchaînements and Compagnonnage

- [ ] Add validators for Enchaînement command files.
- [ ] Add validators for Compagnonnage.
- [ ] Define committed Compagnon profile schema.
- [ ] Keep private command details out of committed metadata when needed.
- [ ] Generalize `cockpit-run` evidence capture.
- [ ] Add timeout, permission, shell-policy, and resume metadata.

### Next Slice: Épingles and Fil d'Ariane

- [ ] Define Épingle schema.
- [ ] Add validators for Épingles.
- [ ] Add validators for Fil d'Ariane records.
- [ ] Add severity and category model.
- [ ] Add resolution state.
- [ ] Add selected-fix handoff.
- [ ] Add re-verification result format.
- [ ] Add sanitized Fil d'Ariane evidence links.

### Next Slice: Reprise Commands

- [ ] Implement `speculoos reprise plan`.
- [ ] Implement `speculoos reprise apply`.
- [ ] Implement `speculoos reprise verify`.
- [ ] Implement `speculoos reprise request-review`.
- [ ] Require selected Épingles, explicit apply approval, and fresh exact-head
      review.

### Next Slice: Moulinette Planner

- [ ] Add validators for Moulinette state.
- [ ] Implement `speculoos moulinette plan`.
- [ ] Require ready artifact, Embranchements, Boussole profile, Compagnon
      profile, allowed paths, validation, shell policy, limits, and stop
      conditions.
- [ ] Report planned actions and blockers without executing.

### Next Slice: Moulinette Runner

- [ ] Implement `speculoos moulinette run`.
- [ ] Implement `speculoos moulinette status`.
- [ ] Implement `speculoos moulinette pause`.
- [ ] Implement `speculoos moulinette resume`.
- [ ] Support optional auto-commit only after validation passes.
- [ ] Keep auto-push and auto-merge disabled by default.

## Dogfood Tasks

- [ ] Use the new planning artifacts to reconcile the stale
      `model-a-la-carte` branch.
- [ ] Use the new planning artifacts to onboard `zotero-docai-pipeline` for
      Millefeuille.
- [ ] Record friction and convert only proven gaps into follow-up PRs.
