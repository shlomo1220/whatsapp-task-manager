from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic_settings import SettingsConfigDict

from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    class TestSettings(Settings):
        model_config = SettingsConfigDict(env_file=None)

    return TestSettings(
        env="test",
        storage_backend="memory",
        database_url=None,
        ai_enabled=False,
        ai_allow_live_requests=False,
        openai_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client
