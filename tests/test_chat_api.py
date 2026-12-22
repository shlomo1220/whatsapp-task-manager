import re

import pytest
from fastapi.testclient import TestClient


def create_without_due(client: TestClient, title: str) -> None:
    question = client.post("/api/chat", json={"message": f"צור משימה: {title}"})
    assert question.json()["mutated"] is False
    result = client.post("/api/chat", json={"message": "ללא מועד"})
    assert result.json()["mutated"] is True


def test_chat_creates_and_completes_a_task(client: TestClient) -> None:
    create_without_due(client, "לקנות חלב")

    completed = client.post("/api/chat", json={"message": "סיימתי את משימה 1"})

    assert completed.status_code == 200
    assert completed.json() == {"reply": "משימה 1 סומנה כהושלמה.", "mutated": True}


def test_deterministic_creation_asks_for_due_and_reminder_without_ai(client: TestClient) -> None:
    question = client.post("/api/chat", json={"message": "צור משימה: בדיקה"}).json()
    assert question["mutated"] is False
    assert "מתי" in question["reply"]
    question = client.post("/api/chat", json={"message": "25/12/2030 14:30"}).json()
    assert question["mutated"] is False
    assert "תזכורת" in question["reply"]
    assert client.get("/api/tasks").json()["total"] == 0
    result = client.post("/api/chat", json={"message": "כן"}).json()
    assert result["mutated"] is True
    assert "25/12/2030 14:30" in result["reply"]
    assert client.get("/api/tasks/1").json()["due_at"] == "2030-12-25T12:30:00Z"
    listed = client.post("/api/chat", json={"message": "הצג תזכורות"}).json()
    assert "תזכורת 1" in listed["reply"]

    question = client.post("/api/chat", json={"message": "נודניק תזכורת 1"}).json()
    assert "לכמה זמן" in question["reply"]
    preview = client.post("/api/chat", json={"message": "10 דקות"}).json()
    match = re.search(r"אשר ([0-9a-f]{6})", preview["reply"])
    assert match is not None
    result = client.post("/api/chat", json={"message": f"אשר {match.group(1)}"}).json()
    assert result["mutated"] is True


def test_cancelling_deterministic_creation_does_not_save_task(client: TestClient) -> None:
    client.post("/api/chat", json={"message": "צור משימה: בדיקה"})
    assert client.post("/api/chat", json={"message": "ביטול"}).json()["mutated"] is False
    assert client.get("/api/tasks").json()["total"] == 0


def test_deterministic_creation_does_not_silently_save_date_as_title(client: TestClient) -> None:
    response = client.post("/api/chat", json={"message": "צור משימה: לשטוף את הבית למחר"}).json()
    assert response["mutated"] is False
    assert "מועד" in response["reply"]
    assert client.get("/api/tasks").json()["total"] == 0


@pytest.mark.parametrize(
    "message",
    [
        "צור משימה להגיש טופס ב-20 ביוני 2026 בשעה 09:00",
        "צור משימה: להגיש טופס ב-20/06/2026 09:00",
    ],
)
def test_deterministic_creation_extracts_explicit_due_time(
    client: TestClient, message: str
) -> None:
    response = client.post("/api/chat", json={"message": message}).json()
    assert not response["mutated"] and "תזכורת" in response["reply"]
    assert client.get("/api/tasks").json()["total"] == 0
    result = client.post("/api/chat", json={"message": "לא"}).json()
    assert result["mutated"]
    task = client.get("/api/tasks/1").json()
    assert task["title"] == "להגיש טופס"
    assert task["due_at"] == "2026-06-20T06:00:00Z"


def test_deterministic_creation_rejects_nonexistent_local_time(client: TestClient) -> None:
    response = client.post(
        "/api/chat", json={"message": "צור משימה לצאת מהבית ב-27 במרץ 2026 בשעה 02:30"}
    ).json()
    assert not response["mutated"] and "אינה קיימת" in response["reply"]
    assert client.get("/api/tasks").json()["total"] == 0


