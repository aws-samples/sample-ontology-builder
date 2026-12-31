"""A value the SPARQL, the SQL or a QuerySpec keeps rows by that nothing it was given says
(query/untold_values.py): sent back once, taken as written the second time; one the
question, a person's answer (a term of the conversation), a metric's definition or the
value's label (its own, its code dictionary's) says is kept."""

from datetime import UTC, date, datetime

import pytest
from test_query_semantics import column, snapshot, table

from core.analysis.json_text import JsonField
from core.documents.evidence import GivenRule
from core.knowledge.model import (
    CodeDomain,
    KnowledgeSnapshot,
    MetricKnowledge,
    TermKnowledge,
    ValueLabel,
)
from core.knowledge.rdf import column_property, table_class
from core.query.previous_answer import PreviousAnswer, following
from core.query.sparql import to_sparql
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    InnerQuery,
    Measure,
    MeasureCompare,
    NumbersCompared,
    QuerySpec,
    RowsHaving,
    RowsIn,
)
from core.query.untold_values import (
    given,
    repair,
    sparql_conditions,
    spec_conditions,
    sql_conditions,
    untold,
    untold_in,
)

FLOWS = table(
    "dw.flows",
    [
        column("flow_id", "string", "identifier"),
        column("check_status", "string", "code", values=["Passed", "Failed", "Partial"]),
        column("level", "string", "code", values=["High", "Low"]),
        column("volume", "double", "measure"),
    ],
    role="dimension",
)
KNOWN = snapshot([FLOWS])
CLASS = table_class(KNOWN, "dw.flows")
CHECK = column_property(KNOWN, "dw.flows", "check_status")
LEVEL = column_property(KNOWN, "dw.flows", "level")
VOLUME = column_property(KNOWN, "dw.flows", "volume")


def _listed(condition: str) -> str:
    return (
        f"SELECT ?id ?v WHERE {{ ?r a <{CLASS}> ; <{VOLUME}> ?v ; <{CHECK}> ?c ; "
        f"<{LEVEL}> ?l . {condition} }}"
    )


def _term(meaning: str) -> TermKnowledge:
    return TermKnowledge(
        term="large flow", meaning=meaning, source="conversation:c", added_by="u",
        added_at=datetime.now(UTC),
    )  # fmt: skip


def test_a_value_only_the_catalog_lists_is_no_one_s_condition():
    sparql = _listed('FILTER(?v > 100 && ?c = "Passed")')
    assert untold(KNOWN, "List the large flows", sparql) == ["flows.check_status = 'Passed'"]
    # A triple's object, an IN list and a value compared from the left alike.
    assert untold(KNOWN, "flows", _listed(f'?r <{CHECK}> "Failed" .')) == [
        "flows.check_status = 'Failed'"
    ]
    both = untold(KNOWN, "flows", _listed('FILTER(?c IN ("Passed", "Partial"))'))
    assert both == ["flows.check_status = 'Passed'", "flows.check_status = 'Partial'"]
    assert untold(KNOWN, "flows", _listed('FILTER("Passed" != ?c)'))


def test_a_value_the_question_a_term_a_metric_or_a_label_says_is_kept():
    sparql = _listed('FILTER(?c = "Passed")')
    assert untold(KNOWN, "flows whose check passed", sparql) == []
    told = KNOWN.model_copy(update={"terms": [_term("a flow with check_status Passed")]})
    assert untold(told, "List the large flows", sparql) == []
    metric = MetricKnowledge(
        id="dw.flows.checked", name="checked", label="checked volume", table="dw.flows",
        aggregation="sum", target_column="volume", time_column=None,
        filters=[{"column": "check_status", "op": "=", "value": "Passed"}],
    )  # fmt: skip
    assert untold(KNOWN.model_copy(update={"metrics": [metric]}), "volume", sparql) == []
    labelled = FLOWS.model_copy(
        update={
            "columns": [
                c.model_copy(update={"value_labels": {"Passed": ValueLabel(display="통과")}})
                if c.name == "check_status"
                else c
                for c in FLOWS.columns
            ]
        }
    )
    # A particle written onto a Hangul word leaves it said ('통과' in '통과한').
    assert untold(snapshot([labelled]), "검사를 통과한 흐름", sparql) == []
    assert untold(snapshot([labelled]), "흐름 목록", sparql) == ["flows.check_status = 'Passed'"]
    # Said inside a longer word is not said: 'Low' is not 'Lower'.
    assert untold(KNOWN, "Lower flows", _listed('FILTER(?l = "Low")')) == ["flows.level = 'Low'"]


