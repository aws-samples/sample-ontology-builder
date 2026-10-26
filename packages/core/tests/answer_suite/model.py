"""An authored question, its model readings, and databases with independently stated gold."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec


@dataclass(frozen=True)
class World:
    name: str
    rows: dict[str, list[tuple]]
    expected: tuple[tuple, ...]
    why: str


@dataclass(frozen=True)
class WrongAnswer:
    name: str
    sql: str
    mistake: str


@dataclass(frozen=True)
class Reading:
    name: str
    spec: QuerySpec


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    category: str
    provenance: str
    snapshot: KnowledgeSnapshot
    readings: tuple[Reading, ...]
    worlds: tuple[World, ...]
    gold_sql: str
    wrong_answers: tuple[WrongAnswer, ...]
    columns: tuple[Literal["number", "text"], ...]
    today: date = date(2026, 10, 23)