@pytest.mark.parametrize(
    "message",
    [
        "צור משימה בדיקה ב-25 באוקטובר 2026 בשעה 01:30",
        "צור משימה בדיקה ב-31/02/2026 09:00",
        "צור משימה בדיקה למחר ב-20/06/2026 09:00",
        "צור משימה בדיקה לא ב-20 ביוני 2026 בשעה 09:00",
        "צור משימה בדיקה ב-18 ביוני 2026 ב-20 ביוני 2026 בשעה 09:00",
    ],
)
def test_deterministic_creation_rejects_ambiguous_or_invalid_date(
    client: TestClient, message: str
) -> None:
    response = client.post("/api/chat", json={"message": message}).json()
    assert not response["mutated"]
    assert client.get("/api/tasks").json()["total"] == 0


def test_chat_returns_supported_commands_for_unrecognized_text(client: TestClient) -> None:
    response = client.post("/api/chat", json={"message": "תעשה משהו"})

    assert response.status_code == 200
    assert response.json()["mutated"] is False
    assert "צור משימה" in response.json()["reply"]


def test_chat_rejects_empty_or_oversized_messages(client: TestClient) -> None:
    empty = client.post("/api/chat", json={"message": "   "})
    oversized = client.post("/api/chat", json={"message": "א" * 2001})

    assert empty.status_code == 422
    assert oversized.status_code == 422


def test_chat_reports_missing_task_without_server_error(client: TestClient) -> None:
    response = client.post("/api/chat", json={"message": "סיימתי את משימה 900"})

    assert response.status_code == 200
    assert response.json() == {
        "reply": "לא מצאתי משימה עם המספר הזה. בדוק את המספר ונסה שוב.",
        "mutated": False,
    }


def test_task_list_supports_search_status_and_pagination(client: TestClient) -> None:
    create_without_due(client, "לקנות חלב")
    create_without_due(client, "לשלם חשבון")
    client.post("/api/chat", json={"message": "סיימתי את משימה 1"})

    response = client.get("/api/tasks?q=חלב&status=done&limit=1&offset=0")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["title"] == "לקנות חלב"
    assert response.json()["items"][0]["status"] == "done"


def test_task_list_rejects_invalid_pagination(client: TestClient) -> None:
    response = client.get("/api/tasks?limit=101")

    assert response.status_code == 422


def test_task_detail_and_patch_support_safe_task_updates(client: TestClient) -> None:
    create_without_due(client, "לקבוע פגישה")

    detail = client.get("/api/tasks/1")
    assert detail.status_code == 200
    assert detail.json()["title"] == "לקבוע פגישה"

    updated = client.patch(
        "/api/tasks/1",
        json={
            "title": "לקבוע פגישה עם הצוות",
            "notes": "לשלוח זימון",
            "priority": "high",
            "due_at": "2026-01-11T12:00:00+02:00",
            "status": "in_progress",
        },
    )

    assert updated.status_code == 200
    assert updated.json()["title"] == "לקבוע פגישה עם הצוות"
    assert updated.json()["notes"] == "לשלוח זימון"
    assert updated.json()["priority"] == "high"
    assert updated.json()["due_at"] == "2026-01-11T10:00:00Z"
    assert updated.json()["status"] == "in_progress"

    reopened = client.patch("/api/tasks/1", json={"status": "todo"})
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "todo"

    cleared_due_at = client.patch("/api/tasks/1", json={"due_at": None})
    assert cleared_due_at.status_code == 200
    assert cleared_due_at.json()["due_at"] is None


def test_task_mutations_reject_missing_or_invalid_requests(client: TestClient) -> None:
    missing_detail = client.get("/api/tasks/900")
    missing = client.patch("/api/tasks/900", json={"title": "משימה"})
    empty_patch = client.patch("/api/tasks/1", json={})
    invalid_status = client.patch("/api/tasks/1", json={"status": "unknown"})
    null_title = client.patch("/api/tasks/1", json={"title": None})
    naive_due_at = client.patch("/api/tasks/1", json={"due_at": "2026-01-11T12:00:00"})

    assert missing_detail.status_code == 404
    assert missing.status_code == 404
    assert empty_patch.status_code == 422
    assert invalid_status.status_code == 422
    assert null_title.status_code == 422
    assert naive_due_at.status_code == 422
