# Le Commis And Tourniquet Bootstrap

This page describes the code-only bootstrap for Le Commis GitHub App identity and
Tourniquet webhook/queue admission. It does not create the GitHub App, store
secrets, install services, expose a public endpoint, call a model, publish a PR
review, or mutate GitHub settings.

## Commands

Generate the Le Commis bootstrap packet:

```bash
speculoos le-commis bootstrap \
  --repo . \
  --repo-slug fr-meyer/speculoos \
  --github-repo fr-meyer/speculoos \
  --dogfood-repo fr-meyer/speculoos \
  --webhook-url https://example.invalid/speculoos/tourniquet/github/webhook \
  --callback-url https://example.invalid/speculoos/le-commis/manifest/callback \
  --json
```

Generate the Tourniquet-only webhook/worker packet:

```bash
speculoos tourniquet bootstrap \
  --repo . \
  --repo-slug fr-meyer/speculoos \
  --webhook-url https://example.invalid/speculoos/tourniquet/github/webhook \
  --json
```

Both commands intentionally return `blocked` until the manual App, endpoint,
and SecretRef actions are complete.

## Configure reference names

The examples use placeholder names under `secretref:example/speculoos/le-commis/`.
Before regenerating a plan for an existing installation, supply its reference
names through the command line or the private process environment. Each option
takes precedence over its environment variable. An unset pair uses the example.
An empty or invalid override blocks the check and leaves that field blank.

| Option | Environment variable |
| --- | --- |
| `--app-id-secret-ref` | `SPECULOOS_LE_COMMIS_APP_ID_SECRET_REF` |
| `--installation-id-secret-ref` | `SPECULOOS_LE_COMMIS_INSTALLATION_ID_SECRET_REF` |
| `--private-key-secret-ref` | `SPECULOOS_LE_COMMIS_PRIVATE_KEY_SECRET_REF` |
| `--webhook-secret-ref` | `SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_REF` |

`le-commis bootstrap` reads all four settings. `tourniquet bootstrap` reads
only the webhook setting and keeps example names for the other entries in
the shared environment template. Neither command loads a local `.env` file
or retrieves secret values.

Pass reference names only. Generated plans and environment templates include
the selected names. Keep configured output out of Git and public logs.
The receiver reads the actual webhook secret separately at runtime, for
example from the file named by `SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_FILE`.

## Bootstrap Output

`le-commis bootstrap` emits:

- a config schema for the combined GitHub App and Tourniquet service config
- a GitHub App manifest draft with default permissions and webhook events
- required SecretRef names for App ID, installation ID, private key PEM, and
  webhook secret
- forced-bridge command contracts for PR authorship/update and review enqueue
- systemd unit templates for the webhook receiver and dry-run worker. These
  use real `speculoos tourniquet receiver` and `speculoos tourniquet worker`
  commands, but must not be installed until the endpoint and SecretRefs exist.
- a dry-run worker plan with idempotency, duplicate-run, policy, and budget
  checks
- a manual action list

`tourniquet bootstrap` emits the webhook verification contract, dry-run queue
and worker plan, service templates, and manual actions needed before live use.

## Dry-Run Runtime

`speculoos tourniquet receiver` verifies `X-Hub-Signature-256` before parsing a
payload. In bounded dry-run mode it can read a single payload file and enqueue a
sanitized job envelope:

```bash
SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_FILE=/run/secrets/speculoos-tourniquet-webhook-secret \
speculoos tourniquet receiver \
  --queue-root /var/lib/speculoos-tourniquet/queue \
  --payload-file payload.json \
  --signature 'sha256=...' \
  --event issue_comment \
  --delivery '<github-delivery-id>' \
  --json
```

The persisted envelope records repository, installation, PR/head, event, delivery
and idempotency metadata. It does not store raw webhook payloads or comment
bodies.

`speculoos tourniquet worker` processes those queue files only in `dry-run`
mode:

```bash
speculoos tourniquet worker \
  --queue-root /var/lib/speculoos-tourniquet/queue \
  --mode dry-run \
  --once \
  --json
```

The dry-run worker writes queue state only. It does not call models, publish PR
reviews, mutate GitHub, or spend provider budget.

Runtime config is loaded as YAML. JSON object syntax is accepted because it is
valid YAML, but service files and tests use `.yaml` for clarity. The operator
kill-switch environment variable
`SPECULOOS_TOURNIQUET_KILL_SWITCH=true` takes precedence over config-file
settings so ingress and worker claims can be stopped without editing the
service config. Queue retention is intentionally limited to terminal
`completed` and `failed` job files; `queued` and `claimed` jobs are preserved
even when a config includes retention values for those states.

## GitHub App Manifest Draft

The generated manifest uses GitHub's manifest-flow shape:

```json
{
  "name": "Le Commis",
  "url": "https://github.com/fr-meyer/speculoos",
  "redirect_url": "https://example.invalid/speculoos/le-commis/manifest/callback",
  "hook_attributes": {
    "url": "https://example.invalid/speculoos/tourniquet/github/webhook",
    "active": false
  },
  "public": false,
  "default_permissions": {
    "metadata": "read",
    "contents": "write",
    "pull_requests": "write",
    "issues": "write",
    "checks": "read"
  },
  "default_events": [
    "issue_comment",
    "pull_request",
    "pull_request_review_comment",
    "check_suite"
  ]
}
```

The placeholder URLs must be replaced before App registration or webhook
delivery. Leave `hook_attributes.active` false until the receiver host and
SecretRefs exist.

## Webhook Verification

Tourniquet verifies GitHub webhook payloads with `X-Hub-Signature-256` and
HMAC-SHA256 over the raw request body before enqueueing any event. The verifier
is implemented in `speculoos.webhooks` and covered by tests.

## Manual Actions

The manual gate starts after the bootstrap PR lands:

1. Choose the final public webhook URL and manifest callback URL.
2. Register or create the Le Commis GitHub App from the manifest draft or the
   GitHub UI.
3. Install the App on the selected repository scope.
4. Store App ID, installation ID, private key PEM, and webhook secret in
   approved SecretRef-backed storage.
5. Install the systemd units on the chosen host only after the endpoint and
   SecretRefs exist.
6. Run Tourniquet in dry-run mode first.
7. Dogfood a Le Commis-authored PR and verify native Mergeguez review accepts
   the distinct author/reviewer split.

## Boundaries

Do not commit private keys, webhook secret values, installation tokens, host
secret files, endpoint credentials, raw webhook payloads from private repos, or
model prompts/logs. The repo may store only schema, placeholder SecretRef names,
templates, sanitized policy evidence, and dry-run reports.
