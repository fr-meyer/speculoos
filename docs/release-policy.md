# Release Policy

Speculoos uses Semantic Versioning, even before `1.0`.

## Branches

- `main` is the stable release branch and repository default branch.
- `dev` is the integration branch.
- Feature branches target `dev`.
- Releases are promotion PRs from `dev` to `main`.
- Feature PRs that change public Speculoos surfaces should land matching
  user-facing docs updates, or explicitly record a reviewed no-doc-impact
  rationale in task metadata and the PR packet.

## Tags and Releases

- Release tags use annotated Git tags: `vMAJOR.MINOR.PATCH`.
- GitHub Releases attach release notes and validation evidence.
- The release tag should target the promotion commit on `main`.
- Post-release metadata updates may follow the tag, but must not move the tag.

## Post-Publication Evidence Gate

After a GitHub Release is published through the approved broker lane, release
closeout must refresh the stable branch and tag view through the broker before
recording final metadata:

```bash
mergeguez sync-branch speculoos main --json
speculoos release-evidence --repo . --release-tag <tag> --expected-target <main-merge-sha> --json
```

The closeout task should normally record both broker and local evidence. If a
private clone still cannot refresh the tag, `release-evidence` can call the
approved broker explicitly with `--broker-command` / `--broker-repo`. The
broker path is hard-wired to the broker release dry-run and passes only when the
tag and GitHub Release already exist and the tag target plus stable branch
match the full `--expected-target` SHA. It never creates or moves release state.

Broker-only evidence must remain honest: it records the live target and release
URL, names `broker` as its source, and leaves `tag_object_sha` null because no
matching local annotated tag object supports the live target. Malformed,
failed, absent, or mismatched broker evidence blocks closeout.

## Pre-1.0 Discipline

- Patch version changes are compatible fixes and documentation corrections.
- Minor version changes add meaningful command or metadata behavior.
- Breaking changes are allowed before `1.0`, but must be explicit in release
  notes.
- Do not use a minor bump only for release packaging, closeout metadata, docs,
  tracking hygiene, or no-write proposal/planner surfaces.
- After `v0.6.0`, patch releases may package compatible runtime-profile
  ergonomics and diagnostics. The next minor Manège boundary should be private
  session lifecycle refs, not broader runtime execution: create/list/attach
  session refs, sanitized session state, timeout/cancel semantics, and
  report/admit evidence for completed, failed, or canceled sessions.

Planned early milestones:

- `v0.1.0`: first installable CLI with `status`, `preflight`, and `validate`.
- `v0.2.0`: dry-run workflow planners and actor profile selection.
- `v0.3.0`: user_api merge dry-run lane and review evidence model.
- `v1.0.0`: self-dogfooding release after repeated use on Speculoos and at
  least two other repositories.

Do not publish a package, tag, or GitHub Release from a charter-only or
metadata-only PR.
