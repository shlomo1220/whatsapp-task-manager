from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from app.ai.proposals import Proposal


@dataclass(frozen=True)
class Pending:
    proposal: Proposal
    code: str
    expires_at: float
    task_version: int | None
    due_at: datetime | None = None
    include_reminder: bool = False
    snooze_minutes: int | None = None
    reminder_at: datetime | None = None


@dataclass(frozen=True)
class DueDraft:
    proposal: Proposal
    task_version: int | None
    description: str
    stage: Literal["date", "time", "reminder", "reminder_date", "reminder_time"]
    expires_at: float
    due_date: date | None = None
    due_at: datetime | None = None
    confirm_required: bool = True


@dataclass(frozen=True)
class SnoozeDraft:
    proposal: Proposal
    description: str
    scheduled_at: datetime
    expires_at: float
