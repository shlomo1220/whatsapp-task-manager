from datetime import UTC, datetime

import pytest

from app.persistence.in_memory import InMemoryTaskRepository
from app.tasks.models import TaskDraft, TaskPatch, TaskPriority, TaskStatus
from app.tasks.service import TaskConflictError, TaskService


@pytest.fixture
def repository() -> InMemoryTaskRepository:
    return InMemoryTaskRepository()


@pytest.fixture
def service(repository: InMemoryTaskRepository) -> TaskService:
    return TaskService(repository, lambda: datetime(2026, 1, 10, 12, 0, tzinfo=UTC))


def test_create_task_assigns_number_and_utc_timestamp(service: TaskService) -> None:
    task = service.create(TaskDraft(title="לשלם שכירות"))

    assert task.id == 1
    assert task.status is TaskStatus.TODO
    assert task.created_at == datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


def test_complete_task_records_completion_and_increments_version(service: TaskService) -> None:
    created = service.create(TaskDraft(title="להתקשר לרופא"))

    completed = service.complete(created.id)

    assert completed.status is TaskStatus.DONE
    assert completed.completed_at == datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    assert completed.version == created.version + 1


def test_update_task_changes_fields_and_status_in_one_version(
    service: TaskService,
) -> None:
    created = service.create(TaskDraft(title="לקבוע פגישה"))

    updated = service.update(
        created.id,
        TaskPatch(
            title="לקבוע פגישה עם הצוות",
            notes="לשלוח זימון",
            priority=TaskPriority.HIGH,
            due_at=datetime(2026, 1, 11, 12, tzinfo=UTC),
            status=TaskStatus.IN_PROGRESS,
        ),
    )

    assert updated.title == "לקבוע פגישה עם הצוות"
    assert updated.notes == "לשלוח זימון"
    assert updated.priority is TaskPriority.HIGH
    assert updated.due_at == datetime(2026, 1, 11, 12, tzinfo=UTC)
    assert updated.status is TaskStatus.IN_PROGRESS
    assert updated.version == created.version + 1


def test_update_task_can_reopen_completed_task(service: TaskService) -> None:
    created = service.create(TaskDraft(title="לקרוא מסמך"))
    completed = service.complete(created.id)

    reopened = service.update(created.id, TaskPatch(status=TaskStatus.TODO))

    assert reopened.status is TaskStatus.TODO
    assert reopened.completed_at is None
    assert reopened.version == completed.version + 1


def test_unchanged_task_patch_does_not_increment_version(service: TaskService) -> None:
    created = service.create(TaskDraft(title="לבדוק מסמך"))

    unchanged = service.update(created.id, TaskPatch(status=TaskStatus.TODO))

    assert unchanged == created


def test_invalid_transition_does_not_save_partial_change(
    service: TaskService,
    repository: InMemoryTaskRepository,
) -> None:
    created = service.create(TaskDraft(title="משימה חדשה"))
    completed = service.complete(created.id)

    with pytest.raises(ValueError, match="Invalid task transition"):
        completed.transition_to(TaskStatus.DONE, datetime(2026, 1, 11, tzinfo=UTC))

    assert repository.get(created.id) == completed


def test_transaction_rolls_back_in_memory_changes(
    repository: InMemoryTaskRepository,
    service: TaskService,
) -> None:
    with pytest.raises(RuntimeError, match="forced rollback"):
        with repository.transaction():
            created = service.create(TaskDraft(title="לא אמורה להישמר"))
            assert repository.get(created.id) is not None
            raise RuntimeError("forced rollback")

    assert repository.get(1) is None


def test_soft_delete_and_restore_preserve_status_and_hide_deleted_tasks(
    service: TaskService,
) -> None:
    created = service.create(TaskDraft(title="לקרוא מסמך"))
    completed = service.complete(created.id)
    deleted = service.set_deleted(created.id, deleted=True, expected_version=completed.version)

    assert deleted.status is TaskStatus.DONE
    assert deleted.completed_at == completed.completed_at
    assert deleted.deleted_at == datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    assert deleted.purge_after_at is None
    assert service.get(created.id) is None
    assert service.list_tasks(None, None, 20, 0)[1] == 0
    assert service.list_tasks(None, None, 20, 0, deleted=True)[0] == [deleted]
    with pytest.raises(LookupError):
        service.update(created.id, TaskPatch(title="שינוי"))
    with pytest.raises(TaskConflictError):
        service.set_deleted(created.id, deleted=False, expected_version=completed.version)

    restored = service.set_deleted(created.id, deleted=False, expected_version=deleted.version)
    assert restored.status is TaskStatus.DONE
    assert restored.completed_at == completed.completed_at
    assert restored.deleted_at is None
    assert service.get(created.id) == restored
    assert service.list_tasks(None, None, 20, 0, deleted=True)[1] == 0
