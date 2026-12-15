# WhatsApp AI Task Manager Project Plan

## Status

This document is the repository-specific architecture map and implementation plan derived from the project handoff dated 2026-12-14. Phase 1 is a planning and foundation slice only. Do not implement later phases without explicit approval.

## Product Goal

Build a personal, single-user task manager controlled through the official WhatsApp Business Cloud API. The product must be Hebrew-first, run in managed cloud infrastructure, and use low-cost AI only when deterministic command handling is insufficient.

The MVP is chat-only. It supports task creation and queries, completion, updates, reminders, soft-delete, restore, purge, undo, daily summaries, webhook idempotency, usage/cost tracking, and access from one allowlisted phone number.

## Confirmed Decisions

- Audience: one personal user during MVP.
- Channel: official WhatsApp Business Cloud API; never automate WhatsApp Web or personal-device bridges.
- Product language: Hebrew-first.
- Runtime and application stack for Phase 1 foundation: Python, FastAPI, Pydantic, and PostgreSQL.
- Interface: chat-first with no browser dashboard in MVP.
- AI budget: no more than $5/month, excluding hosting and WhatsApp.
- AI billing: API credits or pay-as-you-go; no required consumer subscription.
- AI use: bounded extraction and clarification only. The model receives no database access and may not generate SQL or authorize actions.
- Model choice: benchmark low-cost providers on the same Hebrew corpus by successful-command cost, not token price alone.
- Hosting: managed HTTPS hosting, managed PostgreSQL, secret storage, scheduled jobs, logs, and backups.
- Time handling: interpret user-local dates in `Asia/Jerusalem` and persist timestamps in UTC.
- Deletion: soft-delete first, retain for a configurable period, then purge only from a scheduled job.
- Webhooks: acknowledge quickly, process in the background, and use WhatsApp message IDs for exactly-once processing.
- Secrets: stored only in the managed environment and never committed, printed, or logged.

## Architecture

```text
WhatsApp Business Cloud API
           |
           v
HTTPS Webhook + Signature Verification
           |
           v
Fast HTTP 200 Acknowledgement
           |
           v
Background Worker / Queue
           |
           v
Inbound Message Idempotency Gate
           |
           v
Deterministic Command Router -------- ambiguous input --------> AI Adapter
           |                                                        |
           |                                                        v
           |                                               Validated AI Result
           |                                                        |
           +---------------- Local Validation <---------------------+
                                |
                                v
                       Domain State Machine
                                |
                                v
                    Transactional Repository
                                |
                                v
                      Managed PostgreSQL
                                |
                                v
              Reply Builder -> WhatsApp Outbound API
```

## Module Boundaries

| Module | Responsibility |
| --- | --- |
| `app/whatsapp/` | Webhook challenge, signature verification, payload parsing, outbound client, and template handling. |
| `app/commands/` | Deterministic command grammar, intent routing, and normalized command values. |
| `app/ai/` | Provider interface, strict schemas, prompting, cost accounting, timeouts, retries, and fallback. |
| `app/tasks/` | Task entities, transitions, validation, queries, and undo semantics. |
| `app/persistence/` | PostgreSQL repositories, transactions, migrations, and idempotent inbound-message tracking. |
| `app/reminders/` | Timezone conversion, reminder lifecycle, retries, and delivery state. |
| `app/security/` | Allowlisted phone checks, webhook authenticity, rate limits, and input limits. |
| `app/operations/` | Health checks, structured logging, retention purge, metrics, backup and restore procedures. |

Domain services decide whether a mutation is allowed. Repositories perform parameterized persistence. AI adapters only return schema-validated structured data. WhatsApp adapters only translate external messages to and from application contracts.

## Data Model

Primary tables:

- `tasks`: task content, status, priority, UTC due date, timezone, source message, optimistic version, audit timestamps, `deleted_at`, and `purge_after_at`.
- `reminders`: task reference, UTC schedule, status, attempts, last error, next retry, and sent timestamp.
- `inbound_messages`: unique WhatsApp message ID and processing state.
- `audit_events`: create, update, complete, reopen, delete, restore, purge, and undo history.
- `model_usage`: provider, model, token counts, estimated cost, latency, and outcome for every attempt.
- `settings`: retention, AI limits, feature flags, and allowed-number reference.

Valid status transitions are `todo -> in_progress`, `todo -> done`, `in_progress -> done`, and `done -> in_progress` or `done -> todo`. Deletion is represented separately from status. Purge never occurs in the same request as soft-delete.

## Command and AI Contracts

The deterministic router handles exact commands before invoking AI. Ambiguous Hebrew text may produce one of these validated fields:

- `intent`
- `confidence`
- `task_id`
- `title`
- `notes`
- `priority`
- `due_at_local`
- `reminder_at_local`
- `recurrence`
- `clarification_question`
- `needs_confirmation`

Invalid JSON, extra fields, unknown enums, impossible dates, low confidence, and oversized values are rejected. Low confidence never mutates data. Destructive ambiguity requires confirmation. The response builder must return concise Hebrew text with a task number and normalized local date/time where applicable.

## Cost and Reliability Controls

- At most one model call per inbound message initially.
- No model call for deterministic commands.
- Strict input and output token ceilings.
- One short timeout and a small bounded retry policy.
- Daily request ceiling and `AI_ENABLED=false` emergency switch.
- Every model attempt recorded in `model_usage`, including failures.
- Provider-side and application-side budget alerts.
- Model/provider names and prices rechecked before production; the dated handoff prices are evidence only, not a durable quote.
- Idempotent reminder and outbound-delivery behavior; no duplicate sends on retry.

## Security and Privacy Requirements

