from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.persistence.protocols import ReminderRepository
from app.reminders.models import Reminder
from app.tasks.models import Task, TaskDraft
from app.tasks.service import TaskConflictError, TaskService


class ReminderConflictError(Exception):
    pass


class ReminderService:
    def __init__(
        self,
        repository: ReminderRepository,
        tasks: TaskService,
        clock: Callable[[], datetime],
    ) -> None:
        self._repository = repository
        self._tasks = tasks
        self._clock = clock

    def create_task_with_reminder(
        self, draft: TaskDraft, scheduled_at: datetime | None = None
    ) -> tuple[Task, Reminder]:
        if draft.due_at is None:
            raise ValueError("A task due time is required")
        reminder_at = scheduled_at if scheduled_at is not None else draft.due_at
        if reminder_at.utcoffset() is None:
            raise ValueError("Reminder time must include a timezone")
        with self._repository.transaction():
            task = self._tasks.create(draft)
            reminder = self._repository.add_reminder(
                task.id, reminder_at.astimezone(UTC), task.version
            )
            return task, reminder

    def create_for_task(
        self, task_id: int, scheduled_at: datetime, expected_task_version: int | None = None
    ) -> Reminder:
        if scheduled_at.utcoffset() is None:
            raise ValueError("Reminder time must include a timezone")
        with self._repository.transaction():
            task = self._tasks.get(task_id)
            if task is None:
                raise LookupError("Task is not active")
            if expected_task_version is not None and task.version != expected_task_version:
                raise TaskConflictError("Task changed after the proposal was prepared")
            try:
                return self._repository.add_reminder(
                    task_id, scheduled_at.astimezone(UTC), task.version
                )
            except ValueError as error:
                raise TaskConflictError("Task changed before the reminder was saved") from error

    def get(self, reminder_id: int) -> Reminder | None:
        return self._repository.get_reminder(reminder_id)

    def list(self) -> list[Reminder]:
        return self._repository.list_reminders(101)

    def snooze(self, reminder_id: int, minutes: int, expected_at: datetime) -> Reminder:
        if not 1 <= minutes <= 525600:
            raise ValueError("Snooze duration must be between 1 minute and 1 year")
        now = self._clock()
        if now.tzinfo is None:
            raise ValueError("The injected clock must return an aware datetime")
        if expected_at.utcoffset() is None:
            raise ValueError("Reminder time must include a timezone")
        scheduled_at = max(now.astimezone(UTC), expected_at.astimezone(UTC)) + timedelta(
            minutes=minutes
        )
        with self._repository.transaction():
            try:
                return self._repository.reschedule_reminder(reminder_id, expected_at, scheduled_at)
            except ValueError as error:
                raise ReminderConflictError("Reminder changed or is no longer active") from error
