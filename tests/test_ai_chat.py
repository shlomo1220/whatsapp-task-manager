import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openai import APITimeoutError, OpenAI, OpenAIError
from pydantic import SecretStr, ValidationError
from pydantic_settings import SettingsConfigDict

from app.ai.handler import AIHandler
from app.ai.proposals import Proposal
from app.ai.provider import OpenAIProvider, ProviderError, ProviderFailure, ProviderResult
from app.ai.usage import DailyLimitReached, UsageTracker
from app.chat import create_chat_router
from app.commands.deterministic import DeterministicCommandHandler
from app.config import Settings
from app.main import create_app
from app.persistence.in_memory import InMemoryTaskRepository
from app.reminders.service import ReminderService
from app.tasks.models import TaskDraft, TaskPatch, TaskPriority, TaskStatus
from app.tasks.service import TaskService

NOW = datetime(2026, 6, 15, 8, tzinfo=UTC)


class FakeProvider:
    def __init__(self, proposal: Proposal) -> None:
        self.proposal = proposal
        self.calls = 0

    def propose(self, message: str) -> ProviderResult:
        self.calls += 1
        return ProviderResult(self.proposal, input_tokens=12, output_tokens=7)

    def close(self) -> None:
        return None


def build_client(
    tmp_path: Path,
    proposal: Proposal,
    repository: InMemoryTaskRepository | None = None,
    now: datetime = NOW,
) -> tuple[TestClient, FakeProvider, TaskService]:
    repository = repository or InMemoryTaskRepository()
    tasks = TaskService(repository, lambda: now)
    provider = FakeProvider(proposal)
    usage = UsageTracker(tmp_path / "usage.sqlite3", 100, "Asia/Jerusalem")
    ai = AIHandler(
        provider, usage, tasks, lambda: now, ReminderService(repository, tasks, lambda: now)
    )
    app = FastAPI()
    app.include_router(
        create_chat_router(
            DeterministicCommandHandler(tasks, lambda: now, "Asia/Jerusalem"), tasks, ai
        )
    )
    return TestClient(app), provider, tasks


def confirmation_code(reply: str) -> str:
    match = re.search(r"אשר ([0-9a-f]{6})", reply)
    assert match is not None
    return match.group(1)


def test_ai_create_requires_confirmation_and_only_runs_once(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="לקנות לחם", task_id=None, confidence=0.99)
    client, provider, tasks = build_client(tmp_path, proposal)

    question = client.post("/api/chat", json={"message": "תוסיף לי לקנות לחם"}).json()
    assert question["mutated"] is False
    preview = client.post("/api/chat", json={"message": "ללא מועד"}).json()
    assert preview["mutated"] is False
    assert "לקנות לחם" in preview["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0

    code = confirmation_code(preview["reply"])
    assert client.post("/api/chat", json={"message": "אשר שגוי"}).json()["mutated"] is False
    confirmed = client.post("/api/chat", json={"message": f"אשר {code}"}).json()
    assert confirmed["mutated"] is True
    assert tasks.get(1) is not None
    assert client.post("/api/chat", json={"message": f"אשר {code}"}).json()["mutated"] is False
    assert provider.calls == 1


def test_plain_confirmation_prompts_for_code_without_losing_proposal(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="לקנות חלב", task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)

    client.post("/api/chat", json={"message": "תוסיף לי לקנות חלב"})
    preview = client.post("/api/chat", json={"message": "ללא מועד"}).json()
    code = confirmation_code(preview["reply"])
    for text in ("אשר", "מאשר להכניס את החלב לרשימה"):
        reply = client.post("/api/chat", json={"message": text}).json()
        assert reply["mutated"] is False
        assert f"אשר {code}" in reply["reply"]
    assert provider.calls == 1
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0

    confirmed = client.post("/api/chat", json={"message": f"אשר {code}"}).json()
    assert confirmed["mutated"] is True
    assert tasks.get(1) is not None


def test_exact_commands_skip_ai_and_uncertain_output_cannot_mutate(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="משימה שגויה", task_id=None, confidence=0.1)
    client, provider, tasks = build_client(tmp_path, proposal)

    question = client.post("/api/chat", json={"message": "צור משימה: בדיקה"}).json()
    assert question["mutated"] is False
    assert client.post("/api/chat", json={"message": "ללא מועד"}).json()["mutated"]
    assert provider.calls == 0
    response = client.post("/api/chat", json={"message": "משהו לא ברור"}).json()
    assert response["mutated"] is False
    assert provider.calls == 1
    assert tasks.list_tasks(None, None, 20, 0)[1] == 1


def test_changed_task_cannot_be_confirmed(tmp_path: Path) -> None:
    proposal = Proposal(action="complete", title=None, task_id=1, confidence=1.0)
    client, _, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="לקרוא מסמך"))
    preview = client.post("/api/chat", json={"message": "סמן כהושלמה את מספר 1"}).json()
    code = confirmation_code(preview["reply"])
    tasks.update(1, TaskPatch(title="משימה ששונתה"))

    response = client.post("/api/chat", json={"message": f"אשר {code}"}).json()
    assert response["mutated"] is False
    task = tasks.get(1)
    assert task is not None and task.status is TaskStatus.TODO


