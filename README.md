# WhatsApp AI Task Manager

A Hebrew-first, single-user task manager controlled through the official WhatsApp Business Cloud API. Phase 1 is a local foundation and does not call WhatsApp, an AI provider, PostgreSQL, or any paid service.

See [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md) for the architecture and delivery boundaries.

## Phase 1 Development

Requires Python 3.12 or newer and `uv`.

```powershell
uv sync --dev
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app tests
```

Run the local API with:

```powershell
uv run uvicorn app.main:app --reload
```

Health check: `GET /health`.

## Phase 2B WhatsApp Webhook Development

The webhook routes are active only when `ALLOWED_WHATSAPP_NUMBER` is configured. `GET /webhook` verifies the Meta subscription challenge, and `POST /webhook` verifies `X-Hub-Signature-256`, enforces payload and sender rate limits, parses supported text messages, deduplicates message IDs, and runs deterministic commands in a background task.

Local and CI tests use an in-memory outbound client. No WhatsApp token or live Meta request is required. The production adapter is `MetaCloudWhatsAppClient`, but it is used only when `WHATSAPP_LIVE_ENABLED=true`.

Before a controlled live smoke test, place these values in the local `.env` or managed secret store: `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, and `ALLOWED_WHATSAPP_NUMBER`. Never paste them into chat, commit them, or log them. The Graph API version and outbound timeout are configurable through `WHATSAPP_GRAPH_API_VERSION` and `WHATSAPP_OUTBOUND_TIMEOUT_SECONDS`.

Live mode must remain disabled until a managed HTTPS host, PostgreSQL service, public webhook URL, and Meta app webhook subscription are ready. See [docs/WHATSAPP_SETUP.md](docs/WHATSAPP_SETUP.md).

## Phase 2A Database Development

Start the local PostgreSQL 17 service:

```powershell
docker compose up -d --wait postgres
$env:DATABASE_URL = "postgresql+psycopg://task_manager:task_manager_test@localhost:5432/task_manager"
uv run alembic upgrade head
uv run pytest
```

Stop and remove the ephemeral database container with `docker compose down`.

The PostgreSQL integration tests skip cleanly when `DATABASE_URL` is unavailable. CI provides PostgreSQL, applies all migrations, and runs the full suite against the real database.

## Configuration

Copy `.env.example` to `.env` only for local development. The committed example contains development placeholders, not production credentials. Production credentials belong in the managed host's secret store and must never be committed or logged.
