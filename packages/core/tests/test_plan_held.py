"""Held definitions (query/held.py, plan/held.py): minted once and checked by code, placed
where a spec refers to them, taken out again, and held to what the model wrote by hand."""

import json
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args, get_origin

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError
from test_query_semantics import column, compiled, run, snapshot, table

from core.knowledge.model import TermKnowledge
from core.query.held import (
    HeldDefinition,
    held_id,
    held_in,
    held_of,
    reference,
    shown,
    split_tag,
)
from core.query.plan import ResolveError
from core.query.plan.expression import exact
from core.query.plan.held import (
    HeldRefused,
    Unequal,
    applied_over,
    canonical,
    collapsed,
    decimal_of,
    hand_written,
    literals,
    minted,
    named_by_word,
    one_pairing,
    one_thing,
    own_numbers,
    parts_of,
    placed,
    referenced,
    rows_kept,
    said_numbers,
    tagged,
    unplaced,
    written_numbers,
)
from core.query.spec import (
    Condition,
    ConditionTree,
    Expression,
    MappedNumber,
    PlanSpec,
    QuerySpec,
    spec_hash,
)

RISK = table(
    "bank.risk",
    [
        column("customer_id", "string", "identifier"),
        column("month", "date", "time"),
        column("behaviour", "double", "measure"),
        column("relation", "double", "measure"),
        column("overdue_ratio", "double", "measure"),
        column("utilization_ratio", "double", "measure"),
        column("segment", "string", "code", values=["A", "B"]),
        column("note", "string", "attribute"),
    ],
)
SNAP = snapshot([RISK])
ROWS = {
    "bank.risk": [
        ("c1", date(2026, 7, 1), 10.0, 0.0, 0.3, 0.1, "A", "x"),
        ("c2", date(2026, 7, 1), 0.0, 10.0, 0.1, 0.3, "A", "y"),
        ("c3", date(2026, 7, 1), 5.0, 5.0, 0.5, 0.5, "B", "z"),
    ]
}
SOURCE = "conversation:c1"


def col(name: str) -> dict:
    return {"column": {"table": "bank.risk", "column": name}}


def times(a: dict, b: dict) -> dict:
    return {"op": "*", "left": a, "right": b}


def plus(a: dict, b: dict) -> dict:
    return {"op": "+", "left": a, "right": b}


def num(n: float) -> dict:
    return {"number": n}


SCORE = plus(times(num(0.6), col("behaviour")), times(num(0.4), col("relation")))
SWAPPED = plus(times(num(0.4), col("behaviour")), times(num(0.6), col("relation")))
SCORE_WORDS = "risk score = 0.6 x behaviour + 0.4 x relation"


def score(words: str = SCORE_WORDS, figure: dict = SCORE) -> HeldDefinition:
    found = minted(
        SNAP,
        term="risk score",
        source=SOURCE,
        words=words,
        table="bank.risk",
        figure=Expression.model_validate(figure),
        condition=None,
        others={},
    )
    assert found is not None
    return found


def high(op: str = ">", value: str = "0.3", on: str = "overdue_ratio") -> HeldDefinition:
    found = minted(
        SNAP,
        term="high risk",
        source=SOURCE,
        words="high risk: overdue ratio over 0.3",
        table="bank.risk",
        figure=None,
        condition=Condition(table="bank.risk", column=on, op=op, value=value),
        others={},
    )
    assert found is not None
    return found


def spec(**fields) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, **fields})


def avg_of(expression: dict, label: str = "score") -> dict:
    return {"table": "bank.risk", "aggregation": "avg", "expression": expression, "label": label}


BY_CUSTOMER = [{"table": "bank.risk", "column": "customer_id", "label": "customer"}]
COUNT = [{"table": "bank.risk", "aggregation": "count", "label": "n"}]


# The models.


def test_an_id_is_of_the_conversation_and_the_word_and_a_correction_keeps_it():
    one, again = score(), score("risk score = 0.4 x behaviour + 0.6 x relation", SWAPPED)
    assert one.id == held_id(SOURCE, "Risk Score ") == again.id
    assert one.id != held_id("conversation:c2", "risk score")
    assert one.id.startswith("d") and len(one.id) == 9
    # Its structure gives its digest: corrected, another; the tag is both.
    assert one.digest() != again.digest() and split_tag(one.tag()) == (one.id, one.digest())


def test_a_definition_holds_the_kind_it_is_and_a_session_id_or_a_document_s():
    d = score()
    with pytest.raises(ValueError, match="held_kind"):
        HeldDefinition.model_validate(d.model_dump() | {"kind": "condition"})
    # Classes are what a document names rows by: labels, and nothing beside them.
    when = {"table": "bank.risk", "column": "customer_id", "op": "is null"}
    labels = {"branches": [{"when": when, "label": "nobody"}], "otherwise": None}
    named = d.model_dump() | {"id": "doc:x", "kind": "classes", "labels": labels}
    with pytest.raises(ValueError, match="held_kind"):
        HeldDefinition.model_validate(named)
    classes = HeldDefinition.model_validate(named | {"figure": None})
    assert classes.structure()["branches"][0]["label"] == "nobody"
    assert "labels" not in d.model_dump() and "labels" not in d.model_dump_json()
    with pytest.raises(ValueError, match="held_kind"):
        HeldDefinition.model_validate(classes.model_dump() | {"kind": "condition"})
    for reserved in ("metric:m1", "x1"):
        with pytest.raises(ValueError, match="held_id"):
            HeldDefinition.model_validate(d.model_dump() | {"id": reserved})
    # A document's formula held for a question (core.query.document_held): its own prefix.
    assert HeldDefinition.model_validate(d.model_dump() | {"id": "doc:x"}).id == "doc:x"


def _term(held: HeldDefinition | None, source: str = SOURCE) -> TermKnowledge:
    return TermKnowledge(
        term="risk score",
        meaning="m",
        source=source,
        added_by="u",
        added_at=SNAP.created_at,
        held=held.model_dump(mode="json") if held else None,
    )


def test_only_a_session_term_holds_a_definition_and_only_a_whole_one_is_shown_by_id():
    d = score()
    assert held_of(_term(d)) == d
    assert held_of(_term(d, "evaluation:r1")) == d
    assert held_of(_term(d, "person")) is None
    assert held_of(_term(None)) is None
    assert held_of(_term(d).model_copy(update={"held": {"id": "x"}})) is None  # unreadable
    with_held = SNAP.model_copy(update={"terms": [_term(d)]})
    assert held_in(with_held) == {d.id: d} and shown(with_held) == {"risk score": d}
    parts = d.model_copy(update={"whole": False})
    assert shown(SNAP.model_copy(update={"terms": [_term(parts)]})) == {}
    assert reference(d) == {"definition": d.id, "reads": "figure", "table": "bank.risk"}


def test_a_document_term_holds_only_a_document_s_definition_and_a_person_s_is_shown_over_it():
    d = score()
    doc = d.model_copy(update={"id": "doc:1234abcd"})
    assert held_of(_term(doc, "document:guide")) == doc
    # A document's term holds no session's id, nor a session's term a document's.
    assert held_of(_term(d, "document:guide")) is None
    assert held_of(_term(doc)) is None
    both = SNAP.model_copy(update={"terms": [_term(d), _term(doc, "document:guide")]})
    assert shown(both) == {"risk score": d}
    again = SNAP.model_copy(update={"terms": [_term(doc, "document:guide"), _term(d)]})
    assert shown(again) == {"risk score": d}


def test_a_term_without_a_definition_dumps_as_before():
    assert "held" not in _term(None).model_dump()
    assert "held" not in json.dumps(TermKnowledge.model_json_schema())


# Minting.


def test_a_formula_of_the_person_s_numbers_on_the_catalog_s_columns_is_held_whole():
    d = score()
    assert d.whole and d.kind == "figure" and d.table == "bank.risk" and d.parts == []
    assert d.words == SCORE_WORDS


@pytest.mark.parametrize(
    ("words", "figure"),
    [
        # A number the person did not write: invented.
        ("risk score = 0.6 x behaviour + 0.4 x relation", plus(SCORE, num(1))),
        # A number they wrote, left out.
        ("risk score = 0.6 x behaviour + 0.4 x relation + 7", SCORE),
    ],
)
def test_an_invented_or_a_left_out_number_holds_the_parts_that_bind(words, figure):
    d = score(words, figure)
    assert not d.whole
    assert {(p.number, p.role, p.op) for p in d.parts} == {
        ("0.6", "weight", "*"),
        ("0.4", "weight", "*"),
    }


def test_a_column_the_catalog_lacks_or_of_no_number_binds_none_of_it():
    for figure in (
        times(num(0.6), col("missing")),
        times(num(0.6), col("note")),
    ):
        assert (
            minted(
                SNAP,
                term="risk score",
                source=SOURCE,
                words="0.6",
                table="bank.risk",
                figure=Expression.model_validate(figure),
                condition=None,
                others={},
            )
            is None
        )
    # A weight on a missing column: the other part still binds.
    d = score(
        "0.6 x behaviour + 0.4 x nothing",
        plus(times(num(0.6), col("behaviour")), times(num(0.4), col("missing"))),
    )
    assert not d.whole and [p.number for p in d.parts] == ["0.6"]


def test_no_structure_two_of_them_or_a_table_the_knowledge_lacks_mint_nothing():
    figure = Expression.model_validate(SCORE)
    condition = Condition(table="bank.risk", column="overdue_ratio", op=">", value="0.3")
    for table_, f, c in (
        ("bank.risk", None, None),
        ("bank.risk", figure, condition),
        ("bank.none", figure, None),
        (None, figure, None),
    ):
        assert (
            minted(
                SNAP,
                term="t",
                source=SOURCE,
                words=SCORE_WORDS,
                table=table_,
                figure=f,
                condition=c,
                others={},
            )
            is None
        )


def test_a_percent_is_its_hundredth_and_a_number_of_the_word_itself_need_not_be_used():
    d = score(
        "risk score v2 = 60% of behaviour + 40% of relation",
        SCORE,
    )
    assert d.whole
    assert said_numbers("20% and 3") == {exact(20), exact(0.2), exact(3)}
    # A Japanese text writes the sign, and at times the digits, at full width.
    assert said_numbers("稼働率が80\uff05以上の支店、または1.5 \uff05") == {
        *(exact(80), exact(0.8), exact(1.5), exact(0.015)),
    }
    held = minted(
        SNAP,
        term="top 10 risk",
        source=SOURCE,
        words="top 10 risk: overdue ratio over 0.3",
        table="bank.risk",
        figure=None,
        condition=Condition(table="bank.risk", column="overdue_ratio", op=">", value="0.3"),
        others={},
    )
    assert held is not None and held.whole


def test_a_number_ends_at_a_letter_of_another_script_never_inside_a_latin_name():
    assert written_numbers("연체 비율이 0.3을 넘는 달, 5点, 1,000건") == {
        exact(0.3),
        exact(5),
        exact(1000),
    }
    assert written_numbers("t0 x2 q3_sales v1.2") == set()


def test_a_threshold_is_held_whole_and_its_part_read_from_its_shape():
    d = high()
    assert d.whole and d.kind == "condition"
    assert [(p.number, p.role, p.op) for p in parts_of(d.condition)] == [("0.3", "threshold", ">")]