def test_ai_completion_requires_confirmation_and_can_be_cancelled(tmp_path: Path) -> None:
    proposal = Proposal(action="complete", title=None, task_id=1, confidence=1.0)
    client, _, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="לקרוא מסמך"))
    preview = client.post("/api/chat", json={"message": "סמן כהושלמה את מספר 1"}).json()
    code = confirmation_code(preview["reply"])
    assert client.post("/api/chat", json={"message": "ביטול"}).json()["mutated"] is False
    assert client.post("/api/chat", json={"message": f"אשר {code}"}).json()["mutated"] is False

    preview = client.post("/api/chat", json={"message": "סמן כהושלמה את מספר 1"}).json()
    confirmed = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert confirmed["mutated"] is True
    task = tasks.get(1)
    assert task is not None and task.status is TaskStatus.DONE


def test_ai_cannot_invent_task_id(tmp_path: Path) -> None:
    proposal = Proposal(action="complete", title=None, task_id=1, confidence=1.0)
    client, _, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="בדיקה"))
    response = client.post("/api/chat", json={"message": "סמן את זה כהושלם"}).json()
    assert response["mutated"] is False
    assert "מספר" in response["reply"]


@pytest.mark.parametrize(
    "message",
    ["תסמן את המשימה של הבנק כהושלמה", "תעדכן את המשימה לעדיפות גבוהה"],
)
def test_ambiguous_task_mutation_is_rejected_before_provider(tmp_path: Path, message: str) -> None:
    proposal = Proposal(action="complete", title=None, task_id=1, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="בדיקה"))
    response = client.post("/api/chat", json={"message": message}).json()
    assert not response["mutated"] and "מספר" in response["reply"]
    assert provider.calls == 0
    task = tasks.get(1)
    assert task is not None and task.status is TaskStatus.TODO


def test_permanent_deletion_is_rejected_before_provider(tmp_path: Path) -> None:
    proposal = Proposal(action="delete", title=None, task_id=1, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="בדיקה"))
    response = client.post("/api/chat", json={"message": "מחק את משימה 1 לצמיתות"}).json()
    assert not response["mutated"] and "אינה נתמכת" in response["reply"]
    assert provider.calls == 0
    assert tasks.get(1) is not None


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("קבע את משימה 1 ל-25 באוקטובר 2026 בשעה 01:30", "אינה חד־משמעית"),
        ("קבע את משימה 1 ל-25/10/2026 01:30", "אינה חד־משמעית"),
        ("קבע את משימה 1 ל-27/03/2026 02:30", "אינה קיימת"),
    ],
)
def test_invalid_dst_update_is_rejected_before_provider(
    tmp_path: Path, message: str, expected: str
) -> None:
    proposal = Proposal(
        action="update",
        title=None,
        task_id=1,
        due_date="2026-10-25",
        due_time="01:30",
        confidence=1.0,
    )
    client, provider, tasks = build_client(
        tmp_path, proposal, now=datetime(2026, 10, 24, 8, tzinfo=UTC)
    )
    tasks.create(TaskDraft(title="בדיקה"))
    response = client.post("/api/chat", json={"message": message}).json()
    assert not response["mutated"] and expected in response["reply"]
    assert provider.calls == 0
    task = tasks.get(1)
    assert task is not None and task.due_at is None


def test_ai_cannot_use_an_explicitly_negated_date(tmp_path: Path) -> None:
    proposal = Proposal(
        action="update",
        title=None,
        task_id=1,
        due_date="2026-06-18",
        due_time="18:30",
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="בדיקה"))
    response = client.post(
        "/api/chat", json={"message": "תזיז את משימה 1 לא ב-18 ביוני 2026 בשעה 18:30"}
    ).json()
    assert not response["mutated"] and "תאריך מדויק" in response["reply"]
    task = tasks.get(1)
    assert task is not None and task.due_at is None


def test_ai_get_requires_an_explicit_task_number(tmp_path: Path) -> None:
    proposal = Proposal.model_validate(
        {"action": "get", "title": None, "task_id": 1, "confidence": 1.0}
    )
    client, _, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="בדיקה"))

    rejected = client.post("/api/chat", json={"message": "פתח את המשימה"}).json()
    assert not rejected["mutated"] and "מספר" in rejected["reply"]
    response = client.post("/api/chat", json={"message": "פתח את משימה 1"}).json()
    assert not response["mutated"] and "משימה 1: בדיקה" in response["reply"]


@pytest.mark.parametrize(
    ("action", "task_id", "reason"),
    [
        ("delete", 1, "unsupported_action"),
        ("clarify", None, "unsupported_action"),
        ("reject", None, "ambiguous_time"),
    ],
)
def test_proposal_rejects_incompatible_reasons(
    action: str, task_id: int | None, reason: str
) -> None:
    with pytest.raises(ValidationError):
        Proposal.model_validate(
            {
                "action": action,
                "title": None,
                "task_id": task_id,
                "confidence": 1.0,
                "reason": reason,
            }
        )


