"""What each path that answers a question gives back, and how the question went
through them: the QuerySpec first, then Ontop, then SQL the model writes."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from core.knowledge.model import KnowledgeSnapshot, TermRef
from core.query.asked_outputs import AskedOutput
from core.query.column_schema import ColumnSchema, read_schema
from core.query.explored import Explored
from core.query.notes import Note
from core.query.read import Read
from core.query.result_window import ResultWindow
from core.query.said import Said
from core.query.told_parts import ToldPart

# What a path that writes its own query says it could not answer for want of (Undefined),
# of one of two kinds, each asked back its own way when no path answers (answer.
# _asked_undefined). A word of the question whose meaning (a formula, a threshold, which
# rows count) nothing it read defines: the asker tells it, so it is asked with no options
# (2026-12-04: formulas the writer made up, "Data Size / Duration", were offered as the
# options, picked, and the real definition was never told). Or a value no column stores
# that the catalog's columns give in more than one way the asker should pick (the price
# some rows later in time order: BIRD-Interact s2b crypto_7): asked with those ways, each
# kept only as it reads columns the catalog holds. Or the number a formula reads each value
# of a column as (a number for each grade) that no one gave: asked with concrete mappings
# the writer proposes, none applied until the asker picks or agrees to one (an assumption of
# the analysis, said in its answers, never kept in the knowledge: 2026-12-05 ruling).
UNDEFINED_FIELD = (
    "answerable이 false일 때, 그 이유가 다음 조각일 때만 조각마다 하나씩 적습니다: (1) meaning: "
    "질문 속 말의 뜻(공식, 계산식, 기준값, 가중치, 어떤 행을 세는지, 크기 없이 물은 상위·하위 "
    "선택의 행 수)이 카탈로그, 용어, 문서, 앞선 대화 어디에도 없음. 컬럼들로 계산할 수 있어 "
    "보여도 그 말의 공식·기준은 사용자가 알려 줄 것이라 options는 비움; (2) derivable: 질문이 "
    "무슨 값인지는 말했지만(예: 네 시간 뒤의 가격) 그 값을 저장한 컬럼이 없고, 카탈로그의 "
    "컬럼으로 그 값을 얻는 방법이 둘 이상이라 사용자가 골라야 함(예: 시간 순으로 몇 행 뒤의 "
    "값, 그 시각 이후 첫 행의 값); (3) mapping: 계산이 컬럼의 값마다 읽을 수(등급마다의 "
    "점수 등)를 질문, 사용자의 답, 문서, 용어, 지표 어디에서도 받지 못함. 값의 순서만으로는 "
    "수를 정하지 않는다. options에 값마다 수를 빠짐없이 적은 구체적인 대응 2~3개(way에 그 "
    "대응, refers에 그 컬럼): 사용자가 고르거나 동의하기 전에는 어느 것도 쓰지 않는다. "
    "그런 뜻이나 방법을 스스로 지어내 답하지 말고 여기에 적어 되묻습니다. "
    "데이터 어디에도 없고 얻을 방법도 없거나, 조인이 없거나, 표현할 수 없는 계산이면 비웁니다"
)


class DerivedWay(BaseModel):
    """One way the catalog's columns give a value no column stores (Undefined, derivable)."""

    way: str = Field(
        description=(
            "그 값을 얻는 방법 한 줄(컬럼과 계산을 말로), 질문한 언어로(reader_language가 "
            "있으면 그 언어)"
        )
    )
    refers: list[TermRef] = Field(
        default=[], description="그 방법이 읽는 카탈로그의 테이블·컬럼, 카탈로그에 적힌 그대로"
    )


class Undefined(BaseModel):
    term: str = Field(description="질문 속의 그 말 그대로")
    kind: Literal["meaning", "derivable", "mapping"] = Field(
        default="meaning",
        description=(
            "meaning: 그 말의 뜻·공식·기준을 사용자가 알려 줘야 함(1). derivable: 질문이 말한 "
            "값을 카탈로그의 컬럼으로 얻는 방법 중 사용자가 골라야 함(2). mapping: 컬럼의 값마다 "
            "읽을 수를 사용자가 정하거나 제안 중에서 골라야 함(3)"
        ),
    )
    question: str = Field(
        description=(
            "그 조각(말의 뜻, 또는 그 값을 얻는 방법)을 사용자에게 되묻는 질문 한 문장, "
            "질문한 언어로(reader_language가 있으면 그 언어)"
        )
    )
    options: list[DerivedWay] = Field(
        default=[],
        max_length=4,
        description=(
            "kind가 derivable일 때: 카탈로그의 컬럼으로 그 값을 얻는 방법들(둘 이상), 각각 "
            "읽는 컬럼과 함께. mapping일 때: 제안하는 대응들, 각각 값마다의 수와 그 컬럼. "
            "meaning이면 비움: 뜻이나 공식을 후보로 지어내지 않는다"
        ),
    )
    # What the word reads as when it is asked (Clarification.reads_as): the code's own,
    # never the writer's (its schema leaves it out). A figure left out that no one was
    # asked for is asked how it is computed (proposals.left_unasked).
    reads_as: SkipJsonSchema[Literal["computed"] | None] = Field(
        default=None, exclude_if=lambda v: v is None
    )


