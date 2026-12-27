"""A definition its document counts rows by from a day on, saying nothing of those before ("it
holds for every stay that ended from 1 May 2031": core.query.held.Since): asked about where a
question reads earlier rows, once, and counted as the person says from then on
(core.query.in_force), in the project's languages. A made-up kennel; no model is asked."""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any, NamedTuple

import pytest
from test_query_semantics import TODAY, column, join, on_duck, run, snapshot, table

from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import FamilyPartition, JsonField, KnowledgeSnapshot, TermKnowledge
from core.query import in_force
from core.query.asked_words import READER
from core.query.class_rows import each_class, number_places
from core.query.document_held import document_id
from core.query.firewall import DataScope, visible
from core.query.held import HeldDefinition, Since, class_id, held_id, held_in
from core.query.in_force import (
    asked_before,
    only_from,
    rows_before,
    to_hold,
    with_told,
    word_of,
)
from core.query.plan.held import placed
from core.query.row_policy import require_row_policies
from core.query.spec import Clarification, QuerySpec
from core.query.terms import term_from_option
from core.query.told_parts import stated

STAY, WALK = "kennel.stays", "kennel.walks"
STAYS = table(
    STAY,
    [
        column("stay_id", "string", "identifier"),
        column("came_on", "date", "time"),
        column("left_on", "date", "time", label="Last day"),
        column("size", "string", "code", values=["S", "L"]),
        column("fee", "double", "measure"),
        column("tip", "double", "measure"),
    ],
)
WALKS = table(
    WALK,
    [
        column("walk_id", "string", "identifier"),
        column("stay_id", "string", "identifier"),
        column("minutes", "double", "measure"),
        column("began_at", "timestamp", "time"),
    ],
)
KENNEL = snapshot([STAYS, WALKS], [join(WALK, STAY, ("stay_id", "stay_id"))])
ROWS = {
    STAY: [
        ("s1", "2031-04-01", "2031-04-20", "S", 30.0, 3.0),
        ("s2", "2031-04-28", "2031-05-01", "L", 50.0, 1.0),
        ("s3", "2031-05-10", "2031-05-12", "S", 20.0, 2.0),
        ("s4", "2031-06-01", None, "L", 90.0, 4.0),
    ],
    WALK: [
        ("w1", "s1", 40.0, "2031-04-02 09:00:00"),
        ("w2", "s1", 5.0, "2031-04-03 09:00:00"),
        ("w3", "s2", 20.0, "2031-04-29 09:00:00"),
        ("w4", "s3", 15.0, "2031-05-11 09:00:00"),
        ("w5", "s4", 60.0, "2031-06-02 09:00:00"),
    ],
}
DAY = "2031-05-01"


class Said(NamedTuple):
    word: str
    # How it is made, and from which day on.
    how: str
    since: str


SAID = {
    "en": Said(
        "Walk load",
        "The walk load is the total time of the walks of 10 minutes or more.",
        "It holds for every stay that ended from 1 May 2031.",
    ),
    "ko": Said(
        "산책량",
        "산책량은 10분 이상인 산책의 시간을 모두 더한 것이다.",
        "2031년 5월 1일부터 끝난 숙박에 적용한다.",
    ),
    "ja": Said(
        "散歩量",
        "散歩量は、10分以上の散歩の時間を合計したものである。",
        "2031年5月1日以降に終わった宿泊に適用する。",
    ),
}
EN = SAID["en"]


def of(column_: str, op: str, value: Any = "", table_: str = STAY) -> dict:
    return {"table": table_, "column": column_, "op": op, "value": value}


SINCE = {"rows": of("left_on", ">=", DAY), "says": EN.since}


def stays(kind: str, term: str = "Tip", **parts: Any) -> HeldDefinition:
    """A definition of the stays counted from the day on, as a document's is held."""
    return HeldDefinition.model_validate(
        {
            "id": document_id("guide", term), "term": term, "kind": kind, "table": STAY,
            "since": SINCE, "words": term, "whole": True, **parts,
        }
    )  # fmt: skip


