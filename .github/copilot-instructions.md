# Project Guidelines

## Source of Truth

Treat `docs/PROJECT_PLAN.md` as the authoritative architecture and delivery plan. Preserve its confirmed decisions. Do not silently expand the approved scope or implement a later phase while working on an earlier one.

The product is a Hebrew-first, single-user task manager controlled through the official WhatsApp Business Cloud API. Technical code and documentation are in English.

## Phase Boundaries

- Implement only the phase or slice explicitly requested by the user.
- Phase 1 is a local foundation and deterministic proof of architecture. It must not require WhatsApp, AI, PostgreSQL, queues, paid credentials, or cloud access.
- Stop and identify conflicts when a request would contradict the plan, weaken a security boundary, or introduce an unapproved dependency.
- Keep optional dashboard, RAG, embeddings, MCP, agent frameworks, and local-model experiments out of the MVP unless separately approved and measured.

## Architecture

Use Python, FastAPI, and Pydantic with clear module boundaries:

- `app/whatsapp/`: external WhatsApp transport and payload translation.
- `app/commands/`: deterministic Hebrew command grammar and routing.
- `app/ai/`: provider adapters, strict structured outputs, and cost telemetry.
- `app/tasks/`: domain entities, state transitions, validation, and services.
- `app/persistence/`: repository protocols and parameterized database access.
- `app/reminders/`: scheduling, timezone conversion, retries, and delivery state.
- `app/security/`: sender authorization, signatures, limits, and redaction.
- `app/operations/`: health, logging, retention jobs, and operational support.

Keep adapters at the edges. Domain code must not depend directly on FastAPI, WhatsApp, AI SDKs, or a database driver. Application code decides every mutation; AI returns validated data only and never receives database access, executable tools, or generated SQL.

## Required Behavior

- Route exact commands deterministically before considering AI.
- Reject unsupported, ambiguous, oversized, low-confidence, or invalid model output.
- Never mutate data when confidence is insufficient.
- Interpret user-local times in `Asia/Jerusalem` and persist timestamps in UTC.
- Treat soft-delete and task status as separate state.
- Purge only from a scheduled retention job after `purge_after_at`.
- Use WhatsApp message IDs for inbound idempotency and idempotent reminder/outbound delivery.
- Build concise Hebrew confirmations with a recognizable task number and normalized local date/time.
- AI must be optional; deterministic commands must continue when `AI_ENABLED=false`.

## Security and Privacy

- Never commit secrets, tokens, real database URLs, phone numbers, or provider credentials.
- Accept configuration through environment variables and managed secret storage; commit placeholders only in `.env.example`.
- Do not trust caller-supplied ownership or user IDs. Enforce the allowlisted WhatsApp sender in the security boundary.
- Verify webhook authenticity and apply payload and rate limits.
- Use parameterized SQL only through repositories.
- Do not log raw task text, prompts, model responses, API tokens, or keys. Use redacted structured logs and correlation IDs.
- Use destructive-action confirmation where intent is ambiguous and retain audit events according to the plan's policy.

## AI and Cost Limits

- Make at most one model call per inbound message initially.
- Apply strict input/output token limits, short timeouts, bounded retries, and a daily request ceiling.
- Record every model attempt, including failures, in usage telemetry.
- Select a provider by Hebrew extraction accuracy and cost per successful command after evaluation; do not select by token price alone.
- Treat all model names, prices, and provider privacy terms as time-sensitive and recheck them before production use.

## Code Conventions

- Use typed, small modules with explicit contracts and dependency injection at external boundaries.
- Prefer standard library and existing project helpers before adding dependencies.
- Keep SQL, provider calls, WhatsApp calls, clock access, and filesystem side effects out of domain logic.
- Validate dates and enum values at boundaries. Pass a controllable clock into timezone-sensitive services.
- Add concise comments only for non-obvious policy or tradeoffs; do not narrate straightforward code.
- Keep changes focused and avoid speculative frameworks or abstractions.

## Tests and Verification

Add tests with behavior changes. Favor fixed-clock, mocked, deterministic tests over live external calls.

Required coverage as features arrive includes:

- Domain validation and state transitions.
- Hebrew command normalization and ambiguity.
- `Asia/Jerusalem` and DST boundaries.
- Webhook signatures, malformed payloads, unsupported message types, retries, and duplicate delivery.
- Repository transactions, ownership filtering, parameterization, rollback, and purge eligibility.
- AI schema rejection, provider failure, timeout, retry exhaustion, and deterministic fallback.
- Reminder idempotency and utility-template behavior outside the 24-hour service window.
- Security checks proving an unallowlisted number cannot read or mutate data.

The Phase 1 command contract is:

```powershell
uv sync --dev
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app tests
```

Do not run a live WhatsApp smoke test until the complete mocked end-to-end path passes. Keep CI responsible for tests, linting, type checking, secret scanning, and dependency scanning.
