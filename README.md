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

Non-goals for the first version:

- unattended merges or releases;
- hidden credentials in repository files;
- required dependence on any one project manager or IDE;
- broad non-dry-run write automation.
