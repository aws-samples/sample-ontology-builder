"""A date chosen among several a row holds, as one column of its table (definition table
date.chosen): the day a parcel was due is the one it was put off to where it was, and else the one
it was promised for. A period, a month, a condition and an order name it as they name any date.
Compiled and run on DuckDB as Trino runs it. Made-up tables only."""

import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from core.knowledge.chosen_dates import MOST, Chosen, ChosenColumn, among_of, as_named, with_chosen
from core.knowledge.json_columns import own_columns
from core.knowledge.model import FamilyPartition, MetricKnowledge
from core.query.asked_words import READER
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.chosen_dates import chosen_text, with_chosen_of
from core.query.settle import by_sense
from core.query.spec import MOMENTS, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.chosen_generator import chosen_draws
from oracle.engine import differ
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 12, 3)
MAY = {"start": "2026-05-01", "end": "2026-05-31"}
PARCELS = table(
    "d.parcels",
    [
        column("id", "bigint", "identifier"),
        column("depot_id", "bigint", "identifier"),
        column("promised", "timestamp", "time", label="Promised for"),
        column("put_off", "timestamp", "time", label="Put off to"),
        column("came", "timestamp", "time", label="Arrived at"),
        column("booked", "date", "time", label="Booked on"),
        column("noted", "string", "time", label="Noted on", values=["20260430", "20260502"]),
        column("size", "string", "attribute", values=["s", "l"]),
    ],
    key_columns=["id"], key_verified=True, label="Parcels",
)  # fmt: skip
SCANS = table(
    "d.scans",
    [
        column("scan", "bigint", "identifier"),
        column("parcel_id", "bigint", "identifier"),
        column("seen", "date", "time", label="Seen on"),
    ],
    key_columns=["scan"], key_verified=True, label="Scans",
)  # fmt: skip
TO_PARCEL = join("d.scans", "d.parcels", ("parcel_id", "id"))
KNOWN = snapshot([PARCELS, SCANS], [TO_PARCEL])


def at(text: str | None) -> datetime | None:
    return datetime.fromisoformat(f"2026-{text}") if text else None


def parcel(ident, depot, promised, put_off, came, booked, noted, size) -> tuple:
    day = date.fromisoformat(f"2026-{booked}") if booked else None
    return (ident, depot, at(promised), at(put_off), at(came), day, noted, size)


ROWS = {
    "d.parcels": [
        # Due in May by the day it was put off to, else promised for: 1, 3 and 4.
        parcel(1, 7, "04-28 09:00", "05-02 09:00", "05-01 10:00", "04-01", "20260430", "s"),
        parcel(2, 7, "05-20 09:00", "06-01 00:00", "05-31 10:00", "05-09", "20260502", "l"),
        parcel(3, 7, "05-31 23:59", None, "06-02 08:00", "05-02", "20260502", "s"),
        parcel(4, 8, "05-05 12:00", "05-06 12:00", "05-06 12:00", None, None, "s"),
        parcel(5, 8, None, None, "05-06 12:00", "05-03", "20260510", "l"),
    ],
    "d.scans": [
        (10, 1, date(2026, 4, 30)),
        (11, 1, date(2026, 5, 1)),
        (12, 2, date(2026, 5, 9)),
        (13, 3, date(2026, 6, 1)),
        (14, None, date(2026, 5, 4)),
    ],
}
DUE = "first_of(put_off,promised)"
PARCEL = {"table": "d.parcels", "aggregation": "count", "label": "Parcels"}


def on(name: str, table_id: str = "d.parcels", **more) -> dict:
    return {"table": table_id, "column": name, **more}


def asked(**fields) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": [PARCEL], **fields})


def compiled(spec: QuerySpec, known=KNOWN):
    read = by_sense(with_chosen_of(known, spec), spec)
    return compile_plan(known, read.spec, today_is=T, sense_read=read.read)


def rows(spec: QuerySpec, known=KNOWN, held=ROWS) -> list[tuple]:
    made = compiled(spec, known)
    got = _ran(loaded(known, held), made.sql)
    assert differ(known, spec, held).kind == "match"
    return [tuple(map(_plain, r)) for r in got]


def refused(spec: QuerySpec, known=KNOWN) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as error:
        compiled(spec, known)
    return error.value.code, error.value.params


# ======================================================================================
# A column of its table
# ======================================================================================


