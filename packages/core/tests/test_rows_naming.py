"""Rows of the counted table that another row of it names (definition table rows_in.naming, D76):
a delivery slip written again names the slip it takes the place of, and the earlier one stays in
the table looking like any other. "Of slips written again, the last alone" was a condition no spec
could say, and every question of such a table went past the first path."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_empty_items import ran
from test_query_semantics import column, join, snapshot, table

from core.knowledge.model import JoinKnowledge
from core.query.answer import answer
from core.query.engines import Authored
from core.query.intent import names_own_rows, system_for
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.nodes import SemiJoin, walk
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
)
from core.query.subjects import names_another, whose_own

SLIPS, YARDS, LINES = "dw.slips", "dw.yards", "dw.lines"
KEYED = {"key_columns": ["slip_no"], "key_verified": True}


def slips(*more, **said):
    return table(
        SLIPS,
        [
            column("slip_no", "string", "identifier", label="Slip number"),
            column("first_no", "string", "identifier", label="Earlier slip"),
            column("copied_no", "string", "identifier", label="Copied from"),
            column("yard", "string", "identifier", label="Yard"),
            column("state", "string", "code", label="State"),
            column("load", "bigint", "measure", label="Load"),
            column("day", "date", "time", label="Day"),
            *more,
        ],
        **{"role": "event", "label": "Slips", **KEYED, **said},
    )


YARD = table(
    YARDS,
    [column("yard", "string", "identifier"), column("closed", "string", "code")],
    role="dimension",
    label="Yards",
    key_columns=["yard"],
    key_verified=True,
)
ITSELF = join(SLIPS, SLIPS, ("first_no", "slip_no"))
COPIED = ITSELF.model_copy(update={"id": "copied", "pairs": [("copied_no", "slip_no")]})
OF_A_YARD = join(SLIPS, YARDS, ("yard", "yard"))
KNOWN = snapshot([slips(), YARD], [ITSELF, OF_A_YARD])


# What a slip lists, each line of one slip.
LINE = table(
    LINES,
    [
        column("line_no", "string", "identifier", label="Line number"),
        column("slip_no", "string", "identifier", label="Slip"),
        column("asked_no", "string", "identifier", label="Slip it was first of"),
        column("weight", "bigint", "measure", label="Weight"),
        column("checked", "date", "time", label="Checked on"),
    ],
    role="event",
    label="Lines",
    key_columns=["line_no"],
    key_verified=True,
)
OF_A_SLIP = join(LINES, SLIPS, ("slip_no", "slip_no"))
LISTED = snapshot([slips(), YARD, LINE], [ITSELF, OF_A_YARD, OF_A_SLIP])


def on(month, day):
    return date(2026, month, day)


# s1 was written again as s2, and s2 as s4 a month later. s3 says it is its own first, and s5 names
# none. s6 names a slip that is not there. s7 has no number.
ROWS = {
    SLIPS: [
        ("s1", None, None, "a", "ok", 1, on(5, 1)),
        ("s2", "s1", None, "a", "ok", 2, on(5, 2)),
        ("s3", "s3", None, "a", "ok", 4, on(5, 3)),
        ("s4", "s2", None, "b", "void", 8, on(6, 2)),
        ("s5", None, "s3", "b", "ok", 16, on(5, 4)),
        ("s6", "s0", None, "b", "ok", 32, on(5, 5)),
        (None, None, None, "b", "ok", 64, on(5, 6)),
    ],
    YARDS: [("a", "n"), ("b", "n")],
}
# l4 is of the slip that names itself, l5 says no slip, l6 one nobody knows, and l7 the one that is
# not there but that s6 took the place of.
WITH_LINES = ROWS | {
    LINES: [
        ("l1", "s1", "s1", 1, on(5, 1)),
        ("l2", "s2", "s1", 2, on(5, 2)),
        ("l3", "s4", "s1", 4, on(6, 2)),
        ("l4", "s3", None, 8, on(5, 3)),
        ("l5", None, None, 16, on(5, 4)),
        ("l6", "s9", None, 32, on(5, 5)),
        ("l7", "s0", None, 64, on(5, 6)),
    ]
}
WEIGHT = Measure(table=LINES, aggregation="sum", column="weight", label="weight")
LOADS = Measure(table=SLIPS, aggregation="sum", column="load", label="load")
MAY = Period(start=on(5, 1), end=on(5, 31), quote="May 2026")
LAST = RowsIn(table=SLIPS, subject=SLIPS, present=False)
REPLACED = RowsIn(table=SLIPS, subject=SLIPS)


def asked(*, measures=(LOADS,), **said):
    return QuerySpec(answerable=True, measures=list(measures), **said)


def counted(spec, known=KNOWN, rows=ROWS):
    """The rows the compiled query gives, which are those the definitions give."""
    compiled = compile_plan(known, spec, today_is=on(6, 30))
    out = differ(known, spec, rows)
    assert out.kind == "match", (out.kind, out.detail, out.refusal)
    found = ran(known=known, rows=rows)(None, compiled.sql).rows
    return [tuple(v if v is None else str(v) for v in r) for r in found], compiled


def refused(spec, known=KNOWN):
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=on(6, 30))
    return error.value.code


def test_the_slips_a_later_one_replaced_are_left_out_and_the_last_of_each_is_counted():
    rows, compiled = counted(asked(rows_in=[LAST]))
    assert rows == [(str(4 + 8 + 16 + 32),)]  # not s1, s2; s7 has no number to be named by
    [semi] = [n for n in walk(compiled.plan) if isinstance(n, SemiJoin)]
    assert [c.name for c in semi.theirs] == ["first_no"] and [c.name for c in semi.mine] == [
        "slip_no"
    ]
    assert [(n.code, n.params) for n in compiled.notes] == [
        ("rows_in.unnamed", {"table": "Slips", "column": "Earlier slip"})
    ]


def test_the_slips_a_later_one_replaced_alone():
    rows, compiled = counted(asked(rows_in=[REPLACED]))
    assert rows == [("3",)] and [n.code for n in compiled.notes] == ["rows_in.named"]


@pytest.mark.parametrize("within", ["question", "ever"])
def test_a_slip_replaced_after_the_period_is_replaced_all_the_same(within):
    """s2 is of May and the one that took its place of June."""
    last = LAST.model_copy(update={"within": within})
    rows, compiled = counted(asked(rows_in=[last], period=MAY))
    assert rows == [(str(4 + 16 + 32),)]
    codes = [n.code for n in compiled.notes]
    assert "rows_in.unnamed" in codes and "rows_in.naming_ever" in codes
    assert not {"rows_in.within", "rows_in.ever", "membership.lacks"} & {*codes}


def test_the_conditions_are_those_of_the_slip_that_replaces():
    """By a slip that stands: s4 is void, so nothing that stands took the place of s2."""
    standing = [Condition(table=SLIPS, column="state", op="=", value="ok")]
    rows, compiled = counted(asked(rows_in=[LAST.model_copy(update={"filters": standing})]))
    assert rows == [(str(2 + 4 + 8 + 16 + 32),)]
    assert [n.code for n in compiled.notes] == ["rows_in.unnamed"]
    # One of several is said as of any rows elsewhere, and that the later slip is another one is
    # no condition to say.
    copied = Condition(table=SLIPS, column="copied_no", op="is not null", value="")
    either = [ConditionTree(any_of=[*standing, copied])]
    rows, compiled = counted(asked(rows_in=[LAST.model_copy(update={"kept": either})]))
    assert rows == [(str(2 + 4 + 8 + 16 + 32),)]
    assert [n.code for n in compiled.notes] == ["rows_in.unnamed", "rows_in.conditions"]


def test_a_later_slip_is_looked_for_in_every_partition():
    """s4 arrived in June: of the slips of May, or of those that arrived last, s2 was replaced."""
    by_day = slips(
        column("dt", "string", "time", partition_key=True, label="Arrived"),
        key_columns=["dt", "slip_no"],
        grain_columns=["slip_no"],
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-06-02"},
        earliest_partition={"dt": "2026-05-01"},
    )
    known = snapshot([by_day, YARD], [ITSELF, OF_A_YARD])
    arrived = {**ROWS, SLIPS: [(*r, str(r[-1])) for r in ROWS[SLIPS]]}
    rows, _ = counted(asked(rows_in=[LAST], period=MAY), known, arrived)
    assert rows == [(str(4 + 16 + 32),)]
    rows, _ = counted(asked(rows_in=[REPLACED], period=MAY), known, arrived)
    assert rows == [("3",)]


def test_what_has_no_name_for_a_reader_is_said_by_its_own():
    plain = [c.model_copy(update={"label": ""}) for c in slips().columns]
    known = snapshot([slips().model_copy(update={"label": "", "columns": plain}), YARD], [ITSELF])
    _, compiled = counted(asked(rows_in=[LAST]), known)
    assert compiled.notes[0].params == {"table": "slips", "column": "first_no"}
    leaf = ConditionTree(thing_rows=REPLACED)
    beside = Condition(table=SLIPS, column="yard", op="=", value="b")
    _, compiled = counted(asked(filters=[ConditionTree(any_of=[beside, leaf])]), known)
    [tree] = [n for n in compiled.notes if n.code == "filter.tree"]
    told = tree.params["condition"].params["right"].params
    assert (told["other"], told["column"]) == ("slips", "first_no")


def test_one_figure_alone_is_of_the_slips_replaced():
    of_those = LOADS.model_copy(update={"rows_in": [REPLACED], "label": "written again"})
    but_those = LOADS.model_copy(update={"rows_in": [LAST], "label": "standing"})
    rows, compiled = counted(asked(measures=[LOADS, of_those, but_those]))
    assert rows == [("127", "3", "60")]
    assert {(n.code, n.params["measure"]) for n in compiled.notes} == {
        ("presence.named", "written again"),
        ("presence.unnamed", "standing"),
    }


def test_a_breakdown_by_whether_a_slip_was_replaced():
    split = Dimension(table=SLIPS, rows_in=REPLACED, label="replaced")
    rows, compiled = counted(asked(dimensions=[split]))
    assert sorted(rows) == [("없음", "60"), ("있음", "3")]
    assert compiled.notes[0].code == "groups.named"


def test_among_other_conditions_of_a_slip():
    either = ConditionTree(
        any_of=[
            Condition(table=SLIPS, column="yard", op="=", value="b"),
            ConditionTree(thing_rows=REPLACED),
        ]
    )
    rows, compiled = counted(asked(filters=[either]))
    assert rows == [(str(1 + 2 + 8 + 16 + 32 + 64),)]
    [tree] = [n for n in compiled.notes if n.code == "filter.tree"]
    assert tree.params["condition"].params["right"].code == "thing.naming"


def test_the_lines_of_a_slip_written_again_go_with_it():
    """Read as whether the slip of a line is there, every line was left out: a table of empty
    figures, answered as any other."""
    rows, compiled = counted(asked(measures=[WEIGHT], rows_in=[LAST]), LISTED, WITH_LINES)
    assert rows == [(str(4 + 8 + 32),)]  # of s4, s3 and s9; l5 is of no slip at all
    [semi] = [n for n in walk(compiled.plan) if isinstance(n, SemiJoin)]
    assert [(c.table.id, c.name) for c in semi.mine] == [(LINES, "slip_no")]
    assert [(c.table.id, c.name) for c in semi.theirs] == [(SLIPS, "first_no")]
    assert [(n.code, n.params) for n in compiled.notes] == [
        ("rows_in.unnamed_of", {"table": "Slips", "column": "Earlier slip"}),
        ("rows_in.no_subject", {"other": "Slips", "column": "Lines.Slip"}),
    ]
    rows, compiled = counted(asked(measures=[WEIGHT], rows_in=[REPLACED]), LISTED, WITH_LINES)
    assert rows == [(str(1 + 2 + 64),)]
    assert compiled.notes[0].code == "rows_in.named_of"


def test_the_lines_checked_in_a_period_are_of_slips_replaced_whenever():
    """l2 was checked in May, and the slip that took the place of its own is of June."""
    spec = asked(measures=[WEIGHT], rows_in=[LAST], period=MAY)
    rows, compiled = counted(spec, LISTED, WITH_LINES)
    assert rows == [(str(8 + 32),)]
    assert "rows_in.naming_ever" in [n.code for n in compiled.notes]


def test_the_slips_and_their_lines_are_left_out_together():
    """Two tables' figures beside each other, one condition for both."""
    figures = [LOADS, WEIGHT.model_copy(update={"label": "listed"})]
    rows, compiled = counted(asked(measures=figures, rows_in=[LAST]), LISTED, WITH_LINES)
    assert rows == [(str(4 + 8 + 16 + 32), str(4 + 8 + 32))]
    assert {"rows_in.unnamed", "rows_in.unnamed_of"} <= {n.code for n in compiled.notes}