def test_last_discussed_task_can_be_prioritized_and_deleted(tmp_path: Path) -> None:
    proposal = Proposal(action="clarify", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "צור משימה: בדיקה"})
    assert client.post("/api/chat", json={"message": "ללא מועד"}).json()["mutated"]

    preview = client.post("/api/chat", json={"message": "תעביר אותו לדחוף"}).json()
    assert not preview["mutated"]
    assert "משימה 1" in preview["reply"] and "גבוהה" in preview["reply"]
    task = tasks.get(1)
    assert task is not None and task.priority == "normal"
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None and task.priority == "high"

    preview = client.post("/api/chat", json={"message": "תמחק את המשימה האחרונה"}).json()
    assert not preview["mutated"] and "משימה 1" in preview["reply"]
    assert tasks.get(1) is not None
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    assert tasks.get(1) is None and tasks.get_deleted(1) is not None
    assert provider.calls == 0


@pytest.mark.parametrize(
    "message",
    ["תעביר לעדיפות גבוהה", "את המשימה האחרונה תעביר לעדיפות גבוהה"],
)
def test_last_discussed_task_can_change_priority_without_model(
    tmp_path: Path, message: str
) -> None:
    proposal = Proposal(action="clarify", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "צור משימה: בדיקה"})
    client.post("/api/chat", json={"message": "ללא מועד"})

    preview = client.post("/api/chat", json={"message": message}).json()
    assert not preview["mutated"] and "משימה 1" in preview["reply"]
    assert "גבוהה" in preview["reply"]
    original = tasks.get(1)
    assert original is not None and original.priority == "normal"
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None and task.priority == "high"
    assert provider.calls == 0


@pytest.mark.parametrize(
    "message",
    ["את המשימה האחרונה שים בעדיפות בינונית", "שים את המשימה האחרונה בעדיפות בינונית"],
)
def test_last_discussed_task_can_change_to_medium_priority_without_model(
    tmp_path: Path, message: str
) -> None:
    proposal = Proposal(action="clarify", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "צור משימה: בדיקה"})
    client.post("/api/chat", json={"message": "ללא מועד"})
    tasks.update(1, TaskPatch(priority=TaskPriority.HIGH))

    preview = client.post("/api/chat", json={"message": message}).json()
    assert not preview["mutated"] and "משימה 1" in preview["reply"]
    assert "רגילה" in preview["reply"]
    original = tasks.get(1)
    assert original is not None and original.priority == "high"
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None and task.priority == "normal"
    assert provider.calls == 0


def test_medium_priority_requires_a_recent_task(tmp_path: Path) -> None:
    proposal = Proposal(action="clarify", title=None, task_id=None, confidence=1.0)
    client, provider, _ = build_client(tmp_path, proposal)
    response = client.post(
        "/api/chat", json={"message": "את המשימה האחרונה שים בעדיפות בינונית"}
    ).json()
    assert not response["mutated"] and "מספר" in response["reply"]
    assert provider.calls == 0


def test_implicit_priority_requires_a_recent_task(tmp_path: Path) -> None:
    proposal = Proposal(action="clarify", title=None, task_id=None, confidence=1.0)
    client, provider, _ = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "תעביר לעדיפות גבוהה"}).json()
    assert not response["mutated"] and "מספר" in response["reply"]
    assert provider.calls == 0


def test_last_discussed_reference_requires_unambiguous_context(tmp_path: Path) -> None:
    proposal = Proposal(action="list", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="ראשונה"))
    tasks.create(TaskDraft(title="שנייה"))

    response = client.post("/api/chat", json={"message": "תמחק את המשימה האחרונה"}).json()
    assert not response["mutated"] and "מספר" in response["reply"]
    client.post("/api/chat", json={"message": "צור משימה: שלישית"})
    client.post("/api/chat", json={"message": "ללא מועד"})
    client.post("/api/chat", json={"message": "הצג את כל המשימות"})
    response = client.post("/api/chat", json={"message": "תמחק את המשימה האחרונה"}).json()
    assert not response["mutated"] and "מספר" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 3
    assert provider.calls == 1


def test_last_discussed_means_mentioned_not_last_created(tmp_path: Path) -> None:
    proposal = Proposal(action="complete", title=None, task_id=1, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="ראשונה"))
    tasks.create(TaskDraft(title="שנייה"))
    preview = client.post("/api/chat", json={"message": "סמן כהושלמה את משימה 1"}).json()
    assert "משימה 1" in preview["reply"]
    client.post("/api/chat", json={"message": "ביטול"})

    preview = client.post("/api/chat", json={"message": "תמחק את המשימה האחרונה"}).json()
    assert "משימה 1" in preview["reply"]
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    assert tasks.get_deleted(1) is not None
    assert tasks.get(2) is not None
    assert provider.calls == 1


def test_ai_can_use_resolved_last_discussed_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal = Proposal(action="complete", title=None, task_id=1, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "צור משימה: בדיקה"})
    client.post("/api/chat", json={"message": "ללא מועד"})
    propose = Mock(wraps=provider.propose)
    monkeypatch.setattr(provider, "propose", propose)

    preview = client.post("/api/chat", json={"message": "סמן אותו כהושלם בבקשה"}).json()
    assert not preview["mutated"] and "משימה 1" in preview["reply"]
    propose.assert_called_once_with("סמן משימה 1 כהושלם בבקשה")
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None and task.status is TaskStatus.DONE


