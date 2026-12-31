"""One calculation shown as two figures, under two names.

Asked for the average price of a trip in the high season and out of it, a writer grouped the
trips by the document's definition of that season, and was right. Sent back for something else,
it wrote two figures instead, the season's word beside each: in one as what it counts by, in the
other as what it leaves out (`used_terms`, `excluded_terms`), and in neither the definition
itself. No code reads such a word of a document's, so both columns held the average of every
trip (2026-12-31). Each number is a right one, and nothing in the rows tells that it is not the
one its heading names.

So the figures of a reading that ran are held against each other (`pairs`): two that differ in
what is said of them and in nothing they are made by. Its writer is told once (`sent_back`), and
a reading that has them all the same is not answered here. Of 12,682 readings kept of business
questions and of a public benchmark no other shows one figure twice: nobody asks for that.
"""

from collections.abc import Sequence
from itertools import combinations

from core.knowledge.model import KnowledgeSnapshot
from core.query.defined_concepts import uses
from core.query.spec import QuerySpec

# What a reading says of a figure and nothing makes a number by. The words of a concept a person
# defined are conditions, which the code adds: two figures that differ in those are two (`pairs`).
_SAID = {"label", "used_terms", "excluded_terms"}


def pairs(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: Sequence[Sequence[str | None]]
) -> list[tuple[str, str]]:
    """The labels of each two figures of `spec` made in one way, which come to the same in every
    one of its rows (its figures their last columns), in the order they are written in."""
    width = len(spec.measures)
    if width < 2 or not rows or any(len(row) < width for row in rows):
        return []
    defined = [(use.at, use.term.term, use.out) for use in uses(snapshot, spec)]
    made = [
        (
            m.model_dump(mode="json", exclude=_SAID),
            sorted((term, out) for at, term, out in defined if at == ("outer", i)),
        )
        for i, m in enumerate(spec.measures)
    ]
    return [
        (spec.measures[i].label, spec.measures[j].label)
        for i, j in combinations(range(width), 2)
        if made[i] == made[j] and all(row[i - width] == row[j - width] for row in rows)
    ]


_TWICE = (
    "실행은 됐지만, 이름이 다른 다음 수치들은 계산이 같아 모든 행에서 같은 값입니다: {pairs}\n"
    "둘을 가르는 조건이나 기간이 이 스펙에 없습니다. used_terms나 excluded_terms에 적은 말은 "
    "문서의 정의를 조건으로 걸지 않습니다. 정의가 있는 말이면 그 수치의 filters에 그 정의를 "
    'id로 쓰고({{"definition": id}}), 그것이 아닌 쪽은 none_of 안에 쓰거나, 그 정의로 나누는 묶음 '
    "하나로 바꾸세요. 한 수치를 두 이름으로 보인 것이면 하나만 남기세요."
)


def sent_back(twice: Sequence[tuple[str, str]]) -> str:
    """What the writer of a spec is told of its figures that are one; "" of none."""
    each = ", ".join(f"'{a}' = '{b}'" for a, b in twice)
    return _TWICE.format(pairs=each) if twice else ""
