"""What a question says beside a document's calculation it refers to by id (core/query/
restated_rows.py): the condition the calculation has already is said once, any other narrows
every figure of it alike, and one that can be read as either is sent back once, both readings
told, then read as it is written; one that leaves the calculation one number whatever the data
hold is sent back, then not answered.

Each case is read as an answer reads it: the references placed (read_held), the terms counted
as defined (with_definitions), compiled and run on DuckDB. `told` gives the figures, or the
code of what the writer is told in place of them; `kept` those of the same written again.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from itertools import product

import pytest
from test_query_semantics import (
    TODAY,
    _plain,
    _ran,
    column,
    compiled,
    join,
    loaded,
    on_duck,
    snapshot,
    table,
)

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.edit import SESSION_SOURCES
from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionRelation,
    DefinitionStructure,
    JoinKnowledge,
    MetricKnowledge,
    SameRows,
    TermKnowledge,
    TextForm,
)
from core.query.answer import answer
from core.query.defined_concepts import with_definitions
from core.query.document_held import document_id
from core.query.engines import Authored, ReplayEngine, SpecRequest
from core.query.held import HeldDefinition, class_id
from core.query.path import Path, PathAnswer
from core.query.plan import PlanRefusal, answer_rows
from core.query.plan.errors import Unsupported
from core.query.plan.same_rows import reads
from core.query.previous_answer import PreviousAnswer, following
from core.query.restated_rows import RowsTold, answer_notes, kept_among, names_own
from core.query.spec import Condition, Labels, Measure, QuerySpec
from core.query.spec_attempt import read_held
from core.query.spec_edit import SpecEdit

UNSETTLED, CONSTANT = "held.rows_unsettled", "held.rows_constant"
BESIDE = "held.beside_unsettled"
AT = datetime(2026, 7, 1, tzinfo=UTC)

MACHINES = table(
    "plant.machines",
    [
        column("machine_id", "string", "identifier"),
        column("line", "string", "code", values=["L1", "L2"]),
        column("site", "string", "code", values=["A", "B"]),
    ],
    role="dimension",
    key_columns=["machine_id"],
    key_verified=True,
)
REPAIR_COLUMNS = [
    column("repair_id", "string", "identifier"),
    column("machine_id", "string", "identifier"),
    column("rework", "string", "code", values=["Y", "N"]),
    column("kind", "string", "code", values=["tyre", "oil"]),
    column("status", "string", "code", values=["done", "open"]),
    column("hours", "double", "measure"),
    column("day", "date", "time"),
]
REPAIRS = table("plant.repairs", REPAIR_COLUMNS, key_columns=["repair_id"], key_verified=True)
POWER = table(
    "plant.power",
    [
        column("reading_id", "string", "identifier"),
        column("machine_id", "string", "identifier"),
        column("kwh", "double", "measure"),
        column("day", "date", "time"),
    ],
    key_columns=["reading_id"],
    key_verified=True,
)
JOINS = [
    join("plant.repairs", "plant.machines", ("machine_id", "machine_id")),
    join("plant.power", "plant.machines", ("machine_id", "machine_id")),
]


def repair(i, machine, rework, kind, status, hours):
    return (f"r{i}", machine, rework, kind, status, hours, date(2026, 7, i))


# 8 repairs, 2 of them reworks (r1, r4), 6 done; m1 and m2 of line L1 (5 repairs, both
# reworks), m3 of L2. 32 hours in all, 3 of rework.
ROWS = {
    "plant.machines": [("m1", "L1", "A"), ("m2", "L1", "B"), ("m3", "L2", "A")],
    "plant.repairs": [
        repair(1, "m1", "Y", "tyre", "done", 2.0),
        repair(2, "m1", "N", "tyre", "done", 4.0),
        repair(3, "m2", "N", "oil", "open", 6.0),
        repair(4, "m2", "Y", "oil", "done", 1.0),
        repair(5, "m3", "N", "tyre", "done", 3.0),
        repair(6, "m3", "N", "oil", "done", 5.0),
        repair(7, "m3", "N", "tyre", "open", 9.0),
        repair(8, "m1", "N", "oil", "done", 2.0),
    ],
    "plant.power": [
        ("p1", "m1", 60.0, date(2026, 7, 1)),
        ("p2", "m1", 20.0, date(2026, 7, 2)),
        ("p3", "m2", 50.0, date(2026, 7, 3)),
        ("p4", "m3", 5.0, date(2026, 7, 4)),
    ],
}


def cond(name, op, value, table_="plant.repairs", **more):
    return {"table": table_, "column": name, "op": op, "value": value, **more}


def on_machine(name, op, value, **more):
    return cond(name, op, value, "plant.machines", **more)


def count(label, *filters, **more):
    return {
        "aggregation": "count",
        "table": "plant.repairs",
        "label": label,
        "filters": list(filters),
        **more,
    }


def hours(label, *filters):
    return {
        "aggregation": "sum",
        "table": "plant.repairs",
        "column": "hours",
        "label": label,
        "filters": list(filters),
    }


def powered(op, kwh):
    """Of the machines with a reading of so many kWh."""
    return {"table": "plant.power", "filters": [cond("kwh", op, kwh, "plant.power")]}


def definition(name, word, *figures, op="ratio", table_="plant.repairs"):
    """A document's calculation: `op` of its two figures, or its one figure alone."""
    own = [{"derive": {"op": op, "of": 0, "other": 1}, "label": word}] if len(figures) > 1 else []
    return HeldDefinition(
        id=f"doc:{name:0>8}",
        term=word,
        kind="measures",
        table=table_,
        measures=[*figures, *own],
        words=word,
        whole=True,
    )


REWORK, DONE = cond("rework", "=", "Y"), cond("status", "=", "done")
TYRE, OIL = cond("kind", "=", "tyre"), cond("kind", "=", "oil")
L1, L2 = on_machine("line", "=", "L1"), on_machine("line", "=", "L2")
LONG_ENOUGH, LONG_HOURS = cond("hours", ">=", "5"), cond("hours", ">=", "2")

RATE = definition("a", "재작업률", count("rework", REWORK), count("repairs"))  # 2/8
LONG = definition("c", "장시간비율", count("long", LONG_ENOUGH), count("repairs"))  # 3/8
L1_SHARE = definition("b", "일라인비중", count("l1", L1), count("repairs"))  # 5/8
TYRE_RATE = definition("f", "타이어재작업률", count("r", REWORK, TYRE), count("t", TYRE))  # 1/4
DONE_RATE = definition("12", "완료재작업률", count("r", REWORK, DONE), count("d", DONE))  # 2/6
PER_DONE = definition("21", "완료 건당 시간", hours("hours"), count("done", DONE))  # 32/6
PER_REWORK = definition("22", "재작업 1건당 수리 건수", count("n"), count("r", REWORK))  # 4
KWH = definition(  # 135/8
    "d",
    "건당전력",
    {"aggregation": "sum", "table": "plant.power", "column": "kwh", "label": "kwh"},
    count("repairs"),
)


def of_document(held):
    return TermKnowledge(
        term=held.term,
        meaning=held.words,
        source="document:guide",
        added_by="u",
        added_at=AT,
        held=held.model_dump(mode="json"),
    )


def concept(name, *conditions, on="plant.repairs", **more):
    return TermKnowledge(
        term=name,
        meaning=name,
        source="u",
        added_by="u",
        added_at=AT,
        structure=DefinitionStructure(
            table=on, conditions=[DefinitionCondition(**c) for c in conditions]
        ),
        **more,
    )


def urgent(condition):
    """A condition held by its id (d1), as a person said it."""
    held = HeldDefinition(
        id="d1",
        term="급한 건",
        kind="condition",
        table="plant.repairs",
        condition=condition,
        words="?",
        whole=True,
    )
    return of_document(held).model_copy(update={"source": SESSION_SOURCES[0]})


REWORKED = concept("재작업", REWORK)
CONCEPTS = [
    REWORKED,
    concept("완료", DONE),
    concept("타이어", TYRE),
    concept("완료재작업", REWORK, DONE),
    concept("일라인", L1, on="plant.machines"),
]
VIEW = snapshot([MACHINES, REPAIRS, POWER], JOINS)


def world(*held, terms=CONCEPTS, view=VIEW):
    return view.model_copy(update={"terms": [*map(of_document, held), *terms]})


def with_columns(held, *columns, rows=None):
    """`held` where the repairs' columns are known so, and their table read whole (`rows`)."""
    by_name = {c.name: c for c in columns}
    known = [by_name.get(c.name, c) for c in REPAIR_COLUMNS]
    repairs = REPAIRS.model_copy(update={"columns": known, "rows": rows})
    return world(held, view=snapshot([MACHINES, repairs, POWER], JOINS))


def ref(held, label="x", **said):
    return {"definition": held.id, "label": label, **said}


def spec(*measures, **more):
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **more})


def told(view, asked, question, data=ROWS):
    """The answer's rows, or the code of what the writer is told in place of them. Written so
    again, what asks for either of two readings is one of them (`kept`), and any other is
    refused by its code; the person is told so of the first where the writer can be told
    nothing more."""
    read = read_held(view, asked, question, may_send_back=True)
    if read.correction is None:
        return counted(view, read, question, data)
    codes_told = [x.partition("]")[0] for x in read.correction.split("\n[")]
    code = codes_told[0].removeprefix("[")
    refused = read_held(view, asked, question, may_send_back=False).refused
    assert refused is not None and refused[0] == code
    again = read_held(view, asked, question, may_send_back=False, rows_told=read.rows_told)
    last = codes_told[-1].removeprefix("[")
    assert (None if last == UNSETTLED else last) == (again.refused and again.refused[0])
    return code


def kept(view, asked, question, data=ROWS):
    """The rows answered where the writer, told both readings of what it says beside a
    definition, writes the same again."""
    read = read_held(view, asked, question, may_send_back=True)
    assert read.correction is not None and read.correction.startswith(f"[{UNSETTLED}]")
    again = read_held(view, asked, question, may_send_back=False, rows_told=read.rows_told)
    return counted(view, again, question, data)


def counted(view, read, question, data=ROWS):
    """The rows of a reading whose references are placed, or the code of its refusal."""
    assert (read.correction, read.refused, read.unplanned) == (None, None, None)
    defined = with_definitions(view, read.spec, question, TODAY)
    if defined.refused is not None:
        return defined.refused.code
    try:
        plan = compiled(view, defined.spec)
    except (PlanRefusal, Unsupported) as refused:
        return refused.code
    got, _ = answer_rows(plan, [list(r) for r in _ran(loaded(view, data), plan.sql)])
    return [tuple(_plain(v) for v in row) for row in got]


def figure(view, asked, question, data=ROWS):
    """The first figure of a one-row answer, or the code told in place of it."""
    found = told(view, asked, question, data)
    return found if isinstance(found, str) else pytest.approx(found[0][0], abs=5e-4)


def noted(view, asked, question):
    """The notes of a reading, each its code and what it says."""
    read = read_held(view, asked, question, may_send_back=True)
    assert read.correction is None
    return [(n.code, dict(n.params)) for n in read.notes]


ALONE = "재작업률은?"  # the term's word said as a part of the definition's name alone
OF_THEM = "재작업 건의 재작업률은?"  # said beside it too

# One condition written each way a spec may write it, and what it keeps of rework (Y, N).
SAME_AS_REWORK = [
    [REWORK],
    [cond("rework", "in", ["Y"])],
    [{"any_of": [REWORK, REWORK]}],
    [{"all_of": [REWORK, cond("rework", "in", ["Y", "N"])]}],
    [{"none_of": [{"none_of": [REWORK]}]}],
    [cond("rework", "=", "Y", via=[])],
    [cond("rework", "between", ["Y", "Y"])],
    [cond("rework", "like", "Y")],
    [cond("rework", "=", "Y ")],
    [REWORK, cond("rework", "!=", "N")],
]


@pytest.mark.parametrize("question", [ALONE, OF_THEM])
@pytest.mark.parametrize("filters", SAME_AS_REWORK)
def test_the_numerators_condition_said_again_leaves_the_rate_as_it_is(filters, question):
    view = world(RATE)
    assert figure(view, spec(ref(RATE)), question) == 0.25
    assert figure(view, spec(ref(RATE, filters=filters)), question) == 0.25
    assert figure(view, spec(ref(RATE), filters=filters), question) == 0.25


@pytest.mark.parametrize("question", [ALONE, OF_THEM])
@pytest.mark.parametrize("name", ["재작업", "재작업률"])
def test_the_numerators_term_said_again_leaves_the_rate_as_it_is(name, question):
    view = world(RATE)
    assert figure(view, spec(ref(RATE, used_terms=[name])), question) == 0.25
    assert figure(view, spec(ref(RATE), used_terms=[name]), question) == 0.25


@pytest.mark.parametrize(
    ("said", "code"),
    [
        # Rows of no value, and of a value not listed, are of these and not of the numerator.
        ({"filters": [cond("rework", "!=", "N")]}, UNSETTLED),
        ({"filters": [cond("rework", "not in", ["N"])]}, UNSETTLED),
        ({"filters": [{"none_of": [cond("rework", "=", "N")]}]}, UNSETTLED),
        ({"filters": [cond("rework", ">", "N")]}, UNSETTLED),
        # No rework is left to count: 0 whatever the data hold.
        ({"filters": [cond("rework", "=", "y")]}, CONSTANT),
        ({"filters": [cond("rework", "=", "N")]}, CONSTANT),
        ({"filters": [cond("rework", "is null", "")]}, CONSTANT),
        ({"excluded_terms": ["재작업"]}, CONSTANT),
        ({"filters": [{"any_of": [cond("rework", "=", "N"), L1]}, L2]}, CONSTANT),
        # Reworks alone are left on both sides: 1 whatever the data hold.
        ({"used_terms": ["완료재작업"]}, CONSTANT),
        # No row at all is of these: told as any question saying so is.
        ({"filters": [REWORK, cond("rework", "=", "N")]}, "spec.contradiction"),
        ({"filters": [L1, REWORK, cond("rework", "=", "N")]}, "spec.contradiction"),
        # Nor is a column, or a table, that is not there.
        ({"filters": [cond("shift", "=", "1")]}, "column.unknown"),
        ({"filters": [cond("shift", "=", "1", "plant.shifts")]}, "table.unknown"),
    ],
)
def test_a_reading_the_values_cannot_tell_or_of_one_number_is_sent_back(said, code):
    view = world(RATE)
    assert told(view, spec(ref(RATE, **said)), OF_THEM) == code
    assert told(view, spec(ref(RATE), **said), OF_THEM) == code


def test_rows_of_no_value_and_values_not_listed_are_why():
    """The same condition gives 2 of 4 here, and 2 of 2 on the rows above: neither is the
    rate (2 of 10), and the knowledge says neither that such rows are nor that none is."""
    view, other = world(RATE), spec(ref(RATE, filters=[cond("rework", "!=", "N")]))
    more = [repair(9, "m1", None, "oil", "done", 1.0), repair(10, "m1", "P", "oil", "done", 1.0)]
    data = {**ROWS, "plant.repairs": [*ROWS["plant.repairs"], *more]}
    assert figure(view, spec(ref(RATE)), ALONE, data) == 0.2
    assert told(view, other, ALONE, data) == UNSETTLED


@pytest.mark.parametrize(
    ("said", "value"),
    [
        ({"filters": [L1]}, 0.4),
        ({"used_terms": ["일라인"]}, 0.4),
        ({"filters": [on_machine("line", "!=", "L1")]}, 0.0),
        ({"excluded_terms": ["일라인"]}, 0.0),
        ({"filters": [TYRE]}, 0.25),
        ({"filters": [DONE]}, 1 / 3),
        ({"filters": [LONG_ENOUGH]}, 0.0),
        ({"filters": [cond("rework", "in", ["Y", "N"])]}, 0.25),
        ({"filters": [{"any_of": [REWORK, TYRE]}]}, 0.4),
        ({"rows_in": [powered(">", "10")]}, 0.4),
    ],
)
def test_any_other_condition_narrows_both_figures(said, value):
    assert figure(world(RATE), spec(ref(RATE, **said)), "일라인의 재작업률은?") == value


def test_two_references_each_on_its_own_rows():
    two = spec(
        ref(RATE, "all"),
        ref(RATE, "a", filters=[L1]),
        ref(RATE, "b", used_terms=["재작업"], filters=[on_machine("line", "=", "L2")]),
    )
    [row] = told(world(RATE), two, OF_THEM)
    assert row[:3] == (0.25, 0.4, 0.0)


@pytest.mark.parametrize(
    "said",
    [
        {"used_terms": ["재작업"], "filters": [L1]},
        {"used_terms": ["재작업", "일라인"]},
        {"filters": [REWORK, L1]},
        {"filters": [{"all_of": [L1, REWORK]}]},
    ],
)
def test_said_again_with_another_condition_the_other_alone_narrows(said):
    view, question = world(RATE), "일라인 재작업 건의 재작업률은?"
    assert figure(view, spec(ref(RATE, **said)), question) == 0.4
    by_line = [{"table": "plant.machines", "column": "line", "label": "line"}]
    asked = spec(ref(RATE), dimensions=by_line, **said)
    assert [r[:2] for r in told(view, asked, question)] == [("L1", 0.4)]