# What a path asked again for a doubt of its answer says when its writer keeps its SQL.
UNCHANGED = "unchanged"


class PathAnswer(BaseModel):
    status: str  # answered | not_answerable | failed | unchanged (asked again: UNCHANGED)
    sql: str = ""
    # What the path wrote before the SQL, when it is not the SQL (Ontop's SPARQL).
    source: str = ""
    columns: list[str] = []
    # Each column's type as the engine said it (QueryResult.types); "" at a position: that
    # column's not known; empty: none known. The screen shows what is not known as text.
    column_types: list[str] = []
    column_schema: ColumnSchema | None = Field(default=None, exclude_if=lambda value: value is None)
    rows: list[list[str | None]] = []
    # Its own words (a text note each), or a note the code made, coded (a send-back).
    notes: list[Note | str] = []
    message: str = ""
    # What its model's words (its reason, in `notes` or `message`) claim, quoted (said.py).
    said: list[Said] = Field(default=[], exclude_if=lambda v: not v)
    failure_code: str = Field(default="", exclude_if=lambda v: not v)
    # Not answerable for want of these words' meanings (Undefined).
    undefined: list[Undefined] = Field(default=[], exclude_if=lambda v: not v)
    # Not answerable for this kind of reason, and what of it is missing, as its writer
    # recorded them (lean.RefusedFields: data, shape); empty: not recorded.
    refused_for: str = Field(default="", exclude_if=lambda v: not v)
    lacks: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What the question asked the result to show, as the path's writer recorded it
    # (asked_outputs.py); empty: nothing recorded. Of those, the ones its result does not
    # show as asked, in the person's words: the answer says them, and a path with another
    # after it passes the question on (answer._cascade).
    outputs: list[AskedOutput] = Field(default=[], exclude_if=lambda v: not v)
    unshown: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What its writer says a person reads over each column, by the column's name (headings.py): of
    # a path whose query names them for itself alone.
    headings: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    # The parts of the definitions in hand its writer says it applied, or not (told_parts):
    # held to its SQL where the answer is assembled (answer._cascade).
    told: list[ToldPart] = Field(default=[], exclude_if=lambda v: not v)
    tokens: dict[str, int] = {}
    scanned_bytes: int = 0
    # What it read (read.py), when it answered; None: not recorded.
    read: Read | None = None
    # What its writer looked at before the SQL, learned and rests it on (explore.py), whether
    # or not it answered; None: it looked at nothing.
    explored: Explored | None = Field(default=None, exclude_if=lambda v: v is None)
    # In-process producer proof only. A stored/API/model-visible answer never carries it.
    result_window: SkipJsonSchema[ResultWindow | None] = Field(
        default=None, exclude=True, repr=False
    )
    # In-process only, as the window is. The SQL as its writer wrote it, never the row rules
    # the host adds to what runs: what its writer is told back. And its writer asked once
    # more, told what the review doubts of the answer; None: a path that has no such writer.
    _authored: str = PrivateAttr(default="")
    # In-process only: the SQL as it ran, where that is not `sql`: it held the project's default
    # filters that the person may not read (query/withheld_defaults).
    _ran: str = PrivateAttr(default="")
    _again: Callable[[str], PathAnswer] | None = PrivateAttr(default=None)

    @property
    def ran(self) -> str:
        """The SQL whose rows these are: what is counted beside them is counted on it."""
        return self._ran or self.sql

    @field_validator("column_schema", mode="before")
    @classmethod
    def _read_column_schema(cls, value: object, info: ValidationInfo) -> ColumnSchema | None:
        return read_schema(info.data.get("columns", []), value)

    @field_validator("result_window", mode="before")
    @classmethod
    def _runtime_window(cls, value: object) -> ResultWindow | None:
        if value is None or isinstance(value, ResultWindow):
            return value
        raise ValueError("result_window is in-process producer evidence")

    @model_validator(mode="after")
    def _types_parallel(self) -> Self:
        parallel_types(self.columns, self.column_types)
        if self.status != "answered":
            self.column_schema = None
        return self

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        changed = dict(update or {})
        if "column_schema" not in changed and any(
            key in changed for key in ("columns", "sql", "source")
        ):
            changed["column_schema"] = None
        copied = super().model_copy(update=changed, deep=deep)
        copied.column_schema = (
            read_schema(copied.columns, copied.column_schema)
            if copied.status == "answered"
            else None
        )
        return copied


