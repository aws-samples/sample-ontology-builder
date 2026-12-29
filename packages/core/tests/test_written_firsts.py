"""The first or the last of a thing's dates held against a day, as a calculation written in SQL says
it (core.query.written_firsts): it keeps the things the SQL keeps where DuckDB runs it by itself,
those of no date and of no row among them, and is told by the rows a thing has. Held against what is
no one day for every thing, it is not read as something near it. Synthetic data."""

from datetime import date, timedelta
from itertools import product

import pytest
from figure_sql import held_to_words
from test_query_semantics import _ran, column, join, loaded, snapshot, table
from test_written_months import (
    ASKED_ON,
    HELPERS,
    KNOWN,
    counted,
    database,
    named,
    on,
    read,
    rows_about,
)

from core.knowledge.document_definitions import DocumentDefinition
from core.query import document_calculation as dc
from core.query.document_things import _rows_in
from core.query.plan import compile_plan
from core.query.spec import ConditionTree, Dimension, Measure, QuerySpec, RowsIn
from core.query.written_sql import NotComputed, NotRead, Reader

AMONG = [
    "MIN(chores.begun_on)",
    "MAX(chores.begun_on)",
    "MIN(DATE(chores.done_at))",
    "MAX(chores.begun_on) FILTER (WHERE chores.kind = 'darning')",
    "MIN(CASE WHEN chores.kind = 'darning' THEN chores.begun_on END)",
    "DATE(MIN(chores.done_at))",
    "MIN(CASE WHEN chores.kind = 'darning' THEN chores.begun_on END) "
    "FILTER (WHERE chores.due_on > chores.begun_on)",
]
FAR = (
    "CURRENT_DATE - INTERVAL '24' MONTH",
    "CURRENT_DATE - INTERVAL '12' MONTH",
    "CURRENT_DATE + INTERVAL '2' MONTH",
)
AGAINST = [
    *(f"{{}} {sign} {day}" for sign, day in product((">", ">=", "<", "<="), FAR)),
    *(f"{day} {sign} {{}}" for sign, day in product((">", "<="), FAR)),
    "{} BETWEEN CURRENT_DATE - INTERVAL '26' MONTH AND CURRENT_DATE - INTERVAL '25' MONTH",
    "{} NOT BETWEEN CURRENT_DATE - INTERVAL '26' MONTH AND CURRENT_DATE - INTERVAL '25' MONTH",
    "NOT ({} >= CURRENT_DATE - INTERVAL '790' DAY)",
    "NOT (NOT ({} >= CURRENT_DATE - INTERVAL '790' DAY))",
    "DATE_DIFF('day', {}, CURRENT_DATE) > 360",
    "DATE_DIFF('month', {}, CURRENT_DATE) <= 14",
    "780 <= DATE_DIFF('day', {}, CURRENT_DATE)",
    "DATE_DIFF('month', CURRENT_DATE, {}) >= 2",
    "CURRENT_DATE - {} >= INTERVAL '780' DAY",
    "{} + INTERVAL '780' DAY < CURRENT_DATE",
    "DATE_ADD('day', 780, {}) >= CURRENT_DATE",
    "{} >= DATE '2026-03-01'",
    "200 - DATE_DIFF('day', {}, CURRENT_DATE) < -580",
    # Beside what is said of the thing itself, one of the two enough, or not both.
    "{} >= CURRENT_DATE - INTERVAL '12' MONTH OR helpers.helper_id = 'h4'",
    "NOT ({} >= CURRENT_DATE - INTERVAL '24' MONTH AND helpers.helper_id = 'h0')",
]


def helpers_kept(
    asked_on: str,
    kept: list[RowsIn] | None,
    tree: ConditionTree | None = None,
    view=KNOWN,
    rows=None,
) -> set[str]:
    """The helpers rows elsewhere keep, as the engine runs the question."""
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="home.helpers", aggregation="count", label="n")],
        dimensions=[Dimension(table="home.helpers", column="helper_id", label="helper")],
        rows_in=kept or [],
        filters=[] if tree is None else [tree],
    )
    planned = compile_plan(view, spec, today_is=date.fromisoformat(asked_on))
    return {helper for helper, *_ in _ran(rows or database(asked_on), planned.sql)}


@pytest.mark.parametrize("asked_on", ASKED_ON[::2])
@pytest.mark.parametrize("dates", AMONG)
def test_the_first_and_the_last_of_a_thing_s_dates_keep_the_things_the_sql_keeps(asked_on, dates):
    each = f"EACH(chores.helper_id, {dates})"
    alone = (
        f"(SELECT {dates} FROM home.chores AS chores WHERE chores.helper_id = helpers.helper_id)"
    )
    said = ", ".join(on(asked_on, form).format(alone) for form in AGAINST)
    found = _ran(database(asked_on), f"SELECT helper_id, {said} FROM home.helpers AS helpers")
    kept = set()
    for n, form in enumerate(AGAINST, 1):
        own, limits = Reader(KNOWN).things(form.format(each))
        rows = [_rows_in(KNOWN, limit, "home.helpers") for limit in limits]
        assert None not in rows
        tree = None if own is None else dc.in_place(own, rows)
        one = helpers_kept(asked_on, None if tree else rows, tree)
        assert one == {row[0] for row in found if row[n]}, form
        # What of it is asked about is told as its writer wrote it.
        assert len({limit.of.sql for limit in limits}) == 1 and "COUNT" not in limits[0].of.sql
        kept.add(frozenset(one))
    assert len(kept) > 3