def test_a_value_in_a_not_exists_list_is_read_as_with_its_triples_one_per_line():
    """rdflib keeps a FILTER (NOT) EXISTS's pattern as parsed: one subject's `;` list is one
    run of its terms (s p1 o1 s p2 o2), read as its triples."""
    lines = _listed(f'FILTER NOT EXISTS {{ ?r <{LEVEL}> ?x . ?r <{CHECK}> "Failed" }}')
    listed = lines.replace(f"?x . ?r <{CHECK}>", f"?x ; <{CHECK}>")
    assert untold(KNOWN, "flows", listed) == ["flows.check_status = 'Failed'"]
    assert untold(KNOWN, "flows", lines) == ["flows.check_status = 'Failed'"]


@pytest.mark.parametrize(
    "optional",
    [
        'OPTIONAL {{ ?o <{level}> ?l ; <{check}> ?c . FILTER(?c = "Passed") }}',
        'OPTIONAL {{ {{ ?o <{level}> ?l ; <{check}> ?c . FILTER(?c = "Passed") }} }}',
        'OPTIONAL {{ ?o <{level}> ?l OPTIONAL {{ ?o <{check}> ?c . FILTER("Passed" = ?c) }} }}',
        "OPTIONAL {{ ?o <{level}> ?l ; <{check}> ?c ; <{volume}> ?w . "
        'FILTER(?w > 100 && (?c IN ("Passed"))) }}',
    ],
    ids=["in it", "in a group of it", "in one within it", "beside another"],
)
def test_a_filter_written_into_an_optional_is_read_as_one_beside_it(optional):
    """What is counted of each level: only the flows that passed, whatever the levels shown."""
    of = optional.format(level=LEVEL, check=CHECK, volume=VOLUME)
    counted = f"SELECT ?l (COUNT(?o) AS ?n) WHERE {{ ?r <{LEVEL}> ?l . {of} }} GROUP BY ?l"
    assert untold(KNOWN, "flows of each level", counted) == ["flows.check_status = 'Passed'"]
    assert untold(KNOWN, "flows of each level that Passed", counted) == []


def test_an_optional_of_no_filter_keeps_no_value():
    whole = f"SELECT ?r WHERE {{ ?r <{LEVEL}> ?l OPTIONAL {{ ?r <{CHECK}> ?c }} }}"
    assert sparql_conditions(KNOWN, whole) == []


def test_a_computed_label_and_a_number_are_not_conditions_on_a_value():
    labelled = (
        f'SELECT ?id (IF(?l = "High", 3, 1) AS ?w) WHERE {{ ?r a <{CLASS}> ; <{LEVEL}> ?l ; '
        f"<{VOLUME}> ?v . FILTER(?v > 100) }}"
    )
    assert untold(KNOWN, "weights", labelled) == []


def test_it_goes_back_once_and_the_second_reading_is_taken_as_written():
    kept = _listed('FILTER(?c = "Passed")')
    sent: list = []

    class Model:
        def __init__(self, *answers):
            self.answers = list(answers)

        def converse(self, **request):
            sent.append(request["messages"])
            written = {"answerable": True, "sparql": self.answers.pop(0)}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    dropped = _listed("FILTER(?v > 100)")
    written, _ = to_sparql("List the flows", KNOWN, Model(kept, dropped), "m", date(2026, 7, 30))
    assert written.sparql == dropped and len(sent) == 2
    assert "check_status = 'Passed'" in sent[1][-1]["content"][0]["text"]
    sent.clear()
    written, _ = to_sparql("List the flows", KNOWN, Model(kept, kept), "m", date(2026, 7, 30))
    assert written.answerable and written.sparql == kept and len(sent) == 2
    # A follow-up keeps the answer before it's conditions without saying them again.
    sent.clear()
    before = PreviousAnswer(question="Those flows", engine="ontop", sql="", sparql=kept)
    with following(before):
        written, _ = to_sparql("by level", KNOWN, Model(kept), "m", date(2026, 7, 30))
    assert written.sparql == kept and len(sent) == 1


# ---- the SQL a writer wrote, and a QuerySpec's conditions: one notion of what was given


def _sql(where: str) -> str:
    return f'SELECT f.flow_id AS "id" FROM dw.flows AS f {where}'


