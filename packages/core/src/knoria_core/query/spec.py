"""QuerySpec: what a question asks for, in terms of the knowledge snapshot.

The model writes only this; the compiler decides tables, joins and SQL.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from knoria_core.analysis.interpret import Aggregation, FilterOp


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
        default=None, description="비율일 때 분모 지표 id (예: ARPPU = 매출 / 결제 유저 수)"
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


class QuerySpec(BaseModel):
    answerable: bool = Field(description="지식으로 답할 수 있으면 true")
    reason: str = Field(default="", description="답할 수 없거나 가정한 것이 있으면 한국어로")
    measures: list[Measure] = []
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    period: Period | None = Field(
        default=None, description="기간. 질문에 기간이 없으면 null(최신 데이터 기준)"
    )
    order: Literal["desc", "asc", "none"] = "desc"
    limit: int = Field(default=100, ge=1, le=1000)