def test_the_lines_of_a_slip_replaced_by_one_that_stands():
    """The condition is of the slip that takes the place: s4 is void, so s2 stands."""
    standing = [Condition(table=SLIPS, column="state", op="=", value="ok")]
    last = LAST.model_copy(update={"filters": standing})
    rows, _ = counted(asked(measures=[WEIGHT], rows_in=[last]), LISTED, WITH_LINES)
    assert rows == [(str(2 + 4 + 8 + 32),)]


def test_the_lines_of_replaced_slips_in_one_figure_a_breakdown_or_a_condition():
    of_those = WEIGHT.model_copy(update={"rows_in": [REPLACED], "label": "written again"})
    but_those = WEIGHT.model_copy(update={"rows_in": [LAST], "label": "standing"})
    rows, compiled = counted(asked(measures=[of_those, but_those]), LISTED, WITH_LINES)
    assert rows == [("67", "44")]
    assert {(n.code, n.params["measure"]) for n in compiled.notes if "measure" in n.params} == {
        ("presence.named_of", "written again"),
        ("presence.unnamed_of", "standing"),
    }
    split = Dimension(table=SLIPS, rows_in=REPLACED, label="replaced")
    rows, compiled = counted(asked(measures=[WEIGHT], dimensions=[split]), LISTED, WITH_LINES)
    assert sorted(rows) == [("없음", "44"), ("있음", "67")]
    assert compiled.notes[0].code == "groups.named_of"
    heavy = Condition(table=LINES, column="weight", op=">=", value="32")
    either = ConditionTree(any_of=[heavy, ConditionTree(thing_rows=REPLACED)])
    rows, compiled = counted(asked(measures=[WEIGHT], filters=[either]), LISTED, WITH_LINES)
    assert rows == [(str(1 + 2 + 32 + 64),)]
    [tree] = [n for n in compiled.notes if n.code == "filter.tree"]
    assert tree.params["condition"].params["right"].code == "thing.naming_of"


