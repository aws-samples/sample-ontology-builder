"""A definition its document counts rows by from a day on, in an answer from its question to its
figure (core.query.in_force, core.query.in_force_sql): asked about once where a spec computes it,
said beside the figure where SQL a model or Ontop wrote does, and neither where no row read is from
before the day or the person said how they are counted. A made-up kennel; no model is asked."""

from typing import Any

import pytest
from test_in_force import DAY, RATIO, SMALL, Ran, given, of, stays, told, whole
from test_query import FakeModel
from test_query_semantics import TODAY, column, on_duck, snapshot, table
from test_value_gaps import NoModel, Scripted

from core.query import in_force
from core.query.answer import answer
from core.query.asked_words import READER
from core.query.direct import answer_directly
from core.query.held import HeldDefinition
from core.query.in_force_sql import said_before
from core.query.path import Path, PathAnswer

LOAD = whole()
WALKED = "FROM kennel.walks AS w JOIN kennel.stays AS s ON s.stay_id = w.stay_id"
BY_SIZE = (
    f'SELECT s.size AS "size", SUM(w.minutes) AS "load" {WALKED} '
    "WHERE w.minutes >= 10 GROUP BY s.size ORDER BY 1"
)
SINCE_THEN = BY_SIZE.replace(" GROUP", f" AND s.left_on >= DATE '{DAY}' GROUP")
OF_SIZE = {"table": "kennel.stays", "column": "size", "label": "size"}
SPEC = {
    "answerable": True,
    "measures": [{"definition": LOAD.id, "label": "load"}],
    "dimensions": [OF_SIZE],
}
ASKED = "Walk load by size"


def by_spec(known, *, sql="", spec=None, answered=()):
    return answer(
        ASKED, known, client=NoModel(), model_id="m", engine=Scripted(spec or SPEC),
        run_sql=Ran(known), today=TODAY, answered=list(answered), check=False, later=(),
    )  # fmt: skip


def _by_later(known, answered, path: Path, run_sql: Ran):
    cannot = FakeModel({"answerable": False, "unsupported": "x", "reason": "x"})
    return answer(
        ASKED, known, client=cannot, model_id="m", run_sql=run_sql, today=TODAY,
        answered=list(answered), later=[path],
    )  # fmt: skip


def by_direct(known, *, sql=BY_SIZE, spec=None, answered=(), sent: list | None = None):
    writer = FakeModel({"answerable": True, "sql": sql, "reason": "r", "told_parts": []})
    run_sql = Ran(known)

    def wrote(question, shot, _path):
        found = answer_directly(
            question, shot, client=writer, model_id="m", run_sql=run_sql, today=TODAY
        )
        if sent is not None:
            sent.extend(writer.calls)
        return found

    return _by_later(known, answered, Path(engine="direct", run=wrote), run_sql)


def by_ontop(known, *, sql=BY_SIZE, spec=None, answered=()):
    run_sql = Ran(known)

    def wrote(_question, _snapshot, _path):
        rows = run_sql("kennel.walks", sql).rows
        return PathAnswer(
            status="answered", sql=sql, columns=["size", "load"],
            column_types=["string", "double"], rows=rows,
        )  # fmt: skip

    return _by_later(known, answered, Path(engine="ontop", run=wrote), run_sql)


PATHS = {"queryspec": by_spec, "direct": by_direct, "ontop": by_ontop}
WROTE = ("direct", "ontop")


def figures(found) -> dict[str, float]:
    assert found.status == "answered", (found.status, found.message, found.fallthrough)
    return {row[0]: float(row[-1]) for row in found.rows}


def said(found) -> list[dict[str, Any]]:
    return [n.params for n in found.notes if n.code == "figure.definition_before_day"]


OF_ALL = {"L": 80.0, "S": 55.0}
SINCE = {"L": 20.0, "S": 15.0}
BEFORE = {"word": "Walk load", "name": "Last day", "day": DAY, "rows": "1", "of": "4"}


