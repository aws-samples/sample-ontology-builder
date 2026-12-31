"""QuerySpec: what a question asks for, in terms of the knowledge snapshot.

The model writes only this; the compiler decides tables, joins and SQL. Every number it
holds is finite (FiniteFloat): one past every finite one (a model's 1e999, a NaN) is
refused where it is written, never compiled nor read as exact.
"""

import hashlib
import json
from calendar import monthrange
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal, Self, cast, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    TypeAdapter,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema
from pydantic_core import PydanticCustomError

from core.analysis.interpret import Aggregation, FilterOp
from core.knowledge.chosen_dates import MOST, as_named
from core.knowledge.identifiers import TABLE_ID, column_parts
from core.knowledge.model import TermRef
from core.query.asked_outputs import OUTPUTS_FIELD, AskedOutput
from core.query.asked_words import IN_READER_LANGUAGE
from core.query.restricting_words import RESTRICTING_FIELD, Restricting
from core.query.rules_unheld import RULES_UNHELD_FIELD
from core.query.said import SAID_FIELD, Said

_VIA = (
    "이 컬럼에 도달하는 역할을 명시할 때 카탈로그의 조인 id를 순서대로 적는다. "
    "예: 출발 공항과 도착 공항 중 출발 관계. 비우면 유일한 경로만 자동으로 따른다"
)
# A column by its name: a date chosen among several of its table's by the one name it has
# (core.knowledge.chosen_dates), however that is written.
ColumnName = Annotated[str, AfterValidator(as_named)]


class Condition(BaseModel):
    table: str
    column: ColumnName
    via: list[str] = Field(default=[], max_length=32, description=_VIA)
    op: FilterOp
    value: str | list[str] = Field(
        default="",
        description="코드 컬럼이면 이름이 아니라 코드 값. between은 [낮은 값, 높은 값], "
        "like는 %를 쓴 패턴: 대소문자를 가리지 않고 '%낱말%'은 그 낱말 전체로 맞추므로 "
        "낱말의 일부(첫 글자를 뺀 꼴)가 아니라 개념의 낱말을 온전히 쓰고, 여러 낱말로 된 "
        "개념은 낱말마다 조건을 따로 둔다. is null·is not null은 비움",
    )
    code_set: str | None = Field(
        default=None,
        description="이 컬럼의 코드가 코드 묶음(code_sets의 id)에 드는지(op in) 들지 않는지"
        "(op not in): 그 날의 묶음으로 본다. 이때 value는 비움",
    )
    # A value the catalog says is held on day after day (`dynamics: sticky`) is read one
    # of two ways, said each time (query/sticky.py): those who entered it that day, or
    # those holding it. Any other value takes none.
    reading: Literal["entries", "holders"] | None = Field(
        default=None,
        description="dynamics가 sticky인 값에만, =·in일 때 반드시: entries(그날 새로 그 값이 "
        "된 대상, 전날은 아님) 또는 holders(그날 그 값인 대상). 그 밖의 값에는 비움",
    )
    # The concept a person defined whose definition the code placed this condition for
    # (query/defined_concepts.py): taken out and placed again from the knowledge read, so a
    # spec kept is held to the definition as it is now. Never the model's: its schema leaves
    # it out.
    defined: SkipJsonSchema[str | None] = None


class ColumnRef(BaseModel):
    table: str = Field(description="database.table")
    column: ColumnName
    via: list[str] = Field(default=[], max_length=32, description=_VIA)

    @model_validator(mode="before")
    @classmethod
    def _written_as_text(cls, value: Any) -> Any:
        """A column written as "database.table.column" is read as that column."""
        if (
            isinstance(value, str)
            and (value.count(".") >= 2 or TABLE_ID.fullmatch(value.partition(".")[0]))
            and "." in value
        ):
            table, column = column_parts(value)
            return {"table": table, "column": column}
        return value


class MembershipBridge(BaseModel):
    """Two declared child-to-parent relationships of a membership table."""

    model_config = ConfigDict(extra="forbid")

    table: str
    entity_join: str = Field(min_length=1)
    category_join: str = Field(min_length=1)


