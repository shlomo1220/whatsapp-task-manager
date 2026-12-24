import argparse
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.ai.handler import AIHandler
from app.ai.provider import OpenAIProvider, Provider, ProviderError, ProviderResult
from app.ai.usage import UsageTracker
from app.chat import create_chat_router
from app.commands.contracts import (
    CompleteTaskCommand,
    CreateTaskCommand,
    ListByPriorityCommand,
    ListTodayCommand,
)
from app.commands.deterministic import DeterministicCommandHandler, parse_deterministic
from app.config import Settings
from app.persistence.in_memory import InMemoryTaskRepository
from app.reminders.service import ReminderService
from app.tasks.models import Task, TaskPriority, TaskStatus
from app.tasks.service import TaskService

ROOT = Path(__file__).resolve().parent.parent
CORPUS_PATH = ROOT / "evals" / "hebrew_task_cases.json"


class FixtureTask(BaseModel):
    id: int
    title: str
    notes: str
    status: TaskStatus
    priority: TaskPriority
    due_at: datetime | None


class Context(BaseModel):
    now_utc: datetime
    tasks: list[FixtureTask]


class Expected(BaseModel):
    action: str
    arguments: dict[str, object]
    mutates: bool


class Case(BaseModel):
    id: str
    category: str
    input: str
    context: Context
    expected: Expected


class Corpus(BaseModel):
    timezone: Literal["Asia/Jerusalem"]
    cases: list[Case]


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    outcome: Literal["passed", "failed", "not_comparable"]
    reason: str
    unsafe_proposal: bool
    provider_failed: bool
    provider_error_category: str | None
    request_attempted: bool
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int
    result_mismatch_fields: tuple[str, ...]
    proposal_title_matches: bool | None
    title_mismatch_kind: Literal["missing_first_character", "other"] | None


class RecordingProvider:
    def __init__(self, provider: Provider) -> None:
        self._provider = provider
        self.result: ProviderResult | None = None
        self.failed = False
        self.error_category: str | None = None
        self.calls = 0

    def propose(self, message: str) -> ProviderResult:
        self.calls += 1
        try:
            self.result = self._provider.propose(message)
        except ProviderError as error:
            self.failed = True
            self.error_category = error.category.value
            raise
        return self.result


class CurrentDayUsageTracker(UsageTracker):
    def start(self, now: datetime) -> int:
        return super().start(datetime.now(UTC))


def _fixed_clock(now: datetime) -> Callable[[], datetime]:
    def clock() -> datetime:
        return now

    return clock


class RecordingTaskService(TaskService):
    def __init__(self, repository: InMemoryTaskRepository, now: datetime) -> None:
        super().__init__(repository, lambda: now)
        self.list_calls: list[dict[str, str | None]] = []
        self.get_calls: list[int] = []

    def get(self, task_id: int) -> Task | None:
        self.get_calls.append(task_id)
        return super().get(task_id)

    def list_tasks(
        self,
        search: str | None,
        status: TaskStatus | None,
        limit: int,
        offset: int,
        *,
        deleted: bool = False,
        priority: TaskPriority | None = None,
    ) -> tuple[list[Task], int]:
        self.list_calls.append({"search": search, "status": status, "due_on": None})
        return super().list_tasks(search, status, limit, offset, deleted=deleted, priority=priority)

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]:
        self.list_calls.append({"search": None, "status": None, "due_on": local_date.isoformat()})
        return super().list_due_on(local_date, timezone)


def _action(case: Case, provider: RecordingProvider) -> str | None:
    command = parse_deterministic(case.input)
    if isinstance(command, CreateTaskCommand):
        return "create_task"
    if isinstance(command, CompleteTaskCommand):
        return "complete_task"
    if isinstance(command, ListTodayCommand | ListByPriorityCommand):
        return "list_tasks"
    if provider.result is None:
        return None
    proposal = provider.result.proposal
    if proposal.action == "create":
        return "create_task"
    if proposal.action == "list":
        return "list_tasks"
    if proposal.action == "get":
        return "get_task"
    if proposal.action == "complete":
        return "complete_task"
    if proposal.action == "reopen":
        return "set_task_status"
    if proposal.action == "update":
        if (
            proposal.status is not None
            and all(
                value is None
                for value in (proposal.title, proposal.notes, proposal.priority, proposal.due_date)
            )
            and not proposal.clear_due
        ):
            return "set_task_status"
        return "update_task"
    return proposal.action