def test_ai_update_previews_fields_and_requires_fresh_confirmation(tmp_path: Path) -> None:
    proposal = Proposal(
        action="update",
        title="שם חדש",
        task_id=1,
        notes="הערה מעודכנת",
        priority="high",
        status="in_progress",
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal)
    original = tasks.create(TaskDraft(title="שם ישן"))

    preview = client.post("/api/chat", json={"message": "עדכן את משימה 1"}).json()
    assert preview["mutated"] is False
    for text in ("שם ישן", "שם חדש", "הערה מעודכנת", "גבוהה", "בתהליך"):
        assert text in preview["reply"]
    assert tasks.get(1) == original
    response = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert response["mutated"] is True
    updated = tasks.get(1)
    assert updated is not None
    assert (updated.title, updated.notes, updated.priority, updated.status) == (
        "שם חדש",
        "הערה מעודכנת",
        "high",
        TaskStatus.IN_PROGRESS,
    )

    preview = client.post("/api/chat", json={"message": "עדכן את משימה 1"}).json()
    tasks.update(1, TaskPatch(notes="שינוי אחר"))
    response = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert response["mutated"] is False
    latest = tasks.get(1)
    assert latest is not None and latest.notes == "שינוי אחר"


def test_ai_search_filters_results_without_mutation(tmp_path: Path) -> None:
    proposal = Proposal(
        action="list", title=None, task_id=None, search="חלב", status="todo", confidence=1.0
    )
    client, _, tasks = build_client(tmp_path, proposal)
    tasks.create(TaskDraft(title="לקנות חלב"))
    tasks.create(TaskDraft(title="לקנות לחם"))

    response = client.post("/api/chat", json={"message": "מצא משימות חלב לביצוע"}).json()
    assert response["mutated"] is False
    assert "לקנות חלב" in response["reply"]
    assert "לקנות לחם" not in response["reply"]


def test_ai_update_due_keeps_existing_reminders_and_warns_user(tmp_path: Path) -> None:
    proposal = Proposal(
        action="update",
        title=None,
        task_id=1,
        due_date="2026-06-16",
        due_time="14:30",
        confidence=1.0,
    )
    repository = InMemoryTaskRepository()
    client, _, tasks = build_client(tmp_path, proposal, repository)
    task = tasks.create(TaskDraft(title="בדיקה", due_at=NOW))
    reminders = ReminderService(repository, tasks, lambda: NOW)
    reminder = reminders.create_for_task(task.id, NOW)

    preview = client.post("/api/chat", json={"message": "עדכן את משימה 1 למחר ב14:30"}).json()
    assert "תזכורות קיימות לא ישתנו" in preview["reply"]
    assert "16/06/2026 14:30" in preview["reply"]
    response = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert response["mutated"] is True
    updated = tasks.get(task.id)
    assert updated is not None
    assert updated.due_at == datetime(2026, 6, 16, 11, 30, tzinfo=UTC)
    assert reminders.get(reminder.id) == reminder


def test_ai_create_asks_for_missing_time_and_reminder_before_confirmation(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create", title="לשטוף את הבית", task_id=None, due_date="2026-06-16", confidence=1.0
    )
    repository = InMemoryTaskRepository()
    client, provider, tasks = build_client(tmp_path, proposal, repository)
    question = client.post("/api/chat", json={"message": "תכניס למחר לשטוף את הבית"}).json()
    assert question["mutated"] is False
    assert "שעה" in question["reply"]
    question = client.post("/api/chat", json={"message": "14:30"}).json()
    assert "תזכורת" in question["reply"]
    preview = client.post("/api/chat", json={"message": "כן"}).json()
    assert "16/06/2026 14:30" in preview["reply"]
    assert "תזכורת" in preview["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0
    confirmed = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert confirmed["mutated"] is True
    task = tasks.get(1)
    assert task is not None and task.due_at == datetime(2026, 6, 16, 11, 30, tzinfo=UTC)
    assert repository.list_reminders(100)[0].scheduled_at == task.due_at
    assert provider.calls == 1


def test_create_date_reply_can_also_set_priority(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="בדיקה", task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "תוסיף משימה בדיקה"})
    question = client.post("/api/chat", json={"message": "מחר ב4:56 בעדיפות גבוהה"}).json()
    assert not question["mutated"] and "תזכורת" in question["reply"]
    preview = client.post("/api/chat", json={"message": "כן"}).json()
    assert "16/06/2026 04:56" in preview["reply"] and "גבוהה" in preview["reply"]
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None and task.priority == "high"
    assert task.due_at == datetime(2026, 6, 16, 1, 56, tzinfo=UTC)
    assert provider.calls == 1


def test_due_date_prompt_explains_that_only_one_choice_is_allowed(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="בדיקה", task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "תוסיף משימה בדיקה"})
    response = client.post("/api/chat", json={"message": "מחר 14:00 או 25/12/2026 14:00"}).json()
    assert not response["mutated"] and "מועד אחד" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0
    assert provider.calls == 1