def test_of_nobody_said_the_lines_are_asked_whether_their_slip_is_there():
    """Where the spec does not state the slips as whom it asks of, as before: l6 and l7."""
    unknown = RowsIn(table=SLIPS, present=False)
    rows, compiled = counted(asked(measures=[WEIGHT], rows_in=[unknown]), LISTED, WITH_LINES)
    assert rows == [(str(32 + 64),)]
    assert compiled.notes[0].code == "membership.lacks"


def test_where_no_slip_names_another_the_lines_are_asked_whether_their_slip_is_there():
    known = snapshot([slips(), YARD, LINE], [OF_A_YARD, OF_A_SLIP])
    rows, compiled = counted(asked(measures=[WEIGHT], rows_in=[LAST]), known, WITH_LINES)
    assert rows == [(str(32 + 64),)]
    assert compiled.notes[0].code == "membership.lacks"


def test_a_slip_s_own_days_or_figures_are_asked_of_a_line_as_before():
    """What the slip of a line is on the days said, or comes to, is no question of its being
    named."""
    in_may = RowsIn(table=SLIPS, subject=SLIPS, period=MAY)
    rows, _ = counted(asked(measures=[WEIGHT], rows_in=[in_may]), LISTED, WITH_LINES)
    assert rows == [(str(1 + 2 + 8),)]