- Verify WhatsApp webhook authenticity and the allowlisted sender number.
- Never trust caller-provided user or ownership IDs.
- Parameterize every SQL operation through approved repository code.
- Apply payload size and rate limits.
- Do not log raw task text, prompts, model responses, API tokens, or keys by default.
- Use redacted structured logs with correlation IDs.
- Run secret, dependency, static-analysis, lint, type, and test checks in CI.
- Use an AI tier whose current terms do not train provider products on production data.

## Testing Strategy

Tests must cover domain and AI-schema validation, Hebrew command normalization, state transitions, PostgreSQL transactions and ownership filtering, webhook authentication and malformed payloads, duplicate webhook delivery, timezone and Israel DST boundaries, provider failures, reminder retries, soft-delete and purge boundaries, and one full mocked WhatsApp-to-reply path.

Run a controlled live WhatsApp smoke test only after the complete mocked path passes.

## Phase 1: Smallest Approved Vertical Slice

Phase 1 creates a reviewable foundation without external messaging, provider calls, or production mutation flows.

### Phase 1 Goal

Provide a running API skeleton, strict configuration validation, health endpoint, redacted structured logging, a minimal task domain model, an in-memory or test-only repository contract, and deterministic Hebrew create/list command parsing. The slice must prove the module boundaries and test harness while requiring no WhatsApp, AI, cloud database, or paid credentials.

### Phase 1 Work Items

1. Create the Python project and lock dependencies.
2. Add typed settings with validation and an explicit development configuration that contains no secrets.
3. Add FastAPI startup and `/health` with no external dependencies.
4. Add redacted structured logging with request/correlation IDs.
5. Define task domain value types and valid state transitions.
6. Define repository and command-handler protocols; use a test-only implementation in Phase 1.
7. Implement exact deterministic parsing for the smallest Hebrew commands: create task, list today's tasks, and complete task by number.
8. Build a confirmation response in Hebrew that includes the task number and normalized date when present.
9. Add fixed-clock tests for `Asia/Jerusalem` and one ambiguity test that proves no mutation occurs.
10. Add CI skeleton, lint, type checking, secret scan, dependency scan, and project documentation.

### Phase 1 Files to Create

```text
pyproject.toml
.env.example
.gitignore
README.md
app/__init__.py
app/main.py
app/config.py
app/logging.py
app/commands/contracts.py
app/commands/deterministic.py
app/tasks/models.py
app/tasks/service.py
app/persistence/protocols.py
app/persistence/in_memory.py
tests/conftest.py
tests/test_health.py
tests/test_task_service.py
tests/test_deterministic_commands.py
tests/test_hebrew_timezone.py
.github/workflows/ci.yml
```

An actual PostgreSQL schema, migrations, WhatsApp client, AI adapter, queue worker, reminders, and deployment assets are intentionally not part of Phase 1.

### Phase 1 Files and Features to Avoid

- No `.env` containing real values; only `.env.example` with placeholders.
- No WhatsApp API tokens, AI keys, database URLs, phone numbers, or provider data in source control.
- No direct SQL, ORMs, migrations, or production database calls in the vertical slice.
- No WhatsApp webhook or outbound client.
- No AI SDK, prompt, provider benchmark, or network call.
- No reminder scheduler, queue, cron job, dashboard, calendar integration, or generic agent framework.
- No uncontrolled file creation outside the documented module boundaries.

### Phase 1 Verification

Use these as the expected command contract after the implementation files exist:

```powershell
uv sync --dev
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app tests
```

Also verify the secret scan, dependency scan, and GitHub Actions workflow in the same environment selected for the repository. A successful Phase 1 requires all unit tests to pass, no real secrets in tracked files, no unvalidated AI output path, and no runtime dependency on WhatsApp, AI, or PostgreSQL.

## Remaining Unknowns Before Implementation Approval

- Choose the exact package manager: `uv` is the Phase 1 default; confirm it is available in the target environment.
- Confirm supported Python version; target Python 3.12 unless deployment constraints require otherwise.
- Choose the managed cloud, PostgreSQL service, queue model, and backup mechanism during the deployment design phase.
- Select the AI provider only after the fixed Hebrew benchmark and current terms/pricing review.
- Choose the CI security tools supported by the selected repository platform.
- Confirm Meta application details, the production phone number, utility templates, delivery regions, and current Israel rates before live testing.
- Confirm task retention duration and operational alert destinations.
- Confirm the exact backup restore RPO/RTO targets.

## Incremental Delivery After Phase 1

1. Domain models, migrations, PostgreSQL repositories, and repository tests.
2. WhatsApp verification, defensive parsing, fast acknowledgement, and inbound idempotency. Phase 2B provides a mocked end-to-end implementation with no live Meta calls plus an outbound Meta Cloud API adapter disabled by default.
3. Deterministic create/list/complete flows end to end.
4. Low-cost AI adapter, strict structured extraction, and provider corpus benchmark.
5. Outbound WhatsApp replies and controlled live smoke test.
6. Update, undo, soft-delete, restore, and scheduled purge.
7. Reminders, utility templates, retry behavior, and Israel DST tests.
8. Daily summary, pagination, snooze, deployment, backups, monitoring, and budget controls.
9. Optional dashboard, embeddings, RAG, MCP, agent frameworks, and local-model experiments only after MVP metrics justify them.

## MVP Definition of Done

The MVP is done only when it creates a WhatsApp task and confirms it within 10 seconds under normal conditions, processes duplicate webhooks once, restricts access to the allowlisted number, passes fixed-clock Hebrew and DST tests, blocks invalid AI output from persistence, supports deterministic commands while AI is disabled, keeps deleted tasks restorable until retention expires, purges only in the scheduled job, sends reminders idempotently, enforces observable AI limits, passes CI quality/security checks, restores a tested backup, and includes deployment and recovery runbooks.
