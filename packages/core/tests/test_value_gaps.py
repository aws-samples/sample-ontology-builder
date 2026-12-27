"""The values of a column a scale gives no number, from the SQL an answer ran to the person who
sets one (core.query.value_gaps): found and counted on the rows it reads, asked once in the
reader's language or said, and read by the code from then on. Made-up tables: the rooms of an
inn, whose points a price sheet gives for three of the four kinds."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import TermKnowledge
from core.query import told_parts, value_gaps
from core.query.answer import answer
from core.query.asked_words import READER
from core.query.direct import answer_directly
from core.query.engines import ReplayEngine
from core.query.held import HeldDefinition, held_id, held_in, shown
from core.query.path import Path, PathAnswer
from core.query.plan.held import placed
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import Clarification, Expression, QuerySpec
from core.query.told_parts import in_hand, spec_unheld, told_with
from core.query.told_parts import unsourced as told_unsourced
from core.query.value_gaps import Gap, left_out, settled, unnumbered, word_of

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, loaded, snapshot, table
from trino_duckdb import to_duckdb

T = date(2026, 11, 30)
STAYS = table(
    "inn.stays",
    [
        column("stay_id", "string", "identifier"),
        column("city_cd", "string", "code", values=["c1", "c2"]),
        column(
            "room", "string", "code", label="Room type", values=["suite", "twin", "single", "dorm"]
        ),
        column("floor", "bigint", "code"),
        column("nights", "double", "measure"),
        column(
            "detail",
            "string",
            "attribute",
            json_fields=[
                JsonField(path=["view"], kind="text", seen=8, values=["sea", "hill", "yard"]),
            ],
        ),
    ],
    key_columns=["stay_id"],
    key_verified=True,
)
CITIES = table(
    "inn.cities",
    [
        column("city_cd", "string", "identifier"),
        column("size", "string", "code"),
    ],
    role="dimension",
    key_columns=["city_cd"],
    key_verified=True,
)
KNOWN = snapshot([STAYS, CITIES], [join("inn.stays", "inn.cities", ("city_cd", "city_cd"))])
ROWS = {
    "inn.stays": [
        ("s1", "c1", "suite", 1, 2.0, '{"view": "sea"}'),
        ("s2", "c1", "twin", 2, 1.0, '{"view": "hill"}'),
        ("s3", "c1", "dorm", 3, 4.0, '{"view": "yard"}'),
        ("s4", "c2", "dorm", 1, 5.0, '{"view": "sea"}'),
        ("s5", "c2", "single", 2, 3.0, '{"view": "yard"}'),
        ("s6", "c2", "dorm", 4, 1.0, None),
        ("s7", "c2", None, 1, 1.0, '{"view": "-"}'),
    ],
    "inn.cities": [("c1", "large"), ("c2", "small")],
}
POINTS = "WHEN 'suite' THEN 3 WHEN 'twin' THEN 2 WHEN 'single' THEN 1"
SCALE = f"CASE s.room {POINTS} END"


def ran(executed: list[str] | None = None, known=KNOWN):
    """A runner over the inn's rows, its queries kept in `executed`."""
    db = loaded(known, ROWS)

    def run(_table, sql, *_args, **options):
        if executed is not None:
            executed.append(sql)
        run.options.append(options)
        result = db.execute(to_duckdb(sql))
        return QueryResult(
            [c[0] for c in result.description],
            [[str(v) if v is not None else None for v in row] for row in result.fetchall()],
            0,
        )

    run.options = []
    return run


def gaps(sql: str, known=KNOWN, executed=None, read=None) -> list[tuple]:
    """Each gap found: the column, the values without a number with their rows, the rows read."""
    found = left_out(known, sql, ran(executed, read or known))
    return [(g.column.name, dict(g.values), g.of) for g in found]


# What is found, and on which rows it is counted.