def whole(said: Said = EN) -> HeldDefinition:
    """The walk load as its document's words are read (test_from_day)."""
    long_ones = {"filters": [of("minutes", ">=", "10", WALK)], "column": "minutes"}
    load = {"aggregation": "sum", "table": WALK, "label": said.word, **long_ones}
    since = {**SINCE, "says": said.since}
    return stays("measures", said.word, table=WALK, measures=[load], since=since, words=said.how)


LARGE = {"any_of": [of("size", "=", "L"), of("fee", ">", "40")]}
RATIO = [
    {"aggregation": "sum", "table": STAY, "column": "tip", "label": "tips"},
    {"aggregation": "sum", "table": STAY, "column": "fee", "label": "fees"},
    {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "share"},
]
SIZES = [
    {"label": "small", "when": of("fee", "<", "25")},
    {"label": "mid", "when": of("fee", "<", "60")},
]
SMALL = stays("condition", condition=of("size", "=", "S"))
COUNT = {"aggregation": "count", "table": STAY, "label": "n"}
WALKED = {"aggregation": "count", "table": WALK, "label": "n"}


def asking(d: HeldDefinition, **extra: Any) -> QuerySpec:
    """A question of the definition alone, as its writer refers to it."""
    it = {"definition": d.id}
    count = {"aggregation": "count", "table": STAY, "label": "n"}
    if d.measures:
        said: dict[str, Any] = {"measures": [{**it, "label": "n"}]}
    elif d.labels is not None:
        said = {"measures": [count], "dimensions": [{"table": STAY, "label": "size", **it}]}
    elif d.figure is not None:
        said = {"measures": [{"aggregation": "sum", "table": STAY, "expression": it, "label": "n"}]}
    else:
        said = {"measures": [count], "filters": [it]}
    return QuerySpec.model_validate({"answerable": True, **said, **extra})


def by(d: HeldDefinition, **extra: Any) -> list[tuple]:
    """What it comes to over the kennel's rows."""
    numbers = number_places(KENNEL)
    every = {x.id: x for x in [d, *each_class(d, numbers)]}
    return sorted(run(KENNEL, placed(asking(d, **extra), every).spec, ROWS), key=str)


# ---- the rows from the day on alone ------------------------------------------------------


@pytest.mark.parametrize(
    ("d", "every", "since"),
    [
        (stays("measures", measures=RATIO), [(0.052632, 10, 190)], [(0.042857, 3, 70)]),
        (stays("condition", condition=of("size", "=", "L")), [(2,)], [(1,)]),
        (stays("condition", condition=LARGE), [(2,)], [(1,)]),
        (stays("condition", condition={"all_of": [LARGE, of("tip", "<", "4")]}), [(1,)], [(1,)]),
        (stays("figure", figure={"column": {"table": STAY, "column": "tip"}}), [(10,)], [(3,)]),
        (
            stays("classes", labels={"branches": SIZES, "otherwise": "big"}),
            [("big", 1), ("mid", 2), ("small", 1)],
            [("mid", 1), ("small", 1), (None, 2)],
        ),
        (
            stays("classes", labels={"branches": SIZES}),
            [("mid", 2), ("small", 1), (None, 1)],
            [("mid", 1), ("small", 1), (None, 2)],
        ),
    ],
    ids=["a ratio", "a code", "one of two", "all of them", "a figure", "all others", "classes"],
)
def test_only_the_rows_from_the_day_on_are_counted_one_of_no_date_left_out(d, every, since):
    def told(found: list[tuple]) -> list[tuple]:
        shown = [tuple(None if v == "(값 없음)" else v for v in row) for row in found]
        return sorted((tuple(map(_near, row)) for row in shown), key=str)

    assert told(by(d)) == told(every)
    alone = only_from(d)
    assert alone.since is None and alone.digest() != d.digest() and alone.id == d.id
    assert told(by(alone)) == told(since)
    # The number it is computed as says no rows of its own.
    assert [m for m in alone.measures if m.derive] == [m for m in d.measures if m.derive]


def _near(value: Any) -> Any:
    return round(float(value), 9) if isinstance(value, int | float) else value