def test_ai_create_for_one_hour_from_now(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proposal = Proposal(
        action="create",
        title="בדיקה",
        task_id=None,
        due_date="2026-06-15",
        due_time="12:00",
        confidence=1.0,
    )
    client, provider, tasks = build_client(tmp_path, proposal)
    propose = Mock(wraps=provider.propose)
    monkeypatch.setattr(provider, "propose", propose)
    response = client.post("/api/chat", json={"message": "תוסיף לשעה הבאה בדיקה"}).json()
    assert not response["mutated"] and "תזכורת" in response["reply"]
    propose.assert_called_once_with("תוסיף 15/06/2026 12:00 בדיקה")
    preview = client.post("/api/chat", json={"message": "לא"}).json()
    assert "15/06/2026 12:00" in preview["reply"]
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None and task.due_at == datetime(2026, 6, 15, 9, tzinfo=UTC)


def test_ai_create_accepts_explicit_single_digit_hour(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create",
        title="בדיקה",
        task_id=None,
        due_date="2026-06-16",
        due_time="04:56",
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "תוסיף מחר ב4:56 בדיקה"}).json()
    assert not response["mutated"] and "תזכורת" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_does_not_match_a_single_digit_inside_another_hour(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create",
        title="בדיקה",
        task_id=None,
        due_date="2026-06-16",
        due_time="04:56",
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "תוסיף מחר ב14:56 בדיקה"}).json()
    assert not response["mutated"] and "שעה" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


@pytest.mark.parametrize(
    "message",
    [
        "תוסיף בעוד שעה וחצי בדיקה",
        "תוסיף בעוד שעה \u05d5-30 דקות בדיקה",
        "תוסיף לשעה הבאה מחר בדיקה",
        "תוסיף לשעה הבאה ב22:00 בדיקה",
    ],
)
def test_ambiguous_relative_hour_does_not_guess(tmp_path: Path, message: str) -> None:
    proposal = Proposal(action="create", title="בדיקה", task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": message}).json()
    assert not response["mutated"] and "מועד" in response["reply"]
    assert provider.calls == 0
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


@pytest.mark.parametrize(
    ("now", "due_date", "due_time", "reply"),
    [
        (datetime(2026, 6, 15, 20, 30, tzinfo=UTC), "2026-06-16", "00:30", "תזכורת"),
        (datetime(2026, 3, 26, 23, 30, tzinfo=UTC), "2026-03-27", "03:30", "תזכורת"),
        (datetime(2026, 10, 24, 21, 30, tzinfo=UTC), "2026-10-25", "01:30", "אינה חד־משמעית"),
    ],
)
def test_next_hour_handles_midnight_and_dst(
    tmp_path: Path, now: datetime, due_date: str, due_time: str, reply: str
) -> None:
    proposal = Proposal(
        action="create",
        title="בדיקה",
        task_id=None,
        due_date=due_date,
        due_time=due_time,
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal, now=now)
    response = client.post("/api/chat", json={"message": "תוסיף לשעה הבאה בדיקה"}).json()
    assert not response["mutated"] and reply in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_create_with_weekday_and_urgent_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal = Proposal(
        action="create",
        title="משימת בדיקה",
        task_id=None,
        priority="high",
        due_date="2026-06-17",
        due_time="23:45",
        confidence=1.0,
    )
    client, provider, tasks = build_client(tmp_path, proposal)
    propose = Mock(wraps=provider.propose)
    monkeypatch.setattr(provider, "propose", propose)

    question = client.post(
        "/api/chat", json={"message": "תוסיף ליום רביעי משימת בדיקה בשעה 23:45 דחוף"}
    ).json()
    assert not question["mutated"] and "תזכורת" in question["reply"]
    propose.assert_called_once_with("תוסיף ל17/06/2026 משימת בדיקה בשעה 23:45 דחוף")
    preview = client.post("/api/chat", json={"message": "לא"}).json()
    assert "17/06/2026 23:45" in preview["reply"] and "גבוהה" in preview["reply"]
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    task = tasks.get(1)
    assert task is not None
    assert task.due_at == datetime(2026, 6, 17, 20, 45, tzinfo=UTC)
    assert task.priority == "high"


@pytest.mark.parametrize(
    "message",
    [
        "תוסיף ליום שני משימת בדיקה",
        "תוסיף ליום רביעי הבא משימת בדיקה",
        "תוסיף בשבוע הבא ביום רביעי משימת בדיקה",
        "תוסיף לא ביום רביעי משימת בדיקה",
        "תוסיף בכל יום רביעי משימת בדיקה",
        "תוסיף ליום רביעי או יום חמישי משימת בדיקה",
    ],
)
def test_ambiguous_weekday_asks_for_date_without_calling_provider(
    tmp_path: Path, message: str
) -> None:
    proposal = Proposal(action="create", title="בדיקה", task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)

    response = client.post("/api/chat", json={"message": message}).json()
    assert not response["mutated"] and "תאריך" in response["reply"]
    assert provider.calls == 0
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_cannot_invent_a_different_weekday_date(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create", title="בדיקה", task_id=None, due_date="2026-06-18", confidence=1.0
    )
    client, _, tasks = build_client(tmp_path, proposal)

    response = client.post("/api/chat", json={"message": "תוסיף ליום רביעי בדיקה"}).json()
    assert not response["mutated"] and "תאריך" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_weekday_is_accepted_when_answering_due_date_prompt(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="בדיקה", task_id=None, confidence=1.0)
    client, _, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "תוסיף בדיקה"})
    question = client.post("/api/chat", json={"message": "יום רביעי 23:45"}).json()
    assert not question["mutated"] and "תזכורת" in question["reply"]
    preview = client.post("/api/chat", json={"message": "לא"}).json()
    assert "17/06/2026 23:45" in preview["reply"]
    assert client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()["mutated"]
    assert tasks.get(1) is not None