@pytest.mark.parametrize(
    "sql, found",
    [
        # A product summed, a plain average, the condition written out, a list of values.
        (f"SELECT SUM(s.nights * {SCALE}) FROM inn.stays AS s", ({"dorm": 3}, 7)),
        (
            "SELECT AVG(CASE WHEN room = 'suite' THEN 3 WHEN room IN ('twin', 'single') THEN 1.5 "
            "END) FROM inn.stays",
            ({"dorm": 3}, 7),
        ),
        # Whatever is done to the column to read it: its case, its spaces, a cast, brackets.
        (
            f"SELECT AVG(CASE LOWER(TRIM(CAST(s.room AS VARCHAR))) {POINTS} END) "
            "FROM inn.stays AS s",
            ({"dorm": 3}, 7),
        ),
        # The rows its own WHERE keeps, a join's, and by a condition of the other table.
        (f"SELECT SUM({SCALE}) FROM inn.stays AS s WHERE s.city_cd = 'c2'", ({"dorm": 2}, 4)),
        (
            f"SELECT c.size, SUM({SCALE}) FROM inn.stays AS s JOIN inn.cities AS c "
            "ON c.city_cd = s.city_cd WHERE c.size = 'large' GROUP BY c.size",
            ({"dorm": 1}, 3),
        ),
        # Where the scale is what the rows are kept by, the rows kept by the rest.
        (
            f"SELECT COUNT(*) FROM inn.stays AS s WHERE {SCALE} >= 2 AND s.city_cd = 'c2'",
            ({"dorm": 2}, 4),
        ),
        # The rows of the branch it stands in, those no branch before it takes, an IF's.
        (
            f"SELECT SUM(CASE WHEN s.city_cd = 'c1' THEN {SCALE} ELSE 0 END) FROM inn.stays AS s",
            ({"dorm": 1}, 3),
        ),
        (
            f"SELECT SUM(CASE WHEN s.floor = 1 THEN 9 WHEN s.city_cd = 'c2' THEN {SCALE} END) "
            "FROM inn.stays AS s",
            ({"dorm": 1}, 2),
        ),
        (
            f"SELECT SUM(CASE s.city_cd WHEN 'c1' THEN 0 ELSE {SCALE} END) FROM inn.stays AS s",
            ({"dorm": 2}, 4),
        ),
        (
            f"SELECT SUM(IF(s.nights > 1, {SCALE}, 0)) FROM inn.stays AS s",
            ({"dorm": 2}, 4),
        ),
        (
            f"SELECT SUM(IF(s.nights > 1, 0, {SCALE})) FROM inn.stays AS s",
            ({"dorm": 1}, 3),
        ),
        # A condition that reads the scale is judged on the rows no branch before it took.
        (
            f"SELECT SUM(CASE WHEN s.floor = 1 THEN 9 WHEN {SCALE} >= 2 THEN 1 ELSE 0 END) "
            "FROM inn.stays AS s",
            ({"dorm": 2}, 4),
        ),
        (
            f"SELECT SUM(CASE WHEN {SCALE} >= 2 THEN 1 ELSE 0 END) FROM inn.stays AS s",
            ({"dorm": 3}, 7),
        ),
        # A condition of several: the rows the other sides leave to it to settle.
        (
            f"SELECT COUNT(*) FROM inn.stays AS s WHERE s.floor = 1 OR {SCALE} >= 2",
            ({"dorm": 2}, 4),
        ),
        (
            f"SELECT COUNT(*) FROM inn.stays AS s WHERE ({SCALE} >= 2 OR s.floor = 1) "
            "AND s.city_cd = 'c2'",
            ({"dorm": 1}, 2),
        ),
        (
            f"SELECT COUNT(*) FROM inn.stays AS s WHERE s.room = 'loft' OR {SCALE} >= 2",
            ({"dorm": 3}, 7),
        ),
        (
            f"SELECT SUM(CASE WHEN s.nights > 1 AND {SCALE} >= 2 THEN 1 ELSE 0 END) "
            "FROM inn.stays AS s",
            ({"dorm": 2}, 4),
        ),
        (
            f"SELECT SUM(CASE WHEN {SCALE} >= 2 AND s.nights > 1 THEN 1 ELSE 0 END) "
            "FROM inn.stays AS s",
            ({"dorm": 2}, 4),
        ),
        # A number written as the text of an exact one, as the compiler writes a fraction.
        (
            "SELECT SUM(s.nights * CASE s.room WHEN 'suite' THEN CAST('1.5' AS DECIMAL(2, 1)) "
            "WHEN 'twin' THEN CAST('1' AS DECIMAL(1, 0)) WHEN 'single' THEN DECIMAL '0.5' END) "
            "FROM inn.stays AS s",
            ({"dorm": 3}, 7),
        ),
        # What its number is compared with, value by value, is read of every row.
        (
            f"SELECT SUM(CASE {SCALE} WHEN 3 THEN s.nights ELSE 0 END) FROM inn.stays AS s",
            ({"dorm": 3}, 7),
        ),
        # An aggregate's own FILTER, and the aggregate read by a CASE of the groups.
        (
            f"SELECT AVG({SCALE}) FILTER (WHERE s.city_cd = 'c1') FROM inn.stays AS s",
            ({"dorm": 1}, 3),
        ),
        (
            f"SELECT s.city_cd, CASE WHEN COUNT(*) > 3 THEN SUM({SCALE}) ELSE 0 END "
            "FROM inn.stays AS s GROUP BY s.city_cd",
            ({"dorm": 3}, 7),
        ),
        # A sum given 0 where it is of nothing still left its rows out.
        (f"SELECT COALESCE(SUM({SCALE}), 0) FROM inn.stays AS s", ({"dorm": 3}, 7)),
        # Within a query the answer selects from, and of a column passed up from one.
        (
            f"WITH scored AS (SELECT s.city_cd, {SCALE} AS points FROM inn.stays AS s "
            "WHERE s.nights > 1) SELECT city_cd, SUM(points) FROM scored GROUP BY city_cd",
            ({"dorm": 2}, 4),
        ),
        (
            "WITH long AS (SELECT room AS kind, nights FROM inn.stays WHERE nights > 1), "
            "kept AS (SELECT kind AS k FROM long WHERE nights < 5) "
            f"SELECT SUM(CASE s.k {POINTS} END) FROM kept AS s",
            ({"dorm": 1}, 3),
        ),
        (
            "WITH read AS (SELECT LOWER(TRIM(room)) AS kind FROM inn.stays) "
            f"SELECT SUM(CASE s.kind {POINTS} END) FROM read AS s",
            ({"dorm": 3}, 7),
        ),
        # A value by the name of another, a number read by what it comes to.
        (
            "SELECT SUM(CASE s.floor WHEN 1 THEN 10 WHEN 2 THEN 5 WHEN 4 THEN 0 END) "
            "FROM inn.stays AS s",
            ({"3": 1}, 7),
        ),
    ],
)
def test_the_rows_a_scale_gives_no_number_are_counted_where_it_is_read(sql, found):
    [(_, values, of)] = gaps(sql)
    assert (values, of) == found


@pytest.mark.parametrize(
    "sql",
    [
        # Every value has a number: its default's, or one of its own.
        f"SELECT SUM(CASE s.room {POINTS} ELSE 0 END) FROM inn.stays AS s",
        f"SELECT SUM(CASE s.room {POINTS} WHEN 'dorm' THEN 0.5 END) FROM inn.stays AS s",
        # One a COALESCE gives another number: whose that is, value_mappings asks.
        f"SELECT SUM(COALESCE({SCALE}, 1)) FROM inn.stays AS s",
        # The rows marked, added and taken away: no scale of anyone's.
        "SELECT SUM(CASE s.room WHEN 'suite' THEN 1 WHEN 'twin' THEN 0 END) FROM inn.stays AS s",
        "SELECT SUM(CASE s.room WHEN 'suite' THEN 1 WHEN 'twin' THEN -1 END) FROM inn.stays AS s",
        "SELECT AVG(CASE s.room WHEN 'suite' THEN 100 WHEN 'twin' THEN 0 END) FROM inn.stays AS s",
        # Each value read as the number it writes.
        "SELECT SUM(CASE s.floor WHEN 1 THEN 1 WHEN 2 THEN 2 END) FROM inn.stays AS s",
        # An order of the rows; words for the values; two columns; a figure of its own.
        f"SELECT s.room FROM inn.stays AS s ORDER BY {SCALE}",
        f"SELECT o.room FROM (SELECT s.room, {SCALE} AS place FROM inn.stays AS s) AS o "
        "ORDER BY o.place",
        "SELECT CASE s.room WHEN 'suite' THEN 'top' END FROM inn.stays AS s",
        "SELECT SUM(CASE WHEN s.room = 'suite' THEN 3 WHEN s.city_cd = 'c1' THEN 2 END) "
        "FROM inn.stays AS s",
        "SELECT SUM(CASE WHEN s.room = 'suite' THEN s.nights END) FROM inn.stays AS s",
        # A column computed, one of no table of the catalog, a join's own condition.
        "SELECT SUM(CASE SUBSTR(s.room, 1, 1) WHEN 's' THEN 3 WHEN 't' THEN 2 END) "
        "FROM inn.stays AS s",
        "SELECT SUM(CASE s.room WHEN 'suite' THEN 3 WHEN 'twin' THEN 2 END) FROM inn.other AS s",
        f"SELECT COUNT(*) FROM inn.stays AS s JOIN inn.cities AS c ON c.city_cd = s.city_cd "
        f"AND {SCALE} >= 2",
        # Rows of a query within another's row: not read apart from it.
        "SELECT c.city_cd, (SELECT SUM(CASE s.room WHEN 'suite' THEN 3 WHEN 'twin' THEN 2 END) "
        "FROM inn.stays AS s WHERE s.city_cd = c.city_cd) FROM inn.cities AS c",
        "SELECT 1",
        "not a query (",
    ],
)
def test_what_is_no_scale_or_leaves_no_row_without_a_number_is_not_counted(sql):
    executed: list[str] = []
    assert gaps(sql, executed=executed) == []
    assert executed == []


