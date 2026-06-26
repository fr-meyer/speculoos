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

## Install

The current release is distributed as a GitHub Release and can be installed from
the repository tag with `pipx`:

```bash
pipx install "git+https://github.com/fr-meyer/speculoos.git@v0.5.3"
speculoos --version
```

Speculoos is not published to PyPI yet. See `docs/install.md` for the current
distribution decision and the package-index deferral policy.

## Development

```bash
python -m unittest discover -s tests
PYTHONPATH=src python -m speculoos --version
PYTHONPATH=src python -m speculoos --help
PYTHONPATH=src python -m speculoos actors select --role merge_actor --json
PYTHONPATH=src python -m speculoos auth status --actor user_api --json
PYTHONPATH=src python -m speculoos auth status --actor user_api --broker-status-check --json
PYTHONPATH=src python -m speculoos surface-sync --repo /path/to/repo --sync-github-project --github-project-status "In Progress" --json
PYTHONPATH=src python -m speculoos simplicity-check --repo . --base dev --ponytail-review-file .speculoos/ponytail-review.md --json
PYTHONPATH=src python -m speculoos plancha-status --repo . --json
PYTHONPATH=src python -m speculoos cockpit-plan --task pr-064-example --title "Example cockpit plan" --executor codex --allowed-path src/ --evidence-dir tmp/speculoos/runs/pr-064-example --validation "python3 -m unittest discover -s tests -q" --timeout-seconds 1800 --merge-approval strict-user-api --json
PYTHONPATH=src python -m speculoos cockpit-run --task pr-065-example --executor local-command --command "python3 -m unittest discover -s tests -q" --allowed-path src/ --evidence-dir tmp/speculoos/runs/pr-065-example --timeout-seconds 1800 --json
PYTHONPATH=src python -m speculoos closeout-evidence --task pr-065-example --pr 65 --merge-commit <merge-sha> --merge-evidence tmp/speculoos/merges/pr-065-example/merge.json --run-evidence tmp/speculoos/runs/pr-065-example/run.json --changed-path src/example.py --validation "python -m unittest discover -s tests -q: passed" --project-item <project-item-id> --project-status Done --local-branch-deleted --remote-branch-deleted --json
PYTHONPATH=src python -m speculoos closeout-evidence --task pr-070-metadata-closeout --pr 70 --merge-commit <merge-sha> --merge-evidence tmp/speculoos/merges/pr-070/merge.json --metadata-only --changed-path .speculoos/manifest.yaml --validation "python -m unittest discover -s tests -q: passed" --project-item <project-item-id> --project-status Done --local-branch-deleted --remote-branch-deleted --json
```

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

`closeout-evidence` is the local post-merge aggregation step. It reads existing
merge evidence and bounded executor run evidence, records changed paths,
validations, reviewer state, Project status, and branch cleanup facts, and can
write a local JSON closeout artifact. It performs no remote reads, no Project
writes, and no merge/publish action.

For metadata-only closeout PRs that intentionally have no executor run artifact,
pass `--metadata-only`. Without that explicit flag, missing `--run-evidence`
remains a blocker.