class Membership(BaseModel):
    """Versioned classification by an entity's explicitly selected memberships."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    entity: ColumnRef
    bridge: MembershipBridge
    time_basis: Literal["current", "event_time"]
    null_policy: Literal["keep"]

    @model_validator(mode="before")
    @classmethod
    def _version_is_an_integer(cls, value: Any) -> Any:
        if isinstance(value, dict) and "version" in value and type(value["version"]) is not int:
            raise PydanticCustomError("membership_version", "membership.version must be an integer")
        return value

    @model_validator(mode="after")
    def _writer_is_enabled(self, info: ValidationInfo) -> Self:
        context = info.context or {}
        if context.get("model") and context.get("membership") is not True:
            raise PydanticCustomError("membership_forbidden", "membership authoring is not enabled")
        return self


class Window(BaseModel):
    """A period relative to each row: its own date within days of another date (a
    purchase within 90 days of its player's signup, sessions in the 7 days before its
    game's latest patch).

    The other date is a column the row joins to, or one picked from another table's rows
    of the same subject (the latest patch of the session's game, a player's first
    purchase).
    """

    column: ColumnRef = Field(description="세는 행의 시간 컬럼")
    anchor: ColumnRef = Field(
        description="기준이 되는 시간 컬럼. 조인으로 닿지 않는 "
        "테이블이면 같은 대상의 행 중에서 anchor_pick으로 고른다"
    )
    anchor_pick: Literal["latest", "earliest"] | None = Field(
        default=None,
        description="기준 테이블의 여러 행 중 고르는 것: latest(가장 최근), "
        "earliest(처음). 조인으로 닿는 한 행이면 비움",
    )
    anchor_filters: list[Condition] = Field(
        default=[], description="고를 기준 행의 조건 (기준 테이블 컬럼)"
    )
    per: str | None = Field(
        default=None,
        description="고를 때 누구의 행인지: 대상 테이블. 비우면 세는 행과 이어지는 대상",
    )
    start_days: int = Field(default=0, description="기준일로부터 시작 (포함). 이전 7일이면 -7")
    end_days: int = Field(
        description="기준일로부터 끝 (포함하지 않음). 90일 이내면 90, 이전 7일이면 0"
    )


class DatePoint(BaseModel):
    """A date of each counted row: a column it joins to, or one picked among the rows of
    its subject in another table (the player's first purchase)."""

    table: str = Field(description="database.table")
    column: ColumnName = Field(description="날짜·시간 컬럼")
    pick: Literal["latest", "earliest"] | None = Field(
        default=None,
        description="그 테이블의 여러 행 중 고를 때: earliest(처음), latest(가장 최근). "
        "조인으로 닿는 한 행이면 비움",
    )
    filters: list[Condition] = Field(default=[], description="고를 행의 조건 (그 테이블 컬럼)")
    per: str | None = Field(
        default=None, description="고를 때 누구의 행인지: 대상 테이블. 비우면 세는 행의 대상"
    )


class Between(BaseModel):
    """The time from one date of each row to another: days from signup to first purchase."""

    start: DatePoint
    end: DatePoint
    unit: Literal["day", "hour", "minute"] = "day"


class During(BaseModel):
    """Rows counted while a row of another table lasts (sales during a game's events),
    read with that row's columns: the other table's rows are periods, from a start date to
    an end date, of the same subject as the counted rows."""

    column: ColumnRef = Field(description="세는 행의 날짜·시간 컬럼")
    table: str = Field(description="기간을 가진 테이블 (database.table)")
    start: str = Field(description="그 테이블의 시작 날짜 컬럼")
    end: str = Field(description="그 테이블의 끝 날짜 컬럼 (포함)")
    per: str | None = Field(
        default=None, description="같은 대상끼리만 잇는 대상 테이블. 비우면 이어지는 대상"
    )
    filters: list[Condition] = Field(default=[], description="고를 기간 행의 조건 (그 테이블 컬럼)")


class Gap(BaseModel):
    """The time from each row to the one before it of the same subject (days between a
    player's purchases), on the measure's own table."""

    by: ColumnName = Field(description="행의 시간 컬럼 (측정값 테이블)")
    per: str = Field(description="같은 대상을 가리키는 컬럼 (측정값 테이블, 예: 대상 id)")
    unit: Literal["day", "hour", "minute"] = "day"


class Narrowed(BaseModel):
    """What a part of a spec the code expanded from a reference to a held definition carries
    where the reference says which rows it is counted on (plan/held.py), in place of a tag
    alone (Measure.held): a release that knows no such reference reads the parts as they are,
    the same numbers, never the definition without what was said beside it."""

    # As Measure.held writes it: "<id>@<digest>" on the definition's number, "#<k>" after it
    # on the k-th figure it is computed of.
    tag: str
    # The reference's own fields as JSON: what it is written back to. No model of the spec's: a
    # walk over its conditions reads each where it is counted.
    said: dict[str, Any] = {}


def _unset(value: object) -> bool:
    return value is None


def _empty(value: Sequence[object] | bool) -> bool:
    return not value


# How far apart a figure's values lie (definition table agg.spread): the squares of how far each is
# from their average, added up and divided by how many there are (`pop`) or by one less (`samp`),
# or the square root of that. The code writes one for a definition whose words say which. The
# writer is shown the others alone (_Shown): a spread it writes is refused as any word is that is
# no aggregation.
Spread = Literal["var_pop", "var_samp", "stddev_pop", "stddev_samp"]
SPREADS: frozenset[str] = frozenset(get_args(Spread))

# The most figures one limit on a subject's rows is made of.
ROWS_FIGURES = 16


class RowsFigure(BaseModel):
    """A figure of the rows a subject has in the other table that what they come to is made of
    (`RowsHaving.figures`): an aggregate of a column of that table, or of a number computed on
    each row, over the rows its own `filters` keep. It is no `Measure`: the question shows none
    of it."""

    model_config = ConfigDict(extra="forbid")

    aggregation: Aggregation | Spread
    column: str | None = Field(default=None, exclude_if=_unset)
    expression: Expression | None = Field(default=None, exclude_if=_unset)
    filters: list[Condition | ConditionTree] = Field(default=[], exclude_if=_empty)


_ComesTo = Literal["sum", "count", "count_distinct", "avg", "min", "max"]
_COMES_TO: TypeAdapter[_ComesTo] = TypeAdapter(_ComesTo)


class RowsHaving(BaseModel):
    """What a subject's rows in the other table come to, compared with a number (bought
    100 or more over a period, held 500 or more on a day): whom a population keeps
    (compiler_semantics.ko.txt, `rows_in.having`)."""

    # `made`: of a definition the code holds a question to, one aggregate of a column does not
    # say what they come to. `figures`, `formula` and `by` do; the writer is shown none of them.
    aggregation: _ComesTo | SkipJsonSchema[Literal["made"]]
    column: str | None = Field(default=None, description="그 테이블의 컬럼. 행 수(count)면 null")
    op: Literal["=", "!=", ">", ">=", "<", "<="]
    value: FiniteFloat
    figures: SkipJsonSchema[list[RowsFigure]] = Field(
        default=[], max_length=ROWS_FIGURES, exclude_if=_empty
    )
    # The number made of the figures, each by its place; None: the one figure there is.
    formula: SkipJsonSchema[FigureFormula | None] = Field(default=None, exclude_if=_unset)
    # The column that says whose each of the rows is, where the rows themselves have none: that
    # of the row each belongs to (the lines of an order, by the order's customer).
    by: SkipJsonSchema[ColumnRef | None] = Field(default=None, exclude_if=_unset)

    @field_validator("aggregation", mode="wrap")
    @classmethod
    def _made_by_the_code(
        cls, value: Any, read: ValidatorFunctionWrapHandler, info: ValidationInfo
    ) -> Any:
        """What the writer wrote is one of those it is shown, and told back as before."""
        if (info.context or {}).get("model"):
            return _COMES_TO.validate_python(value)
        return read(value)

    @model_validator(mode="after")
    def _one_form(self, info: ValidationInfo) -> Self:
        of_the_code = bool(self.figures) or self.formula is not None or self.by is not None
        if of_the_code and (info.context or {}).get("model"):
            raise PydanticCustomError("having_server_only", "figures of having are server-issued")
        if self.aggregation != "made":
            if of_the_code:
                raise PydanticCustomError("having_form", "figures are of the aggregation made")
            return self
        if not self.figures or self.column is not None:
            raise PydanticCustomError("having_form", "made is of figures, and of no column")
        reads = set(self.formula.reads()) if self.formula is not None else {0}
        if reads != set(range(len(self.figures))):
            raise PydanticCustomError("having_formula", "a formula reads each of its figures")
        return self


class Period(BaseModel):
    # A period of stated days. `quote` is the part of the question that says them, a
    # substring of it stating a year: the answer path sends a spec without one back
    # (relative_days.days_not_stated), and the plan compiler checks it. A stored spec
    # without one (written before quotes were required, or resolved from a relative
    # period) is read as it is.
    start: date
    end: date = Field(description="포함")
    column: ColumnRef | None = Field(
        default=None,
        description=(
            "기간을 거는 날짜 컬럼: 임시 집계의 테이블에 날짜 컬럼이 여럿이고 질문이 어느 날짜인지 "
            "말할 때 (7월 가입자 → 가입일). 지표는 제 날짜를 쓰므로 비워 둡니다"
        ),
    )
    quote: str | None = Field(
        default=None,
        description=(
            "이 날짜를 말한 질문의 말 그대로, 연도까지(2026년 7월, 2026-07-03~07-15). 연도 없는 "
            "날짜(7월)는 period가 아니라 period_relative"
        ),
    )
    # The words of `quote` naming its year when they write it in two digits ('26, 26년): a
    # year in four digits is read off the quote itself (plan.periods.states_year).
    year_said: str | None = Field(
        default=None,
        description="quote가 연도를 두 자리로만 말할 때 그 부분 그대로('26, 26년). 네 자리면 비움",
    )
    # Whose calendar the days are of: the civil one, or one the data or the project defines
    # (a fiscal year, its quarter), whose days are that definition's (period_calendar).
    calendar: Literal["civil", "defined"] = Field(
        default="civil",
        description="defined: 데이터나 프로젝트가 정의하는 달력의 기간(회계연도, 회계 분기, "
        "사업연도, FY2013, 2013年度). 그 밖의 날짜는 civil",
    )


class RowsIn(BaseModel):
    """Whether the counted row's subject has rows in a table (another, or the same one a
    period later): one shape wherever it is used. On the question it keeps the rows
    (players with a purchase), on a dimension it breaks them into those with and those
    without, on a measure it keeps that measure's rows (of this month's players, those
    back the next). With a period of its own and a condition on what the subject's rows
    there come to, it is a population picked first and measured elsewhere (정의 표
    `rows_in.period`, `rows_in.having`)."""

    table: str = Field(description="행이 있는지 볼 테이블 (database.table, 세는 테이블이어도 된다)")
    filters: list[Condition] = Field(default=[], description="그 테이블의 행 조건 (그 테이블 컬럼)")
    present: bool = Field(
        default=True,
        description="true: 있는 대상만, false: 없는 대상만 (차원으로 나눌 때는 쓰지 않는다)",
    )
    subject: str | None = Field(
        default=None,
        description="있는지 볼 대상의 테이블 (database.table). 비우면 세는 컬럼이 가리키는 대상",
    )
    date: str | None = Field(
        default=None,
        description="그 테이블의 날짜 컬럼: 이 행의 기간으로부터 after 기간 뒤에, 또는 이 행의 "
        "날짜(of)에서 며칠 안에(start_days, end_days) 행이 있는지 볼 때",
    )
    of: ColumnRef | None = Field(default=None, description="이 행의 날짜 컬럼 (date와 함께)")
    grain: Literal["day", "week", "month"] = "month"
    after: int = Field(default=1, description="몇 기간 뒤 (다음 달이면 1)")
    within: Literal["question", "ever"] = Field(
        default="question",
        description=(
            "그 테이블의 행을 질문 기간 안에서만 볼지(question), 기간과 상관없이 볼지(ever: "
            "한 번이라도 구매한). 다음 기간(date)을 볼 때나 제 기간(period)을 적을 때는 쓰지 "
            "않는다"
        ),
    )
    period: Period | None = Field(
        default=None,
        description=(
            "그 테이블의 행을 질문 기간이 아닌 제 기간으로 볼 때: 질문이 연도와 함께 날짜로 말한 "
            "기간, quote까지 (2026년 3월 5일 기준 등급 → 그 하루, 2026.03.01~03.04에 구매 → "
            "그 기간). 질문의 period는 측정값의 기간으로 남는다"
        ),
    )
    having: RowsHaving | None = Field(
        default=None,
        description=(
            "대상마다 그 테이블 행(filters와 기간이 남긴 행)을 집계한 값의 조건: 그 값이 조건을 "
            "만족하는 대상만 (기간 중 구매액 합계 >= 100, 그날 보유량 합계 >= 500). 그 "
            "테이블에 행이 없는 대상은 들지 않는다. 세는 행 자신의 컬럼(그 행이 가진 누적액 "
            ">= N)은 having이 아니라 filters"
        ),
    )
    # A range of days after this row's date (`of`), not a period later (compiler_semantics.ko.txt,
    # `rows_in.range`): the other rows' `date` from start_days (in) to end_days (out) days after it.
    start_days: int | None = Field(
        default=None,
        description="그 테이블의 date가 of에서 며칠 뒤의 것부터인지(그 날 포함, 앞이면 음수). 가입 "
        "뒤 2주 안에 방문한 → 0. grain·after 대신 end_days와 함께",
    )
    end_days: int | None = Field(
        default=None,
        description="며칠 뒤의 것까지인지(그 날은 포함하지 않음). 14일째까지면 15, 첫 7일이면 7",
    )

    # Conditions on that table's rows only code writes, beside `filters` (which takes a column's
    # alone): a tree a definition is, or the one row kept of each thing (OneRow).
    kept: SkipJsonSchema[list[ConditionTree]] = Field(default=[], exclude_if=_empty)
    # The concept a person defined whose rows the code required here (Condition.defined).
    defined: SkipJsonSchema[str | None] = None
    # On rows the code required for a reference to a definition decided by the rows of each
    # thing (query/held.HeldDefinition.rows_in): its tag, and what the reference said.
    narrowed: SkipJsonSchema[Narrowed | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Near(BaseModel):
    """The counted rows of `table` near a row of `target`: one its `filters` keep within
    `within_m` metres of the counted row, the straight-line distance on the sphere between
    their coordinates (each table's TableKnowledge.geo); with `present` false, those with
    none so near. `inclusive`: a target exactly that far is near (a distance at most it);
    false, only nearer (the complement of "at least so far"). A row of no coordinates is
    neither near nor not. A relation a person defined a concept by, realized by the data
    (RelationRealization), placed by the code for that concept (query/defined_concepts.py),
    never by the model: its schema leaves it out."""

    table: str
    target: str
    filters: list[Condition] = []
    within_m: FiniteFloat
    inclusive: bool = True
    present: bool = True
    # The concept it was placed for (Condition.defined), and whether its distance is the one
    # the person answered when asked (the definition said none): kept for the spec read again.
    defined: str | None = None
    answered: bool = False


class Step(BaseModel):
    label: str = Field(description="단계 이름 (예: 가입, 첫 로그인, 첫 결제)")
    filters: list[Condition] = Field(
        default=[],
        description="이 단계의 행을 가리키는 조건 (그 단계 테이블 컬럼). "
        "비우면 그 테이블의 모든 행",
    )
    table: str | None = Field(
        default=None,
        description="이 단계의 행이 다른 테이블에 있을 때 그 테이블. 비우면 퍼널 테이블",
    )
    time: str | None = Field(default=None, description="그 테이블의 시간 컬럼 (table과 함께)")
    subject: str | None = Field(
        default=None,
        description="그 테이블에서 대상을 가리키는 컬럼. 비우면 퍼널의 subject와 같은 이름",
    )


class Funnel(BaseModel):
    """How many subjects reach each step of an ordered sequence of rows, each step after
    the one before it."""

    table: str = Field(description="단계의 행들이 있는 테이블 (database.table)")
    subject: str = Field(description="대상을 가리키는 컬럼 (예: 대상 id)")
    time: str = Field(description="행의 시간 컬럼")
    steps: list[Step] = Field(min_length=2, max_length=10)


RankOp = Literal["rank", "dense_rank", "percent_rank", "cume_dist", "ntile"]
# Definition table derive.rank: each answer row's place among the rows (all of them, or
# those alike in `within`) by one of its figures, in the direction `lowest` says; a row
# of no value of the figure has no place and is not counted among them.
RANK_OPS: frozenset[str] = frozenset(get_args(RankOp))
# The places read as a fraction of the rows (0 to 1); the others are whole numbers.
FRACTION_PLACES: frozenset[str] = frozenset({"percent_rank", "cume_dist"})


ExpressionOp = Literal["+", "-", "*", "/"]
# The most nodes one formula of figures holds: a definition's own figure of a few others.
FORMULA_NODES = 64


class FigureFormula(BaseModel):
    """A number computed on each answer row from its aggregated figures (definition table
    derive.formula): a measure's figure by its place, a number, or two formulas combined by
    `op`. Exactly one of them. For a figure that no one operation of `Derived` makes: a rate
    times 100, the mean of two averages, three rates added with their weights."""

    model_config = ConfigDict(extra="forbid")

    measure: int | None = Field(default=None, ge=0, exclude_if=_unset)
    number: FiniteFloat | None = Field(default=None, exclude_if=_unset)
    op: ExpressionOp | None = Field(default=None, exclude_if=_unset)
    left: FigureFormula | None = Field(default=None, exclude_if=_unset)
    right: FigureFormula | None = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _one_node(self) -> Self:
        if sum(x is not None for x in (self.measure, self.number, self.op)) != 1:
            raise PydanticCustomError(
                "formula_node", "a formula of figures is a measure, a number, or an op"
            )
        if (self.op is None) != (self.left is None) or (self.op is None) != (self.right is None):
            raise PydanticCustomError("formula_sides", "an op combines a left and a right")
        if self.size() > FORMULA_NODES:
            raise PydanticCustomError(
                "formula_size", f"a formula of figures holds at most {FORMULA_NODES} nodes"
            )
        return self

    def size(self) -> int:
        return 1 + sum(x.size() for x in (self.left, self.right) if x is not None)

    def reads(self) -> tuple[int, ...]:
        """The places of the measures it reads, each once, as it first reads them."""
        if self.measure is not None:
            return (self.measure,)
        found = (i for x in (self.left, self.right) if x is not None for i in x.reads())
        return tuple(dict.fromkeys(found))

    def moved(self, to: Callable[[int], int]) -> FigureFormula:
        """The same formula of the measures at other places."""
        if self.measure is not None:
            return FigureFormula(measure=to(self.measure))
        if self.left is None or self.right is None:
            return self
        return self.model_copy(update={"left": self.left.moved(to), "right": self.right.moved(to)})


class Derived(BaseModel):
    """A figure made from the other measures after they are aggregated."""

    # `formula`: a figure computed from several of them (`FigureFormula`), written by the code
    # for a definition that says one. The model is not shown it (intent.tool_spec).
    op: Literal[
        "difference",
        "sum",
        "ratio",
        "change_rate",
        "share",
        "running_total",
        "moving_average",
        "previous",
        "rank",
        "dense_rank",
        "percent_rank",
        "cume_dist",
        "ntile",
        "formula",
    ] = Field(
        description="difference: of - other · sum: of + other · ratio: of / other · "
        "change_rate: (of - other) / other, other가 없으면 시간 기준의 직전 행 대비 · "
        "share: 전체(또는 within 그룹) 합계 중 비중 · running_total: 시간 순 누적 합계 · "
        "moving_average: 시간 순 이동 평균(periods개) · previous: 시간 순 직전 행의 값 · "
        "다음 다섯은 행마다 of 값이 모든 행(within이면 그 그룹의 행) 사이에 놓이는 자리, of "
        "값이 없는 행은 자리도 없고 세지도 않는다: rank: 순위, 같은 값은 같은 순위이고 다음 "
        "순위는 건너뜀(1, 1, 3) · dense_rank: 순위, 같은 값은 같은 순위이고 건너뛰지 않음(1, "
        "1, 2) · percent_rank: (rank - 1) / (행 수 - 1), 0~1 · cume_dist: 그 값까지(같은 값 "
        "포함) 오는 행의 비율, 0~1 · ntile: buckets개 칸 중 몇 번째 칸(1부터), 행 수가 "
        "나누어떨어지지 않으면 앞 칸부터 한 행씩 더 들고, 같은 값도 칸이 갈릴 수 있다"
    )
    of: int = Field(
        description="measures의 순서(0부터), 파생이 아닌 측정값. rank·dense_rank·"
        "percent_rank·cume_dist·ntile은 그 밖의 파생 측정값도 된다"
    )
    other: int | None = Field(default=None, description="두 측정값 계산일 때 다른 하나의 순서")
    within: int | None = Field(
        default=None,
        description="share나 rank·dense_rank·percent_rank·cume_dist·ntile을 이 dimensions "
        "순서의 그룹 안에서 셀 때",
    )
    periods: int | None = Field(default=None, description="moving_average의 행 수")
    lowest: bool | None = Field(
        default=None,
        description="rank·dense_rank·percent_rank·cume_dist·ntile에만, 반드시: true면 낮은 "
        "값부터(가장 낮은 값이 1위·첫 칸·percent_rank 0), false면 높은 값부터",
    )
    buckets: int | None = Field(
        default=None, ge=2, le=100, description="ntile의 칸 수 (사분위 4, 십분위 10)"
    )
    # Of op `formula` alone, whose `of` is the first measure it reads.
    formula: FigureFormula | None = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _formula_of_its_own(self) -> Self:
        if (self.op == "formula") != (self.formula is not None):
            raise PydanticCustomError("derive_formula", "op formula holds a formula, and only it")
        if self.formula is not None and self.formula.reads()[:1] != (self.of,):
            raise PydanticCustomError(
                "derive_formula_of", "of is the first measure a formula reads"
            )
        return self

    def reads(self) -> tuple[int, ...]:
        """The places of the measures it is made of, each once."""
        if self.formula is not None:
            return self.formula.reads()
        return tuple(dict.fromkeys(x for x in (self.of, self.other) if x is not None))

    def moved(self, to: Callable[[int], int]) -> Derived:
        """The same figure made of the measures at other places."""
        return self.model_copy(
            update={
                "of": to(self.of),
                "other": None if self.other is None else to(self.other),
                "formula": None if self.formula is None else self.formula.moved(to),
            }
        )


class MappedNumber(BaseModel):
    """One value of a column and the number it is read as."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(description="컬럼에 저장된 값 그대로(코드 컬럼이면 코드 값)")
    number: FiniteFloat = Field(description="그 값을 읽을 수")


class Mapped(BaseModel):
    """A column's values read as numbers, as the person's or a document's words map them
    ("Yes = 1, Suspected = 0.5, anything else = 0"): each value the column holds that the
    words name, its number; every other row (one of no value too, as a complement keeps it,
    §2.3) `otherwise`, or no number at all when the words give none. The compiler checks
    each value against the values the column was measured to hold."""

    model_config = ConfigDict(extra="forbid")

    table: str = Field(description="database.table")
    column: str = Field(description="값을 수로 읽을 컬럼")
    via: list[str] = Field(default=[], max_length=32, description=_VIA)
    numbers: list[MappedNumber] = Field(
        min_length=1,
        max_length=64,
        description="질문·답변·문서가 말한 값마다 그 수 (Yes → 1, Suspected → 0.5)",
    )
    otherwise: FiniteFloat | None = Field(
        default=None,
        description="목록에 없는 값(값이 없는 행도)의 수: 말이 정했을 때만(그 밖은 0 → 0). "
        "말하지 않았으면 null, 그 행은 값이 없다",
    )

    @model_validator(mode="after")
    def _each_value_once(self) -> Self:
        values = [n.value for n in self.numbers]
        if len(set(values)) != len(values):
            raise PydanticCustomError("mapped_twice", "each value of mapped.numbers once")
        return self


# The most moments one of an elapsed time's ends chooses among, and how deep one is written.
MOMENTS = MOST
MOMENT_DEPTH = 3
# What the day a question is asked of is counted from the first day of, and how far (a century).
CalendarPeriod = Literal["week", "month", "quarter", "year"]
MONTHS_COUNTED = 1200
ElapsedUnit = Literal["year", "month", "day", "hour", "minute", "second"]
# Those counted by the two dates, whatever the hours: whole ones alone.
COUNTED_BY_DATE: frozenset[ElapsedUnit] = frozenset({"year", "month", "day"})


class Moment(BaseModel):
    """A date or a time of each row (definition table expression.elapsed): a column's; one
    `day`, or the day the question is asked of (`today`), the same for every row; or one of
    several moments: the first of them that has a value (`first_of`: when a report was
    corrected, else when it was first made), the latest or the earliest of them (none where
    one of them has no value). Exactly one of the six."""

    model_config = ConfigDict(extra="forbid")

    column: ColumnRef | None = Field(default=None, exclude_if=_unset)
    day: date | None = Field(default=None, exclude_if=_unset)
    today: bool = Field(default=False, exclude_if=_empty)
    # The day counted to from `today`, by the calendar: the first of what it is in, and then so
    # many months on (below zero, back). No question's writer has these: a document's calculation
    # does (query/written_sql.py), and each is one day once it is known when it is asked (on_day).
    first_of_its: SkipJsonSchema[CalendarPeriod | None] = Field(default=None, exclude_if=_unset)
    months: SkipJsonSchema[int] = Field(
        default=0, ge=-MONTHS_COUNTED, le=MONTHS_COUNTED, exclude_if=_empty
    )
    first_of: list[Moment] = Field(default=[], max_length=MOMENTS, exclude_if=_empty)
    latest_of: list[Moment] = Field(default=[], max_length=MOMENTS, exclude_if=_empty)
    earliest_of: list[Moment] = Field(default=[], max_length=MOMENTS, exclude_if=_empty)

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        groups = [g for g in (self.first_of, self.latest_of, self.earliest_of) if g]
        alone = [self.column is not None, self.day is not None, self.today]
        if len(groups) + sum(alone) != 1:
            raise PydanticCustomError(
                "moment_kind",
                "a moment is one of column, day, today, first_of, latest_of, earliest_of",
            )
        if (self.first_of_its or self.months) and not self.today:
            raise PydanticCustomError("moment_counted", "a day is counted to from today alone")
        if groups and len(groups[0]) < 2:
            raise PydanticCustomError("moment_choice", "a moment is chosen among two or more")
        if self.depth() > MOMENT_DEPTH:
            raise PydanticCustomError(
                "moment_depth", f"a moment is chosen at most {MOMENT_DEPTH} times over"
            )
        return self

    @property
    def among(self) -> list[Moment]:
        """The moments it is one of (none for a column's, or a day)."""
        return self.first_of or self.latest_of or self.earliest_of

    def depth(self) -> int:
        return 1 + max(m.depth() for m in self.among) if self.among else 0

    def size(self) -> int:
        return 1 + sum(m.size() for m in self.among)

    def columns(self) -> list[tuple[str, str]]:
        """(table, column) of each column it reads, in order."""
        if self.column is not None:
            return [(self.column.table, self.column.column)]
        return [c for m in self.among for c in m.columns()]

    def day_on(self, today: date) -> date | None:
        """The one day it is for every row, asked on `today` (definition table moment.counted):
        None for a moment of the row's own."""
        if not self.today:
            return self.day
        first = {
            "week": today - timedelta(days=today.weekday()),
            "month": today.replace(day=1),
            "quarter": today.replace(month=today.month - (today.month - 1) % 3, day=1),
            "year": today.replace(month=1, day=1),
        }
        start = first[self.first_of_its] if self.first_of_its else today
        year, month = divmod(start.year * 12 + start.month - 1 + self.months, 12)
        if not date.min.year <= year <= date.max.year:
            return date.min if year < date.min.year else date.max
        return date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))


class ElapsedTime(BaseModel):
    """How long it is from one moment of a row to another (definition table
    expression.elapsed), below zero where the end is before the start, and no number where
    either has no value: in days, between the two dates, whatever the hours; in months or
    years, the whole ones between the two dates, each over on the day of the month it began
    (on the last day of a month that has none); in hours, minutes or seconds, by the clock,
    with the part of one left over (90 minutes are 1.5 hours)."""

    model_config = ConfigDict(extra="forbid")

    start: Moment
    end: Moment
    unit: ElapsedUnit
    whole: bool = Field(
        default=False,
        exclude_if=_empty,
        description="whole hours, minutes or seconds alone, the part left over dropped",
    )


# Which way a number is brought to a multiple of a unit: down drops what is left over
# (toward zero), up counts it as a whole one (away from zero), nearest whichever is nearer
# (half of one away from zero).
RoundWay = Literal["down", "up", "nearest"]
# The digits a unit is written with, at most: after its point, and before it.
ROUND_UNIT_PLACES, ROUND_UNIT_DIGITS = 6, 13
# How many roundings and functions of a number of the row stand one within another, at most: a
# line's amount, its tax, their sum. Each is SQL inside another's, and what reads the SQL back
# goes as deep.
MOST_NESTED = 4
_NESTED = f"at most {MOST_NESTED} roundings and functions one within another"


class Rounded(BaseModel):
    """A number of the row brought to a multiple of a unit before anything is made of it
    (definition table expression.rounded): each line's tax cut to the whole won, each
    parking charged by every quarter hour begun."""

    model_config = ConfigDict(extra="forbid")

    of: Expression = Field(description="끝수를 처리할 식")
    way: RoundWay = Field(
        description="down 버림(절사, 切捨て: 0 쪽으로), up 올림(절상, 切上げ: 0에서 먼 쪽으로), "
        "nearest 반올림(四捨五入: 절반은 0에서 먼 쪽으로)"
    )
    unit: FiniteFloat = Field(
        default=1,
        gt=0,
        description="남기는 단위. 이 수의 배수가 된다: 1 정수, 10 십 단위(10 미만을 처리), "
        "0.01 소수 둘째 자리, 15 15마다",
    )

    @model_validator(mode="after")
    def _of_few_digits(self) -> Self:
        exponent = Decimal(repr(self.unit)).normalize().as_tuple().exponent
        assert isinstance(exponent, int)
        if -exponent > ROUND_UNIT_PLACES or self.unit >= 10**ROUND_UNIT_DIGITS:
            raise PydanticCustomError(
                "rounded_unit",
                f"a unit has at most {ROUND_UNIT_DIGITS} digits before its point and "
                f"{ROUND_UNIT_PLACES} after it",
            )
        if self.of.nested() >= MOST_NESTED:
            raise PydanticCustomError("rounded_nested", _NESTED)
        return self


# The functions a number of the row is put through (definition table expression.applied).
RowFunction = Literal["ln", "log10", "log2", "exp", "abs", "power"]


class Applied(BaseModel):
    """A function of a number of the row (definition table expression.applied); no number where
    it comes to none (a logarithm of 0 or below)."""

    model_config = ConfigDict(extra="forbid")

    name: RowFunction = Field(description="로그의 밑은 문서나 질문이 말한 것이다")
    of: Expression
    by: Expression | None = Field(
        default=None, exclude_if=_unset, description="power의 지수. 다른 함수에는 없다"
    )

    @model_validator(mode="after")
    def _of_its_numbers(self) -> Self:
        if (self.by is not None) != (self.name == "power"):
            raise PydanticCustomError("applied_by", "power takes by, its exponent, and only power")
        if self.name != "abs" and max(e.nested() for e in self.numbers()) >= MOST_NESTED:
            raise PydanticCustomError("applied_nested", _NESTED)
        return self

    def numbers(self) -> list[Expression]:
        """The numbers it is of, in order."""
        return [self.of] if self.by is None else [self.of, self.by]

    def of_each(self, made: Callable[[Expression], Expression]) -> Applied:
        """The same function of what `made` makes of each of its numbers."""
        by = None if self.by is None else made(self.by)
        return self.model_copy(update={"of": made(self.of), "by": by})


# The most nodes one expression holds: a formula a person or a document writes out, each
# figure it is built of in its place (of 242 readings of a public benchmark's definitions the
# largest are of 65, 70 and 74: 2026-12-25).
EXPRESSION_NODES = 128


class Expression(BaseModel):
    """A number computed on each row (definition table measure.expression): a column, a
    number, a column's values read as numbers (`mapped`), or two expressions combined by
    `op`. Exactly one of them."""

    model_config = ConfigDict(extra="forbid")

    column: ColumnRef | None = Field(
        default=None, description="수 컬럼 하나 (측정값 테이블, 또는 N:1 조인으로 닿는 테이블)"
    )
    number: FiniteFloat | None = Field(default=None, description="수 하나 (가중치, 나누는 수)")
    mapped: Mapped | None = Field(default=None, description="값을 수로 읽는 컬럼")
    op: ExpressionOp | None = Field(
        default=None,
        description="left와 right를 잇는 연산: + - * /. 0으로 나누면 그 행은 값이 없다",
    )
    left: Expression | None = None
    right: Expression | None = None
    sqrt: Expression | None = Field(
        default=None,
        exclude_if=_unset,
        description="행마다 이 식의 제곱근. 음수이거나 값이 없으면 NULL.",
    )
    applied: Applied | None = Field(
        default=None,
        exclude_if=_unset,
        description="행마다 이 식에 함수를 건 수: 로그, 지수, 절댓값, 거듭제곱",
    )
    case: Case | None = Field(
        default=None,
        description="조건마다 다른 수(구간마다 다른 가중치처럼): branches를 순서대로 보아 처음 "
        "맞는 조건의 then, 맞는 것이 없으면 otherwise(없으면 그 행은 값이 없다)",
    )
    # The model is shown it only where a row has two times (intent.times_in_a_row).
    elapsed: ElapsedTime | None = Field(
        default=None,
        exclude_if=_unset,
        description="행의 한 시점부터 다른 시점까지 걸린 시간 (날 수, 또는 시간·분·초)",
    )
    rounded: Rounded | None = Field(
        default=None,
        exclude_if=_unset,
        description="행마다 계산한 수의 끝수를 더하거나 평균 내기 전에 처리한 수(행마다 원 미만 "
        "절사처럼 질문이나 문서가 정한 때만). 소수 몇째 자리로 반올림하라는 말은 정의의 마지막 "
        "단계로 말했어도 보이는 자릿수이니 여기에 쓰지 않고 측정의 decimals에만 적는다: "
        "조건·이름표·순위의 식에도 넣지 않는다('반올림해서 80점 이상'처럼 반올림한 수를 견주라고 "
        "말한 때만 넣는다)",
    )
    # A figure a person defined in this conversation, by its id (query/held.py): expanded
    # by the code into its definition before anything reads the spec (plan/held.placed),
    # never compiled as written. Its schema is the model's only while one is held
    # (intent.tool_spec), so a request without one is as before.
    definition: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)
    # "<id>@<digest>" on a node the code expanded from a held definition: taken out and
    # placed again from the definitions as they are now. Never the model's.
    held: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _one_node(self, info: ValidationInfo) -> Self:
        if self.sqrt is not None and info.context and info.context.get("allow_row_sqrt") is False:
            raise PydanticCustomError(
                "unavailable_operation", "square root is not in this writer's tool"
            )
        kinds = [
            x is not None
            for x in (
                self.column,
                self.number,
                self.mapped,
                self.op,
                self.case,
                self.sqrt,
                self.applied,
                self.elapsed,
                self.rounded,
                self.definition,
            )
        ]
        if sum(kinds) != 1:
            raise PydanticCustomError(
                "expression_node",
                "an expression node is one of column, number, mapped, op, case, sqrt, applied, "
                "elapsed, rounded, definition",
            )
        if (self.op is not None) != (self.left is not None and self.right is not None) or (
            self.op is None and (self.left is not None or self.right is not None)
        ):
            raise PydanticCustomError("expression_operands", "op takes left and right, only op")
        if self.size() > EXPRESSION_NODES:
            raise PydanticCustomError(
                "expression_size", f"an expression holds at most {EXPRESSION_NODES} nodes"
            )
        return self

    def inside(self) -> list[Expression]:
        """The numbers it is made of: its operands, what is rounded or its root or function is of,
        a case's branches', what is left and the numbers its conditions compare."""
        made_of = (self.left, self.right, self.sqrt, *self.applied_to())
        found = [e for e in made_of if e is not None]
        found += [self.rounded.of] if self.rounded is not None else []
        if self.case is not None:
            found += [b.then for b in self.case.branches]
            found += [self.case.otherwise] if self.case.otherwise is not None else []
            found += [e for b in self.case.branches for e in expressions_of(b.when)]
        return found

    def applied_to(self) -> list[Expression]:
        """The numbers its function is of, in order: none of an expression that is no function."""
        return self.applied.numbers() if self.applied is not None else []

    def size(self) -> int:
        """Its nodes, a case's branches' and the numbers its conditions compare too."""
        ends = (self.elapsed.start, self.elapsed.end) if self.elapsed is not None else ()
        return 1 + sum(e.size() for e in self.inside()) + sum(m.size() for m in ends)

    def nested(self) -> int:
        """How many roundings and functions stand one within another in it (a number without its
        sign, abs, is one call and none of them)."""
        most = max((e.nested() for e in self.inside()), default=0)
        function = self.applied is not None and self.applied.name != "abs"
        return most + 1 if function or self.rounded is not None else most

    def columns(self) -> list[tuple[str, str]]:
        """(table, column) of each column it reads, a mapped one's, a moment's and a case's
        conditions' too, in order (a held definition not yet expanded: none)."""
        if self.column is not None:
            return [(self.column.table, self.column.column)]
        if self.mapped is not None:
            return [(self.mapped.table, self.mapped.column)]
        if self.elapsed is not None:
            return [*self.elapsed.start.columns(), *self.elapsed.end.columns()]
        if self.rounded is not None:
            return self.rounded.of.columns()
        if self.case is not None:
            found = []
            for b in self.case.branches:
                found += condition_columns(b.when)
                found += b.then.columns()
            return found + (self.case.otherwise.columns() if self.case.otherwise else [])
        made_of = (self.left, self.right, self.sqrt, *self.applied_to())
        return [c for e in made_of if e is not None for c in e.columns()]


# How many figures may be made one on another, each of the one before: as many as the operations
# of the longest formula of them (FORMULA_NODES), two to each.
DERIVE_STEPS = FORMULA_NODES // 2


def made_from(
    measures: Sequence[Measure], *places: int | None, through: Collection[str] | None = None
) -> list[int]:
    """The places of every measure those at `places` are made from, their own with them, as they
    are first read: what one made of others reads, and what those read in their turn (definition
    table derive.chain), of one made `through` some ops alone where they are named. A place of no
    measure is none, and one met again is not read again."""
    found: dict[int, None] = {}
    left = [place for place in reversed(places) if place is not None]
    while left:
        place = left.pop()
        if place in found or not 0 <= place < len(measures):
            continue
        found[place] = None
        derive = measures[place].derive
        if derive is not None and (through is None or derive.op in through):
            left += reversed(derive.reads())
    return list(found)


def comes_to(
    measures: Sequence[Measure], *places: int | None, through: Collection[str] | None = None
) -> list[int]:
    """The places of the measures those at `places` come to, none of them made of others (nor
    `through` the ops named, where some are): a measure's own, or what every one it is made from
    comes to, as they are first read."""
    return [
        i
        for i in made_from(measures, *places, through=through)
        if (d := measures[i].derive) is None or (through is not None and d.op not in through)
    ]


def _written_as[T](value: T, now: Callable[[BaseModel], BaseModel | None]) -> T:
    """A spec, or a part of one, with each model of it that `now` has another for as that one,
    the outermost first; as it is where `now` has none (None). The fields are read in the order
    they are declared in, so that what `now` refuses first is the same each time it is asked."""
    if isinstance(value, BaseModel):
        if (other := now(value)) is not None:
            return cast(T, other)
        read = {name: getattr(value, name) for name in type(value).model_fields}
        written = {name: _written_as(held, now) for name, held in read.items()}
        changed = {name: held for name, held in written.items() if held is not read[name]}
        return value.model_copy(update=changed) if changed else value
    if isinstance(value, list):
        items = [_written_as(x, now) for x in value]
        return (
            cast(T, items) if any(a is not b for a, b in zip(items, value, strict=True)) else value
        )
    return value


def on_day[T](value: T, day: date) -> T:
    """A spec, or a part of one, with each moment that is the day the question is asked of
    (`Moment.today`) as that day: read before it is compiled, wherever the moment is written."""

    def dated(x: BaseModel) -> BaseModel | None:
        return Moment(day=x.day_on(day)) if isinstance(x, Moment) and x.today else None

    return _written_as(value, dated)


def states_among[T](value: T, those: Callable[[OneRow], list[Condition]]) -> T:
    """A spec, or a part of one, with each row kept of each thing `as_of` a day kept among the rows
    `those` says of it too, and of no day any more."""

    def among(x: BaseModel) -> BaseModel | None:
        if not isinstance(x, OneRow) or not x.as_of:
            return None
        return x.model_copy(update={"as_of": False, "among": [*x.among, *those(x)]})

    return _written_as(value, among)


def as_states[T](value: T) -> T:
    """A spec, or a part of one, with each row kept of each thing `as_of` a day."""

    def state(x: BaseModel) -> BaseModel | None:
        return x.model_copy(update={"as_of": True}) if isinstance(x, OneRow) else None

    return _written_as(value, state)


def of_measures_at[T](value: T, to: Callable[[int], int]) -> T:
    """A part of a spec with each measure it names by its place, one it is made of or one a
    label of its groups compares, at another."""

    def moved(x: BaseModel) -> BaseModel | None:
        if isinstance(x, Derived):
            return x.moved(to)
        if not isinstance(x, MeasureCompare):
            return None
        other = None if x.other is None else to(x.other)
        return x.model_copy(update={"measure": to(x.measure), "other": other})

    return _written_as(value, moved)


def one_rows(value: object) -> Iterator[OneRow]:
    """Each condition of the one row kept of each thing a spec, or a part of one, writes, wherever
    it does."""
    if isinstance(value, OneRow):
        yield value
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from one_rows(getattr(value, name))
    elif isinstance(value, list):
        for x in value:
            yield from one_rows(x)


def things_asked(value: object) -> Iterator[RowsIn]:
    """What each condition on the thing a row is of asks (thing_rows) that a spec, or a part of one,
    writes, wherever it does."""
    if isinstance(value, ConditionTree) and value.thing_rows is not None:
        yield value.thing_rows
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from things_asked(getattr(value, name))
    elif isinstance(value, list):
        for x in value:
            yield from things_asked(x)


def with_columns[T](
    value: T,
    read: Callable[[str, str, list[str]], tuple[str, str, Sequence[str]]],
    told: Callable[[str, str, list[str]], tuple[str, str, Sequence[str]]] | None = None,
) -> T:
    """A condition, a tree of them, a number computed on the row or labels, with each column of
    the row they read (its table, its name and the joins named to it) as `read` has it. The one
    row kept of each thing is found as its table is: what it is picked by is that table's own. Of
    what is asked of the thing a row is of only the date of the row its days are counted from is
    the row's. `told`: how those of a definition placed in it are read, where that is otherwise."""

    def found(x: BaseModel) -> BaseModel | None:
        if told is not None and getattr(x, "held", None) is not None:
            return with_columns(x, told)
        if isinstance(x, OneRow):
            table, _, via = read(x.table, x.each[0], x.via)
            return x.model_copy(update={"table": table, "via": list(via)})
        if isinstance(x, ConditionTree) and x.thing_rows is not None:
            own = with_columns(x.thing_rows.of, read)
            return x.model_copy(update={"thing_rows": x.thing_rows.model_copy(update={"of": own})})
        if not isinstance(x, Condition | ColumnRef | Mapped):
            return None
        table, column, via = read(x.table, x.column, x.via)
        return x.model_copy(update={"table": table, "column": column, "via": list(via)})

    return _written_as(value, found)


# The most branches a case or a set of labels holds.
CASE_BRANCHES = 16
# The most nodes a condition tree holds (its groups and its leaves), and the most groups
# nested in one another along it: a definition a person or a document writes out (definition
# table cond.tree). Past them a tree is refused with a code (plan/conditions.py), not by the
# schema, so that the writer is told which.
CONDITION_NODES = 32
CONDITION_DEPTH = 4
CompareOp = Literal["=", "!=", ">", ">=", "<", "<="]


class CaseBranch(BaseModel):
    """One branch of a case: the number of the rows its condition holds on."""

    model_config = ConfigDict(extra="forbid")

    when: Condition | ConditionTree = Field(description="이 행의 조건 (filters와 같은 꼴)")
    then: Expression = Field(description="그 조건일 때의 수 (number 하나, 또는 식)")


class Case(BaseModel):
    """A number chosen by ordered conditions on the row (definition table expression.case):
    the first branch whose condition holds gives its number, none `otherwise` (None: no
    number, NULL)."""

    model_config = ConfigDict(extra="forbid")

    branches: list[CaseBranch] = Field(min_length=1, max_length=CASE_BRANCHES)
    otherwise: Expression | None = Field(
        default=None, description="어느 조건도 아닐 때의 수. 말이 정하지 않았으면 null"
    )


class NumbersCompared(BaseModel):
    """A number computed on each row compared with a number, or with another number computed
    on it (definition table cond.tree): a row of no number on either side holds no
    comparison, `!=` none either."""

    model_config = ConfigDict(extra="forbid")

    expression: Expression = Field(
        description="행마다 계산하는 수 (measures의 expression과 같은 꼴)"
    )
    op: CompareOp
    value: FiniteFloat | None = Field(default=None, description="숫자와 견줄 때 그 숫자")
    other: Expression | None = Field(
        default=None, description="행마다 계산하는 다른 수와 견줄 때 그 식"
    )

    @model_validator(mode="after")
    def _one_side(self) -> Self:
        if (self.value is None) == (self.other is None):
            raise PydanticCustomError("compared_side", "compared takes a value or another")
        return self


class ColumnsCompared(BaseModel):
    """Two columns of the same row compared with each other (definition table
    cond.columns): the row's value of one with its value of the other, both of one kind (a
    number with a number, a text, a date or a time with one of its own type), as stored; a
    time with a day, and two days written in two ways, by their days. A row of no value on
    either side holds no comparison, `!=` none either."""

    model_config = ConfigDict(extra="forbid")

    column: ColumnRef = Field(
        description="견주는 컬럼 (조건을 거는 행의 테이블, 또는 N:1 조인으로 닿는 테이블)"
    )
    op: CompareOp
    other: ColumnRef = Field(
        description="같은 행에서 견줄 다른 컬럼 (값이 아니라 컬럼): 출발지와 도착지가 다른 행처럼"
    )


class RowOrder(BaseModel):
    """One more column rows are put in order by: from its largest value, or from its least
    (`earliest`); a row of no value is last either way."""

    model_config = ConfigDict(extra="forbid")

    column: str
    earliest: bool = False


class OneRow(BaseModel):
    """The one row kept of each thing (definition table cond.one_row): of the rows of `table`
    alike in every column of `each`, those that hold every condition of `among`, the one
    latest by `by` (`earliest`: the earliest), then by each of `then`, then by the table's
    counted key; by no `by`, where nothing says which, any of them, so that a number of rows is
    one of things, each counted once (plan/any_row.py). Its columns are the table's own; `via`:
    the joins from the counted rows to it, as a condition's. `as_of`: the state at the end of the
    question's period, of the rows up to it by `by` (plan/as_of.py). Only code writes one, where
    it places a definition: no tool schema shows it."""

    model_config = ConfigDict(extra="forbid")

    table: str
    via: list[str] = Field(default=[], max_length=32)
    each: list[str] = Field(min_length=1, max_length=4)
    by: str | None = None
    earliest: bool = False
    then: list[RowOrder] = Field(default=[], max_length=4)
    among: list[Condition | ConditionTree] = Field(default=[], max_length=16)
    as_of: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.by is None and (self.earliest or self.then or self.as_of):
            raise PydanticCustomError("one_row_order", "a row is put in order by a column first")
        return self

    def order(self) -> list[tuple[str, bool]]:
        """The columns rows are put in order by, the first first, and whether from the least."""
        first = [(self.by, self.earliest)] if self.by is not None else []
        return first + [(n.column, n.earliest) for n in self.then]

    def columns(self) -> list[str]:
        """The columns of the table that say the thing and the order (not `among`'s)."""
        return [*self.each, *(name for name, _ in self.order())]


class ConditionTree(BaseModel):
    """A node of a condition tree (definition table cond.tree): the rows where every one of
    its conditions holds (all_of), at least one (any_of) or none (none_of); or a leaf that
    is no column's condition: a number computed on each row compared (compared), two
    columns of the row compared (columns), or a group's figure compared (figure: the
    branches of a measure's labels only). Its other
    leaves are Conditions on a column, each read as a filter is. Exactly one of them."""

    model_config = ConfigDict(extra="forbid")

    all_of: list[Condition | ConditionTree] = Field(
        default=[], description="모두 맞는 행 (그리고, AND)"
    )
    any_of: list[Condition | ConditionTree] = Field(
        default=[], description="하나라도 맞는 행 (또는, OR): 서로 다른 컬럼의 조건도 된다"
    )
    none_of: list[Condition | ConditionTree] = Field(
        default=[], description="어느 것도 맞지 않는 행 (아닌, NOT): 그 컬럼 값이 없는 행도 든다"
    )
    compared: NumbersCompared | None = Field(
        default=None, description="행마다 계산한 수를 숫자나 다른 식과 견주는 조건"
    )
    columns: ColumnsCompared | None = Field(
        default=None,
        description="같은 행의 두 컬럼을 서로 견주는 조건 (수가 아닌 글자·날짜 컬럼도, 시각과 "
        "날짜는 시각의 날짜로): 어느 쪽이든 값이 없는 행은 맞지 않는다",
    )
    figure: MeasureCompare | None = Field(
        default=None,
        description="그룹의 수치(measures의 순서)를 숫자나 다른 수치와 견주는 조건: 측정값의 "
        "labels에서만",
    )
    # The one row kept of each thing (OneRow), of a definition the code placed.
    one_row: SkipJsonSchema[OneRow | None] = Field(default=None, exclude_if=_unset)
    # That the thing the row is of has such rows elsewhere, or rows that come to so much (RowsIn),
    # as one condition among others (definition table cond.thing_rows): what puts a thing in a
    # class by its own rows, or keeps it by either of two of them. Of a definition the code placed.
    thing_rows: SkipJsonSchema[RowsIn | None] = Field(default=None, exclude_if=_unset)
    # The rows a condition a person defined in this conversation keeps, by its id
    # (query/held.py): expanded by the code as Expression.definition is.
    definition: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)
    # Beside one decided by the rows of each thing that does not say of which days they are
    # (HeldDefinition.undated): those of the question's period, or all there are. Shown to the
    # model only while such a one is; kept on the tree the code expands it into (`held`).
    within: SkipJsonSchema[Literal["question", "ever"] | None] = Field(
        default=None, exclude_if=_unset
    )
    # "<id>@<digest>" on a tree the code expanded from a held definition (Expression.held);
    # a held condition on one column is that condition alone under all_of.
    held: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _one_node(self, info: ValidationInfo) -> Self:
        kinds = [
            bool(self.all_of),
            bool(self.any_of),
            bool(self.none_of),
            self.compared is not None,
            self.columns is not None,
            self.figure is not None,
            self.definition is not None,
            self.one_row is not None,
            self.thing_rows is not None,
        ]
        if sum(kinds) != 1:
            raise PydanticCustomError(
                "condition_node",
                "a condition tree node is one of all_of, any_of, none_of, compared, columns, "
                "figure, definition",
            )
        if self.within is not None and self.definition is None and self.held is None:
            raise PydanticCustomError("condition_within", "within is said beside a definition")
        if self.thing_rows is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("thing_rows_server_only", "thing_rows is server-issued")
        return self

    @property
    def items(self) -> list[Condition | ConditionTree]:
        """The conditions a group holds (none for a leaf)."""
        return self.all_of or self.any_of or self.none_of