def test_a_scale_of_every_value_a_column_lists_is_not_counted_and_one_of_an_unlisted_is():
    executed: list[str] = []
    listed = f"SELECT SUM(CASE s.room {POINTS} WHEN 'Dorm ' THEN 0.5 END) FROM inn.stays AS s"
    assert gaps(listed, executed=executed) == [] and executed == []
    # The size of a city lists no value: what its rows hold is read.
    unlisted = (
        "SELECT SUM(CASE c.size WHEN 'large' THEN 3{more} END) FROM inn.stays AS s "
        "JOIN inn.cities AS c ON c.city_cd = s.city_cd"
    )
    assert gaps(unlisted.format(more=" WHEN 'small' THEN 2"), executed=executed) == []
    assert len(executed) == 1
    assert gaps(unlisted.format(more=" WHEN 'medium' THEN 2")) == [("size", {"small": 4}, 7)]


def test_a_number_is_the_same_value_however_it_is_written():
    nights = STAYS.columns[4].model_copy(update={"values": ["1.0", "2.0", "3.0", "4.0", "5.0"]})
    listed = STAYS.model_copy(update={"columns": [*STAYS.columns[:4], nights, STAYS.columns[5]]})
    known = KNOWN.model_copy(update={"tables": [listed, CITIES]})
    each = " ".join(f"WHEN {n} THEN {n * 10}" for n in range(1, 6))
    executed: list[str] = []
    sql = f"SELECT SUM(CASE s.nights {each} END) FROM inn.stays AS s"
    assert gaps(sql, known=known, executed=executed) == [] and executed == []


def test_a_value_the_query_itself_gives_a_number_is_no_gap(monkeypatch):
    """Read as a whole number, the two and a half nights count as the scale's two or three."""
    half = ("s8", "c1", "twin", 2, 2.4, None)
    monkeypatch.setitem(ROWS, "inn.stays", [*ROWS["inn.stays"], half])
    each = "WHEN 1 THEN 10 WHEN 2 THEN 20 WHEN 3 THEN 30"
    sql = f"SELECT SUM(CASE CAST(s.nights AS BIGINT) {each} END) FROM inn.stays AS s"
    [(_, values, of)] = gaps(sql)
    assert {float(v): n for v, n in values.items()} == {4.0: 1, 5.0: 1} and of == 8


def test_a_value_the_rows_read_do_not_hold_is_no_gap():
    assert gaps(f"SELECT SUM({SCALE}) FROM inn.stays AS s WHERE s.floor = 2") == []


def test_a_field_of_a_json_text_is_a_column_of_its_own():
    read = "json_extract_scalar(s.detail, '$.view')"
    sql = f"SELECT AVG(CASE {read} WHEN 'sea' THEN 5 WHEN 'hill' THEN 3 END) FROM inn.stays AS s"
    # The "-" of its last row names nothing: no value anyone gives a number.
    assert gaps(sql) == [("detail.view", {"yard": 2}, 7)]
    # The engine reads the catalog with its fields as columns beside their text.
    fields = with_field_columns(KNOWN)
    assert gaps(sql, known=fields, read=KNOWN) == [("detail.view", {"yard": 2}, 7)]
    every = sql.replace("WHEN 'hill' THEN 3", "WHEN 'hill' THEN 3 WHEN 'yard' THEN 1")
    executed: list[str] = []
    assert gaps(every, executed=executed) == [] and executed == []
    # Passed up from a query within, as a column is.
    passed = (
        f"SELECT AVG(CASE v.seen WHEN 'sea' THEN 5 WHEN 'hill' THEN 3 END) "
        f"FROM (SELECT {read} AS seen FROM inn.stays AS s WHERE s.nights > 1) AS v"
    )
    assert gaps(passed) == [("detail.view", {"yard": 2}, 4)]


def test_a_value_that_stands_for_none_is_none_left_out():
    def known(**said):
        room = STAYS.columns[2].model_copy(update=said)
        return KNOWN.model_copy(
            update={
                "tables": [
                    STAYS.model_copy(
                        update={"columns": [*STAYS.columns[:2], room, *STAYS.columns[3:]]}
                    ),
                    CITIES,
                ]
            }
        )

    sql = f"SELECT SUM({SCALE}) FROM inn.stays AS s"
    assert gaps(sql, known=known(no_value_marker="dorm")) == []
    assert gaps(sql, known=known(proposed_no_value_marker="dorm")) == []
    # A person said it is a value like any other.
    declined = known(proposed_no_value_marker="dorm", declined_no_value_markers=["dorm"])
    assert gaps(sql, known=declined) == [("room", {"dorm": 3}, 7)]


def test_a_value_of_a_row_the_project_leaves_out_is_not_counted():
    third = STAYS.columns[3].model_copy(update={"excludes_rows_when": "3"})
    kept = STAYS.model_copy(update={"columns": [*STAYS.columns[:3], third, *STAYS.columns[4:]]})
    known = KNOWN.model_copy(update={"tables": [kept, CITIES]})
    executed: list[str] = []
    sql = f"SELECT SUM({SCALE}) FROM inn.stays AS s"
    assert gaps(sql, known=known, executed=executed) == [("room", {"dorm": 2}, 6)]
    assert "__policy_row" in executed[0]


def test_a_scale_is_counted_where_it_first_leaves_a_row_out():
    executed: list[str] = []
    twice = f"SELECT SUM({SCALE}), AVG({SCALE}) FROM inn.stays AS s"
    assert len(gaps(twice, executed=executed)) == 1 and len(executed) == 1
    # Of the first city alone besides: what is left out of every row is said, once.
    executed.clear()
    both = f"SELECT SUM(CASE WHEN s.city_cd = 'c1' THEN {SCALE} END), AVG({SCALE}) "
    assert gaps(f"{both} FROM inn.stays AS s", executed=executed) == [("room", {"dorm": 3}, 7)]
    assert len(executed) == 1
    # Read of the second floor alone first, whose rooms all have a number.
    executed.clear()
    second = f"SUM(CASE WHEN s.floor = 2 THEN {SCALE} END)"
    long = f"AVG(ROUND(ABS(CASE WHEN s.nights > 1 THEN {SCALE} END)))"
    apart = f"SELECT {second}, {second} + 1, {long} FROM inn.stays AS s"
    assert gaps(apart, executed=executed) == [("room", {"dorm": 2}, 4)]
    assert len(executed) == 2