def test_a_day_stands_beside_no_calculation_of_what_the_rows_of_each_thing_come_to():
    """Whose day it is, the thing's or each of its rows', its document does not say."""
    key = {"table": WALK, "column": "stay_id", "label": "stay"}
    each = {"measures": [WALKED], "dimensions": [key]}
    of_each = {"aggregation": "avg", "table": "over", "column": "m0", "label": "n"}
    walked = {"table": WALK, "filters": [of("minutes", ">", "30", WALK)]}
    for parts in (
        {"kind": "measures", "over": each, "measures": [of_each]},
        {"kind": "condition", "rows_in": [walked]},
    ):
        assert stays(**parts, since=None).since is None
        with pytest.raises(ValueError, match="kind it holds"):
            stays(**parts)


# ---- asked -------------------------------------------------------------------------------


def given(*definitions: HeldDefinition, view: KnowledgeSnapshot = KENNEL) -> KnowledgeSnapshot:
    """The knowledge a question is answered on, a document's definitions held in it."""
    terms = [
        TermKnowledge(
            term=d.term, meaning=d.words, source="document:guide", added_by="u",
            added_at=datetime(2031, 7, 1, tzinfo=UTC), held=d.model_dump(mode="json"),
        )
        for d in definitions
    ]  # fmt: skip
    return view.model_copy(update={"terms": terms})


class Ran:
    """The kennel's rows, asked by SQL: each query kept with the most it may read. One that is
    not known to leave out what the project leaves out of every answer is not run."""

    def __init__(self, view: KnowledgeSnapshot = KENNEL, fails: bool = False):
        self.over, self.fails, self.view = on_duck(KENNEL, ROWS), fails, view
        self.sent: list[tuple] = []
        self.checked: list[str] = []

    def __call__(self, table_: str, sql: str, *checked: str, **limit: int):
        require_row_policies(self.view, sql)
        self.sent.append((table_, sql, limit))
        self.checked += checked
        if self.fails:
            raise TimeoutError
        return self.over(table_, sql)


def before(
    d: HeldDefinition | Sequence[HeldDefinition],
    ran: Ran | None = None,
    spec=None,
    today: date = TODAY,
    **extra: Any,
) -> Clarification | None:
    each = [d] if isinstance(d, HeldDefinition) else list(d)
    numbers = number_places(KENNEL)
    every = {x.id: x for one in each for x in [one, *each_class(one, numbers)]}
    asked_ = placed(spec or asking(each[0], **extra), every).spec
    ran = ran or Ran()
    back, told_of = rows_before(given(*each, view=ran.view), asked_, "", ran, 100, today)
    assert told_of == []  # what is asked is not said beside
    return back


ASKED = {
    "en": "The document applies its definition of 'Walk load' to rows whose 'Last day' is "
    '2031-05-01 or later ("It holds for every stay that ended from 1 May 2031."). 1 of the 4 '
    "rows this question reads are earlier, and it does not say how to count them. How should "
    "they be counted?",
    "ko": "문서에는 '산책량'의 정의가 'Last day'이(가) 2031-05-01 이후인 행에 적용된다고 적혀 "
    '있습니다("2031년 5월 1일부터 끝난 숙박에 적용한다."). 이 질문이 읽는 4행 중 1행은 그보다 '
    "앞이고, 그 행을 어떻게 세는지는 적혀 있지 않습니다. 어떻게 할까요?",
    "ja": "文書では「散歩量」の定義は「Last day」が2031-05-01以降の行に適用するとされています"
    "(「2031年5月1日以降に終わった宿泊に適用する。」)。この質問が読む4行のうち1行はそれより前で、"
    "その数え方は書かれていません。どのように数えますか?",
}


@pytest.mark.parametrize("language", sorted(SAID))
def test_a_question_that_reads_rows_from_before_the_day_is_asked_of_them(language):
    token = READER.set(language)
    try:
        found = before(whole(SAID[language]), ran := Ran())
    finally:
        READER.reset(token)
    assert found is not None and found.question == ASKED[language]
    assert (found.kind, found.term) == ("value", "Last day < 2031-05-01")
    assert found.documents == ["guide"] and len(found.options) == 2
    assert len({(o.label, o.description, o.meaning) for o in found.options}) == 2
    assert all(
        o.label and o.description and o.meaning and "{" not in o.meaning for o in found.options
    )
    # Counted once, of the figure's own rows, by no more than the answer read.
    [(of_table, _, limit)] = ran.sent
    assert (of_table, limit) == (WALK, {"max_scanned_bytes": 100})