def condition_leaves(
    c: Condition | ConditionTree,
) -> Iterator[Condition | NumbersCompared | ColumnsCompared | MeasureCompare | OneRow | RowsIn]:
    """Every leaf of a condition (itself, when it is one), in order: a held definition not
    yet expanded holds none, and the conditions a row kept of each thing is picked among
    (OneRow.among), or that the rows its thing has elsewhere hold (thing_rows), are that
    leaf's own, not conditions on the row."""
    if isinstance(c, Condition):
        yield c
    elif c.compared is not None:
        yield c.compared
    elif c.columns is not None:
        yield c.columns
    elif c.figure is not None:
        yield c.figure
    elif c.one_row is not None:
        yield c.one_row
    elif c.thing_rows is not None:
        yield c.thing_rows
    else:
        for inner in c.items:
            yield from condition_leaves(inner)


def column_leaves(items: Iterable[Condition | ConditionTree]) -> list[Condition]:
    """The conditions on a column anywhere in these conditions' trees, in order."""
    return [x for c in items for x in condition_leaves(c) if isinstance(x, Condition)]


def required(items: Iterable[Condition | ConditionTree]) -> list[Condition]:
    """The conditions on a column every row these keep holds: each one of them, and those
    under an all_of of them (never one under any_of or none_of: an alternative, or a
    complement)."""
    found = []
    for c in items:
        if isinstance(c, Condition):
            found.append(c)
        elif c.all_of:
            found += required(c.all_of)
    return found