def test_three_queries_at_most_are_counted_and_the_most_rows_come_first():
    executed: list[str] = []
    size = "CASE c.size WHEN 'large' THEN 7 WHEN 'medium' THEN 5 END"
    floor = "CASE s.floor WHEN 1 THEN 10 WHEN 2 THEN 5 WHEN 3 THEN 2 END"
    view = "CASE json_extract_scalar(s.detail, '$.view') WHEN 'sea' THEN 5 WHEN 'hill' THEN 3 END"
    of = "FROM inn.stays AS s JOIN inn.cities AS c ON c.city_cd = s.city_cd"
    executed.clear()
    found = gaps(f"SELECT SUM({floor}), SUM({SCALE}), SUM({size}) {of}", executed=executed)
    assert [(name, sum(values.values())) for name, values, _ in found] == [
        ("size", 4),
        ("room", 3),
        ("floor", 1),
    ]
    executed.clear()
    gaps(f"SELECT SUM({floor}), SUM({SCALE}), SUM({size}), SUM({view}) {of}", executed=executed)
    assert len(executed) == value_gaps.SCALES_COUNTED


def test_what_cannot_be_counted_is_not_said_and_never_more_is_read_than_the_answer_read():
    sql = f"SELECT SUM({SCALE}) FROM inn.stays AS s"
    assert left_out(KNOWN, sql, None) == []

    def broken(*_args, **_options):
        raise RuntimeError("stopped at its cap")

    assert left_out(KNOWN, sql, broken) == []
    run = ran()
    assert left_out(KNOWN, sql, run, 1234) and run.options == [{"max_scanned_bytes": 1234}]
    run = ran()
    assert left_out(KNOWN, sql, run) and run.options == [{}]


# What an answer needs of it: the question back, or how many rows it says are left out.


def gap(*values: tuple[str, int], of: int = 100, more: bool = False, known=KNOWN) -> Gap:
    [scale] = [m for _, _, m in value_gaps.value_mappings.scales_in(parsed(f"SELECT {SCALE}"))]
    stays = known.table("inn.stays")
    return Gap(stays, stays.columns[2], scale, tuple(values), of, more)


def parsed(sql: str):
    import sqlglot

    return sqlglot.parse_one(sql, dialect="trino")


def with_terms(*terms: tuple[str, str], source: str = "conversation:c", **more):
    known = KNOWN.model_copy(
        update={
            "terms": [
                TermKnowledge(term=t, meaning=m, source=source, added_by="u", added_at=T)
                for t, m in terms
            ]
        }
    )
    known._document_definitions = more.get("documents", [])
    known._document_rules = more.get("rules", [])
    return known


SHEET = "Room points: a suite counts 3, a twin 2 and a single 1."
ONE = gap(("dorm", 40))

SAID = {
    "ko": (
        "'Room type'은(는) 값마다 정해진 수로 계산합니다('suite' → 3, 'twin' → 2, 'single' → 1). "
        "그런데 'dorm'에는 정해진 수가 없고, 이 질문이 읽는 100행 중 40행이 이 값입니다. 얼마로 "
        "계산할까요? 계산에서 뺄 수도 있습니다.",
        "계산에서 빼기",
        "값마다 얼마로 계산할까요?",
    ),
    "en": (
        "'Room type' counts as a number set for each value ('suite' → 3, 'twin' → 2, 'single' → "
        "1). None is set for 'dorm', which 40 of the 100 rows this question reads hold. What "
        "number should it count as? Those rows can also be left out.",
        "Leave them out",
        "What number should each of them count as?",
    ),
    "ja": (
        "「Room type」は値ごとに決まった数値で計算します('suite' → 3, 'twin' → 2, 'single' → 1)。"
        "ただし'dorm'には決まった数値がなく、この質問が読む100行のうち40行がこの値です。"
        "いくつとして計算しますか? 計算から外すこともできます。",
        "計算から外す",
        "それぞれいくつとして計算しますか?",
    ),
}


@pytest.mark.parametrize("language", sorted(SAID))
def test_the_person_is_asked_the_number_of_a_value_that_has_none(language):
    question, out, each = SAID[language]
    reading = READER.set(language)
    try:
        with told_with([], [SHEET]):
            asking, notes = settled(with_terms(), [ONE])
            several, _ = settled(with_terms(), [gap(("dorm", 1_000), ("tent", 200), of=12_000)])
    finally:
        READER.reset(reading)
    assert asking is not None and notes == []
    assert asking.kind == "value" and asking.term == "Room type 'dorm'"
    assert asking.question == question
    [left] = asking.options
    assert left.label == out and "'dorm'" in left.description and "'dorm'" in left.meaning
    assert left.refers == [] and asking.documents == []
    assert several is not None and several.term == "Room type 'dorm', 'tent'"
    assert "'dorm', 'tent'" in several.question and "1,200" in several.question
    assert each in several.question and each not in asking.question
    assert "12,000" in several.question and "{" not in several.question


def test_what_is_few_or_many_or_more_than_was_read_is_said_never_asked():
    few = gap(("dorm", 9), of=1000)
    many = gap(*((f"v{i}", 20) for i in range(9)), of=1000)
    more = gap(("dorm", 500), ("tent", 1), of=1000, more=True)
    for one in (few, many, more):
        asking, [said] = settled(with_terms(), [one])
        assert asking is None and said.code == "figure.values_unnumbered"
    [said] = settled(with_terms(), [few])[1]
    assert said.params == {"column": "Room type", "values": "'dorm'", "rows": "9", "of": "1,000"}
    [said] = settled(with_terms(), [many])[1]
    assert said.params["values"].endswith("'v7', …") and said.params["rows"] == "180"
    [said] = settled(with_terms(), [more])[1]
    assert said.params["rows"] == "501+"
    # Just enough of the rows read, and as many values as may be asked of, are asked.
    assert settled(with_terms(), [gap(("dorm", 10), of=1000)])[0] is not None
    assert settled(with_terms(), [gap(*((f"v{i}", 20) for i in range(8)), of=1000)])[0] is not None


def test_of_several_scales_the_first_to_be_asked_is_and_nothing_else_is_said():
    few, asked = gap(("dorm", 1), of=1000), gap(("dorm", 40))
    asking, notes = settled(with_terms(), [few, asked])
    assert asking is not None and "40" in asking.question and notes == []
    assert settled(with_terms(), []) == (None, [])


