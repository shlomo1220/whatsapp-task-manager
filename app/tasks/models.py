from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class TaskPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


_ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.TODO: frozenset({TaskStatus.IN_PROGRESS, TaskStatus.DONE}),
    TaskStatus.IN_PROGRESS: frozenset({TaskStatus.TODO, TaskStatus.DONE}),
    TaskStatus.DONE: frozenset({TaskStatus.TODO, TaskStatus.IN_PROGRESS}),
}


class TaskDraft(BaseModel):
    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=4000)
    priority: TaskPriority = TaskPriority.NORMAL
    due_at: datetime | None = None
    timezone: str = "Asia/Jerusalem"

    @field_validator("due_at")
    @classmethod
    def require_aware_due_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("due_at must include a timezone")
        return value.astimezone(UTC) if value is not None else None


class TaskPatch(BaseModel):
    model_config = ConfigDict(frozen=True, str_strip_whitespace=True, extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    status: TaskStatus | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> "TaskPatch":
        if not self.model_fields_set:
            raise ValueError("At least one task field must be provided")
        for field in ("title", "notes", "priority", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self

    @field_validator("due_at")
    @classmethod
    def require_aware_due_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("due_at must include a timezone")
        return value.astimezone(UTC) if value is not None else None


class Task(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int = Field(ge=1)
    title: str
    notes: str
    priority: TaskPriority
    due_at: datetime | None
    timezone: str
    status: TaskStatus = TaskStatus.TODO
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    version: int = Field(default=1, ge=1)
    deleted_at: datetime | None = None
    purge_after_at: datetime | None = None

    def transition_to(self, target: TaskStatus, changed_at: datetime) -> "Task":
        if self.deleted_at is not None:
            raise ValueError("Deleted tasks cannot change status")
        if target not in _ALLOWED_TRANSITIONS[self.status]:
            raise ValueError(f"Invalid task transition: {self.status.value} -> {target.value}")

        completed_at = changed_at if target is TaskStatus.DONE else None
        return self.model_copy(
            update={
                "status": target,
                "updated_at": changed_at,
                "completed_at": completed_at,
                "version": self.version + 1,
            }
        )