def on(column_: str, start: str, end: str) -> dict:
    return {"column": {"table": STAY, "column": column_}, "start": start, "end": end}


@pytest.mark.parametrize(
    "extra",
    [
        {"period": on("left_on", "2031-05-01", "2031-05-31")},
        {"filters": [of("left_on", ">=", "2031-05-01")]},
        {"filters": [of("left_on", ">", "2031-05-02")]},
        {"filters": [of("left_on", "=", "2031-05-12")]},
        {"filters": [of("left_on", "in", ["2031-05-12", "2031-05-13"])]},
        {"filters": [of("left_on", "between", ["2031-05-01", "2031-06-30"])]},
    ],
)
def test_a_question_of_that_day_or_later_is_answered_and_nothing_is_counted(extra):
    assert before(whole(), ran := Ran(), **extra) is None
    assert ran.sent == []


@pytest.mark.parametrize(
    ("extra", "rows"),
    [
        ({"period": on("left_on", "2031-04-01", "2031-05-31")}, 1),
        # Another date of the stay.
        ({"period": on("came_on", "2031-05-01", "2031-06-30")}, 0),
        ({"filters": [of("came_on", ">=", "2031-05-01")]}, 0),
        ({"filters": [of("left_on", "<", "2031-05-15")]}, 1),
        ({"filters": [of("left_on", ">=", "2031-04-30")]}, 0),
        ({"filters": [of("left_on", "in", ["2031-04-20", "2031-05-12"])]}, 1),
        ({"filters": [{"any_of": [of("left_on", ">=", "2031-05-01"), of("size", "=", "S")]}]}, 1),
        ({"filters": [of("size", "=", "L")]}, 0),
        ({"dimensions": [{"table": STAY, "column": "size", "label": "size"}]}, 1),
        (
            {
                "dimensions": [{"table": STAY, "column": "size", "label": "size"}],
                "top": {"measure": 0, "n": 1},
            },
            1,
        ),
    ],
)
def test_any_other_is_asked_only_where_it_reads_a_row_from_before(extra, rows):
    found = before(whole(), ran := Ran(), **extra)
    assert len(ran.sent) == 1
    assert (found is not None) == bool(rows)


NO_LONG_WALK = {"table": WALK, "filters": [of("minutes", ">", "30", WALK)], "present": False}
# From five days after the stay began on.
LATER = {
    "column": {"table": WALK, "column": "began_at"},
    "anchor": {"table": STAY, "column": "came_on"},
    "start_days": 5,
    "end_days": 90,
}
OPEN_FOR = {
    "compared": {
        "expression": {
            "elapsed": {
                "start": {"column": {"table": STAY, "column": "came_on"}},
                "end": {"today": True},
                "unit": "day",
            }
        },
        "op": "<",
        "value": 60,
    }
}


def test_the_rows_counted_are_those_every_part_of_the_question_and_the_figure_keeps():
    """No stay without a long walk, and no walk of five days in, is from before the day."""
    every = stays("measures", measures=[COUNT])
    own = stays("measures", measures=[{**COUNT, "rows_in": [NO_LONG_WALK]}])
    assert before(every) is not None
    assert before(every, rows_in=[NO_LONG_WALK]) is None and before(own) is None
    assert before(stays("measures", measures=[WALKED])) is not None
    assert before(stays("measures", measures=[{**WALKED, "window": LATER}])) is None
    # What is so many days ago is told from the day the question is asked.
    assert before(every, filters=[OPEN_FOR], today=date(2031, 5, 15)) is not None
    assert before(every, filters=[OPEN_FOR], today=date(2031, 6, 15)) is None