def test_the_parts_of_a_mapping_a_divisor_an_addend_and_a_compared_number():
    e = Expression.model_validate(
        {
            "op": "-",
            "left": {
                "op": "/",
                "left": {
                    "mapped": {
                        "table": "bank.risk",
                        "column": "segment",
                        "numbers": [{"value": "A", "number": 2}, {"value": "B", "number": 1}],
                    }
                },
                "right": num(4),
            },
            "right": num(3),
        }
    )
    found = {(p.number, p.role, p.op) for p in parts_of(e)}
    assert found == {
        ("2", "mapped", None),
        ("1", "mapped", None),
        ("4", "divisor", "/"),
        ("3", "addend", "-"),
    }
    tree = ConditionTree.model_validate(
        {"compared": {"expression": col("relation"), "op": "<=", "value": 2.5}}
    )
    assert [(p.number, p.role, p.op) for p in parts_of(tree)] == [("2.5", "threshold", "<=")]


def test_a_number_compared_with_written_as_a_number_alone_is_the_threshold_its_value_is():
    alone = ConditionTree.model_validate(
        {"compared": {"expression": col("relation"), "op": "<=", "other": num(2.5)}}
    )
    [part] = parts_of(alone)
    assert (part.number, part.role, part.op) == ("2.5", "threshold", "<=")
    assert part.operand == Expression.model_validate(col("relation"))
    # Compared with another figure: no threshold, whatever number that figure holds.
    other = ConditionTree.model_validate(
        {"compared": {"expression": col("relation"), "op": "<=", "other": col("behaviour")}}
    )
    assert parts_of(other) == []


def test_a_definition_may_refer_to_another_and_binds_through_it():
    ratio = score()
    flag = minted(
        SNAP,
        term="high score",
        source=SOURCE,
        words="high score: risk score over 5",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate(
            {"compared": {"expression": {"definition": ratio.id}, "op": ">", "value": 5}}
        ),
        others={ratio.id: ratio},
    )
    assert flag is not None and flag.whole
    # Its own numbers only: the other's are the other's.
    assert literals(flag.condition) == [exact(5)]


def high_score(ratio: HeldDefinition) -> HeldDefinition:
    """A condition held whole on another definition: the rows its figure puts over 5."""
    found = minted(
        SNAP,
        term="high score",
        source=SOURCE,
        words="high score: risk score over 5",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate(
            {"compared": {"expression": {"definition": ratio.id}, "op": ">", "value": 5}}
        ),
        others={ratio.id: ratio},
    )
    assert found is not None and found.whole
    return found


def test_a_weight_on_another_definition_is_a_part_that_binds_through_it():
    ratio = score()
    twice = minted(
        SNAP,
        term="double score",
        source=SOURCE,
        words="double score: 2 x risk score",
        table="bank.risk",
        # 7 is no number of the words: held in parts, the weight on the other one bound.
        figure=Expression.model_validate(plus(times(num(2), {"definition": ratio.id}), num(7))),
        condition=None,
        others={ratio.id: ratio},
    )
    assert twice is not None and not twice.whole
    assert [(p.number, p.role, p.operand) for p in twice.parts] == [
        ("2", "weight", Expression(definition=ratio.id))
    ]


def test_a_draft_naming_a_table_by_a_former_id_is_held_on_the_table_as_it_is_now():
    aliased = SNAP.model_copy(update={"table_aliases": {"bank.old_risk": "bank.risk"}})
    old = json.loads(json.dumps(SCORE).replace("bank.risk", "bank.old_risk"))
    d = minted(
        aliased,
        term="risk score",
        source=SOURCE,
        words=SCORE_WORDS,
        table="bank.old_risk",
        figure=Expression.model_validate(old),
        condition=None,
        others={},
    )
    assert d is not None and d.whole and d.table == "bank.risk"
    assert d.figure == Expression.model_validate(SCORE)


GRADED = {
    "mapped": {
        "table": "bank.risk",
        "column": "segment",
        "numbers": [{"value": "A", "number": 1}, {"value": "B", "number": 2}],
        "otherwise": 0,
    }
}


def test_a_mapping_s_otherwise_is_a_number_of_it_and_each_part_one_value_alone():
    graded = Expression.model_validate(GRADED)
    assert sorted(literals(graded)) == [0, 1, 2]
    d = minted(
        SNAP,
        term="segment score",
        source=SOURCE,
        words="segment score: A is 1, B is 2, any other 0",
        table="bank.risk",
        figure=graded,
        condition=None,
        others={},
    )
    assert d is not None and d.whole
    # A part is a value read as its number: the other values and the otherwise are not of it.
    read = [
        (p.number, p.operand.mapped.numbers, p.operand.mapped.otherwise) for p in parts_of(graded)
    ]
    assert read == [
        ("1", [MappedNumber(value="A", number=1)], None),
        ("2", [MappedNumber(value="B", number=2)], None),
    ]
    between = Condition(
        table="bank.risk", column="overdue_ratio", op="between", value=["0.1", "0.3"]
    )
    assert literals(between) == [exact(0.1), exact(0.3)]


def test_a_number_before_a_minus_or_a_division_is_no_part_and_either_side_of_a_plus_is_one():
    def found(figure: dict) -> list[tuple]:
        return [(p.number, p.role, p.op) for p in parts_of(Expression.model_validate(figure))]

    assert found({"op": "-", "left": num(10), "right": col("behaviour")}) == []
    assert found({"op": "/", "left": num(1), "right": col("behaviour")}) == []
    assert found(plus(num(3), col("behaviour"))) == [("3", "addend", "+")]


def test_a_threshold_s_number_is_said_as_written_on_its_column_as_its_role_reaches_it():
    [part] = parts_of(
        Condition(table="bank.risk", column="overdue_ratio", via=["j1"], op=">=", value="30.0")
    )
    assert (part.number, part.role, part.op) == ("30", "threshold", ">=")
    assert part.operand == Expression.model_validate(
        {"column": {"table": "bank.risk", "column": "overdue_ratio", "via": ["j1"]}}
    )
    [whole] = parts_of(Condition(table="bank.risk", column="behaviour", op=">", value="30"))
    assert whole.number == "30"


# Placing.


def test_a_reference_is_expanded_tagged_and_compiles_as_the_formula_written_out():
    d = score()
    asked = spec(measures=[avg_of({"definition": d.id})], dimensions=BY_CUSTOMER)
    out = placed(asked, {d.id: d})
    e = out.spec.measures[0].expression
    assert e.held == d.tag() and e.definition is None and e.op == "+"
    assert [n.code for n in out.notes] == ["held.applied"]
    written = spec(measures=[avg_of(SCORE)], dimensions=BY_CUSTOMER)
    assert compiled(SNAP, out.spec).sql == compiled(SNAP, written).sql
    assert sorted(run(SNAP, out.spec, ROWS)) == [("c1", 6.0), ("c2", 4.0), ("c3", 5.0)]
    # Taken out again: the reference as the writer wrote it.
    assert collapsed(out.spec) == asked
    assert tagged(out.spec) == [d.tag()] and referenced(out.spec) == [d.id]


def test_a_reference_composes_and_a_condition_is_placed_where_a_tree_stands():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    asked = spec(
        measures=[avg_of(times({"definition": d.id}, num(100)))],
        filters=[{"definition": h.id}],
    )
    out = placed(asked, held).spec
    assert out.measures[0].expression.left.held == d.tag()
    tree = out.filters[0]
    assert isinstance(tree, ConditionTree) and tree.held == h.tag() and len(tree.all_of) == 1
    assert sorted(run(SNAP, out, ROWS)) == [(500.0,)]
    none_of = spec(measures=COUNT, filters=[{"none_of": [{"definition": h.id}]}])
    assert run(SNAP, placed(none_of, held).spec, ROWS) == [(2,)]


def test_the_rows_a_spec_keeps_by_a_definition_are_those_of_its_conditions_alone():
    """Wherever a condition stands (a filter, one of none, a figure's own, a case's), as the
    writer wrote it or expanded; never a definition computed."""
    d, h = score(), high()
    held, ref = {d.id: d, h.id: h}, {"definition": h.id}
    one = {"case": {"branches": [{"when": ref, "then": num(1)}], "otherwise": num(0)}}
    for fields in (
        {"measures": COUNT, "filters": [ref]},
        {"measures": COUNT, "filters": [{"none_of": [ref]}]},
        {"measures": [{**COUNT[0], "filters": [ref]}]},
        {"measures": [avg_of(one)]},
        {"measures": [avg_of({"definition": d.id})], "filters": [ref, {"any_of": [ref]}]},
    ):
        asked = spec(**fields)
        assert rows_kept(asked) == rows_kept(placed(asked, held).spec) == [h.id]
    computed = spec(measures=[avg_of({"definition": d.id})])
    assert rows_kept(computed) == rows_kept(placed(computed, held).spec) == []


def test_a_kept_spec_is_placed_from_the_definition_as_it_is_now():
    d = score()
    first = placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: d}).spec
    corrected = score("risk score = 0.4 x behaviour + 0.6 x relation", SWAPPED)
    again = placed(first, {d.id: corrected})
    assert again.spec.measures[0].expression.held == corrected.tag()
    assert [n.code for n in again.notes] == ["held.changed", "held.applied"]
    # As it was: placed the same, said applied.
    same = placed(first, {d.id: d})
    assert same.spec == first and [n.code for n in same.notes] == ["held.applied"]


def test_a_definition_gone_is_refused_but_a_replayed_spec_with_none_held_compiles_as_stored():
    d, h = score(), high()
    kept = placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: d}).spec
    with pytest.raises(HeldRefused) as refused:
        placed(kept, {h.id: h})
    assert refused.value.code == "held.gone"
    replayed = placed(kept, {})
    assert replayed.spec == kept and replayed.notes == ()
    assert compiled(SNAP, kept).sql


def test_an_id_not_held_or_of_the_other_kind_is_sent_back_with_the_ids_held():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    out = placed(spec(measures=[avg_of({"definition": "d00000000"})]), held)
    assert out.unknown == ("d00000000",) and out.notes == ()
    wrong = placed(spec(measures=COUNT, filters=[{"definition": d.id}]), held)
    assert wrong.misplaced == (d.id,)
    said = wrong.repair(held)
    assert d.id in said and h.id in said and "risk score" in said


def test_a_cycle_and_a_spec_past_its_size_are_refused():
    d = score()
    looped = d.model_copy(
        update={"figure": Expression.model_validate(times({"definition": d.id}, num(2)))}
    )
    with pytest.raises(HeldRefused) as refused:
        placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: looped})
    assert refused.value.code == "held.cycle"
    big = Expression.model_validate(SCORE)
    for _ in range(4):  # 127 nodes: one fits, two do not
        big = Expression(op="+", left=big, right=big)
    wide = d.model_copy(update={"figure": big})
    with pytest.raises(HeldRefused) as refused:
        placed(
            spec(measures=[avg_of(plus({"definition": d.id}, {"definition": d.id}))]), {d.id: wide}
        )
    assert refused.value.code == "held.size"


def test_the_compiler_refuses_a_reference_left_unplaced():
    d = score()
    asked = spec(measures=[avg_of({"definition": d.id})])
    assert unplaced(asked) == ["measures[0].expression"]
    with pytest.raises(ResolveError) as refused:
        compiled(SNAP, asked)
    assert refused.value.code == "definition.unplaced"


def test_a_spec_with_no_definition_is_the_same_object():
    asked = spec(measures=[avg_of(SCORE)])
    assert placed(asked, {}).spec is asked
    assert placed(asked, {score().id: score()}).spec is asked
    assert collapsed(asked) is asked


