"""A value the SPARQL keeps rows by that nothing it was given says (query/untold_values.py):
sent back once, taken as written the second time; one the question, a person's answer
(a term of the conversation), a metric's definition or the value's label says is kept."""

from datetime import UTC, date, datetime

from test_query_semantics import column, snapshot, table

from core.knowledge.model import MetricKnowledge, TermKnowledge, ValueLabel
from core.knowledge.rdf import column_property, table_class
from core.query.previous_answer import PreviousAnswer, following
from core.query.sparql import to_sparql
from core.query.untold_values import untold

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
