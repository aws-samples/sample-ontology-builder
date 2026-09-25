"""QuerySpec: what a question asks for, in terms of the knowledge snapshot.

The model writes only this; the compiler decides tables, joins and SQL.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from knoria_core.analysis.interpret import Aggregation, FilterOp
from knoria_core.knowledge.model import TermRef


class Measure(BaseModel):
    """A published metric, or an ad-hoc aggregate over one mapped column."""

    metric: str | None = Field(
        default=None, description="지표 id. 등록된 지표가 맞으면 이것을 쓴다"
    )
    aggregation: Aggregation | None = Field(default=None, description="지표가 없을 때만")
    table: str | None = Field(default=None, description="지표가 없을 때만: database.table")
    column: str | None = Field(default=None, description="지표가 없을 때만. count(*)면 null")
    label: str = Field(description="결과 컬럼 이름(한국어)")
    divide_by: str | None = Field(
        default=None,
        description="비율일 때 분모 지표 id. 다른 테이블의 지표도 된다 "
        "(예: ARPPU = 매출 / 결제 유저 수, ROAS = 매출 / 광고비)",
    )


class Dimension(BaseModel):
    table: str
    column: str
    label: str
    time_grain: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="시간 컬럼을 일·주·월·연 단위로 묶을 때"
    )


class Condition(BaseModel):
    table: str
    column: str
    op: FilterOp
    value: str | list[str] = Field(description="코드 컬럼이면 이름이 아니라 코드 값")


class Period(BaseModel):
    start: date
    end: date = Field(description="포함")


class Option(BaseModel):
    label: str = Field(
        description="짧은 선택지 이름: 사람이 읽는 이름과 데이터의 값(예: '모바일 (MOBILE)')"
    )
    description: str = Field(default="", description="이 선택이 무엇을 뜻하는지 한 줄")
    meaning: str = Field(default="", description="이 선택일 때 용어의 뜻, 한국어 한 문장")
    refers: list[TermRef] = Field(default=[], description="카탈로그의 테이블·컬럼·값만")


class Clarification(BaseModel):
    kind: Literal["term", "choice"] = Field(
        default="term",
        description=(
            "term: 카탈로그·용어로 뜻을 알 수 없는 말(이 프로젝트만의 이름·묶음·정의). "
            "choice: 뜻은 알지만 질문이 값을 정하지 않은 것(어느 대상·어느 기간·어느 항목)"
        ),
    )
    term: str = Field(description="질문 속의 그 말 그대로")
    question: str = Field(description="사용자에게 되물을 한국어 질문")
    options: list[Option] = Field(
        default=[], description="카탈로그에 근거한 후보 2~4개. 근거가 없으면 비운다"
    )


class AssumedTerm(BaseModel):
    term: str = Field(description="질문 속의 말 그대로")
    meaning: str = Field(
        description="그 말을 무엇으로 읽었는지, 한국어 한 문장"
        "(예: 매출을 광고비로 나눈 비율로 읽었다)"
    )
    refers: list[TermRef] = Field(default=[], description="카탈로그의 테이블·컬럼·값만")


class ColumnRef(BaseModel):
    table: str = Field(description="database.table")
    column: str


class Window(BaseModel):
    """A period relative to each row: its own date within days of another date of its own
    (a purchase within 90 days of its player's signup)."""

    column: ColumnRef = Field(description="세는 행의 시간 컬럼 (예: 결제일)")
    anchor: ColumnRef = Field(description="기준이 되는 시간 컬럼, 조인으로 닿는 것 (예: 가입일)")
    start_days: int = Field(default=0, description="기준일로부터 시작 (포함)")
    end_days: int = Field(description="기준일로부터 끝 (포함하지 않음). 90일 이내면 90")


class MeasureCompare(BaseModel):
    """Keep only the groups where a measure compares so with another measure or a number."""

    measure: int = Field(description="measures의 순서(0부터)")
    op: Literal["=", "!=", ">", ">=", "<", "<="]
    other: int | None = Field(default=None, description="비교할 다른 measure의 순서(0부터)")
    value: float | None = Field(default=None, description="숫자와 비교할 때 그 숫자")


class QuerySpec(BaseModel):
    answerable: bool = Field(description="지식으로 답할 수 있으면 true")
    reason: str = Field(default="", description="답할 수 없거나 가정한 것이 있으면 한국어로")
    measures: list[Measure] = []
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    period: Period | None = Field(
        default=None, description="기간. 질문에 기간이 없으면 null(최신 데이터 기준)"
    )
    used_terms: list[str] = Field(
        default=[], description="해석에 쓴 terms의 term들(카탈로그의 terms 중)"
    )
    assumed_terms: list[AssumedTerm] = Field(
        default=[],
        description="terms에 없는 말을 스스로 판단해 카탈로그에 이었을 때 그 판단들"
        "(사용자가 확인하면 지식이 된다)",
    )
    clarify: Clarification | None = Field(
        default=None, description="모르는 말이 있어 되물어야 할 때. 이때 answerable=false"
    )
    windows: list[Window] = Field(
        default=[],
        description="행마다 다른 상대 기간: 행의 날짜가 기준 날짜로부터 며칠 사이인 것만 "
        "(예: 가입 후 90일 이내 결제, 첫 구매 후 30일 이내 재구매). 코호트는 기준 날짜를 "
        "time_grain으로 묶은 차원",
    )
    compare: list[MeasureCompare] = Field(
        default=[],
        description="집계한 뒤 그룹을 거르는 조건. 두 수치가 다르거나 기준을 넘는 그룹만 "
        "(예: 저장된 인원 수 != 실제 센 인원 수, 광고비 > 1000)",
    )
    order: Literal["desc", "asc", "none"] = "desc"
    limit: int = Field(default=100, ge=1, le=1000)
