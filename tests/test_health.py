import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings


def test_health_requires_no_external_services(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "whatsapp-ai-task-manager",
        "environment": "test",
    }
    assert response.headers["X-Correlation-ID"]


def test_health_preserves_valid_correlation_id(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Correlation-ID": "phase-1-test"})

    assert response.headers["X-Correlation-ID"] == "phase-1-test"


def test_production_requires_external_secrets() -> None:
    with pytest.raises(ValidationError, match="Missing production settings"):
        Settings(env="production")