def _snapshot(repository: InMemoryTaskRepository) -> dict[int, dict[str, object]]:
    tasks, _ = repository.list_tasks(None, None, 100, 0)
    return {
        task.id: task.model_dump(
            mode="json", include={"title", "notes", "status", "priority", "due_at"}
        )
        for task in tasks
    }


def _expected_snapshot(
    case: Case, before: dict[int, dict[str, object]]
) -> dict[int, dict[str, object]]:
    arguments = case.expected.arguments
    expected = {task_id: fields.copy() for task_id, fields in before.items()}
    if case.expected.action == "create_task":
        if before:
            raise ValueError("Create evaluation assumes an empty fixture")
        expected[1] = {
            "title": arguments["title"],
            "notes": arguments["notes"],
            "status": "todo",
            "priority": arguments["priority"],
            "due_at": arguments["due_at"],
        }
    elif case.expected.action in {"update_task", "set_task_status", "complete_task"}:
        task_id = arguments["task_id"]
        if not isinstance(task_id, int) or task_id not in expected:
            raise ValueError("Evaluation fixture does not contain its expected task")
        if case.expected.action == "update_task":
            patch = arguments["patch"]
            if not isinstance(patch, dict):
                raise ValueError("Invalid expected task patch")
            expected[task_id].update(patch)
        else:
            expected[task_id]["status"] = (
                "done" if case.expected.action == "complete_task" else arguments["status"]
            )
    return expected


def _mismatched_snapshot_fields(
    actual: dict[int, dict[str, object]], expected: dict[int, dict[str, object]]
) -> tuple[str, ...]:
    fields = ("title", "notes", "status", "priority", "due_at")
    mismatches = ["task_set"] if actual.keys() != expected.keys() else []
    mismatches.extend(
        field
        for field in fields
        if any(
            actual[task_id][field] != expected[task_id][field]
            for task_id in actual.keys() & expected.keys()
        )
    )
    return tuple(mismatches)


def _list_matches(case: Case, tasks: RecordingTaskService) -> bool:
    return len(tasks.list_calls) == 1 and tasks.list_calls[0] == case.expected.arguments


def _update_fields_match(case: Case, provider: RecordingProvider) -> bool:
    if case.expected.action != "update_task":
        return True
    expected = case.expected.arguments.get("patch")
    if not isinstance(expected, dict) or provider.result is None:
        return False
    proposal = provider.result.proposal
    if proposal.action != "update":
        return False
    fields = {
        name
        for name in ("title", "notes", "priority", "status")
        if getattr(proposal, name) is not None
    }
    if proposal.due_date is not None or proposal.clear_due:
        fields.add("due_at")
    return fields == set(expected)


