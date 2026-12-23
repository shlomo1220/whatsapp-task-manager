from datetime import datetime

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.ai.handler import AIHandler
from app.commands.contracts import (
    CommandResult,
    CompleteTaskCommand,
    CreateTaskCommand,
    ListByPriorityCommand,
    ListTodayCommand,
)
from app.commands.deterministic import DeterministicCommandHandler, parse_deterministic
from app.tasks.models import TaskPatch, TaskPriority, TaskStatus
from app.tasks.service import TaskConflictError, TaskService


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def reject_blank_message(cls, value: str) -> str:
        if not value:
            raise ValueError("message must not be blank")
        return value


class ChatResponse(BaseModel):
    reply: str
    mutated: bool


class TaskRow(BaseModel):
    id: int
    title: str
    notes: str
    status: TaskStatus
    priority: TaskPriority
    due_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class TaskDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    confirmed: bool


class TaskListResponse(BaseModel):
    items: list[TaskRow]
    total: int
    limit: int
    offset: int


def _unsupported_command() -> CommandResult:
    return CommandResult(
        text=("כרגע אפשר לכתוב:\n• צור משימה: לקנות חלב\n• מה יש לי היום\n• סיימתי את משימה 1"),
        mutated=False,
    )


def create_chat_router(
    handler: DeterministicCommandHandler,
    task_service: TaskService,
    ai_handler: AIHandler | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/tasks", response_model=TaskListResponse)
    def list_tasks(
        q: str | None = Query(default=None, max_length=100),
        status: TaskStatus | None = None,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        deleted: bool = False,
    ) -> TaskListResponse:
        search = q.strip() if q is not None else None
        tasks, total = task_service.list_tasks(
            search or None, status, limit, offset, deleted=deleted
        )
        return TaskListResponse(
            items=[TaskRow.model_validate(task.model_dump()) for task in tasks],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.get("/tasks/{task_id}", response_model=TaskRow)
    def get_task(task_id: int = Path(ge=1)) -> TaskRow:
        task = task_service.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return TaskRow.model_validate(task.model_dump())

    @router.patch("/tasks/{task_id}", response_model=TaskRow)
    def update_task(patch: TaskPatch, task_id: int = Path(ge=1)) -> TaskRow:
        try:
            task = task_service.update(task_id, patch)
        except LookupError as error:
            raise HTTPException(status_code=404, detail="Task not found") from error
        except TaskConflictError as error:
            raise HTTPException(
                status_code=409,
                detail="Task changed or its current state does not allow this update.",
            ) from error
        return TaskRow.model_validate(task.model_dump())

    def change_deletion(request: TaskDeletionRequest, task_id: int, *, deleted: bool) -> TaskRow:
        if not request.confirmed:
            raise HTTPException(status_code=400, detail="Action must be confirmed")
        try:
            task = task_service.set_deleted(
                task_id, deleted=deleted, expected_version=request.expected_version
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="Task not found") from error
        except TaskConflictError as error:
            raise HTTPException(status_code=409, detail="Task has changed") from error
        return TaskRow.model_validate(task.model_dump())

    @router.post("/tasks/{task_id}/delete", response_model=TaskRow)
    def delete_task(request: TaskDeletionRequest, task_id: int = Path(ge=1)) -> TaskRow:
        return change_deletion(request, task_id, deleted=True)

    @router.post("/tasks/{task_id}/restore", response_model=TaskRow)
    def restore_task(request: TaskDeletionRequest, task_id: int = Path(ge=1)) -> TaskRow:
        return change_deletion(request, task_id, deleted=False)

    @router.post("/chat", response_model=ChatResponse)
    def send_message(request: ChatRequest) -> ChatResponse:
        if ai_handler is not None:
            confirmation = ai_handler.confirmation(request.message)
            if confirmation is not None:
                return ChatResponse(reply=confirmation.text, mutated=confirmation.mutated)
        result: CommandResult | None
        try:
            command = parse_deterministic(request.message)
            if isinstance(command, CreateTaskCommand) and ai_handler is not None:
                result = ai_handler.start_deterministic_creation(command.title)
            else:
                result = handler.handle(request.message)
                if result is not None and ai_handler is not None:
                    if isinstance(command, CompleteTaskCommand) and result.mutated:
                        ai_handler.note_discussed_task(command.task_id)
                    elif isinstance(command, ListTodayCommand | ListByPriorityCommand):
                        ai_handler.note_discussed_task(None)
        except LookupError:
            result = CommandResult(
                text="לא מצאתי משימה עם המספר הזה. בדוק את המספר ונסה שוב.",
                mutated=False,
            )
        except ValueError:
            result = CommandResult(
                text="לא ניתן לבצע את הפעולה במצב הנוכחי של המשימה.",
                mutated=False,
            )

        if result is None and ai_handler is not None:
            result = ai_handler.handle(request.message)
        response = result if result is not None else _unsupported_command()
        return ChatResponse(reply=response.text, mutated=response.mutated)

    return router
