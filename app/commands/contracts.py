from dataclasses import dataclass

from app.tasks.models import Task, TaskPriority

PRIORITY_LABELS = {
    TaskPriority.LOW: "נמוכה",
    TaskPriority.NORMAL: "רגילה",
    TaskPriority.HIGH: "גבוהה",
}
STATUS_LABELS = {"todo": "לביצוע", "in_progress": "בתהליך", "done": "הושלמה"}


def task_list_line(task: Task) -> str:
    return f"{task.id}. {task.title} ({STATUS_LABELS[task.status.value]})"


@dataclass(frozen=True, slots=True)
class CreateTaskCommand:
    title: str


@dataclass(frozen=True, slots=True)
class ListTodayCommand:
    pass


@dataclass(frozen=True, slots=True)
class CompleteTaskCommand:
    task_id: int


@dataclass(frozen=True, slots=True)
class ListByPriorityCommand:
    priority: TaskPriority


type DeterministicCommand = (
    CreateTaskCommand | ListTodayCommand | ListByPriorityCommand | CompleteTaskCommand
)


@dataclass(frozen=True, slots=True)
class CommandResult:
    text: str
    mutated: bool