@pytest.mark.parametrize(
    "said",
    [
        SHEET + " A dorm has no points.",
        SHEET + " Dorm rooms are not counted.",
        "suite 3, twin 2, single 1 (dorm excluded)",
    ],
)
def test_a_value_the_words_that_give_the_scale_name_is_said_never_asked(said):
    for known in (
        with_terms(("room points", said)),
        with_terms(rules=[{"document": "sheet", "says": said}]),
        with_terms(documents=[paper(said)]),
    ):
        asking, [note] = settled(known, [ONE])
        assert asking is None and note.params["values"] == "'dorm'"
    # One that names it and gives no number of the scale says nothing of the number.
    assert settled(with_terms(("stay", "A dorm bed or a room for a night.")), [ONE])[0]


def paper(said: str, word: str = "Room points") -> DocumentDefinition:
    return DocumentDefinition(
        word=word, meaning=said, kind="metric", document_id="d1", document_name="sheet.md"
    )


@pytest.mark.parametrize("name", ["Room type", "room", "ROOM  TYPE"])
@pytest.mark.parametrize("told", ["1", "Leave them out", "no idea"])
def test_a_value_asked_of_before_is_never_asked_again(name, told):
    known = with_terms((word_of(name, ["dorm"]), told))
    asking, [note] = settled(known, [ONE])
    assert asking is None and note.code == "figure.values_unnumbered"
    # Another value of the column, or that value of another, was not asked of.
    asking, _ = settled(known, [gap(("dorm", 10), ("tent", 40))])
    assert asking is not None and asking.term == "Room type 'tent'"
    assert settled(with_terms((word_of("Bed", ["dorm"]), told)), [ONE])[0] is not None


def test_the_numbers_are_said_only_where_whose_they_are_is_known():
    # A document's definition: said as the document's, to a reader who may read it.
    asking, _ = settled(with_terms(documents=[paper(SHEET)]), [ONE])
    assert asking is not None and asking.documents == ["d1"] and "→ 3" in asking.question
    # A document's definition given as this question's term, and one a person's term rests on.
    asking, _ = settled(with_terms(("Room points", SHEET), source="document:d2"), [ONE])
    assert asking is not None and asking.documents == ["d2"]
    # A document's statement names no document: its numbers are left out of the question.
    asking, _ = settled(with_terms(rules=[{"document": "sheet", "says": SHEET}]), [ONE])
    assert asking is not None and asking.documents == []
    assert "→" not in asking.question and "('suite', 'twin', 'single')" in asking.question
    rule = {"document": "other", "says": SHEET}
    asking, _ = settled(with_terms(documents=[paper(SHEET)], rules=[rule]), [ONE])
    assert asking is not None and asking.documents == [] and "→" not in asking.question
    # The person's own words, no one else's: a word they defined, or the question's.
    asking, _ = settled(with_terms(("room points", SHEET)), [ONE])
    assert asking is not None and asking.documents == [] and "→ 3" in asking.question
    with told_with([], [SHEET]):
        asking, _ = settled(with_terms(), [ONE])
    assert asking is not None and asking.documents == [] and "→ 3" in asking.question
    # No text here gives them: whose they are is not known.
    asking, _ = settled(with_terms(), [ONE])
    assert asking is not None and "→" not in asking.question


@pytest.mark.parametrize("left", [True, False])
def test_a_scale_given_in_words_is_given_by_the_text_whose_words_they_are(left):
    """No text writes its numbers as figures: a reading of this question found them said."""
    words = "A suite counts triple, a twin double and a single as it is."
    out = f"{words[:-1]}, and a dorm is not counted."
    known = with_terms(documents=[paper(out if left else words)])
    with told_with([], ["Room points by city"]):
        assert settled(known, [ONE])[0].documents == []  # not read so: whose is not known
        told_parts._numbers_read.get().update({("room", "suite", 3.0): True})
        asking, notes = settled(known, [ONE])
    if left:
        assert asking is None and len(notes) == 1
    else:
        assert asking.documents == ["d1"] and "→ 3" in asking.question


# The person's reply, read by the code.


def numbers(told: str, *values: str, name: str = "Room type") -> dict[str, float | None] | str:
    [one] = value_gaps.told_values(with_terms((word_of(name, values), told)))
    scale = {"suite": 3.0, "twin": 2.0, "single": 1.0}
    try:
        return {v: one.number(v, scale) for v in values}
    except value_gaps.Unread:
        return "unread"


@pytest.mark.parametrize(
    "told, read",
    [
        ("1", 1.0),
        ("0.5", 0.5),
        ("-2", -2.0),
        ("4점", 4.0),
        ("4点として計算", 4.0),
        ("4점으로 계산해 주세요", 4.0),
        ("count it as 4", 4.0),
        ("dorm: 4", 4.0),
        ("Room type 'dorm' = 4", 4.0),
        ("dorm은 4", 4.0),
        ("1, as a single", 1.0),
        ("single과 같이 1", 1.0),
        # Right after a letter of a script written without spaces, or in full width.
        ("dormは4", 4.0),
        ("dormは4で計算して", 4.0),
        ("dormを4として", 4.0),
        ("数値は4です", 4.0),
        ("dormは\uff14", 4.0),
        ("dorm는4", 4.0),
        ("Leave them out", None),
        ("계산에서 빼기", None),
        ("計算から外す", None),
        ("'Room type'이(가) 'dorm'인 행에는 수를 정하지 않고, 그 수를 쓰는 계산에서만 뺀다.", None),
        (
            "Rows whose 'Room type' is 'dorm' get no number, and are left out only of what the "
            "number is used in.",
            None,
        ),
        ("「Room type」が'dorm'の行には数値を決めず、その数値を使う計算からだけ外す。", None),
        # A number in words, or none said at all.
        ("세 배로 쳐줘", "unread"),
        ("three times", "unread"),
        ("三倍です", "unread"),
        ("4x", "unread"),
        ("모르겠어요", "unread"),
        # Said by another value, as several numbers, as a share: the writer's to read.
        ("same as a single", "unread"),
        ("twice a suite", "unread"),
        ("suite의 2배", "unread"),
        ("2 or 3", "unread"),
        ("50%", "unread"),
    ],
)
def test_a_reply_gives_the_number_it_says_and_no_other(told, read):
    assert numbers(told, "dorm") == (read if read == "unread" else {"dorm": read})


def test_a_reply_of_several_values_gives_each_its_own():
    assert numbers("dorm 1, tent 0.5", "dorm", "tent") == {"dorm": 1.0, "tent": 0.5}
    assert numbers("dorm은 1, tent는 0.5", "dorm", "tent") == {"dorm": 1.0, "tent": 0.5}
    assert numbers("1", "dorm", "tent") == {"dorm": 1.0, "tent": 1.0}
    assert numbers("dorm 1", "dorm", "tent") == {"dorm": 1.0, "tent": None}
    assert numbers("1 and 0.5", "dorm", "tent") == "unread"