@pytest.mark.parametrize(
    ("name", "found"),
    [
        (DUE, Chosen("first_of", ("put_off", "promised"))),
        (" first_of ( put_off , promised ) ", Chosen("first_of", ("put_off", "promised"))),
        ("latest_of(a,b,c)", Chosen("latest_of", ("a", "b", "c"))),
        ("first_of(a)", None),
        ("first_of(a,a)", None),
        ("first_of(a,)", None),
        ("any_of(a,b)", None),
        ("first_of(a,b", None),
        ("first_of(first_of(a,b),c)", None),
        ("a", None),
        ("", None),
    ],
)
def test_a_name_that_writes_a_choice_is_read_as_one(name, found):
    from core.knowledge.chosen_dates import split

    assert split(name) == found


def test_a_choice_is_among_no_more_dates_than_a_moment_is():
    from core.knowledge.chosen_dates import split

    names = [f"c{i}" for i in range(MOST + 1)]
    assert MOST == MOMENTS
    assert split(f"first_of({','.join(names[:-1])})") is not None
    assert split(f"first_of({','.join(names)})") is None


def test_one_choice_has_one_name_however_it_is_written():
    """Which comes first is of `first_of` alone; a spec's columns are named so as they are read."""
    assert as_named("first_of( b , a )") == "first_of(b,a)" != as_named("first_of(a,b)")
    assert as_named("latest_of(b, a)") == as_named("latest_of(a,b)") == "latest_of(a,b)"
    assert as_named("earliest_of(b,a)") == "earliest_of(a,b)"
    assert as_named("amount (net)") == "amount (net)"
    written = "latest_of( put_off, booked )"
    spec = asked(
        measures=[
            PARCEL | {"aggregation": "last", "column": written, "by": written, "label": "Last"}
        ],
        dimensions=[on(written, label="Month", time_grain="month")],
        filters=[on(written, op="is not null")],
        period={**MAY, "column": on(written)},
    )
    assert spec.period.column.column == "latest_of(booked,put_off)"
    assert spec.dimensions[0].column == spec.filters[0].column == "latest_of(booked,put_off)"
    assert spec.measures[0].column == spec.measures[0].by == "latest_of(booked,put_off)"


def chosen(name: str, known=KNOWN, language: str = "en"):
    view = with_chosen(known, [name], language)
    [table_, *_] = view.tables
    return next((c for c in table_.columns if c.name == name), None)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        (DUE, "timestamp"),
        ("latest_of(came,put_off,promised)", "timestamp"),
        ("first_of(put_off,booked)", "date"),
        ("first_of(noted,booked)", "date"),
        ("earliest_of(noted,promised)", "date"),
    ],
)
def test_it_is_a_time_where_all_are_and_else_a_day(name, kind):
    name = as_named(name)
    found = chosen(name)
    assert isinstance(found, ChosenColumn) and (found.type, found.role) == (kind, "time")


@pytest.mark.parametrize(
    ("name", "called"),
    [
        (
            DUE,
            {
                "en": "the first of Put off to, Promised for that has a value",
                "ko": "Put off to, Promised for 중 값이 있는 첫 번째",
                "ja": "Put off to, Promised forのうち値がある最初のもの",
            },
        ),
        (
            "latest_of(came,put_off)",
            {
                "en": "the latest of Arrived at, Put off to",
                "ko": "Arrived at, Put off to 중 가장 늦은 것",
                "ja": "Arrived at, Put off toのうち最も遅いもの",
            },
        ),
        (
            "earliest_of(came,put_off)",
            {
                "en": "the earliest of Arrived at, Put off to",
                "ko": "Arrived at, Put off to 중 가장 이른 것",
                "ja": "Arrived at, Put off toのうち最も早いもの",
            },
        ),
    ],
)
def test_it_is_called_by_how_it_is_chosen_in_the_reader_s_language(name, called):
    assert {language: chosen(name, language=language).label for language in called} == called


def test_a_table_of_those_dates_alone_and_with_no_words_for_them_has_the_choice():
    bare = table("d.bare", [column("a", "date", "time"), column("b", "date", "time")])
    found = chosen("first_of(b,a)", snapshot([bare]))
    assert found is not None and found.label == "the first of b, a that has a value"


@pytest.mark.parametrize(
    ("role", "newest", "dated"),
    [
        ("time", "20260430", True),
        ("time", "2026-04-30", True),
        ("time", "202604", False),  # a month: no day is read of it
        ("code", "20260430", False),  # a number that looks like one
    ],
)
def test_a_text_is_one_of_them_where_a_day_can_be_read_of_it(role, newest, dated):
    kept = [c for c in PARCELS.columns if c.name != "noted"]
    noted = {"columns": [*kept, column("noted", "string", role)]}
    other = PARCELS.model_copy(update=noted | {"latest_partition": {"noted": newest}})
    assert (among_of(other, "first_of(noted,booked)") is not None) is dated