def test_an_answer_computed_by_it_asks_how_the_rows_before_the_day_are_counted():
    found = by_spec(given(LOAD))
    assert found.status == "needs_clarification" and found.engine == "queryspec"
    asked = found.clarification
    assert asked.term == f"Last day < {DAY}" and asked.kind == "value"
    assert "1 of the 4 rows" in asked.question and found.message == asked.question
    # What was computed is kept as why it is asked, and none of it is shown.
    last = found.fallthrough[-1]
    assert (last.engine, last.kind) == ("queryspec", "definition.before_day") and last.sql
    assert found.rows == [] and found.sql == "" and found.notes == []


@pytest.mark.parametrize("engine", WROTE)
def test_one_of_sql_written_otherwise_is_given_with_what_is_said_of_them(engine):
    found = PATHS[engine](given(LOAD))
    assert figures(found) == OF_ALL and found.engine == engine
    assert said(found) == [BEFORE]


def meaning(way: str) -> str:
    return in_force._SAID[f"{way}_meant"]["en"].format(name="Last day", day=DAY)


def replied(way: str):
    """The knowledge and the answers of a conversation in which it was asked and replied to."""
    reply = told(meaning(way))
    known = given(LOAD)
    known = known.model_copy(update={"terms": [*known.terms, reply]})
    return known, [{"term": reply.term, "meaning": reply.meaning}]


@pytest.mark.parametrize("engine", sorted(PATHS))
@pytest.mark.parametrize(
    ("way", "sql", "comes_to"),
    [("before_day_out", SINCE_THEN, SINCE), ("before_day_same", BY_SIZE, OF_ALL)],
)
def test_once_told_it_is_counted_so_and_neither_asked_nor_said_again(engine, way, sql, comes_to):
    known, answers = replied(way)
    found = PATHS[engine](known, sql=sql, answered=answers)
    assert figures(found) == comes_to and said(found) == []
    applied = {n.params["term"]: n.params["words"] for n in found.notes if n.code == "held.applied"}
    if engine == "queryspec":  # whose it is, said beside
        assert applied[f"Last day < {DAY}"] == meaning(way)


@pytest.mark.parametrize("way", ["before_day_out", "before_day_same"])
def test_sql_that_counts_them_as_told_is_not_sent_back_for_the_day(way):
    known, answers = replied(way)
    sql = SINCE_THEN if way == "before_day_out" else BY_SIZE
    found = by_direct(known, sql=sql, answered=answers, sent=(sent := []))
    assert found.status == "answered" and len(sent) == 1
    assert [n.code for n in found.notes if n.code.startswith("told.")] == []


@pytest.mark.parametrize("engine", sorted(PATHS))
def test_a_question_that_reads_no_row_from_before_is_answered_and_nothing_is_said(engine):
    large = {**SPEC, "filters": [of("size", "=", "L")]}
    sql = BY_SIZE.replace(" GROUP", " AND s.size = 'L' GROUP")
    found = PATHS[engine](given(LOAD), sql=sql, spec=large)
    assert figures(found) == {"L": 80.0} and said(found) == []


# ---- the rows SQL written otherwise reads -------------------------------------------------


def noted(sql: str, *definitions: HeldDefinition, ran: Ran | None = None) -> list[tuple]:
    """What is said of the rows `sql` reads from before the day: of which word, how many of how
    many."""
    ran = ran or Ran()
    found = said_before(given(*(definitions or (LOAD,)), view=ran.view), sql, ran, 100)
    assert all(n.code == "figure.definition_before_day" for n in found)
    return [(n.params["word"], n.params["rows"], n.params["of"]) for n in found]


ROWS_OF = "SELECT w.minutes, s.size, s.left_on, w.stay_id"
LONG = "WHERE w.minutes >= 10"


