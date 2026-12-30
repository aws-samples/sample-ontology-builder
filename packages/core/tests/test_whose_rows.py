"""Rows of the counted table itself (definition table rows_in.own, D66): whoever a row is of may
have several there, never the row alone. Asked by the row's own number, whether it has another a
month later or two or more was answered 0 of every table; asked of nobody it is refused."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ, execute
from oracle.own_rows_generator import own_rows_draws
from test_query_semantics import column, join, snapshot, table

from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
    Window,
)

HUTS, STAYS = "alp.huts", "alp.stays"
KEYED = {"key_columns": ["id"], "key_verified": True}


def _stays(*more, number=KEYED, **extra):
    return table(
        STAYS,
        [
            column("id", "bigint", "identifier"),
            column("hut_id", "bigint", "identifier"),
            column("lodger", "string", "identifier", label="who slept there"),
            column("slept_on", "date", "time"),
            column("beds", "bigint", "measure"),
            *more,
        ],
        **number,
        **extra,
    )


HUT = table(HUTS, [column("id", "bigint", "identifier")], role="dimension", **KEYED)
OF_A_HUT = join(STAYS, HUTS, ("hut_id", "id"))
KNOWN = snapshot([HUT, _stays()], [OF_A_HUT])
ALONE = snapshot([_stays()])


def _on(month, day):
    return date(2026, month, day)


# Hut 1 has four stays, two of them ann's; hut 2 two, one of them ann's; hut 3 one.
ROWS = {
    HUTS: [(1,), (2,), (3,)],
    STAYS: [
        (1, 1, "ann", _on(3, 2), 3),
        (2, 1, "ann", _on(3, 9), 4),
        (3, 1, "bo", _on(4, 1), 5),
        (4, 1, "cy", _on(4, 2), 9),
        (5, 2, "ann", _on(3, 5), 2),
        (6, 2, "di", _on(4, 7), 6),
        (7, 3, "ed", _on(3, 8), 1),
    ],
}

TWO_OR_MORE = {"having": RowsHaving(aggregation="count", op=">=", value=2), "within": "ever"}
NEXT_MONTH = {"date": "slept_on", "of": ColumnRef(table=STAYS, column="slept_on")}
IN_MARCH = {"period": Period(start=_on(3, 1), end=_on(3, 31))}

COUNTED = Measure(table=STAYS, aggregation="count", label="n")
NUMBERS = Measure(table=STAYS, aggregation="count_distinct", column="id", label="n")
LODGERS = Measure(table=STAYS, aggregation="count_distinct", column="lodger", label="n")
OF_HUTS = Measure(table=STAYS, aggregation="count_distinct", column="hut_id", label="n")


def _of(*measures, by=(), subject=None, **asked):
    return QuerySpec(
        answerable=True,
        measures=list(measures),
        dimensions=[Dimension(table=STAYS, column=c, label=c) for c in by],
        rows_in=[RowsIn(table=STAYS, subject=subject, **asked)],
    )


def _answered(known, spec, rows=ROWS):
    rows = {t.id: rows[t.id] for t in known.tables}
    out = differ(known, spec, rows)
    assert out.kind == "match", out
    return [tuple(r) for r in execute(known, spec, rows)[0]]


def _refused(known, spec, rows=ROWS):
    assert differ(known, spec, {t.id: rows[t.id] for t in known.tables}).kind == "refused_both"
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    return refused.value.code, refused.value.params


@pytest.mark.parametrize("counted", [COUNTED, NUMBERS], ids=["rows", "their own numbers"])
def test_a_stay_is_asked_of_by_its_hut_however_the_stays_are_counted(counted):
    assert _answered(KNOWN, _of(counted, **TWO_OR_MORE)) == [(6,)]  # of huts 1 and 2
    assert _answered(KNOWN, _of(counted, **NEXT_MONTH)) == [(3,)]  # March's, of the same two
    assert _answered(KNOWN, _of(counted, **IN_MARCH)) == [(7,)]


def test_counted_unique_a_number_is_a_stay_s_own_as_a_key_is():
    known = snapshot([HUT, _stays(number={"unique_sets": [["id"]]})], [OF_A_HUT])
    assert _answered(known, _of(NUMBERS, **TWO_OR_MORE)) == [(6,)]
    # Counted and found to repeat, it names whoever has the several rows of it.
    repeats = {"unique_sets": [["id"]], "counted_not_unique": [["id"]]}
    known = snapshot([HUT, _stays(number=repeats)], [OF_A_HUT])
    assert _answered(known, _of(NUMBERS, **TWO_OR_MORE)) == [(0,)]


@pytest.mark.parametrize("known", [KNOWN, ALONE], ids=["huts are known", "nobody is"])
@pytest.mark.parametrize("subject", [None, STAYS], ids=["", "the stays stated"])
def test_a_lodger_no_table_is_known_of_is_asked_of_by_the_column_that_names_them(known, subject):
    assert _answered(known, _of(LODGERS, subject=subject, **TWO_OR_MORE)) == [(1,)]  # ann
    assert _answered(known, _of(LODGERS, subject=subject, **NEXT_MONTH)) == [(0,)]
    assert _answered(known, _of(LODGERS, subject=subject, **IN_MARCH)) == [(2,)]
    beds = Measure(table=STAYS, aggregation="sum", column="beds", label="n")
    by_lodger = _of(beds, by=["lodger"], subject=subject, **TWO_OR_MORE)
    assert _answered(known, by_lodger) == [("ann", 9)]


def test_the_answer_names_the_lodger_and_never_the_stays_they_are_told_by():
    of_lodgers = compile_plan(KNOWN, _of(LODGERS, **TWO_OR_MORE)).notes
    [said] = [n.params["subject"] for n in of_lodgers if n.code == "membership.has"]
    assert said == "who slept there"
    for counted in (NUMBERS, OF_HUTS):
        of_huts = compile_plan(KNOWN, _of(counted, **TWO_OR_MORE)).notes
        assert [n.params["subject"] for n in of_huts if n.code == "membership.has"] == ["huts"]


@pytest.mark.parametrize("asked", [TWO_OR_MORE, NEXT_MONTH, IN_MARCH], ids=["many", "later", "own"])
def test_where_a_stay_is_of_nobody_known_it_is_refused_and_never_0(asked):
    untold = ("rows_in.tie", {"table": STAYS, "subject": STAYS})
    for counted in (COUNTED, NUMBERS):
        assert _refused(ALONE, _of(counted, **asked)) == untold
        assert _refused(ALONE, _of(counted, subject=STAYS, **asked)) == untold
        # The stays stated are whoever has them, not the hut.
        assert _refused(KNOWN, _of(counted, subject=STAYS, **asked)) == untold


def test_two_named_are_not_chosen_between_unless_the_question_states_one():
    code, params = _refused(KNOWN, _of(LODGERS, by=["hut_id"], **TWO_OR_MORE))
    assert (code, params["candidates"]) == ("rows_in.subject", f"{HUTS}, {STAYS}")
    by_hut = {"by": ["hut_id"], **TWO_OR_MORE}
    # Of huts of two stays or more, every lodger; of lodgers of two or more, ann in each.
    assert _answered(KNOWN, _of(LODGERS, subject=HUTS, **by_hut)) == [(1, 3), (2, 2)]
    assert _answered(KNOWN, _of(LODGERS, subject=STAYS, **by_hut)) == [(1, 1), (2, 1)]
    code, _ = _refused(ALONE, _of(LODGERS, by=["hut_id"], **TWO_OR_MORE))
    assert code == "rows_in.tie"
    # The stays stated, two counted say no more of whose they are: it is not asked again of whom.
    code, _ = _refused(KNOWN, _of(LODGERS, OF_HUTS, subject=STAYS, **TWO_OR_MORE))
    assert code == "rows_in.tie"


MOVED = _stays(column("moved_from", "bigint", "identifier"))
FROM_ANOTHER = join(STAYS, STAYS, ("moved_from", "id"))
MOVED_ROWS = {
    HUTS: ROWS[HUTS],
    STAYS: [(*r, m) for r, m in zip(ROWS[STAYS], [None, 1, 1, 1, None, 5, 5], strict=True)],
}


def test_a_relation_of_the_stays_to_themselves_says_of_none_whose_it_is():
    spec = _of(COUNTED, **TWO_OR_MORE)
    code, _ = _refused(snapshot([MOVED], [FROM_ANOTHER]), spec, MOVED_ROWS)
    assert code == "rows_in.tie"
    # Beside the hut a stay is known to be of, it takes nothing away.
    both = snapshot([HUT, MOVED], [OF_A_HUT, FROM_ANOTHER])
    of_a_hut = _answered(snapshot([HUT, MOVED], [OF_A_HUT]), spec, MOVED_ROWS)
    assert _answered(both, spec, MOVED_ROWS) == of_a_hut == [(6,)]
    # The stay each was moved from, counted: two were moved from twice or more.
    origins = Measure(table=STAYS, aggregation="count_distinct", column="moved_from", label="n")
    assert _answered(both, _of(origins, **TWO_OR_MORE), MOVED_ROWS) == [(2,)]


KINDS = "alp.kinds"
KIND = table(
    KINDS,
    [column("kind", "string", "code")],
    role="dimension",
    key_columns=["kind"],
    key_verified=True,
)
OF_A_KIND = join(STAYS, KINDS, ("kind", "kind"))
KINDS_ROWS = {
    HUTS: ROWS[HUTS],
    KINDS: [("paid",), ("free",)],
    STAYS: [(*r, "paid" if r[0] % 2 else "free") for r in ROWS[STAYS]],
}


def test_a_code_the_stays_hold_says_of_none_whose_they_are():
    """Every paid stay is of the one kind, and of no one who could come back."""
    spec, of_a_kind = _of(COUNTED, **TWO_OR_MORE), _stays(column("kind", "string", "code"))
    code, _ = _refused(snapshot([KIND, of_a_kind], [OF_A_KIND]), spec, KINDS_ROWS)
    assert code == "rows_in.tie"
    both = snapshot([HUT, KIND, of_a_kind], [OF_A_HUT, OF_A_KIND])
    assert _answered(both, spec, KINDS_ROWS) == [(6,)]  # their hut's
    assert _answered(both, _of(COUNTED, subject=KINDS, **TWO_OR_MORE), KINDS_ROWS) == [(7,)]


def test_where_no_column_is_called_an_identifier_the_one_relation_there_is_says_whose():
    columns = [column("hut_id", "bigint", "code"), column("slept_on", "date", "time")]
    known = snapshot([HUT, table(STAYS, columns)], [OF_A_HUT])
    rows = {HUTS: ROWS[HUTS], STAYS: [(r[1], r[3]) for r in ROWS[STAYS]]}
    assert _answered(known, _of(COUNTED, **TWO_OR_MORE), rows) == [(6,)]


def test_a_relation_under_a_condition_or_of_rows_that_refer_to_the_stays_says_of_none():
    open_huts = table(
        HUTS, [column("id", "bigint", "identifier"), column("side", "string", "code")], **KEYED
    )
    in_the_north = OF_A_HUT.model_copy(update={"parent_conditions": [("side", "north")]})
    notes = table("alp.notes", [column("stay_id", "bigint", "identifier")])
    of_a_stay = join("alp.notes", STAYS, ("stay_id", "id"))
    rows = {
        HUTS: [(1, "north"), (2, "south"), (3, "north")],
        STAYS: ROWS[STAYS],
        "alp.notes": [(1,), (1,), (6,)],
    }
    for tables, joins in (
        ([open_huts, _stays()], [in_the_north]),
        ([_stays(), notes], [of_a_stay]),
        ([open_huts, _stays(), notes], [in_the_north, of_a_stay]),
    ):
        known = snapshot(tables, joins)
        assert _refused(known, _of(COUNTED, **TWO_OR_MORE), rows)[0] == "rows_in.tie"
        # Whom a column counted names is told by its value all the same.
        assert _answered(known, _of(OF_HUTS, **TWO_OR_MORE), rows) == [(2,)]
    known = snapshot([open_huts, _stays()], [OF_A_HUT, in_the_north.model_copy(update={"id": "n"})])
    assert _answered(known, _of(COUNTED, **TWO_OR_MORE), rows) == [(6,)]
    # Nor is whoever is told under one a second beside the hut.
    keyed = {"key_columns": ["lodger"], "key_verified": True}
    columns = [column("lodger", "string", "identifier"), column("side", "string", "code")]
    from_the_north = join(STAYS, "alp.lodgers", ("lodger", "lodger")).model_copy(
        update={"parent_conditions": [("side", "north")]}
    )
    known = snapshot(
        [open_huts, table("alp.lodgers", columns, **keyed), _stays()], [OF_A_HUT, from_the_north]
    )
    rows["alp.lodgers"] = [("ann", "north"), ("bo", "south")]
    assert _answered(known, _of(COUNTED, **TWO_OR_MORE), rows) == [(6,)]


def test_of_two_relations_with_the_huts_the_one_counted_says_which():
    first = join(STAYS, HUTS, ("first_id", "id")).model_copy(update={"id": "first given"})
    given = _stays(column("first_id", "bigint", "identifier"))
    known = snapshot([HUT, given], [OF_A_HUT, first])
    rows = {
        HUTS: ROWS[HUTS],
        STAYS: [(*r, h) for r, h in zip(ROWS[STAYS], [1, 2, 3, 3, 3, 2, 3], strict=True)],
    }
    first_given = Measure(table=STAYS, aggregation="count_distinct", column="first_id", label="n")
    assert _answered(known, _of(first_given, **TWO_OR_MORE), rows) == [(2,)]  # 2 and 3
    three = {"having": RowsHaving(aggregation="count", op=">=", value=3), "within": "ever"}
    assert _answered(known, _of(first_given, **three), rows) == [(1,)]  # 3 was given four times
    assert _answered(known, _of(OF_HUTS, **three), rows) == [(1,)]  # 1 was slept in four times
    assert _refused(known, _of(COUNTED, **TWO_OR_MORE), rows)[0] == "rows_in.tie"


@pytest.mark.parametrize("role", ["identifier", "code"])
def test_a_bunk_is_named_with_its_hut_and_never_by_its_number_alone(role):
    bunks = table(
        "alp.bunks",
        [column("hut_id", "bigint", "identifier"), column("bunk_no", "bigint", role)],
        role="dimension",
        key_columns=["hut_id", "bunk_no"],
        key_verified=True,
    )
    in_a_bunk = join(STAYS, "alp.bunks", ("hut_id", "hut_id"), ("bunk_no", "bunk_no"))
    known = snapshot([bunks, _stays(column("bunk_no", "bigint", role))], [in_a_bunk])
    rows = {
        "alp.bunks": [(1, 1), (1, 2), (2, 1), (3, 1)],
        STAYS: [(*r, b) for r, b in zip(ROWS[STAYS], [1, 1, 2, 1, 1, 2, 1], strict=True)],
    }
    numbers = Measure(table=STAYS, aggregation="count_distinct", column="bunk_no", label="n")
    # Bunk 1 of hut 1 alone was slept in twice or more: by the number alone, 1 and 2 were.
    assert _answered(known, _of(numbers, **TWO_OR_MORE), rows) == [(1,)]
    assert _answered(known, _of(COUNTED, **TWO_OR_MORE), rows) == [(3,)]
    # A hut, known by itself too, is who a stay is of where huts are counted.
    known = snapshot([HUT, *known.tables], [OF_A_HUT, in_a_bunk])
    assert _answered(known, _of(OF_HUTS, **TWO_OR_MORE), {HUTS: ROWS[HUTS], **rows}) == [(2,)]


# A row a lodger a day, and the hut each was in.
NIGHTS = table(
    "alp.nights",
    [
        column("day", "string", "time", partition_key=True),
        column("lodger", "string", "identifier"),
        column("hut_id", "bigint", "identifier"),
    ],
    role="snapshot",
    temporal_partition_keys=["day"],
    latest_partition={"day": "2026-03-02"},
    earliest_partition={"day": "2026-03-01"},
    key_columns=["day", "lodger"],
    key_verified=True,
)
NIGHTLY = snapshot([HUT, NIGHTS], [join("alp.nights", HUTS, ("hut_id", "id"))])
NIGHTLY_ROWS = {
    HUTS: ROWS[HUTS],
    "alp.nights": [
        ("2026-03-01", "ann", 1),
        ("2026-03-01", "bo", 1),
        ("2026-03-01", "cy", 2),
        ("2026-03-02", "ann", 2),
    ],
}


def _back_the_next_day(counted, by=(), subject=None):
    back = {"date": "day", "of": ColumnRef(table="alp.nights", column="day"), "grain": "day"}
    aggregation = "count_distinct" if counted else "count"
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="alp.nights", aggregation=aggregation, column=counted, label="n")],
        dimensions=[Dimension(table="alp.nights", column=c, label=c) for c in by],
        rows_in=[RowsIn(table="alp.nights", subject=subject, **back)],
        period=Period(start=_on(3, 1), end=_on(3, 1)),
    )


@pytest.mark.parametrize("grain", [[], ["lodger"], ["day", "lodger"]])
def test_a_daily_snapshot_s_rows_are_of_whom_its_key_names_or_of_their_hut_as_asked(grain):
    """However the analysis says what a row of it is told by: a lodger is in every day's."""
    nights = NIGHTS.model_copy(update={"grain_columns": grain})
    known = NIGHTLY.model_copy(update={"tables": [HUT, nights]})

    def back(*asked, **more):
        return _answered(known, _back_the_next_day(*asked, **more), NIGHTLY_ROWS)

    assert back("lodger") == [(1,)]  # ann
    [said] = compile_plan(known, _back_the_next_day("lodger")).notes
    assert said.params["subject"] == "nights"  # called by its name: of those its key names
    assert back("hut_id") == [(1,)]  # hut 2, of cy and then of ann
    assert back(None, subject="alp.nights") == [(1,)]
    assert back(None, subject=HUTS) == [(1,)]
    assert back("lodger", by=["hut_id"], subject="alp.nights") == [(1, 1)]
    # Its rows counted, a hut and a lodger are both known of each.
    for asked in ((None,), ("lodger", ["hut_id"])):
        code, params = _refused(known, _back_the_next_day(*asked), NIGHTLY_ROWS)
        assert (code, params["candidates"]) == ("rows_in.subject", f"{HUTS}, alp.nights")