def test_sql_keeping_rows_by_a_value_nothing_given_says_is_read_as_the_sparql_is():
    sql = _sql("WHERE f.volume > 100 AND f.check_status = 'Passed'")
    assert untold_in(given(KNOWN, "List the large flows"), sql_conditions(KNOWN, sql)) == [
        "flows.check_status = 'Passed'"
    ]
    assert untold_in(given(KNOWN, "flows whose check passed"), sql_conditions(KNOWN, sql)) == []
    # A list, a NOT, a value on the left, a column through its case, an unqualified name
    # read from a CTE, and a HAVING alike; a value said only by the catalog's examples is
    # no one's.
    for where in (
        "WHERE f.check_status IN ('Passed', 'Partial')",
        "WHERE NOT f.check_status = 'Passed'",
        "WHERE 'Passed' <> f.check_status",
        "WHERE LOWER(f.check_status) = 'passed'",
        "GROUP BY f.flow_id, f.level HAVING f.level = 'High'",
    ):
        assert untold_in(given(KNOWN, "flows"), sql_conditions(KNOWN, _sql(where))), where
    cte = (
        "WITH c AS (SELECT flow_id, level FROM dw.flows) SELECT flow_id FROM c WHERE level = 'High'"
    )
    assert untold_in(given(KNOWN, "flows"), sql_conditions(KNOWN, cte)) == ["flows.level = 'High'"]
    # A value a CASE in the SELECT writes is a label it computes, no condition.
    labelled = "SELECT CASE WHEN level = 'High' THEN 3 ELSE 1 END AS w FROM dw.flows"
    assert untold_in(given(KNOWN, "weights"), sql_conditions(KNOWN, labelled)) == []
    # What the code put beside the question says it too (the answer before, a period).
    told = given(KNOWN, "by level", ['{"previous_answer": {"sql": "level = \'High\'"}}'])
    assert untold_in(told, sql_conditions(KNOWN, _sql("WHERE f.level = 'High'"))) == []


def test_a_code_s_name_in_its_dictionary_said_by_the_question_says_the_code():
    coded = table(
        "dw.users",
        [
            column("user_id", "string", "identifier"),
            column("kind_cd", "string", "code", code_domain="D1"),
        ],
    )
    domain = CodeDomain(
        id="D1", table="dw.kinds", code_column="cd", label_column="nm", values={"N": "신규"}
    )
    known = snapshot([coded]).model_copy(update={"code_domains": [domain]})
    sql = "SELECT user_id FROM dw.users WHERE kind_cd = 'N'"
    assert untold_in(given(known, "신규 유저 목록"), sql_conditions(known, sql)) == []
    assert untold_in(given(known, "유저 목록"), sql_conditions(known, sql)) == [
        "users.kind_cd = 'N'"
    ]


def test_a_spec_s_conditions_are_read_but_one_the_code_placed_for_a_definition():
    passed = Condition(table="dw.flows", column="check_status", op="=", value="Passed")
    spec = QuerySpec(answerable=True, filters=[passed])
    assert untold_in(given(KNOWN, "flows"), spec_conditions(KNOWN, spec)) == [
        "flows.check_status = 'Passed'"
    ]
    placed = passed.model_copy(update={"defined": "checked flow"})
    assert spec_conditions(KNOWN, QuerySpec(answerable=True, filters=[placed])) == []
    # A number of a column holding numbers is a number, never a text untold.
    big = Condition(table="dw.flows", column="volume", op=">", value="100")
    [read] = spec_conditions(KNOWN, QuerySpec(answerable=True, filters=[big]))
    assert read.numbers == ("100",) and read.texts == ()


def test_a_particle_written_onto_a_value_leaves_it_said_and_a_named_code_is_code_values():
    sql = _sql("WHERE f.level = 'High'")
    assert untold_in(given(KNOWN, "High인 흐름"), sql_conditions(KNOWN, sql)) == []
    assert untold_in(given(KNOWN, "Higher 흐름"), sql_conditions(KNOWN, sql))
    # A code another column names is checked against that name (code_values), not here.
    named = FLOWS.model_copy(update={"names": {"level": "flow_id"}})
    known = snapshot([named])
    assert untold_in(given(known, "흐름"), sql_conditions(known, sql)) == []


# ---- a field of a column's JSON text, read as a column of its own

ORDERS = table(
    "dw.orders",
    [
        column("order_id", "string", "identifier"),
        column(
            "profile",
            "string",
            "attribute",
            json_fields=[
                JsonField(path=["trade", "mode"], kind="text", seen=9, values=["Spot", "Margin"]),
                JsonField(path=["trade", "scale"], kind="number", seen=9, values=["1", "2", "5"]),
            ],
        ),
    ],
)
TRADED = snapshot([ORDERS])


def _orders(where: str, question: str = "List the orders") -> list[str]:
    sql = f"SELECT o.order_id FROM dw.orders AS o WHERE {where}"
    return untold_in(given(TRADED, question), sql_conditions(TRADED, sql))


