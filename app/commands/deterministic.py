import re
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from app.commands.contracts import (
    CommandResult,
    CompleteTaskCommand,
    CreateTaskCommand,
    DeterministicCommand,
    ListTodayCommand,
)
from app.tasks.models import TaskDraft
from app.tasks.service import TaskService

_CREATE_TASK = re.compile(r"^צור משימה:?\s+(.+)$")
_COMPLETE_TASK = re.compile(r"^סיימתי את משימה\s+(\d+)$")
_LIST_TODAY = frozenset({"הראה לי משימות להיום", "מה יש לי היום"})

Clock = Callable[[], datetime]


def parse_deterministic(text: str) -> DeterministicCommand | None:
    normalized = " ".join(text.split())
    if normalized in _LIST_TODAY:
        return ListTodayCommand()

    complete_match = _COMPLETE_TASK.fullmatch(normalized)
    if complete_match:
        return CompleteTaskCommand(task_id=int(complete_match.group(1)))

    create_match = _CREATE_TASK.fullmatch(normalized)
    if create_match:
        return CreateTaskCommand(title=create_match.group(1).strip())

    return None


class DeterministicCommandHandler:
    def __init__(self, task_service: TaskService, clock: Clock, timezone: str) -> None:
        self._task_service = task_service
        self._clock = clock
        self._timezone = timezone
        ZoneInfo(timezone)

    def handle(self, text: str, source_message_id: str | None = None) -> CommandResult | None:
        command = parse_deterministic(text)
        if command is None:
            return None

        if isinstance(command, CreateTaskCommand):
            task = self._task_service.create(
                TaskDraft(title=command.title, source_message_id=source_message_id)
            )
            return CommandResult(text=f"נוספה משימה {task.id}: {task.title}", mutated=True)

        if isinstance(command, CompleteTaskCommand):
            task = self._task_service.complete(command.task_id)
            return CommandResult(text=f"משימה {task.id} סומנה כהושלמה.", mutated=True)

        now = self._clock()
        if now.tzinfo is None:
            raise ValueError("The injected clock must return an aware datetime")
        local_today = now.astimezone(ZoneInfo(self._timezone)).date()
        tasks = self._task_service.list_due_on(local_today, self._timezone)
        if not tasks:
            return CommandResult(text="אין משימות מתוזמנות להיום.", mutated=False)

        lines = [f"{task.id}. {task.title}" for task in tasks]
        return CommandResult(text="\n".join(lines), mutated=False)
