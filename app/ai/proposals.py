import re
from datetime import date, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True, strict=True)

    action: Literal[
        "create",
        "list",
        "get",
        "update",
        "complete",
        "reopen",
        "delete",
        "restore",
        "create_reminder",
        "list_reminders",
        "snooze_reminder",
        "clarify",
        "reject",
    ]
    title: str | None
    task_id: int | None = Field(ge=1, le=9223372036854775807)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    notes: str | None = Field(default=None, max_length=4000)
    priority: Literal["low", "normal", "high"] | None = None
    status: Literal["todo", "in_progress", "done"] | None = None
    search: str | None = Field(default=None, min_length=1, max_length=100)
    due_date: str | None = None
    due_time: str | None = None
    clear_due: bool = False
    reminder_id: int | None = Field(default=None, ge=1, le=9223372036854775807)
    snooze_minutes: int | None = Field(default=None, ge=1, le=525600)
    reason: (
        Literal[
            "ambiguous_task_reference",
            "ambiguous_time",
            "ambiguous_local_time",
            "nonexistent_local_time",
            "unsupported_action",
            "unsupported_external_action",
        ]
        | None
    ) = None

    @field_validator("due_date")
    @classmethod
    def valid_due_date(cls, value: str | None) -> str | None:
        if value is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError("Invalid local date")
            date.fromisoformat(value)
        return value

    @field_validator("due_time")
    @classmethod
    def valid_due_time(cls, value: str | None) -> str | None:
        if value is not None:
            if not re.fullmatch(r"\d{2}:\d{2}", value):
                raise ValueError("Invalid local time")
            time.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def validate_action(self) -> "Proposal":
        clarification_reasons = {
            "ambiguous_task_reference",
            "ambiguous_time",
            "ambiguous_local_time",
            "nonexistent_local_time",
        }
        rejection_reasons = {"unsupported_action", "unsupported_external_action"}
        if self.reason is not None and not (
            (self.action == "clarify" and self.reason in clarification_reasons)
            or (self.action == "reject" and self.reason in rejection_reasons)
        ):
            raise ValueError("Reason does not match action")
        if self.action == "snooze_reminder":
            if (
                self.reminder_id is None
                or any(
                    value is not None
                    for value in (
                        self.title,
                        self.task_id,
                        self.notes,
                        self.priority,
                        self.status,
                        self.search,
                        self.due_date,
                        self.due_time,
                    )
                )
                or self.clear_due
            ):
                raise ValueError("Invalid snooze proposal")
            return self
        if self.reminder_id is not None or self.snooze_minutes is not None:
            raise ValueError("Unexpected reminder arguments")
        if self.action == "create":
            if (
                not self.title
                or len(self.title) > 200
                or self.task_id is not None
                or self.status is not None
                or self.search is not None
                or self.clear_due
                or (self.due_time is not None and self.due_date is None)
            ):
                raise ValueError("Invalid create proposal")
        elif self.action == "update":
            if (
                self.task_id is None
                or self.task_id < 1
                or self.search is not None
                or (self.title is not None and (not self.title or len(self.title) > 200))
                or (self.due_time is not None and self.due_date is None)
                or (self.clear_due and (self.due_date is not None or self.due_time is not None))
                or (
                    all(
                        value is None
                        for value in (
                            self.title,
                            self.notes,
                            self.priority,
                            self.status,
                            self.due_date,
                        )
                    )
                    and not self.clear_due
                )
            ):
                raise ValueError("Invalid update proposal")
        elif self.action in {"get", "complete", "reopen", "delete", "restore", "create_reminder"}:
            if (
                self.task_id is None
                or self.task_id < 1
                or any(
                    value is not None
                    for value in (
                        self.title,
                        self.notes,
                        self.priority,
                        self.status,
                        self.search,
                        self.due_date,
                        self.due_time,
                    )
                )
                or self.clear_due
            ):
                raise ValueError("Invalid task reference")
        elif self.action == "list":
            if any(
                value is not None
                for value in (
                    self.title,
                    self.task_id,
                    self.notes,
                    self.priority,
                    self.due_date,
                    self.due_time,
                )
            ):
                raise ValueError("Invalid list filters")
            if self.clear_due:
                raise ValueError("Invalid list filters")
        elif (
            any(
                value is not None
                for value in (
                    self.title,
                    self.task_id,
                    self.notes,
                    self.priority,
                    self.status,
                    self.search,
                    self.due_date,
                    self.due_time,
                )
            )
            or self.clear_due
        ):
            raise ValueError("Unexpected action arguments")
        return self
