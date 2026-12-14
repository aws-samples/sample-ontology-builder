"""A value the SPARQL, the SQL or a QuerySpec keeps rows by that nothing it was given says
(query/untold_values.py): sent back once, taken as written the second time; one the
question, a person's answer (a term of the conversation), a metric's definition or the
value's label (its own, its code dictionary's) says is kept."""

from datetime import UTC, date, datetime

from test_query_semantics import column, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.model import CodeDomain, MetricKnowledge, TermKnowledge, ValueLabel
from core.knowledge.rdf import column_property, table_class
from core.query.previous_answer import PreviousAnswer, following
from core.query.sparql import to_sparql
from core.query.spec import Condition, QuerySpec
from core.query.untold_values import given, spec_conditions, sql_conditions, untold, untold_in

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