DONE_SHARE = definition("28", "완료비율", count("d", DONE), count("n"))  # 6/8, 6/9 with r9
STATUS = column("status", "string", "code", values=["done", "open", "wait"])
WAITING = {
    **ROWS,
    "plant.repairs": [*ROWS["plant.repairs"], repair(9, "m1", "N", "oil", "wait", 1)],
}
IN_HAND = cond("status", "in", ["done", "open"])


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ({}, 6 / 9),
        ({"filters": [DONE]}, 6 / 9),
        # Of those done or open, the done: what is no condition of the definition holds.
        ({"filters": [IN_HAND]}, 6 / 8),
        ({"filters": [DONE, IN_HAND]}, 6 / 8),
        ({"used_terms": ["완료"], "filters": [IN_HAND]}, 6 / 8),
        ({"filters": [DONE, cond("status", "!=", "open")]}, 6 / 7),
        # Said twice, each its own way.
        ({"filters": [DONE, cond("status", "like", "done")]}, 6 / 9),
        ({"used_terms": ["완료"], "filters": [DONE]}, 6 / 9),
        # The definition's together, neither of them alone: which narrows is not said, and
        # both leave the done alone.
        ({"filters": [IN_HAND, cond("status", "in", ["done", "wait"])]}, CONSTANT),
    ],
)
def test_the_part_said_again_is_left_out_and_the_rest_narrows(said, answer):
    view = with_columns(DONE_SHARE, STATUS)
    assert figure(view, spec(ref(DONE_SHARE, **said)), "?", WAITING) == answer


def test_by_line_a_rate_of_no_rework_is_zero_not_empty():
    by_line = [{"table": "plant.machines", "column": "line", "label": "line"}]
    asked = spec(ref(RATE, used_terms=["재작업"]), dimensions=by_line)
    assert sorted(r[:2] for r in told(world(RATE), asked, OF_THEM)) == [("L1", 0.4), ("L2", 0.0)]


# A condition of numbers: the same rows whatever numbers the column may hold, or not known.


def hours_of(type_):
    return with_columns(LONG, column("hours", type_, "measure"))


@pytest.mark.parametrize("type_", ["double", "int", "decimal(10,2)"])
@pytest.mark.parametrize(
    "filters",
    [
        [LONG_ENOUGH],
        [cond("hours", ">=", "5.0")],
        [{"all_of": [LONG_ENOUGH, cond("hours", ">=", "5")]}],
        [{"none_of": [cond("hours", "<", "5"), cond("hours", "is null", "")]}],
    ],
)
def test_the_same_number_said_again_leaves_the_share_as_it_is(filters, type_):
    assert figure(hours_of(type_), spec(ref(LONG, filters=filters)), "장시간비율은?") == 0.375


WIDE_BOUNDS = [
    cond("hours", op, value) for op, value in ((">", "0"), (">", "0.5"), ("<", "100"), ("<", "90"))
]


@pytest.mark.parametrize(
    ("type_", "filters", "answer"),
    [
        # Between 4 and 5 a whole number holds none, a double may.
        ("int", [cond("hours", ">", "4")], 0.375),
        ("double", [cond("hours", ">", "4")], UNSETTLED),
        ("decimal(10,2)", [cond("hours", ">", "4")], UNSETTLED),
        ("decimal(10,2)", [cond("hours", ">", "4.99")], 0.375),
        ("decimal(10,2)", [cond("hours", ">", "4.98")], 1.0),
        ("double", [cond("hours", ">", "4.99")], UNSETTLED),
        # 5 itself, called by both: it is the one thing they differ by, and all past it are long.
        ("double", [cond("hours", ">", "5")], CONSTANT),
        ("int", [cond("hours", ">", "5")], CONSTANT),
        ("double", [cond("hours", ">=", "5시간")], UNSETTLED),
        # Repairs of 4 hours are among these and are not long: a narrowing.
        ("double", [cond("hours", ">", "3")], 0.75),
        ("int", [cond("hours", ">", "3")], 0.75),
        ("double", [cond("hours", "<", "9")], 2 / 7),
        # Said again with another bound: of those up to 8 hours, and of 3 and more.
        ("double", [LONG_ENOUGH, cond("hours", "<=", "100")], 0.375),
        ("double", [LONG_ENOUGH, cond("hours", "<=", "8")], 2 / 7),
        ("double", [{"all_of": [cond("hours", ">", "3"), LONG_ENOUGH]}], 0.75),
        # Up to four together are tried in every part.
        ("double", [LONG_ENOUGH, *WIDE_BOUNDS[:3]], 0.375),
        ("double", [LONG_ENOUGH, *WIDE_BOUNDS], CONSTANT),
        ("double", WIDE_BOUNDS, 0.375),
        ("double", [*WIDE_BOUNDS, cond("hours", "<", "80")], UNSETTLED),
        # Long ones alone, on both sides.
        ("double", [cond("hours", "between", ["5", "999"])], CONSTANT),
        ("double", [cond("hours", ">", "6")], CONSTANT),
        ("double", [cond("hours", "<", "5")], CONSTANT),
    ],
)
def test_another_number_narrows_or_is_sent_back(type_, filters, answer):
    found = figure(hours_of(type_), spec(ref(LONG, filters=filters)), "장시간비율은?")
    assert found == answer


def test_a_bound_both_figures_have_and_its_last_number():
    """Of the long repairs those up to 5 hours: the ones of 5, none of them a rework."""
    held = definition(
        "42", "장시간재작업률", count("r", REWORK, LONG_ENOUGH), count("n", LONG_ENOUGH)
    )
    assert figure(world(held), spec(ref(held)), "?") == 0.0
    assert figure(world(held), spec(ref(held, filters=[cond("hours", "<=", "5")])), "?") == 0.0


# A condition on a joined table, by its relationship.


@pytest.mark.parametrize("via", [[], [JOINS[0].id]])
def test_the_one_relationship_named_or_not_is_the_same_condition(via):
    again = spec(ref(L1_SHARE, filters=[on_machine("line", "=", "L1", via=via)]))
    assert figure(world(L1_SHARE), again, "일라인비중은?") == 0.625
    assert figure(world(L1_SHARE), spec(ref(L1_SHARE, used_terms=["일라인"])), "?") == 0.625
    other = spec(ref(L1_SHARE, filters=[on_machine("line", "!=", "L2")]))
    assert told(world(L1_SHARE), other, "?") == UNSETTLED


@pytest.mark.parametrize("via", [[], [JOINS[0].id]])
def test_nor_does_naming_it_tell_apart_a_condition_only_itself_is_compared_with(via):
    """The repairs of a machine set up by 2020, a day written as text: each is one of these."""
    machines = MACHINES.model_copy(
        update={"columns": [*MACHINES.columns, column("since", "string", "time")]}
    )
    old = on_machine("since", "<=", "2020-12-31")
    share = definition("71", "노후비중", count("o", old), count("n"))
    view = world(share, view=snapshot([machines, REPAIRS, POWER], JOINS))
    since = ["2019-01-01", "2021-05-01", "2020-03-01"]
    rows = [(*m, day) for m, day in zip(ROWS["plant.machines"], since, strict=True)]
    again = spec(ref(share, filters=[old | {"via": via}]))
    assert figure(view, again, "?", {**ROWS, "plant.machines": rows}) == 0.75


def relationship(name, child_column):
    return JoinKnowledge(
        id=name,
        child_table="plant.repairs",
        parent_table="plant.machines",
        pairs=[(child_column, "machine_id")],
        cardinality="N:1",
        inner_safe=True,
    )


def of_two_ways(*held):
    """A repair is of the machine it is on now, and of the one it was on before."""
    repairs = REPAIRS.model_copy(
        update={"columns": [*REPAIR_COLUMNS, column("old_machine_id", "string", "identifier")]}
    )
    ways = [relationship("now", "machine_id"), relationship("old", "old_machine_id")]
    return world(*held, view=snapshot([MACHINES, repairs, POWER], ways))


def of_l1(via):
    return on_machine("line", "=", "L1", via=[via])


# The repairs of L1 now for each of L1 then, r1 to r4 then: 5/4.
MOVED = definition("41", "이동비율", count("l1", of_l1("now")), count("then", of_l1("old")))
MOVED_ROWS = {
    **ROWS,
    "plant.repairs": [
        (*r, m) for r, m in zip(ROWS["plant.repairs"], [*["m1"] * 4, *["m3"] * 4], strict=True)
    ],
}


def test_of_two_relationships_the_condition_is_the_same_only_by_the_same_one():
    """r1 to r8 are repaired on m1 to m3 now, and were all on m3 (of L2) before."""
    share = definition("16", "일라인비중", count("l1", of_l1("now")), count("n"))
    view = of_two_ways(share, RATE)
    data = {**ROWS, "plant.repairs": [(*r, "m3") for r in ROWS["plant.repairs"]]}

    def said(*via):
        return spec(ref(share, filters=[on_machine("line", "=", "L1", via=list(via))]))

    asked = "일라인비중은?"
    assert figure(view, spec(ref(share)), asked, data) == 0.625
    assert figure(view, said("now"), asked, data) == 0.625
    assert told(view, said(), asked, data) == UNSETTLED  # which of the two is not said
    # Of the repairs whose machine was of L1 then (none here): a number of its own.
    assert told(view, said("old"), asked, data) == [(None, 0, 0)]
    # Beside a rate of neither, the relationship is asked for as for any other condition.
    assert told(view, spec(ref(RATE, filters=[L1])), ALONE, data) == "path.ambiguous"
    # The repairs of L1 now for each of L1 then: either is a condition of one figure alone.
    view = of_two_ways(MOVED)
    assert figure(view, spec(ref(MOVED)), "?", MOVED_ROWS) == 5 / 4
    for via in ("now", "old"):
        asked = spec(ref(MOVED, filters=[of_l1(via)]))
        assert told(view, asked, "?", MOVED_ROWS) == UNSETTLED


def of_ways_read_as_one(*held):
    """Both take every repair to one machine, as an analysis reads them (plan/same_rows.py)."""
    view = of_two_ways(*held)
    one = SameRows(
        table="plant.repairs", other_table="plant.machines", paths=[[j.id] for j in view.joins],
        read=[reads([j]) for j in view.joins], rows=400, met=400,
    )  # fmt: skip
    return view.model_copy(update={"same_rows": [one]})


SAME_MACHINE = {**ROWS, "plant.repairs": [(*r, r[1]) for r in ROWS["plant.repairs"]]}
NAMED = [{}, *({"filters": [of_l1(way)]} for way in ("now", "old"))]


@pytest.mark.parametrize("said", [*NAMED, {"filters": [L1]}, {"used_terms": ["일라인"]}])
@pytest.mark.parametrize("mine", [of_l1("now"), of_l1("old"), L1])
def test_of_relationships_read_as_one_what_names_none_is_of_the_one_named_beside_it(mine, said):
    """A condition of neither is the definition's own, by whichever it is written there. Two
    that are named are two roles."""
    share = definition("16", "일라인비중", count("l1", mine), count("n"))
    view = of_ways_read_as_one(share)
    asked = [Condition(**c) for c in said.get("filters", [])]
    roles = {c.via[0] for c in (Condition(**mine), *asked) if c.via} == {"now", "old"}
    answer = figure(view, spec(ref(share, **said)), "일라인비중은?", SAME_MACHINE)
    assert answer == (1.0 if roles else 0.625)
    if asked:
        of = [Condition(**mine)]
        assert kept_among(view, "plant.repairs", asked, of) is (None if roles else True)
    # Nor does its term, said in the definition's name alone, narrow what is counted beside it.
    [term] = [t for t in CONCEPTS if t.term == "일라인"]
    assert names_own(view, {share.id: share}, [share], "일라인비중은?", [term]) == [term]


@pytest.mark.parametrize(("mine", "other"), [("now", "old"), ("old", "now")])
def test_where_both_of_them_are_named_one_that_is_not_is_of_neither(mine, other):
    """ "Of what was on a machine of site A before, the share of L1": the L1 the question says
    is of the machine now or then, two roles by now, and nothing says which."""
    share = definition("16", "일라인비중", count("l1", of_l1(mine)), count("n"))
    view, site = of_ways_read_as_one(share), on_machine("site", "=", "A", via=[other])
    asked = spec(ref(share, filters=[site, L1]))
    assert told(view, asked, "일라인비중은?", SAME_MACHINE) == UNSETTLED
    assert told(view, spec(ref(share, filters=[site])), "?", SAME_MACHINE) == [(0.5, 3, 6)]


@pytest.mark.parametrize("mine", [None, "now", "old"])
def test_nor_is_one_of_the_whole_question_where_both_are_named(mine):
    """2026-12-25: said of the question, and not of the figure, it was taken as written: the plan
    read it by the definition's relationship, L1 of L1, and the share was 1."""
    share = definition("16", "일라인비중", count("l1", of_l1(mine) if mine else L1), count("n"))
    as_one, apart = of_ways_read_as_one(share), of_two_ways(share)
    for site, beside in product((None, "now", "old"), repeat=2):
        on_a = [on_machine("site", "=", "A", via=[site])] if site else []
        of_it = [count("beside", of_l1(beside))] if beside else []
        named = {way for way in (mine, site, beside) if way}
        for said in (
            spec(ref(share), *of_it, filters=[L1, *on_a]),
            spec(ref(share), *of_it, filters=[{"all_of": [*on_a, L1]}]),
            spec(ref(share, filters=[L1]), *of_it, filters=on_a),
        ):
            found = told(as_one, said, "일라인비중은?", SAME_MACHINE)
            if mine and len(named) > 1:
                assert found == UNSETTLED
            else:  # one that names none is what the definition's own is, that names none too
                assert found[0][0] == (0.5 if site else 0.625)
        # No analysis read the two as one: which it is by is asked of the person, as before.
        said = spec(ref(share), *of_it, filters=[L1, *on_a])
        assert told(apart, said, "일라인비중은?", SAME_MACHINE) == "path.ambiguous"


@pytest.mark.parametrize("beside", [None, "none", "old"])
@pytest.mark.parametrize("mine", ["now", "old"])
def test_a_number_a_document_defines_is_one_figure_with_all_it_is_computed_of(mine, beside):
    """ "Of the repairs at site A, the share of L1": the definition's L1 is of the machine then,
    and so is the site, which names neither. What the share is over names none, and is a part of
    it: no figure asked for beside it. One that is, and names none or the other, leaves the site
    to be read as where the question names neither."""
    share = definition("16", "일라인비중", count("l1", of_l1(mine)), count("n"))
    more = {"none": [count("수리")], "old": [count("전에 일라인", of_l1("old"))]}.get(beside, [])
    asked = spec(ref(share), *more, filters=[on_machine("site", "=", "A")])
    found, _ = answered(of_ways_read_as_one(share), "?", asked, data=MOVED_ROWS)
    lines = {m[0]: m[1] for m in ROWS["plant.machines"]}
    sites = {m[0]: m[2] for m in ROWS["plant.machines"]}
    machine = {"now": lambda r: r[1], "old": lambda r: r[-1]}
    # The one the plan follows where the question names none is the machine now.
    of = machine[mine if beside in (None, mine) else "now"]
    kept = [r for r in MOVED_ROWS["plant.repairs"] if sites[of(r)] == "A"]
    share_of = sum(lines[machine[mine](r)] == "L1" for r in kept) / len(kept)
    assert float(found.rows[0][0]) == pytest.approx(share_of, abs=5e-4)


@pytest.mark.parametrize(
    ("said", "kept", "found"),
    [
        ([{"used_terms": ["재작업"]}], [REWORK], True),
        ([{"excluded_terms": ["재작업"]}], [REWORK], False),
        ([{"used_terms": ["완료"]}], [REWORK], None),
        ([{"filters": [TYRE]}, {"filters": [REWORK]}], [REWORK, TYRE], True),
        ([{"filters": [TYRE]}, {"filters": [REWORK]}], [REWORK, OIL], False),
        ([{"filters": [TYRE]}], [REWORK, TYRE], None),
        ([{}], [REWORK], None),
        ([{}], [], True),
        # By the values it keeps, not by how it is written.
        ([{"filters": [{"none_of": [cond("rework", "!=", "Y")]}]}], [REWORK], True),
        ([{"filters": [cond("rework", "in", ["Y"])]}], [REWORK], True),
        ([{"filters": [L1]}], [L1], True),
        ([{"filters": [L2]}], [L1], False),
    ],
)
def test_whether_all_that_is_said_keeps_only_what_other_conditions_keep(said, kept, found):
    """The question and a figure of it, each saying its own, beside conditions held elsewhere."""
    of = [spec(count("n"), **said[0]), *(Measure(**count("m", **more)) for more in said[1:])]
    kept = [Condition(**c) for c in kept]
    assert kept_among(world(), "plant.repairs", of, kept) is found
    alone = [c for x in said for c in x.get("filters", []) if "column" in c]
    if alone:
        of = [Condition(**c) for c in alone]
        assert kept_among(world(), "plant.repairs", of, kept) is found