def test_the_rows_of_a_family_read_together_are_counted_together():
    north = "kennel.stays_north"
    held_ = {STAY: 4, north: 1}
    one = FamilyPartition(members=[STAY, north], key="stay_id", held=held_, shared=0, run="r1")
    like = STAYS.model_copy(update={"id": north, "name": "stays_north"})
    view = snapshot([STAYS, like], partitioned_families=[one])
    ran = Ran(view)
    ran.over = on_duck(
        view, {STAY: ROWS[STAY], north: [("n1", "2031-04-02", "2031-04-05", "L", 1.0, 1.0)]}
    )
    large = stays("condition", condition=of("size", "=", "L"))
    assert before(large, ran) is None
    found = before(large, ran, combined=[STAY])
    assert found is not None and "3행 중 1행" in found.question


def test_the_rows_a_project_leaves_out_of_every_answer_are_not_counted():
    """Whoever asks, one kept from the column that marks them too: the query says so to who
    checks it, by what they may see."""
    marked = STAYS.columns[3].model_copy(update={"excludes_rows_when": "L"})
    table_ = STAYS.model_copy(update={"columns": [*STAYS.columns[:3], marked, *STAYS.columns[4:]]})
    everyone = KENNEL.model_copy(update={"tables": [table_, WALKS]})
    one = visible(everyone, DataScope(denied_columns=frozenset({f"{STAY}.size"})))
    d = stays("measures", measures=RATIO)
    for view in (everyone, one):
        found = before(d, ran := Ran(view))
        assert found is not None and "1행" in found.question and "2행" in found.question
        assert [("size" in sql) for sql in ran.checked] == [False] * (view is one)


def test_a_row_of_no_date_is_of_no_day_before():
    """The stay that has not ended is no earlier one."""
    d = stays("measures", measures=RATIO)
    assert before(d, filters=[of("fee", ">", "80")]) is None
    assert before(d, filters=[of("fee", "=", "30")]) is not None


@pytest.mark.parametrize(
    "d",
    [
        stays("measures", measures=RATIO),
        stays("condition", condition=of("size", "=", "S")),
        stays("figure", figure={"column": {"table": STAY, "column": "tip"}}),
        stays("classes", labels={"branches": SIZES, "otherwise": "big"}),
    ],
    ids=lambda d: d.kind,
)
def test_every_kind_of_definition_is_asked_of(d):
    found = before(d)
    assert found is not None and "'Tip'" in found.question and "1 of the" not in found.question
    assert before(d, filters=[of("size", "=", "L")]) is None
    assert before(d.model_copy(update={"since": None})) is None


def test_one_class_of_a_definition_is_asked_of_by_the_definition_that_names_it():
    d = stays("classes", term="Size", labels={"branches": SIZES, "otherwise": "big"})

    def of_class(name: str):
        kept = [{"definition": class_id(d.id, name)}]
        spec = {"answerable": True, "measures": [COUNT], "filters": kept}
        return before(d, spec=QuerySpec.model_validate(spec))

    assert "'Size'" in of_class("mid").question  # the stay of 30, from April
    assert of_class("small") is None and of_class("big") is None


def test_a_list_of_the_rows_a_definition_keeps_is_asked_of_as_a_count_of_them_is():
    listed = {
        "answerable": True,
        "dimensions": [{"table": STAY, "column": "stay_id", "label": "stay"}],
        "records_from": {"table": STAY},
        "filters": [{"definition": SMALL.id}],
    }
    found = before(SMALL, spec=QuerySpec.model_validate(listed))
    assert found is not None and "1행" in found.question and "2행" in found.question


@pytest.mark.parametrize(
    ("d", "spec"),
    [
        (SMALL, {"filters": [{"definition": SMALL.id}]}),
        (
            stays("classes", labels={"branches": SIZES}),
            {"dimensions": [{"table": STAY, "label": "size", "definition": SMALL.id}]},
        ),
    ],
    ids=["rows kept", "rows divided"],
)
def test_where_it_keeps_or_divides_the_rows_each_figure_is_read_on_its_own(d, spec):
    def of_walks(*its_own: dict) -> Clarification | None:
        walks = {"answerable": True, "measures": [{**WALKED, "filters": [*its_own]}], **spec}
        return before(d, spec=QuerySpec.model_validate(walks))

    assert of_walks() is not None
    # The one of more than 50 minutes is of the stay that has not ended.
    assert of_walks(of("minutes", ">", "50", WALK)) is None