def test_a_json_field_compared_as_itself_is_read_as_a_column_is():
    listed = "JSON_EXTRACT_SCALAR(o.profile, '$.trade.mode') IN ('Spot', 'Margin')"
    # The field's samples hold both values: no one's condition by that alone.
    assert _orders(listed) == [
        "orders.profile.trade.mode = 'Spot'",
        "orders.profile.trade.mode = 'Margin'",
    ]
    # Each value of a list is its own: one the question says is kept, the other is not.
    assert _orders(listed, "Margin orders") == ["orders.profile.trade.mode = 'Spot'"]
    assert _orders(listed, "Spot and Margin orders") == []
    # Through a cast, its case, json_value (a path mode too), json_extract, a NOT, a
    # number's text, and a field the catalog does not know alike.
    for where in (
        "TRY_CAST(JSON_EXTRACT_SCALAR(o.profile, '$.trade.scale') AS VARCHAR) IN ('7', '9')",
        "LOWER(json_value(o.profile, 'lax $.trade.mode')) = 'spot'",
        "json_value(o.profile, '$.trade.mode') = 'Spot'",
        "CAST(json_extract(o.profile, '$.trade.mode') AS VARCHAR) = 'Spot'",
        "NOT json_extract_scalar(o.profile, '$.trade.mode') = 'Spot'",
    ):
        assert _orders(where), where
    assert _orders("json_extract_scalar(profile, '$.desk.kind') = 'Hedge'") == [
        "orders.profile.desk.kind = 'Hedge'"
    ]


def test_how_a_condition_compares_is_read_with_the_not_written_in_it_or_before_it():
    said = {
        "f.check_status LIKE 'P%'": "LIKE",
        "f.check_status NOT LIKE 'P%'": "NOT LIKE",
        "NOT f.check_status LIKE 'P%'": "NOT LIKE",
        "NOT f.check_status NOT LIKE 'P%'": "LIKE",
        "f.check_status NOT IN ('Passed')": "NOT IN",
        "NOT f.check_status = 'Passed'": "!=",
    }
    for where, op in said.items():
        assert [k.op for k in sql_conditions(KNOWN, _sql(f"WHERE {where}"))] == [op], where


def test_a_json_field_condition_is_its_json_column_s_too_and_an_element_is_no_field():
    sql = (
        "SELECT order_id FROM dw.orders WHERE json_extract_scalar(profile, '$.trade.mode') = 'Spot'"
    )
    [kept] = sql_conditions(TRADED, sql)
    # A restricting word recorded by the JSON column or by its field reads it.
    assert [c.name for _, c in kept.columns] == ["profile.trade.mode", "profile"]
    assert kept.direct and kept.texts == ("Spot",)
    # An element of a list or a wildcard names no one field: not compared as itself.
    for path in ("$.legs[0].mode", "$.trade.*"):
        assert _orders(f"json_extract_scalar(o.profile, '{path}') = 'Spot'") == [], path


# ---- conditions on what rows come to, never a column compared itself

BUYS = table(
    "dw.buys",
    [
        column("buyer_id", "string", "identifier"),
        column("bought_on", "date", "time"),
        column("due_on", "date", "time"),
        column("amount", "double", "measure"),
        column("paid", "double", "measure"),
        column("place", "string", "dimension"),
    ],
)
BOUGHT = snapshot([BUYS])


def _figures(**spec) -> list[tuple[set[str], str, tuple[str, ...]]]:
    """The conditions of a spec that are on no column itself: what each reads, how, its number."""
    kept = spec_conditions(BOUGHT, QuerySpec(answerable=True, **spec))
    assert not any(k.texts for k in kept)
    return [({c.name for _, c in k.columns}, k.op, k.numbers) for k in kept if not k.direct]


def test_a_condition_on_what_a_subject_s_rows_come_to_is_read_by_the_column_it_sums():
    spent = RowsHaving(aggregation="sum", column="amount", op=">=", value=500)
    there = {"buyer_id", "bought_on", "due_on"}
    kept = _figures(rows_in=[RowsIn(table="dw.buys", having=spent)])
    assert kept == [({"amount"}, ">=", ("500",)), (there, "IN", ())]
    # That it has rows there reads no amount: a word recorded by the amount is not kept so.
    assert _figures(rows_in=[RowsIn(table="dw.buys", present=False)]) == [(there, "NOT IN", ())]
    # Rows counted: by what says which they are, and a measure's own rows alike.
    often = RowsHaving(aggregation="count", op=">", value=0.7)
    counted = Measure(
        table="dw.buys",
        aggregation="count",
        label="Buyers",
        rows_in=[RowsIn(table="dw.buys", having=often)],
    )
    assert _figures(measures=[counted]) == [(there, ">", ("0.7",)), (there, "IN", ())]


