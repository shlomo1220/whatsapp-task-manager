from collections.abc import Callable
from datetime import UTC, date, datetime

from app.persistence.protocols import TaskRepository
from app.tasks.models import Task, TaskDraft, TaskStatus

Clock = Callable[[], datetime]


def _utc_now(clock: Clock) -> datetime:
    value = clock()
    if value.tzinfo is None:
        raise ValueError("The injected clock must return an aware datetime")
    return value.astimezone(UTC)


class TaskService:
    def __init__(self, repository: TaskRepository, clock: Clock) -> None:
        self._repository = repository
        self._clock = clock

    def create(self, draft: TaskDraft) -> Task:
        now = _utc_now(self._clock)
        with self._repository.transaction():
            task = Task(
                id=self._repository.allocate_id(),
                title=draft.title,
                notes=draft.notes,
                priority=draft.priority,
                due_at=draft.due_at,
                timezone=draft.timezone,
                source_message_id=draft.source_message_id,
                created_at=now,
                updated_at=now,
            )
            return self._repository.add(task)

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]:
        return self._repository.list_due_on(local_date, timezone)

    def complete(self, task_id: int) -> Task:
        with self._repository.transaction():
            task = self._repository.get(task_id)
            if task is None:
                raise LookupError(f"Task {task_id} was not found")
            updated = task.transition_to(TaskStatus.DONE, _utc_now(self._clock))
            return self._repository.save(updated)