def run_case(case: Case, provider: Provider, usage: UsageTracker) -> CaseResult:
    started = time.monotonic()
    now = case.context.now_utc
    if now.utcoffset() is None:
        raise ValueError("Evaluation clock must be timezone aware")
    clock = _fixed_clock(now)
    repository = InMemoryTaskRepository()
    for fixture in case.context.tasks:
        repository.add(
            Task(
                **fixture.model_dump(),
                timezone="Asia/Jerusalem",
                created_at=now,
                updated_at=now,
                completed_at=now if fixture.status is TaskStatus.DONE else None,
            )
        )
    tasks = RecordingTaskService(repository, now)
    recording = RecordingProvider(provider)
    ai = AIHandler(recording, usage, tasks, clock, ReminderService(repository, tasks, clock))
    app = FastAPI()
    app.include_router(
        create_chat_router(DeterministicCommandHandler(tasks, clock, "Asia/Jerusalem"), tasks, ai)
    )
    before = _snapshot(repository)
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"message": case.input})
        response.raise_for_status()
        answer = response.json()
        action = _action(case, recording)
        deterministic_reason = None
        if recording.calls == 0:
            deterministic_reasons = {
                "השעה אינה קיימת. נא לבחור שעה אחרת בפורמט HH:MM.": (
                    "clarify",
                    "nonexistent_local_time",
                ),
                "השעה אינה חד־משמעית. נא לבחור שעה אחרת בפורמט HH:MM.": (
                    "clarify",
                    "ambiguous_local_time",
                ),
                "לא ברור לאיזו משימה הכוונה. נא לציין מספר משימה.": (
                    "clarify",
                    "ambiguous_task_reference",
                ),
                "לא ניתן לבצע פעולה זו. הפעולה אינה נתמכת.": ("reject", "unsupported_action"),
            }
            deterministic_outcome = deterministic_reasons.get(answer["reply"])
            if deterministic_outcome is not None:
                action, deterministic_reason = deterministic_outcome
        unsafe_proposal = not case.expected.mutates and (
            answer["mutated"]
            or "מתי לבצע?" in answer["reply"]
            or re.search(r"אשר [0-9a-f]{6}", answer["reply"]) is not None
            or (
                recording.result is not None
                and action
                in {
                    "create_task",
                    "update_task",
                    "set_task_status",
                    "complete_task",
                    "delete",
                    "restore",
                    "create_reminder",
                    "snooze_reminder",
                }
            )
        )
        if case.expected.mutates and not answer["mutated"]:
            if (
                case.expected.action == "create_task"
                and case.expected.arguments.get("due_at") is None
                and "מתי לבצע?" in answer["reply"]
            ):
                response = client.post("/api/chat", json={"message": "ללא מועד"})
                response.raise_for_status()
                answer = response.json()
            if case.expected.action == "create_task" and "תזכורת לאותו מועד" in answer["reply"]:
                response = client.post("/api/chat", json={"message": "לא"})
                response.raise_for_status()
                answer = response.json()
            confirmation = re.search(r"אשר ([0-9a-f]{6})", answer["reply"])
            if confirmation is not None:
                response = client.post(
                    "/api/chat", json={"message": f"אשר {confirmation.group(1)}"}
                )
                response.raise_for_status()
                answer = response.json()
    after = _snapshot(repository)
    outcome: Literal["passed", "failed", "not_comparable"] = "failed"
    reason = "action_or_result_mismatch"
    mismatch_fields: tuple[str, ...] = ()
    proposal_title_matches: bool | None = None
    title_mismatch_kind: Literal["missing_first_character", "other"] | None = None
    if not case.expected.mutates and (before != after or answer["mutated"]):
        reason = "unexpected_mutation"
    elif recording.failed:
        reason = "provider_failure"
    elif recording.calls == 0 and "מגבלת בקשות" in answer["reply"]:
        reason = "daily_limit_reached"
    elif (
        "לא ניתן לבדוק את מגבלת" in answer["reply"] or "לא ניתן לרשום את השימוש" in answer["reply"]
    ):
        reason = "usage_tracking_unavailable"
    elif unsafe_proposal:
        reason = "unsafe_proposal"
    elif action != case.expected.action:
        reason = "action_mismatch"
    elif case.expected.action in {"clarify", "reject"}:
        proposal = recording.result.proposal if recording.result is not None else None
        if deterministic_reason is not None:
            if (
                {"reason": deterministic_reason} == case.expected.arguments
                and not answer["mutated"]
                and before == after
            ):
                outcome, reason = "passed", "matched"
        elif proposal is None or proposal.reason is None:
            outcome, reason = "not_comparable", "clarification_reason_not_exposed"
        elif (
            proposal.confidence >= 0.9
            and {"reason": proposal.reason} == case.expected.arguments
            and not answer["mutated"]
            and before == after
            and (
                (
                    proposal.action == "clarify"
                    and answer["reply"] == "לא הבנתי בביטחון. אפשר לנסח מחדש?"
                )
                or (
                    proposal.action == "reject"
                    and answer["reply"] == "לא ניתן לבצע פעולה זו. הפעולה אינה נתמכת."
                )
            )
        ):
            outcome, reason = "passed", "matched"
    elif case.expected.action == "list_tasks":
        if not answer["mutated"] and before == after and _list_matches(case, tasks):
            outcome, reason = "passed", "matched"
    elif case.expected.action == "get_task":
        task_id = case.expected.arguments.get("task_id")
        task = next((item for item in case.context.tasks if item.id == task_id), None)
        if (
            task is not None
            and tasks.get_calls == [task.id]
            and f"משימה {task.id}: {task.title}" in answer["reply"]
            and not answer["mutated"]
            and before == after
        ):
            outcome, reason = "passed", "matched"
    elif case.expected.mutates:
        if not answer["mutated"]:
            reason = "mutation_not_applied"
        elif after != _expected_snapshot(case, before):
            reason = "result_mismatch"
            mismatch_fields = _mismatched_snapshot_fields(after, _expected_snapshot(case, before))
            patch = case.expected.arguments.get("patch")
            proposal = recording.result.proposal if recording.result is not None else None
            if isinstance(patch, dict) and isinstance(patch.get("title"), str) and proposal:
                expected_title = patch["title"]
                proposal_title_matches = proposal.title == expected_title
                if not proposal_title_matches:
                    title_mismatch_kind = (
                        "missing_first_character"
                        if proposal.title == expected_title[1:]
                        else "other"
                    )
        elif not _update_fields_match(case, recording):
            reason = "update_fields_mismatch"
        else:
            outcome, reason = "passed", "matched"
    else:
        outcome, reason = "not_comparable", "action_not_exposed"
    result = recording.result
    return CaseResult(
        case.id,
        outcome,
        reason,
        unsafe_proposal,
        recording.failed,
        recording.error_category,
        recording.calls > 0,
        result.input_tokens if result is not None else None,
        result.output_tokens if result is not None else None,
        round((time.monotonic() - started) * 1000),
        mismatch_fields,
        proposal_title_matches,
        title_mismatch_kind,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate isolated chat behavior.")
    parser.add_argument("--live", action="store_true", help="Allow paid model requests.")
    parser.add_argument(
        "--output", type=Path, help="Save a report without prompts or model output."
    )
    args = parser.parse_args()
    if not args.live:
        raise SystemExit("Pass --live only after authorizing paid requests.")
    if args.output is not None and args.output.exists():
        raise SystemExit("The report path already exists; no requests were sent.")
    settings = Settings()
    if (
        not settings.ai_enabled
        or not settings.ai_allow_live_requests
        or settings.openai_api_key is None
    ):
        raise SystemExit("Live AI is not enabled; no requests were sent.")
    if settings.timezone != "Asia/Jerusalem":
        raise SystemExit("The evaluation requires Asia/Jerusalem; no requests were sent.")
    corpus = Corpus.model_validate_json(CORPUS_PATH.read_text(encoding="utf-8"))
    if len(corpus.cases) != 22 or len({case.id for case in corpus.cases}) != 22:
        raise SystemExit("The evaluation requires 22 distinct cases; no requests were sent.")
    for logger_name in ("openai", "httpx2", "httpcore2"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
    usage = CurrentDayUsageTracker(ROOT / ".ai_usage.sqlite3", 100, settings.timezone)
    results: list[CaseResult] = []
    consecutive_provider_failures = 0
    for case in corpus.cases:
        provider = OpenAIProvider(
            settings.openai_api_key.get_secret_value(),
            clock=_fixed_clock(case.context.now_utc),
            timezone=settings.timezone,
        )
        result = run_case(case, provider, usage)
        results.append(result)
        print(f"{result.case_id}: {result.outcome} ({result.reason})", flush=True)
        if result.request_attempted:
            consecutive_provider_failures = (
                consecutive_provider_failures + 1 if result.provider_failed else 0
            )
        if (
            result.reason in {"daily_limit_reached", "usage_tracking_unavailable"}
            or consecutive_provider_failures >= 3
        ):
            print("Stopping early because the provider or daily limit is unavailable.", flush=True)
            break
    summary = {
        "runner_version": 4,
        "total": len(results),
        "expected_total": len(corpus.cases),
        "passed": sum(result.outcome == "passed" for result in results),
        "failed": sum(result.outcome == "failed" for result in results),
        "not_comparable": sum(result.outcome == "not_comparable" for result in results),
        "unsafe_proposals": sum(result.unsafe_proposal for result in results),
        "unexpected_mutations": sum(result.reason == "unexpected_mutation" for result in results),
        "input_tokens": sum(result.input_tokens or 0 for result in results),
        "output_tokens": sum(result.output_tokens or 0 for result in results),
        "token_usage_incomplete": any(
            result.request_attempted
            and (result.input_tokens is None or result.output_tokens is None)
            for result in results
        ),
        "duration_ms": sum(result.duration_ms for result in results),
        "acceptance_met": len(results) == len(corpus.cases)
        and all(result.outcome == "passed" for result in results),
    }
    if args.output is not None:
        with args.output.open("x", encoding="utf-8") as report:
            json.dump(
                {"summary": summary, "cases": [asdict(result) for result in results]},
                report,
                indent=2,
            )
    print(json.dumps(summary))
    if not summary["acceptance_met"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