def test_a_condition_left_out_leaves_out_its_relationship_and_no_other():
    """Told both readings, the writer leaves the condition out and is answered as defined: the
    relationship it said it by goes with it. Every other it chose is kept, each where it was."""
    view, line = of_two_ways(MOVED), count("l1", of_l1("now"))
    asked = spec(ref(MOVED, "이동비율", filters=[of_l1("old")]), line)

    def then(*again):
        question = "이동비율과 지금 일라인의 수리 건수는?"
        return answered(view, question, asked, *again, data=MOVED_ROWS)

    found, readings = then(spec(ref(MOVED, "이동비율"), line))
    assert (found.status, readings) == ("answered", 2)
    assert dict(zip(found.columns, found.rows[0], strict=True)) == {
        "이동비율": "1.25",
        "l1": "5",
        "then": "4",
    }
    # Written so again, it is of those rows: r1 to r4, each of L1 now too.
    found, readings = then()
    assert (found.status, readings, found.rows[0][:2]) == ("answered", 2, ["1.0", "5"])
    for other in (count("l1", of_l1("old")), count("l1")):
        found, readings = then(spec(ref(MOVED, "이동비율"), other))
        assert (found.refusal.code, readings) == ("spec.relationship_unkept", 2)


OF_JULY = {"stated": [{"kind": "period", "quote": "2026년 7월"}], "time_sense": "period"}
JULY = [cond("day", "between", ["2026-07-01", "2026-07-31"])]
JUNE = ("r9", "m1", "N", "oil", "done", 100.0, date(2026, 6, 30), "m1")
MOVED_SINCE_JUNE = {**MOVED_ROWS, "plant.repairs": [*MOVED_ROWS["plant.repairs"], JUNE]}


def test_a_condition_left_out_stays_out_of_the_reading_sent_back_after_it():
    """Told of its rows the writer leaves a condition out, and is then told of the month no date
    of it holds. The next reading keeps the relationship the one before it chose, and says
    nothing of the one left out: said again, or another in its place, it is not run."""
    view, now = of_two_ways(MOVED), count("l1", of_l1("now"))

    def moved(*beside, line=now, on=JULY):
        return spec(ref(MOVED, "이동비율", filters=[*beside]), line, **OF_JULY, filters=on)

    def then(third):
        question = "2026년 7월의 이동비율과 지금 일라인의 수리 건수는?"
        first, second = moved(of_l1("old"), on=[]), moved(on=[])
        return answered(view, question, first, second, third, data=MOVED_SINCE_JUNE)

    found, readings = then(moved())
    assert (found.status, readings, found.rows[0]) == ("answered", 3, ["1.25", "5", "4"])
    for third in (moved(of_l1("old")), moved(line=count("l1", of_l1("old")))):
        found, readings = then(third)
        assert (found.refusal.code, readings) == ("spec.relationship_unkept", 3)


def test_a_relationship_is_first_chosen_by_no_reading_sent_back():
    """The first refers to a definition of two relationships and is told of the month; the next to
    one of none, and is told of its rows. A third that chooses one of the two is another question's:
    not run, as it is not on the reading right after the first."""
    view = of_two_ways(MOVED, RATE)

    def of_rework(*beside):
        return spec(ref(RATE, "재작업률", filters=[*beside]), **OF_JULY, filters=JULY)

    first, second = spec(ref(MOVED, "이동비율"), **OF_JULY), of_rework(cond("rework", "!=", "N"))
    for third, end in ((of_rework(), "answered"), (of_rework(of_l1("now")), "not_answerable")):
        question, data = "2026년 7월의 재작업률은?", MOVED_SINCE_JUNE
        found, readings = answered(view, question, first, second, third, data=data)
        assert (found.status, readings) == (end, 3)
    assert found.refusal.code == "spec.relationship_unkept"


# Definitions of other shapes.


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ({}, 0.25),
        ({"filters": [TYRE]}, 0.25),
        ({"used_terms": ["타이어"]}, 0.25),
        ({"filters": [cond("kind", "!=", "oil")]}, 0.25),
        ({"filters": [REWORK]}, 0.25),
        ({"filters": [{"all_of": [REWORK, TYRE]}]}, 0.25),
        ({"used_terms": ["재작업", "타이어"]}, 0.25),
        ({"filters": [DONE]}, 1 / 3),
        ({"filters": [REWORK, DONE]}, 1 / 3),
        ({"filters": [OIL]}, CONSTANT),
    ],
)
def test_a_condition_both_figures_have_and_the_numerators_own(said, answer):
    assert figure(world(TYRE_RATE), spec(ref(TYRE_RATE, **said)), "?") == answer


@pytest.mark.parametrize(
    "own", [{"filters": [{"all_of": [REWORK, DONE]}]}, {"used_terms": ["완료재작업"]}]
)
@pytest.mark.parametrize("beside", [[], [DONE], [REWORK], [REWORK, DONE]])
def test_conditions_a_definition_writes_as_one_are_each_its_own(beside, own):
    held = definition("37", "완료재작업률", count("r") | own, count("d", DONE))
    assert figure(world(held), spec(ref(held, filters=beside)), "?") == 1 / 3


@pytest.mark.parametrize(
    ("type_", "said", "answer"),
    [
        ("int", [], 0.0),
        ("int", [LONG_ENOUGH], 0.0),
        ("int", [REWORK], 0.0),
        ("int", [LONG_ENOUGH, L2], 0.0),
        # Of a double the two are not one condition: 4.5 is between them.
        ("double", [LONG_ENOUGH], UNSETTLED),
    ],
)
def test_one_condition_by_two_writings_is_what_both_figures_have(type_, said, answer):
    long = cond("hours", ">", "4")
    held = definition("42", "장시간재작업률", count("r", REWORK, long), count("n", LONG_ENOUGH))
    view = with_columns(held, column("hours", type_, "measure"))
    assert figure(view, spec(ref(held, filters=said)), "?") == answer


@pytest.mark.parametrize("name", ["완료재작업", "완료", "재작업"])
def test_a_term_of_both_conditions_of_the_numerator_is_said_once(name):
    again = spec(ref(DONE_RATE, used_terms=[name]))
    assert figure(world(DONE_RATE), again, "완료재작업률은?") == 1 / 3
    assert figure(world(DONE_RATE), again, "그 비율은?") == 1 / 3


def test_a_term_of_what_is_near_is_not_told_by_the_rows_own_values():
    """The repairs of a machine of L1 near another: its line is what the share is of."""
    near = concept("근처 설비", L1, on="plant.machines")
    near.structure.relations = [
        DefinitionRelation(relation="near", target_kind="concept", target="plant.machines")
    ]
    view = world(L1_SHARE, terms=[*CONCEPTS, near])
    assert told(view, spec(ref(L1_SHARE, used_terms=["근처 설비"])), "?") == UNSETTLED


def test_a_value_entered_that_day_and_one_held_that_day_are_two_conditions():
    entered, holding = (cond("status", "=", "open", reading=x) for x in ("entries", "holders"))
    held = definition("81", "미결전환율", count("o", entered), count("n"))
    view = world(held)

    def read(said):
        return read_held(view, spec(ref(held, filters=[said])), "?", may_send_back=True)

    assert [n.code for n in read(entered).notes] == ["held.restated"]
    assert read(holding).correction.startswith(f"[{UNSETTLED}]")


def test_the_definitions_own_term_and_rows_said_again():
    own = definition("14", "재작업률", count("r", used_terms=["재작업"]), count("n"))
    assert figure(world(own), spec(ref(own)), "?") == 0.25
    assert figure(world(own), spec(ref(own, used_terms=["재작업"])), "?") == 0.25
    assert figure(world(own), spec(ref(own, filters=[REWORK])), "?") == 0.25
    assert figure(world(own), spec(ref(own, filters=[L1])), "?") == 0.4
    share = definition("15", "고전력비율", count("p", rows_in=[powered(">=", "50")]), count("n"))
    assert figure(world(share), spec(ref(share)), "?") == 0.625
    assert figure(world(share), spec(ref(share, rows_in=[powered(">=", "50")])), "?") == 0.625
    assert told(world(share), spec(ref(share, rows_in=[powered(">=", "10")])), "?") == UNSETTLED
    none = powered(">=", "50") | {"present": False}
    assert told(world(share), spec(ref(share, rows_in=[none])), "?") == CONSTANT


def test_the_rows_a_condition_asks_of_its_thing_are_those_required_by_themselves():
    """A repair of a machine of so many kWh, told by a condition of the repair: said again it is
    the share's own, and of fewer kWh, or of none, another rule of the same rows."""

    def powerful(kwh, **more):
        return {"thing_rows": {**powered(">=", kwh), "subject": "plant.machines", **more}}

    share = definition("16", "고전력비율", count("p", powerful("50")), count("n"))
    assert figure(world(share), spec(ref(share)), "?") == 0.625
    for said, found in (
        (powerful("50"), 0.625),
        (powerful("10"), UNSETTLED),
        (powerful("50", present=False), CONSTANT),
    ):
        view = world(share, terms=[*CONCEPTS, urgent(said)])
        assert figure(view, spec(ref(share, filters=[{"definition": "d1"}])), "?") == found


REWORKED_ONCE = {"table": "plant.repairs", "filters": [REWORK], "subject": "plant.machines"}
ON_L1 = {"table": "plant.machines", "filters": [L1], "subject": "plant.machines"}
REWORKED_MACHINE = concept("재작업 장비", on="plant.machines")
REWORKED_MACHINE.structure.related_rows = [
    DefinitionRelated(table="plant.repairs", conditions=[DefinitionCondition(**REWORK)])
]


@pytest.mark.parametrize(
    ("held", "said", "answer"),
    [
        # Of the machines reworked once the repairs not reworked are counted too: 2 of 5.
        (RATE, {"rows_in": [REWORKED_ONCE]}, 0.4),
        (RATE, {"used_terms": ["재작업 장비"]}, 0.4),
        (KWH, {"used_terms": ["재작업 장비"]}, 26.0),
        (RATE, {"rows_in": [ON_L1]}, 0.4),
        # The machine a repair is of is the repair's own: its line is what the share is of.
        (L1_SHARE, {"rows_in": [ON_L1]}, UNSETTLED),
    ],
)
def test_rows_required_are_the_rows_own_only_where_it_points_to_them(held, said, answer):
    view = world(held, terms=[*CONCEPTS, REWORKED_MACHINE])
    assert figure(view, spec(ref(held, **said)), "재작업 장비에서 그 값은?") == answer


def test_a_term_a_part_of_which_no_column_says_is_refused_as_such():
    vague = concept("급한 재작업", REWORK)
    vague.structure.unmapped = ["서둘러"]
    view = world(RATE, terms=[*CONCEPTS, vague])
    for asked in (
        spec(ref(RATE, used_terms=["급한 재작업"])),
        spec(ref(RATE), used_terms=["급한 재작업"]),
    ):
        assert told(view, asked, "급한 재작업의 그 값은?") == "defined.undecidable"


def test_a_term_defined_by_rows_elsewhere_is_the_same_only_as_itself():
    """The repairs of a machine reworked once, of all: 5 of 8. A machine once repaired
    without rework is another's rule, of the same columns."""
    whole = concept("정상 장비", on="plant.machines")
    whole.structure.related_rows = [
        DefinitionRelated(
            table="plant.repairs", conditions=[DefinitionCondition(**cond("rework", "=", "N"))]
        )
    ]
    held = definition("61", "재작업 장비 비중", count("r", used_terms=["재작업 장비"]), count("n"))
    view = world(held, terms=[*CONCEPTS, REWORKED_MACHINE, whole])
    assert figure(view, spec(ref(held)), "?") == 0.625
    assert figure(view, spec(ref(held, used_terms=["재작업 장비"])), "?") == 0.625
    assert told(view, spec(ref(held, used_terms=["정상 장비"])), "?") == UNSETTLED
    # The same rows required by themselves: whether they are the term's is not read.
    assert told(view, spec(ref(held, rows_in=[REWORKED_ONCE])), "?") == UNSETTLED


OF_L1 = concept("일라인 수리")
OF_L1.structure.related_rows = [
    DefinitionRelated(table="plant.machines", conditions=[DefinitionCondition(**L1)])
]


def test_the_line_of_the_machine_a_repair_is_of_said_as_rows_or_as_a_condition():
    """The repair points to its machine: rows required of machines are that machine's own."""
    view = world(L1_SHARE, terms=[*CONCEPTS, OF_L1])
    assert told(view, spec(ref(L1_SHARE, used_terms=["일라인 수리"])), "?") == UNSETTLED
    held = definition("75", "일라인비중", count("l", rows_in=[ON_L1]), count("n"))
    assert figure(world(held), spec(ref(held)), "?") == 0.625
    for line in (L1, L2):
        assert told(world(held), spec(ref(held, filters=[line])), "?") == UNSETTLED


def test_none_of_the_rows_both_figures_require_leaves_neither_a_row():
    at_50 = powered(">=", "50")
    needed = count("r", REWORK, rows_in=[at_50]), count("n", rows_in=[at_50])
    held = definition("78", "고전력 재작업률", *needed)
    assert figure(world(held), spec(ref(held, rows_in=[at_50])), "?") == 0.4
    assert told(world(held), spec(ref(held, rows_in=[at_50 | {"present": False}])), "?") == CONSTANT


def test_a_condition_held_by_its_id_and_a_number_computed_on_a_row():
    asked = spec(ref(RATE, filters=[{"definition": "d1"}]))
    for own, rate in ((REWORK, 0.25), (DONE, 1 / 3)):
        assert figure(world(RATE, terms=[*CONCEPTS, urgent(own)]), asked, "?") == rate

    def longer(than):
        return {"compared": {"expression": HOURS, "op": ">", "value": than}}

    # One held by the id of another.
    named = urgent(REWORK).model_copy(deep=True)
    named.term, named.held = "재작업인 건", named.held | {"id": "d3", "term": "재작업인 건"}
    of_named = world(RATE, terms=[*CONCEPTS, urgent({"any_of": [{"definition": "d3"}]}), named])
    assert figure(of_named, asked, "?") == 0.25

    held = definition("46", "비율", count("r", longer(3)), count("n"))
    assert figure(world(held), spec(ref(held, filters=[longer(3)])), "?") == 0.5
    assert told(world(held), spec(ref(held, filters=[longer(1.5)])), "?") == UNSETTLED


REWORK_HOURS = definition("18", "건당재작업시간", hours("h", REWORK), count("n"))  # 3/8
BOTH = definition("19", "완료재작업비율", count("r", REWORK, DONE), count("n"))  # 2/8
NET = definition("20", "순시간", hours("t", TYRE), hours("o", OIL), op="difference")  # 18 - 14
WORKED = definition("38", "작업시간", hours("t", TYRE), hours("o", OIL), op="sum")  # 18 + 14
NOT_REWORKED = definition("29", "정상 건수", count("n"), count("r", REWORK), op="difference")  # 6
OF_TYRES = definition("17", "타이어기준재작업률", count("r", REWORK), count("t", TYRE))  # 2/4