def test_a_number_of_a_row_two_columns_of_one_and_a_group_s_figure_are_read_too():
    def ref(name: str) -> ColumnRef:
        return ColumnRef(table="dw.buys", column=name)

    left = Expression(
        op="-", left=Expression(column=ref("amount")), right=Expression(column=ref("paid"))
    )
    owed = ConditionTree(compared=NumbersCompared(expression=left, op=">", value=100_000))
    late = ConditionTree(
        columns=ColumnsCompared(column=ref("bought_on"), op=">", other=ref("due_on"))
    )
    assert _figures(filters=[ConditionTree(all_of=[owed, late])]) == [
        ({"amount", "paid"}, ">", ("100000",)),
        ({"bought_on", "due_on"}, ">", ()),
    ]
    total = Measure(table="dw.buys", aggregation="sum", column="amount", label="Total")
    big = MeasureCompare(measure=0, op=">=", value=500)
    assert _figures(measures=[total], compare=[big]) == [({"amount"}, ">=", ("500",))]
    # A group compared with another figure has no number, and one an inner query keeps is read.
    more = MeasureCompare(measure=0, op=">", other=1)
    assert _figures(measures=[total, total], compare=[more]) == [({"amount"}, ">", ())]
    each = Dimension(table="dw.buys", column="buyer_id", label="Buyer")
    inner = InnerQuery(dimensions=[each], measures=[total], compare=[big])
    assert _figures(over=inner) == [({"amount"}, ">=", ("500",))]
    # Never a text nothing given says: what a spec keeps so is no value of a column.
    spec = QuerySpec(answerable=True, measures=[total], compare=[big])
    assert untold_in(given(BOUGHT, "buyers"), spec_conditions(BOUGHT, spec)) == []


def test_what_keeps_one_figure_s_rows_of_an_inner_question_is_read_by_the_column_there():
    """By whichever way that column is read there. What puts the rows in a class keeps none, and a
    month of a date is no column of the catalog."""

    def kept(*filters: dict, on: str = "measures") -> list[tuple[str, str, tuple[str, ...]]]:
        each = [
            {"table": "dw.buys", "column": "buyer_id", "label": "Buyer"},
            {"table": "dw.buys", "column": "place", "via": ["dw.gifts->dw.buys"], "label": "Place"},
            {"table": "dw.buys", "column": "bought_on", "time_grain": "month", "label": "Month"},
        ]
        paid = {"table": "dw.buys", "aggregation": "sum", "column": "paid", "label": "Paid"}
        counted: dict = {"table": "over", "aggregation": "count", "label": "Buyers"}
        spec: dict = {"measures": [counted]}
        if on == "measures":
            counted["filters"] = list(filters)
        elif on == "filters":
            spec["filters"] = list(filters)
        else:
            branches = [{"when": f, "label": "Near"} for f in filters]
            labels = {"branches": branches, "otherwise": "Far"}
            spec["dimensions"] = [{"table": "over", "label": "Where", "labels": labels}]
        spec |= {"answerable": True, "over": {"dimensions": each, "measures": [paid]}}
        found = spec_conditions(BOUGHT, QuerySpec.model_validate(spec))
        return [(c.name, k.op, k.texts) for k in found for _, c in k.columns]

    north = {"table": "over", "column": "d1", "op": "=", "value": "North"}
    for on in ("measures", "filters"):
        assert kept(north, on=on) == [("place", "=", ("North",))]
        assert kept({"any_of": [north, north | {"value": "East"}]}, on=on) == [
            ("place", "=", ("North",)),
            ("place", "=", ("East",)),
        ]
        assert kept(north | {"column": "d2", "value": "2026-07-01"}, on=on) == []
        assert kept(north | {"column": "m0", "op": ">", "value": "9"}, on=on) == []
    assert kept(north, on="labels") == []


def _case(when, then, otherwise=None) -> Expression:
    branch = CaseBranch(when=when, then=then)
    return Expression(case=Case(branches=[branch], otherwise=otherwise))


def test_what_a_number_is_never_under_or_over_is_its_limit_and_no_cut_off():
    """ "A score is never under 0" is a case of a formula below 0, and of a word of the question
    no more than the formula is (2026-12-27: such a score was sent back as a guessed cut-off)."""

    def ref(name: str) -> Expression:
        return Expression(column=ColumnRef(table="dw.buys", column=name))

    def is_(op: str, value: float) -> ConditionTree:
        return ConditionTree(compared=NumbersCompared(expression=owed, op=op, value=value))

    def of(figure: Expression) -> list[tuple[set[str], str, tuple[str, ...]]]:
        measure = Measure(table="dw.buys", aggregation="avg", expression=figure, label="Owed")
        kept = spec_conditions(BOUGHT, QuerySpec(answerable=True, measures=[measure]))
        return [({c.name for _, c in k.columns}, k.op, k.numbers) for k in kept]

    owed = Expression(op="-", left=ref("amount"), right=ref("paid"))
    none, most = Expression(number=0), Expression(number=0.7)
    both = {"amount", "paid"}
    # What it reads is read still: a word kept by those columns is kept.
    assert of(_case(is_("<", 0), none, owed)) == [(both, "<", ())]
    assert of(_case(is_(">=", 0), owed, none)) == [(both, ">=", ())]
    assert of(_case(is_(">", 0.7), most, owed)) == [(both, ">", ())]
    low = Condition(table="dw.buys", column="amount", op="<", value="0")
    assert of(_case(low, none, ref("amount"))) == [({"amount"}, "<", ())]
    # A number that is another on one side of it is cut off there.
    assert of(_case(is_("<", 0), Expression(number=1), owed)) == [(both, "<", ("0",))]
    assert of(_case(is_("<", 0), none, ref("amount"))) == [(both, "<", ("0",))]
    assert of(_case(is_("<", 0), none)) == [(both, "<", ("0",))]
    assert of(_case(is_("<", 0), owed, most)) == [(both, "<", ("0",))]
    assert of(_case(low, none, ref("paid"))) == [({"amount"}, "<", ("0",))]
    two = [CaseBranch(when=is_("<", 0), then=none), CaseBranch(when=is_(">", 0.7), then=most)]
    assert of(Expression(case=Case(branches=two, otherwise=owed))) == [
        (both, "<", ("0",)),
        (both, ">", ("0.7",)),
    ]
    # Compared with another number of the row, or by rows of either kind, it has no limit.
    beside = ConditionTree(compared=NumbersCompared(expression=owed, op="<", other=ref("paid")))
    assert of(_case(beside, none, owed)) == [(both, "<", ())]
    either = ConditionTree(any_of=[is_("<", 0), low])
    assert of(_case(either, none, owed)) == [({"amount"}, "<", ("0",)), (both, "<", ("0",))]