def parallel_types(columns: list[str], column_types: list[str]) -> None:
    """Column types are not known (none) or one for each column, in its place: a list of
    another length would say a column's type of another column."""
    if column_types and len(column_types) != len(columns):
        raise ValueError(f"column_types has {len(column_types)} types for {len(columns)} columns")


def types_for(columns: list[str], types: tuple[str, ...] | list[str]) -> list[str]:
    """The engine's types of a result's columns, as they are: none when it said none, or
    not one for each column."""
    return list(types) if len(types) == len(columns) else []


class Fallthrough(BaseModel):
    """A path that did not answer, and why: what the QuerySpec should learn next."""

    engine: str  # queryspec | ontop | direct
    # The kind of reason, to group by: a shape the spec cannot say, a compile or run
    # failure, figures that came back empty, a path that said it cannot answer.
    kind: str
    reason: str
    # The compiler's refusal code when it is why (plan.unplanned, plan.crash, …): what
    # `knoria_ops fallthroughs` counts by.
    code: str = ""
    # The shape the model named when the spec could not say it; for plan.unplanned, the
    # place in the spec the plan does not compute yet (unplanned_field, never a value).
    shape: str = ""
    sql: str = ""
    # A doubt's difference (query/review.py), the question's words for it and, for a
    # condition, the column it is on: what the answer's gate reads of a doubt.
    difference: str = ""
    stated: str = ""
    column: str = ""
    # What the answer shows of it when a later path answered and its reason denies a step
    # that answer's SQL takes (claims.attempt_shown): a neutral word on the attempt; the
    # reason itself stays for the fall-through report.
    shown: Note | None = Field(default=None, exclude_if=lambda v: v is None)
    # What the path looked at before it did not answer (explore.py); None: nothing.
    explored: Explored | None = Field(default=None, exclude_if=lambda v: v is None)
    # Why it says it cannot, by kind, and what it says is missing (PathAnswer's own).
    refused_for: str = Field(default="", exclude_if=lambda v: not v)
    lacks: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # Of a question held from every later path (kind plan_refused, answer._held): the
    # plan-only construct that held it (plan_only.CONSTRUCTS: join.via, membership, ...);
    # its code and reason stay those of the failure it was held after.
    held_by: str = Field(default="", exclude_if=lambda v: not v)


@dataclass(frozen=True)
class StatedPeriod:
    """A relative period with its reference day and resulting bounds resolved by the host. Every
    later path receives the same days, even when its tables have different freshness."""

    said: str  # the question's words for it, as the intent named its kind ("어제")
    start: date
    end: date
    # The date column its days are on ("database.table.column"), when the QuerySpec path
    # chose one: a later path holds that column to them, not another date.
    column: str = ""

    def payload(self) -> dict[str, str]:
        said = {"said": self.said, "start": self.start.isoformat(), "end": self.end.isoformat()}
        return said | ({"column": self.column} if self.column else {})


def stated_periods(notes: Iterable[Note]) -> tuple[StatedPeriod, ...]:
    """The relative periods the QuerySpec path found the days of (its period.relative
    notes), a month's last week and the week before it among them (eval P case 2: the
    SQL writer, not told them, read its own seven-day weeks)."""
    return tuple(
        StatedPeriod(
            said=_said(n),
            start=date.fromisoformat(str(n.params["start"])),
            end=date.fromisoformat(str(n.params["end"])),
        )
        for n in notes
        if n.code in _PERIODS
    )


_PERIODS = ("period.relative", "period.month_last_week", "period.week_before")


def _said(n: Note) -> str:
    if n.code == "period.month_last_week":
        return f"{n.params['month']}월 마지막 주"
    if n.code == "period.week_before":
        return "그 전주"
    asked = n.params["asked"]
    return asked.text if isinstance(asked, Note) else str(asked)


# A later path's run: the question, the knowledge it is read with, the periods stated.
PathRun = Callable[[str, KnowledgeSnapshot, tuple[StatedPeriod, ...]], PathAnswer]


@dataclass(frozen=True)
class Path:
    """A later path: `run(question, snapshot, periods)`, over what its person may see.
    `periods`: the question's relative periods as code found their days, said to it as
    facts; empty when the QuerySpec path found none (the path reads dates by its rule)."""

    engine: str
    run: PathRun