@pytest.mark.parametrize(
    ("held", "said", "answer"),
    [
        (REWORK_HOURS, {}, 0.375),
        (REWORK_HOURS, {"filters": [L1]}, 0.6),
        # 3 hours over 2 reworks is a number of its own: which of the two was meant?
        (REWORK_HOURS, {"filters": [REWORK]}, UNSETTLED),
        (REWORK_HOURS, {"used_terms": ["재작업"]}, UNSETTLED),
        (BOTH, {}, 0.25),
        (BOTH, {"filters": [REWORK, DONE]}, 0.25),
        (BOTH, {"used_terms": ["완료재작업"]}, 0.25),
        # One of its two conditions: the done of the reworked is a number of its own.
        (BOTH, {"filters": [REWORK]}, UNSETTLED),
        (BOTH, {"filters": [DONE]}, UNSETTLED),
        (BOTH, {"filters": [REWORK, cond("status", "in", ["done", "open"])]}, UNSETTLED),
        (NET, {}, 4.0),
        (NET, {"filters": [L1]}, -3.0),
        (NET, {"filters": [TYRE]}, UNSETTLED),
        # No hours of oil left: the hours of tyres alone, or the definition?
        (NET, {"filters": [cond("kind", "in", ["tyre", "x"])]}, UNSETTLED),
        (WORKED, {}, 32.0),
        (WORKED, {"filters": [L1]}, 15.0),
        (WORKED, {"filters": [TYRE]}, UNSETTLED),
        (WORKED, {"filters": [cond("kind", "in", ["tyre", "x"])]}, UNSETTLED),
        (WORKED, {"filters": [cond("kind", "=", "gas")]}, CONSTANT),
        (NOT_REWORKED, {}, 6.0),
        (NOT_REWORKED, {"filters": [L1]}, 3.0),
        (NOT_REWORKED, {"filters": [REWORK]}, CONSTANT),  # as many less as many
        (OF_TYRES, {}, 0.5),
        (OF_TYRES, {"filters": [TYRE]}, UNSETTLED),
        (OF_TYRES, {"filters": [REWORK]}, UNSETTLED),
        (OF_TYRES, {"filters": [DONE]}, 2 / 3),
        (PER_REWORK, {}, 4.0),
        (PER_REWORK, {"filters": [REWORK]}, 4.0),
        (PER_REWORK, {"filters": [L1]}, 2.5),
        (PER_DONE, {"filters": [DONE]}, UNSETTLED),
        (PER_DONE, {"filters": [IN_HAND, DONE]}, UNSETTLED),
        (PER_DONE, {"filters": [L1]}, 15 / 4),
    ],
)
def test_a_condition_of_one_figure_that_is_no_share_is_sent_back(held, said, answer):
    assert figure(world(held), spec(ref(held, **said)), "그 값은?") == answer


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ({}, 16.875),
        ({"filters": [L1]}, 26.0),
        ({"filters": [on_machine("line", "=", "L2")]}, 5 / 3),
        ({"used_terms": ["일라인"]}, 26.0),
        ({"excluded_terms": ["일라인"]}, 5 / 3),
        ({"filters": [DONE]}, "path.none"),
        ({"rows_in": [{"table": "plant.repairs", "filters": [cond("status", "=", "open")]}]}, 11.0),
    ],
)
def test_figures_of_two_tables_are_narrowed_each_by_its_own_relationship(said, answer):
    assert figure(world(KWH), spec(ref(KWH, **said)), "일라인의 건당전력은?") == answer


def power(*filters):
    kwh = {"aggregation": "sum", "table": "plant.power", "column": "kwh", "label": "kwh"}
    return kwh | {"filters": list(filters)}


PER_L1 = definition("39", "일라인 건당전력", power(L1), count("n", L1))  # 130/5
L1_OF_ALL = definition("40", "일라인 전력비중", power(L1), count("n"))  # 130/8
# The same, each table's relationship named.
BY_ITS_OWN = [L1 | {"via": [JOINS[i].id]} for i in (1, 0)]
PER_L1_NAMED = definition("79", "일라인 건당전력", power(BY_ITS_OWN[0]), count("n", BY_ITS_OWN[1]))


@pytest.mark.parametrize(
    ("held", "said", "answer"),
    [
        (PER_L1, {}, 26.0),
        (PER_L1, {"filters": [L1]}, 26.0),
        (PER_L1, {"used_terms": ["일라인"]}, 26.0),
        (PER_L1, {"filters": [L2]}, CONSTANT),
        (PER_L1_NAMED, {"filters": [L1]}, 26.0),
        (PER_L1, {"filters": [DONE]}, "path.none"),
        (L1_OF_ALL, {}, 16.25),
        (L1_OF_ALL, {"filters": [L1]}, UNSETTLED),
        (L1_OF_ALL, {"filters": [on_machine("site", "=", "A")]}, 80 / 6),
    ],
)
def test_a_condition_figures_of_two_tables_both_have_or_one_alone(held, said, answer):
    assert figure(world(held), spec(ref(held, **said)), "그 값은?") == answer


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (on_machine("line", "!=", "L1"), {"any_of": [L1]}),
        (on_machine("line", "!=", "L1"), on_machine("line", "!=", "L2")),
        (on_machine("line", "=", "A"), on_machine("site", "=", "A")),
        (on_machine("line", ">=", "L1"), on_machine("line", "<=", "L1")),
        (L1, L2),
    ],
)
def test_conditions_of_two_tables_that_differ_by_one_thing_are_each_figures_own(one, other):
    held = definition("74", "비율", power(one), count("n", other))
    for said in (one, other):
        assert told(world(held), spec(ref(held, filters=[said])), "?") in (UNSETTLED, CONSTANT)


def test_a_calculation_of_one_figure_is_narrowed_and_its_own_condition_changes_nothing():
    alone = definition("23", "재작업 건수", count("재작업 건수", REWORK))
    view = world(alone)
    assert told(view, spec(ref(alone)), "?") == [(2,)]
    assert told(view, spec(ref(alone, filters=[REWORK])), "?") == [(2,)]
    assert told(view, spec(ref(alone, filters=[TYRE])), "?") == [(1,)]
    assert told(view, spec(ref(alone, filters=[cond("rework", "=", "N")])), "?") == CONSTANT


def test_the_key_counted_is_the_rows_counted():
    for way in (
        {"column": "repair_id"},
        {"aggregation": "count_distinct", "column": "repair_id"},
        {"decimals": 1},  # how a figure is shown is no part of what it counts
    ):
        keyed = definition("24", "재작업률", count("r", REWORK) | way, count("n"))
        assert figure(world(keyed), spec(ref(keyed, filters=[REWORK])), "?") == 0.25
    # Machines reworked of the machines repaired: one kind of count too (2 of 3).
    machines = {"aggregation": "count_distinct", "column": "machine_id"}
    share = definition("25", "재작업 장비율", count("r", REWORK) | machines, count("n") | machines)
    assert figure(world(share), spec(ref(share, filters=[REWORK])), "?") == 2 / 3
    # Hours recorded over repairs is no share of one kind of count.
    other = definition("26", "비율", {**count("r", REWORK), "column": "hours"}, count("n"))
    assert told(world(other), spec(ref(other, filters=[REWORK])), "?") == UNSETTLED


# Where the question says the term: as a part of the definition's name, or beside it.


ONLY_DONE = 17 / 6  # what the hours per repair done are of these alone


@pytest.mark.parametrize(
    ("question", "whole"),
    [
        # The term is said in the definition's name alone.
        ("완료 건당 시간은?", UNSETTLED),
        ("라인별이 아니라 전체의 완료건당시간은?", UNSETTLED),
        # So it is where the rows are said by other words, or by a form of the word it is not
        # found by.
        ("다 고친 수리만 놓고 완료 건당 시간은?", UNSETTLED),
        ("완료 건당 시간은 끝낸 것만 보면 얼마야?", UNSETTLED),
        ("그럼 그 값은?", UNSETTLED),  # nor is the definition named
        # Said outside of the name, it is of the rows.
        ("완료된 수리 중 완료 건당 시간은?", ONLY_DONE),
        ("2026완료 중 완료 건당 시간은?", ONLY_DONE),
        # Said twice, and beside each: before the first, between them.
        ("완료 수리의 완료 건당 시간, 라인별 완료 건당 시간은?", ONLY_DONE),
        ("완료 건당 시간, 완료 수리의 완료 건당 시간은?", ONLY_DONE),
        ("완료 건당 시간은, 완료 수리만 보면?", ONLY_DONE),
    ],
)
def test_a_term_not_said_outside_of_the_definitions_name_is_asked_of(question, whole):
    """The document's 32 hours over the 6 done, or the 17 hours of these over them: that the
    question says the name does not tell that it asks of no rows. Beside the id it is asked of
    however it is said."""
    view, done = world(PER_DONE), {"used_terms": ["완료"]}
    assert figure(view, spec(ref(PER_DONE), **done), question) == whole
    assert told(view, spec(ref(PER_DONE, **done)), question) == UNSETTLED
    for asked in (spec(ref(PER_DONE), **done), spec(ref(PER_DONE, **done))):
        if told(view, asked, question) == UNSETTLED:
            assert kept(view, asked, question)[0][0] == pytest.approx(ONLY_DONE, abs=5e-4)
    assert figure(view, spec(ref(PER_DONE)), question) == 32 / 6


PER_REPAIR = definition("67", "건당 시간", hours("h"), count("n"))  # 32/8


@pytest.mark.parametrize(
    "question", ["완료 건당 시간과 건당 시간은?", "건당 시간과 완료 건당 시간은?"]
)
def test_of_two_names_the_longer_is_read_first(question):
    """The one's name is a part of the other's: "완료" is said in the longer alone."""
    view, done = world(PER_DONE, PER_REPAIR), {"used_terms": ["완료"]}
    for figures in ((ref(PER_DONE), ref(PER_REPAIR, "y")), (ref(PER_REPAIR, "y"), ref(PER_DONE))):
        assert told(view, spec(*figures, **done), question) == UNSETTLED


def test_what_is_said_before_two_names_is_said_beside_them():
    view, done = world(PER_DONE, PER_REPAIR), {"used_terms": ["완료"]}
    question = "완료 수리의 완료 건당 시간과 건당 시간은?"
    assert told(view, spec(ref(PER_DONE, **done), ref(PER_REPAIR, "y")), question) == UNSETTLED
    [row] = told(view, spec(ref(PER_DONE), ref(PER_REPAIR, "y"), **done), question)
    assert row[:2] == pytest.approx((ONLY_DONE, ONLY_DONE), abs=5e-4)


def test_a_condition_beside_a_term_of_the_name_narrows_whichever_the_term_is():
    """15 hours of L1 over its 4 done, or 9 of these."""
    view, question = world(PER_DONE), "L1의 완료 건당 시간은?"
    asked = spec(ref(PER_DONE), filters=[L1], used_terms=["완료"])
    assert told(view, asked, question) == UNSETTLED
    assert kept(view, asked, question)[0][0] == 9 / 4
    assert figure(view, asked.model_copy(update={"used_terms": []}), question) == 15 / 4


def test_a_condition_written_as_a_filter_has_no_word_to_find():
    asked = spec(ref(PER_DONE, filters=[DONE]))
    assert told(world(PER_DONE), asked, "완료 건당 시간은?") == UNSETTLED


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("What are the hours per completed repair?", UNSETTLED),
        ("Counting only the ones that are fixed, the hours per completed repair?", UNSETTLED),
        ("What are the hours per completed repair, completed ones only?", ONLY_DONE),
        ("Of the repairs completed, what are the hours-per-completed repair?", ONLY_DONE),
        # In no name of the term's, and the question says the definition's alone, or the rows.
        ("完了1件あたりの時間は?", UNSETTLED),
        ("直し終えた修理だけを見ると、完了1件あたりの時間は?", UNSETTLED),
        ("修好的那些里每件完工工时是多少?", UNSETTLED),
    ],
)
def test_the_name_and_the_term_in_another_language(question, answer):
    """A definition and a term are found by the names they go by, in any language."""

    def named(label):
        return TextForm(label=label, origin="generated", basis="b")

    view = world(
        PER_DONE,
        terms=[concept("완료", DONE, i18n={"en": named("completed")})],
    )
    said = DocumentDefinition(
        word=PER_DONE.term,
        meaning="",
        document_id="guide",
        i18n={
            "en": named("hours per completed repair"),
            "ja": named("完了1件あたりの時間"),
            "zh": named("每件完工工时"),
        },
    )
    held = PER_DONE.model_copy(update={"id": document_id("guide", PER_DONE.term)})
    view = view.model_copy(update={"terms": [of_document(held), *view.terms[1:]]})
    view._document_definitions = [said]
    assert figure(view, spec(ref(held), used_terms=["완료"]), question) == answer


def test_a_short_name_inside_another_word_is_not_the_term_said():
    """ "CR" is no word of "increase": the term is said in the definition's name alone."""
    per = definition("27", "time per CR", hours("h"), count("d", DONE))
    view = world(per, terms=[concept("CR", DONE)])
    asked = spec(ref(per), used_terms=["CR"])
    assert told(view, asked, "What is the time per CR after the increase?") == UNSETTLED
    assert figure(view, asked, "Of CRs, what is the time per CR?") == ONLY_DONE


# What the whole question says, where a figure beside the definition's is counted too.


@pytest.mark.parametrize("by_line", [False, True])
def test_a_condition_of_the_whole_question_stays_with_the_figures_beside(by_line):
    """The repairs of rework and the rework rate, on the reworked: 2 and 2 of 8. The rate of
    the reworked alone is 1 whatever the data hold."""
    lines = [{"table": "plant.machines", "column": "line", "label": "line"}] if by_line else []
    asked = spec(count("수리 건수"), ref(RATE), dimensions=lines, filters=[REWORK])
    found = sorted(told(world(RATE), asked, "재작업 건의 수리 건수와 재작업률은?"))
    if by_line:
        assert [r[:3] for r in found] == [("L1", 2, 0.4), ("L2", 0, 0.0)]
    else:
        assert [r[:2] for r in found] == [(2, 0.25)]


@pytest.mark.parametrize(
    ("label", "question", "repairs"),
    [
        # The term is the rate's own, and nothing says whether it is of the repairs too.
        ("수리 건수", "수리 건수와 재작업률은?", BESIDE),
        ("재작업 건수", "재작업률과 그 건수는?", 2),
        ("건수", "재작업 건수와 재작업률은?", 2),
        ("건수", "재작업한 수리의 건수와 재작업률은?", 2),
    ],
)
def test_a_term_of_the_whole_question_goes_where_it_is_said(label, question, repairs):
    asked = spec(count(label), ref(RATE), used_terms=["재작업"])
    found = told(world(RATE), asked, question)
    assert found == repairs if repairs == BESIDE else found[0][:2] == (repairs, 0.25)


def test_the_terms_left_of_the_whole_questions_are_each_there_once():
    asked = spec(count("재작업 n"), ref(RATE), used_terms=["재작업", "일라인"])
    read = read_held(world(RATE), asked, "일라인의 재작업률은?", may_send_back=True)
    assert (read.spec.used_terms, read.spec.measures[0].used_terms) == (["일라인"], ["재작업"])


def test_two_terms_one_figures_label_says_both_go_there():
    share = definition("83", "완료비중", count("d", DONE), count("n"))  # 6/8
    both = {"used_terms": ["재작업", "완료"]}
    of_both, question = count("완료 재작업 건수"), "재작업률과 완료비중, 그 건수는?"
    # Of the one definition, whether it is of the other's term too is not said: each is of it,
    # its own left out, where the writer says so again.
    view, asked = world(RATE, share), spec(of_both, ref(RATE), ref(share, "y"), **both)
    assert told(view, asked, question) == UNSETTLED
    [row] = kept(view, asked, question)
    assert row[:3] == pytest.approx((2, 1 / 3, 1.0), abs=5e-4)
    apart = spec(of_both | both, ref(RATE), ref(share, "y"))
    assert told(view, apart, question)[0][:3] == (2, 0.25, 0.75)


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ({"filters": [cond("rework", "!=", "N")]}, UNSETTLED),
        ({"filters": [DONE]}, (6, 1 / 3)),
        ({"filters": [REWORK, L1]}, (2, 0.4)),
        ({"filters": [{"all_of": [REWORK, TYRE]}]}, (1, 0.25)),
        ({"filters": [cond("rework", "in", ["Y", "N"])]}, (8, 0.25)),
        ({"excluded_terms": ["재작업"]}, CONSTANT),
        ({"used_terms": ["재작업"], "filters": [L1]}, (2, 0.4)),
    ],
)
def test_the_rest_of_what_the_whole_question_says_narrows_every_figure(said, answer):
    found = told(world(RATE), spec(count("n"), ref(RATE), **said), "재작업한 건수와 재작업률은?")
    if isinstance(answer, str):
        assert found == answer
    else:
        assert found[0][:2] == pytest.approx(answer, abs=5e-4)


def test_a_figure_of_many_conditions_is_one_number_where_the_question_leaves_it_none():
    """Too many to try in every part, and nothing said beside the id to try them with."""
    many = definition("5a", "다섯비중", count("r", REWORK, TYRE, DONE, LONG_ENOUGH, L1), count("n"))
    asked = spec(ref(many), filters=[cond("rework", "=", "N")])
    assert told(world(many), asked, "그 값은?") == CONSTANT
    assert told(world(many), spec(ref(many), filters=[L1]), "그 값은?")[0][:3] == (0.0, 0, 5)


def test_of_the_whole_questions_conditions_the_definitions_alone_goes_to_the_others():
    view = with_columns(DONE_SHARE, STATUS)
    asked = spec(count("n"), ref(DONE_SHARE), filters=[DONE, IN_HAND])
    assert told(view, asked, "?", WAITING)[0][:2] == (6, 0.75)