def test_a_group_s_figure_a_metric_names_is_read_by_the_metric_s_column():
    metric = MetricKnowledge(
        id="dw.buys.total", name="total", label="Total bought", table="dw.buys",
        aggregation="sum", target_column="amount", time_column="bought_on",
    )  # fmt: skip
    known = BOUGHT.model_copy(update={"metrics": [metric]})
    big = MeasureCompare(measure=0, op=">=", value=500)
    spec = QuerySpec(
        answerable=True, measures=[Measure(metric=metric.id, label="Total")], compare=[big]
    )
    [read] = spec_conditions(known, spec)
    assert [c.name for _, c in read.columns] == ["amount"] and not read.direct


def _ruled(*says: str | dict[str, str], known: KnowledgeSnapshot = KNOWN) -> KnowledgeSnapshot:
    view = known.model_copy()
    view._document_rules = [
        {"document": "d", "kind": "rule", **(one if isinstance(one, dict) else {"says": one})}
        for one in says
    ]
    return view


def _decides(says: str) -> dict[str, str]:
    """A statement its document was read to decide a figure by."""
    return {"says": says, "bears_on": "Tonnes carried"}


def _sent(view: KnowledgeSnapshot, column_: str, value: str) -> bool:
    """Whether a condition on the value is sent back as one nobody asked for."""
    sql = f"SELECT SUM(volume) FROM dw.flows WHERE {column_} = '{value}'"
    return bool(untold_in(given(view, "How much did we carry?"), sql_conditions(view, sql)))


def _held(name: str, *values: str, label: str = "", **more) -> KnowledgeSnapshot:
    """The flows with one more column of codes."""
    code = column(name, "string", "code", values=list(values), label=label, **more)
    columns = [*FLOWS.columns, code]
    return snapshot([FLOWS.model_copy(update={"columns": columns, "label": "Flows"})])


def test_a_code_a_document_s_statement_lists_is_given():
    """The codes a document says were sent back, written as it says them (2026-12-24: 10 of
    36 answers over six businesses)."""
    known = _held("st", "P", "F", "Q")
    listed = _ruled("점검 상태는 P(통과), F(불합격)이다.", known=known)
    assert _sent(known, "st", "P")
    assert not _sent(listed, "st", "P") and not _sent(listed, "st", "F")
    # One no statement writes is still no one's condition.
    assert _sent(listed, "st", "Q")
    # The words of a list are its codes too, where the statement defines something or bears on
    # a figure: what a booking comes to. Two words of any other sentence are none.
    known = _held("outcome", "shipped", "no_show", "cancelled", "open", "closed")
    said = "What a booking comes to is shipped, cancelled or neither."
    for given_as in ({"says": said, "kind": "definition"}, _decides(said)):
        assert not _sent(_ruled(given_as, known=known), "outcome", "cancelled")
    assert _sent(_ruled(said, known=known), "outcome", "cancelled")
    hours = "Ports are open on weekdays and closed on holidays."
    assert _sent(_ruled(hours, known=known), "outcome", "open")
    named = "The outcome of a day is open or closed."
    assert not _sent(_ruled(named, known=known), "outcome", "open")