def test_a_daily_snapshot_s_key_that_refers_to_its_lodgers_is_told_by_them_alone():
    lodgers = table(
        "alp.lodgers",
        [column("lodger", "string", "identifier")],
        role="dimension",
        key_columns=["lodger"],
        key_verified=True,
    )
    of_a_lodger = join("alp.nights", "alp.lodgers", ("lodger", "lodger"))
    known = snapshot([lodgers, NIGHTS], [of_a_lodger])
    rows = {"alp.lodgers": [("ann",), ("bo",), ("cy",)], "alp.nights": NIGHTLY_ROWS["alp.nights"]}
    for counted, subject in ((None, None), ("lodger", None), (None, "alp.nights")):
        spec = _back_the_next_day(counted, subject=subject)
        assert _answered(known, spec, rows) == [(1,)]  # ann
    both = snapshot(
        [HUT, lodgers, NIGHTS], [of_a_lodger, join("alp.nights", HUTS, ("hut_id", "id"))]
    )
    code, params = _refused(both, _back_the_next_day(None), {HUTS: ROWS[HUTS], **rows})
    assert (code, params["candidates"]) == ("rows_in.subject", f"{HUTS}, alp.lodgers")


@pytest.mark.parametrize(
    "grain, counted", [(["id"], 5), (["slept_on", "id"], 1)], ids=["alone", "with its day"]
)
def test_a_number_unique_in_the_newest_partition_is_a_stay_s_own_where_it_alone_tells_a_row(
    grain, counted
):
    """Such a key was counted within one day. Whether a number comes again on another day only
    the analysis's reading of what tells a row says."""
    dated = table(
        STAYS,
        [
            column("slept_on", "string", "time", partition_key=True),
            column("id", "bigint", "identifier"),
            column("hut_id", "bigint", "identifier"),
        ],
        temporal_partition_keys=["slept_on"],
        latest_partition={"slept_on": "2026-04-07"},
        earliest_partition={"slept_on": "2026-03-02"},
        key_columns=["slept_on", "id"],
        key_verified=True,
        grain_columns=grain,
    )
    known = snapshot([HUT, dated], [OF_A_HUT])
    numbers = [1, 1, 3, 4, 5, 6, 7]  # 1 on two days
    stays = [(r[3].isoformat(), n, r[1]) for n, r in zip(numbers, ROWS[STAYS], strict=True)]
    spec = _of(NUMBERS, **TWO_OR_MORE).model_copy(
        update={"period": Period(start=_on(1, 1), end=_on(12, 31))}
    )
    assert _answered(known, spec, {HUTS: ROWS[HUTS], STAYS: stays}) == [(counted,)]