@pytest.mark.parametrize("name", ["first_of(put_off,size)", "first_of(put_off,none)", "promised"])
def test_what_are_not_all_dates_of_the_table_are_no_choice(name):
    assert with_chosen(KNOWN, [name]) is KNOWN and among_of(PARCELS, name) is None


def test_a_name_the_table_holds_is_its_own_column_s():
    own = PARCELS.model_copy(
        update={"columns": [*PARCELS.columns, column(DUE, "string", "attribute")]}
    )
    assert among_of(own, DUE) is None


def test_the_view_holds_what_is_asked_for_and_nothing_of_the_question_before():
    view = with_chosen(KNOWN, [DUE])
    assert own_columns(view.tables[0]) == own_columns(PARCELS)
    assert with_chosen(view, [DUE]) is view
    # Asked for another: that one alone. Asked for none: as the knowledge is.
    other = with_chosen(view, ["latest_of(came,put_off)"])
    names = [c.name for c in other.tables[0].columns if isinstance(c, ChosenColumn)]
    assert names == ["latest_of(came,put_off)"]
    assert with_chosen(view, []).tables == KNOWN.tables


def test_who_is_kept_from_one_of_them_has_no_choice_among_them():
    seen = PARCELS.model_copy(
        update={"columns": [c for c in PARCELS.columns if c.name != "put_off"]}
    )
    spec = asked(period={**MAY, "column": on(DUE)})
    code, params = refused(spec, snapshot([seen, SCANS], [TO_PARCEL]))
    assert (code, params["column"]) == ("column.unknown", DUE)


# ======================================================================================
# What is asked of it
# ======================================================================================


@pytest.mark.parametrize(
    ("name", "count"),
    [
        (DUE, 3),  # 1 (put off into May), 3 and 4; 2 was put off out of it
        ("promised", 3),  # 2, 3 and 4
        ("latest_of(came,promised)", 3),  # 1, 2 and 4; 3 came in June, 5 was promised for no day
        ("earliest_of(came,promised)", 3),  # 2, 3 and 4
        ("latest_of(booked,put_off)", 1),  # 1; of 2 June, and the others hold but one
        ("first_of(booked,put_off)", 4),  # by day: 2, 3, 4 and 5
        ("first_of(noted,booked)", 3),  # a day written as text: 2, 3 and 5
    ],
)
def test_a_period_is_on_the_date_chosen(name, count):
    assert rows(asked(period={**MAY, "column": on(as_named(name))})) == [(count,)]


def test_a_period_reads_the_times_as_they_are_where_all_are_times():
    """The last minute of May is in it, and the first of June is not."""
    said = compiled(asked(period={**MAY, "column": on(DUE)})).sql
    assert """COALESCE(t0."put_off", t0."promised") <""" in said.replace("\n", " ")


def test_a_month_a_condition_and_an_order_are_of_it_too():
    by_month = {"label": "Month", "time_grain": "month"}
    spec = asked(dimensions=[on(DUE, **by_month)], filters=[on(DUE, op="is not null")])
    assert rows(spec) == [(date(2026, 5, 1), 3), (date(2026, 6, 1), 1)]
    late = asked(filters=[on(DUE, op=">=", value="2026-05-31")])
    assert rows(late) == [(2,)]
    last = PARCEL | {"aggregation": "last", "column": "size", "by": DUE, "label": "Size"}
    assert rows(asked(measures=[last], filters=[on("id", op="in", value=["1", "3"])])) == [("s",)]


def test_the_answer_says_which_date_was_chosen():
    token = READER.set("en")
    try:
        notes = compiled(asked(period={**MAY, "column": on(DUE)})).notes
    finally:
        READER.reset(token)
    said = [n.params["column"] for n in notes if n.code == "period.on"]
    assert said == ["the first of Put off to, Promised for that has a value"]


def test_rows_of_another_table_are_counted_by_the_one_of_the_row_each_belongs_to():
    """The scans of the parcels due in May, whatever day each was seen on: 10, 11 and 13."""
    seen = {"table": "d.scans", "aggregation": "count", "label": "Scans"}
    assert rows(asked(measures=[seen], period={**MAY, "column": on(DUE)})) == [(3,)]
    beside = asked(measures=[seen, PARCEL], period={**MAY, "column": on(DUE, via=[TO_PARCEL.id])})
    assert rows(beside) == [(3, 3)]
    # And each by its own where the way is not named: the scans of May are 11, 12 and 14.
    apart = asked(measures=[seen, PARCEL], period={**MAY, "column": on(DUE)})
    assert rows(apart) == [(3, 3)]