def test_each_note_says_the_definition_s_word_and_the_words_it_was_told_in():
    d = score()
    first = placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: d})
    assert [n.params for n in first.notes] == [{"term": "risk score", "words": SCORE_WORDS}]
    corrected = score("risk score = 0.4 x behaviour + 0.6 x relation", SWAPPED)
    again = placed(first.spec, {d.id: corrected})
    assert [n.params for n in again.notes] == [
        {"term": "risk score"},
        {"term": "risk score", "words": corrected.words},
    ]


def test_a_refusal_names_the_definition_gone_and_the_word_of_one_referring_to_itself():
    d, h = score(), high()
    kept = placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: d}).spec
    with pytest.raises(HeldRefused) as refused:
        placed(kept, {h.id: h})
    assert (refused.value.code, refused.value.params) == ("held.gone", {"definition": d.id})
    looped = d.model_copy(
        update={"figure": Expression.model_validate(times({"definition": d.id}, num(2)))}
    )
    with pytest.raises(HeldRefused) as refused:
        placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: looped})
    assert (refused.value.code, refused.value.params) == ("held.cycle", {"term": "risk score"})


def test_a_definition_referring_to_one_not_held_or_of_the_other_kind_is_refused_naming_it():
    d, h = score(), high()
    flag = high_score(d)
    asked = spec(measures=COUNT, filters=[{"definition": flag.id}])
    with pytest.raises(HeldRefused) as refused:
        placed(asked, {flag.id: flag})
    assert (refused.value.code, refused.value.params) == ("held.unknown", {"definition": d.id})
    # A condition's id where the figure it compares stands.
    on_condition = ConditionTree.model_validate(
        {"compared": {"expression": {"definition": h.id}, "op": ">", "value": 5}}
    )
    wrong = flag.model_copy(update={"condition": on_condition})
    with pytest.raises(HeldRefused) as refused:
        placed(asked, {flag.id: wrong, h.id: h})
    assert (refused.value.code, refused.value.params) == ("held.unknown", {"definition": h.id})


def test_a_spec_past_its_size_is_refused_with_the_size_it_passed():
    d = score()
    big = Expression.model_validate(SCORE)
    for _ in range(4):  # 127 nodes: one fits, two do not
        big = Expression(op="+", left=big, right=big)
    wide = d.model_copy(update={"figure": big})
    with pytest.raises(HeldRefused) as refused:
        placed(
            spec(measures=[avg_of(plus({"definition": d.id}, {"definition": d.id}))]), {d.id: wide}
        )
    assert refused.value.params == {"detail": "an expression holds at most 128 nodes"}


def test_a_kept_condition_is_taken_out_as_written_and_placed_again_the_same():
    h = high()
    asked = spec(measures=COUNT, filters=[{"definition": h.id}])
    kept = placed(asked, {h.id: h}).spec
    assert collapsed(kept) == asked and referenced(kept) == [h.id]
    assert placed(kept, {h.id: h}).spec == kept


def test_the_writer_is_told_each_id_it_wrote_amiss_and_every_id_held():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    asked = spec(measures=[avg_of({"definition": "d00000000"})], filters=[{"definition": d.id}])
    out = placed(asked, held)
    assert (out.unknown, out.misplaced) == (("d00000000",), (d.id,))
    assert out.repair(held) == (
        "[held.unknown] 스펙이 쓴 정의 id가 대화의 정의와 맞지 않습니다:\n"
        '- {"definition": "d00000000"}: 이 id의 정의가 없습니다\n'
        f'- {{"definition": "{d.id}"}}: 다른 종류(figure·condition)의 자리에 썼습니다\n'
        f"이 대화의 정의: {d.id} ('risk score', figure), {h.id} ('high risk', condition). "
        "figure는 식(expression)의 자리에, condition은 조건의 자리에 그 id를 그대로 쓰세요."
    )
    # None of them held whole: no id to give in its place.
    in_parts = d.model_copy(update={"whole": False})
    unnamed = placed(spec(measures=[avg_of({"definition": "d00000000"})]), {d.id: in_parts})
    assert unnamed.repair({d.id: in_parts}) == (
        "[held.unknown] 스펙이 쓴 정의 id가 대화의 정의와 맞지 않습니다:\n"
        '- {"definition": "d00000000"}: 이 id의 정의가 없습니다'
    )


# Canonical structure.


def test_commutative_writings_are_one_and_swapped_weights_or_an_order_are_not():
    one = canonical(Expression.model_validate(SCORE))
    turned = plus(times(col("relation"), num(0.4)), times(col("behaviour"), num(0.6)))
    assert canonical(Expression.model_validate(turned)) == one
    assert canonical(Expression.model_validate(SWAPPED)) != one
    minus = {"op": "-", "left": col("behaviour"), "right": col("relation")}
    back = {"op": "-", "left": col("relation"), "right": col("behaviour")}
    assert canonical(Expression.model_validate(minus)) != canonical(Expression.model_validate(back))
    # 0.50 is 0.5; a chain is flat: (a + b) + c is a + (b + c).
    assert canonical(Expression(number=0.50)) == canonical(Expression(number=0.5))
    left = plus(plus(col("behaviour"), col("relation")), num(1))
    right = plus(col("behaviour"), plus(col("relation"), num(1)))
    assert canonical(Expression.model_validate(left)) == canonical(Expression.model_validate(right))


def test_condition_groups_are_sets_an_in_list_too_and_a_group_of_one_its_condition():
    a = {"table": "bank.risk", "column": "segment", "op": "in", "value": ["A", "B"]}
    b = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.30"}
    tree = ConditionTree.model_validate({"all_of": [a, b]})
    turned = ConditionTree.model_validate({"all_of": [b, {**a, "value": ["B", "A"]}]})
    assert canonical(tree) == canonical(turned) == canonical([Condition(**b), Condition(**a)])
    assert canonical(ConditionTree.model_validate({"all_of": [b]})) == canonical(Condition(**b))
    assert canonical(ConditionTree.model_validate({"any_of": [a, b]})) != canonical(tree)
    ge = Condition(**{**b, "op": ">="})
    assert canonical(ge) != canonical(Condition(**b))


SEGMENT_A = {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"}
SEGMENT_B = {**SEGMENT_A, "value": "B"}
OVERDUE = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.3"}
LOW_RELATION = {"table": "bank.risk", "column": "relation", "op": "<", "value": "2"}


def _tree(x: dict):
    return canonical(ConditionTree.model_validate(x))


def test_a_group_of_one_condition_written_more_than_once_is_that_condition():
    a = canonical(Condition(**SEGMENT_A))
    for kind in ("all_of", "any_of"):
        assert _tree({kind: [SEGMENT_A, SEGMENT_A]}) == a
        assert _tree({kind: [SEGMENT_A, {kind: [SEGMENT_A]}, SEGMENT_A]}) == a
        # Two conditions, one of them twice: the group of the two.
        assert _tree({kind: [SEGMENT_A, OVERDUE, SEGMENT_A]}) == _tree({kind: [OVERDUE, SEGMENT_A]})
    assert canonical([Condition(**SEGMENT_A), Condition(**SEGMENT_A)]) == a
    # A none_of is a set of its own, never the condition it leaves out.
    twice = _tree({"none_of": [SEGMENT_A, SEGMENT_A]})
    assert twice == _tree({"none_of": [SEGMENT_A]}) and twice != a


def test_an_any_of_is_flat_as_an_all_of_is_and_a_none_of_is_a_set_of_its_own():
    a, b, c = SEGMENT_A, OVERDUE, LOW_RELATION
    assert _tree({"any_of": [a]}) == canonical(Condition(**a))
    assert _tree({"any_of": [a, {"any_of": [b, c]}]}) == _tree({"any_of": [c, b, a]})
    assert _tree({"all_of": [a, {"all_of": [b, c]}]}) == _tree({"all_of": [c, b, a]})
    # Never across kinds: an any_of inside an all_of is one condition of it.
    assert _tree({"all_of": [a, {"any_of": [b, c]}]}) != _tree({"all_of": [a, b, c]})
    assert _tree({"none_of": [a, b]}) == _tree({"none_of": [b, a]})
    assert _tree({"none_of": [a]}) != canonical(Condition(**a))
    assert len({_tree({kind: [a, b]}) for kind in ("all_of", "any_of", "none_of")}) == 3


def test_a_condition_s_values_not_in_a_set_between_in_order_and_one_value_exactly():
    def of(op: str, value: str | list[str], column: str = "overdue_ratio"):
        return canonical(Condition(table="bank.risk", column=column, op=op, value=value))

    assert of("not in", ["A", "B"], "segment") == of("not in", ["B", "A"], "segment")
    assert of("between", ["0.1", "0.3"]) == of("between", ["0.10", "0.3"])
    assert of("between", ["0.1", "0.3"]) != of("between", ["0.3", "0.1"])
    assert of(">", "0.3") != of(">", "0.03")


def test_conditions_differing_in_what_one_leaves_unset_are_one_group_in_any_order():
    holders = {**SEGMENT_A, "reading": "holders"}
    either = _tree({"any_of": [SEGMENT_A, holders]})
    assert either == _tree({"any_of": [holders, SEGMENT_A]})
    assert either != canonical(Condition(**SEGMENT_A))


def _compared(expression: dict, op: str, value: float | None = None, other: dict | None = None):
    side = {"value": value} if other is None else {"other": other}
    return _tree({"compared": {"expression": expression, "op": op, **side}})


def test_a_number_compared_is_its_figure_its_comparison_and_what_it_is_compared_with():
    over = _compared(col("behaviour"), ">", 5)
    assert over == _compared(col("behaviour"), ">", 5.0)
    for other in (
        _compared(col("behaviour"), ">", 6),
        _compared(col("behaviour"), ">=", 5),
        _compared(col("relation"), ">", 5),
    ):
        assert other != over
    beside = _compared(col("behaviour"), ">", other=col("relation"))
    assert beside == _compared(col("behaviour"), ">", other=col("relation"))
    assert beside != _compared(col("relation"), ">", other=col("behaviour"))
    assert beside != over


def test_a_number_compared_with_is_one_written_as_a_value_or_as_a_number_alone():
    over = _compared(col("behaviour"), ">", 5)
    assert _compared(col("behaviour"), ">", other=num(5)) == over
    assert _compared(col("behaviour"), ">", other=num(5.0)) == over
    assert _compared(col("behaviour"), ">", other=num(6)) != over
    assert _compared(col("behaviour"), ">=", other=num(5)) != over


# The hand-written check.


def test_a_formula_written_by_hand_as_held_is_the_definition_and_one_written_otherwise_is_not():
    d = score()
    held = {d.id: d}
    turned = plus(times(col("relation"), num(0.4)), times(col("behaviour"), num(0.6)))
    same = hand_written(spec(measures=[avg_of(turned)]), held, "average risk score")
    assert same.unequal == () and same.spec.measures[0].expression == Expression(definition=d.id)
    other = hand_written(spec(measures=[avg_of(SWAPPED)]), held, "average risk score")
    assert other.unequal and other.unequal[0].at == "measures[0].expression"
    assert other.spec.measures[0].expression.op == "+"
    assert d.id in other.repair(held)
    # Inside a figure of its own (x 100): the inner node is it.
    scaled = hand_written(spec(measures=[avg_of(times(turned, num(100)))]), held, "q")
    assert scaled.spec.measures[0].expression.left == Expression(definition=d.id)


def test_a_figure_sharing_no_column_and_number_is_no_attempt():
    d = score()
    plain = hand_written(spec(measures=[avg_of(col("behaviour"))]), {d.id: d}, "q")
    assert plain.unequal == ()
    other = hand_written(
        spec(measures=[avg_of(times(col("overdue_ratio"), num(0.6)))]), {d.id: d}, "q"
    )
    assert other.unequal == ()


def test_a_figure_reading_a_column_more_than_the_definition_beside_it_is_another_number():
    """BIRD-Interact m1 disaster_1: a utilization ratio over the storage a definition takes the
    share of, beside that definition, was sent back as the definition written otherwise."""
    d = score()
    held = {d.id: d}
    wider = times(times(col("overdue_ratio"), col("behaviour")), col("relation"))
    more = avg_of(wider, "another")
    beside = hand_written(spec(measures=[avg_of({"definition": d.id}), more]), held, "q")
    assert beside.unequal == ()
    assert beside.spec.measures[1].expression == Expression.model_validate(wider)
    # No reference to the definition, or to another alone: it may be an attempt at this one.
    other = d.model_copy(update={"id": "d00000009", "term": "another score"})
    for others in ([], [avg_of({"definition": other.id})]):
        alone = hand_written(spec(measures=[*others, more]), {**held, other.id: other}, "q")
        at = f"measures[{len(others)}].expression"
        assert Unequal(d.id, "risk score", at, more=True) in alone.unequal
    # Beside the definition, one of its own columns alone is asked of, and may be another: put
    # in its place, the definition would be shown twice. By hand or by its id.
    for itself in ({"definition": d.id}, SCORE):
        swapped = [avg_of(itself), avg_of(SWAPPED, "again")]
        [found] = hand_written(spec(measures=swapped), held, "q").unequal
        assert found == Unequal(d.id, "risk score", "measures[1].expression", more=True)


def test_a_part_of_a_wider_figure_may_be_another_number_and_its_writer_is_asked_which():
    d = score()
    held = {d.id: d}
    part = {"op": "/", "left": col("behaviour"), "right": col("relation")}
    wider = times(part, col("overdue_ratio"))
    for beside in ([], [avg_of({"definition": d.id})]):
        out = hand_written(spec(measures=[*beside, avg_of(wider, "another")]), held, "q")
        at = f"measures[{len(beside)}].expression"
        # Beside the definition, the figure itself is another; its part may be a writing of it.
        assert out.unequal == (Unequal(d.id, "risk score", f"{at}.left" if beside else at, True),)
        told = out.repair(held)
        assert f'그 자리에 {{"definition": "{d.id}"}}를 쓰고, 다른 수치의 식이면 그대로' in told
    # A column read by a condition of the figure is one it reads too.
    kept = {"branches": [{"when": SEGMENT_A, "then": SWAPPED}], "otherwise": num(0)}
    [found] = hand_written(spec(measures=[avg_of({"case": kept})]), held, "q").unequal
    assert found.more
    # The next figure is read by its own columns, not by those of the one before it.
    after = hand_written(spec(measures=[avg_of(wider), avg_of(SWAPPED, "again")]), held, "q")
    assert [u.more for u in after.unequal] == [True, False]
    # On the definition's columns alone, wherever it is written: that definition, told so.
    scaled = hand_written(spec(measures=[avg_of(times(SWAPPED, num(100)))]), held, "q")
    assert not any(u.more for u in scaled.unequal)
    assert "그대로 두세요" not in scaled.repair(held)


def test_a_threshold_written_by_hand_otherwise_is_an_attempt_unless_the_question_writes_it():
    h = high()
    held = {h.id: h}
    written = spec(
        measures=COUNT,
        filters=[{"table": "bank.risk", "column": "utilization_ratio", "op": ">", "value": "0.3"}],
    )
    assert hand_written(written, held, "how many are high risk").unequal
    # The question's own 0.3: not the definition's, unless on its column.
    assert hand_written(written, held, "how many have utilization over 0.3").unequal == ()
    on_it = spec(
        measures=COUNT,
        filters=[{"table": "bank.risk", "column": "overdue_ratio", "op": ">=", "value": "0.3"}],
    )
    assert hand_written(on_it, held, "how many with overdue over 0.3 are there").unequal
    same = spec(
        measures=COUNT,
        filters=[{"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.30"}],
    )
    out = hand_written(same, held, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=h.id)]