def test_what_the_whole_question_says_of_another_shape_is_as_written():
    """A number of its own, of the rows the question says: not one for every data."""
    view = world(BOTH, REWORK_HOURS, PER_DONE)
    assert figure(view, spec(ref(BOTH), filters=[REWORK]), "재작업 건의 그 값은?") == 1.0
    assert figure(view, spec(ref(REWORK_HOURS), filters=[REWORK]), "?") == 1.5
    assert figure(view, spec(ref(PER_DONE), filters=[DONE]), "?") == 17 / 6
    # The hours of tyres less none; and one number for every data: a figure less itself, and
    # two of no row.
    tyres = [cond("kind", "in", ["tyre", "x"])]
    assert figure(world(NET), spec(ref(NET), filters=tyres), "?") == 18.0
    # Whether a row of either is left is not known: none may be one of each.
    ways = [hours(c, cond("kind", "like", f"{c}%")) for c in "to"]
    begun = definition("80", "시간합", *ways, op="sum")
    view = with_columns(begun, column("kind", "string", "code"), rows=90000)
    assert figure(view, spec(ref(begun)), "?") == 32.0
    assert told(view, spec(ref(begun), filters=[cond("kind", "like", "%e")]), "?") == UNSETTLED
    none = spec(ref(NET), filters=[cond("kind", "in", ["gas", "x"])])
    assert told(world(NET), none, "?") == CONSTANT
    assert told(world(NOT_REWORKED), spec(ref(NOT_REWORKED), filters=[REWORK]), "?") == CONSTANT


def test_each_definition_leaves_out_its_own_of_the_whole_questions():
    """Of tyres: the rework rate among them (1 of 4), the share of them as defined (4 of 8)."""
    share = definition("68", "타이어비중", count("t", TYRE), count("n"))
    asked = spec(ref(RATE, filters=[REWORK]), ref(share, "y"), filters=[TYRE])
    [row] = told(world(RATE, share), asked, "?")
    assert row[:2] == (0.25, 0.5)


def test_two_definitions_and_a_condition_one_of_them_has():
    """Of the reworked: the rework rate as defined, the share of long ones among them."""
    asked = spec(ref(RATE), ref(LONG), ref(LONG, "of oil", filters=[OIL]), filters=[REWORK])
    [row] = told(world(RATE, LONG), asked, "재작업 건의 재작업률과 장시간비율은?")
    assert row[:3] == (0.25, 0.0, 0.0)
    done = spec(ref(RATE), ref(DONE_RATE), used_terms=["재작업"])
    [row] = told(world(RATE, DONE_RATE), done, "재작업한 것의 재작업률과 완료재작업률은?")
    assert row[:2] == pytest.approx((0.25, 1 / 3), abs=5e-4)


def per_repair():
    """The hours per repair as a metric: one divided by another."""
    counted = {"table": "plant.repairs", "time_column": "day"}
    n = MetricKnowledge(
        id="plant.repairs.n",
        name="n",
        label="n",
        aggregation="count",
        target_column="repair_id",
        **counted,
    )
    per = MetricKnowledge(
        id="plant.repairs.per",
        name="per",
        label="건당 시간",
        aggregation="sum",
        target_column="hours",
        divide_by=n.id,
        **counted,
    )
    return snapshot([MACHINES, REPAIRS, POWER], JOINS, metrics=[n, per])


def test_a_condition_is_not_moved_to_a_figure_that_would_be_another_by_it():
    """The hours per repair of the reworked are 3 over 2; a condition of the metric's own
    leaves the repairs it is divided by all 8."""
    view, per = (
        world(RATE, view=per_repair()),
        {"metric": "plant.repairs.per", "label": "건당 시간"},
    )
    assert told(view, spec(per, ref(RATE), filters=[REWORK]), OF_THEM) == CONSTANT
    assert told(view, spec(per, ref(RATE), filters=[L1]), OF_THEM)[0][:2] == (3.0, 0.4)
    divided = hours("시간") | {"divide_by": "plant.repairs.n"}
    assert told(view, spec(divided, ref(RATE), filters=[REWORK]), OF_THEM) == CONSTANT
    # Said in the definition's name alone it is the definition's, and may be the metric's.
    for label in ("건당 시간", "재작업 건당 시간"):
        asked = spec(per | {"label": label}, ref(RATE), used_terms=["재작업"])
        assert told(view, asked, "건당 시간과 재작업률은?") == CONSTANT


@pytest.mark.parametrize("op", ["change_rate", "previous", "moving_average"])
def test_nor_where_a_figure_is_derived_from_the_group_before(op):
    """By month: one of no rework, shown, would be the group before the next."""
    month = {"table": "plant.repairs", "column": "day", "label": "month", "time_grain": "month"}
    beside = {"derive": {"op": op, "of": 0}, "label": "d"}
    # Nor of one made of it and of the rate.
    each = {"derive": {"op": "ratio", "of": 1, "other": 0}, "label": "each"}
    of_each = [each, {"derive": {"op": op, "of": 2}, "label": "d"}]
    for asked, answer_ in (
        (spec(count("n"), ref(RATE), beside, dimensions=[month], filters=[REWORK]), CONSTANT),
        (spec(count("n"), ref(RATE), *of_each, dimensions=[month], filters=[REWORK]), CONSTANT),
        (spec(count("n"), ref(RATE), dimensions=[month], filters=[REWORK]), (2, 0.25)),
    ):
        found = told(world(RATE), asked, OF_THEM)
        assert (found if isinstance(found, str) else found[0][1:3]) == answer_


def test_a_figure_derived_from_others_takes_no_condition_of_its_own():
    """Reworks of L1 for each rework: each of the two is held to them, their ratio is not."""
    per = {"derive": {"op": "ratio", "of": 1, "other": 0}, "label": "d"}
    asked = spec(count("a"), count("b", L1), per, ref(RATE), filters=[REWORK])
    [row] = told(world(RATE), asked, OF_THEM)
    assert row[:4] == (2, 2, 1.0, 0.25)


def test_a_figure_no_condition_is_moved_to_is_left_as_it_is_written():
    asked = spec(count("n", {"all_of": [L1, DONE]}), ref(RATE, filters=[REWORK]))
    read = read_held(world(RATE), asked, "?", may_send_back=True)
    assert [n.code for n in read.notes] == ["held.restated"]
    assert read.spec.measures[0] == asked.measures[0]


@pytest.mark.parametrize(
    ("derive", "answer"),
    [
        ({"op": "share", "of": 0}, [("L1", 2, 0.4, 1.0), ("L2", 0, 0.0, 0.0)]),
        ({"op": "difference", "of": 0, "other": 0}, [("L1", 2, 0.4, 0), ("L2", 0, 0.0, 0)]),
        ({"op": "change_rate", "of": 0, "other": 0}, [("L1", 2, 0.4, 0), ("L2", 0, 0.0, None)]),
        ({"op": "rank", "of": 0, "lowest": True}, CONSTANT),
        ({"op": "percent_rank", "of": 0, "lowest": True}, CONSTANT),
    ],
)
def test_nor_where_a_figure_is_derived_across_the_groups(derive, answer):
    """By line, the repairs reworked and how each ranks: a line of none would be one more."""
    lines = [{"table": "plant.machines", "column": "line", "label": "line"}]
    asked = spec(
        count("n"), ref(RATE), {"derive": derive, "label": "d"}, dimensions=lines, filters=[REWORK]
    )
    found = told(world(RATE), asked, OF_THEM)
    assert (found if isinstance(found, str) else [r[:4] for r in sorted(found)]) == answer


@pytest.mark.parametrize("op", ["rank", "cume_dist"])
def test_nor_where_it_is_across_them_by_what_is_made_of_the_figure(op):
    """The lines by how many repairs a rework is: of a line of none, one place more."""
    lines = [{"table": "plant.machines", "column": "line", "label": "line"}]
    twice = {"derive": {"op": "sum", "of": 0, "other": 0}, "label": "twice"}
    placed = {"derive": {"op": op, "of": 2, "lowest": True}, "label": "d"}
    asked = spec(count("n"), ref(RATE), twice, placed, dimensions=lines, filters=[REWORK])
    assert told(world(RATE), asked, OF_THEM) == CONSTANT
    # Of a figure the condition is not moved to, the place is of the same lines.
    of_rate = placed | {"derive": placed["derive"] | {"of": 1}}
    asked = spec(count("n"), ref(RATE), twice, of_rate, dimensions=lines, filters=[REWORK])
    assert told(world(RATE), asked, OF_THEM) != CONSTANT


def by_machine(measure, filters=(), **more):
    """The average of a figure of each machine."""
    machine = {"table": "plant.repairs", "column": "machine_id", "label": "machine"}
    inner = {"measures": [measure], "dimensions": [machine], "filters": list(filters)}
    average = {"aggregation": "avg", "table": "over", "column": "m0", "label": "average"}
    return spec(average, over=inner, **more)


def test_inside_a_query_of_groups():
    """The machines' rework rates averaged: 1/3, 1/2 and 0. A condition of the whole question
    says which machines there are too: left out, one of no rework would be averaged in."""

    def asked(beside=None, **more):
        return by_machine(ref(RATE, **(beside or {})), **more)

    view = world(RATE)
    average = pytest.approx((1 / 3 + 1 / 2) / 3, abs=5e-4)
    assert told(view, asked(), OF_THEM)[0][0] == average
    for beside in ({"used_terms": ["재작업"]}, {"filters": [REWORK]}):
        assert told(view, asked(beside), OF_THEM)[0][0] == average
    # Said in the definition's name alone.
    assert told(view, asked(used_terms=["재작업"]), ALONE)[0][0] == average
    # Of the repairs of L1 but those of tyres, by machine: 0 of 1, and 1 of 2.
    more = {"used_terms": ["재작업", "일라인"], "excluded_terms": ["타이어"]}
    assert told(view, asked(**more), "타이어 말고 일라인의 재작업률은?")[0][0] == 0.25
    for more in ({"used_terms": ["재작업"]}, {"filters": [REWORK]}, {"excluded_terms": ["재작업"]}):
        assert told(view, asked(**more), OF_THEM) == CONSTANT


# What the knowledge says of a column's values.


WITH_A_VALUE = cond("rework", "is not null", "")


def with_rework(rows=None, **more):
    return with_columns(RATE, column("rework", "string", "code", **more), rows=rows)


@pytest.mark.parametrize(
    ("knowledge", "filters", "answer"),
    [
        # Not listed, not read: = Y is = Y, and nothing else is known to be.
        ({}, [REWORK], 0.25),
        ({}, [cond("rework", "in", ["Y", "P"])], UNSETTLED),
        ({}, [cond("rework", "in", ["Y", "N"])], UNSETTLED),
        # Read, too many to list: another value is there.
        ({"rows": 90000}, [cond("rework", "in", ["Y", "P"])], 1.0),
        ({"rows": 90000}, [cond("rework", "in", ["Y", "N"])], 0.25),
        # Listed: P is none of its values, though one may come.
        ({"values": ["Y", "N"]}, [cond("rework", "in", ["Y", "P"])], UNSETTLED),
        ({"values": ["Y", "N"], "rows": 100}, [cond("rework", "in", ["Y", "P"])], UNSETTLED),
        ({"values": ["Y", "N", "P"]}, [cond("rework", "in", ["Y", "P"])], 1.0),
        # The one value there is, whole: rows of none still may be, but where they are out.
        ({"values": ["Y", "N"], "rows": 100}, [cond("rework", "!=", "N")], UNSETTLED),
        ({"values": ["Y", "N"], "rows": 100}, [cond("rework", "!=", "N"), WITH_A_VALUE], 0.25),
        ({"values": ["Y", "N"]}, [cond("rework", "!=", "N"), WITH_A_VALUE], UNSETTLED),
    ],
)
def test_what_is_known_of_the_values_tells_the_two_apart(knowledge, filters, answer):
    assert figure(with_rework(**knowledge), spec(ref(RATE, filters=filters)), OF_THEM) == answer


@pytest.mark.parametrize(
    ("knowledge", "filters", "answer"),
    [
        # Nothing is known of any value: held to what is said, as it is written.
        ({}, [cond("rework", "in", ["Y", "P"])], 1.0),
        ({}, [cond("rework", "in", ["Y", "N"])], 0.25),
        ({}, [cond("rework", "!=", "N"), WITH_A_VALUE], 1.0),
        ({}, [REWORK], 0.25),
        # A value of it is known to be there: what others may be is asked, as beside the id.
        ({"values": ["Y", "N"]}, [cond("rework", "in", ["Y", "P"])], UNSETTLED),
        ({"values": ["Y", "N"], "rows": 100}, [cond("rework", "!=", "N")], UNSETTLED),
        ({"values": ["Y", "N", "P"]}, [cond("rework", "in", ["Y", "P"])], 1.0),
        # One that is of what is said, that is: of another it is as if none were known.
        ({"values": ["N"]}, [cond("rework", "in", ["Y", "P"])], 1.0),
    ],
)
def test_what_the_whole_question_says_of_values_not_known_is_as_it_is_written(
    knowledge, filters, answer
):
    view, beside = with_rework(**knowledge), spec(ref(RATE, filters=filters))
    assert figure(view, spec(ref(RATE), filters=filters), OF_THEM) == answer
    if not knowledge and filters != [REWORK]:
        assert told(view, beside, OF_THEM) == UNSETTLED


NOT_N = definition("31", "정상아닌비율", count("r", cond("rework", "not in", ["N"])), count("n"))
OF_P = definition("32", "보류비율", count("r", cond("rework", "like", "P%")), count("n"))
TO_GAS = definition(
    "33", "순시간", hours("t", TYRE), hours("g", cond("kind", "=", "gas")), op="difference"
)
OF_THREE_KINDS = column("kind", "string", "code", values=["tyre", "oil", "gas"])
NONE_OF_N = [cond("rework", "=", "N"), cond("rework", "not like", "N%")]
NEVER = definition("34", "없는비율", count("r", *NONE_OF_N), count("n", NONE_OF_N[0]))


@pytest.mark.parametrize(
    ("held", "known", "said", "answer"),
    [
        # "n" is "N" to a pattern: no value known to be there begins with it and is another.
        (NOT_N, column("rework", "string", "code"), cond("rework", "like", "N%"), UNSETTLED),
        (NOT_N, column("rework", "string", "code"), cond("rework", "like", "P%"), CONSTANT),
        # No value of the whole list is as the calculation says, and one may come: 0 of 8.
        (OF_P, REPAIR_COLUMNS[2], cond("rework", "like", "P%"), 0.0),
        (OF_P, REPAIR_COLUMNS[2], cond("rework", "like", "p%"), 0.0),
        (OF_P, REPAIR_COLUMNS[2], cond("rework", "=", "Y"), CONSTANT),
        # Neither figure loses a row by it, whether there is one of gas or not.
        (TO_GAS, REPAIR_COLUMNS[3], cond("kind", "is not null", ""), 18.0),
        # The hours of tyres alone, or the definition? A kind of neither is there.
        (NET, OF_THREE_KINDS, cond("kind", "in", ["tyre", "gas"]), UNSETTLED),
        (WORKED, OF_THREE_KINDS, cond("kind", "in", ["tyre", "gas"]), UNSETTLED),
        # A calculation of no row at all has no condition to say again: 0, or of no row.
        (NEVER, REPAIR_COLUMNS[2], REWORK, CONSTANT),
        (NEVER, REPAIR_COLUMNS[2], TYRE, 0.0),
    ],
)
def test_a_value_the_conditions_call_may_be_there_listed_or_not(held, known, said, answer):
    rows = 100 if known.values else 90000
    view = with_columns(held, known, rows=rows)
    assert figure(view, spec(ref(held, filters=[said])), "그 값은?") == answer


@pytest.mark.parametrize(
    ("own", "said", "answer"),
    [
        (("like", "t%e"), None, 0.5),
        (("like", "t%e"), ("like", "T%E"), 0.5),
        (("like", "t%e"), ("=", "tyre"), CONSTANT),
        (("like", "t%e"), ("like", "t_re"), UNSETTLED),
        # Written for the one called, or for more: whether another is there is not known.
        (("=", "tyre"), ("like", "t_re"), UNSETTLED),
        (("=", "tyre"), ("like", "t%re"), UNSETTLED),
        (("=", "oil"), ("like", "oi%l"), UNSETTLED),
        (("=", "oil"), ("like", "o_l"), UNSETTLED),
        (("=", "oil"), ("like", "o%i%l"), UNSETTLED),
        (("=", "tyre"), ("like", "t%"), UNSETTLED),
        (("=", "tyre"), ("like", "tyre%"), UNSETTLED),
        (("=", "tyre"), ("like", "%tyre%"), UNSETTLED),
        (("like", "tyre%"), ("like", "%tyre%"), UNSETTLED),
        (("like", "ty%"), ("like", "t%"), UNSETTLED),
        (("=", "tyre"), ("like", "_il"), CONSTANT),
        # "oil" is of it too.
        (("=", "o_l"), ("like", "o_l"), UNSETTLED),
        # One may begin so and end so, or none; or begin so and hold the word.
        (("like", "%e"), ("like", "t%"), UNSETTLED),
        (("like", "o%"), ("like", "%new%"), UNSETTLED),
        # The word alone is there, which is before "oil"; one of it after is not known.
        (("like", "%new%"), (">", "oil"), UNSETTLED),
        # None is of both, and each is there.
        (("like", "ty%"), ("like", "o%"), CONSTANT),
        # Not where one is of texts in order: "wax" is after "tyre", "box" is not.
        ((">", "s"), ("like", "o%"), UNSETTLED),
        ((">", "tyre"), ("like", "%x"), UNSETTLED),
    ],
)
def test_a_pattern_keeps_texts_no_condition_calls_between_its_letters_too(own, said, answer):
    share = definition("39", "비율", count("r", cond("kind", *own)), count("n"))
    view = with_columns(share, column("kind", "string", "code"), rows=90000)
    beside = [] if said is None else [cond("kind", *said)]
    assert figure(view, spec(ref(share, filters=beside)), "?") == answer


