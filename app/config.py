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
        extra="forbid",
        populate_by_name=True,
    )

    env: Literal["development", "test", "production"] = "development"
    service_name: str = "whatsapp-ai-task-manager"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    ai_enabled: bool = Field(default=False, validation_alias="AI_ENABLED")
    timezone: str = "Asia/Jerusalem"
    database_url: SecretStr | None = Field(default=None, validation_alias="DATABASE_URL")
    whatsapp_verify_token: SecretStr | None = Field(
        default=None, validation_alias="WHATSAPP_VERIFY_TOKEN"
    )
    whatsapp_app_secret: SecretStr | None = Field(
        default=None, validation_alias="WHATSAPP_APP_SECRET"
    )
    whatsapp_live_enabled: bool = Field(default=False, validation_alias="WHATSAPP_LIVE_ENABLED")
    whatsapp_access_token: SecretStr | None = Field(
        default=None, validation_alias="WHATSAPP_ACCESS_TOKEN"
    )
    whatsapp_phone_number_id: str | None = Field(
        default=None, validation_alias="WHATSAPP_PHONE_NUMBER_ID"
    )
    whatsapp_graph_api_version: str | None = Field(
        default=None, validation_alias="WHATSAPP_GRAPH_API_VERSION"
    )
    whatsapp_outbound_timeout_seconds: float = Field(
        default=10.0, ge=1.0, le=30.0, validation_alias="WHATSAPP_OUTBOUND_TIMEOUT_SECONDS"
    )
    allowed_whatsapp_number: str | None = Field(
        default=None, validation_alias="ALLOWED_WHATSAPP_NUMBER"
    )
    webhook_max_bytes: int = Field(default=64 * 1024, ge=1024, le=1024 * 1024)
    webhook_rate_limit_per_minute: int = Field(default=60, ge=1, le=1000)

    @field_validator("allowed_whatsapp_number")
    @classmethod
    def validate_allowed_whatsapp_number(cls, value: str | None) -> str | None:
        if value is not None and (not value.isdigit() or len(value) < 8 or len(value) > 15):
            raise ValueError("ALLOWED_WHATSAPP_NUMBER must contain 8-15 digits")
        return value

    @model_validator(mode="after")
    def validate_whatsapp_live_settings(self) -> "Settings":
        if self.whatsapp_live_enabled:
            missing = [
                name
                for name in (
                    "whatsapp_access_token",
                    "whatsapp_phone_number_id",
                    "whatsapp_graph_api_version",
                )
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"Missing live WhatsApp settings: {', '.join(missing)}")
            if (
                self.whatsapp_graph_api_version is not None
                and not self.whatsapp_graph_api_version.startswith("v")
            ):
                raise ValueError("WHATSAPP_GRAPH_API_VERSION must start with 'v'")
        return self

    @model_validator(mode="after")
    def validate_webhook_settings(self) -> "Settings":
        webhook_fields = (
            "whatsapp_verify_token",
            "whatsapp_app_secret",
            "allowed_whatsapp_number",
        )
        configured = [name for name in webhook_fields if getattr(self, name) is not None]
        if configured and len(configured) != len(webhook_fields):
            missing = [name for name in webhook_fields if getattr(self, name) is None]
            raise ValueError(f"Incomplete webhook settings: {', '.join(missing)}")
        return self

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.env == "production" and self.database_url is None:
            raise ValueError("Missing production settings: database_url")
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
