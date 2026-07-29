# Composer 2.5 attestation and worker boundary

`speculoos.composer_attestation` is a provider-free policy boundary. It
requires an explicit `composer-2.5` selector, profile, model, runtime identity,
exact head SHA, and exact repair-scope digest before a worker envelope can be
built.

The envelope exposes only read/edit capabilities and binds finding IDs and
allowed repository-relative paths. Prompts are bounded and secret-like
material is rejected. Worker receipts must repeat the exact head, scope, and
envelope digests; changed files are checked against the allowed path roots.

Commit, push, merge, branch deletion, review request, and scope expansion are
always denied. A valid receipt is evidence for a later guarded orchestrator,
not permission to publish or invoke a live provider.