@pytest.mark.parametrize(
    ("sql", "rows"),
    [
        (f"SELECT SUM(w.minutes) {WALKED}", (2, 5)),
        (f"SELECT SUM(w.minutes) {WALKED} {LONG}", (1, 4)),
        (f"SELECT w.minutes, s.size {WALKED} {LONG}", (1, 4)),
        # Through the queries that only pass the rows on, whatever each keeps of them.
        (f"WITH r AS ({ROWS_OF} {WALKED} {LONG}) SELECT SUM(minutes) FROM r GROUP BY size", (1, 4)),
        (f"WITH r AS ({ROWS_OF} {WALKED}) SELECT SUM(minutes) FROM r WHERE minutes >= 10", (1, 4)),
        (
            f"WITH r AS (SELECT w.minutes, s.size {WALKED}), q AS (SELECT * FROM r "
            "WHERE size = 'S') SELECT SUM(minutes) FROM q WHERE minutes >= 10",
            (1, 2),
        ),
        (f"SELECT SUM(r.minutes) FROM ({ROWS_OF} {WALKED}) AS r", (2, 5)),
        # A date of the same name in a query that reads it by another.
        (
            f"WITH r AS (SELECT w.minutes, s.left_on AS ended {WALKED}) "
            "SELECT DATE_TRUNC('month', ended), SUM(minutes) FROM r GROUP BY 1",
            (2, 5),
        ),
        # Its other table read by a query of its own.
        (
            "WITH l AS (SELECT stay_id, SUM(minutes) AS m FROM kennel.walks WHERE minutes >= 10 "
            "GROUP BY stay_id) SELECT SUM(l.m) FROM l JOIN kennel.stays AS s "
            "ON s.stay_id = l.stay_id",
            (1, 4),
        ),
        # Every row, then the last of each stay.
        (
            f"WITH r AS (SELECT w.minutes, ROW_NUMBER() OVER (PARTITION BY w.stay_id ORDER BY "
            f"w.minutes) AS n {WALKED}) SELECT SUM(minutes) FROM r WHERE n = 1",
            (1, 4),
        ),
        (f"SELECT DISTINCT w.minutes {WALKED}", (2, 5)),
        # Where one row is made of several, not after it.
        (
            f"WITH r AS (SELECT w.minutes, s.size {WALKED} GROUP BY w.minutes, s.size) "
            "SELECT SUM(minutes) FROM r",
            (2, 5),
        ),
        (
            f"WITH r AS (SELECT DISTINCT s.size, w.minutes > 0 AS walked {WALKED}) "
            "SELECT COUNT(*) FROM r",
            (2, 5),
        ),
        (f"SELECT DATE_TRUNC('month', s.left_on), SUM(w.minutes) {WALKED} GROUP BY 1", (2, 5)),
        (f"SELECT s.size, SUM(w.minutes) {WALKED} GROUP BY 1 ORDER BY 2 DESC LIMIT 1", (2, 5)),
    ],
)  # fmt: skip
def test_the_rows_it_computes_with_are_counted_where_it_computes(sql, rows):
    ran = Ran()
    assert noted(sql, ran=ran) == [("Walk load", *map(str, rows))]
    [(of_table, _, limit)] = ran.sent
    assert (of_table, limit) == ("kennel.stays", {"max_scanned_bytes": 100})


FROM_THEN = f"s.left_on >= DATE '{DAY}'"


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT SUM(w.minutes) {WALKED} WHERE {FROM_THEN}",
        f"SELECT SUM(w.minutes) {WALKED} AND {FROM_THEN}",
        f"WITH r AS ({ROWS_OF} {WALKED}) SELECT SUM(minutes) FROM r WHERE left_on >= DATE '{DAY}'",
        f"WITH r AS (SELECT w.minutes, YEAR(s.left_on) * 100 + MONTH(s.left_on) AS m {WALKED}) "
        "SELECT SUM(minutes) FROM r WHERE m >= 203105",
    ],
)
def test_nothing_is_said_where_the_rows_it_keeps_are_all_from_the_day_on(sql):
    ran = Ran()
    assert noted(sql, ran=ran) == [] and len(ran.sent) == 1