def expressions_of(c: Condition | ConditionTree) -> list[Expression]:
    """The numbers computed on each row a condition compares."""
    return [
        e
        for x in condition_leaves(c)
        if isinstance(x, NumbersCompared)
        for e in (x.expression, x.other)
        if e is not None
    ]


def with_leaves(
    c: Condition | ConditionTree, f: Callable[[Condition], Condition]
) -> Condition | ConditionTree:
    """A condition with each condition on a column in it as `f` writes it (a rename, a
    table read in its place), the rest of the tree as it is."""
    if isinstance(c, Condition):
        return f(c)
    if not c.items:
        return c
    kind = "all_of" if c.all_of else "any_of" if c.any_of else "none_of"
    return c.model_copy(update={kind: [with_leaves(x, f) for x in c.items]})


def tree_shape(c: Condition | ConditionTree) -> tuple[int, int]:
    """A condition's nodes (its groups and its leaves) and the groups nested along its
    deepest path (a leaf alone: one node, depth 0). A number a compared leaf computes counts
    as its leaf, the expression's own size held by EXPRESSION_NODES."""
    if isinstance(c, Condition) or not c.items:
        return 1, 0
    shapes = [tree_shape(x) for x in c.items]
    return 1 + sum(n for n, _ in shapes), 1 + max(d for _, d in shapes)


