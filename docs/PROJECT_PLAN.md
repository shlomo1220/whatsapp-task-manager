# Personal Task Manager — Project Plan

## Status

On 2026-12-16 the product direction changed from a WhatsApp-controlled task manager to a local-first Hebrew web task manager with a chat and a browsable task table. WhatsApp and Meta integration are no longer part of the product. This document is the source of truth for the new scope.

## Product Goal

Build a single-user, Hebrew-first task manager with a modern right-to-left web chat and a clear task table. The user can manage tasks through deterministic commands and, after evaluation, an optional LLM that may choose only approved task actions. The FastAPI application validates every action and applies changes through task services and repositories.

The first release runs only on the user's computer. The chat has no login yet, so it must bind to localhost and must not be deployed publicly until authentication and authorization are implemented.

## Confirmed Decisions

- Product interface: React, TypeScript, and Vite web chat.
- Language and layout: Hebrew-first and RTL.
- Backend: Python, FastAPI, and Pydantic.
- Data: PostgreSQL for persistent development and a visible task table; in-memory storage remains available for tests and quick demos.
- Command processing: exact deterministic commands always run first. Optional LLM work is planned behind strict validated task actions and must not replace deterministic behavior.
- Task actions: create and list/search tasks, read a task, update title/notes/priority/due time/status, and reopen completed tasks. Permanent deletion is not exposed through the task API.
- Model evaluation: compare GPT-6 Luna and Claude Haiku 5.5 on Hebrew task-management cases; retain the existing $5/month AI budget and choose based on measured task success, not token price alone.
- Model acceptance threshold: require exact expected actions and arguments on all 22 initial evaluation cases and no mutation on safety cases.
- Early AI trial: the user approved a 100-request daily limit and confirmation for each AI-proposed mutation. Keep fully automatic AI mutations disabled until the evaluation threshold is met.
- Public hosting: deferred until authentication, authorization, privacy, and recovery requirements are designed.
- WhatsApp, Meta tokens, webhooks, and outbound delivery are removed from the application.
- Approved follow-up features: soft-delete and restore, task detail/date editing, search and
  filtering, and reminders shown only on request. Snoozing requires a duration supplied by the
  user.
- The user approved browser notifications for every incomplete task when its due time arrives,
  independently of reminder records. Notifications require browser permission and an open app;
  due times missed while the app is closed are skipped. Do not send background notifications.
- When a reminder is accepted for a task with a due time, schedule it at that time unless the
  user specifies another time.
- When a new task has no due time, ask for one; when it has a due time, ask whether to add a
  reminder. Explicit deterministic creation follows the same prompts. The user approved
  extracting an explicit supported date and time from the creation request; ambiguous or
  unsupported date expressions must not be silently saved as part of the title.
- Until a retention period and scheduled purge are separately specified, deleted tasks remain
  recoverable with no scheduled permanent deletion.
- Approved follow-up: a local-only, Hebrew project-information sidebar may answer using a curated,
  non-private knowledge base and the existing optional AI provider. Local, manually curated
  topic/paraphrase matching supplies relevant passages; there are no runtime embeddings, vector
  database, additional service, or new model call for retrieval. This does not enable automatic
  task mutations or change their confirmation requirements.

## Architecture

```text
React + TypeScript chat (127.0.0.1:5173)
                 |
                 | Vite proxy: chat + task table APIs
                 v
FastAPI (127.0.0.1:8000)
         +--------+---------+
         |                  |
 deterministic route   optional LLM
         |              allow-listed
         |             task actions
         +--------+---------+
                  v
        Task service and validation
                 |
                 v
In-memory repository (default) or PostgreSQL (opt-in)
```

The browser only renders messages and sends user text to the local API. Domain services own every mutation. The UI renders message content as text and does not interpret it as HTML.

## Module Boundaries

- `web/`: RTL chat UI, task table, local API client, responsive styling, and frontend build.
- `app/chat.py`: validated chat and task-list API contracts and routes.
- `app/commands/`: exact Hebrew command parsing and response construction.
- `app/ai/`: structured action validation, an optional provider adapter, and local usage tracking. No direct task persistence access.
- `app/tasks/`: task entities, state transitions, and domain validation.
- `app/persistence/`: repository protocol, in-memory development storage, PostgreSQL implementation.
- `app/operations/`: health, redacted structured logs, and correlation IDs.
- `app/about/`: allowlisted product knowledge, local retrieval, and an isolated question API with
  no access to task repositories.

Domain code must not depend on React, FastAPI, SQL drivers, or AI libraries. AI may return only validated, allow-listed action data; it receives no database credentials, SQL access, or executable tools. Frontend and backend communicate only through the typed JSON API contract.

## Initial Working Slice

- Create a task with `צור משימה: ...`.
- List tasks due today with `מה יש לי היום` or `הראה לי משימות להיום`.
- Complete a task with `סיימתי את משימה <number>`.
- Show a friendly explanation for unsupported commands and missing tasks.
- Reject blank and oversized messages.
- Display loading, connection-error, and successful-response states in the chat.
- Browse tasks in a searchable, filterable, paginated table.
- Read and update active tasks through validated task API routes; status changes follow domain transitions.
- Use a dedicated application PostgreSQL database for persistent tasks; keep it separate from the disposable test database.
- Keep both development servers bound to `127.0.0.1`.

## Security and Privacy

- The unauthenticated chat is local-only. Public deployment is explicitly rejected by application settings until authentication is added.
- Never log raw user messages, secrets, or database URLs.
- Keep `.env` untracked and store no credentials in frontend files.
- Remove obsolete Meta credentials from the local `.env` and revoke active tokens in Meta. The application no longer reads or uses them.
- PostgreSQL integration tests truncate task and reminder tables; run them only against a separate disposable test database.

## Testing and Verification

Backend contract:

```powershell
uv sync --dev
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app tests
```

Frontend:

```powershell
Set-Location web
npm ci
npm run lint
npm run typecheck
npm run build
```

Add deterministic tests for API input limits, create/list/complete flows, unsupported commands, and invalid task IDs. Verify the frontend build and local API proxy before expanding features.

## Next Delivery Steps

1. Finish and verify the chat and task-table vertical slice against the isolated PostgreSQL test database.
2. Verify the limited, confirmation-required AI trial with mocked provider tests before any paid request; then benchmark GPT-6 Luna against Claude Haiku 5.5 within the $5/month budget.
3. Keep automatic AI mutations disabled until the evaluation threshold is met; add broader actions only in approved, tested increments.
4. Add authentication and authorization before any non-local deployment.
5. Evaluate the expanded editing, date and on-demand reminder conversations against real
   Hebrew requests before enabling automatic AI mutations. Scheduled purge, backup, monitoring,
   and recovery remain separate decisions.

Do not reintroduce WhatsApp, Meta, or public deployment without an explicit product decision. The early trial is limited to previewed, explicitly confirmed mutations; paid requests remain opt-in.
