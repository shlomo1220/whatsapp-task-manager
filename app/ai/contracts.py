import json
from datetime import UTC, date, datetime
from math import isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, field_validator

from app.tasks.models import TaskPatch, TaskPriority, TaskStatus

MAX_MODEL_OUTPUT_BYTES = 8192


class InvalidModelOutput(ValueError):
    """A model response cannot be safely interpreted."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class CreateArguments(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(max_length=4000)
    priority: TaskPriority
    due_at: datetime | None

    @field_validator("due_at")
    @classmethod
    def normalize_due_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("due_at must include a timezone")
        return value.astimezone(UTC) if value is not None else None


class ListArguments(StrictModel):
    search: str | None = Field(min_length=1, max_length=100)
    status: TaskStatus | None
    due_on: date | None


class TaskIdArguments(StrictModel):
    task_id: int = Field(ge=1)


class UpdateArguments(TaskIdArguments):
    patch: TaskPatch


class StatusArguments(TaskIdArguments):
    status: TaskStatus


class ClarifyArguments(StrictModel):
    reason: Literal[
        "ambiguous_task_reference",
        "ambiguous_time",
        "ambiguous_local_time",
        "nonexistent_local_time",
    ]


class RejectArguments(StrictModel):
    reason: Literal["unsupported_action", "unsupported_external_action"]


class Result(StrictModel):
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)


class CreateResult(Result):
    action: Literal["create_task"]
    arguments: CreateArguments


class ListResult(Result):
    action: Literal["list_tasks"]
    arguments: ListArguments


class GetResult(Result):
    action: Literal["get_task"]
    arguments: TaskIdArguments


class UpdateResult(Result):
    action: Literal["update_task"]
    arguments: UpdateArguments


class StatusResult(Result):
    action: Literal["set_task_status"]
    arguments: StatusArguments


class CompleteResult(Result):
    action: Literal["complete_task"]
    arguments: TaskIdArguments


class ClarifyResult(Result):
    action: Literal["clarify"]
    arguments: ClarifyArguments


class RejectResult(Result):
    action: Literal["reject"]
    arguments: RejectArguments


ModelResult = Annotated[
    CreateResult
    | ListResult
    | GetResult
    | UpdateResult
    | StatusResult
    | CompleteResult
    | ClarifyResult
    | RejectResult,
    Field(discriminator="action"),
]


class ModelResponse(RootModel[ModelResult]):
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("Invalid JSON constant")


def validate_model_output(raw: bytes, *, minimum_confidence: float) -> ModelResult:
    if not isfinite(minimum_confidence) or not 0 <= minimum_confidence <= 1:
        raise ValueError("minimum_confidence must be between 0 and 1")
    if len(raw) > MAX_MODEL_OUTPUT_BYTES:
        raise InvalidModelOutput("Model output exceeds the size limit")
    try:
        json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_json_constant)
        result = ModelResponse.model_validate_json(raw, strict=True).root
    except (ValueError, RecursionError):
        raise InvalidModelOutput("Model output does not match the action schema") from None
    if result.confidence < minimum_confidence:
        raise InvalidModelOutput("Model output confidence is below the required threshold")
    return result