def condition_columns(c: Condition | ConditionTree) -> list[tuple[str, str]]:
    """(table, column) of each column a condition reads, its numbers' too, in order."""
    found = []
    for x in condition_leaves(c):
        if isinstance(x, Condition):
            found.append((x.table, x.column))
        elif isinstance(x, NumbersCompared):
            found += x.expression.columns() + (x.other.columns() if x.other else [])
        elif isinstance(x, ColumnsCompared):
            found += [(x.column.table, x.column.column), (x.other.table, x.other.column)]
        elif isinstance(x, OneRow):
            found += [(x.table, name) for name in x.columns()]
            found += [read for inner in x.among for read in condition_columns(inner)]
    return found


class Overall(BaseModel):
    """The same figure over every row of the question, or over each group of the kept
    dimensions only (definition table measure.overall): shown beside each group's own,
    to compare it with or to make a figure of the two."""

    model_config = ConfigDict(extra="forbid")

    within: list[int] = Field(
        default=[],
        max_length=4,
        description="이 dimensions 순서의 그룹마다 셀 때 (예: 지역별 행에서 그 지역 전체). "
        "비우면 질문의 모든 행",
    )

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len(set(self.within)) != len(self.within):
            raise PydanticCustomError("overall_within_twice", "a dimension is named twice")
        return self


class LabelBranch(BaseModel):
    """One branch of labels: the label of what its condition holds on."""

    model_config = ConfigDict(extra="forbid")

    when: Condition | ConditionTree = Field(
        description="이 이름표의 조건: 차원이면 행의 조건(filters와 같은 꼴), 측정값이면 그룹 "
        "수치의 조건(figure)"
    )
    label: str = Field(
        min_length=1,
        max_length=200,
        description="그 조건일 때 보일 이름표: 질문·답변·문서가 쓴 말 그대로",
    )


class Labels(BaseModel):
    """A label chosen by ordered branches (definition table dim.labels, measure.labels): the
    first branch whose condition holds gives its label, none `otherwise` (None: no label).
    The labels are the question's words, carried as they are."""

    model_config = ConfigDict(extra="forbid")

    branches: list[LabelBranch] = Field(min_length=1, max_length=CASE_BRANCHES)
    otherwise: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="어느 조건도 아닐 때의 이름표. 말하지 않았으면 null(이름표 없음)",
    )


class Repeats(BaseModel):
    """How an average over rows that repeat one subject counts it, as the document that
    defines it says or its owner decided (query/document_pairs.py): `once` in each group of
    the answer (plan/repeats.py), or at `each` of its rows. Never the model's to say: what a
    repeated subject weighs is a business decision."""

    # The column of the measure's table that names the subject.
    subject: str
    count: Literal["once", "each"]


class GivenColumn(BaseModel):
    """A column of GivenIn, by its name alone: what reads it is the figure's own fields, which say
    by which path."""

    table: str
    column: str


class GivenIn(BaseModel):
    """The columns a figure or a breakdown reads that are kept in another unit than readers are
    given them in, as a document says (query/kept_units.py), and what turns a value as it is kept
    into one as it is given: the cents of a till, divided by 100. Never the model's to write."""

    columns: list[GivenColumn] = Field(min_length=1)
    op: Literal["/", "*"]
    by: int = Field(gt=1)


# What a measure's aggregation is to the writer: every one but a Spread.
_Shown = Aggregation | Literal["first", "last", "list"] | None
_SHOWN: TypeAdapter[_Shown] = TypeAdapter(_Shown)

# How the period a figure is counted over is moved from the question's (definition table
# shift.period): to the one before or a year before, and to the one day either opens with.
Moved = Literal["previous", "year_ago", "opening", "previous_opening", "year_ago_opening"]
_OPENED: dict[str | None, Moved] = {
    None: "opening",
    "previous": "previous_opening",
    "year_ago": "year_ago_opening",
}


class Measure(BaseModel):
    """A published metric, an ad-hoc aggregate over one mapped column, a figure derived
    from the other measures, or a label chosen by its group's figures."""

    metric: str | None = Field(
        default=None, description="지표 id. 등록된 지표가 맞으면 이것을 쓴다"
    )
    # Its metric's own conditions on a value held day after day, read as a condition on
    # it is (Condition.reading): its entries or its holders, said each time.
    reading: Literal["entries", "holders"] | None = Field(
        default=None,
        description="지표의 조건이 dynamics가 sticky인 값을 거를 때만 반드시: entries(그날 새로 "
        "그 값이 된 대상) 또는 holders(그날 그 값인 대상). 그 밖에는 비움",
    )
    aggregation: _Shown | SkipJsonSchema[Spread] = Field(
        default=None,
        description="지표가 없을 때만. first·last: 대상마다 by 컬럼 순으로 첫·마지막 행의 "
        "column 값 (예: 첫 결제의 유형). list: 그룹마다(차원이 없으면 전체) 행들의 column "
        "값을 separator로 이어 붙인 한 문자열 (예: 쉼표로 이은 이름들). 행마다 하나씩이라 "
        "같은 값도 거듭 나오고, 값이 없는 행은 빼며, 값이 하나도 없으면 null",
    )
    by: ColumnName | None = Field(
        default=None,
        description="first·last의 순서 컬럼 (같은 테이블의 시간 컬럼). list에서는 질문이 "
        "순서를 말할 때만 그 순서의 컬럼 (안쪽 질의의 순위 수치 m0… 포함). 비우면 값 순",
    )
    descending: bool = Field(
        default=False, description="list에서 by가 큰 값부터일 때만 true (상위 n개를 높은 순으로)"
    )
    separator: str = Field(
        default=", ", description="list의 구분자. 질문이 다른 구분자를 말할 때만 바꾼다"
    )
    rows_in: list[RowsIn] = Field(
        default=[],
        description="이 측정값에만 걸리는 rows_in: 같은 대상이 어떤 테이블에 (다음 기간에) "
        "행이 있는 경우만 (예: 리텐션의 분자)",
    )
    filters: list[Condition | ConditionTree] = Field(
        default=[],
        description="이 측정값에만 걸리는 조건: 조건을 만족하는 행만 세거나 더할 때 "
        "(예: 비율의 분자). 질문 전체에 걸 조건은 QuerySpec.filters",
    )
    used_terms: list[str] = Field(
        default=[],
        description="이 측정값만 defined 용어로 셀 때 그 용어들 (예: 장편 영화 수와 전체 영화 수의 "
        "앞의 것). 그 조건은 쓰지 않는다. 질문 전체가 그 용어면 QuerySpec.used_terms",
    )
    excluded_terms: list[str] = Field(
        default=[], description="이 측정값만 defined 용어를 빼고 셀 때 그 용어들"
    )
    # The numbers the question compares this measure's own column with, by their places
    # in QuerySpec.stated (kind number): what picks its metric's reading at a threshold
    # (query/metric_choice.threshold_choice). A place, never the number again: the number
    # and its words are listed once, and a copy of the measure (each side, each member)
    # carries its places with it.
    stated: list[int] = Field(
        default=[],
        max_length=8,
        description="stated 중 질문이 이 측정값(지표)의 컬럼을 견준 수(kind number)의 순서(0부터) "
        "(15분 이상, at least 15 minutes): 지표의 기준과 같든 다르든 말한 그대로. 그 밖의 "
        "조건의 수는 아니다",
    )
    table: str | None = Field(default=None, description="지표가 없을 때만: database.table")
    column: ColumnName | None = Field(default=None, description="지표가 없을 때만. count(*)면 null")
    expression: Expression | None = Field(
        default=None,
        description="지표가 없을 때 행마다 계산하는 수(점수·지수처럼 컬럼 여럿을 식으로 묶은 "
        "값, 값을 수로 읽는 mapped 포함): 이때 column은 비우고 aggregation(sum·avg·min·max)이 "
        "그 값을 집계한다. 행이 대상마다 하나가 아니면 대상의 키로 나눈 차원과 max로 대상마다 "
        "한 값",
    )
    label: str = Field(description=f"결과 컬럼 이름({IN_READER_LANGUAGE})")
    # The decimal places the question (or the person's answer) asks this figure shown in:
    # rounded where the answer shows it, never where it is ordered, cut or computed from
    # (definition table measure.decimals).
    decimals: int | None = Field(
        default=None,
        ge=0,
        le=6,
        description="질문(이나 사용자 답)이 이 수치를 소수 몇째 자리까지 보이라고 할 때만 그 "
        "자리 수 (소수 둘째 자리까지, rounded to 2 decimal places: 2. 정수로 반올림: 0). 비율을 "
        "퍼센트로 보일 때도 퍼센트의 자리 수. 순위·정렬·상위 n·다른 값의 계산은 반올림 전 "
        "값으로 한다. 말하지 않았으면 null",
    )
    derive: Derived | None = Field(
        default=None,
        description="다른 측정값들로 만든 값(차이·비중·누적·증감률 등). "
        "이때 metric·aggregation은 비운다",
    )
    gap: Gap | None = Field(
        default=None,
        description="행마다 같은 대상의 직전 행까지의 시간을 값으로 삼아 aggregation으로 집계 "
        "(예: 결제 간 평균 간격). table은 그 행들의 테이블, column은 비움",
    )
    between: Between | None = Field(
        default=None,
        description="행마다 두 날짜 사이의 시간을 값으로 삼아 aggregation으로 집계 "
        "(예: 두 날짜 사이 일수의 중앙값). table은 대상마다 한 행인 테이블, "
        "column은 비움",
    )
    window: Window | None = Field(
        default=None,
        description="이 측정값만의 상대 기간 (예: 어떤 날짜 전 N일과 후 N일을 두 측정값으로)",
    )
    period_shift: Literal["previous", "year_ago"] | None = Field(
        default=None,
        description="같은 측정을 직전 같은 길이의 기간(previous) 또는 1년 전(year_ago)으로 옮겨 "
        "계산. period가 있어야 하고 시간 단위 차원과는 함께 쓰지 않는다",
    )
    # What the question's period, or the one `period_shift` moves it to, opens with: the figure of
    # the one day before its first (definition table shift.period). A field of its own, and no
    # value of period_shift: a release that does not know it still reads the answers that hold it.
    opening: bool = Field(
        default=False,
        exclude_if=lambda value: not value,
        description="기간이 시작할 때 있던 수(월초 회원 수, 기초 재고): 기간 첫날의 바로 전날 "
        "하루의 값으로 계산. 날마다의 상태를 적는 테이블(table_role snapshot)의 측정에 쓴다. 기간 "
        "중 생긴 수를 기간이 시작할 때 있던 수로 나누는 비율의 분모가 이것이다. period가 있어야 "
        "하고 시간 단위 차원과는 함께 쓰지 않는다",
    )
    divide_by: str | None = Field(
        default=None,
        description="비율일 때 분모 지표 id. 다른 테이블의 지표도 된다 "
        "(분자 지표를 분모 지표로 나눈 값)",
    )
    denominator_scope: Literal["all_rows", "defined_rows"] | None = Field(
        default=None,
        description="비율의 분모 범위를 질문이 명시할 때만: all_rows(값이 없는 행도 포함한 "
        "전체 모집단), defined_rows(분자가 비교하거나 합산하는 값이 있는 행만). "
        "예: '전체 운행 중 지연 비율'은 all_rows. '전체 기간'이나 "
        "'모든 숫자를 소수점 둘째 자리로 표시'는 분모 범위가 아니므로 null. "
        "행별 expression을 avg로 집계할 때 all_rows는 합을 이 측정값의 전체 입력 행 수로 나눈다. "
        "null이면 등록된 분모 정의와 측정값의 유효 범위를 따른다",
    )
    # What the figure is where a row it counts holds no value (definition table
    # measure.when_missing). None: such a row is left out, as SQL's aggregates leave it.
    when_missing: Literal["unknown"] | None = Field(
        default=None,
        description="값을 모르는 행이 하나라도 있으면 그 수치도 모르는 값이라고 문서나 질문이 말할 "
        "때만 unknown: 세는 행 중 column(이나 expression)의 값이 없는 행이 있는 그룹은 이 "
        "측정값이 비고, 이 값으로 만든 비율·차이도 빈다 (sum·avg·min·max·median·p90…). "
        "null이면 값이 없는 행을 빼고 집계한다",
    )
    overall: Overall | None = Field(
        default=None,
        description="그룹의 값 옆에 같은 값을 질문의 모든 행(또는 within 그룹의 행)으로 센 값 "
        "(예: 전체 평균, 그 지역 전체 합계). 비교(compare)나 파생(derive)에 쓴다. 집계나 "
        "지표일 때만, 순위의 기준은 아니다",
    )
    labels: Labels | None = Field(
        default=None,
        description="그룹마다 그 그룹의 수치로 고르는 이름표(상태·등급): branches의 when은 "
        "figure(measures의 순서로 그 그룹의 수치를 견줌). 이때 metric·aggregation·table·"
        "column은 비운다. sort로 적은 차례대로 정렬할 수 있고, 순위·비교·파생의 기준은 아니다",
    )
    ranked_by: str | None = Field(
        default=None,
        description="top_share가 있을 때만: 이 측정값은 바깥 그룹마다 안쪽 행 중 이 안쪽 "
        "측정값(m0…)이 높은 상위 퍼센트의 행만 센다 (상위 1% 유저의 획득량: column m0, "
        "ranked_by m0). 순위는 이 측정값 자기 조건이 남긴 행 중 그 값이 0보다 큰 행 사이에서 "
        "매긴다",
    )
    # A calculation over many rows a document defines (a maximum, a total, a rate), by its id
    # (query/held.py, kind measures): expanded by the code into the definition's own measures
    # before anything reads the spec (plan/held.placed), never compiled as written. Its
    # schema is the model's only while one is shown (intent.tool_spec), so a request without
    # one is as before.
    definition: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)
    # On a measure the code expanded from one: "<id>@<digest>" on the definition's number,
    # "<id>@<digest>#<k>" on the k-th figure it is computed of. Never the model's.
    held: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)
    # The same of a reference that says which rows it is counted on, and what it says.
    narrowed: SkipJsonSchema[Narrowed | None] = Field(default=None, exclude_if=_unset)
    # Set by the code on a definition's average over rows that repeat its subject.
    repeats: SkipJsonSchema[Repeats | None] = Field(default=None, exclude_if=_unset)
    # Set by the code: those of the columns it reads the numbers of that are each read in the unit
    # they are given in (definition table measure.given_in).
    given_in: SkipJsonSchema[list[GivenIn]] = Field(default=[], exclude_if=_empty)

    @property
    def moved(self) -> Moved | None:
        """How its period is moved from the question's; None where it is not."""
        return _OPENED[self.period_shift] if self.opening else self.period_shift

    @field_validator("aggregation", mode="wrap")
    @classmethod
    def _spread_by_the_code(
        cls, value: Any, read: ValidatorFunctionWrapHandler, info: ValidationInfo
    ) -> Any:
        """What the writer wrote is one of those it is shown, and told back as before."""
        if (info.context or {}).get("model"):
            return _SHOWN.validate_python(value)
        return read(value)

    @model_validator(mode="after")
    def _weighed_by_the_code(self, info: ValidationInfo) -> Self:
        if self.repeats is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("repeats_server_only", "repeats is server-issued")
        if self.given_in and (info.context or {}).get("model"):
            raise PydanticCustomError("given_in_server_only", "given_in is server-issued")
        return self