def test_several_conditions_written_apart_are_the_definition_of_all_of_them():
    both = minted(
        SNAP,
        term="watch list",
        source=SOURCE,
        words="watch list: segment A and overdue ratio over 0.3",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate(
            {
                "all_of": [
                    {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"},
                    {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.3"},
                ]
            }
        ),
        others={},
    )
    assert both is not None and both.whole
    written = spec(
        measures=COUNT,
        filters=[
            {"table": "bank.risk", "column": "month", "op": ">=", "value": "2026-07-01"},
            {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.3"},
            {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"},
        ],
    )
    out = hand_written(written, {both.id: both}, "q")
    assert out.unequal == ()
    assert out.spec.filters[0].column == "month"
    assert out.spec.filters[1:] == [ConditionTree(definition=both.id)]


def test_the_code_s_own_nodes_and_rows_in_s_conditions_are_not_read():
    h = high()
    kept = placed(spec(measures=COUNT, filters=[{"definition": h.id}]), {h.id: h}).spec
    assert hand_written(kept, {h.id: h}, "q").spec == kept
    rows_in = spec(
        measures=COUNT,
        rows_in=[
            {
                "table": "bank.risk",
                "filters": [
                    {"table": "bank.risk", "column": "utilization_ratio", "op": ">", "value": "0.3"}
                ],
            }
        ],
    )
    assert hand_written(rows_in, {h.id: h}, "q").unequal == ()


def test_one_definition_in_one_place_is_applied_over_and_any_other_is_not():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    written = spec(measures=[avg_of(SWAPPED)])
    found = hand_written(written, held, "q")
    assert one_pairing(found.unequal)
    over = applied_over(found.spec, found.unequal)
    assert over.measures[0].expression == Expression(definition=d.id)
    two = spec(
        measures=[avg_of(SWAPPED), avg_of(SWAPPED, "again")],
    )
    assert not one_pairing(hand_written(two, held, "q").unequal)


def test_a_definition_held_in_parts_is_never_compared_by_hand():
    d = score().model_copy(update={"whole": False})
    assert hand_written(spec(measures=[avg_of(SWAPPED)]), {d.id: d}, "q").unequal == ()


def test_a_figure_sharing_a_column_and_a_number_or_reading_every_column_is_an_attempt():
    """One that reads only some of its columns may be another number, a part of it."""
    d = score()
    part, every = times(num(0.6), col("behaviour")), plus(col("behaviour"), col("relation"))
    for figure, more in ((part, True), (every, False)):
        out = hand_written(spec(measures=[avg_of(figure)]), {d.id: d}, "q")
        assert out.unequal == (Unequal(d.id, "risk score", "measures[0].expression", more),)


def test_a_condition_attempts_one_by_its_numbers_and_is_said_by_the_definition_and_place():
    h = high()
    held = {h.id: h}
    # On the definition's column, by another comparison: its number is the question's too, so
    # it may be a condition of the question's own.
    compared = {"compared": {"expression": col("overdue_ratio"), "op": ">=", "value": 0.3}}
    out = hand_written(spec(measures=COUNT, filters=[compared]), held, "overdue over 0.3?")
    assert out.unequal == (Unequal(h.id, "high risk", "filters[0]", more=True),)
    # A number of the definition the question does not write, inside a group of the spec's.
    utilization = {**OVERDUE, "column": "utilization_ratio"}
    either = {"any_of": [utilization, {**SEGMENT_A, "value": "B"}]}
    out = hand_written(spec(measures=COUNT, filters=[either]), held, "how many are high risk")
    assert out.unequal == (Unequal(h.id, "high risk", "filters[0].any_of[0]"),)
    # The question's own number on the definition's column, none of the definition's.
    own = spec(measures=COUNT, filters=[{**OVERDUE, "value": "0.5"}])
    assert hand_written(own, held, "overdue over 0.5?").unequal == ()


def test_a_figure_by_a_number_the_person_states_may_be_their_own():
    def of(share: float, column: str = "behaviour") -> dict:
        return times(col(column), num(share))

    margin = score("margin: 30% of behaviour", of(0.3))
    held = {margin.id: margin}

    def more(share: float, question: str, **said) -> bool:
        written = spec(measures=[avg_of(of(share))])
        [found] = hand_written(written, held, question, **said).unequal
        return found.more

    for question in ("a margin of 25%?", "마진을 25%로 보면?", "マージンが25\uff05なら?", "0.25?"):
        assert more(0.25, question), question
        assert not more(0.2, question), question  # nobody's
    # What a percentage leaves of the whole, and what it comes to with it.
    for question in (
        "at a 10% discount?",
        "10% 할인하면?",
        "10%割引すると?",
        "10\uff05割引すると?",
    ):
        assert more(0.9, question) and more(1.1, question) and not more(0.8, question)
    assert not more(0.9, "at 10?")
    # In reply to another word, never to this one.
    assert more(0.25, "q", told=[("cut", "25%")])
    assert not more(0.25, "q", told=[("Risk  Score", "25%")])
    # Every number it changes is to be theirs.
    kinds = {"A": 1.2, "B": 1.0}

    def by_segment(**numbers: float) -> dict:
        pairs = [{"value": v, "number": n} for v, n in numbers.items()]
        read = {"table": "bank.risk", "column": "segment", "numbers": pairs}
        return times(col("behaviour"), {"mapped": read})

    weighed = score("behaviour, A by 1.2 and B by 1.0", by_segment(**kinds))
    for numbers, theirs in (
        ({"A": 1.5, "B": 1.0}, True),
        ({"A": 1.5, "B": 0.9}, False),
        ({"A": 1.0, "B": 1.2}, False),  # none of another: turned about
    ):
        written = spec(measures=[avg_of(by_segment(**numbers))])
        [found] = hand_written(written, {weighed.id: weighed}, "A at 1.5?").unequal
        assert found.more is theirs, numbers


def test_a_condition_the_person_states_by_a_definitions_number_may_be_their_own():
    """ "Big orders are 700 or more", then "what about those under 700?": it was to be the
    definition, and the rows the question does not ask of were counted."""
    h = high()
    held, over = {h.id: h}, {**OVERDUE, "op": ">="}
    written = spec(measures=COUNT, filters=[over])
    for question in ("those of 0.3 or more?", "30% 이상은?", "延滞率が30%以上は?"):
        out = hand_written(written, held, question)
        assert out.unequal == (Unequal(h.id, "high risk", "filters[0]", more=True),), question
        told = out.repair(held)
        assert f'그 자리에 {{"definition": "{h.id}"}}를 쓰고, \'high risk\'이(가) 아닌' in told
        assert "질문이 따로 말한 조건이면 그대로 두세요" in told
    # In reply to what another word means as well, never in reply to what this one does.
    for word, more in (("late", True), ("High  Risk", False)):
        [found] = hand_written(written, held, "q", told=[(word, "0.3 or more")]).unequal
        assert found.more is more
    # Each number of it is to be theirs.
    either = {**OVERDUE, "op": "in", "value": ["0.3", "0.4"]}
    [found] = hand_written(spec(measures=COUNT, filters=[either]), held, "at 0.3?").unequal
    assert not found.more
    # Beside the definition itself there is nothing to ask of it, by hand or by its id.
    for itself in ({"definition": h.id}, OVERDUE):
        kinds = [
            {**COUNT[0], "label": f"n{i}", "filters": [c]} for i, c in enumerate((itself, over))
        ]
        beside = spec(measures=kinds)
        assert hand_written(beside, held, "high risk, and those of 0.3 or more").unequal == ()
        [found] = hand_written(beside, held, "how many are high risk").unequal
        assert found.more
    # A number of a scale is what it comes to.
    large = _held_condition(
        "large: overdue ratio over 50000000", {"all_of": [{**OVERDUE, "value": "50000000"}]}
    )
    from_there = spec(measures=COUNT, filters=[{**over, "value": "50000000"}])
    for question in ("50 million or more?", "5천만 이상은?", "5000万以上は?"):
        [found] = hand_written(from_there, {large.id: large}, question).unequal
        assert found.more, question


def test_the_rows_a_definition_leaves_out_may_be_what_is_asked():
    h = high()
    held, rest = {h.id: h}, {**OVERDUE, "op": "<="}
    [found] = hand_written(spec(measures=COUNT, filters=[rest]), held, "the others?").unequal
    assert found.more
    # Beside the rows it keeps, they are the rest: nothing is asked.
    kinds = [{"definition": h.id}, rest]
    each = [{**COUNT[0], "label": f"n{i}", "filters": [c]} for i, c in enumerate(kinds)]
    assert hand_written(spec(measures=each), held, "each kind?").unequal == ()
    # Some of them are not they, nor those with it: the definition written otherwise.
    for op in ("<", ">="):
        [found] = hand_written(
            spec(measures=COUNT, filters=[{**OVERDUE, "op": op}]), held, "high risk?"
        ).unequal
        assert not found.more


def test_a_condition_kept_of_the_answer_before_is_as_it_was_written_there():
    """The follow-up of a question that stated it writes none of its numbers ("by region?")."""
    h = high()
    held, under = {h.id: h}, {**OVERDUE, "op": ">="}
    before = spec(measures=COUNT, filters=[under])
    after = spec(measures=COUNT, filters=[under], dimensions=BY_CUSTOMER)
    [found] = hand_written(after, held, "by customer?", before=before).unequal
    assert found == Unequal(h.id, "high risk", "filters[0]", more=True)
    # Not one the answer before did not hold, nor the definition's as the code placed it.
    other = spec(measures=COUNT, filters=[{**OVERDUE, "op": "<"}])
    defined = placed(spec(measures=COUNT, filters=[{"definition": h.id}]), held).spec
    for earlier in (None, other, defined):
        [found] = hand_written(after, held, "by customer?", before=earlier).unequal
        assert not found.more
    # One written by a relationship is that condition still.
    routed = spec(measures=COUNT, filters=[{**under, "via": ["by_role"]}])
    [found] = hand_written(after, held, "by customer?", before=routed).unequal
    assert found.more
    # Nor a part of the definition, which the code wrote there in the definition's place.
    watched = watch_list()
    whole = placed(
        spec(measures=COUNT, filters=[{"definition": watched.id}]), {watched.id: watched}
    ).spec
    part = spec(measures=COUNT, filters=[OVERDUE])
    [found] = hand_written(part, {watched.id: watched}, "by customer?", before=whole).unequal
    assert found == Unequal(watched.id, "watch list", "filters[0]")


def test_nothing_attempts_a_definition_the_question_is_not_read_by():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    written = spec(measures=[avg_of(SWAPPED)], filters=[{**OVERDUE, "op": ">="}])
    assert len(hand_written(written, held, "q").unequal) == 2
    assert hand_written(written, held, "q", read_by=[]).unequal == ()
    [found] = hand_written(written, held, "q", read_by=[h.id]).unequal
    assert found == Unequal(h.id, "high risk", "filters[0]")
    # One the answer before alone was computed with is asked of, and never applied over.
    [score_, late] = hand_written(written, held, "q", read_by=[h.id], carried=[d.id]).unequal
    assert (score_.definition, score_.more) == (d.id, True) and not late.more
    # What is the definition is it, whatever the question is read by.
    same = hand_written(spec(measures=[avg_of(SCORE)]), held, "q", read_by=[])
    assert same.spec.measures[0].expression == Expression(definition=d.id)


def test_a_figure_compared_in_another_unit_is_held_to_a_limit_of_that_unit():
    """A free rate is available over capacity, times 100: "a free rate below 10%" written as
    a share under 0.1 keeps those rows, and with the definition put in its place, under 0.1
    of a hundred, none of them."""
    share = {"op": "/", "left": col("behaviour"), "right": col("relation")}
    percent = score("free rate = behaviour / relation x 100", times(share, num(100)))
    held = {percent.id: percent}

    def of(limit: dict, figure: dict = share) -> QuerySpec:
        return spec(measures=COUNT, filters=[{"compared": {"expression": figure, **limit}}])

    under = {"op": "<", "value": 0.1}
    for question in ("a free rate below 10%?", "여유율 10% 미만?", "空き率が10未満は?"):
        assert hand_written(of(under), held, question).unequal == (), question
    assert hand_written(of(under), held, "q", told=[("tight", "below 10%")]).unequal == ()
    # A limit nobody wrote in either unit, or one of the other unit: asked, never replaced.
    for limit, question in (
        (under, "how many are tight?"),
        ({"op": "<", "value": 10}, "a free rate below 10?"),
        ({"op": "<", "other": col("overdue_ratio")}, "below their overdue ratio?"),
    ):
        [found] = hand_written(of(limit), held, question).unequal
        assert found.more, question
    # Shown, it is the definition's percentage, written otherwise.
    [found] = hand_written(spec(measures=[avg_of(share)]), held, "q").unequal
    assert not found.more
    # Another number of its columns compared is no unit of it.
    turned = {"op": "/", "left": col("relation"), "right": col("behaviour")}
    [found] = hand_written(of(under, turned), held, "a free rate below 10%?").unequal
    assert not found.more


def test_a_condition_held_whole_written_inside_a_figure_compared_is_that_definition_there():
    h = high()
    # The rows whose behaviour, counted while high risk (else 0), is over 5.
    of_high = {"branches": [{"when": OVERDUE, "then": col("behaviour")}], "otherwise": num(0)}
    over = {"compared": {"expression": {"case": of_high}, "op": ">", "value": 5}}
    out = hand_written(spec(measures=COUNT, filters=[over]), {h.id: h}, "q")
    assert out.unequal == ()
    when = out.spec.filters[0].compared.expression.case.branches[0].when
    assert when == ConditionTree(definition=h.id)


def test_a_formula_written_by_hand_beside_the_code_s_own_node_of_it_is_that_definition():
    d = score()
    kept = placed(spec(measures=[avg_of(plus({"definition": d.id}, SCORE))]), {d.id: d}).spec
    out = hand_written(kept, {d.id: d}, "q")
    assert out.unequal == ()
    assert out.spec.measures[0].expression.right == Expression(definition=d.id)


def test_every_definition_held_whole_is_compared_whatever_is_held_before_it():
    d = score()
    turned = plus(times(col("relation"), num(0.4)), times(col("behaviour"), num(0.6)))
    written = spec(measures=[avg_of(turned)])
    in_parts = d.model_copy(update={"whole": False, "id": "d00000001", "term": "score in parts"})
    # One referring to a definition no longer held cannot be expanded: passed over.
    orphan = high_score(d.model_copy(update={"id": "d00000002"}))
    for before in (in_parts, orphan):
        out = hand_written(written, {before.id: before, d.id: d}, "q")
        assert out.spec.measures[0].expression == Expression(definition=d.id)
    # One referring to another held is held to as expanded: its condition written out is it.
    flag = high_score(d)
    over = {"compared": {"expression": SCORE, "op": ">", "value": 5}}
    out = hand_written(spec(measures=COUNT, filters=[over]), {flag.id: flag, d.id: d}, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=flag.id)]


def test_a_definition_passed_over_leaves_the_ones_after_it_to_be_compared():
    """Of the figures, and of the conditions: one that is not what is written, one the spec
    refers to beside another number, one whose number is the question's own."""
    first = score()
    load = plus(times(num(0.7), col("overdue_ratio")), times(num(0.3), col("utilization_ratio")))
    turned = plus(times(num(0.3), col("overdue_ratio")), times(num(0.7), col("utilization_ratio")))
    second = score("load = 0.7 x overdue + 0.3 x utilization", load)
    second = second.model_copy(update={"id": "d00000008", "term": "load"})
    figures = {first.id: first, second.id: second}
    for beside in ([], [avg_of({"definition": first.id})]):
        out = hand_written(spec(measures=[*beside, avg_of(turned, "load")]), figures, "q")
        at = f"measures[{len(beside)}].expression"
        assert out.unequal == (Unequal(second.id, "load", at),)
    late, used = high(), {**OVERDUE, "column": "utilization_ratio", "value": "0.8"}
    heavy = _held_condition("heavy user: utilization over 0.8", {"all_of": [used]})
    heavy = heavy.model_copy(update={"id": "d00000007", "term": "heavy user"})
    conditions = {late.id: late, heavy.id: heavy}
    limit = {**used, "op": ">="}
    for beside, asked in (([], "utilization over 0.8?"), ([{"definition": late.id}], "q")):
        out = hand_written(spec(measures=COUNT, filters=[*beside, limit]), conditions, asked)
        at = f"filters[{len(beside)}]"
        assert out.unequal == (Unequal(heavy.id, "heavy user", at, more=asked != "q"),)


def test_an_all_of_not_written_leaves_the_ones_after_it_to_be_found():
    watched = watch_list()
    calm = _held_condition(
        "calm: segment B, relation under 2", {"all_of": [SEGMENT_B, LOW_RELATION]}
    )
    calm = calm.model_copy(update={"id": "d00000006"})
    held = {watched.id: watched, calm.id: calm}
    out = hand_written(spec(measures=COUNT, filters=[SEGMENT_B, LOW_RELATION]), held, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=calm.id)]
    # Nor does one written by a relationship it names none of: that one stays as it is written.
    routed = [{**c, "via": ["by_role"]} for c in (OVERDUE, SEGMENT_A)]
    written = spec(measures=COUNT, filters=[*routed, SEGMENT_B, LOW_RELATION])
    out = hand_written(written, held, "q")
    assert out.unequal == ()
    assert out.spec.filters == [*written.filters[:2], ConditionTree(definition=calm.id)]


def watch_list() -> HeldDefinition:
    found = minted(
        SNAP,
        term="watch list",
        source=SOURCE,
        words="watch list: segment A and overdue ratio over 0.3",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate({"all_of": [SEGMENT_A, OVERDUE]}),
        others={},
    )
    assert found is not None and found.whole
    return found


MONTH = {"table": "bank.risk", "column": "month", "op": ">=", "value": "2026-07-01"}


def test_the_conditions_of_an_all_of_are_it_alone_or_in_a_group_but_never_a_column_s_alone():
    both = watch_list()
    held = {both.id: both}
    alone = hand_written(spec(measures=COUNT, filters=[OVERDUE, SEGMENT_A]), held, "q")
    assert alone.unequal == () and alone.spec.filters == [ConditionTree(definition=both.id)]
    other = {**SEGMENT_A, "value": "B"}
    grouped = {"any_of": [{"all_of": [MONTH, OVERDUE, SEGMENT_A]}, other]}
    out = hand_written(spec(measures=COUNT, filters=[grouped]), held, "q")
    assert out.unequal == ()
    assert out.spec.filters[0].any_of[0].all_of == [
        Condition(**MONTH),
        ConditionTree(definition=both.id),
    ]
    # rows_in's conditions are a column's each (no tree stands there): left as written.
    rows = [{"table": "bank.risk", "filters": [SEGMENT_A, OVERDUE]}]
    rows_in = spec(measures=COUNT, rows_in=rows)
    assert hand_written(rows_in, held, "q").spec == rows_in


def test_an_any_of_held_whole_is_not_its_conditions_written_together():
    note = {"table": "bank.risk", "column": "note", "op": "=", "value": "x"}
    either = minted(
        SNAP,
        term="flagged",
        source=SOURCE,
        words="flagged: segment A or note x",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate({"any_of": [SEGMENT_A, note]}),
        others={},
    )
    assert either is not None and either.whole
    written = spec(measures=COUNT, filters=[SEGMENT_A, note])
    out = hand_written(written, {either.id: either}, "q")
    assert out.unequal == () and out.spec == written


def test_a_spec_with_nothing_written_as_a_definition_is_the_same_object():
    both = watch_list()
    asked = spec(measures=COUNT, filters=[MONTH], dimensions=BY_CUSTOMER)
    assert hand_written(asked, {both.id: both}, "q").spec is asked


def _held_condition(words: str, condition: dict) -> HeldDefinition:
    found = minted(
        SNAP,
        term="flagged",
        source=SOURCE,
        words=words,
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate(condition),
        others={},
    )
    assert found is not None and found.whole
    return found


def test_a_condition_and_a_group_of_it_alone_written_twice_are_one_definition():
    twice = _held_condition("flagged: overdue ratio over 0.3", {"all_of": [OVERDUE, OVERDUE]})
    out = hand_written(spec(measures=COUNT, filters=[OVERDUE]), {twice.id: twice}, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=twice.id)]
    # Held once, written twice in a group: the group is it, one reference in its place.
    h = high()
    grouped = spec(measures=COUNT, filters=[{"any_of": [OVERDUE, OVERDUE]}])
    out = hand_written(grouped, {h.id: h}, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=h.id)]