def test_a_common_word_or_letter_in_a_page_of_rules_says_no_value_of_a_column():
    """A condition no one asked for passed on a sentence of another thing (an independent
    review, 2026-12-24)."""
    for said, column_, value in (
        ("An inspection is passed to the next shift within 3 days.", "check_status", "Passed"),
        ("Costs are high in winter, so the budget is set in October.", "level", "High"),
        ("Grade A customers are settled first.", "level", "A"),
        ("검사는 P(통과), F(불합격)로 적는다.", "level", "P"),
    ):
        assert _sent(_ruled(said), column_, value), said


def test_a_value_is_given_by_a_statement_that_names_its_column_or_its_table():
    assert not _sent(
        _ruled("The check status is never partial for a flow."), "check_status", "Partial"
    )
    for said in (
        "Rows of status Partial are left out.",  # what the column's name ends in
        "A partial flow is not counted.",  # its table
    ):
        assert not _sent(_ruled(_decides(said)), "check_status", "Partial"), said
        # Of a sentence read to decide nothing, the words are any page's.
        assert _sent(_ruled(said), "check_status", "Partial"), said
    # What the statement is given as being of says it too.
    of = {"about": "Check status", "says": "Left out where it is partial."}
    assert not _sent(_ruled(of), "check_status", "Partial")
    # A letter or two by the column's own name alone: its table is on every page.
    known = _held("st", "A", "B", label="Handling state (code)", synonyms=["grade"])
    assert _sent(_ruled("A flow with an A road is short.", known=known), "st", "A")
    for said in ("Those of handling state A come first.", "Grade A flows are settled first."):
        assert not _sent(_ruled(said, known=known), "st", "A"), said


def test_a_value_written_as_no_word_is_or_set_apart_is_given_wherever_it_stands():
    known = _held("st", "PAID", "TX_9", "Open", "Shut")
    assert not _sent(_ruled("PAID ones alone.", "TX_9 is a test.", known=known), "st", "PAID")
    assert not _sent(_ruled("PAID ones alone.", "TX_9 is a test.", known=known), "st", "TX_9")
    assert _sent(_ruled("Everyone is paid in full.", known=known), "st", "PAID")
    assert _sent(_ruled("They open at nine.", known=known), "st", "Open")
    assert not _sent(_ruled('Only what is marked "Open" counts.', known=known), "st", "Open")


def test_a_short_code_is_written_by_a_statement_only_as_a_code_is():
    """A page of rules has the letter "a" and the number 3 somewhere: they say no code."""
    known = _held("st", "A", "No", "3", "IS", "Z")
    words = _ruled(
        "A missing day counts as a day. No branch is left out.",
        "Within 3 working days.",
        known=known,
    )
    for value in ("A", "No", "3", "IS"):
        assert _sent(words, "st", value), value
    for said in ("A (settled) and Z (open)", "A = settled", "a slip marked A (settled)"):
        assert not _sent(_ruled(said, known=known), "st", "A"), said
    for said in ("3 (cancelled)", "3: cancelled", "3 = cancelled", "the code '3'", "「3」は取消"):
        assert not _sent(_ruled(said, known=known), "st", "3"), said
    for said in ("at 3:15", "3 (15 a day)", "in 3 days", "13 (cancelled)", "rule 3."):
        assert _sent(_ruled(said, known=known), "st", "3"), said
    # A list of other codes is another column's, unless this one's values are not known.
    of_another = "The slip is A (in), M (moved) or T (out)."
    assert _sent(_ruled(of_another, known=known), "st", "A")
    assert not _sent(_ruled(of_another, known=_held("st")), "st", "A")


def test_a_flag_is_given_by_the_statement_that_names_it():
    """No text writes the N of a flag: "test specimens are left out" is qc_yn = 'N'."""
    said = "Voided flows are not counted."
    void = _held("void_yn", "Y", "N", synonyms=["voided"])
    assert not _sent(_ruled(_decides(said), known=void), "void_yn", "N")
    rush = _held("rush_yn", "Y", "N", synonyms=["rushed"])
    assert _sent(_ruled(_decides(said), known=rush), "rush_yn", "N")
    # Not by one that decides nothing: "the fire test is on Monday" is of no test_yn.
    for value in ("Y", "N"):
        assert _sent(_ruled("The voided slip is blue.", known=void), "void_yn", value)
    # Of a column with values of its own in words, naming it says none of them.
    assert _sent(_ruled(_decides("The level is measured daily.")), "level", "High")


