import re
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from app.commands.contracts import (
    PRIORITY_LABELS,
    CommandResult,
    CompleteTaskCommand,
    CreateTaskCommand,
    DeterministicCommand,
    ListByPriorityCommand,
    ListTodayCommand,
    task_list_line,
)
from app.tasks.models import TaskDraft, TaskPriority
from app.tasks.service import TaskService

_CREATE_TASK = re.compile(r"^צור משימה:?\s+(.+)$")
_COMPLETE_TASK = re.compile(r"^סיימתי את משימה\s+(\d+)$")
_LIST_TODAY = frozenset({"הראה לי משימות להיום", "מה יש לי היום", "מה יש לי היום?"})
_LIST_BY_PRIORITY = re.compile(
    r"(?:(?:תציג|תציגי|הצג|הציגי|תראה|תראי|הראה|הראי|תחזיר|תחזירי|החזר|החזירי)"
    r"(?:\s+לי)?\s+(?:את\s+)?|(?:איזה|אילו)\s+|מה\s+)?"
    r"(?:כל\s+)?ה?(?:משימות|מטלות)(?:\s+שלי)?(?:\s+יש\s+לי)?"
    r"\s+(?:ב|עם\s+)עדיפות\s+(?P<priority>נמוכה|רגילה|בינונית|גבוהה)"
    r"(?:\s+יש\s+לי)?\s*[?.!]?"
)
_PRIORITY_WORDS = {
    **{label: priority for priority, label in PRIORITY_LABELS.items()},
    "בינונית": TaskPriority.NORMAL,
}

Clock = Callable[[], datetime]


def parse_deterministic(text: str) -> DeterministicCommand | None:
    normalized = " ".join(text.split())
    if normalized in _LIST_TODAY:
        return ListTodayCommand()

    priority_match = _LIST_BY_PRIORITY.fullmatch(normalized)
    if priority_match:
        return ListByPriorityCommand(priority=_PRIORITY_WORDS[priority_match.group("priority")])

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

    def handle(self, text: str) -> CommandResult | None:
        command = parse_deterministic(text)
        if command is None:
            return None

        if isinstance(command, CreateTaskCommand):
            task = self._task_service.create(TaskDraft(title=command.title))
            return CommandResult(text=f"נוספה משימה {task.id}: {task.title}", mutated=True)

        if isinstance(command, CompleteTaskCommand):
            task = self._task_service.complete(command.task_id)
            return CommandResult(text=f"משימה {task.id} סומנה כהושלמה.", mutated=True)

        if isinstance(command, ListByPriorityCommand):
            label = PRIORITY_LABELS[command.priority]
            tasks, total = self._task_service.list_tasks(
                None, None, 20, 0, priority=command.priority
            )
            if not tasks:
                return CommandResult(text=f"אין משימות בעדיפות {label}.", mutated=False)
            lines = [f"עדיפות: {label}", *map(task_list_line, tasks), f"({len(tasks)}/{total})"]
            return CommandResult(text="\n".join(lines), mutated=False)

        now = self._clock()
        if now.tzinfo is None:
            raise ValueError("The injected clock must return an aware datetime")
        local_today = now.astimezone(ZoneInfo(self._timezone)).date()
        tasks = self._task_service.list_due_on(local_today, self._timezone)
        if not tasks:
            return CommandResult(text="אין משימות מתוזמנות להיום.", mutated=False)

        lines = [f"{task.id}. {task.title}" for task in tasks]
        return CommandResult(text="\n".join(lines), mutated=False)