def test_a_number_compared_held_as_a_value_is_the_definition_written_as_a_number_alone():
    over = _held_condition(
        "flagged: relation over 5",
        {"compared": {"expression": col("relation"), "op": ">", "value": 5}},
    )
    alone = {"compared": {"expression": col("relation"), "op": ">", "other": num(5)}}
    out = hand_written(spec(measures=COUNT, filters=[alone]), {over.id: over}, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=over.id)]


def test_a_condition_written_otherwise_is_applied_over_by_its_reference():
    h = high()
    written = spec(measures=COUNT, filters=[{**OVERDUE, "op": ">="}])
    found = hand_written(written, {h.id: h}, "how many are high risk")
    assert one_pairing(found.unequal)
    assert applied_over(found.spec, found.unequal).filters == [ConditionTree(definition=h.id)]


def test_the_writer_is_told_each_node_written_by_hand_and_the_reference_to_write_there():
    d = score()
    held = {d.id: d}
    two = hand_written(spec(measures=[avg_of(SWAPPED), avg_of(SWAPPED, "again")]), held, "q")
    reference = f'{{"definition": "{d.id}"}}'
    assert two.repair(held) == (
        "[held.hand_written] 대화에서 정한 정의는 코드가 적용합니다. 그 식·조건의 컬럼과 "
        "숫자를 직접 쓰지 말고 id로 가리키세요:\n"
        f"- measures[0].expression: 'risk score'의 정의와 다르게 직접 썼습니다. 그 자리에 "
        f"{reference}를 쓰세요\n"
        f"- measures[1].expression: 'risk score'의 정의와 다르게 직접 썼습니다. 그 자리에 "
        f"{reference}를 쓰세요"
    )


