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

SLIPS, YARDS = "dw.slips", "dw.yards"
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
    rows, _ = counted(asked(rows_in=[LAST.model_copy(update={"filters": standing})]))
    assert rows == [(str(2 + 4 + 8 + 16 + 32),)]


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


def test_of_nobody_said_the_rows_that_name_it_are_all_that_can_be_meant():
    """Every slip of the yard is one of the yard's own: asked so, nothing would be asked."""
    rows, _ = counted(asked(rows_in=[RowsIn(table=SLIPS, present=False)]))
    assert rows == [("60",)]


def test_of_nobody_said_and_on_a_condition_it_is_whose_the_slips_are():
    """The slips of the yards with a void one: yard b's, as before the slips named each other."""
    void = [Condition(table=SLIPS, column="state", op="=", value="void")]
    rows, compiled = counted(asked(rows_in=[RowsIn(table=SLIPS, filters=void)]))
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