def test_weekday_embedded_in_exact_creation_is_not_saved_in_title(tmp_path: Path) -> None:
    proposal = Proposal(action="clarify", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "צור משימה: בדיקה ביום רביעי"}).json()
    assert not response["mutated"] and "שם המשימה" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0
    assert provider.calls == 0


def test_application_wires_mocked_ai_date_and_reminder_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class IsolatedSettings(Settings):
        model_config = SettingsConfigDict(env_file=None)

    proposal = Proposal(
        action="create", title="לשטוף את הבית", task_id=None, due_date="2026-06-16", confidence=1.0
    )
    provider = FakeProvider(proposal)
    monkeypatch.setattr("app.main.OpenAIProvider", lambda *args, **kwargs: provider)
    monkeypatch.setattr(
        "app.main.UsageTracker",
        lambda path, limit, timezone: UsageTracker(tmp_path / "usage.sqlite3", limit, timezone),
    )
    settings = IsolatedSettings(
        env="test",
        storage_backend="memory",
        database_url=None,
        ai_enabled=True,
        ai_allow_live_requests=True,
        openai_api_key=SecretStr("test-only-key"),
    )
    with TestClient(create_app(settings, lambda: NOW)) as client:
        question = client.post("/api/chat", json={"message": "תכניס למחר לשטוף את הבית"}).json()
        assert "שעה" in question["reply"]
        client.post("/api/chat", json={"message": "14:30"})
        preview = client.post("/api/chat", json={"message": "כן"}).json()
        assert client.get("/api/tasks").json()["total"] == 0
        response = client.post(
            "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
        ).json()
        assert response["mutated"] is True
        assert client.get("/api/tasks/1").json()["due_at"] == "2026-06-16T11:30:00Z"
        listed = client.post("/api/chat", json={"message": "הצג תזכורות"}).json()
        assert "לשטוף את הבית" in listed["reply"]
    assert provider.calls == 1


def test_ai_rejects_nonexistent_local_time_without_mutation(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create", title="בדיקה", task_id=None, due_date="2026-03-27", confidence=1.0
    )
    client, _, tasks = build_client(tmp_path, proposal)
    client.post("/api/chat", json={"message": "צור למועד 27/03/2026 בדיקה"})
    reply = client.post("/api/chat", json={"message": "02:30"}).json()
    assert reply["mutated"] is False
    assert "אינה קיימת" in reply["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_create_without_date_asks_and_allows_explicit_no_date(tmp_path: Path) -> None:
    proposal = Proposal(action="create", title="בדיקה", task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    question = client.post("/api/chat", json={"message": "תוסיף בדיקה"}).json()
    assert "מתי" in question["reply"]
    preview = client.post("/api/chat", json={"message": "ללא מועד"}).json()
    assert "ללא מועד" in preview["reply"]
    confirmed = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert confirmed["mutated"] is True
    task = tasks.get(1)
    assert task is not None and task.due_at is None
    assert provider.calls == 1


def test_ai_create_can_choose_a_separate_reminder_time(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create", title="בדיקה", task_id=None, due_date="2026-06-16", confidence=1.0
    )
    repository = InMemoryTaskRepository()
    client, _, tasks = build_client(tmp_path, proposal, repository)
    client.post("/api/chat", json={"message": "תוסיף למחר בדיקה"})
    client.post("/api/chat", json={"message": "14:30"})
    question = client.post("/api/chat", json={"message": "מועד אחר"}).json()
    assert "מתי להזכיר" in question["reply"]
    preview = client.post("/api/chat", json={"message": "16/06/2026 13:30"}).json()
    assert "16/06/2026 14:30" in preview["reply"]
    assert "16/06/2026 13:30" in preview["reply"]
    response = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert response["mutated"] is True
    task = tasks.get(1)
    assert task is not None and task.due_at == datetime(2026, 6, 16, 11, 30, tzinfo=UTC)
    assert repository.list_reminders(100)[0].scheduled_at == datetime(
        2026, 6, 16, 10, 30, tzinfo=UTC
    )


def test_ai_refuses_date_not_mentioned_by_user(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create", title="בדיקה", task_id=None, due_date="2026-06-16", confidence=1.0
    )
    client, _, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "תוסיף בדיקה"}).json()
    assert response["mutated"] is False
    assert "תאריך" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_refuses_incorrect_interpretation_of_tomorrow(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create", title="בדיקה", task_id=None, due_date="2026-06-17", confidence=1.0
    )
    client, _, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "תוסיף למחר בדיקה"}).json()
    assert response["mutated"] is False
    assert "תאריך" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_does_not_invent_a_time_the_user_did_not_supply(tmp_path: Path) -> None:
    proposal = Proposal(
        action="create",
        title="בדיקה",
        task_id=None,
        due_date="2026-06-16",
        due_time="09:00",
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal)
    response = client.post("/api/chat", json={"message": "תוסיף למחר בדיקה"}).json()
    assert response["mutated"] is False
    assert "שעה" in response["reply"]
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0


