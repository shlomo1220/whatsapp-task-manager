from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.about.service import AboutService, AboutUnavailable


class AboutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if not value or len(value.encode("utf-8")) > 2000:
            raise ValueError("Question is blank or exceeds the UTF-8 size limit")
        return value


class AboutResponse(BaseModel):
    reply: str


def create_about_router(service: AboutService) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.post("/about", response_model=AboutResponse)
    def ask_about(request: AboutRequest) -> AboutResponse:
        try:
            return AboutResponse(reply=service.answer(request.question))
        except AboutUnavailable as error:
            raise HTTPException(status_code=error.status_code, detail=error.message) from None

    return router
