# Plan — Ritournelle replay-safe single-transition reducer

1. Reconcile the Feuilleton and Fresque queue to record merged ritournelle-project-init
   evidence, replace remaining planned PR-predictive identities with semantic
   slug-safe task ids and branches, and extend actor/publish validation to accept
   only the exact declared semantic identities.
2. Add repo-local task, Croquis, and spec packet metadata for `ritournelle-reducer-v1`.
3. Implement journal replay, reducer state, stop gates, and one-transition step
   planning plus confirmed Git-private journal append in `src/speculoos/ritournelle.py`.
4. Wire `speculoos ritournelle step` CLI flags and JSON reporting in `src/speculoos/cli.py`.
5. Add focused replay, stop-condition, binding, malformed-journal, and CLI tests.
6. Document reducer journal events, command usage, and roadmap status.
7. Run focused tests, Ruff on changed files, compileall, and `git diff --check`.