def test_ai_reminder_listing_and_snooze_require_explicit_duration_and_confirmation(
    tmp_path: Path,
) -> None:
    repository = InMemoryTaskRepository()
    proposal = Proposal(action="list_reminders", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal, repository)
    task = tasks.create(TaskDraft(title="לקרוא מסמך", due_at=NOW))
    reminders = ReminderService(repository, tasks, lambda: NOW)
    reminder = reminders.create_for_task(task.id, NOW)

    listed = client.post("/api/chat", json={"message": "הצג תזכורות"}).json()
    assert listed["mutated"] is False
    assert "תזכורת 1" in listed["reply"]
    assert "לקרוא מסמך" in listed["reply"]

    provider.proposal = Proposal(
        action="snooze_reminder",
        title=None,
        task_id=None,
        reminder_id=reminder.id,
        confidence=1.0,
    )
    question = client.post("/api/chat", json={"message": "נודניק תזכורת 1"}).json()
    assert "לכמה זמן" in question["reply"]
    assert reminders.get(reminder.id) == reminder
    preview = client.post("/api/chat", json={"message": "10 דקות"}).json()
    assert preview["mutated"] is False
    assert reminders.get(reminder.id) == reminder
    result = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert result["mutated"] is True
    snoozed = reminders.get(reminder.id)
    assert snoozed is not None and snoozed.scheduled_at == NOW + timedelta(minutes=10)


def test_ai_snooze_cannot_confirm_a_changed_reminder(tmp_path: Path) -> None:
    repository = InMemoryTaskRepository()
    proposal = Proposal(
        action="snooze_reminder",
        title=None,
        task_id=None,
        reminder_id=1,
        confidence=1.0,
    )
    client, _, tasks = build_client(tmp_path, proposal, repository)
    task = tasks.create(TaskDraft(title="בדיקה", due_at=NOW))
    reminders = ReminderService(repository, tasks, lambda: NOW)
    reminder = reminders.create_for_task(task.id, NOW)
    preview = client.post("/api/chat", json={"message": "דחה תזכורת 1 ל-10 דקות"}).json()
    changed = reminders.snooze(reminder.id, 20, reminder.scheduled_at)
    response = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert response["mutated"] is False
    assert reminders.get(reminder.id) == changed


def test_ai_update_rejects_empty_or_unrelated_fields() -> None:
    with pytest.raises(ValidationError):
        Proposal(action="update", title=None, task_id=1, confidence=1.0)
    with pytest.raises(ValidationError):
        Proposal(action="delete", title=None, task_id=1, priority="high", confidence=1.0)


def test_ai_soft_delete_and_restore_require_confirmation(tmp_path: Path) -> None:
    proposal = Proposal(action="delete", title=None, task_id=1, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    original = tasks.create(TaskDraft(title="בדיקה"))

    preview = client.post("/api/chat", json={"message": "מחק את משימה 1"}).json()
    assert tasks.get(1) == original
    result = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert result["mutated"] is True
    assert tasks.get(1) is None
    assert tasks.get_deleted(1) is not None

    provider.proposal = Proposal(action="restore", title=None, task_id=1, confidence=1.0)
    preview = client.post("/api/chat", json={"message": "שחזר את משימה 1"}).json()
    assert tasks.get(1) is None
    result = client.post(
        "/api/chat", json={"message": f"אשר {confirmation_code(preview['reply'])}"}
    ).json()
    assert result["mutated"] is True
    assert tasks.get(1) is not None


def test_task_deletion_api_requires_confirmation_and_fresh_version(tmp_path: Path) -> None:
    proposal = Proposal(action="list", title=None, task_id=None, confidence=1.0)
    client, _, tasks = build_client(tmp_path, proposal)
    task = tasks.create(TaskDraft(title="בדיקה"))
    url = f"/api/tasks/{task.id}/delete"

    assert client.post(url, json={"confirmed": False, "expected_version": 1}).status_code == 400
    assert client.post(url, json={"confirmed": True, "expected_version": 2}).status_code == 409
    assert tasks.get(task.id) is not None
    assert client.post(url, json={"confirmed": True, "expected_version": 1}).status_code == 200
    assert client.get("/api/tasks").json()["total"] == 0
    deleted = client.get("/api/tasks?deleted=true").json()
    assert deleted["total"] == 1
    assert deleted["items"][0]["id"] == task.id
    restored = client.post(
        f"/api/tasks/{task.id}/restore",
        json={"confirmed": True, "expected_version": deleted["items"][0]["version"]},
    )
    assert restored.status_code == 200
    assert client.get("/api/tasks").json()["total"] == 1


def test_provider_failure_is_recorded_and_does_not_mutate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    proposal = Proposal(action="list", title=None, task_id=None, confidence=1.0)
    client, provider, tasks = build_client(tmp_path, proposal)
    monkeypatch.setattr(
        provider,
        "propose",
        Mock(
            side_effect=ProviderError("sensitive details", category=ProviderFailure.INVALID_OUTPUT)
        ),
    )

    response = client.post("/api/chat", json={"message": "תן לי את הרשימה"}).json()

    assert response["mutated"] is False
    assert tasks.list_tasks(None, None, 20, 0)[1] == 0
    assert "invalid_output" in caplog.text
    assert "sensitive details" not in caplog.text
    with sqlite3.connect(tmp_path / "usage.sqlite3") as connection:
        assert connection.execute("SELECT outcome FROM ai_attempts").fetchone() == ("failed",)


def test_daily_limit_persists_and_counts_failed_attempts(tmp_path: Path) -> None:
    path = tmp_path / "usage.sqlite3"
    first = UsageTracker(path, 100, "Asia/Jerusalem")
    for _ in range(100):
        attempt = first.start(NOW)
        first.finish(attempt, "failed", None, None)

    second = UsageTracker(path, 100, "Asia/Jerusalem")
    with pytest.raises(DailyLimitReached):
        second.start(NOW)
    second.start(NOW + timedelta(days=1))
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM ai_attempts").fetchone() == (101,)


def test_provider_uses_structured_output_without_real_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal = Proposal(action="list", title=None, task_id=None, confidence=1.0)
    parse = Mock(
        return_value=SimpleNamespace(
            status="completed",
            output_parsed=proposal,
            usage=SimpleNamespace(input_tokens=12, output_tokens=7),
        )
    )
    constructor = Mock(return_value=SimpleNamespace(responses=SimpleNamespace(parse=parse)))
    monkeypatch.setattr("app.ai.provider.OpenAI", constructor)

    result = OpenAIProvider("test-only-key").propose("הצג את המשימות")

    assert result.proposal == proposal
    assert parse.call_args.kwargs["store"] is False
    assert parse.call_args.kwargs["max_output_tokens"] == 256
    assert constructor.call_args.kwargs["max_retries"] == 0


def test_provider_rejects_incomplete_response_without_real_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse = Mock(return_value=SimpleNamespace(status="incomplete", output_parsed=None))
    monkeypatch.setattr(
        "app.ai.provider.OpenAI",
        Mock(return_value=SimpleNamespace(responses=SimpleNamespace(parse=parse))),
    )
    with pytest.raises(ProviderError):
        OpenAIProvider("test-only-key").propose("בדיקה")


def test_provider_does_not_expose_sdk_error_details(monkeypatch: pytest.MonkeyPatch) -> None:
    parse = Mock(side_effect=OpenAIError("sensitive provider details"))
    monkeypatch.setattr(
        "app.ai.provider.OpenAI",
        Mock(return_value=SimpleNamespace(responses=SimpleNamespace(parse=parse))),
    )
    with pytest.raises(ProviderError) as error:
        OpenAIProvider("test-only-key").propose("בדיקה")
    assert "sensitive provider details" not in str(error.value)
    assert error.value.category is ProviderFailure.PROVIDER_ERROR


def test_provider_classifies_invalid_output_without_exposing_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError) as invalid:
        Proposal.model_validate({"action": "sensitive invalid value"})
    parse = Mock(side_effect=invalid.value)
    monkeypatch.setattr(
        "app.ai.provider.OpenAI",
        Mock(return_value=SimpleNamespace(responses=SimpleNamespace(parse=parse))),
    )
    with pytest.raises(ProviderError) as error:
        OpenAIProvider("test-only-key").propose("בדיקה")
    assert error.value.category is ProviderFailure.INVALID_OUTPUT
    assert "sensitive invalid value" not in str(error.value)