@pytest.mark.parametrize(
    "sql",
    [
        # It says itself how they are counted: in the figure, or once it is computed.
        f"SELECT SUM(CASE WHEN {FROM_THEN} THEN w.minutes END) {WALKED}",
        f"SELECT SUM(w.minutes) FILTER (WHERE {FROM_THEN}) {WALKED}",
        f"SELECT SUM(IF({FROM_THEN}, w.minutes, 0)) {WALKED}",
        f"SELECT COUNT_IF({FROM_THEN} AND w.minutes >= 10) {WALKED}",
        f"SELECT CASE YEAR(s.left_on) WHEN 2031 THEN 'a' END, SUM(w.minutes) {WALKED} GROUP BY 1",
        f"SELECT {FROM_THEN}, SUM(w.minutes) {WALKED} GROUP BY {FROM_THEN}",
        f"SELECT SUM(w.minutes) {WALKED} GROUP BY {FROM_THEN}",
        f"SELECT SUM(IF(STARTS_WITH(DATE_FORMAT(s.left_on, '%Y'), '2031'), w.minutes, 0)) {WALKED}",
        f"SELECT SUM(w.minutes) {WALKED} GROUP BY s.size HAVING MIN(s.left_on) >= DATE '{DAY}'",
        f"SELECT MAX_BY(w.minutes, s.left_on) {WALKED}",
        f"WITH r AS (SELECT CASE WHEN {FROM_THEN} THEN w.minutes END AS m {WALKED}) "
        "SELECT SUM(m) FROM r",
        f"WITH r AS (SELECT s.left_on, SUM(w.minutes) AS m {WALKED} GROUP BY s.left_on) "
        f"SELECT SUM(m) FROM r WHERE left_on >= DATE '{DAY}'",
        f"WITH r AS (SELECT s.left_on, SUM(w.minutes) AS m {WALKED} GROUP BY s.left_on) "
        f"SELECT SUM(CASE WHEN left_on >= DATE '{DAY}' THEN m END) FROM r",
        f"WITH r AS (SELECT s.left_on, SUM(w.minutes) AS m {WALKED} GROUP BY s.left_on), "
        f"d AS (SELECT DATE '{DAY}' AS day) SELECT SUM(m) FROM r JOIN d ON r.left_on >= d.day",
        # Read twice, in another query's condition, or in none this reads.
        f"WITH r AS ({ROWS_OF} {WALKED}) SELECT SUM(a.minutes) FROM r AS a JOIN r AS b "
        "ON a.stay_id = b.stay_id",
        f"SELECT SUM(w.minutes) {WALKED} UNION ALL SELECT SUM(w.minutes) {WALKED}",
        "SELECT SUM(w.minutes) FROM kennel.walks AS w WHERE w.stay_id IN "
        "(SELECT s.stay_id FROM kennel.stays AS s WHERE s.size = 'S')",
        "SELECT SUM(w.minutes) FROM kennel.walks AS w",
        "SELECT SUM(w.minutes FROM",
        # Nothing it is computed from is read.
        "SELECT COUNT(*) FROM kennel.stays AS s",
        "SELECT SUM(s.fee) FROM kennel.stays AS s",
        "SELECT COUNT(w.walk_id) FROM kennel.stays AS s JOIN kennel.walks AS w "
        "ON s.stay_id = w.stay_id",
    ],
)
def test_nothing_is_counted_where_the_rows_are_not_told_or_it_reads_none_of_it(sql):
    ran = Ran()
    assert noted(sql, ran=ran) == [] and ran.sent == []


def test_what_was_not_told_to_be_of_a_definition_of_the_question_is_not_said():
    plain = LOAD.model_copy(update={"since": None})
    assert noted(BY_SIZE, plain) == []
    assert noted(BY_SIZE, ran=(failing := Ran(fails=True))) == [] and len(failing.sent) == 1
    assert said_before(given(LOAD), BY_SIZE, None, 100) == []


def test_it_is_told_by_the_first_definition_of_the_day_whose_columns_are_read():
    fees = stays("measures", measures=RATIO)
    small = "SELECT COUNT(*) FROM kennel.stays AS s WHERE s.size = 'S'"
    assert noted(BY_SIZE, fees, LOAD) == [("Walk load", "1", "4")]
    assert noted(small, fees, LOAD, SMALL) == [("Tip", "1", "2")]
    # Once for a day, by whichever is said first; and a class of a definition is not it.
    assert noted(BY_SIZE, LOAD, SMALL) == [("Walk load", "1", "4")]
    sizes = [{"label": n, "when": of(n, "<", "25")} for n in ("fee", "tip")]
    classes = stays("classes", labels={"branches": sizes})
    assert noted("SELECT COUNT(*) FROM kennel.stays AS s WHERE s.fee < 40", classes) == []
    assert noted("SELECT SUM(s.fee + s.tip) FROM kennel.stays AS s", classes) == [("Tip", "1", "4")]
    # Another day of the same date is another's to say.
    later = LOAD.model_copy(update={"since": LOAD.since.model_copy(deep=True), "term": "Late"})
    later.since.rows.value = "2031-06-01"
    assert noted(BY_SIZE, LOAD, later.model_copy(update={"id": "doc:0000late"})) == [
        ("Walk load", "1", "4"), ("Late", "3", "4"),
    ]  # fmt: skip


