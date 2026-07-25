# Specification

The repository already defines a commit identity contract: feature commits use
Franck's configured GitHub noreply author and include the required
`mergeguez[bot]` co-author trailer. Validation checks this history, but the
policy-gated merge planner did not consume the result before auto-merge.

This change makes merge planning include the existing identity checks and
block on any identity-history failure. It does not invent a second identity
rule, rewrite merged history, or change the broker's actor policy.