# A day written as text, whose form was not measured.
SCRIBBLES = table(
    "home.scribbles",
    [
        column("scribble_id", "string", "identifier"),
        column("helper_id", "string", "identifier"),
        column("scribbled_on", "string", "time"),
    ],
    key_columns=["scribble_id"],
    key_verified=True,
)
SAID = {
    "h0": ["2026-01-05", "", "2026-03-05"],
    "h1": ["2026-01-05"],
    "h2": ["2026-03-05", "?"],
    "h3": [""],
    "h4": ["?", None],
}


@pytest.mark.parametrize(
    ("dates", "sign", "kept"),
    [
        ("MIN(scribbles.scribbled_on)", ">=", {"h2"}),
        ("MIN(scribbles.scribbled_on)", "<", {"h0", "h1"}),
        ("MAX(DATE(scribbles.scribbled_on))", ">=", {"h0", "h2"}),
        ("DATE(MAX(scribbles.scribbled_on))", "<", {"h1"}),
    ],
)
def test_a_text_that_is_no_day_is_no_day_of_a_thing(dates, sign, kept):
    known = snapshot(
        [HELPERS, SCRIBBLES],
        [
            join("home.scribbles", "home.helpers", ("helper_id", "helper_id")).model_copy(
                update={"parent_unique": True, "coverage": 1.0}
            )
        ],
    )
    written = [(f"{who}{n}", who, day) for who, days in SAID.items() for n, day in enumerate(days)]
    rows = loaded(known, {"home.scribbles": written, "home.helpers": [(x, None) for x in SAID]})
    _, limits = Reader(known).things(f"EACH(scribbles.helper_id, {dates}) {sign} DATE '2026-03-01'")
    those = [_rows_in(known, limit, "home.helpers") for limit in limits]
    assert helpers_kept("2026-05-31", those, view=known, rows=rows) == kept


@pytest.mark.parametrize("sign", ["<", ">="])
def test_the_words_that_have_every_day_of_a_thing_count_stay_with_it(sign):
    each = "EACH(chores.helper_id, MAX(chores.begun_on), 'in all their days')"
    _, limits = Reader(KNOWN).things(f"{each} {sign} CURRENT_DATE - INTERVAL '12' MONTH")
    assert limits and {limit.of.ever for limit in limits} == {"in all their days"}


@pytest.mark.parametrize(
    "written",
    [
        # Against a day of the thing's own, another thing's number, or one day alone.
        "EACH(chores.helper_id, MIN(chores.begun_on)) >= helpers.since",
        "EACH(chores.helper_id, MIN(chores.begun_on)) >= CURRENT_DATE - INTERVAL '1' DAY "
        "* chores.helper_id",
        "EACH(chores.helper_id, MIN(chores.begun_on)) = CURRENT_DATE",
        "EACH(chores.helper_id, MIN(chores.begun_on)) <> CURRENT_DATE",
        "EACH(chores.helper_id, MAX(chores.begun_on)) "
        "> EACH(chores.helper_id, MIN(chores.due_on)) + INTERVAL '3' MONTH",
        "EACH(chores.helper_id, MAX_BY(chores.begun_on, chores.due_on)) >= CURRENT_DATE",
        "2 * DATE_DIFF('day', EACH(chores.helper_id, MIN(chores.begun_on)), CURRENT_DATE) > 80",
    ],
)
def test_a_first_day_held_against_what_is_no_one_day_is_not_read(written):
    with pytest.raises((NotComputed, NotRead)):
        Reader(KNOWN).things(written)


# ---- held to a document's words ---

NEW = {
    "en": ("New helper", "A helper is new whose first chore was begun in the last 70 days."),
    "ko": ("새 도우미", "첫 집안일을 최근 70일 안에 시작한 도우미를 새 도우미라고 한다."),
    "ja": ("新しい世話人", "最初の家事をここ70日以内に始めた世話人を新しい世話人という。"),
}


@pytest.mark.parametrize("language", NEW)
def test_a_thing_new_by_its_first_day_is_held(language):
    view, (word, said) = named(language), NEW[language]
    first = "EACH(chores.helper_id, MIN(chores.begun_on))"
    d = read(
        word, said, view, kind="condition", condition=f"{first} >= CURRENT_DATE - INTERVAL '70' DAY"
    )
    assert (d.table, d.condition, len(d.rows_in)) == ("home.helpers", None, 2)
    assert [r.present for r in d.rows_in] == [True, False]
    begun: dict[str, date] = {}
    for _, helper, day, *_ in rows_about("2026-05-31")["home.chores"]:
        if helper is not None and day is not None:
            begun[helper] = min(day, begun.get(helper, day))
    late = date.fromisoformat("2026-05-31") - timedelta(days=70)
    assert counted(d, view, "2026-05-31") == sum(x >= late for x in begun.values())
    # Told by the days since then, it is one reading with it.
    since = f"DATE_DIFF('day', {first}, CURRENT_DATE) <= 70"
    assert dc.alike(view, d, read(word, said, view, kind="condition", condition=since))
    # Another number of days than the words write is none of theirs.
    other = {"kind": "condition", "condition": f"{first} >= CURRENT_DATE - INTERVAL '40' DAY"}
    whole = DocumentDefinition(word=word, meaning=said, document_id="d1", quotes=[said])
    faults = held_to_words(view, whole, (), other)
    assert {f.code for f in faults} == {"number_invented", "number_unused"}