@pytest.mark.parametrize("last", [LAST, REPLACED])
def test_the_lines_of_slips_that_name_others_by_no_one_relation_are_refused(last):
    """The slip it replaces, or the one it was copied from? As the slips themselves are."""
    for joins in (
        [ITSELF, COPIED, OF_A_SLIP],
        [
            ITSELF.model_copy(update={"pairs": [("first_no", "slip_no"), ("yard", "yard")]}),
            OF_A_SLIP,
        ],
    ):
        known = snapshot([slips(), YARD, LINE], joins)
        assert refused(asked(measures=[WEIGHT], rows_in=[last]), known) == "rows_in.tie"


def test_lines_tied_to_a_slip_by_another_of_its_columns_are_refused():
    """A line that says its yard says no slip, whichever of the yard's was replaced."""
    of_a_yard = join(LINES, SLIPS, ("asked_no", "copied_no"))
    known = snapshot([slips(), YARD, LINE], [ITSELF, of_a_yard])
    assert refused(asked(measures=[WEIGHT], rows_in=[LAST]), known) == "rows_in.tie"
    # Of two ways to a slip, the one to its own number (D8).
    both = snapshot([slips(), YARD, LINE], [ITSELF, of_a_yard, OF_A_SLIP])
    assert counted(asked(measures=[WEIGHT], rows_in=[LAST]), both, WITH_LINES)[0] == [("44",)]
    # Two that each hold a slip's number are two roles of it, and neither is chosen.
    first = join(LINES, SLIPS, ("asked_no", "slip_no")).model_copy(update={"id": "first of"})
    two = snapshot([slips(), YARD, LINE], [ITSELF, OF_A_SLIP, first])
    assert refused(asked(measures=[WEIGHT], rows_in=[LAST]), two) == "rows_in.tie"


