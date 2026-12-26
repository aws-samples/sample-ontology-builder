"""A figure with no value in any row of a result whose other columns have some: the days between
the first and the last sale of shops with one sale each, a change from the row before in groups
of one row, an average over rows a condition or a JSON field's path left none of. It ran, and
says nothing of what was asked: its writer is told once and writes it again or keeps it
(`sent_back`), and an answer that still shows it says so (`said`).

Of a spec, its measures (`of_spec`). Of written SQL, a number its outermost select computes
(`of_sql`): a column stored empty in each row shown is the data's own, and a NULL written out is
its writer's word that there is no number. A result of no row, or of no value at all, is told of
elsewhere (spec_result, answer._has_result_values).
"""

from collections.abc import Sequence

from sqlglot import exp

from core.analysis.athena import QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import is_number
from core.query.entity_grain import _bind, _root, _traced
from core.query.notes import Note, note
from core.query.spec import QuerySpec

# What a stored value is shown through and stays the one it was: brackets, a cast, its rounding.
_THROUGH = (exp.Paren, exp.Cast, exp.TryCast, exp.Round)


def of_spec(rows: Sequence[Sequence[str | None]], spec: QuerySpec) -> list[str]:
    """The labels of a spec's measures, the last columns of its rows, that have no value in any
    of them while another measure has one. None of one unknown wherever a row it counts has no
    value (Measure.when_missing), as its document says, nor of a figure made of that one."""
    width = len(spec.measures)
    if any(len(row) < width for row in rows):
        return []
    blank = [i for i in range(width) if all(row[i - width] is None for row in rows)]
    if len(blank) == width:
        return []

    def unknown(i: int) -> bool:
        m = spec.measures[i]
        made_of = m.derive.reads() if m.derive is not None else ()
        return m.when_missing is not None or any(unknown(j) for j in made_of)

    return [spec.measures[i].label for i in blank if not unknown(i)]


def of_sql(snapshot: KnowledgeSnapshot, sql: str, ran: QueryResult) -> list[str]:
    """The names of the numbers `sql` computes that have no value in any row it returned, another
    column having one. None where its columns cannot be told from its text."""
    empty = [all(row[j] is None for row in ran.rows) for j in range(len(ran.columns))]
    numbers = [is_number(t) for t in ran.types]
    if all(empty) or len(numbers) != len(empty):  # of no row, each is
        return []
    blank = [j for j, none in enumerate(empty) if none and numbers[j]]
    bound = _bind(snapshot, sql) if blank else None
    root = _root(bound) if bound is not None else None
    if bound is None or root is None or len(root.expressions) != len(empty):
        return []

    def computed(j: int) -> bool:
        value = root.expressions[j].unalias()
        while isinstance(value, _THROUGH):
            value = value.this
        if isinstance(value, exp.Column):
            return _traced(bound, bound.levels[-1], value) is None
        return not isinstance(value, exp.Null)

    return [ran.columns[j] for j in blank if computed(j)]


# What is said of them: to the writer once, and to the reader.

# What the writer of a query that ran is told of it opens so.
BLANK_SAID = "실행은 됐지만, 다음 수치는 모든 행에서 비어 있습니다:"
_BLANK = (
    f"{BLANK_SAID} {{names}}\n"
    "그 수치가 읽는 컬럼과 JSON 필드, 조인, 조건, 기간이 맞는지, 한 묶음에 행이 하나뿐이라 "
    "앞뒤를 견줄 것이 없거나 나누는 값이 0인 것은 아닌지 확인하고, 질문이 묻는 계산으로 다시 "
    "답하세요. 데이터에 정말 없는 값이면 {same} 그대로 다시 답하세요."
)


def sent_back(names: Sequence[str], *, sql: bool = False) -> str:
    """What the writer of the query is told of its figures with no value in any row; "" of none."""
    if not names:
        return ""
    return _BLANK.format(names=", ".join(names), same="같은 SQL을" if sql else "같은 스펙을")


def said(names: Sequence[str]) -> list[Note]:
    """What an answer says of its figures with no value in any row."""
    return [note("answer.blank_figure_kept", measures=", ".join(names))] if names else []
