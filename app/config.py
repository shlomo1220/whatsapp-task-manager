from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="APP_",
        extra="ignore",
        populate_by_name=True,
    )

    env: Literal["development", "test", "production"] = "development"
    service_name: str = "personal-task-manager"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    ai_enabled: bool = Field(default=False, validation_alias="AI_ENABLED")
    ai_allow_live_requests: bool = Field(default=False, validation_alias="AI_ALLOW_LIVE_REQUESTS")
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    timezone: str = "Asia/Jerusalem"
    storage_backend: Literal["memory", "postgres"] = Field(
        default="memory", validation_alias="APP_STORAGE_BACKEND"
    )
    database_url: SecretStr | None = Field(default=None, validation_alias="APP_DATABASE_URL")

    @model_validator(mode="after")
    def validate_storage_settings(self) -> "Settings":
        if self.storage_backend == "postgres" and self.database_url is None:
            raise ValueError("APP_DATABASE_URL is required when APP_STORAGE_BACKEND=postgres")
        if self.ai_enabled and self.ai_allow_live_requests:
            if self.openai_api_key is None or not self.openai_api_key.get_secret_value().strip():
                raise ValueError("OPENAI_API_KEY is required when live AI is enabled")
        if self.env == "production":
            raise ValueError(
                "Public deployment is disabled until chat authentication is implemented"
            )
        return self

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown timezone: {value}") from exc
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