# Old specs.


def _stored_specs() -> list[dict]:
    root = Path(__file__).parents[3]
    found = []
    for path in sorted((root / "scripts/tests/fixtures/spec_exec").glob("*.json")):
        for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
            s = case.get("spec")
            # A case told a definition refers to it by id: held, not as before (risk.json).
            if s is None or any("definition" in t for t in case.get("told", [])):
                continue
            found += [s] if "answerable" in s else list(s.values())
    golden = json.loads((Path(__file__).parent / "golden/compiler.json").read_text("utf-8"))
    found += [c["spec"] for c in golden["cases"].values()]
    return found


def test_every_stored_spec_dumps_hashes_and_places_as_before():
    specs = _stored_specs()
    assert len(specs) > 100
    for raw in specs:
        s = QuerySpec.model_validate(raw)
        dumped = s.model_dump(mode="json")
        assert "definition" not in json.dumps(dumped) and '"held"' not in json.dumps(dumped)
        assert spec_hash(QuerySpec.model_validate(dumped)) == spec_hash(s)
        assert placed(s, {score().id: score()}).spec is s
        assert collapsed(s) is s and unplaced(s) == []


def test_a_reference_is_a_node_of_its_own_and_its_tag_is_the_code_s():
    with pytest.raises(ValueError, match="expression_node"):
        Expression.model_validate({"definition": "d1", "number": 1})
    leaf = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.3"}
    with pytest.raises(ValueError, match="condition_node"):
        ConditionTree.model_validate({"definition": "d1", "all_of": [leaf]})
    ref = Expression(definition="d1")
    assert ref.size() == 1 and ref.columns() == []
    assert ConditionTree(definition="d1").items == []
    # Neither is in the API's schema, nor the tool's while none is held (intent.tool_spec).
    schema = QuerySpec.model_json_schema()["$defs"]
    for model in ("Expression", "ConditionTree"):
        properties = schema[model]["properties"]
        assert "definition" not in properties and "held" not in properties


# A column's values read as numbers: the pairs, exactly.


def _segment(a: float, b: float) -> dict:
    numbers = [{"value": "A", "number": a}, {"value": "B", "number": b}]
    return {"mapped": {"table": "bank.risk", "column": "segment", "numbers": numbers}}


def _segment_case(*pairs: tuple[str, float], otherwise: float | None = None) -> dict:
    branches = [
        {
            "when": {"table": "bank.risk", "column": "segment", "op": "=", "value": v},
            "then": num(n),
        }
        for v, n in pairs
    ]
    other = {} if otherwise is None else {"otherwise": num(otherwise)}
    return {"case": {"branches": branches, **other}}


def _shape(x: dict):
    return canonical(Expression.model_validate(x))


def test_a_mapping_is_its_pairs_written_as_mapped_or_as_a_case_of_its_values():
    told = _shape(_segment(1, 2))
    assert _shape(_segment_case(("A", 1), ("B", 2))) == told
    assert _shape(_segment_case(("B", 2), ("A", 1))) == told
    # Any pair moved is another mapping, though it writes the same numbers.
    assert _shape(_segment(2, 1)) != told
    assert _shape(_segment_case(("A", 2), ("B", 1))) != told
    assert _shape(_segment_case(("A", 1), ("B", 2), otherwise=0)) != told
    # A CASE of another shape is no mapping: a band of a number, a value tested twice.
    over = {"table": "bank.risk", "column": "behaviour", "op": ">", "value": "5"}
    band = {"case": {"branches": [{"when": over, "then": num(1)}]}}
    assert _shape(band)[0] == "case"
    assert _shape(_segment_case(("A", 1), ("A", 2)))[0] == "case"


def test_a_mapping_held_whole_written_with_a_pair_moved_is_sent_back():
    found = minted(
        SNAP,
        term="segment score",
        source=SOURCE,
        words="segment score: A is 1, B is 2",
        table="bank.risk",
        figure=Expression.model_validate(_segment(1, 2)),
        condition=None,
        others={},
    )
    assert found is not None and found.whole
    held = {found.id: found}
    moved = hand_written(spec(measures=[avg_of(_segment(2, 1))]), held, "q")
    assert [u.definition for u in moved.unequal] == [found.id]
    # The same pairs as a CASE are the definition itself.
    same = hand_written(spec(measures=[avg_of(_segment_case(("B", 2), ("A", 1)))]), held, "q")
    assert not same.unequal and same.spec.measures[0].expression.definition == found.id


def test_a_case_is_a_mapping_where_each_branch_tests_values_of_one_column_alone():
    def segment(op: str, value: str | list[str], **more) -> dict:
        return {"table": "bank.risk", "column": "segment", "op": op, "value": value, **more}

    def case(*branches: tuple[dict, dict], otherwise: dict | None = None):
        other = {} if otherwise is None else {"otherwise": otherwise}
        written = [{"when": when, "then": then} for when, then in branches]
        return _shape({"case": {"branches": written, **other}})

    def mapped(*pairs: tuple[str, float], otherwise: float | None = None, via: tuple = ()):
        numbers = [{"value": v, "number": n} for v, n in pairs]
        read = {"table": "bank.risk", "column": "segment", "via": list(via), "numbers": numbers}
        return _shape({"mapped": {**read, "otherwise": otherwise}})

    # A group of one condition is that condition, the values an `in` lists a pair each, a
    # number otherwise the mapping's, and the column the one its join role reaches.
    one_a, one_b = {"all_of": [segment("=", "A")]}, {"any_of": [segment("=", "B")]}
    assert case((one_a, num(1)), (one_b, num(2))) == mapped(("A", 1), ("B", 2))
    assert case((segment("in", ["A", "B"]), num(1))) == mapped(("A", 1), ("B", 1))
    assert case((segment("=", "A"), num(1)), otherwise=num(0)) == mapped(("A", 1), otherwise=0)
    by_role = case((segment("=", "A", via=["j1"]), num(1)))
    assert by_role == mapped(("A", 1), via=("j1",)) and by_role != mapped(("A", 1))
    # Any other CASE is none: two conditions, a complement, a reading, a code set, a figure
    # for a number, a range, a figure otherwise.
    others = [
        case(({"all_of": [segment("=", "A"), OVERDUE]}, num(1))),
        case(({"none_of": [segment("=", "A")]}, num(1))),
        case((segment("=", "A", reading="holders"), num(1))),
        case((segment("=", "A", code_set="s1"), num(1))),
        case((segment("=", "A"), col("behaviour"))),
        case(({**OVERDUE, "op": "between", "value": ["0.1", "0.3"]}, num(1))),
        case((segment("=", "A"), num(1)), otherwise=col("relation")),
    ]
    assert [shape[0] for shape in others] == ["case"] * len(others)


