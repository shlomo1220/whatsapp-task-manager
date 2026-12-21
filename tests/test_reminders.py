from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from app.persistence.in_memory import InMemoryTaskRepository
from app.reminders.service import ReminderConflictError, ReminderService
from app.tasks.models import TaskDraft, TaskPatch
from app.tasks.service import TaskConflictError, TaskService

NOW = datetime(2026, 6, 15, 8, tzinfo=UTC)


@pytest.fixture
def services() -> tuple[TaskService, ReminderService, InMemoryTaskRepository]:
    repository = InMemoryTaskRepository()
    tasks = TaskService(repository, lambda: NOW)
    reminders = ReminderService(repository, tasks, lambda: NOW)
    return tasks, reminders, repository


def test_create_task_and_reminder_at_due_time(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
) -> None:
    tasks, reminders, _ = services
    due = NOW + timedelta(hours=2)
    task, reminder = reminders.create_task_with_reminder(TaskDraft(title="בדיקה", due_at=due))
    assert tasks.get(task.id) == task
    assert reminder.task_id == task.id
    assert reminder.scheduled_at == due
    assert reminders.list() == [reminder]


def test_task_and_reminder_creation_rolls_back_together(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tasks, reminders, repository = services

    def fail(
        task_id: int, scheduled_at: datetime, expected_task_version: int | None = None
    ) -> None:
        raise RuntimeError("forced failure")

    monkeypatch.setattr(repository, "add_reminder", fail)
    with pytest.raises(RuntimeError, match="forced failure"):
        reminders.create_task_with_reminder(TaskDraft(title="בדיקה", due_at=NOW))
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_other_threads_cannot_read_a_task_before_its_transaction_rolls_back(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
) -> None:
    tasks, _, repository = services
    written = Event()
    release = Event()
    reader_started = Event()
    reader_finished = Event()

    def writer() -> None:
        with repository.transaction():
            tasks.create(TaskDraft(title="בדיקה"))
            written.set()
            if not release.wait(5):
                raise TimeoutError("Reader did not complete the test")
            raise RuntimeError("forced rollback")

    def reader() -> object:
        reader_started.set()
        result = tasks.get(1)
        reader_finished.set()
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer_future = pool.submit(writer)
        assert written.wait(5)
        reader_future = pool.submit(reader)
        assert reader_started.wait(5)
        try:
            assert not reader_finished.wait(0.1)
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="forced rollback"):
            writer_future.result(timeout=5)
        assert reader_future.result(timeout=5) is None


def test_snooze_requires_duration_and_rejects_stale_confirmation(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
) -> None:
    tasks, reminders, _ = services
    task = tasks.create(TaskDraft(title="בדיקה"))
    reminder = reminders.create_for_task(task.id, NOW)
    with pytest.raises(ValueError):
        reminders.snooze(reminder.id, 0, reminder.scheduled_at)
    updated = reminders.snooze(reminder.id, 10, reminder.scheduled_at)
    assert updated.scheduled_at == NOW + timedelta(minutes=10)
    with pytest.raises(ReminderConflictError):
        reminders.snooze(reminder.id, 20, reminder.scheduled_at)


def test_snoozing_a_future_reminder_never_moves_it_earlier(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
) -> None:
    tasks, reminders, _ = services
    task = tasks.create(TaskDraft(title="בדיקה"))
    future = NOW + timedelta(days=1)
    reminder = reminders.create_for_task(task.id, future)
    snoozed = reminders.snooze(reminder.id, 10, reminder.scheduled_at)
    assert snoozed.scheduled_at == future + timedelta(minutes=10)


def test_deleted_task_reminders_are_hidden_and_restored(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
) -> None:
    tasks, reminders, _ = services
    task = tasks.create(TaskDraft(title="בדיקה"))
    reminder = reminders.create_for_task(task.id, NOW)
    deleted = tasks.set_deleted(task.id, deleted=True, expected_version=task.version)
    assert reminders.list() == []
    assert reminders.get(reminder.id) is None
    tasks.set_deleted(task.id, deleted=False, expected_version=deleted.version)
    assert reminders.get(reminder.id) == reminder


def test_reminder_creation_rejects_stale_task(
    services: tuple[TaskService, ReminderService, InMemoryTaskRepository],
) -> None:
    tasks, reminders, _ = services
    task = tasks.create(TaskDraft(title="בדיקה", due_at=NOW))
    tasks.update(task.id, TaskPatch(title="שינוי"))
    with pytest.raises(TaskConflictError):
        reminders.create_for_task(task.id, NOW, expected_task_version=task.version)
    assert reminders.list() == []