def test_provider_classifies_timeout_without_exposing_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx2.Request("POST", "https://example.invalid/sensitive")
    parse = Mock(side_effect=APITimeoutError(request=request))
    monkeypatch.setattr(
        "app.ai.provider.OpenAI",
        Mock(return_value=SimpleNamespace(responses=SimpleNamespace(parse=parse))),
    )
    with pytest.raises(ProviderError) as error:
        OpenAIProvider("test-only-key").propose("בדיקה")
    assert error.value.category is ProviderFailure.TIMEOUT
    assert "sensitive" not in str(error.value)


def test_real_sdk_parses_structured_response_with_mock_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        assert body["store"] is False
        assert body["text"]["format"]["strict"] is True
        assert body["model"] == "gpt-6-luna"
        required = body["text"]["format"]["schema"]["required"]
        assert {"due_date", "due_time", "clear_due", "reminder_id", "snooze_minutes"} <= set(
            required
        )
        return httpx2.Response(
            200,
            json={
                "id": "test-response",
                "object": "response",
                "created_at": 1,
                "status": "completed",
                "model": "gpt-6-luna",
                "output": [
                    {
                        "id": "test-message",
                        "type": "message",
                        "status": "completed",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "annotations": [],
                                "text": json.dumps(
                                    {
                                        "action": "create",
                                        "title": "לקנות לחם",
                                        "task_id": None,
                                        "confidence": 0.95,
                                        "notes": None,
                                        "priority": None,
                                        "status": None,
                                        "search": None,
                                        "due_date": "2026-06-16",
                                        "due_time": None,
                                        "clear_due": False,
                                        "reminder_id": None,
                                        "snooze_minutes": None,
                                    }
                                ),
                            }
                        ],
                    }
                ],
                "usage": {"input_tokens": 12, "output_tokens": 7, "total_tokens": 19},
            },
            request=request,
        )

    client = httpx2.Client(transport=httpx2.MockTransport(respond))
    monkeypatch.setattr(
        "app.ai.provider.OpenAI", lambda **kwargs: OpenAI(http_client=client, **kwargs)
    )
    try:
        result = OpenAIProvider("test-only-key").propose("תוסיף לי לקנות לחם")
    finally:
        client.close()
    assert result.proposal.title == "לקנות לחם"
    assert result.proposal.due_date == "2026-06-16"
    assert result.input_tokens == 12
