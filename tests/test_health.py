import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.config import Settings


def test_health_requires_no_external_services(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "personal-task-manager",
        "environment": "test",
    }
    assert response.headers["X-Correlation-ID"]


def test_health_preserves_valid_correlation_id(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Correlation-ID": "phase-1-test"})

    assert response.headers["X-Correlation-ID"] == "phase-1-test"


def test_production_is_rejected_until_chat_authentication_exists() -> None:
    with pytest.raises(ValidationError, match="Public deployment is disabled"):
        Settings(
            env="production",
            storage_backend="postgres",
            database_url=SecretStr("postgresql://user:secret@localhost/database"),
        )


def test_postgres_storage_requires_database_url() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL is required"):
        Settings(storage_backend="postgres", database_url=None)


def test_live_ai_requires_key_only_when_both_gates_are_enabled() -> None:
    assert Settings(ai_enabled=True, ai_allow_live_requests=False, openai_api_key=None)
    with pytest.raises(ValidationError, match="OPENAI_API_KEY is required"):
        Settings(ai_enabled=True, ai_allow_live_requests=True, openai_api_key=None)


def test_ready_reports_memory_backend(client: TestClient) -> None:
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "storage": "memory"}


def test_security_headers_are_present(client: TestClient) -> None:
    response = client.get("/health")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"


def test_http_error_includes_correlation_id(client: TestClient) -> None:
    response = client.get("/api/tasks/99999", headers={"X-Correlation-ID": "err-trace-1"})

    assert response.status_code == 404
    assert response.json()["correlation_id"] == "err-trace-1"


def test_render_host_is_allowed_and_unknown_host_is_rejected(client: TestClient) -> None:
    render_response = client.get("/health", headers={"host": "whatsapp-task-manager.onrender.com"})
    unknown_response = client.get("/health", headers={"host": "evil.example.com"})

    assert render_response.status_code == 200
    assert unknown_response.status_code == 400