def test_of_figures_beside_it_only_those_made_of_it_are_counted():
    own = [of("left_on", ">=", DAY)]
    small = {**COUNT, "label": "small since", "filters": [{"definition": SMALL.id}, *own]}
    spec = {"answerable": True, "measures": [{**COUNT, "label": "all"}, small]}
    assert before(SMALL, spec=QuerySpec.model_validate(spec)) is None
    small["filters"].pop()
    assert before(SMALL, spec=QuerySpec.model_validate(spec)) is not None


def test_one_inside_a_query_of_each_thing_is_counted_on_the_rows_of_that_query():
    d = stays("figure", figure={"column": {"table": STAY, "column": "tip"}})
    tips = {"aggregation": "sum", "table": STAY, "expression": {"definition": d.id}, "label": "t"}
    inner = {
        "measures": [tips],
        "dimensions": [{"table": STAY, "column": "size", "label": "size"}],
        "filters": [],
    }
    spec = {
        "answerable": True,
        "over": inner,
        "measures": [{"aggregation": "avg", "table": "over", "column": "m0", "label": "n"}],
    }
    assert before(d, spec=QuerySpec.model_validate(spec)) is not None
    # Of its own days, or the question's where it says none.
    for start, asks in (("2031-04-01", True), ("2031-05-01", False)):
        days = {"period": on("left_on", start, "2031-05-31")}
        for dated in ({**spec, **days}, {**spec, "over": {**inner, **days}}):
            assert (before(d, spec=QuerySpec.model_validate(dated)) is not None) is asks
    inner["filters"] = [of("size", "=", "L")]
    assert before(d, spec=QuerySpec.model_validate(spec)) is None


def test_a_figure_of_it_the_question_asks_for_too_is_counted_as_its_own_is():
    """What it divides by is a figure of the question's as well, and says no longer whose."""
    large = {**COUNT, "label": "large", "filters": [of("size", "=", "L")]}
    share = [large, COUNT, {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "share"}]
    d = stays("measures", measures=share)
    found = before(d)
    assert found is not None and "4행 중 1행" in found.question
    said = {"answerable": True, "measures": [COUNT, {"definition": d.id, "label": "share"}]}
    assert before(d, spec=QuerySpec.model_validate(said)) == found
    # Of the large ones alone there is none from before, nor of a number of nothing else.
    assert before(d, filters=large["filters"]) is None
    fees = {**large, "aggregation": "sum", "column": "fee", "label": "fees"}
    assert before(stays("measures", measures=[large, fees, share[2]])) is None


def test_the_same_figure_of_an_earlier_period_reads_rows_from_before_the_day():
    figure = {"definition": whole().id, "label": "n"}
    moved = {**figure, "label": "before", "period_shift": "previous"}
    month = {"period": on("left_on", "2031-05-01", "2031-05-31")}
    spec = {"answerable": True, "measures": [figure, moved], **month}
    found = before(whole(), spec=QuerySpec.model_validate(spec))
    assert found is not None


def test_of_several_figures_the_one_that_reads_the_most_from_before_is_told_of():
    """Of the first three of them, and of every definition counted from that day at once."""
    load, walks = whole(), stays("measures", term="Walks", measures=[WALKED])
    said = [{"definition": x.id, "label": x.term} for x in (load, walks)]
    spec = {"answerable": True, "measures": said}
    found = before([load, walks], ran := Ran(), spec=QuerySpec.model_validate(spec))
    assert len(ran.sent) == 1 and found is not None
    assert "'Walks'" in found.question and "5행 중 2행" in found.question
    longer = [
        {**WALKED, "label": n, "filters": [of("minutes", ">", n, WALK)]} for n in ("9", "8", "7")
    ]
    kept = [{"definition": SMALL.id}]
    spec = {"answerable": True, "measures": [*longer, WALKED], "filters": kept}
    found = before(SMALL, spec=QuerySpec.model_validate(spec))
    assert found is not None and "2행 중 1행" in found.question


