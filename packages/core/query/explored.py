"""What an exploring SQL writer (explore.py) looked at, learned and rests its SQL on: the
record kept with the answer. An observation of the data, a guess at a meaning and a way of
computing are told apart by `kind`: none is an approved definition."""

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

Kind = Literal["observed", "meaning", "method"]


class Learned(BaseModel):
    """A fact a look gave, as the writer read it: a candidate, never an approved one."""

    look: int = Field(description="그 사실을 보여 준 탐색의 번호")
    fact: str = Field(description="알게 된 사실 한 문장, 질문한 언어로")
    kind: Kind = Field(
        description=(
            "observed: 지금 데이터에서 관측한 것(건수, 분포, 중복, 빈 값, 표기). meaning: 컬럼이나 "
            "값의 뜻으로 보이는 것(추측이며 정의가 아님). method: 그래서 택한 계산 방법"
        )
    )
    about: list[str] = Field(
        default=[],
        description=(
            "그 사실이 말하는 테이블(database.table)이나 컬럼(database.table.column), "
            "카탈로그에 적힌 그대로"
        ),
    )


class Premise(BaseModel):
    """What the final SQL is right only while the data keeps, and how to check it."""

    said: str = Field(
        description="최종 SQL이 맞으려면 데이터가 지켜야 하는 것 한 문장, 질문한 언어로"
    )
    check: str = Field(
        description=(
            "그것이 지켜지면 true, 아니면 false인 boolean 한 칸만 돌려주는 SELECT 한 문장. "
            "최종 SQL이 읽는 같은 행에서 다시 계산한다"
        )
    )


class ExploredFields(BaseModel):
    """What record_sql records beside the SQL when its writer may look at the data."""

    learned: list[Learned] = Field(
        default=[],
        description="탐색으로 알게 되어 최종 SQL에 쓴 사실마다 하나씩. 탐색이 없으면 비움",
    )
    rests_on: list[Premise] = Field(
        default=[],
        description=(
            "최종 SQL이 데이터에서 본 상한·분포·유일함이 그대로일 때만 맞으면 그 전제마다 하나씩. "
            "데이터가 어떻게 바뀌어도 맞는 SQL이면 비움"
        ),
    )


class Looked(BaseModel):
    """One look as it was asked and what came of it. Its rows are the writer's to read, not
    kept: how many it was shown is."""

    number: int
    why: str
    sql: str
    # read: it ran. failed: the engine gave no answer. refused: it was not run.
    status: Literal["read", "failed", "refused"]
    reason: str = Field(default="", exclude_if=lambda v: not v)
    tables: list[str] = []
    rows: int = 0
    # Whether it held more rows than the writer was shown.
    more: bool = Field(default=False, exclude_if=lambda v: not v)
    scanned_bytes: int = 0
    ms: int = 0


class Held(BaseModel):
    """A premise of the final SQL and whether the data held it when it was answered."""

    said: str
    check: str
    holds: bool | None = None
    reason: str = Field(default="", exclude_if=lambda v: not v)


class Explored(BaseModel):
    """What was looked at for an answer, what was learned and what its SQL rests on, on
    the version of the knowledge it was asked with."""

    knowledge_version: int
    looks: list[Looked] = []
    # The tables opened in full from the knowledge, by id.
    inspected: list[str] = Field(default=[], exclude_if=lambda v: not v)
    learned: list[Learned] = Field(default=[], exclude_if=lambda v: not v)
    rests_on: list[Held] = Field(default=[], exclude_if=lambda v: not v)


def rested_on(explored: Explored | None) -> tuple[Premise, ...]:
    """What an answer's SQL is right only while the data keeps, for whoever reads that SQL
    again (a follow-up's edit, an example, a reference): to be checked then, not then
    taken to hold still."""
    held = explored.rests_on if explored is not None else []
    return tuple(Premise(said=h.said, check=h.check) for h in held)


def unmet(held: Sequence[Held]) -> str:
    """What the writer is told of the premises that do not hold, or could not be checked;
    "" when all hold."""
    said = [
        f"- {h.said}: "
        + (
            "이 전제는 지금 데이터에서 참이 아닙니다."
            if h.holds is False
            else f"확인하지 못했습니다({h.reason})."
        )
        for h in held
        if h.holds is not True
    ]
    if not said:
        return ""
    return (
        "최종 SQL이 기대는 전제가 확인되지 않았습니다. 데이터가 어떻든 맞는 SQL로 쓰거나, 전제와 "
        "확인 SQL을 고치세요:\n" + "\n".join(said)
    )
