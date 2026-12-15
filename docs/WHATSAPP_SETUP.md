# WhatsApp Cloud API Setup

## Current State

The repository supports a verified inbound webhook, deterministic message processing, idempotency, and an outbound Meta Cloud API adapter. Live network delivery remains disabled by default through `WHATSAPP_LIVE_ENABLED=false`.

Do not perform a live smoke test until the managed HTTPS deployment, PostgreSQL migrations, and full mocked end-to-end suite have passed.

## Meta Prerequisites

Prepare these external resources in a Meta Business environment:

1. Meta developer app with the WhatsApp product enabled.
2. WhatsApp Business account.
3. Business phone number and a test recipient.
4. A restricted Cloud API access token.
5. A Meta app secret.
6. A randomly generated webhook verify token chosen by you.
7. Billing configured in Meta Business settings when Meta requires it.
8. Message and status webhook subscriptions.

Current Meta dashboard names, permissions, token behavior, and rate cards can change. Recheck the official dashboard during setup.

## Required Application Values

Store these only in the local `.env` for testing or in the managed host's secret store:

- `DATABASE_URL`
- `WHATSAPP_VERIFY_TOKEN`: a random value selected by you and entered again in Meta.
- `WHATSAPP_APP_SECRET`: the Meta app secret used to verify `X-Hub-Signature-256`.
- `WHATSAPP_ACCESS_TOKEN`: the Meta Cloud API bearer token used only for outbound delivery.
- `WHATSAPP_PHONE_NUMBER_ID`: Meta's numeric phone-number identifier, not the display phone number.
- `ALLOWED_WHATSAPP_NUMBER`: the one user phone number allowed to read or mutate tasks, in international digits without `+`.
- `WHATSAPP_GRAPH_API_VERSION`: the configured Graph API version.
- `WHATSAPP_LIVE_ENABLED`: keep `false` until the controlled smoke test.

Never send these values in chat, commit them, include them in screenshots, or print them in logs.

## Deployment Gate

Choose a managed host with:

- Public HTTPS endpoint.
- Managed PostgreSQL or a separately managed database.
- Background worker or durable queue plan.
- Secret storage.
- Scheduled jobs.
- Health checks, logs, alerts, and backups.

After deployment, the expected endpoints are:

- `GET https://<your-host>/health`
- `GET https://<your-host>/webhook`
- `POST https://<your-host>/webhook`

Configure the Meta webhook callback with the public `/webhook` URL and the same `WHATSAPP_VERIFY_TOKEN` stored by the application.

## Verification Order

1. Run `uv sync --dev`.
2. Run the complete local mocked suite.
3. Apply migrations to a managed PostgreSQL database.
4. Run the PostgreSQL integration suite in CI.
5. Deploy with `WHATSAPP_LIVE_ENABLED=false`.
6. Verify the public health endpoint.
7. Configure and verify the Meta webhook subscription.
8. Send a test inbound event from Meta and confirm the mocked/logged processing path.
9. Enable `WHATSAPP_LIVE_ENABLED=true` only for the approved controlled outbound smoke test.
10. Confirm the outbound delivery event and keep a rollback path to disable live mode immediately.

## Rollback

Set `WHATSAPP_LIVE_ENABLED=false` to stop new outbound Meta requests while preserving inbound verification and deterministic local processing. Investigate redacted structured logs and provider status events before re-enabling live delivery.