def test_rows_that_cannot_be_counted_are_not_asked_of():
    assert before(whole(), Ran(fails=True)) is None
    # Nor those of days that are not found yet: no other days are counted for them.
    assert before(whole(), ran := Ran(), period_relative={"relative": "last_month"}) is None
    assert ran.sent == []
    asked_ = placed(asking(whole()), {whole().id: whole()}).spec
    assert asked_before(given(whole()), asked_, None, 100, TODAY) is None
    assert asked_before(given(whole()), None, Ran(), 100, TODAY) is None
    # Nor of a definition the answer is not computed by.
    plain = QuerySpec.model_validate({"answerable": True, "measures": [COUNT]})
    assert asked_before(given(whole()), plain, ran := Ran(), 100, TODAY) is None
    assert ran.sent == []


# ---- told --------------------------------------------------------------------------------

WAYS = ("out", "same")


def told(meaning: str, term: str = "Last day < 2031-05-01", source: str = "conversation:c1"):
    return TermKnowledge(
        term=term, meaning=meaning, source=source, added_by="u",
        added_at=datetime(2031, 7, 1, tzinfo=UTC),
    )  # fmt: skip


def after(d: HeldDefinition, *terms: TermKnowledge) -> HeldDefinition:
    return with_told(d, KENNEL.model_copy(update={"terms": list(terms)}))


@pytest.mark.parametrize("language", sorted(SAID))
def test_the_reply_picked_holds_for_every_definition_counted_from_that_day(language):
    d, other = whole(SAID[language]), stays("condition", condition=of("size", "=", "L"))
    token = READER.set(language)
    try:
        found = before(d)
    finally:
        READER.reset(token)
    kept = [
        term_from_option(found, option, source="conversation:c1", added_by="u")
        for option in found.options
    ]
    # Read in another language, or its label written out by hand, it is the same pick.
    for one in (d, other):
        for reply in (kept[0], told(found.options[0].label)):
            alone = after(one, reply)
            assert alone.structure() == only_from(one).structure() and alone.since is None
            assert [x.words for x in alone._told] == [reply.meaning] and alone.whole
        for reply in (kept[1], told(found.options[1].label)):
            same = after(one, reply)
            assert same.structure() == one.structure() and same.since is None
            assert [x.id for x in same._told] == [held_id("conversation:c1", found.term)]
            assert same.tag() == one.tag()


def test_a_reply_in_words_of_ones_own_leaves_the_definition_its_words():
    """Its writer computes it with theirs: the day is no more of it to ask of."""
    d = whole()
    found = after(d, told("Count half of the time for those"))
    assert not found.whole and found.since is None and found.structure() == d.structure()


def test_a_reply_the_project_keeps_holds_where_the_conversation_says_none():
    d = whole()
    out, same = (in_force._SAID[f"before_day_{way}"]["en"].format(day=DAY) for way in WAYS)
    kept = told(out, source="human")
    assert after(d, kept).structure() == only_from(d).structure()
    for terms in ((kept, told(same)), (told(same), kept)):
        found = after(d, *terms)
        assert found.since is None and found.structure() == d.structure()


def test_a_field_of_a_json_text_is_asked_by_its_label():
    fields = [JsonField(path=["ended"], kind="text", seen=2)]
    card = column("detail", "string", "dimension", label="Card", json_fields=fields)
    view = snapshot([table("kennel.cards", [column("fee", "double", "measure"), card])])
    rows = of("detail.ended", ">=", DAY, "kennel.cards")
    since = Since.model_validate({"rows": rows, "says": EN.since})
    for known in (view, with_field_columns(view)):
        assert in_force.said_of(known, since) == {"name": "Card: ended", "day": DAY}


def test_nothing_else_is_a_reply_of_the_rows_before_the_day():
    d = whole()
    out = in_force._SAID["before_day_out"]["en"].format(day=DAY)
    for term in (
        told(out, term="Last day < 2031-06-01"),
        told(out, term="came_on < 2031-05-01"),
        told(out, source="document:guide"),
    ):
        assert after(d, term) is d
    plain = d.model_copy(update={"since": None})
    assert after(plain, told(out)) is plain
    # A date with no label of its own is asked by its name.
    assert word_of("came_on", DAY) == "came_on < 2031-05-01"


def test_a_view_without_the_date_s_table_is_read_all_the_same():
    narrow = given(whole()).model_copy(update={"tables": [WALKS]})
    assert held_in(narrow)[whole().id].since == whole().since