TYRES_FROM_B = [("like", "%tyre%"), (">=", "b")]


@pytest.mark.parametrize(
    ("own", "said", "answer"),
    [
        # "a tyre" is of the one alone, "tyre" is not of the numerator, "worn tyre" is of it.
        (TYRES_FROM_B, [("like", "%tyre%")], UNSETTLED),
        ([("like", "t_re"), ("not like", "%yre")], [("like", "t_re")], UNSETTLED),
        ([("like", "%worn%"), ("not like", "%e%")], [("like", "%e")], UNSETTLED),
        # "oiled new" begins so, and has no such word.
        ([("like", "%new"), ("not like", "%oil%")], [("like", "oil%")], UNSETTLED),
        # What holds of any text at all is known: the same again, a value, and none.
        (TYRES_FROM_B, TYRES_FROM_B, 0.5),
        (TYRES_FROM_B, [("=", "oil")], CONSTANT),
        (TYRES_FROM_B, [("is null", "")], CONSTANT),
    ],
)
def test_a_text_not_looked_at_may_be_there(own, said, answer):
    share = definition("85", "비율", count("r", *(cond("kind", *c) for c in own)), count("n"))
    view = with_columns(share, column("kind", "string", "code"), rows=90000)
    asked = spec(ref(share, filters=[cond("kind", *c) for c in said]))
    assert figure(view, asked, "?") == answer


def test_no_letter_a_pattern_looks_for_stands_for_another():
    """A text that begins so and has the word "x" may end otherwise: "size x large"."""
    of_x, of_size = cond("kind", "like", "%x%"), cond("kind", "like", "size%")
    own = count("r", of_size, cond("kind", "like", "%x"), of_x)
    share = definition("87", "비율", own, count("n", of_x))
    view = with_columns(share, column("kind", "string", "code"), rows=90000)
    assert told(view, spec(ref(share, filters=[of_size])), "?") == UNSETTLED


def test_of_every_value_listed_a_pattern_is_of_these():
    share = definition("39", "타이어비중", count("r", TYRE), count("n"))
    of_tyre = spec(ref(share, filters=[cond("kind", "like", "t_re")]))
    assert figure(with_columns(share, REPAIR_COLUMNS[3], rows=100), of_tyre, "?") == 0.5
    assert told(with_columns(share, REPAIR_COLUMNS[3]), of_tyre, "?") == UNSETTLED
    begun = definition("86", "타이어비중", count("r", cond("kind", "like", "t%")), count("n"))
    after = spec(ref(begun, filters=[cond("kind", ">", "p")]))
    assert figure(with_columns(begun, REPAIR_COLUMNS[3], rows=100), after, "?") == 0.5
    # A value of two lines is one text.
    worn = definition("84", "마모비중", count("r", cond("kind", "=", "tyre\nworn")), count("n"))
    kinds = column("kind", "string", "code", values=["tyre\nworn", "oil"])
    asked = spec(ref(worn, filters=[cond("kind", "like", "ty%rn")]))
    assert figure(with_columns(worn, kinds, rows=100), asked, "?") == 0.0


@pytest.mark.parametrize(
    ("own", "said", "answer"),
    [
        ((">", "N"), None, 0.25),
        ((">", "N"), (">", "N"), 0.25),
        ((">", "N"), (">=", "O"), CONSTANT),
        (("<", "O"), None, 0.75),
        (("<", "O"), ("<", "O"), 0.75),
        (("<", "O"), ("=", "N"), CONSTANT),
        (("<", "O"), ("<", "Z"), 0.75),
        (("<", "O"), (">", "Z"), CONSTANT),
        # None is before "N" here, and one may be.
        (("<", "N"), ("<", "N"), 0.0),
    ],
)
def test_texts_in_their_order(own, said, answer):
    """ "N1" comes after "N": every text is told by its place, those between two too."""
    share = definition("62", "비율", count("r", cond("rework", *own)), count("n"))
    view = with_columns(share, column("rework", "string", "code"), rows=90000)
    beside = [] if said is None else [cond("rework", *said)]
    assert figure(view, spec(ref(share, filters=beside)), "?") == answer


def test_rows_of_a_value_and_of_none():
    """The share of repairs whose hours were recorded: all 8, and both of the reworks."""
    held = definition("45", "기록률", count("r", cond("hours", "is not null", "")), count("n"))
    either = {"any_of": [cond("hours", "is null", ""), REWORK]}
    data = {
        **ROWS,
        "plant.repairs": [*ROWS["plant.repairs"], repair(9, "m1", "N", "oil", "x", None)],
    }
    assert figure(world(held), spec(ref(held)), "?", data) == 8 / 9
    assert figure(world(held), spec(ref(held, filters=[either])), "?", data) == 2 / 3
    recorded = spec(ref(held, filters=[cond("hours", "is not null", "")]))
    assert figure(world(held), recorded, "?", data) == 8 / 9


@pytest.mark.parametrize(
    ("type_", "written", "answers"),
    [
        ("date", str, (0.5, 4 / 6, 0.5)),
        # A day is every time of it.
        ("timestamp", lambda day: datetime(day.year, day.month, day.day, 9, 30), (0.5, 4 / 6, 0.5)),
        # A day written as text is that day, where every value known of it is one.
        ("string", str, (0.5, 4 / 6, 0.5)),
    ],
)
def test_days_by_how_they_are_kept(type_, written, answers):
    repairs = REPAIRS.model_copy(
        update={"columns": [*REPAIR_COLUMNS, column("since", type_, "time")], "rows": 90000}
    )
    rows = [(*r, r[-1] if type_ == "date" else written(r[-1])) for r in ROWS["plant.repairs"]]
    first = definition("30", "전반비율", count("f", cond("since", "<=", "2026-07-04")), count("n"))
    view = world(first, view=snapshot([MACHINES, repairs, POWER], JOINS))
    for (op, day), answer_ in zip(
        (("<=", "2026-07-04"), ("<=", "2026-07-06"), ("<", "2026-07-05")), answers, strict=True
    ):
        asked = spec(ref(first, filters=[cond("since", op, day)]))
        assert figure(view, asked, "?", {**ROWS, "plant.repairs": rows}) == answer_


@pytest.mark.parametrize("values", [[], ["20260701", "20260708"]])
@pytest.mark.parametrize("form", ["%Y%m%d", "%Y-%m-%d"])
def test_a_day_written_with_no_sign_between_is_that_day_too(values, form):
    """Beside a half that ends on the 4th, however each of the two writes it. Of two days
    listed, none is known to be between."""
    kept = "%Y%m%d" if values else form
    since = column("since", "string", "time", values=values)
    repairs = REPAIRS.model_copy(update={"columns": [*REPAIR_COLUMNS, since], "rows": 90000})
    rows = [(*r, r[-1].strftime(kept)) for r in ROWS["plant.repairs"]]

    def day(op, of):
        return cond("since", op, date(2026, 7, of).strftime(form))

    first = definition("30", "전반비율", count("f", cond("since", "<=", "2026-07-04")), count("n"))
    view = world(first, view=snapshot([MACHINES, repairs, POWER], JOINS))
    upto_6 = UNSETTLED if values else 4 / 6
    for said, share in ((day("<=", 4), 0.5), (day("<", 5), 0.5), (day("<=", 6), upto_6)):
        for asked in (spec(ref(first, filters=[said])), spec(ref(first), filters=[said])):
            assert figure(view, asked, "?", {**ROWS, "plant.repairs": rows}) == share


def test_a_month_written_as_text_is_the_same_only_written_the_same():
    month = column("month", "string", "time")
    known = {"columns": [*REPAIR_COLUMNS, month], "latest_partition": {"month": "2026-07"}}
    repairs = REPAIRS.model_copy(update=known | {"rows": 90000})
    rows = [(*r, "2026-07" if r[-1].day <= 4 else "2026-06") for r in ROWS["plant.repairs"]]
    july = definition("85", "칠월비중", count("j", cond("month", "=", "2026-07")), count("n"))
    view = world(july, view=snapshot([MACHINES, repairs, POWER], JOINS))
    for said, answer_ in (
        (cond("month", "=", "2026-07"), 0.5),
        (cond("month", "in", ["2026-07"]), UNSETTLED),
        (L1, 4 / 5),
    ):
        asked = spec(ref(july, filters=[said]))
        assert figure(view, asked, "?", {**ROWS, "plant.repairs": rows}) == answer_


def test_values_not_known_of_a_column_that_does_not_bear_on_it_change_nothing():
    """The reworked and those of tyres, of the done: no figure's own, whatever a status is."""
    view = with_columns(RATE, column("status", "string", "code"))
    either = {"any_of": [REWORK, TYRE]}
    assert figure(view, spec(ref(RATE, filters=[either, DONE])), "?") == 0.5
    assert figure(view, spec(ref(RATE, filters=[either]), filters=[DONE]), "?") == 0.5


def noting(text):
    """The repairs with a note each, and the rows where `text` of the place of each is it."""
    note = column("note", "string", "other")
    repairs = REPAIRS.model_copy(update={"columns": [*REPAIR_COLUMNS, note], "rows": 90000})
    rows = [(*r, text(i)) for i, r in enumerate(ROWS["plant.repairs"])]
    return snapshot([MACHINES, repairs, POWER], JOINS), {**ROWS, "plant.repairs": rows}


def test_a_word_looked_for_in_a_text():
    notes = ["again", "Again, leak", "leak", None, "once", "leak", "leak", "leaked"]
    view, data = noting(notes.__getitem__)
    share = definition("28", "재발률", count("r", cond("note", "like", "%again%")), count("n"))

    def beside(*filters):
        return figure(world(share, view=view), spec(ref(share, filters=list(filters))), "?", data)

    assert beside() == beside(cond("note", "like", "%again%")) == 0.25
    assert beside(cond("note", "like", "%AGAIN%")) == 0.25
    assert beside(cond("note", "like", "%leak%")) == 0.25  # 1 of the 4 leaks
    assert beside(cond("note", "=", "again")) == CONSTANT
    assert beside(cond("note", "=", "leak")) == CONSTANT
    assert beside(cond("note", "not like", "%again%")) == CONSTANT
    assert beside(cond("note", "is not null", "")) == 2 / 7
    assert beside(cond("note", "like", "again%")) == UNSETTLED


def test_many_words_looked_for_in_one_text():
    """More words than are tried a few together: also those that say several of them."""
    many = [0, 1, 2, 3, 6, 8, 9, 10]  # the words of each repair's note, of these ten
    view, data = noting(lambda i: " ".join(f"w{k}" for k in range(many[i])) or "none")
    words = [cond("note", "like", f"%w{k}%") for k in range(10)]

    def every(*ones):
        return {"any_of": [{"all_of": list(one)} for one in ones]}

    def beside(own, *filters):
        share = definition("35", "언급률", count("r", own), count("n"))
        return figure(world(share, view=view), spec(ref(share, filters=list(filters))), "?", data)

    any_of = {"any_of": words}
    assert beside(any_of) == beside(any_of, {"any_of": words[::-1]}) == 7 / 8
    assert beside(any_of, {"any_of": [*words[1:], cond("note", "like", "%none%")]}) == 6 / 7
    assert beside(any_of, {"any_of": words[1:]}) == CONSTANT
    assert beside(any_of, every(words[:3], words[3:6])) == CONSTANT
    # Of the notes of nine of them, those of all ten.
    assert beside(every(words)) == beside(every(words), every(words[::-1])) == 1 / 8
    assert beside(every(words), every(words[:9])) == 1 / 2
    # Up to eight are tried a few together, up to four.
    half = [{"none_of": [w]} if i % 2 else w for i, w in enumerate(words[:8])]
    assert beside(every(half), every(half[::-1])) == beside(every(half)) == 0.0
    some = [*words[:3], *({"none_of": [w]} for w in words[3:5])]
    assert beside(every(some), every(some[::-1])) == beside(every(some)) == 1 / 8


@pytest.mark.parametrize(("columns", "told"), [(8, "held.restated"), (17, UNSETTLED)])
def test_kinds_of_rows_past_those_looked_at_are_not_known(columns, told):
    """Two kinds of values of each of so many columns: said again, and not known to be."""
    more = [column(f"c{i}", "string", "code") for i in range(columns)]
    repairs = REPAIRS.model_copy(update={"columns": [*REPAIR_COLUMNS, *more]})
    any_a = {"any_of": [cond(c.name, "=", "a") for c in more]}
    share = definition("36", "비율", count("r", any_a), count("n"))
    view = world(share, view=snapshot([MACHINES, repairs, POWER], JOINS))
    read = read_held(view, spec(ref(share, filters=[any_a])), "?", may_send_back=True)
    sent = (read.correction or "").partition("]")[0].removeprefix("[")
    assert (sent or read.notes[0].code) == told


def test_days_and_answers_of_yes_or_no():
    columns = [*REPAIR_COLUMNS, column("late", "boolean", "attribute")]
    repairs = REPAIRS.model_copy(update={"columns": columns})
    view = snapshot([MACHINES, repairs, POWER], JOINS)
    data = {**ROWS, "plant.repairs": [(*r, r[2] == "Y") for r in ROWS["plant.repairs"]]}
    late = definition("29", "지연율", count("l", cond("late", "=", "true")), count("n"))
    first = definition("30", "전반비율", count("f", cond("day", "<=", "2026-07-04")), count("n"))

    def beside(held, *filters):
        return figure(world(held, view=view), spec(ref(held, filters=list(filters))), "?", data)

    assert beside(late) == beside(late, cond("late", "=", "TRUE")) == 0.25
    assert beside(late, cond("late", "!=", "false")) == UNSETTLED
    assert beside(late, cond("late", "=", "false")) == CONSTANT
    assert beside(late, cond("late", ">", "false")) == UNSETTLED  # in no order here
    assert beside(first) == beside(first, cond("day", "<", "2026-07-05")) == 0.5
    assert beside(first, cond("day", "between", ["2026-07-03", "2026-07-06"])) == 0.5
    assert beside(first, cond("day", "<=", "2026-07-03")) == CONSTANT


# What the writer, and then the person, is told.


def test_what_is_read_is_said():
    view = world(RATE)
    assert noted(view, spec(ref(RATE)), ALONE) == []
    [(code, said)] = noted(view, spec(ref(RATE, filters=[REWORK])), OF_THEM)
    assert code == "held.restated" and said["term"] == "재작업률" and "rework" in said["said"]
    [(code, said)] = noted(view, spec(ref(RATE, used_terms=["재작업"], filters=[L1])), ALONE)
    assert (code, said) == ("held.restated", {"term": "재작업률", "said": "재작업"})
    # The definition's own name is no condition: nothing is left out by it.
    assert noted(view, spec(ref(RATE, used_terms=["재작업률"])), ALONE) == []
    assert noted(view, spec(ref(RATE, filters=[L1])), ALONE) == []


def test_the_writer_is_told_both_readings_and_the_person_what_to_settle():
    view, asked = world(PER_DONE), spec(ref(PER_DONE, filters=[DONE]))
    question = "완료 수리의 완료 건당 시간은?"
    sent = read_held(view, asked, question, may_send_back=True)
    assert sent.spec == asked  # the writer's own, to be written again
    assert PER_DONE.id in sent.correction and "status = done" in sent.correction
    assert "measures[0]" in sent.correction
    assert sent.rows_told == RowsTold(frozenset({PER_DONE.id}), spec(ref(PER_DONE)))
    # Told on whichever reading says it first, once; the person where the writer cannot be.
    later = read_held(view, asked, question, may_send_back=False, may_tell_rows=True)
    assert (later.correction, later.rows_told) == (sent.correction, sent.rows_told)
    again = read_held(view, asked, question, may_send_back=False)
    assert again.refused == (UNSETTLED, {"term": "완료 건당 시간", "conditions": "status = done"})
    assert again.spec == asked
    # Told of another definition, it was told nothing of this one.
    of_another = RowsTold(frozenset({RATE.id}), asked)
    other = read_held(view, asked, question, may_send_back=False, rows_told=of_another)
    assert other.refused == again.refused
    assert read_held(view, spec(ref(PER_DONE)), question, may_send_back=True).rows_told is None


