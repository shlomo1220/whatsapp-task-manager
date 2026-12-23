from collections.abc import Callable
from datetime import UTC, date, datetime

from app.persistence.protocols import TaskRepository
from app.tasks.models import Task, TaskDraft, TaskPatch, TaskPriority, TaskStatus

Clock = Callable[[], datetime]


class TaskConflictError(Exception):
    pass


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
                created_at=now,
                updated_at=now,
            )
            return self._repository.add(task)

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]:
        return self._repository.list_due_on(local_date, timezone)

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
        return self._repository.list_tasks(
            search, status, limit, offset, deleted=deleted, priority=priority
        )

    def get(self, task_id: int) -> Task | None:
        task = self._repository.get(task_id)
        if task is None or task.deleted_at is not None:
            return None
        return task

    def get_deleted(self, task_id: int) -> Task | None:
        task = self._repository.get(task_id)
        if task is None or task.deleted_at is None:
            return None
        return task

    def set_deleted(
        self, task_id: int, *, deleted: bool, expected_version: int | None = None
    ) -> Task:
        with self._repository.transaction():
            current = self._repository.get(task_id)
            if current is None or (current.deleted_at is not None) == deleted:
                raise LookupError(f"Task {task_id} was not found in the expected state")
            if expected_version is not None and current.version != expected_version:
                raise TaskConflictError("The task changed after the proposal was prepared")
            now = _utc_now(self._clock)
            updated = current.model_copy(
                update={
                    "deleted_at": now if deleted else None,
                    "purge_after_at": None,
                    "updated_at": now,
                    "version": current.version + 1,
                }
            )
            try:
                return self._repository.save(updated)
            except ValueError as error:
                raise TaskConflictError("The task changed before the update was saved") from error

    def update(
        self, task_id: int, patch: TaskPatch, *, expected_version: int | None = None
    ) -> Task:
        changes = patch.model_dump(exclude_unset=True)
        with self._repository.transaction():
            current = self._repository.get(task_id)
            if current is None or current.deleted_at is not None:
                raise LookupError(f"Task {task_id} was not found")
            if expected_version is not None and current.version != expected_version:
                raise TaskConflictError("The task changed after the proposal was prepared")

            now = _utc_now(self._clock)
            status = changes.pop("status", current.status)
            candidate = current
            if status is not current.status:
                try:
                    candidate = current.transition_to(status, now)
                except ValueError as error:
                    raise TaskConflictError(
                        "The task cannot make that status transition"
                    ) from error

            changes = {
                field: value
                for field, value in changes.items()
                if getattr(candidate, field) != value
            }
            if candidate is current and not changes:
                return current

            updated = candidate.model_copy(
                update={
                    **changes,
                    "updated_at": now,
                    "version": current.version + 1,
                }
            )
            try:
                return self._repository.save(updated)
            except ValueError as error:
                raise TaskConflictError("The task changed before the update was saved") from error

    def complete(self, task_id: int) -> Task:
        with self._repository.transaction():
            task = self._repository.get(task_id)
            if task is None:
                raise LookupError(f"Task {task_id} was not found")
            updated = task.transition_to(TaskStatus.DONE, _utc_now(self._clock))
            return self._repository.save(updated)