def test_a_number_in_the_name_of_the_column_or_of_the_value_is_no_number_given():
    assert numbers("Level 2 'dorm' is 4", "dorm", name="Level 2") == {"dorm": 4.0}
    assert numbers("room 7 counts as 4", "room 7") == {"room 7": 4.0}
    assert numbers("Level 2 'dorm'", "dorm", name="Level 2") == "unread"  # no number of either


# A definition the conversation holds is computed with the number from then on.


def mapped(**numbers_: float) -> dict:
    return {
        "mapped": {
            "table": "inn.stays",
            "column": "room",
            "numbers": [{"value": v, "number": n} for v, n in numbers_.items()],
            "otherwise": None,
        }
    }


THREE = {"suite": 3, "twin": 2, "single": 1}
FIGURE = {
    "op": "*",
    "left": {"column": {"table": "inn.stays", "column": "nights"}},
    "right": mapped(**THREE),
}
CASES = {
    "op": "*",
    "left": {"column": {"table": "inn.stays", "column": "nights"}},
    "right": {
        "case": {
            "branches": [
                {
                    "when": {"table": "inn.stays", "column": "room", "op": "=", "value": v},
                    "then": {"number": n},
                }
                for v, n in THREE.items()
            ]
        }
    },
}


def definition(figure: dict, word: str = "room points", source: str = "conversation:c"):
    return HeldDefinition(
        id=held_id(source, word),
        term=word,
        kind="figure",
        table="inn.stays",
        figure=Expression.model_validate(figure),
        words=SHEET,
        whole=True,
    )


def holding(figure: dict, *told: tuple[str, str]):
    """The inn with the person's definition of the points, and what they said of values."""
    d = definition(figure)
    known = with_terms(("room points", SHEET), *told)
    known.terms[0] = known.terms[0].model_copy(update={"held": d.model_dump(mode="json")})
    return known, d.id


@pytest.mark.parametrize("figure", [FIGURE, CASES], ids=["mapped", "case"])
def test_a_definition_held_reads_the_number_the_person_gave_the_value(figure):
    known, of = holding(figure)
    assert held_in(known)[of].figure == Expression.model_validate(figure)
    known, of = holding(figure, ("Room type 'dorm'", "0.5"))
    read = held_in(known)[of]
    assert [(m.column, dict(m.pairs)) for m in value_gaps.value_mappings.spec_mappings(
        QuerySpec.model_validate(by_city({"definition": of})).model_copy(
            update={"measures": [measured(read.figure)]}
        )
    )] == [("room", {**THREE, "dorm": 0.5})]  # fmt: skip
    # Told as the person's own beside the definition, and still referred to by its id.
    assert [one.words for one in read._told] == ["0.5"] and read.whole
    assert set(shown(known)) == {"room points"}


def measured(figure):
    from core.query.spec import Measure

    return Measure(table="inn.stays", aggregation="sum", expression=figure, label="points")


def by_city(expression: dict) -> dict:
    return {
        "answerable": True,
        "measures": [
            {
                "table": "inn.stays",
                "aggregation": "sum",
                "expression": expression,
                "label": "points",
            }
        ],
        "dimensions": [{"table": "inn.stays", "column": "city_cd", "label": "city"}],
    }


@pytest.mark.parametrize(
    "told",
    [
        ("Room type 'dorm'", "Leave them out"),
        ("Room type 'suite'", "7"),  # the document's own number stands
        ("Bed 'dorm'", "0.5"),  # another column's value
    ],
)
def test_a_definition_is_as_it_was_where_the_person_gave_its_value_no_number(told):
    known, of = holding(FIGURE, told)
    read = held_in(known)[of]
    assert read.figure == Expression.model_validate(FIGURE) and read._told == ()
    assert read.whole


def test_a_field_of_a_json_text_takes_the_number_it_was_asked_by():
    """Asked by its label, whether or not the knowledge a definition is read with holds the
    field as a column of its own."""
    view = {**mapped(sea=5, hill=3)["mapped"], "column": "detail.view"}
    figure = {**FIGURE, "right": {"mapped": view}}
    for name in ("detail: view", "detail.view"):
        known, of = holding(figure, (word_of(name, ["yard"]), "2"))
        for read in (known, with_field_columns(known)):
            [scale] = value_gaps.value_mappings.spec_mappings(
                QuerySpec(answerable=True, measures=[measured(held_in(read)[of].figure)])
            )
            assert dict(scale.pairs) == {"sea": 5, "hill": 3, "yard": 2}


def test_two_spellings_of_a_value_are_each_given_its_number():
    known, of = holding(FIGURE, (word_of("Room type", ["dorm", "Dorm"]), "0.5"))
    figure = held_in(known)[of].figure
    [scale] = value_gaps.value_mappings.spec_mappings(
        QuerySpec(answerable=True, measures=[measured(figure)])
    )
    assert dict(scale.pairs) == {**THREE, "dorm": 0.5, "Dorm": 0.5}


def test_a_scale_with_a_number_for_every_other_value_takes_none():
    every = {**FIGURE, "right": {"mapped": {**mapped(**THREE)["mapped"], "otherwise": 1}}}
    known, of = holding(every, ("Room type 'dorm'", "0.5"))
    assert held_in(known)[of].figure == Expression.model_validate(every)


def test_a_reply_the_code_does_not_read_leaves_the_definition_to_its_writer():
    known, of = holding(FIGURE, ("Room type 'dorm'", "twice a suite"))
    assert held_in(known)[of].whole is False
    assert shown(known) == {}  # shown in its words, with the person's of the value beside


# From the answer to the question back, and with the reply to the figure, whichever path.


class Scripted:
    """An engine writing the specs given in turn, the last again whatever it is asked."""

    name = "scripted"

    def __init__(self, *specs: dict):
        self.specs, self.asked = specs, []

    def author(self, request):
        from core.query.engines import Authored

        self.asked.append(request)
        spec = self.specs[min(len(self.asked), len(self.specs)) - 1]
        return Authored(QuerySpec.model_validate(spec), {})


class NoModel:
    def converse(self, **_request):
        raise AssertionError("no model is asked")


ASKED = f"Room points by city. {SHEET}"
DIRECT = (
    f'SELECT s.city_cd AS "city", SUM(s.nights * {SCALE}) AS "points" '
    "FROM inn.stays AS s GROUP BY s.city_cd ORDER BY 1"
)


def by_spec(known=KNOWN, spec=None, answered=(), engine=None, asked=ASKED, **more):
    return answer(
        asked, known, client=NoModel(), model_id="m",
        engine=engine or Scripted(spec or by_city(FIGURE)),
        run_sql=ran(known=known), today=T, answered=list(answered), check=False, later=(), **more,
    )  # fmt: skip


