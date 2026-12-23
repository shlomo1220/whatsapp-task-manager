import re
from datetime import datetime
from typing import Literal

from app.ai.proposals import Proposal
from app.commands.contracts import STATUS_LABELS as _STATUS_LABELS
from app.tasks.models import TaskPatch, TaskPriority, TaskStatus

PRIORITY_LABELS = {"low": "נמוכה", "normal": "רגילה", "high": "גבוהה"}
PRIORITY_VALUES: dict[str, Literal["low", "normal", "high"]] = {
    "נמוכה": "low",
    "רגילה": "normal",
    "בינונית": "normal",
    "גבוהה": "high",
}


def update_patch(proposal: Proposal, due_at: datetime | None) -> TaskPatch:
    changes: dict[str, object] = {}
    if proposal.title is not None:
        changes["title"] = proposal.title
    if proposal.notes is not None:
        changes["notes"] = proposal.notes
    if proposal.priority is not None:
        changes["priority"] = TaskPriority(proposal.priority)
    if proposal.status is not None:
        changes["status"] = TaskStatus(proposal.status)
    if proposal.due_date is not None or proposal.clear_due:
        changes["due_at"] = due_at
    return TaskPatch.model_validate(changes)


def describe_fields(proposal: Proposal) -> str:
    fields = []
    if proposal.title is not None:
        fields.append(f"שם: {proposal.title}")
    if proposal.notes is not None:
        fields.append(f"הערות: {proposal.notes or 'ללא הערות'}")
    if proposal.priority is not None:
        fields.append(f"עדיפות: {PRIORITY_LABELS[proposal.priority]}")
    if proposal.status is not None:
        fields.append(f"מצב: {_STATUS_LABELS[proposal.status]}")
    return "; ".join(fields)


def reference(message: str, identifier: int, *, reminder: bool) -> re.Match[str] | None:
    label = r"תזכורת" if reminder else r"(?:משימה|משימת|מספר)"
    return re.search(rf"{label}(?:\s+מספר)?\s*#?\s*{identifier}(?!\d)", message)