def test_an_answer_of_sql_is_told_of_within_what_it_read():
    asked, told_of = in_force.rows_before(given(LOAD), None, BY_SIZE, ran := Ran(), 100)
    assert asked is None and [n.params for n in told_of] == [BEFORE]
    assert [limit for *_, limit in ran.sent] == [{"max_scanned_bytes": 100}]


def test_of_several_places_the_one_that_reads_the_most_from_before_is_said_of():
    """The walks of each year of two, and the first three of more."""

    def of_size(name: str, size: str) -> str:
        return f"{name} AS (SELECT SUM(w.minutes) AS n {WALKED} WHERE s.size = '{size}')"

    both = f"WITH {of_size('a', 'L')}, {of_size('b', 'S')} SELECT a.n, b.n FROM a CROSS JOIN b"
    ran = Ran()
    assert noted(both, ran=ran) == [("Walk load", "2", "3")] and len(ran.sent) == 2
    names = ["a", "b", "c", "d"]
    four = ", ".join(of_size(n, "L" if n != "d" else "S") for n in names)
    joined = " CROSS JOIN ".join(names)
    assert noted(f"WITH {four} SELECT a.n FROM {joined}", ran=(ran := Ran())) == []
    assert len(ran.sent) == 3


def test_a_date_inside_a_json_text_is_told_by_the_field_it_is():
    from core.knowledge.model import JsonField

    fields = [JsonField(path=["ended"], kind="text", seen=2)]
    card = column("detail", "string", "dimension", label="Card", json_fields=fields)
    key, fee_ = column("card_id", "string", "identifier"), column("fee", "double", "measure")
    view = snapshot([table("kennel.cards", [key, fee_, card])])
    rows = [
        ("c1", 1.0, '{"ended": "2031-04-20"}'),
        ("c2", 2.0, '{"ended": "2031-05-20"}'),
        ("c3", 4.0, "{}"),
    ]
    ran = Ran(view)
    ran.over = on_duck(view, {"kennel.cards": rows})
    fee = {"aggregation": "sum", "table": "kennel.cards", "column": "fee", "label": "fee"}
    rows_ = {"table": "kennel.cards", "column": "detail.ended", "op": ">=", "value": DAY}
    since = {"rows": rows_, "says": "From 1 May 2031."}
    fees = stays("measures", "Fees", table="kennel.cards", measures=[fee], since=since)
    found = said_before(given(fees, view=view), "SELECT SUM(c.fee) FROM kennel.cards AS c", ran, 9)
    assert [n.params for n in found] == [
        {"word": "Fees", "name": "Card: ended", "day": DAY, "rows": "1", "of": "3"}
    ]


def test_a_part_of_a_date_is_read_where_the_date_is():
    early = {"filters": [of("began_at.hour_of_day", "<", "12", "kennel.walks")], "label": "early"}
    total = {"aggregation": "sum", "table": "kennel.walks", "column": "minutes", **early}
    d = stays("measures", "Early load", table="kennel.walks", measures=[total])
    by_the_clock = f"SELECT SUM(w.minutes) {WALKED} WHERE HOUR(w.began_at) < 12"
    assert noted(by_the_clock, d) == [("Early load", "2", "5")]
    # One that reads no such date computes something else.
    assert noted(f"SELECT SUM(w.minutes) {WALKED}", d) == []


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
def test_what_is_said_is_said_in_each_language(language):
    token = READER.set(language)
    try:
        [found] = said_before(given(LOAD), BY_SIZE, Ran(), 100)
    finally:
        READER.reset(token)
    assert found.params == BEFORE and "Walk load" in found.text and "{" not in found.text
    assert "1행" in found.text and "4행" in found.text