def test_a_flag_is_given_by_what_it_marks_its_rows_as():
    """ "Flows declared void do not count" was sent back of void_yn, the "Void flag": the
    words its own name and what it is called share say what it marks, and the rest that it is a
    flag (2026-12-27: all 5 values sent back so over two runs of one business)."""
    void = _held("void_yn", "Y", "N", label="Void flag", synonyms=["voided"])
    said = "Flows under 3 tons do not count, and neither do flows declared void."
    for value in ("N", "Y"):
        assert not _sent(_ruled(_decides(said), known=void), "void_yn", value)
        assert not _sent(_ruled({"says": said, "kind": "definition"}, known=void), "void_yn", value)
    # What the statement is given as being of says it too, and in capitals.
    of = {"says": "They do not count.", "about": "Void flows", "bears_on": "Tonnes carried"}
    assert not _sent(_ruled(of, known=void), "void_yn", "N")
    # Not by one that decides nothing, nor by one nothing ties to the question: no table of its
    # is known to be of it, and the question does not come to it.
    assert _sent(_ruled(said, known=void), "void_yn", "N")
    elsewhere = _ruled(_decides(said), known=void)
    [rule] = elsewhere._document_rules = [
        GivenRule({"document": "d", "kind": "rule", **_decides(said)})
    ]
    rule.of_tables = False
    assert _sent(elsewhere, "void_yn", "N")
    # What the rule bears on is asked, and is held in words alone (no calculation of it says
    # which table it is of): the rule is the question's still. Sent back of the right reading,
    # the writer dropped two conditions and the things with no row (2026-12-27).
    rule.asked = True
    assert not _sent(elsewhere, "void_yn", "N")
    # What only one of the two says marks nothing: that it is a flag, or its name's own word.
    for word in ("A flag is raised at noon.", "The YN form is blue.", "An avoidable delay."):
        assert _sent(_ruled(_decides(word), known=void), "void_yn", "N"), word
    draft = _held("tmp_yn", "Y", "N", label="Draft flag")
    for word in ("A tmp flow is no flow.", "A draft is no flow."):
        assert _sent(_ruled(_decides(word), known=draft), "tmp_yn", "N"), word
    # Two words of it are said together, as it is called.
    show = _held("no_show_yn", "Y", "N", label="No show indicator")
    assert not _sent(
        _ruled(_decides("A no show is charged in full."), known=show), "no_show_yn", "Y"
    )
    for apart in ("No late show is charged.", "A show that no one sees is free."):
        assert _sent(_ruled(_decides(apart), known=show), "no_show_yn", "Y"), apart
    # A letter or two is on every page, and a column of values in words is no flag.
    short = _held("ab_yn", "Y", "N", label="AB flag")
    assert _sent(_ruled(_decides("An AB road is short."), known=short), "ab_yn", "N")
    state = _held("void_state", "open", "shut", "lost", label="Void status")
    assert _sent(_ruled(_decides("A void flow does not count."), known=state), "void_state", "lost")


def test_what_a_value_is_called_gives_it_and_a_number_what_it_cuts_off():
    known = _held("st", "V", "K", value_labels={"V": ValueLabel(display="void")})
    void = _decides("A void line is not counted.")
    assert _sent(known, "st", "V") and not _sent(_ruled(void, known=known), "st", "V")
    # One that decides nothing, and one that nothing ties to the question, say it by the
    # column's name alone.
    assert _sent(_ruled("The void between two docks is wide.", known=known), "st", "V")
    assert not _sent(_ruled("An st is void once it is torn.", known=known), "st", "V")
    elsewhere = _ruled(void, known=known)
    [rule] = elsewhere._document_rules = [GivenRule({"document": "d", "kind": "rule", **void})]
    rule.of_tables = False
    assert _sent(elsewhere, "st", "V")
    rule.asked = True
    assert not _sent(elsewhere, "st", "V")

    volume = next(c for c in FLOWS.columns if c.name == "volume")
    seven = {"says": "Late is more than 7 days past due.", "kind": "definition"}
    late = given(_ruled(seven), "the late flows")
    assert late.says_number("7", "late") and not late.says_number("8", "late")
    # Of another thing, a number cuts nothing off.
    due = given(_ruled(_decides("Invoices are due within 100 days.")), "the large flows")
    assert not due.says_number("100", "large flows", [volume])
    # Nor in a sentence that says the word, or names the column, and decides nothing.
    for said in (
        "Large flows are inspected every 100 days.",
        "The volume of a cooler is measured every 100 days.",
    ):
        chance = given(_ruled(said), "the large flows")
        assert not chance.says_number("100", "large flows", [volume]), said
    for rule in (
        _decides("A large flow is one over 100."),
        {"kind": "definition", "says": "A large flow is one over 100."},
        _decides("Flows count from a volume of 100."),
        {"about": "large flow", "says": "More than 100 a day."},
    ):
        assert given(_ruled(rule), "q").says_number("100", "large flows", [volume]), rule
    # A statement's words are not the question's: a word quoted from it narrows nothing asked.
    assert late.quotes("late flows") and not late.quotes("past due")


def test_what_is_sent_back_says_a_rule_s_state_may_be_the_code_only_where_rules_were_given():
    assert "document_rules" in repair(["flows.check_status = 'V'"], ruled=True)
    assert "document_rules" not in repair(["flows.check_status = 'V'"])