def test_a_day_picked_among_the_stays_themselves_is_the_hut_s_whatever_is_counted():
    """Definition table point.pick: within a week of the first stay in the hut."""
    first = ColumnRef(table=STAYS, column="slept_on")
    soon = Window(column=first, anchor=first, anchor_pick="earliest", start_days=0, end_days=7)
    for counted in (COUNTED, NUMBERS):
        spec = QuerySpec(answerable=True, measures=[counted], windows=[soon])
        assert _answered(KNOWN, spec) == [(3,)]  # stays 1, 5 and 7


def test_a_condition_on_a_column_of_the_stays_is_read_beside_whose_they_are():
    many_beds = [Condition(table=STAYS, column="beds", op=">=", value="4")]
    spec = _of(LODGERS, filters=many_beds, **IN_MARCH)
    assert _answered(KNOWN, spec) == [(1,)]  # ann, of four beds on 9 March


def test_drawn_questions_of_a_table_s_own_rows_are_answered_or_refused_alike():
    """More of them, and each kind there is of them: oracle/test_own_rows_differential.py."""
    drawn = [differ(ex.world.snapshot, ex.spec, ex.world.rows) for *_, ex in own_rows_draws(3)]
    kinds = {out.kind for out in drawn if not out.refusal.startswith("rows_in.not_yet:")}
    assert kinds == {"match", "refused_both"}