def by_direct(known=KNOWN, sql=DIRECT, answered=()):
    writer = FakeModel({"answerable": True, "sql": sql, "reason": "r", "told_parts": []})
    run = ran(known=known)
    cannot = FakeModel({"answerable": False, "unsupported": "x", "reason": "x"})
    return answer(
        ASKED, known, client=cannot, model_id="m", run_sql=run, today=T,
        answered=list(answered),
        later=[
            Path(
                engine="direct",
                run=lambda q, s, p: answer_directly(
                    q, s, client=writer, model_id="m", run_sql=run, today=T
                ),
            )
        ],
    )  # fmt: skip


def by_ontop(known=KNOWN, sql=DIRECT, answered=()):
    run = ran(known=known)

    def wrote(_question, _snapshot, _path):
        read = run("inn.stays", sql)
        return PathAnswer(
            status="answered",
            sql=sql,
            columns=["city", "points"],
            column_types=["string", "double"],
            rows=read.rows,
        )

    cannot = FakeModel({"answerable": False, "unsupported": "x", "reason": "x"})
    return answer(
        ASKED, known, client=cannot, model_id="m", run_sql=run, today=T,
        answered=list(answered), later=[Path(engine="ontop", run=wrote)],
    )  # fmt: skip


PATHS = {"queryspec": by_spec, "direct": by_direct, "ontop": by_ontop}


@pytest.mark.parametrize("engine", sorted(PATHS))
def test_whichever_path_left_the_rows_out_the_person_is_asked(engine):
    found = PATHS[engine]()
    assert found.status == "needs_clarification" and found.engine == engine
    asked = found.clarification
    assert isinstance(asked, Clarification) and asked.term == "Room type 'dorm'"
    assert "3 of the 7 rows" in asked.question and found.message == asked.question
    # What was computed without them is kept as why, and none of it is shown.
    last = found.fallthrough[-1]
    assert (last.engine, last.kind) == (engine, "value.unnumbered") and last.sql
    assert found.rows == [] and found.sql == "" and found.notes == []


def test_a_scale_written_as_conditions_is_one_as_the_compiler_writes_them():
    """2026-12-27: a condition is compiled false where it is unknown, COALESCE(x = 'v', FALSE):
    a scale written as a `case` was no scale, and its value of no number left out unsaid."""
    figure = {"op": "*", "left": FIGURE["left"], "right": cased(THREE)}
    found = by_spec(spec=by_city(figure))
    assert found.status == "needs_clarification", (found.message, found.fallthrough)
    assert found.clarification.term == "Room type 'dorm'"
    # In brackets, of several values, or false said in another way: no test of a value.
    for tested, read in (
        ("COALESCE(s.room = 'suite', FALSE)", True),
        ("(COALESCE((s.room IN ('suite', 'twin')), FALSE))", True),
        ("COALESCE(s.room = 'suite', TRUE)", False),
        ("COALESCE(s.room = 'suite', s.floor = 1, FALSE)", False),
        ("NOT COALESCE(s.room = 'suite', FALSE)", False),
    ):
        sql = DIRECT.replace("CASE s.room WHEN 'suite' THEN 3", f"CASE WHEN {tested} THEN 3")
        sql = sql.replace(
            "WHEN 'twin' THEN 2 WHEN 'single' THEN 1", "WHEN s.room = 'single' THEN 1"
        )
        assert bool(gaps(sql)) is read, tested


def test_a_scale_of_fractions_is_read_as_the_compiler_writes_it():
    """A half is written as the text of an exact number, not as a number."""
    fractions = mapped(suite=1.5, twin=1, single=0.5)
    known = with_terms(("room points", "suite 1.5, twin 1, single 0.5"))
    found = by_spec(known, by_city({**FIGURE, "right": fractions}))
    assert found.status == "needs_clarification", (found.message, found.fallthrough)
    assert found.clarification.term == "Room type 'dorm'"


@pytest.mark.parametrize("engine", sorted(PATHS))
@pytest.mark.parametrize("told", ["Leave them out", "I don't know"])
def test_left_out_as_asked_the_answer_says_how_many_rows_were(engine, told):
    known = with_terms((word_of("Room type", ["dorm"]), told))
    reply = [{"term": "Room type 'dorm'", "meaning": told}]
    found = PATHS[engine](known, answered=reply)
    assert found.status == "answered" and found.engine == engine
    assert [r[-1] for r in found.rows] in (["8", "3"], ["8.0", "3.0"])
    [said] = [n for n in found.notes if n.code == "figure.values_unnumbered"]
    assert said.params == {"column": "Room type", "values": "'dorm'", "rows": "3", "of": "7"}


@pytest.mark.parametrize("engine", sorted(PATHS))
def test_with_the_number_given_every_row_is_counted_and_nothing_is_said(engine):
    known = with_terms((word_of("Room type", ["dorm"]), "0.5"))
    reply = [{"term": "Room type 'dorm'", "meaning": "0.5"}]
    if engine == "queryspec":
        with_dorm = {**FIGURE, "right": mapped(**THREE, dorm=0.5)}
        found = by_spec(known, by_city(with_dorm), answered=reply)
    else:
        found = PATHS[engine](known, DIRECT.replace(" END", " WHEN 'dorm' THEN 0.5 END"), reply)
    assert found.status == "answered", (found.status, found.message, found.fallthrough)
    assert [float(r[-1]) for r in found.rows] == [10.0, 6.0]
    assert not [n for n in found.notes if "unnumbered" in n.code or "mapping" in n.code]


def test_a_definition_held_is_asked_of_once_and_computed_with_the_reply():
    known, of = holding(FIGURE)
    found = by_spec(known, by_city({"definition": of}))
    assert found.status == "needs_clarification"
    assert found.clarification.term == "Room type 'dorm'"
    known, of = holding(FIGURE, ("Room type 'dorm'", "0.5"))
    reply = [{"term": "Room type 'dorm'", "meaning": "0.5"}]
    engine = Scripted(by_city({"definition": of}))
    found = by_spec(known, answered=reply, engine=engine)
    assert found.status == "answered" and len(engine.asked) == 1
    assert [float(r[-1]) for r in found.rows] == [10.0, 6.0]
    # Said as applied, the definition and the number the person gave the value.
    applied = [n.params["term"] for n in found.notes if n.code == "held.applied"]
    assert "Room type 'dorm'" in applied


def test_a_number_given_to_a_value_is_no_number_of_nobodys():
    """The reply alone says neither the value nor its column: said with both, it is given."""
    known = with_terms((word_of("Room type", ["dorm"]), "7"), ("room points", SHEET))
    sql = DIRECT.replace(" END", " WHEN 'dorm' THEN {} END")
    with told_with([], ["Room points by city"]):
        assert told_unsourced(in_hand(known), sql.format(7), known) == []
        assert told_unsourced(in_hand(known), sql.format(9), known) != []