class Unlisted(BaseModel):
    """Of the registered things a breakdown shows every one of (Dimension.fill), those that are
    not what its table is by, the office staff of a table by driver: a thing whose own row, in
    the table that registers them all, holds one of `values` in `column` has none of its own where
    no row is counted for it (definition table roster.unlisted). It says nothing of which rows
    are counted: one that names such a thing is counted, and the thing shown, as ever."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(min_length=1)
    values: list[str] = Field(min_length=1)


class Dimension(BaseModel):
    table: str
    column: ColumnName = Field(default="", description="나눌 컬럼. rows_in으로 나눌 때는 비움")
    via: list[str] = Field(default=[], max_length=32, description=_VIA)
    membership: SkipJsonSchema[Membership | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    label: str
    rows_in: RowsIn | None = Field(
        default=None,
        description="다른 테이블에 행이 있는 대상과 없는 대상으로 나눌 때 (있음/없음 두 그룹). "
        "table은 그 테이블. 한 쪽만 셀 때는 QuerySpec.rows_in",
    )
    bins: list[FiniteFloat] | None = Field(
        default=None,
        description="숫자 컬럼을 구간으로 나눌 때 경계값들(오름차순). 예: [10, 50, 100] -> "
        "10 미만, 10~50, 50~100, 100 이상",
    )
    time_grain: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="시간 컬럼을 일·주·월·연 단위로 묶을 때"
    )
    fill: bool = Field(
        default=False,
        description="time_grain 기준에서 행이 없는 구간도 0으로 채워 보일 때 "
        "(시간 기준 하나일 때만). 시간이 아닌 기준에서는 등록된 항목을 행이 없는 것까지 모두 "
        "보일 때(등록된 지점 전부): 질문이나 그 묶음에 대한 document_rules가 모두 보이라고 할 "
        "때만. 함께 쓰는 다른 기준은 같은 항목의 컬럼뿐",
    )
    # With `fill`: no figure of a thing that no row is counted for has a value, a count or a sum
    # no more than an average (definition table roster.every). Never the model's: set by the code
    # where the document that has every one listed has it so (query/whole_list.py).
    blank: SkipJsonSchema[bool] = Field(default=False, exclude_if=lambda value: not value)
    # With `fill`: the kinds of registered things its table has no row of. Never the model's: set
    # by the code where the rows and the question's own words say so (query/roster_kinds.py).
    unlisted: SkipJsonSchema[Unlisted | None] = Field(default=None, exclude_if=_unset)
    labels: Labels | None = Field(
        default=None,
        description="행마다 조건으로 고르는 이름표로 나누거나 보일 때(구간·등급의 이름): "
        "branches의 when은 행의 조건. 이때 column은 비우고 table은 세는 테이블",
    )
    # The classes a document puts the rows in by name, by the id of its definition
    # (query/held.py, kind classes): expanded by the code into its labels before anything
    # reads the spec (plan/held.placed), never compiled as written. Its schema is the model's
    # only while one is shown (intent.tool_spec), so a request without one is as before.
    definition: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)
    # Beside one whose classes are told by the rows of each thing, as beside a condition's
    # (ConditionTree.within).
    within: SkipJsonSchema[Literal["question", "ever"] | None] = Field(
        default=None, exclude_if=_unset
    )
    # "<id>@<digest>" on a breakdown the code expanded from one. Never the model's.
    held: SkipJsonSchema[str | None] = Field(default=None, exclude_if=_unset)
    # Set by the code on a breakdown by a column of numbers: its values, and the edges of its
    # `bins`, are in the unit they are given in (definition table measure.given_in).
    given_in: SkipJsonSchema[GivenIn | None] = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _said_of_it(self, info: ValidationInfo) -> Self:
        if self.blank and (info.context or {}).get("model"):
            raise PydanticCustomError("blank_server_only", "blank is server-issued")
        if self.unlisted is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("unlisted_server_only", "unlisted is server-issued")
        if self.given_in is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("given_in_server_only", "given_in is server-issued")
        if self.within is not None and self.definition is None and self.held is None:
            raise PydanticCustomError("dimension_within", "within is said beside a definition")
        return self


RelativeKind = Literal[
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "this_year",
    "last_year",
    "last_n_days",
    "last_n_months",
    "named",
    "named_range",
    "month_last_week",
]


class RelativePeriod(BaseModel):
    """A period said relative to today ("지난달", "최근 7일", "7월 3일"): its days are found
    on the calendar by the plan compiler (plan/periods.py), never written by the model.
    `named` is a month, or a day of it, said without its year; `named_range` a range of
    days said without its year ("7월 1일~15일"); `month_last_week` the Monday-to-Sunday
    week holding a month's last day ("9월 마지막 주"), of the year the question says.
    What the question says of it is the writer's structure, checked against its words
    (relative_days): the words saying its length (`length`), the year it states."""

    relative: RelativeKind
    n: int | None = Field(
        default=None,
        ge=1,
        le=3660,
        description="last_n_days의 일 수(최근 N주는 7N일), last_n_months의 달 수. 질문이 "
        "길이를 말하지 않았으면(최근 주문) null",
    )
    # The question's words saying `n` ("2주", "일주일"): an n they are not the question's words
    # for is the writer's own, and a bare "최근" is read as the code's one length
    # (relative_days.bare_recent). A spec stored before it was asked has n alone.
    length: str | None = Field(
        default=None,
        description="n을 말한 질문의 말 그대로(2주, 7일, 일주일, 3개월). 길이를 말하지 "
        "않았으면 null",
    )
    month: int | None = Field(
        default=None,
        ge=1,
        le=12,
        description="named·month_last_week일 때 그 달, named_range일 때 첫날의 달",
    )
    day: int | None = Field(
        default=None,
        ge=1,
        le=31,
        description="named일 때 그 날(없으면 그 달 전체), named_range일 때 첫날",
    )
    to_month: int | None = Field(
        default=None, ge=1, le=12, description="named_range일 때 마지막 날의 달"
    )
    to_day: int | None = Field(default=None, ge=1, le=31, description="named_range일 때 마지막 날")
    year: int | None = Field(
        default=None,
        ge=1900,
        le=2999,
        description="month_last_week일 때 질문이 숫자로 말한 그 해(2025년 9월 마지막 주 → 2025)",
    )
    years_back: int | None = Field(
        default=None,
        ge=0,
        le=20,
        description="month_last_week일 때 질문이 해를 올해로부터 말하면 그 차이"
        "(올해 0, 작년 1, 재작년 2). 해를 말하지 않으면 null",
    )
    week_before: bool = Field(
        default=False,
        description="month_last_week일 때 질문이 그 앞 주도 말하면 true(9월 마지막 주와 그 전주)",
    )
    column: ColumnRef | None = None
    # The day it is said from when not today (the definition table's period.from_day): a
    # stated day.
    from_day: Period | None = Field(
        default=None,
        description=(
            "상대 기간을 오늘이 아니라 질문이 연도와 함께 말한 하루로부터 셀 때 그 하루, quote까지 "
            "(2026년 3월 5일 기준 최근 2주 → 2026-03-05). 그 날은 기간에 들지 않는다"
        ),
    )


class JoinPathChoice(BaseModel):
    """A server-issued choice of a relationship for one reference in the current spec."""

    start: str
    table: str
    field: str
    via: list[str]
    signature: str


class Option(BaseModel):
    label: str = Field(
        description="짧은 선택지 이름: 사람이 읽는 이름과 데이터의 값('이름 (값)' 꼴)"
    )
    description: str = Field(default="", description="이 선택이 무엇을 뜻하는지 한 줄")
    meaning: str = Field(
        default="", description=f"이 선택일 때 용어의 뜻 한 문장({IN_READER_LANGUAGE})"
    )
    refers: list[TermRef] = Field(default=[], description="카탈로그의 테이블·컬럼·값만")
    join_path: JoinPathChoice | None = Field(default=None, exclude_if=lambda value: value is None)
    # The year of the data an option of a year asked back stands for (relative_days: a
    # period said without one): the code's, carried so a later question reads the pick
    # by it, never by the option's words.
    year: SkipJsonSchema[int | None] = Field(default=None, exclude_if=lambda value: value is None)
    # The days an option of a "recently" asked back stands for (relative_days.recent_days),
    # first and last: the code's, carried as the year is.
    days: SkipJsonSchema[tuple[date, date] | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The executable definition a document's formula offered for another word is minted into
    # (definition_choice.definition_option; core.query.held.HeldDefinition, as stored): the
    # code's, carried so the pick holds it as the person's (terms.term_from_option).
    held: SkipJsonSchema[dict[str, Any] | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The documents (by id) whose words it is written in: the code's, carried so that what a
    # pick teaches stays theirs who may read them (TermKnowledge.documents).
    documents: SkipJsonSchema[list[str]] = Field(default=[], exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def _server_join_choice(self, info: ValidationInfo) -> Self:
        if self.join_path is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("join_choice_server_only", "join_path is server-issued")
        if self.year is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("year_server_only", "year is server-issued")
        if self.days is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("days_server_only", "days is server-issued")
        if self.held is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("held_server_only", "held is server-issued")
        if self.documents and (info.context or {}).get("model"):
            raise PydanticCustomError("documents_server_only", "documents is server-issued")
        return self


class OutsideAsk(BaseModel):
    """What a question back of rows outside a default (outside_default.asked_back) asks
    of: the default's values, and the language it was asked in. Server-issued, carried so
    the code reading the question back later (application outside_parts) knows it as one,
    and of which values, without reading its sentences."""

    values: list[str] = []
    language: str = ""


class AlsoAsked(BaseModel):
    """Another word the same question back asks about beside its `term`: every word the
    answer still needs is asked in one turn, never one a turn."""

    term: str = Field(description="질문 속의 그 말 그대로")
    reads_as: Literal["stored", "computed", "condition"] = Field(
        default="stored",
        description="이 말이 무엇으로 읽히는지, term의 reads_as와 같은 뜻",
    )


class Clarification(BaseModel):
    # "value": a number the question needs in a unit (`unit`) that a definition left
    # unstated ("역 근처" with no distance, query/defined_concepts.py): asked by the code,
    # never the model's (its schema leaves it out), answered in words ("500m").
    kind: Literal["term", "choice"] | SkipJsonSchema[Literal["value"]] = Field(
        default="term",
        description=(
            "term: 카탈로그·용어로 뜻을 알 수 없는 말(이 프로젝트만의 이름·묶음·정의). "
            "choice: 뜻은 알지만 질문이 값을 정하지 않은 것(어느 대상·어느 기간·어느 항목)"
        ),
    )
    term: str = Field(description="질문 속의 그 말 그대로")
    question: str = Field(description=f"사용자에게 되물을 질문({IN_READER_LANGUAGE})")
    options: list[Option] = Field(
        default=[], description="카탈로그에 근거한 후보 2~4개. 근거가 없으면 비운다"
    )
    # What a word of kind "term" reads as, which decides the form it is asked in
    # (computed_terms.as_asked): a figure computed from other values is asked how it is
    # computed, never which column it is (2026-12-04, BIRD-Interact lite: a score asked
    # "which column" was answered "none, it is calculated", then refused for want of a
    # formula the person was never asked for).
    reads_as: Literal["stored", "computed", "condition", "mapping"] = Field(
        default="stored",
        description=(
            "kind term일 때 그 말이 무엇으로 읽히는지. stored: 카탈로그에 다른 이름으로 "
            "저장돼 있을 법한 값 하나(컬럼·코드·라벨), options는 그 컬럼·값 후보. computed: "
            "다른 값들로 계산하는 수치(점수·지수·비율·율·심각도)인데 지표·용어·문서 어디에도 "
            "계산법이 없음, 계산식을 묻고 options는 비운다. condition: 어떤 행·대상을 세는지 "
            "가르는 기준(묶음·상태·기준값·등급·표준), options는 조건 후보. mapping: 계산이 "
            "컬럼의 값마다 읽을 수(등급마다의 점수 등)를 아무도 주지 않음, 그 수를 묻고 "
            "options는 값마다 수를 빠짐없이 적은 구체적인 대응 2~3개(label에 그 대응, refers에 "
            "그 컬럼). 사람이 고르거나 동의하기 전에는 어느 것도 쓰지 않는다"
        ),
    )
    # The other words this one question back asks about (kind "term"), each answered in the
    # same reply (computed_terms.as_asked shapes it; application question_terms reads the
    # reply for each). The model writes it (intent.tool_spec shows it the field); the API's
    # schema leaves it out, so a screen that knows only `question` shows it unchanged.
    also: SkipJsonSchema[list[AlsoAsked]] = Field(default=[], exclude_if=lambda v: not v)
    unit: SkipJsonSchema[str | None] = Field(default=None, exclude_if=lambda v: v is None)
    # A question back of rows outside a default (OutsideAsk): the code's, never the
    # model's (its schema leaves it out, and a model's is refused).
    outside: SkipJsonSchema[OutsideAsk | None] = Field(default=None, exclude_if=lambda v: v is None)
    # The documents (by id) its question says the words of, beside those of its options
    # (Option.documents): the code's, as `outside` is.
    documents: SkipJsonSchema[list[str]] = Field(default=[], exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def _server_outside(self, info: ValidationInfo) -> Self:
        if self.outside is not None and (info.context or {}).get("model"):
            raise PydanticCustomError("outside_server_only", "outside is server-issued")
        if self.documents and (info.context or {}).get("model"):
            raise PydanticCustomError("documents_server_only", "documents is server-issued")
        return self

    def documents_shown(self) -> list[str]:
        """The documents whose words it shows: its question's, and its options'."""
        return list(
            dict.fromkeys([*self.documents, *(d for o in self.options for d in o.documents)])
        )


class AssumedTerm(BaseModel):
    term: str = Field(description="질문 속의 말 그대로")
    meaning: str = Field(
        description=f"그 말을 무엇으로 읽었는지 한 문장({IN_READER_LANGUAGE}. "
        "예: 한 지표를 다른 지표로 나눈 비율로 읽었다)"
    )
    refers: list[TermRef] = Field(default=[], description="카탈로그의 테이블·컬럼·값만")
    # What the writer says of its own reading, by which the person is asked of the word or
    # told of the reading (assumed_words). None: a spec written before it was asked for.
    needs_rule: bool | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="누군가 기준을 정해야 어느 행이나 어떤 수인지 정해지는 말이면 true(한도, 등급, "
        "점수, 계산식, 묶음). 데이터가 가진 것·상태·속성을 다른 이름으로 부른 말이면 false",
    )
    could_be: list[TermRef] = Field(
        default=[],
        exclude_if=lambda v: not v,
        description="그 말이 가리킬 수도 있고, 그것으로 읽으면 다른 행이나 다른 수가 되는 "
        "카탈로그의 다른 컬럼이나 값 모두(같은 이름의 다른 컬럼, 한 행에 적힌 다른 사람이나 날짜, "
        "가까운 다른 값). 없으면 []",
    )


class TopPerGroup(BaseModel):
    """The first n groups within each value of one dimension (top 3 items per game)."""

    dimension: int = Field(description="이 dimensions 순서의 값마다")
    n: int = Field(ge=1, le=100)
    measure: int = Field(default=0, description="이 measures 순서의 값으로 순위")


class MeasureCompare(BaseModel):
    """Keep only the groups where a measure compares so with another measure or a number."""

    measure: int = Field(description="measures의 순서(0부터)")
    op: Literal["=", "!=", ">", ">=", "<", "<="]
    other: int | None = Field(default=None, description="비교할 다른 measure의 순서(0부터)")
    value: FiniteFloat | None = Field(default=None, description="숫자와 비교할 때 그 숫자")


class TopShare(BaseModel):
    """Of an inner query's rows, those in the top percents by an inner figure, within each
    outer group, each percent a row of the answer (compiler_semantics.ko.txt,
    `over.top_share`): the measures ranked_by that figure count only them."""

    percents: list[FiniteFloat] = Field(
        min_length=1,
        max_length=10,
        description="상위 몇 %인지 (상위 1%, 3% → [1, 3]). 퍼센트마다 답의 한 행이 된다. "
        "커트라인은 올림(행 수 * 퍼센트 / 100을 올린 수의 행)",
    )
    label: str = Field(default="상위 %", description=f"퍼센트 열의 이름({IN_READER_LANGUAGE})")


# Rows an answer shows when the question asks for no top n: every group, up to this.
ROWS_SHOWN = 1000


class Top(BaseModel):
    """The first n rows by one measure (the first unless `measure` names another): the
    highest, or the lowest."""

    n: int = Field(
        ge=1,
        le=ROWS_SHOWN,
        description="보일 행 수, offset 뒤에서 센다 (상위 5 → 5, 3위~5위 → offset 2, n 3)",
    )
    lowest: bool = Field(default=False, description="true: 가장 낮은 n개 (하위 n)")
    measure: int = Field(
        default=0,
        ge=0,
        description="순위를 매길 measures의 순서(0부터, 파생 측정값도 된다). 질문이 순위를 매기는 "
        "값이 첫 측정값이 아닐 때만",
    )
    # Definition table top.rows (D41): the n picked are the counted table's rows, each its own
    # group (its key added to the breakdown), never a group of rows alike in the dimensions;
    # ties are broken by the key in the ranking's direction. A spec stored before it reads
    # groups, as it was compiled.
    rows: bool = Field(
        default=False,
        description="true: 고르는 것이 세는 테이블의 행 하나하나일 때(가장 최근 스냅샷, 가장 큰 "
        "주문 3건): 차원이 같은 행을 한 그룹으로 묶지 않고 행마다 고른다. 같은 값이면 테이블의 "
        "키로 고른다. 고르는 것이 그룹(시각마다, 사람마다)이면 false",
    )


class InnerQuery(BaseModel):
    """A query computed first, per subject (each player's total), whose rows the outer
    query aggregates again (the median of those totals by country)."""

    measures: list[Measure] = Field(
        description="대상마다의 값: 테이블 여럿의 집계도 되고, 두 값의 차이·비율·합·증감률이나 "
        "안쪽 기준 그룹 안의 비중(derive)도 된다 (시간 순으로 읽는 파생은 아니다)"
    )
    dimensions: list[Dimension] = Field(
        description="대상마다 한 행이 되게 나누는 기준 (예: 대상 id)"
    )
    filters: list[Condition | ConditionTree] = []
    period: Period | None = None
    windows: list[Window] = []
    rows_in: list[RowsIn] = []
    compare: list[MeasureCompare] = Field(
        default=[],
        description="바깥 질의가 세기 전에 대상을 거르는 조건 (예: 합계가 100을 넘는 대상만)",
    )
    top: Top | None = Field(
        default=None,
        description="안쪽 측정값 순으로 처음 n개 대상만 바깥 질의가 셀 때 (예: 상위 10명의 평균)",
    )
    # On one the code wrote for a reference to a number made of each thing's own
    # (query/held.HeldDefinition.over): its tag, and the parts of the question that stand in it.
    narrowed: SkipJsonSchema[Narrowed | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )


# The most a question's rows are put in order by.
ORDER_KEYS = 8


class OrderKey(BaseModel):
    """One of what the rows are put in order by: a measure, or a dimension. Exactly one."""

    measure: int | None = Field(
        default=None,
        ge=0,
        exclude_if=_unset,
        description="정렬할 measures의 순서(0부터, 파생 측정값도 된다). 높은 값부터이고, 낮은 "
        "값부터면 lowest. labels가 있는 측정값은 이름표를 적은 차례대로이고, 거꾸로면 lowest",
    )
    lowest: bool = Field(default=False, description="measure를 낮은 값부터")
    dimension: int | None = Field(
        default=None,
        ge=0,
        exclude_if=_unset,
        description="측정값이 아니라 기준으로 정렬할 때 dimensions의 순서(0부터). 이른 날짜, 작은 "
        "값, 가나다순부터이고, labels는 적은 차례대로다. 거꾸로면 descending",
    )
    descending: bool = Field(
        default=False,
        exclude_if=_empty,
        description="dimension을 거꾸로: 늦은 날짜, 큰 값부터, labels는 마지막에 적은 것부터",
    )

    @model_validator(mode="after")
    def _one_way(self) -> Self:
        if (self.measure is None) == (self.dimension is None):
            raise PydanticCustomError(
                "order_key", "the rows are ordered by a measure or by a dimension, one of the two"
            )
        if self.lowest and self.descending:
            raise PydanticCustomError(
                "order_direction", "lowest is a measure's direction, descending a dimension's"
            )
        return self

    @property
    def turned(self) -> bool:
        """The other way than the one it has of itself: a measure's lowest first, a
        dimension's last first."""
        return self.lowest if self.measure is not None else self.descending


class Sort(OrderKey):
    """The order the question asks the rows shown in, by a measure or a dimension, then by
    each of `then` among the rows alike in those before: every row, or the top n once they
    are picked (definition table order.asked)."""

    then: list[OrderKey] = Field(
        default=[],
        max_length=ORDER_KEYS - 1,
        exclude_if=_empty,
        description="앞의 것이 같은 행을 차례로 가르는 다음 기준 (예: '지점별로, 그 안에서 매출이 "
        "큰 순' → 지점 dimension, then 매출 measure)",
    )

    @property
    def by(self) -> list[OrderKey]:
        """What the rows are ordered by, the first first."""
        return [self, *self.then]

    @property
    def by_measures(self) -> list[int]:
        """The measures among them."""
        return [k.measure for k in self.by if k.measure is not None]


class DimensionOrder(BaseModel):
    """Display the groups in the order of a returned dimension."""

    dimension: int = Field(ge=0, description="Zero-based index in dimensions.")
    descending: bool = False


class StatedScope(BaseModel):
    """What the question says of a whole kind of thing, in its own words (query/stated_scopes.py):
    every one of the kind at once ("전체 고객사", "서비스별", "all regions"), one left out ("우리
    회사 제외", "AB 말고", "other than ours"), or a service or a part named by its name ("Shared
    서비스", "us 고객"). The code reads these, never the question's words for them; `quote` is
    checked against the words read, and `of` against the quote."""

    reading: Literal["every", "except", "named"] = Field(
        description="every: 질문이 그 종류 전부를 한꺼번에 묻는다(전체·모든·각·~별·~마다, all, "
        "every, each, per, by). except: 질문이 그것을 빼고 묻는다(~ 제외, 빼고, 말고, ~가 아닌, "
        "except, other than, excluding). named: 질문이 서비스나 부분을 그 이름·약어로 "
        "가리킨다"
    )
    of: str = Field(
        min_length=1,
        description="every면 그 종류를 가리키는 말(고객사, 서비스, customers), except·named면 "
        "빼거나 가리킨 것의 이름(우리 회사, AB): 질문에 쓰인 그대로, quote 안의 말",
    )
    kind: Literal["service", "part", "value"] = Field(
        default="value",
        description="of가 무엇인지: service(terms 중 테이블들을 묶는 서비스·그룹, every면 "
        "서비스 전부), part(한 모집단을 나눠 담은 테이블들의 한 부분: 지역·국가별 테이블의 "
        "us·eu, every면 그 부분 전부: 전체 지역, all regions), value(그 밖: 컬럼의 값들, "
        "용어)",
    )
    quote: str = Field(
        min_length=1, description="그렇게 말한 질문의 말 그대로 (전체 고객사, AB 제외)"
    )


class RecordSource(BaseModel):
    """The table whose records a plain list is about, explicitly selected by its author."""

    table: str = Field(min_length=1, description="기록 목록의 기준 테이블: 카탈로그의 table id")


StatedKind = Literal["period", "number", "age", "age_day"]


class Stated(BaseModel):
    """Words of the question that bound what is counted, as it says them: listed by the
    writer, then checked by code against the question (its quote is the question's) and
    against the spec (that the spec holds what they say), never read by code as words:
    a period's (relative_days), an age's and the day it is held on (age_reference), a
    number's (condition_coverage.numbers: that the spec holds it; one a measure compares
    its own column with, by its place in Measure.stated, picks that measure's reading at a
    threshold, metric_choice.threshold_choice)."""

    kind: StatedKind = Field(
        description=(
            "period: 세는 행이 든 달력의 기간 하나(어제, 지난주, 2026년 7월, 9월 마지막 주; 비교할 "
            "앞 기간이나 행마다의 window는 아님). number: 숫자와 비교로 말한 조건(35레벨 이상, "
            "5만 개 이상, 14일 이상 미접속, 15분 이상 지연). age: 대상이 가진 나이나 가입 "
            "기간(65세 이상, 가입 3년 이상). age_day: 그 나이·기간을 셀 날을 말한 말(2025년 말 "
            "기준, 현재, 당시)"
        )
    )
    quote: str = Field(min_length=1, description="질문의 말 그대로")
    value: FiniteFloat | None = Field(
        default=None, description="number일 때 비교하는 그 수, 단위를 푼 값(5만 → 50000)"
    )
    op: Literal[">=", ">", "<=", "<"] | None = Field(
        default=None,
        description="number일 때 질문이 그 수와 함께 말한 비교(이상 >=, 초과·넘게 >, 이하 <=, "
        "미만 <; at least >=, over >, at most <=, under <). 말하지 않았으면 null",
    )
    of: Literal["figure", "denominator"] = Field(
        default="figure",
        description="number일 때, 비율에서 그 수가 나누는 쪽(divide_by: '~로 나눈', '~ 대비', "
        "'~ 중', out of, among)의 것이면 denominator, 아니면 figure",
    )


class QuerySpec(BaseModel):
    answerable: bool = Field(description="지식으로 답할 수 있으면 true")
    reason: str = Field(
        default="", description=f"답할 수 없거나 가정한 것이 있으면 적는다({IN_READER_LANGUAGE})"
    )
    # What its words claim of the SQL, the data or the rows, quoted (said.py): the
    # code holds each to what was measured, never reading the words for it.
    said: list[Said] = Field(default=[], description=SAID_FIELD)
    chat: str = Field(
        default="",
        description="데이터에 대한 질문이 아닐 때(인사, 잡담, 사용법·도움 요청) 그 말에 대한 짧고 "
        "친근한 답, 그 말과 같은 언어로. 이때 answerable=false, 되묻지 않는다",
    )
    unsupported: str = Field(
        default="",
        description="이 스펙의 필드로는 표현할 수 없는 계산이라 답할 수 없을 때, 그 계산 모양의 "
        "이름: 서너 단어, 테이블·컬럼·업무 용어 없이 (예: '집계 후 재집계', '행마다 첫 번째 "
        "고르기'). 데이터가 없어서라면 비움",
    )
    # Why a spec refused, as its writer says: what the catalog lacks (final) or a
    # calculation these fields cannot say over data that holds every input (a later
    # path, writing its own query, tries: answer._what_it_asks). Read by the code, never
    # its reason's words.
    refused_for: Literal["", "data", "shape"] = Field(
        default="",
        exclude_if=lambda v: not v,
        description="answerable=false이고 인사도 되묻기도 아닐 때 그 이유의 종류: data=질문에 "
        "필요한 값·테이블·조인이 카탈로그에 없음, shape=필요한 값은 모두 카탈로그에 있지만 이 "
        "스펙의 필드로 그 계산을 표현할 수 없음(그 모양의 이름은 unsupported에). 답할 수 "
        "있으면 비움",
    )
    # What a refusal for want of data says is missing, as the catalog would name it: the
    # code looks each up (catalog_lacks), and only a refusal whose every name is absent
    # from the catalog is final; one naming something the catalog or this conversation
    # holds (a field inside a JSON column it reads, a figure the person defined) is read
    # once more, told where each is (answer._spec_path), and if refused again, like one
    # naming nothing, goes on to a later path (answer._what_it_asks).
    lacks: list[str] = Field(
        default=[],
        exclude_if=lambda v: not v,
        description="refused_for=data일 때 질문에 필요한데 카탈로그에 없는 값마다 하나씩, "
        "카탈로그가 부를 이름으로: table.column (JSON 텍스트 컬럼 안의 필드면 "
        "table.column.필드경로). 그 밖에는 비움",
    )
    stated: list[Stated] = Field(
        default=[],
        description="질문이 세는 범위를 정한 말(기간, 숫자로 말한 조건, 나이·가입 기간과 그 "
        "기준일)을 질문에 나온 그대로 하나씩. 없으면 비움. 측정값의 컬럼을 견준 수도 여기에 "
        "한 번만 적고, 그 측정값의 stated에 이 목록의 순서를 적는다",
    )
    # The question's words narrowing its rows by a quality, a state or a kind, and what
    # keeps them (restricting_words): checked against the spec's conditions.
    restricting: list[Restricting] = Field(default=[], description=RESTRICTING_FIELD)
    over: InnerQuery | None = Field(
        default=None,
        description="먼저 계산할 안쪽 질의. 있으면 이 질의의 measures·dimensions·filters는 안쪽 "
        "결과의 컬럼을 column에 쓴다: 안쪽 dimensions는 d0, d1…, measures는 m0, m1… "
        "(table은 'over'). 집계한 값을 다시 집계할 때 (예: 대상별 합계의 중앙값, 분포)",
    )
    # What of the documents' rules the figure is read by these fields do not hold, as its
    # writer says: never answered so, a later path that can hold them tries
    # (answer._spec_path). The authoring tool asks it only where documents are given.
    rules_unheld: list[str] = Field(
        default=[],
        exclude_if=lambda v: not v,
        description=RULES_UNHELD_FIELD,
    )
    # What the question asks the answer to show, recorded as the other paths' writers
    # record it (asked_outputs): the result is held to it (answer._spec_path), its column
    # a dimension's or a measure's label; one no field computes is recorded, its column
    # empty, and the question passed on.
    outputs: list[AskedOutput] = Field(
        default=[],
        exclude_if=lambda v: not v,
        description=OUTPUTS_FIELD
        + ". column은 그것을 보이는 dimensions·measures의 label 그대로. 이 스펙의 필드로 "
        "보일 수 없는 것(모든 행에 같은 값, 질문이 정한 이름표 등)도 적고 column은 비움",
    )
    measures: list[Measure] = []
    dimensions: list[Dimension] = []
    records_from: RecordSource | None = Field(
        default=None,
        description="측정값 없는 기록 목록의 기준 테이블. 관련 테이블의 기록이 없어도 이 "
        "테이블의 해당 기록을 목록에 남깁니다. 집계·인사·확인 질문에는 null. 출력 컬럼 순서로 "
        "정하지 말고 질문이 어떤 기록을 묻는지로 정합니다.",
    )
    filters: list[Condition | ConditionTree] = Field(
        default=[],
        description="질문의 행 조건: 모두 맞는 행만(AND). 서로 다른 컬럼의 또는(OR)·아닌(NOT)과 "
        "행마다 계산한 수의 비교, 같은 행의 두 컬럼끼리의 비교는 조건 나무"
        "(any_of·all_of·none_of·compared·columns)로",
    )
    # Which figure in time the question asks for, in its own words: a count over the
    # period ("7월 활성 유저 수"), the state of each day ("그날 기준", "보유"), a total
    # to date ("누적", "지금까지"), or said by none of them. Read by the code against each
    # metric's measured semantics (query/settle.py by_sense), never guessed from a name.
    time_sense: Literal["period", "day_state", "to_date", "unstated"] = Field(
        default="unstated",
        description=(
            "질문이 뜻하는 시간 기준: period(기간 동안 일어난 것, 일별·월별로 나눠도 period), "
            "day_state(그날 기준으로 가진 상태), to_date(그날까지의 누적), "
            "unstated(질문이 말하지 않음). 질문의 말로만 정합니다"
        ),
    )
    period: Period | None = Field(
        default=None,
        description="날짜로 말한 기간(7월 1일~15일). 질문에 기간이 없으면 null(최신 데이터 기준)",
    )
    period_relative: RelativePeriod | None = Field(
        default=None,
        description=(
            "상대로 말한 기간(어제, 지난주, 이번 달, 최근 N일·N주·N개월, 올해, 7월처럼 해 없는 날)"
            "의 종류. 날짜는 쓰지 않는다: 질문의 달력 기준일로 코드가 푼다. 이때 period는 null"
        ),
    )
    used_terms: list[str] = Field(
        default=[], description="해석에 쓴 terms의 term들(카탈로그의 terms 중)"
    )
    # A concept a person defined (a term marked `defined`), applied by the code as its
    # definition says (query/defined_concepts.py): which the question counts outside of.
    excluded_terms: list[str] = Field(
        default=[],
        description="질문이 빼고 세는 defined 용어들 ('~를 제외한', '~가 아닌', 'other than'): "
        "그 조건은 쓰지 않는다. 코드가 정의의 반대로 건다",
    )
    assumed_terms: list[AssumedTerm] = Field(
        default=[],
        description="terms에 없는 말을 스스로 판단해 카탈로그에 이었을 때 그 판단들"
        "(사용자가 확인하면 지식이 된다)",
    )
    scopes: list[StatedScope] = Field(
        default=[],
        max_length=16,
        description="질문이 어떤 종류 전부를 묻거나(전체 고객사, 서비스별, per customer), "
        "무엇을 빼고 묻거나(우리 회사 제외, AB 말고), 서비스를 이름으로 가리킨 말들. 없으면 비움",
    )
    asked_as: str = Field(
        default="",
        description="질문이 누가 묻는지·누구로서 묻는지 말한 말(계정·역할·관점), 질문 그대로. "
        "행에 조건을 걸지 않는다. 없으면 비움",
    )
    clarify: Clarification | None = Field(
        default=None, description="모르는 말이 있어 되물어야 할 때. 이때 answerable=false"
    )
    parts: list[str] = Field(
        default=[],
        description="서로 독립된 계산 둘 이상을 묻는 질문일 때만: 각각을 혼자 읽히는 "
        "질문으로 (원래 질문의 기간·대상·조건을 각 질문에 그대로). 이때 answerable=false, "
        "다른 필드는 비운다",
    )
    funnel: Funnel | None = Field(
        default=None,
        description="순서 있는 단계마다 도달한 대상 수 (앞 단계 뒤에 도달한 대상만). 있으면 "
        "measures·dimensions는 비운다",
    )
    during: During | None = Field(
        default=None,
        description="다른 테이블 행의 기간(시작~끝) 안에 든 행만, 그 행의 컬럼과 함께 "
        "(예: 이벤트 기간 중 매출을 이벤트 종류별로). dimensions·filters는 그 테이블 "
        "컬럼을 쓸 수 있다",
    )
    windows: list[Window] = Field(
        default=[],
        description="행마다 다른 상대 기간: 행의 날짜가 기준 날짜로부터 며칠 사이인 것만 "
        "(예: 기준 날짜부터 N일 이내). 코호트는 기준 날짜를 "
        "time_grain으로 묶은 차원",
    )
    rows_in: list[RowsIn] = Field(
        default=[],
        description="같은 대상이 다른 테이블에 행이 있는지(없는지)로 모든 측정값의 행을 거르기 "
        "(예: 한 테이블에는 행이 있고 다른 테이블에는 없는 대상)",
    )
    # The question's rows near another table's (Near): placed by the code for a concept a
    # person defined by a relation the data realizes, never by the model.
    near: SkipJsonSchema[list[Near]] = []
    top_per_group: TopPerGroup | None = Field(default=None, description="그룹마다 상위 n개만")
    top_share: TopShare | None = Field(
        default=None,
        description="over가 있을 때만: 안쪽 행(대상) 중 상위 몇 %만 셀 때 (상위 1% 유저의 "
        "합계). 순위를 매길 안쪽 측정값은 그 행만 셀 바깥 측정값의 ranked_by에 쓴다. 바깥 "
        "기준은 안쪽 결과의 컬럼 그대로, 조건은 안쪽 질의에",
    )
    compare: list[MeasureCompare] = Field(
        default=[],
        description="집계한 뒤 그룹을 거르는 조건. 두 수치가 다르거나 기준을 넘는 그룹만 "
        "(예: 저장된 수 != 실제로 센 수, 어떤 값 > 기준 숫자)",
    )
    top: Top | None = Field(
        default=None,
        description="질문이 상위·하위 n개를 물을 때만. 없으면 모든 그룹을 보여 준다 "
        "(순서: sort가 있으면 그 순, 없으면 시간 기준이면 시간 순, 아니면 첫 측정값이 큰 순)",
    )
    dimension_order: DimensionOrder | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Display groups by this dimension after any top selection by measure.",
    )
    sort: Sort | None = Field(
        default=None,
        description="질문이 행을 보일 순서를 정할 때만 (예: 'X 순으로 정렬', 'X가 높은 순으로', "
        "'날짜순, 같은 날은 이름순'): 첫 기준과 방향, 그다음 기준은 then에. top이 있으면 top의 "
        "n개를 고른 뒤 이 순서로 보인다. 상위·하위 n개를 고를 순위는 top.measure이고, 그 순위가 "
        "같은 행은 여기서 그 측정값 뒤에 적은 기준으로 고른다",
    )
    newest_period_first: bool = Field(
        default=False,
        exclude_if=lambda value: not value,
        description="For a report grouped by one calendar day, week, month or year: show "
        "the newest period first. This orders all groups, without choosing a top N or "
        "ranking by a measure. Leave sort empty.",
    )
    offset: int = Field(
        default=0,
        ge=0,
        le=ROWS_SHOWN,
        description="앞에서 건너뛸 행 수 (두 번째로 높은 = 1, 3위~5위 → 2). 보일 행 수는 top의 n",
    )
    # The tables read combined with the other members of their family, a family a person confirmed
    # is one population in parts (the definition table's family.combined): each reference to such a
    # table reads every member's rows together. Set by the code for a question naming no member
    # (alike_tables.family_choice), never by the model: its schema leaves it out.
    combined: SkipJsonSchema[list[str]] = []
    # The terms a person set as the asker's default filter (TermKnowledge.default_filter) whose
    # condition the code added for a question naming no value of their column (the definition
    # table's scope.default_filter, query/default_filter.py); said by a note. Never the model's: its
    # schema leaves it out. The conditions themselves are in the spec's own.
    defaulted: SkipJsonSchema[list[str]] = []
    # The rules of the documents by which rows written twice were counted once
    # (query/repeated_rows.py), and those in no figure left out (query/uncounted_rows.py): their
    # conditions are placed by the code in the spec's own; said by a note. Never the model's: its
    # schema leaves it out.
    counted_once: SkipJsonSchema[list[str]] = Field(default=[], exclude_if=_empty)

    @model_validator(mode="after")
    def _record_source_authored(self, info: ValidationInfo) -> Self:
        # Held to an answer only: a question back or a refusal reads no records, and the
        # record table it names says which records the question lists (the base the paths
        # after a refusal are held to: answer._cascade). Refused for it, the question back
        # was never asked (BIRD-Interact, 2026-12-06/07: six first turns asking which
        # values a word meant ended "records.source_required" over five full runs).
        if (
            (info.context or {}).get("model")
            and self.answerable
            and self.records_from is not None
            and (
                self.measures
                or self.over is not None
                or self.funnel is not None
                or not self.dimensions
            )
        ):
            raise PydanticCustomError(
                "record_source_forbidden", "records_from must be null outside a plain record list"
            )
        if (
            (info.context or {}).get("model")
            and self.answerable
            and self.dimensions
            and not self.measures
            and self.over is None
            and self.funnel is None
            and self.records_from is None
        ):
            raise PydanticCustomError(
                "record_source_required",
                "A newly authored record list must declare records_from.table",
            )
        return self

    @property
    def limit(self) -> int:
        """The rows kept: the top n asked, else every group up to ROWS_SHOWN."""
        return self.top.n if self.top else ROWS_SHOWN

    @property
    def order(self) -> Literal["desc", "asc"]:
        """The direction the rows are ranked in by the ranked measure (top.measure)."""
        return "asc" if self.top and self.top.lowest else "desc"

    @property
    def ordering_measures(self) -> list[int]:
        """The measures the rows are picked or put in order by: the top's, then the sort's."""
        picked = [self.top.measure] if self.top else []
        return picked + (self.sort.by_measures if self.sort else [])