def test_all_that_is_not_read_is_told_at_once_each_by_its_place():
    asked = spec(
        ref(RATE, excluded_terms=["재작업"]),
        ref(RATE, "y", filters=[cond("rework", "!=", "N")]),
        ref(RATE, "z", filters=[cond("rework", "not in", ["N"])]),
    )
    sent = read_held(world(RATE), asked, "?", may_send_back=True)
    refers = '{"definition": "doc:0000000a"} (\'재작업률\')'
    left_out = spec(ref(RATE), ref(RATE, "y"), ref(RATE, "z"))
    assert sent.spec == asked and sent.rows_told == RowsTold(frozenset({RATE.id}), left_out)
    assert sent.correction == "\n".join(
        [
            "[held.rows_constant] 자료가 정한 계산을 id로 가리키면서 함께 쓴 조건의 행만 세면, 그 "
            "계산은 데이터와 상관없이 늘 같은 값이 됩니다(정의의 두 수가 같은 행을 세거나 한쪽에 "
            "셀 행이 없습니다):",
            f"- measures[0]: {refers}와 ≠ 재작업",
            "정의 그대로의 수를 묻는 질문이면 그 조건을 빼세요. 다른 수를 묻는 질문이면 id로 "
            "가리키지 말고 그 수를 measures에 쓰세요. 질문이 어느 쪽인지 말하지 않으면 clarify로 "
            "물어보세요.",
            "[held.rows_unsettled] 자료가 정한 계산을 id로 가리키면서 함께 쓴 조건이나 용어가, "
            "정의가 이미 정한 것을 다시 말한 것인지 그 행만 골라 세라는 것인지 정할 수 없습니다:",
            f"- measures[1]: {refers}와 rework ≠ N",
            f"- measures[2]: {refers}와 rework not in N",
            "그것을 빼고 다시 쓰면 정의 그대로의 수를, 그대로 두고 다시 쓰면 정의의 모든 "
            "수(분자와 분모 모두)를 그 행에서만 센 수를 답합니다. 그것을 질문의 어느 말에서 "
            "읽었는지 보고 정하세요. 정의의 이름이나 그 계산을 풀어 쓴 말에서 읽었으면 빼는 것이 "
            "맞고, 그 말과 따로 어떤 행만 보라고 한 말에서 읽었으면, 그 행을 다른 말로 불렀어도 "
            "두는 것이 맞습니다. 옆에 쓴 다른 수치만의 조건이면 질문 전체에서 빼고 그 수치에 "
            "쓰세요. 질문이 어느 쪽인지 말하지 않으면 clarify로 물어보세요.",
        ]
    )
    asked = by_machine(ref(RATE, excluded_terms=["재작업"]))
    sent = read_held(world(RATE), asked, "?", may_send_back=True)
    assert "- over.measures[0]: " in sent.correction


def test_an_id_held_nowhere_is_told_first_and_a_field_of_another_number_with_it():
    view = world(RATE)
    unknown = spec(ref(RATE, excluded_terms=["재작업"]), {"definition": "doc:0", "label": "y"})
    sent = read_held(view, unknown, ALONE, may_send_back=True).correction
    assert "[held.unknown]" in sent
    refused = read_held(view, unknown, ALONE, may_send_back=False).refused
    assert refused is not None and refused[0] == "held.unknown"
    altered = spec(ref(RATE, excluded_terms=["재작업"]), ref(RATE, "y", aggregation="sum"))
    sent = read_held(view, altered, ALONE, may_send_back=True).correction
    assert f"[{CONSTANT}]" in sent and "[held.altered]" in sent
    either = spec(ref(RATE, filters=[{"any_of": [{"definition": "d9"}, REWORK]}]))
    sent = read_held(view, either, ALONE, may_send_back=True).correction
    assert "[held.unknown]" in sent and "d9 / rework = Y" in sent


def test_a_definition_written_by_hand_is_told_with_what_is_not_read():
    timed = HeldDefinition(
        id="d2",
        term="걸린 시간",
        kind="figure",
        table="plant.repairs",
        figure={"op": "+", "left": HOURS, "right": {"number": 1}},
        words="?",
        whole=True,
    )
    held = of_document(timed).model_copy(update={"source": SESSION_SOURCES[0]})
    by_hand = {"op": "+", "left": HOURS, "right": {"number": 2}}
    total = {"aggregation": "sum", "table": "plant.repairs", "expression": by_hand, "label": "t"}
    asked = spec(total, ref(RATE, excluded_terms=["재작업"]))
    view = world(RATE, terms=[*CONCEPTS, held])
    sent = read_held(view, asked, "걸린 시간은?", may_send_back=True).correction
    assert "[held.hand_written]" in sent and f"[{CONSTANT}]" in sent
    # Told for another question, it is held to none that does not say its word.
    sent = read_held(view, asked, "?", may_send_back=True).correction
    assert "[held.hand_written]" not in sent and f"[{CONSTANT}]" in sent


# A stored spec, read again.


def placed_spec(view, asked, question):
    read = read_held(view, asked, question, may_send_back=True)
    assert read.correction is None and read.refused is None
    return read.spec


def test_a_stored_spec_is_as_it_was_answered():
    view = world(RATE)
    for asked in (
        spec(ref(RATE)),
        spec(ref(RATE, filters=[L1])),
        spec(ref(RATE, used_terms=["재작업"], filters=[L1])),
        spec(count("n"), ref(RATE), filters=[REWORK]),
    ):
        stored = placed_spec(view, asked, OF_THEM)
        again = read_held(view, stored, OF_THEM, may_send_back=False, replayed=True)
        assert again.spec == stored and again.refused is None
        assert not [n for n in again.notes if n.code == "held.restated"]
        assert told(view, stored, OF_THEM) == told(view, asked, OF_THEM)


def test_a_stored_spec_is_read_by_the_definition_as_it_is_now():
    """The rate was of done repairs; it is of reworks now."""
    done = definition("a", "재작업률", count("rework", DONE), count("repairs"))
    beside = [REWORK, L1]
    stored = placed_spec(world(done), spec(ref(done, filters=beside)), OF_THEM)
    assert figure(world(done), stored, OF_THEM) == 1.0  # both reworks of L1 are done
    now = read_held(world(RATE), stored, OF_THEM, may_send_back=False, replayed=True)
    assert [n.code for n in now.notes] == ["held.changed", "held.restated"]
    assert figure(world(RATE), stored, OF_THEM) == 0.4
    # What is left beside it is kept with it, to be read by the next change.
    assert figure(world(done), now.spec, OF_THEM) == 0.8
    # Nor is one asked of again that was answered: it is of the rows it was of.
    other = placed_spec(world(done), spec(ref(done, filters=[cond("rework", "!=", "N")])), OF_THEM)
    now = read_held(world(RATE), other, OF_THEM, may_send_back=False, replayed=True)
    assert [n.code for n in now.notes] == ["held.changed"]
    assert counted(world(RATE), now, OF_THEM)[0][0] == 1.0  # as far as the rows here tell


def test_a_stored_spec_the_writer_was_told_of_is_what_it_was_told():
    """On the rows it says, whatever the question's words. The term beside the id is of a spec
    written by hand: no release keeps one so. The one before left such a term out before it
    kept the spec, and this one keeps it in the figures it narrows; it is written beside the id
    again only where the definition is another since, and was of those rows (below)."""
    view = world(PER_DONE)
    for question in ("완료 수리의 완료 건당 시간은?", "완료 건당 시간은?"):
        for asked in (
            spec(ref(PER_DONE, filters=[DONE])),
            spec(ref(PER_DONE), used_terms=["완료"]),
            spec(ref(PER_DONE, used_terms=["완료"])),
        ):
            again = read_held(view, asked, question, may_send_back=False, replayed=True)
            assert counted(view, again, question)[0][0] == pytest.approx(17 / 6, abs=5e-4)
    asked = spec(ref(PER_DONE, used_terms=["완료"], filters=[L1]))
    again = read_held(view, asked, question, may_send_back=False, replayed=True)
    assert counted(view, again, question)[0][0] == 9 / 4
    constant = spec(ref(RATE, excluded_terms=["재작업"]))
    again = read_held(world(RATE), constant, OF_THEM, may_send_back=False, replayed=True)
    assert again.refused is not None and again.refused[0] == CONSTANT


# The whole answer.


@dataclass
class Writes:
    """An engine writing the specs given in turn (the last again), each request kept: each an
    edit of the answer before it where one is given (`edit`)."""

    specs: list[QuerySpec]
    edit: SpecEdit | None = None
    name: str = "scripted"
    asked: list[SpecRequest] = field(default_factory=list)

    def author(self, request: SpecRequest) -> Authored:
        self.asked.append(request)
        given = self.specs[min(len(self.asked), len(self.specs)) - 1]
        return Authored(given, {}, edit=self.edit)


class NoModel:
    def converse(self, **request):
        raise AssertionError("a scripted answer asks no model")


def answered(view, question, *specs, before=None, data=ROWS, later=()):
    engine = Writes(list(specs), SpecEdit(edits_previous=True) if before else None)
    shown = PreviousAnswer(question="?", engine="queryspec", sql="SELECT 1", spec=before)
    with following(shown if before else None):
        found = answer(
            question,
            view,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(view, data),
            today=TODAY,
            later=later,
            check=False,
        )
    return found, len(engine.asked)


def codes(found):
    return [n.code for n in found.notes]


def replayed(view, question, stored):
    """The answer of a stored spec, given again as it was kept."""
    return answer(
        question,
        view,
        client=NoModel(),
        model_id="m",
        engine=ReplayEngine(stored),
        run_sql=on_duck(view, ROWS),
        today=TODAY,
        check=False,
    )


OF_THE_DONE = "'시간'은(는) 정의의 모든 수를 {}인 행만으로 셌습니다."
THE_DONE = "'완료'은(는) 정의대로 status = done인 것만 셌습니다."


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        (
            spec(ref(PER_DONE, "시간", used_terms=["완료"])),
            {OF_THE_DONE.format("완료"), THE_DONE},
        ),
        (spec(ref(PER_DONE, "시간"), used_terms=["완료"]), {THE_DONE}),
        (spec(ref(PER_DONE, "시간", filters=[DONE])), {OF_THE_DONE.format("status = done")}),
    ],
)
def test_an_answer_of_those_rows_is_of_them_by_a_definition_corrected_since(asked, said):
    """The writer, told, kept the rows: 17 hours over the 6 done. The owner counts the hours of
    2 or more alone since: 16 of them over the 6, not the 31 of every repair. It is said that
    the definition changed and which rows it is counted on, never that they are not narrowed."""
    view, question = world(PER_DONE), "다 고친 수리만 놓고 완료 건당 시간은?"
    shown, readings = answered(view, question, asked)
    assert (shown.rows, readings) == ([["2.833333", "17.0", "6"]], 2)
    again = replayed(view, question, shown.spec)
    assert (again.rows, {n.text for n in again.notes}) == (shown.rows, said)
    since = definition("21", PER_DONE.term, hours("hours", LONG_HOURS), count("done", DONE))
    now = replayed(world(since), question, shown.spec)
    changed = "'완료 건당 시간'의 정의가 바뀌어, 바뀐 정의로 다시 계산했습니다."
    assert now.rows == [["2.666667", "16.0", "6"]]
    assert {n.text for n in now.notes} == {changed, *said}


def test_a_term_said_again_is_answered_on_the_first_reading():
    view = world(RATE)
    for question, beside in (
        (ALONE, {"used_terms": ["재작업"]}),
        (OF_THEM, {"used_terms": ["재작업"]}),
        (ALONE, {"used_terms": ["재작업들"]}),
        (ALONE, {"filters": [REWORK]}),
    ):
        found, readings = answered(view, question, spec(ref(RATE, "재작업률", **beside)))
        assert (found.status, found.rows, readings) == ("answered", [["0.25", "2", "8"]], 1)
        # Said once: neither as a condition its rows were held to, nor as one left out.
        assert codes(found) == ["held.restated"]
    listed = spec(
        ref(RATE, "재작업률", used_terms=["재작업"]),
        restricting=[{"words": "재작업", "by": ["재작업"]}],
    )
    found, readings = answered(view, ALONE, listed)
    assert (found.rows, readings) == ([["0.25", "2", "8"]], 1)


def test_written_so_again_it_is_of_those_rows_and_left_out_it_is_as_defined():
    view, asked = world(PER_DONE), spec(ref(PER_DONE, "시간", filters=[DONE]))
    question = "완료된 수리의 완료 건당 시간은?"
    found, readings = answered(view, question, asked)
    assert (found.status, readings) == ("answered", 2)
    assert float(found.rows[0][0]) == pytest.approx(17 / 6, abs=1e-3)
    [narrowed] = [n for n in found.notes if n.code == "held.narrowed"]
    assert narrowed.params == {"measure": "시간", "conditions": "status = done"}
    # Told the two readings, the writer writes the one meant.
    per_done = {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "시간"}
    meant = spec(hours("hours", DONE), count("done", DONE), per_done)
    found, readings = answered(view, question, asked, meant)
    assert (found.status, readings) == ("answered", 2)
    assert float(found.rows[0][2]) == pytest.approx(17 / 6, abs=1e-3)
    found, readings = answered(view, question, asked, spec(ref(PER_DONE, "시간")))
    assert float(found.rows[0][0]) == pytest.approx(32 / 6, abs=1e-3)


def test_rows_first_said_on_a_later_reading_are_told_then_and_once():
    """Read again for the days the question says, held nowhere in it, it says them."""
    view, question = world(PER_DONE), "2026년 7월에 완료된 수리의 완료 건당 시간은?"
    of_july = {"stated": [{"kind": "period", "quote": "2026년 7월"}], "time_sense": "period"}
    july = [cond("day", "between", ["2026-07-01", "2026-07-31"])]
    first = spec(ref(PER_DONE, "시간"), **of_july)
    said, left_out = (
        spec(ref(PER_DONE, "시간", filters=own), **of_july, filters=july) for own in ([DONE], [])
    )
    june = ("r9", "m1", "N", "oil", "done", 100.0, date(2026, 6, 30))
    data = {**ROWS, "plant.repairs": [*ROWS["plant.repairs"], june]}
    for again, per_done in ((said, 17 / 6), (left_out, 32 / 6)):
        found, readings = answered(view, question, first, said, again, data=data)
        assert (found.status, readings) == ("answered", 3)
        assert float(found.rows[0][0]) == pytest.approx(per_done, abs=1e-3)


def test_rows_asked_after_are_of_the_question_s_period_where_the_next_reading_lists_none():
    """Asked which rows are meant, the writer leaves the condition out, and the month and its
    listing with it: 132 hours over the 7 done of every day would be answered for the 32 over
    the 6 of July. The month is the question's yet, looked for in each reading after."""
    view, question = world(PER_DONE), "2026년 7월에 완료된 수리의 완료 건당 시간은?"
    june = ("r9", "m1", "N", "oil", "done", 100.0, date(2026, 6, 30))
    data = {**ROWS, "plant.repairs": [*ROWS["plant.repairs"], june]}
    first = spec(ref(PER_DONE, "시간", filters=[DONE]), **OF_JULY, filters=JULY)
    of_july, unlisted = (spec(ref(PER_DONE, "시간"), **x, filters=JULY) for x in (OF_JULY, {}))
    dropped = spec(ref(PER_DONE, "시간"))
    for after, readings in (([of_july], 2), ([unlisted], 2), ([dropped, of_july], 3)):
        found, made = answered(view, question, first, *after, data=data)
        assert (found.rows, made) == ([["5.333333", "32.0", "6"]], readings)
    found, made = answered(view, question, first, dropped, data=data)
    assert (found.status, found.rows, made) == ("not_answerable", [], 3)
    # No date of the first holds the month, and it is told of the rows alone: of the month then,
    # once. The writer that lists it no more after that says it was none.
    undated = spec(ref(PER_DONE, "시간", filters=[DONE]), **OF_JULY)
    found, made = answered(view, question, undated, dropped, of_july, data=data)
    assert (found.rows, made) == ([["5.333333", "32.0", "6"]], 3)
    issue = {"stated": [{"kind": "period", "quote": "7월"}]}
    named = spec(ref(PER_DONE, "시간", filters=[DONE]), **issue)
    found, made = answered(
        view, "7월호에 실린 완료 수리의 완료 건당 시간은?", named, dropped, data=data
    )
    assert (found.rows, made) == ([["18.857143", "132.0", "7"]], 3)


def test_told_of_its_rows_a_reading_is_still_sent_back_for_a_mistake():
    """Which of the two is meant is no mistake: the one reading a mistake has is not spent."""
    view, question = world(PER_DONE), "완료된 수리의 완료 건당 시간은?"
    asked = spec(ref(PER_DONE, "시간", filters=[DONE]))
    mistaken = spec(ref(PER_DONE, "시간", filters=[cond("state", "=", "done")]))
    found, readings = answered(view, question, asked, mistaken, asked)
    assert (found.status, readings) == ("answered", 3)
    assert float(found.rows[0][0]) == pytest.approx(17 / 6, abs=1e-3)
    found, readings = answered(view, question, asked, mistaken)
    assert (found.status, readings) == ("not_answerable", 3)


def test_one_number_for_every_data_is_not_answered():
    asked = spec(ref(RATE, "비율", excluded_terms=["재작업"]))
    found, readings = answered(world(RATE), "재작업을 뺀 재작업률은?", asked)
    assert (found.status, found.refusal.code, readings) == ("not_answerable", CONSTANT, 2)
    assert "재작업률" in found.message


