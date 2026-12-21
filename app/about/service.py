import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from app.about.contracts import AboutProviderResult
from app.about.knowledge import KnowledgeEntry, retrieve
from app.ai.provider import ProviderError
from app.ai.usage import DailyLimitReached, UsageTracker
from app.logging import get_logger

logger = get_logger(__name__)

UNKNOWN_REPLY = "לא מצאתי מידע מספיק לשאלה. אפשר לשאול על יכולת מסוימת של האתר?"


class AboutProvider(Protocol):
    def answer_about(
        self, question: str, passages: tuple[KnowledgeEntry, ...]
    ) -> AboutProviderResult: ...


class AboutUnavailable(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(message)


class AboutService:
    def __init__(
        self,
        entries: tuple[KnowledgeEntry, ...],
        provider: AboutProvider | None,
        usage: UsageTracker | None,
        clock: Callable[[], datetime],
    ) -> None:
        self._entries = entries
        self._provider = provider
        self._usage = usage
        self._clock = clock

    def answer(self, question: str) -> str:
        if self._provider is None or self._usage is None:
            raise AboutUnavailable(503, "המענה על האתר אינו זמין כי חיבור ה־AI אינו מופעל.")
        passages = retrieve(question, self._entries)
        if not passages:
            return UNKNOWN_REPLY
        try:
            attempt_id = self._usage.start(self._clock())
        except DailyLimitReached:
            raise AboutUnavailable(429, "הגעת למגבלת בקשות ה־AI היומית.") from None
        except sqlite3.Error:
            logger.error("About AI usage tracking unavailable")
            raise AboutUnavailable(503, "לא ניתן לבדוק את מגבלת ה־AI כרגע.") from None

        result: AboutProviderResult | None = None
        try:
            result = self._provider.answer_about(question, passages)
            if not set(result.answer.source_ids).issubset({entry.id for entry in passages}):
                raise ProviderError("AI answer referenced unavailable evidence")
        except ProviderError:
            try:
                self._usage.finish(
                    attempt_id,
                    "failed",
                    result.input_tokens if result is not None else None,
                    result.output_tokens if result is not None else None,
                )
            except sqlite3.Error:
                logger.error("About AI usage result could not be recorded")
            logger.warning("About AI provider request failed")
            raise AboutUnavailable(503, "לא הצלחתי לענות באמצעות AI כרגע.") from None
        try:
            self._usage.finish(attempt_id, "completed", result.input_tokens, result.output_tokens)
        except sqlite3.Error:
            logger.error("About AI usage result could not be recorded")
            raise AboutUnavailable(503, "לא ניתן לרשום את השימוש ב־AI כרגע.") from None
        if result.answer.status == "insufficient":
            return UNKNOWN_REPLY
        if result.answer.answer is None:
            raise AboutUnavailable(503, "לא התקבלה תשובה תקינה מה־AI.")
        return result.answer.answer
