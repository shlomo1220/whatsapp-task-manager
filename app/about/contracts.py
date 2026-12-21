from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GroundedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["answered", "insufficient"]
    answer: str | None = Field(max_length=1200)
    source_ids: list[str] = Field(max_length=3)

    @model_validator(mode="after")
    def validate_evidence(self) -> "GroundedAnswer":
        if self.status == "answered" and (not self.answer or not self.source_ids):
            raise ValueError("An answer requires text and evidence")
        if self.status == "insufficient" and (self.answer is not None or self.source_ids):
            raise ValueError("An insufficient answer must not include text or evidence")
        return self


@dataclass(frozen=True)
class AboutProviderResult:
    answer: GroundedAnswer
    input_tokens: int | None
    output_tokens: int | None
