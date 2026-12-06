"""Held definitions (query/held.py, plan/held.py): minted once and checked by code, placed
where a spec refers to them, taken out again, and held to what the model wrote by hand."""

import json
from datetime import date
from pathlib import Path

import pytest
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
    applied_over,
    canonical,
    collapsed,
    hand_written,
    literals,
    minted,
    one_pairing,
    parts_of,
    placed,
    referenced,
    said_numbers,
    tagged,
    unplaced,
    written_numbers,
)
from core.query.spec import Condition, ConditionTree, Expression, QuerySpec, spec_hash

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


def test_a_definition_holds_the_kind_it_is_and_a_session_id():
    d = score()
    with pytest.raises(ValueError, match="held_kind"):
        HeldDefinition.model_validate(d.model_dump() | {"kind": "condition"})
    for reserved in ("metric:m1", "doc:x", "x1"):
        with pytest.raises(ValueError, match="held_id"):
            HeldDefinition.model_validate(d.model_dump() | {"id": reserved})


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
    for _ in range(3):  # 63 nodes: one fits, two do not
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