# Words that write a number of the day in two other conditions, and the day as it stands in them.
SHORT = {
    "en": ("A stay of 5 nights or fewer, from 1 May 2031, with 1 walk or more.", "1 May 2031"),
    "ko": ("2031년 5월 1일부터, 5박 이하이고 산책이 1번 이상인 숙박.", "2031년 5월 1"),
    "ja": ("2031年5月1日以降の、5泊以下で、1回以上散歩した宿泊。", "2031年5月1"),
}
MONTH = ("A stay of 5 nights or fewer, from May 2031, with 1 walk or more.", "May 2031")
ERA = ("令和13年5月1日以降の、5泊以下で、1回以上散歩した宿泊。", "令和13年5月1")


def replying(words: str) -> KnowledgeSnapshot:
    return KENNEL.model_copy(update={"terms": [told(words)]})


@pytest.mark.parametrize(("words", "day"), [*SHORT.values(), MONTH, ERA])
def test_a_day_said_to_tell_no_rows_apart_is_none_its_sql_must_write(words, day):
    clause = words[max(words.index(day) - 5, 0) : words.index(day) + len(day) + 1].upper()
    d = stays("condition", condition=SMALL.condition, since={**SINCE, "says": clause})
    for text in (words, f"{words} {words}", words.replace(" ", "\n")):
        for language in SAID:
            [out, same] = (
                in_force._SAID[f"before_day_{way}"][language].format(day=DAY) for way in WAYS
            )
            left = to_hold(replying(same), d, text)
            # Where the day stands, and nowhere else: 5 and 1 are of two other conditions.
            assert left == text.replace(day, " " * len(day)).replace(
                day.replace(" ", "\n"), " " * len(day)
            )
            assert left != text and sorted(stated(left)) == [1, 5]
            assert to_hold(replying(out), d, text) == text
        assert to_hold(replying("Count half of them"), d, text) == text
        assert to_hold(KENNEL, d, text) == text
    plain = d.model_copy(update={"since": None})
    assert to_hold(replying(same), plain, words) == words


@pytest.mark.parametrize("day", ["1 May 2031", "May 2031"])
def test_another_day_of_its_clause_is_still_its_own_to_write(day):
    said = f"A stay booked by 3 June 2031 counts from {day}."
    d = stays("condition", condition=SMALL.condition, since={**SINCE, "says": said})
    same = replying(in_force._SAID["before_day_same"]["en"].format(day=DAY))
    assert to_hold(same, d, said) == said.replace(day, " " * len(day))


def test_of_words_without_the_clause_the_year_is_none_where_they_write_it_once():
    same = replying(in_force._SAID["before_day_same"]["en"].format(day=DAY))
    once = "In 2031 it is of walks of 1 minute or more, and never above 12031 or 20310."
    assert to_hold(same, whole(), once) == once.replace("In 2031", "In     ")
    for unknown in (f"{once} So was it before 2031.", "From 1 June 2032, of 5 minutes or more."):
        assert to_hold(same, whole(), unknown) == unknown


def test_each_class_of_a_definition_is_counted_from_its_day():
    d = stays("classes", labels={"branches": SIZES, "otherwise": "big"})
    numbers = number_places(KENNEL)
    assert all(x.since == d.since for x in each_class(d, numbers))
    alone = after(d, told(in_force._SAID["before_day_out"]["ko"].format(day=DAY)))
    counted = {}
    for one in each_class(alone, numbers):
        spec = {"answerable": True, "measures": [COUNT], "filters": [{"definition": one.id}]}
        [row] = run(KENNEL, placed(QuerySpec.model_validate(spec), {one.id: one}).spec, ROWS)
        counted[one.term.rpartition(": ")[2]] = int(row[0])
    assert counted == {"small": 1, "mid": 1, "big": 0}


def test_the_day_is_read_of_what_is_stored():
    kept = whole().model_dump(mode="json")
    assert HeldDefinition.model_validate(kept).since == Since.model_validate(SINCE)
    assert date.fromisoformat(kept["since"]["rows"]["value"]) == date(2031, 5, 1)
