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

## Future Implementation Slices

### PR-149: Artifact Schemas

- [ ] Add validators for Fresque artifacts.
- [ ] Add validators for orchestration ownership metadata.
- [ ] Add validators for structured questions, answers, decisions, and
      ready-state blockers.
- [ ] Add validators for sanitized private transcript refs and checksums.
- [ ] Add validators for Croquis artifacts.
- [ ] Add validators for Feuilleton artifacts.
- [ ] Add validators for Loupe artifacts.
- [ ] Add validators for Enchaînement command files.
- [ ] Add validators for Boussole profiles.
- [ ] Add validators for Embranchements.
- [ ] Add validators for Compagnonnage.
- [ ] Add validators for Épingles.
- [ ] Add validators for Fil d'Ariane records.
- [ ] Add validators for Moulinette state.

### PR-150: Fresque Draft

- [ ] Implement `speculoos fresque draft`.
- [ ] Accept objective, context files, allowed paths, and base branch.
- [ ] Emit a no-write Fresque draft artifact.
- [ ] Emit structured weak points and questions.
- [ ] Include default `conversation_owner: openclaw` and
      `agent_adapter: codex` orchestration metadata.

### PR-151: Fresque Critique, Revise, Ready, Split

- [ ] Implement `speculoos fresque critique`.
- [ ] Implement `speculoos fresque revise`.
- [ ] Implement `speculoos fresque ready`.
- [ ] Implement `speculoos fresque split`.
- [ ] Produce bounded candidate tasks/PRs.

### PR-152: Boussole

- [ ] Add `.speculoos/boussole.yaml`.
- [ ] Implement `speculoos boussole list`.
- [ ] Implement `speculoos boussole show`.
- [ ] Implement `speculoos boussole resolve`.
- [ ] Implement a no-secret advisory bridge shape for `model-a-la-carte`.

### PR-153: Embranchements

- [ ] Implement `speculoos embranchements plan`.
- [ ] Detect existing worktrees.
- [ ] Detect dirty current worktree.
- [ ] Model `current-branch`, `new-branch`, `new-worktree`,
      `existing-worktree`, and `carry-uncommitted-to-new-worktree`.
- [ ] Model feature PRs to `dev` and release/promotion PRs to `main`.
- [ ] Keep absolute host paths out of committed metadata.

### PR-154: Croquis

- [ ] Implement `speculoos croquis draft`.
- [ ] Implement `speculoos croquis critique`.
- [ ] Implement `speculoos croquis revise`.
- [ ] Implement `speculoos croquis ready`.
- [ ] Define `speculoos croquis verify` output format.

### PR-155: Loupe

- [ ] Implement `speculoos loupe draft`.
- [ ] Implement `speculoos loupe run`.
- [ ] Categorize findings by bug, performance, security, clarity, and
      maintainability.
- [ ] Implement selected-Épingle handoff format.

### PR-156: Feuilleton

- [ ] Implement `speculoos feuilleton draft`.
- [ ] Implement `speculoos feuilleton critique`.
- [ ] Implement `speculoos feuilleton revise`.
- [ ] Implement `speculoos feuilleton ready`.
- [ ] Implement `speculoos feuilleton advance`.

### PR-157: Compagnonnage

- [ ] Define committed Compagnon profile schema.
- [ ] Keep private command details out of committed metadata when needed.
- [ ] Generalize `cockpit-run` evidence capture.
- [ ] Add timeout, permission, shell-policy, and resume metadata.

### PR-158: Épingles and Fil d'Ariane

- [ ] Define Épingle schema.
- [ ] Add severity and category model.
- [ ] Add resolution state.
- [ ] Add selected-fix handoff.
- [ ] Add re-verification result format.
- [ ] Add sanitized Fil d'Ariane evidence links.

### PR-159: Moulinette Planner

- [ ] Implement `speculoos moulinette plan`.
- [ ] Require ready artifact, Embranchements, Boussole profile, Compagnon
      profile, allowed paths, validation, shell policy, limits, and stop
      conditions.
- [ ] Report planned actions and blockers without executing.

### PR-160: Moulinette Runner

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