def test_it_is_none_of_the_dates_its_table_holds():
    """With no date named, a table of one date is counted by it, whatever a condition chooses; a
    table of several is asked about, by those it holds."""
    filters = [on("latest_of(booked,dt)", op="is not null")]
    cut = column("dt", "string", "time", partition_key=True)
    kept = {"id", "booked"}
    one = PARCELS.model_copy(
        update={
            "columns": [*(c for c in PARCELS.columns if c.name in kept), cut],
            "temporal_partition_keys": ["dt"],
            "latest_partition": {"dt": "2026-07-01"},
        }
    )
    known = snapshot([one])
    held = {"d.parcels": [(1, date(2026, 5, 2), "2026-06-01"), (2, date(2026, 6, 2), "2026-05-01")]}
    metric = MetricKnowledge(
        id="parcels",
        name="parcels",
        label="Parcels",
        table="d.parcels",
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    known = known.model_copy(update={"metrics": [metric]})
    measures = [{"metric": "parcels", "label": "Parcels"}]
    assert rows(asked(measures=measures, filters=filters, period=MAY), known, held) == [(1,)]
    several = KNOWN.model_copy(update={"metrics": [metric]})
    code, params = refused(
        asked(measures=measures, filters=[on(DUE, op="is not null")], period=MAY), several
    )
    assert code == "time.ambiguous" and "first_of" not in params["candidates"]


def test_members_of_a_family_read_together_are_each_read_by_it():
    """Of the rows together only columns they hold are read, a date's part as well."""
    north, south = (
        PARCELS.model_copy(update={"id": f"d.parcels_{of}", "name": f"parcels_{of}"})
        for of in ("north", "south")
    )
    of_both = FamilyPartition(
        members=[north.id, south.id], key="id", held={north.id: 3, south.id: 2}, shared=0, run="r"
    )
    known = snapshot([north, south], partitioned_families=[of_both])
    held = {north.id: ROWS["d.parcels"][:3], south.id: ROWS["d.parcels"][3:]}
    each = PARCEL | {"table": north.id}
    due = asked(measures=[each], period={**MAY, "column": on(DUE, north.id)}, combined=[north.id])
    assert rows(due, known, held) == [(3,)]
    monday = on("promised.day_of_week", north.id, op="=", value="2")
    of_a_day = asked(measures=[each], filters=[monday], combined=[north.id])
    assert rows(of_a_day, known, held) == [(2,)]


def test_a_part_of_it_is_no_column_yet():
    """Refused, for another path: never read as a part of one of them."""
    spec = asked(filters=[on(f"{DUE}.day_of_week", op="=", value="1")])
    assert refused(spec)[0] == "column.unknown"


def test_a_catalog_cut_down_keeps_the_dates_one_is_chosen_among():
    """The answer before named the choice: a question after it is shown its columns."""
    from core.query.prompt_knowledge import _read_from

    assert _read_from(PARCELS, {DUE, "size"}, KNOWN) == {"put_off", "promised"}
    asked_too = {DUE, "booked.month_of_year"}  # beside a part of another date
    assert _read_from(PARCELS, asked_too, KNOWN) == {"put_off", "promised", "booked"}
    assert _read_from(PARCELS, {"first_of(put_off,none)"}, KNOWN) == set()


def test_a_later_path_is_told_it_as_sql():
    first = Chosen("first_of", ("put_off", "promised"))
    assert chosen_text(first, "d.parcels") == "COALESCE(d.parcels.put_off, d.parcels.promised)"
    assert chosen_text(Chosen("latest_of", ("a", "b")), "d.t") == "GREATEST(d.t.a, d.t.b)"
    assert chosen_text(Chosen("earliest_of", ("a", "b")), "d.t") == "LEAST(d.t.a, d.t.b)"


def test_questions_of_every_shape_read_it_as_the_reference_does():
    """Each source of the generator in its turn: a mismatch, a crash or an answer the reference
    has no reading of is a defect."""
    found: dict[str, int] = {}
    for i, name, example in chosen_draws(155, seed=11):
        out = differ(example.world.snapshot, example.spec, example.world.rows)
        found[out.kind] = found.get(out.kind, 0) + 1
        assert out.kind not in ("mismatch", "crash", "compiled_undefined"), (i, name, out.detail)
    assert found["match"] > 90
