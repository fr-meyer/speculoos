# Codex Review Lane

Codex may implement, review, and validate bounded Speculoos tasks after the
task is PR-ready and write paths are explicit.

Required behavior:

- keep changes scoped to the current task;
- run the declared validation checks;
- preserve private data boundaries;
- do not merge, release, publish, or create live external effects without an
  explicit approval gate;
- record final evidence in repo metadata and OpenClaw memory notes.
