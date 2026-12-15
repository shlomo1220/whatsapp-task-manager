from pydantic import BaseModel, ConfigDict, Field


class WebhookText(BaseModel):
    model_config = ConfigDict(extra="ignore")

    body: str = Field(min_length=1, max_length=4096)


class WebhookMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    from_: str = Field(alias="from", min_length=5, max_length=32)
    id: str = Field(min_length=1, max_length=255)
    timestamp: str = Field(min_length=1, max_length=20)
    type: str = Field(min_length=1, max_length=32)
    text: WebhookText | None = None


class WebhookMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    display_phone_number: str | None = None
    phone_number_id: str | None = None


class WebhookValue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    metadata: WebhookMetadata | None = None
    messages: list[WebhookMessage] = Field(default_factory=list, max_length=50)
    statuses: list[dict[str, object]] = Field(default_factory=list, max_length=100)


class WebhookChange(BaseModel):
    model_config = ConfigDict(extra="ignore")

    field: str
    value: WebhookValue


class WebhookEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    changes: list[WebhookChange] = Field(max_length=50)


class WebhookPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    object: str
    entry: list[WebhookEntry] = Field(max_length=50)

    def inbound_messages(self) -> list[WebhookMessage]:
        return [
            message
            for entry in self.entry
            for change in entry.changes
            if change.field == "messages"
            for message in change.value.messages
        ]

    @property
    def has_status_events_only(self) -> bool:
        return not self.inbound_messages() and any(
            change.value.statuses
            for entry in self.entry
            for change in entry.changes
            if change.field == "messages"
        )

    def validate_business_event(self) -> None:
        if self.object != "whatsapp_business_account":
            raise ValueError("Unsupported webhook object")