def test_a_follow_up_keeping_a_condition_read_as_the_definitions_keeps_it():
    """The repairs of rework counted, then: and the rework rate. The condition the edit keeps
    stays with the count, and is no part of the answer before it left out."""
    before = spec(count("수리 건수"), filters=[REWORK])
    asked = spec(count("수리 건수"), ref(RATE, "재작업률"), filters=[REWORK])
    found, readings = answered(world(RATE), "재작업률도 보여줘", asked, before=before)
    assert (found.rows, readings) == ([["2", "0.25", "8"]], 1)
    dropped = spec(count("수리 건수"), ref(RATE, "재작업률"))
    found, readings = answered(world(RATE), "재작업률도 보여줘", dropped, asked, before=before)
    assert (found.rows, readings) == ([["2", "0.25", "8"]], 2)
    assert "sent_back.unkept" in codes(found)


def named(column_):
    return {"table": "plant.repairs", "column": column_}


HOURS = {"column": named("hours")}
HALF = {"op": "*", "left": HOURS, "right": {"number": 0.5}}

KWH_FROM_10, KWH_TO_90 = (cond("kwh", op, n, "plant.power") for op, n in ((">", "10"), ("<", "90")))


def columns_compared(one, op, other):
    return {"columns": {"column": named(one), "op": op, "other": named(other)}}


def compared(expression, op, **to):
    return {"filters": [{"compared": {"expression": expression, "op": op, **to}}]}


def through(name, of, **by):
    return {"applied": {"name": name, "of": of, **by}}


def one_row(each, **kept):
    return {"filters": [{"one_row": {"table": "plant.repairs", "each": each, **kept}}]}


@pytest.mark.parametrize(
    ("said", "words"),
    [
        ({"filters": [L1]}, "line = L1"),
        ({"filters": [L1, cond("hours", ">=", "2")]}, "line = L1, hours ≥ 2"),
        ({"filters": [cond("kind", "not in", ["tyre"])]}, "종류 not in tyre"),
        ({"filters": [cond("hours", "is not null", "")]}, "hours is not null"),
        ({"filters": [{"any_of": [L1, TYRE]}]}, "line = L1 / 종류 = tyre"),
        ({"filters": [{"none_of": [L1, TYRE]}]}, "≠ (line = L1 / 종류 = tyre)"),
        ({"filters": [{"none_of": [{"all_of": [L1, TYRE]}]}]}, "≠ (line = L1, 종류 = tyre)"),
        ({"filters": [cond("kind", "in", ["tyre", "oil"])]}, "종류 in tyre, oil"),
        ({"used_terms": ["일라인"]}, "일라인"),
        ({"excluded_terms": ["일라인"], "used_terms": ["타이어"]}, "타이어, ≠ 일라인"),
        ({"rows_in": [powered(">", "10")]}, "power (kwh > 10)"),
        ({"rows_in": [powered(">", "10") | {"present": False}]}, "≠ power (kwh > 10)"),
        ({"rows_in": [{"table": "plant.power"}]}, "power"),
        (
            {"rows_in": [{"table": "plant.power", "filters": [KWH_FROM_10, KWH_TO_90]}]},
            "power (kwh > 10, kwh < 90)",
        ),
        ({"filters": [{"definition": "d1"}]}, "급한 건"),
        (one_row(["machine_id"], by="day"), "day = max(day) / machine_id"),
        (one_row(["machine_id"], by="day", earliest=True), "day = min(day) / machine_id"),
        (one_row(["machine_id", "kind"]), "1 / machine_id, 종류"),
        (compared(HOURS, ">", value=1.5), "hours > 1.5"),
        (compared(HOURS, ">=", other=HALF), "hours ≥ hours * 0.5"),
        (
            compared({"sqrt": {"op": "+", "left": HALF, "right": HOURS}}, "<", other={"number": 9}),
            "√((hours * 0.5) + hours) < 9",
        ),
        (compared({"rounded": {"of": HALF, "way": "up"}}, ">=", value=2), "⌈hours * 0.5⌉ ≥ 2"),
        (compared(through("log10", HOURS), ">", value=0.3), "log10(hours) > 0.3"),
        (compared(through("ln", HALF), ">=", other=HOURS), "ln(hours * 0.5) ≥ hours"),
        (compared(through("abs", HALF), "<", value=2), "|hours * 0.5| < 2"),
        (
            compared(through("power", HALF, by={"number": 1.5}), "<", value=9),
            "(hours * 0.5) ^ (1.5) < 9",
        ),
        (
            compared({"rounded": {"of": HOURS, "way": "down", "unit": 0.25}}, "<", value=9),
            "⌊hours⌋ [0.25] < 9",
        ),
        (
            compared({"rounded": {"of": HOURS, "way": "nearest", "unit": 10}}, "<", other=HOURS),
            "⌊hours⌉ [10] < hours",
        ),
        (
            {"filters": [columns_compared("repair_id", "!=", "machine_id")]},
            "repair_id ≠ machine_id",
        ),
        ({"filters": [columns_compared("kind", "=", "machine_id")]}, "종류 = machine_id"),
        (
            compared({"case": {"branches": [{"when": TYRE, "then": HOURS}]}}, ">", value=2),
            "종류, hours > 2",
        ),
    ],
)
def test_what_the_rows_were_narrowed_to_is_said(said, words):
    view = with_columns(
        RATE, column("kind", "string", "code", values=["tyre", "oil"], label="종류")
    )
    view = view.model_copy(update={"terms": [*view.terms, urgent(OIL)]})
    question = "일라인과 타이어 수리의 재작업률은?"
    found, readings = answered(view, question, spec(ref(RATE, "재작업률", **said)))
    # Where no repair meets what was said the rate has no value: its writer is told that once.
    none = found.rows[0][0] is None
    assert (found.status, readings) == ("answered", 2 if none else 1)
    [told] = [n for n in found.notes if n.code == "held.narrowed"]
    assert told.params == {"measure": "재작업률", "conditions": words}


def test_a_number_held_is_said_by_its_word():
    timed = HeldDefinition(
        id="d2",
        term="걸린 시간",
        kind="figure",
        table="plant.repairs",
        figure={"op": "+", "left": HOURS, "right": {"number": 1}},
        words="?",
        whole=True,
    )
    held = of_document(timed).model_copy(update={"source": SESSION_SOURCES[0]})
    asked = spec(ref(RATE, "재작업률", **compared({"definition": "d2"}, "<", value=90)))
    found, _ = answered(world(RATE, terms=[*CONCEPTS, held]), "?", asked)
    [told] = [n for n in found.notes if n.code == "held.narrowed"]
    assert told.params["conditions"] == "걸린 시간 < 90"


def test_what_another_path_counted_is_not_said_to_be_the_definitions_rows():
    """No figure says its own unknown: another path writes its query, beside the spec."""
    own = PathAnswer(status="answered", sql="SELECT 7 AS x", columns=["x"], rows=[["7"]])
    direct = Path("direct", lambda *_: own)
    asked = spec(ref(RATE, "재작업률", filters=[L1], when_missing="unknown"))
    found, _ = answered(world(RATE, terms=[]), "L1의 재작업률은?", asked, later=[direct])
    assert (found.engine, found.rows) == ("direct", [["7"]])
    assert found.spec.measures[0].narrowed and codes(found) == []


@pytest.mark.parametrize("whole", [False, True])
def test_the_definitions_own_name_says_nothing_of_the_rows(whole):
    """Of reworks alone, the rate is 1 of 1 and no condition made it so."""
    said = {"used_terms": ["재작업률"]}
    asked = spec(ref(RATE, "재작업률"), **said) if whole else spec(ref(RATE, "재작업률", **said))
    found, _ = answered(world(RATE), ALONE, asked)
    assert (found.rows, codes(found)) == ([["0.25", "2", "8"]], [])
    reworks = [r for r in ROWS["plant.repairs"] if r[2] == "Y"]
    found, _ = answered(world(RATE), ALONE, asked, data={**ROWS, "plant.repairs": reworks})
    assert (found.rows, codes(found)) == ([["1.0", "2", "2"]], [])


OF_REWORKS = cond("repair_id", "in", ["r1", "r4"])  # the two of them, and no word of it
HOURS_SHARE = definition("70", "재작업 시간비율", hours("h", REWORK), hours("t"))
# The hours of a repair reworked over those of any.
LONGER = definition(
    "83",
    "재작업 시간배수",
    *(hours(x, *of) | {"aggregation": "avg"} for x, of in (("h", [REWORK]), ("t", []))),
)
NO_REPAIR = cond("repair_id", "=", "r9")


def of_so_many(number, otherwise=0):
    """`number` where reworked, else 0, or none."""
    branch = {"when": REWORK, "then": {"number": number}}
    rest = {} if otherwise is None else {"otherwise": {"number": otherwise}}
    return {"expression": {"case": {"branches": [branch], **rest}}}


def averaged(name, number, otherwise=0):
    """The rework rate written as one average."""
    average = {"aggregation": "avg", "table": "plant.repairs", "label": "재작업률"}
    return definition(name, "재작업률", average | of_so_many(number, otherwise))


OF_1, OF_100, OF_HALF = averaged("85", 1), averaged("86", 100), averaged("87", 0.5)
OF_THESE_ALONE = averaged("88", 1, None)  # 1, whatever is said of them
IN_HUNDREDTHS = definition(
    "89", "재작업률", count("h") | {"aggregation": "sum"} | of_so_many(100), count("n")
)
OVER_TWOS = definition(
    "90",
    "재작업률",
    count("h") | {"aggregation": "sum"} | of_so_many(200),
    count("n") | {"aggregation": "sum", "expression": {"number": 2}},
)
READINGS = definition(
    "84",
    "재작업당 검침 수",
    {"aggregation": "count", "table": "plant.power", "label": "p"},
    count("r", REWORK),
)
BY_LINE = [{"table": "plant.machines", "column": "line", "label": "line"}]


@pytest.mark.parametrize(
    ("asked", "shown", "same"),
    [
        (spec(ref(RATE, filters=[OF_REWORKS])), [["1.0", "2", "2"]], ["x"]),
        (spec(ref(RATE), filters=[OF_REWORKS]), [["1.0", "2", "2"]], ["x"]),
        # Beside other figures, each by its own.
        (spec(count("n"), ref(RATE, filters=[OF_REWORKS])), [["8", "1.0", "2", "2"]], ["x"]),
        (
            spec(ref(RATE), ref(RATE, "y", filters=[OF_REWORKS])),
            [["0.25", "1.0", "2", "8", "2", "2"]],
            ["y"],
        ),
        (spec(ref(HOURS_SHARE, filters=[OF_REWORKS])), [["1.0", "3.0", "3.0"]], ["x"]),
        # A line of no such repair is none of them; one of another share is not alike.
        (
            spec(ref(RATE, filters=[OF_REWORKS]), dimensions=BY_LINE),
            [["L1", "1.0", "2", "2"], ["L2", None, "0", "0"]],
            ["x"],
        ),
        (
            spec(ref(RATE, filters=[DONE]), dimensions=BY_LINE),
            [["L1", "0.5", "2", "4"], ["L2", "0.0", "0", "2"]],
            [],
        ),
        # No repair at all; two that are one less the other; no share.
        (spec(ref(RATE, filters=[NO_REPAIR])), [[None, "0", "0"]], []),
        (spec(ref(LONGER, filters=[NO_REPAIR])), [[None, None, None]], []),
        (spec(ref(NOT_REWORKED, filters=[OF_REWORKS])), [["0", "2", "2"]], []),
        (spec(ref(KWH, filters=[L1])), [["26.0", "130.0", "5"]], []),
        # One reading and one rework are as many, of no same rows.
        (spec(ref(READINGS, filters=[on_machine("site", "=", "B")])), [["1.0", "1", "1"]], []),
        # Of every repair, whatever they are: the definition itself.
        (spec(ref(RATE)), [["0.25", "2", "8"]], []),
        # Written as one average it is told by its own number, 1 or 100.
        (spec(ref(OF_1, filters=[OF_REWORKS])), [["1.0"]], ["x"]),
        (spec(ref(OF_100), filters=[OF_REWORKS]), [["100.0"]], ["x"]),
        (spec(ref(IN_HUNDREDTHS), filters=[OF_REWORKS]), [["100.0", "200", "2"]], ["x"]),
        (spec(ref(OVER_TWOS), filters=[OF_REWORKS]), [["100.0", "400", "4"]], ["x"]),
        (
            spec(count("n"), ref(OF_1, filters=[OF_REWORKS]), dimensions=BY_LINE),
            [["L1", "5", "1.0"], ["L2", "3", None]],
            ["x"],
        ),
        (spec(ref(OF_1, filters=[DONE]), dimensions=BY_LINE), [["L1", "0.5"], ["L2", "0.0"]], []),
        (spec(ref(OF_1, filters=[NO_REPAIR])), [[None]], []),
        (spec(ref(OF_1)), [["0.25"]], []),
        # Half of each is no whole, nor is one rounded known to be; 1 of nothing else is 1.
        (spec(ref(OF_HALF, filters=[OF_REWORKS])), [["0.5"]], []),
        (spec(ref(OF_1, filters=[OF_REWORKS], decimals=1)), [["1.0"]], []),
        (spec(ref(OF_THESE_ALONE, filters=[L1])), [["1.0"]], []),
    ],
)
def test_a_share_of_the_same_rows_on_both_sides_is_said(asked, shown, same):
    """The reworked are all of r1 and r4: a condition the values do not tell from theirs."""
    averages = (OF_1, OF_100, OF_HALF, OF_THESE_ALONE, IN_HUNDREDTHS, OVER_TWOS)
    view = world(RATE, HOURS_SHARE, LONGER, NOT_REWORKED, KWH, READINGS, *averages)
    found, _ = answered(view, "그 수리들의 그 값은?", asked)
    assert sorted(found.rows) == shown
    assert [n.params["measure"] for n in found.notes if n.code == "held.same_rows"] == same


def test_columns_that_are_not_the_specs_own_are_not_read_as_its_figures():
    view = world(RATE)
    kept = placed_spec(view, spec(ref(RATE, filters=[OF_REWORKS])), "?")
    said = answer_notes(view, kept, ["x", "r", "n"], [["1.0", "2", "2"]])
    assert [n.code for n in said] == ["held.narrowed", "held.same_rows"]
    said = answer_notes(view, kept, ["x", "r", "n", "more"], [["1.0", "2", "2", "2"]])
    assert [n.code for n in said] == ["held.narrowed"]


def test_rows_narrowed_inside_a_query_of_groups_are_said():
    asked = by_machine(ref(RATE, "재작업률", filters=[L1]))
    found, _ = answered(world(RATE), "L1 장비별 재작업률의 평균은?", asked)
    assert float(found.rows[0][0]) == pytest.approx((1 / 3 + 1 / 2) / 2, abs=1e-5)
    [told] = [n for n in found.notes if n.code == "held.narrowed"]
    assert told.params == {"measure": "재작업률", "conditions": "line = L1"}


# A document's classes of the repairs by their hours: the first is the rows of LONG's numerator.
BY_HOURS = HeldDefinition(
    id="doc:000000ff",
    term="시간등급",
    kind="classes",
    table="plant.repairs",
    labels=Labels.model_validate(
        {
            "branches": [
                {"when": LONG_ENOUGH, "label": "장시간"},
                {"when": cond("hours", ">=", "3"), "label": "보통"},
            ],
            "otherwise": "단시간",
        }
    ),
    words="시간등급",
    whole=True,
)


@pytest.mark.parametrize(
    ("name", "written", "answers"),
    [
        ("장시간", [LONG_ENOUGH], [(0.0, 0, 3), (0.375, 3, 8), (pytest.approx(20 / 3), 20, 3)]),
        (
            "보통",
            [cond("hours", ">=", "3"), cond("hours", "<", "5")],
            [(0.0, 0, 2), CONSTANT, (3.5, 7, 2)],
        ),
        (
            "단시간",
            [cond("hours", "<", "3")],
            [(pytest.approx(2 / 3), 2, 3), CONSTANT, (pytest.approx(5 / 3), 5, 3)],
        ),
    ],
)
def test_a_class_of_a_documents_is_read_as_its_conditions_are(name, written, answers):
    """ "The rework rate of the long repairs", the class said by its id: read by the rows it
    keeps, and the share of the long ones said again of themselves."""
    view = world(RATE, LONG, PER_REPAIR, BY_HOURS)
    of = [{"definition": class_id(BY_HOURS.id, name)}]
    for held, one in zip((RATE, LONG, PER_REPAIR), answers, strict=True):
        found = one if isinstance(one, str) else [one]
        for conditions in (of, written):
            assert told(view, spec(ref(held, filters=conditions)), "?") == found
            assert told(view, spec(ref(held), filters=conditions), "?") == found