def test_a_spec_that_leaves_the_number_given_out_is_sent_back_for_it():
    """One by the definition holds it; one written by hand is told of the number and its value."""
    known, of = holding(FIGURE, ("Room type 'dorm'", "0.5"))
    by_its_id = QuerySpec.model_validate(by_city({"definition": of}))
    by_hand = QuerySpec.model_validate(by_city(FIGURE))
    with told_with([{"term": "Room type 'dorm'", "meaning": "0.5"}], ["Room points by city"]):
        assert spec_unheld(known, placed(by_its_id, held_in(known)).spec) == []
        [left] = spec_unheld(known, by_hand)
    assert (left.term, left.missing) == ("Room type 'dorm'", "0.5")


def test_no_model_is_asked_and_nothing_counted_for_an_answer_with_no_scale():
    executed: list[str] = []
    plain = "SELECT s.city_cd, SUM(s.nights) FROM inn.stays AS s GROUP BY s.city_cd"
    assert unnumbered(KNOWN, plain, ran(executed)) == (None, [])
    assert executed == []


# A number the question itself gives the value.

BESIDE = {
    "en": "Room points by city, with dorm as 0.5?",
    "ko": "dorm은 0.5로 쳐서 도시별 객실 점수는?",
    "ja": "dormを0.5として、都市ごとの部屋ポイントは?",
}
WITH_DORM = {**FIGURE, "right": mapped(**THREE, dorm=0.5)}


def points(found) -> list[float]:
    assert found.status == "answered", (found.status, found.message, found.fallthrough)
    return [float(r[-1]) for r in found.rows]


@pytest.mark.parametrize("language", sorted(BESIDE))
def test_a_number_the_question_gives_the_value_is_the_definition_s_as_its_writer_wrote_it(
    language,
):
    """2026-12-27: "with store as 3" was asked back for the number it gives, or refused where
    the definition was written out with it."""
    asked_ = BESIDE[language]
    known, of = holding(FIGURE)
    for figure in (
        WITH_DORM,
        {"op": "*", "left": FIGURE["left"], "right": cased(THREE | {"dorm": 0.5})},
    ):
        engine = Scripted(by_city(figure))
        found = by_spec(known, engine=engine, asked=asked_)
        assert points(found) == [10.0, 6.0] and len(engine.asked) == 1
        # The definition with the person's number, said as theirs.
        assert found.spec.measures[0].expression.held.startswith(f"{of}@")
        said = {
            n.params["term"]: n.params["words"] for n in found.notes if n.code == "held.applied"
        }
        assert "0.5" in said["Room type 'dorm'"]
    # Referred to without it, its writer is told once: it writes it out, or the person is asked.
    by_id = by_city({"definition": of})
    engine = Scripted(by_id, by_city(WITH_DORM))
    assert points(by_spec(known, engine=engine, asked=asked_)) == [10.0, 6.0]
    assert "질문은 'dorm'을(를) 수(0.5)와 함께 말했습니다" in str(engine.asked[1].failed[1])
    engine = Scripted(by_id)
    found = by_spec(known, engine=engine, asked=asked_)
    assert found.status == "needs_clarification" and len(engine.asked) == 2
    assert found.clarification.term == "Room type 'dorm'"
    # The question after it keeps the number, by the definition's id.
    first = by_spec(known, by_city(WITH_DORM), asked=asked_).spec
    before = PreviousAnswer(question=asked_, engine="queryspec", sql="SELECT 1", spec=first)
    engine = Scripted(by_id | {"edits_previous": True})
    with following(before):
        found = by_spec(known, engine=engine, asked="?", history=[{"question": asked_}])
    assert points(found) == [10.0, 6.0] and len(engine.asked) == 1
    assert "held.changed" not in [n.code for n in found.notes]


def cased(numbers_: dict[str, float]) -> dict:
    """A scale written as conditions."""
    branches = [
        {
            "when": {"table": "inn.stays", "column": "room", "op": "=", "value": value},
            "then": {"number": number},
        }
        for value, number in numbers_.items()
    ]
    return {"case": {"branches": branches, "otherwise": None}}


def test_a_number_of_something_else_beside_the_value_is_never_filled_in():
    """ "The points of dorm in 2 cities": only its writer reads whose number it is."""
    known, of = holding(FIGURE)
    engine = Scripted(by_city({"definition": of}))
    found = by_spec(known, engine=engine, asked="Room points of dorm in the 2 cities?")
    assert found.status == "needs_clarification"
    # Another value beside it, no number, a value that has one: nothing is told of.
    for asked_ in ("dorm and suite at 2, by city", "Points of dorm by city", "suite at 2"):
        engine = Scripted(by_city({"definition": of}))
        by_spec(known, engine=engine, asked=asked_)
        assert len(engine.asked) == 1, asked_
    # Nor of a scale that has a number for every other value.
    every = {**FIGURE, "right": {"mapped": {**mapped(**THREE)["mapped"], "otherwise": 1}}}
    known, of = holding(every)
    engine = Scripted(by_city({"definition": of}))
    assert points(by_spec(known, engine=engine, asked="dorm at 0.5")) == [12.0, 10.0]
    assert len(engine.asked) == 1


def test_a_number_the_question_gives_is_said_in_the_words_that_give_it():
    known, _ = holding(FIGURE)
    found = by_spec(known, by_city(WITH_DORM), asked="What of dorm? Count dorm as 0.5.")
    said = [n.params["words"] for n in found.notes if n.code == "held.applied"]
    assert "Count dorm as 0.5." in said
    # Kept as it was, whoever runs it again.
    again = by_spec(known, engine=ReplayEngine(found.spec), asked="Count dorm as 0.5.")
    assert points(again) == points(found) == [10.0, 6.0]
    assert "held.changed" not in [n.code for n in again.notes]


def test_a_scale_completed_is_the_one_its_writer_wrote_whole():
    known, of = holding(FIGURE)
    with told_with([], ["dorm at 0.5"]):
        for wrote, whole in (
            (WITH_DORM, True),
            ({**FIGURE, "right": mapped(dorm=0.5, suite=3)}, False),
            ({**FIGURE, "right": mapped(suite=5, twin=2, single=1, dorm=0.5)}, False),
            ({**FIGURE, "right": mapped(**THREE, dorm=0.7)}, False),  # no one's number
        ):
            spec = QuerySpec.model_validate(by_city(wrote))
            read = value_gaps.with_said(held_in(known), [None, spec], known)[of]
            assert (read != held_in(known)[of]) is whole, wrote
    # Said by no one, it is nobody's.
    with told_with([], ["dorm?"]):
        spec = QuerySpec.model_validate(by_city(WITH_DORM))
        assert value_gaps.with_said(held_in(known), [spec], known) == held_in(known)