def test_the_lines_of_slips_some_of_which_are_never_counted_go_to_the_next_path():
    test_run = slips(column("trial", "string", "code", excludes_rows_when="Y"))
    known = snapshot([test_run, YARD, LINE], [ITSELF, OF_A_SLIP])
    spec = asked(measures=[WEIGHT], rows_in=[LAST])
    assert refused(spec, known) == "plan.unplanned"
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=on(6, 30))
    assert error.value.params["field"] == "rows_in"
    # Where no slip names another it is whether the slip of a line is there, whatever the rule.
    alone = snapshot([test_run, YARD, LINE], [OF_A_SLIP])
    with_trials = {**WITH_LINES, SLIPS: [(*r, None) for r in WITH_LINES[SLIPS]]}
    assert counted(spec, alone, with_trials)[0] == [(str(32 + 64),)]


def test_of_nobody_said_the_rows_that_name_it_are_all_that_can_be_meant():
    """Every slip of the yard is one of the yard's own: asked so, nothing would be asked."""
    rows, _ = counted(asked(rows_in=[RowsIn(table=SLIPS, present=False)]))
    assert rows == [("60",)]


VOID = Condition(table=SLIPS, column="state", op="=", value="void")


@pytest.mark.parametrize(
    "of_a_void_one",
    [
        RowsIn(table=SLIPS, filters=[VOID]),
        RowsIn(table=SLIPS, kept=[ConditionTree(all_of=[VOID])]),  # a condition the code placed
        RowsIn(table=SLIPS, subject=YARDS, filters=[VOID]),
        RowsIn(table=SLIPS, subject=YARDS, kept=[ConditionTree(all_of=[VOID])]),
    ],
    ids=["nobody said", "nobody said, by the code", "the yard said", "the yard said, by the code"],
)
def test_on_a_condition_and_not_of_the_slip_itself_it_is_whose_the_slips_are(of_a_void_one):
    """The slips of the yards with a void one: yard b's, as before the slips named each other."""
    rows, compiled = counted(asked(rows_in=[of_a_void_one]))
    assert rows == [(str(8 + 16 + 32 + 64),)]
    assert "membership.has" in [n.code for n in compiled.notes]


@pytest.mark.parametrize(
    "said",
    [
        {"having": RowsHaving(aggregation="count", op=">=", value=2), "within": "ever"},
        {"period": MAY},
        {"date": "day", "of": ColumnRef(table=SLIPS, column="day")},
    ],
)
def test_rows_of_days_or_that_come_to_so_much_are_asked_of_whom_the_slips_are(said):
    """What asks something of a yard's slips is no question of which names another."""
    compiled = compile_plan(KNOWN, asked(rows_in=[RowsIn(table=SLIPS, **said)]), today_is=on(6, 30))
    [semi] = [n for n in walk(compiled.plan) if isinstance(n, SemiJoin)]
    assert [c.name for c in semi.mine] == ["yard"] and semi.naming is None