def test_a_case_testing_a_value_written_twice_in_one_branch_is_the_mapping_of_it_once():
    a = {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"}
    b = {**a, "value": "B"}

    def case(*branches: tuple[dict, float]):
        return _shape({"case": {"branches": [{"when": w, "then": num(n)} for w, n in branches]}})

    told = _shape(_segment(1, 2))
    assert case(({"all_of": [a, a]}, 1), ({"any_of": [b, {"all_of": [b]}]}, 2)) == told
    assert case(({**a, "op": "in", "value": ["A", "A"]}, 1), (b, 2)) == told
    # A value tested in two branches is still no mapping: the later one never holds.
    assert case((a, 1), ({**a, "op": "in", "value": ["A", "B"]}, 2))[0] == "case"
    # Nor is a group leaving a value out, nor two conditions.
    assert case(({"none_of": [a, a]}, 1))[0] == "case"
    assert case(({"all_of": [a, OVERDUE]}, 1))[0] == "case"


def test_a_case_of_no_mapping_is_its_branches_and_its_otherwise():
    over = {"table": "bank.risk", "column": "behaviour", "op": ">", "value": "5"}

    def band(otherwise: dict):
        return _shape(
            {"case": {"branches": [{"when": over, "then": num(1)}], "otherwise": otherwise}}
        )

    assert band(num(0)) == band(num(0.0))
    assert band(num(0)) != band(num(1))
    assert band(num(0)) != band(col("relation"))


# The numbers a spec holds.


def _types(annotation: Any) -> list[Any]:
    """An annotation and every type it is made of."""
    return [annotation, *(t for inner in get_args(annotation) for t in _types(inner))]


def number_fields() -> list[tuple[type[BaseModel], str]]:
    """Each field of a number (alone, or a list of them) of every model a spec holds, found
    through its fields' types."""
    seen: list[type[BaseModel]] = []
    found = []
    todo: list[type[BaseModel]] = [PlanSpec]
    while todo:
        model = todo.pop()
        if model in seen:
            continue
        seen.append(model)
        for name, info in model.model_fields.items():
            types = _types(info.annotation)
            todo += [t for t in types if isinstance(t, type) and issubclass(t, BaseModel)]
            if float in types:
                found.append((model, name))
    return found


def _listed(model: type[BaseModel], name: str) -> bool:
    return list in [get_origin(t) for t in _types(model.model_fields[name].annotation)]


def test_every_number_a_spec_holds_is_finite():
    fields = number_fields()
    # An expression's, a mapping's two, a rounding's unit, a compared value, a group's, a
    # subject's rows', a breakdown's bins, the top percents, a distance, a stated number, a
    # formula of figures'.
    assert len(fields) == 12
    for model, name in fields:
        field = TypeAdapter(model.model_fields[name].rebuild_annotation())
        for bad in (float("inf"), float("-inf"), float("nan")):
            with pytest.raises(ValidationError) as refused:
                field.validate_python([bad] if _listed(model, name) else bad)
            assert {e["type"] for e in refused.value.errors()} == {"finite_number"}, (model, name)


def test_a_number_past_every_finite_one_is_refused_where_it_is_written():
    graded = {**GRADED, "mapped": {**GRADED["mapped"], "otherwise": float("inf")}}
    with pytest.raises(ValidationError) as refused:
        spec(measures=[avg_of(graded)])
    [error] = refused.value.errors()
    assert error["loc"] == ("measures", 0, "expression", "mapped", "otherwise")
    assert (error["type"], error["msg"]) == ("finite_number", "Input should be a finite number")
    # As a model's JSON writes it: a number too large for a double, or none.
    for written in ("1e999", "NaN", "-Infinity"):
        raw = json.dumps({"answerable": True, "measures": [avg_of(_segment(1, 2))]})
        with pytest.raises(ValidationError, match="finite_number"):
            QuerySpec.model_validate_json(raw.replace('"number": 2', f'"number": {written}'))


BEYOND = "9" * 400  # a number past every double, in digits


def test_a_number_written_past_every_double_is_none_a_spec_holds_and_holds_no_part():
    # In the words of a definition or a question: no number of them, the others kept.
    assert written_numbers(f"over {BEYOND} or 0.3") == {exact(0.3)}
    assert said_numbers(f"{BEYOND}% or 20%") == {exact(20), exact(0.2)}
    # A threshold written as one (in digits or as a power of ten): no part a spec can
    # hold, so nothing held of the words but their meaning.
    for value in (BEYOND, "1e400"):
        found = minted(
            SNAP,
            term="t",
            source=SOURCE,
            words=f"over {value}% of 0.3",
            table="bank.risk",
            figure=None,
            condition=Condition(table="bank.risk", column="overdue_ratio", op=">", value=value),
            others={},
        )
        assert found is None, value


@pytest.mark.parametrize("value", ["1e1000000000", "-1e-1000000000"])
def test_a_value_past_every_double_s_exponent_is_no_number_and_is_read_at_once(value):
    # A condition's value so written is never expanded into its digits (a worker held for
    # hours), nor read as 0 (the context's least exponent): no number, as one not finite.
    written = Condition(table="bank.risk", column="overdue_ratio", op=">", value=value)
    start = time.perf_counter()
    shape, numbers, parts = canonical(written), list(own_numbers(written)), parts_of(written)
    assert time.perf_counter() - start < 0.5
    assert shape != canonical(written.model_copy(update={"value": "0"}))
    assert (numbers, parts) == ([], [])


def test_a_value_within_a_double_s_exponents_is_its_number_and_an_integer_prints_its_digits():
    # The ends: the largest double's exponent (1.8e308) and the least one's above zero
    # (5e-324) are a number's; one past either is none.
    assert str(decimal_of("1e308")) == "1" + "0" * 308 and decimal_of("1e309") is None
    assert decimal_of("1e-324") == Decimal("1e-324") and decimal_of("1e-325") is None
    # An integer is its digits however written, a part's number too.
    large = "12345678901234567890123456789012345678"  # a DECIMAL(38)'s whole digits
    assert str(decimal_of(large)) == large and str(decimal_of("1.0e30")) == "1" + "0" * 30
    [part] = parts_of(Condition(table="bank.risk", column="overdue_ratio", op=">", value="1e30"))
    assert part.number == "1" + "0" * 30


def test_every_field_of_a_number_is_a_number_the_structure_writes():
    # Read off each model's own fields, never a list of them: a field of a number a model
    # gains later is one of them too.
    for model, name in number_fields():
        value = [0.25] if _listed(model, name) else 0.25
        built = model.model_construct(**dict.fromkeys(model.model_fields) | {name: value})
        assert literals(built) == [exact(0.25)], (model, name)


def test_row_figure_alone_inherits_its_definition_table_without_changing_the_request():
    from core.query.spec import InnerQuery, Measure

    d = score()
    ref = Measure(
        label="Risk",
        aggregation="avg",
        expression=Expression(definition=d.id),
        decimals=2,
        stated=[0],
    )
    spec = QuerySpec(answerable=True, measures=[ref])
    full = placed(spec, {d.id: d}).spec
    assert not ref.table
    assert full.measures[0].table == d.table
    assert run(SNAP, full, ROWS) == [(5.0,)]
    assert placed(full, {d.id: d}).spec == full
    nested = QuerySpec(
        answerable=True, over=InnerQuery(measures=[ref], dimensions=[]), measures=[ref]
    )
    read = placed(nested, {d.id: d}).spec
    assert read.over.measures[0].table == d.table
    assert read.measures[0].table is None
    partial = d.model_copy(update={"whole": False})
    assert placed(spec, {d.id: partial}).spec.measures[0].table is None
    for m in [
        ref.model_copy(update={"table": "bank.portfolio"}),
        ref.model_copy(
            update={"expression": Expression.model_validate(times(num(2), {"definition": d.id}))}
        ),
        ref.model_copy(
            update={"filters": [Condition(table=d.table, column="segment", op="=", value="A")]}
        ),
        ref.model_copy(update={"aggregation": None}),
    ]:
        changed = spec.model_copy(update={"measures": [m]})
        assert placed(changed, {d.id: d}).spec.measures[0].table == m.table


def test_comparison_and_root_keep_each_operands_canonical_route():
    from core.query.spec import ColumnRef, ColumnsCompared

    left = ColumnRef(table="bank.cost", column="amount", via=["paid"])
    right = ColumnRef(table="bank.cost", column="amount", via=["due"])
    comparison = ConditionTree(columns=ColumnsCompared(column=left, op=">", other=right))
    a, b = Expression(column=left), Expression(column=right)
    assert canonical(comparison) == ("columns", canonical(a), ">", canonical(b))
    assert canonical(Expression(sqrt=a)) == ("sqrt", canonical(a))
    assert canonical(Expression(sqrt=a)) != canonical(Expression(sqrt=b))


def test_held_ratio_reuses_the_existing_input_even_with_its_own_presentation_and_evidence():
    from core.query.spec import Derived, Measure

    total = Measure(label="Total", table=RISK.id, aggregation="sum", column="behaviour")
    baseline = total.model_copy(update={"label": "Baseline", "column": "relation"})
    ratio = Measure(label="Ratio", derive=Derived(op="ratio", of=0, other=1))
    h = HeldDefinition(
        id="doc:ratio",
        term="Rate",
        kind="measures",
        table=RISK.id,
        whole=True,
        words="Total divided by baseline",
        measures=[total, baseline, ratio],
    )
    existing = total.model_copy(update={"label": "Shown total", "decimals": 1, "stated": [0]})
    request = Measure(label="Rate", definition=h.id, decimals=2)
    spec = QuerySpec(answerable=True, measures=[existing, request])
    full = placed(spec, {h.id: h}).spec
    assert len(full.measures) == 3
    assert full.measures[0] == existing
    assert full.measures[1].derive == Derived(op="ratio", of=0, other=2)
    assert full.measures[2].column == baseline.column
    assert collapsed(full) == spec


def test_placement_reports_each_missing_and_misused_reference_without_committing_part_of_it():
    from core.query.spec import Measure

    d = score()
    keys = ["doc:first", d.id, "doc:second"]
    request = QuerySpec(
        answerable=True, measures=[Measure(label=key, definition=key) for key in keys]
    )
    result = placed(request, {d.id: d})
    assert result.unknown == ("doc:first", "doc:second")
    assert result.misplaced == (d.id,)
    assert result.spec == request


# What two writings compute, and by which relationship.


def of(name: str, *via: str) -> dict:
    return {"column": {"table": "bank.risk", "column": name, "via": list(via)}}


def distance(op: str = "<", sign: float = -1.0) -> dict:
    """|behaviour - relation| as a CASE of the difference and it turned about."""
    apart = {"op": "-", "left": col("behaviour"), "right": col("relation")}
    turned = times(num(sign), apart)
    when = {"compared": {"expression": apart, "op": op, "value": 0}}
    then, otherwise = (turned, apart) if op == "<" else (apart, turned)
    return {"case": {"branches": [{"when": when, "then": then}], "otherwise": otherwise}}


ROOT = {
    "sqrt": times(
        {"op": "-", "left": col("behaviour"), "right": col("relation")},
        {"op": "-", "left": col("behaviour"), "right": col("relation")},
    )
}


def test_two_numbers_are_one_thing_when_they_come_to_the_same_however_each_is_written():
    def one(a: dict, b: dict) -> bool:
        return one_thing(Expression.model_validate(a), Expression.model_validate(b))

    assert one(distance(), ROOT) and one(distance(">="), distance()) and one(ROOT, distance(">="))
    # The difference with its sign, or a distance of a part of it: other numbers.
    assert not one(distance(), {"op": "-", "left": col("behaviour"), "right": col("relation")})
    assert not one(distance(sign=-0.5), ROOT)
    # Other columns are never one number, whatever the rows made for them come to.
    assert not one(col("behaviour"), col("relation")) and one(col("behaviour"), col("behaviour"))
    assert not one(times(num(0), col("behaviour")), times(num(0), col("relation")))
    # A number and a condition are not one thing.
    assert not one_thing(Expression.model_validate(col("behaviour")), Condition(**OVERDUE))
    above = {"compared": {"expression": col("overdue_ratio"), "op": ">", "other": num(0.3)}}
    assert one_thing(ConditionTree.model_validate(above), Condition(**OVERDUE))
    assert not one_thing(ConditionTree.model_validate(above), Condition(**{**OVERDUE, "op": ">="}))


def test_a_definition_written_another_way_that_computes_it_is_that_definition():
    d = score("gap = |behaviour - relation|", ROOT)
    out = hand_written(spec(measures=[avg_of(distance())]), {d.id: d}, "q")
    assert out.unequal == ()
    assert out.spec.measures[0].expression == Expression(definition=d.id)
    # Of half the distance on one side it is another number of the same columns: asked of.
    out = hand_written(spec(measures=[avg_of(distance(sign=-0.5))]), {d.id: d}, "q")
    assert [u.definition for u in out.unequal] == [d.id]


def test_by_a_relationship_the_definition_leaves_open_it_is_that_definition_as_written():
    """BIRD-Interact r1t: a formula written as defined, reached by the relationship its writer
    named, was sent back as another."""
    d, h, both = score(), high(), watch_list()
    held = {d.id: d, h.id: h, both.id: both}
    by = plus(times(num(0.6), of("behaviour", "j1")), times(num(0.4), col("relation")))
    written = spec(measures=[avg_of(by)], filters=[{**OVERDUE, "via": ["j1"]}])
    out = hand_written(written, {d.id: d, h.id: h}, "q")
    assert out.unequal == () and out.spec == written
    # The conditions of an all_of too, one of them alone among a list's others.
    several = spec(measures=COUNT, filters=[{**OVERDUE, "via": ["j1"]}, MONTH, SEGMENT_A])
    out = hand_written(several, {both.id: both}, "q")
    assert out.unequal == () and out.spec == several
    # Written otherwise it is another whatever it is reached by.
    turned = plus(times(num(0.4), of("behaviour", "j1")), times(num(0.6), col("relation")))
    out = hand_written(spec(measures=[avg_of(turned)]), held, "q")
    assert [(u.definition, u.more) for u in out.unequal] == [(d.id, False)]


def test_a_definition_that_names_its_relationship_is_reached_by_no_other():
    d, both = score(), watch_list()
    by = plus(times(num(0.6), col("behaviour")), times(num(0.4), of("relation", "j1")))
    named = d.model_copy(update={"figure": Expression.model_validate(by)})
    same = hand_written(spec(measures=[avg_of(by)]), {d.id: named}, "q")
    assert same.unequal == ()
    assert same.spec.measures[0].expression == Expression(definition=d.id)
    other = plus(times(num(0.6), col("behaviour")), times(num(0.4), of("relation", "j2")))
    out = hand_written(spec(measures=[avg_of(other)]), {d.id: named}, "q")
    assert [(u.definition, u.more) for u in out.unequal] == [(d.id, False)]
    # From the other end of it: its own columns reached, the related one where it stands.
    turned = plus(times(num(0.6), of("behaviour", "j9")), times(num(0.4), col("relation")))
    written = spec(measures=[avg_of(turned)])
    out = hand_written(written, {d.id: named}, "q")
    assert out.unequal == () and out.spec == written
    # The conditions of an all_of alike: by its own relationship the definition, by another not.
    of_a = {**SEGMENT_A, "via": ["j1"]}
    routed = both.model_copy(
        update={"condition": ConditionTree.model_validate({"all_of": [of_a, OVERDUE]})}
    )
    out = hand_written(spec(measures=COUNT, filters=[OVERDUE, of_a]), {both.id: routed}, "q")
    assert out.unequal == () and out.spec.filters == [ConditionTree(definition=both.id)]
    by_other = spec(measures=COUNT, filters=[OVERDUE, {**SEGMENT_A, "via": ["j2"]}])
    assert hand_written(by_other, {both.id: routed}, "q").unequal != ()


def test_from_another_table_s_rows_the_way_to_the_definition_s_own_comes_first():
    """The orders of key accounts: "gold, and of a branch of 20 or more", told of customers, is
    read from an order through its customer. Written so it was sent back as another."""
    d, both = score(), watch_list()
    by = plus(times(num(0.6), col("behaviour")), times(num(0.4), of("relation", "j1")))
    named = d.model_copy(update={"figure": Expression.model_validate(by)})
    of_a = {**SEGMENT_A, "via": ["j1"]}
    routed = both.model_copy(
        update={"condition": ConditionTree.model_validate({"all_of": [of_a, OVERDUE]})}
    )
    for via, its in (
        (["j9", "j1"], True),
        (["j8", "j9", "j1"], True),
        (["j1", "j9"], False),
        (["j9"], False),
    ):
        reached = plus(
            times(num(0.6), of("behaviour", "j9")), times(num(0.4), of("relation", *via))
        )
        kept = [{**OVERDUE, "via": ["j9"]}, {**SEGMENT_A, "via": via}]
        for written, held in (
            (spec(measures=[avg_of(reached)]), {d.id: named}),
            (spec(measures=COUNT, filters=kept), {both.id: routed}),
            (spec(measures=COUNT, filters=[{"all_of": kept}]), {both.id: routed}),
        ):
            out = hand_written(written, held, "q")
            assert (out.unequal == ()) is its, (via, written)
            assert out.spec == written
    # Each column by its own, never by the one the definition names for another.
    two = plus(times(num(0.6), of("behaviour", "j2")), times(num(0.4), of("relation", "j1")))
    held = {d.id: d.model_copy(update={"figure": Expression.model_validate(two)})}
    for behaviour, relation, its in (("j2", "j1", True), ("j1", "j2", False)):
        reached = plus(
            times(num(0.6), of("behaviour", "j9", behaviour)),
            times(num(0.4), of("relation", "j9", relation)),
        )
        out = hand_written(spec(measures=[avg_of(reached)]), held, "q")
        assert (out.unequal == ()) is its


def test_beside_a_reference_to_a_definition_only_what_it_reads_is_held_to_it():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    # The index the score is made of, shown beside it.
    part = spec(measures=[avg_of({"definition": d.id}), avg_of(times(num(0.6), col("behaviour")))])
    assert hand_written(part, held, "q").unequal == ()
    # Another weighting of its own columns is still asked of.
    twice = spec(measures=[avg_of({"definition": d.id}), avg_of(SWAPPED, "again")])
    assert [u.at for u in hand_written(twice, held, "q").unequal] == ["measures[1].expression"]
    # A condition: on another column by its number, no; on its own, asked of.
    level = {**OVERDUE, "column": "utilization_ratio"}
    beside = spec(measures=COUNT, filters=[{"definition": h.id}, {"any_of": [level, SEGMENT_A]}])
    assert hand_written(beside, held, "q").unequal == ()
    again = spec(measures=COUNT, filters=[{"definition": h.id}, {**OVERDUE, "op": ">="}])
    assert [u.at for u in hand_written(again, held, "q").unequal] == ["filters[1]"]


def test_beside_a_reference_to_a_definition_a_part_of_it_may_hold_of_every_row():
    """Those on the watch list and the rest, each of a relation below 2 alone, as the document has
    both of them: it is asked of every row, and is no writing of the definition by hand."""
    used = {**OVERDUE, "column": "utilization_ratio", "op": "<", "value": "0.9"}
    d = minted(
        SNAP,
        term="watch list",
        source=SOURCE,
        words="watch list: overdue ratio over 0.3, of a relation below 2 and a use below 0.9",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate({"all_of": [LOW_RELATION, used, OVERDUE]}),
        others={},
    )
    assert d is not None and d.whole
    grouped = {
        "table": "bank.risk",
        "label": "risk",
        "labels": {
            "branches": [{"when": {"definition": d.id}, "label": "watched"}],
            "otherwise": "other",
        },
    }
    apart = [
        {**COUNT[0], "label": "watched", "filters": [{"definition": d.id}]},
        {**COUNT[0], "label": "other", "filters": [{"none_of": [{"definition": d.id}]}]},
    ]
    for measures, more in ((COUNT, {"dimensions": [grouped]}), (apart, {})):
        written = spec(measures=measures, filters=[LOW_RELATION, used], **more)
        found = hand_written(written, {d.id: d}, "q")
        assert (found.spec, found.unequal) == (written, ())
        # Its own limit written otherwise, or a part of it, is asked of as before.
        for other in ({**OVERDUE, "op": ">="}, {**used, "op": "<="}):
            wrong = spec(measures=measures, filters=[LOW_RELATION, other], **more)
            assert [u.at for u in hand_written(wrong, {d.id: d}, "q").unequal] == ["filters[1]"]
    # Where nothing refers to it, a part of it is an attempt at it as before.
    alone = spec(measures=COUNT, filters=[LOW_RELATION])
    assert [u.at for u in hand_written(alone, {d.id: d}, "q").unequal] == ["filters[0]"]


def test_a_limit_the_question_writes_on_a_definition_s_own_figure_is_the_question_s():
    """BIRD-Interact r1t vaccine_5: "tighten it to 0.85" was to be the definition's 0.8, or
    refused, for the 100 the figure is divided by."""
    share = {"op": "/", "left": col("behaviour"), "right": num(100)}
    over = {"compared": {"expression": share, "op": ">", "value": 0.8}}
    d = minted(
        SNAP,
        term="stable",
        source=SOURCE,
        words="stable: behaviour / 100 over 0.8",
        table="bank.risk",
        figure=None,
        condition=ConditionTree.model_validate(over),
        others={},
    )
    assert d is not None and d.whole
    tighter = {"compared": {"expression": share, "op": ">", "value": 0.85}}
    written = spec(measures=COUNT, filters=[tighter])
    own = hand_written(written, {d.id: d}, "tighten it to 0.85")
    assert own.unequal == () and own.spec == written
    # A limit no one wrote is its writer's attempt at the definition.
    out = hand_written(written, {d.id: d}, "how many are stable")
    assert [u.at for u in out.unequal] == ["filters[0]"]
    # The definition's own number is the definition's, though the question writes it too, and
    # by whichever relationship its columns are reached.
    routed = {"op": "/", "left": of("behaviour", "j1"), "right": num(100)}
    for figure in (share, routed):
        other = {"compared": {"expression": figure, "op": ">=", "value": 0.8}}
        by_other = spec(measures=COUNT, filters=[other])
        out = hand_written(by_other, {d.id: d}, "over 0.8, of 100")
        assert [u.at for u in out.unequal] == ["filters[0]"]


def test_a_definition_named_by_its_word_where_its_id_goes_is_that_definition():
    d, h = score(), high()
    held = {d.id: d, h.id: h}
    written = spec(
        measures=[avg_of({"definition": "Risk  Score"})], filters=[{"definition": "high risk"}]
    )
    out = named_by_word(written, held)
    assert referenced(out) == [d.id, h.id]
    assert named_by_word(out, held) is out
    # A word of two definitions, of one held in parts, or of none, names none.
    twin = d.model_copy(update={"id": "d00000001"})
    assert named_by_word(written, {**held, twin.id: twin}).measures == written.measures
    in_parts = d.model_copy(update={"whole": False})
    assert named_by_word(written, {**held, d.id: in_parts}).measures == written.measures
    other = spec(measures=[avg_of({"definition": "loss score"})])
    assert named_by_word(other, held) is other


def test_a_definition_held_in_parts_is_written_out_not_named():
    d, h = score(), high()
    in_parts = d.model_copy(update={"whole": False})
    held = {d.id: in_parts, h.id: h}
    for name in (d.id, "Risk Score"):
        said = placed(spec(measures=[avg_of({"definition": name})]), held).repair(held)
        assert said is not None
        assert f'"{name}"}}: id로 가리킬 수 없는 정의입니다' in said
        assert f"이 대화의 정의: {h.id} ('high risk', condition)." in said
    alone = placed(spec(measures=[avg_of({"definition": d.id})]), {d.id: in_parts})
    assert "이 대화의 정의" not in str(alone.repair({d.id: in_parts}))
    # Nor is a definition made of it held whole: what it is made of is not all the person's.
    made = {"op": "*", "left": {"definition": d.id}, "right": num(2)}
    for of, whole in ((d, True), (in_parts, False)):
        twice = minted(
            SNAP,
            term="double risk",
            source=SOURCE,
            words="double risk: 2 times the risk score",
            table="bank.risk",
            figure=Expression.model_validate(made),
            condition=None,
            others={d.id: of},
        )
        assert (twice is not None and twice.whole) is whole
