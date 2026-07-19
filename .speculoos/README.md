# Speculoos Metadata

This directory records repo-local workflow state for the Speculoos CLI project.

Private run logs, credentials, local Vibe state, and executor artifacts do not
belong here. Keep those in private OpenClaw runtime storage unless a later PR
adds a sanitized, explicit committed artifact format.

Task delivery intent is structured under `delivery_policy`. Normal tasks use
`mode: inherit_branch_policy`; an intentional review-only stop uses
`mode: stop_after_review` with a reason. See `docs/actor-policy.md`.