@pytest.mark.parametrize(
    ("known", "code"),
    [
        (snapshot([slips(), YARD], [OF_A_YARD]), "rows_in.tie"),  # no slip names another
        (snapshot([slips(), YARD], [ITSELF, COPIED, OF_A_YARD]), "rows_in.tie"),  # by which?
        (snapshot([slips(key_verified=False), YARD], [ITSELF]), "rows_in.tie"),
        (
            snapshot(
                [slips(), YARD],
                [ITSELF.model_copy(update={"parent_conditions": [("state", "ok")]})],
            ),
            "rows_in.tie",
        ),
        (
            snapshot(
                [slips(), YARD],
                [ITSELF.model_copy(update={"pairs": [("first_no", "slip_no"), ("yard", "yard")]})],
            ),
            "rows_in.tie",
        ),
    ],
)
def test_where_it_is_not_known_by_what_a_slip_names_another_it_is_refused(known, code):
    assert refused(asked(rows_in=[LAST]), known) == code


def test_where_some_slips_are_never_counted_the_next_path_answers():
    """Whether a slip left out by a rule still replaces another is the rule's to say."""
    test_run = slips(column("trial", "string", "code", excludes_rows_when="Y"))
    known = snapshot([test_run, YARD], [ITSELF, OF_A_YARD])
    assert refused(asked(rows_in=[LAST]), known) == "plan.unplanned"
    closed = YARD.model_copy(
        update={
            "columns": [
                c.model_copy(update={"excludes_rows_when": "y"}) if c.name == "closed" else c
                for c in YARD.columns
            ]
        }
    )
    inherited = snapshot([slips(), closed], [ITSELF, OF_A_YARD])
    assert refused(asked(rows_in=[LAST]), inherited) == "plan.unplanned"
    assert not names_own_rows(known) and not names_own_rows(inherited)


def test_a_state_taken_each_day_names_nothing_by_a_number_it_bears_every_day():
    daily = slips(
        role="snapshot",
        key_columns=["day", "slip_no"],
        temporal_partition_keys=["day"],
        latest_partition={"day": "2026-05-31"},
    )
    known = snapshot([daily, YARD], [ITSELF, OF_A_YARD])
    assert names_another(known, daily) is None and not names_own_rows(known)
    assert refused(asked(rows_in=[LAST]), known) == "rows_in.tie"


def test_a_relation_with_itself_takes_nothing_from_whom_the_slips_are_of():
    """The yard is whom a slip is of, whether or not a slip names another."""
    alone = snapshot([slips(), YARD], [OF_A_YARD])
    assert whose_own(alone, alone.table(SLIPS), set(), set()) == whose_own(
        KNOWN, KNOWN.table(SLIPS), set(), set()
    )
    assert whose_own(KNOWN, KNOWN.table(SLIPS), set(), set()).entity == YARDS
    itself = snapshot([slips()], [ITSELF])
    assert whose_own(itself, itself.table(SLIPS), set(), set()) is None


def test_the_writer_is_told_of_it_only_where_the_rows_of_a_table_name_each_other():
    said = "ROWS THAT NAME OTHERS OF THEIR OWN TABLE"
    assert system_for(KNOWN).count(said) == 1
    # Beside all it is told of any other, and not in its place.
    other = system_for(snapshot([slips(), YARD], [ITSELF, COPIED, OF_A_YARD]))
    assert system_for(KNOWN).startswith(other) and len(system_for(KNOWN)) > len(other)
    for joins in ([OF_A_YARD], [ITSELF, COPIED, OF_A_YARD]):
        assert said not in system_for(snapshot([slips(), YARD], joins))


class Writes:
    name = "scripted"

    def __init__(self, spec):
        self.spec = spec

    def author(self, request):
        return Authored(self.spec, {"input": 1, "output": 1})


def test_an_answer_says_which_slips_it_left_out():
    a = answer(
        "How much was loaded in May 2026, on slips that stand?",
        KNOWN,
        model_id="m",
        client=None,
        check=False,
        later=(),
        engine=Writes(asked(rows_in=[LAST], period=MAY)),
        run_sql=ran(known=KNOWN, rows=ROWS),
        today=on(6, 30),
    )
    assert (a.status, a.rows) == ("answered", [["52"]])
    assert {"rows_in.unnamed", "rows_in.naming_ever"} <= {n.code for n in a.notes}


def test_the_relation_is_one_a_person_or_an_analysis_kept():
    """A pair kept only to be confirmed says nothing."""
    assert isinstance(ITSELF, JoinKnowledge)
    assert names_another(KNOWN, KNOWN.table(SLIPS)) == ("first_no", "slip_no")
    assert names_another(KNOWN, KNOWN.table(YARDS)) is None