def left_for_its_shape(spec: QuerySpec) -> bool:
    """Whether a spec leaves its question to a later path for its shape alone: a calculation its
    fields cannot say (its shape named, or its writer saying so) over data that holds every input.
    It has read the question all the same, each word of it by what it says it read it as."""
    unsaid = bool(spec.unsupported) or spec.refused_for == "shape"
    return not spec.answerable and spec.clarify is None and unsaid


class PlanSpec(QuerySpec):
    """A QuerySpec as the plan compiler reads it: its period may be relative, found on
    the calendar by the compiler. The model's schema and the API's read QuerySpec, whose
    periods are stated days, until QuerySpec.period admits RelativePeriod (then this
    goes)."""

    period: Period | RelativePeriod | None = None


def spec_hash(spec: QuerySpec) -> str:
    """A spec's identity across reports and releases: its canonical JSON (sorted keys,
    fields left at their defaults out, so a field a later release adds with a default
    does not change it), hashed. Two cases with one hash asked the compiler one thing."""
    canonical = json.dumps(
        spec.model_dump(mode="json", exclude_defaults=True),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


# Every model that names one written after it is finished here. Left to its first use, it is made
# then, and not safely by two threads at once: of the parts of a question read side by side in a
# process just started, one failed (2026-12-31).
for _model in [m for m in vars().values() if isinstance(m, type) and issubclass(m, BaseModel)]:
    if _model is not BaseModel:
        _model.model_rebuild()
