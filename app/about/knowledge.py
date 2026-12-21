import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class KnowledgeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z_]+$")
    aliases: list[str] = Field(min_length=1, max_length=30)
    text: str = Field(min_length=1, max_length=1000)


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w]+", " ", without_marks).split())


@lru_cache(maxsize=1)
def load_knowledge() -> tuple[KnowledgeEntry, ...]:
    path = Path(__file__).with_name("knowledge.json")
    entries = TypeAdapter(list[KnowledgeEntry]).validate_python(
        json.loads(path.read_text(encoding="utf-8"))
    )
    if not entries or len({entry.id for entry in entries}) != len(entries):
        raise ValueError("Knowledge entries must have unique identifiers")
    if any(not _normalize(alias) for entry in entries for alias in entry.aliases):
        raise ValueError("Knowledge aliases must not be empty")
    return tuple(entries)


def retrieve(question: str, entries: tuple[KnowledgeEntry, ...]) -> tuple[KnowledgeEntry, ...]:
    normalized = _normalize(question)
    ranked: list[tuple[int, KnowledgeEntry]] = []
    for entry in entries:
        scores = [
            len(alias.split())
            for value in entry.aliases
            if (alias := _normalize(value))
            and re.search(rf"(?<!\w)[והבכלמש]{{0,2}}{re.escape(alias)}(?!\w)", normalized)
        ]
        if scores:
            ranked.append((max(scores), entry))
    ranked.sort(key=lambda item: (-item[0], item[1].id))
    if not ranked or (len(ranked) > 1 and ranked[0][0] == ranked[1][0]):
        return ()
    return tuple(entry for _, entry in ranked[:3])
