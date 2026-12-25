"""An output asked as a list or an object in one cell is no SPARQL 1.1 value (a
GROUP_CONCAT is a string), and one asked as the values joined into one text is no
GROUP_CONCAT's (it joins them in no set order): the Ontop path passes such a question
on, before Ontop or the warehouse is asked, so the SQL the model writes answers it in its
form (core/query/asked_outputs.py). Synthetic; the model and Ontop are fakes."""

from datetime import date

from application.questions.paths import UNWRITTEN_FORM, sparql_path
from core.knowledge.model import KnowledgeSnapshot
from core.query.rules_unheld import RULE_UNHELD

KEYED = "SELECT ?d (SUM(?a) AS ?s) WHERE { ?r <urn:x:d> ?d . ?r <urn:x:a> ?a } GROUP BY ?d"
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at="2026-07-30T00:00:00Z",
    analysis_runs=[],
    tables=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


def _path(outputs, ran, translated, **said):
    class Model:
        def converse(self, **_):
            written = {"answerable": True, "outputs": outputs, "sparql": KEYED, **said}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    def translate(*args):
        translated.append(args[2])
        return {"sql": "SELECT 1"}

    return sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=translate,
        run_sql=lambda _: lambda table, sql: ran.append(sql),
    )


def test_a_list_or_an_object_asked_is_passed_on_before_ontop_is_asked():
    ran: list[str] = []
    translated: list[str] = []
    asked = [
        {"asked": "day", "column": "d"},
        {"asked": "amounts of each day", "column": "s", "form": "list"},
    ]
    got = _path(asked, ran, translated)("날마다 금액 목록", SNAPSHOT)
    assert (got.status, got.failure_code, translated, ran) == (
        "not_answerable",
        UNWRITTEN_FORM,
        [],
        [],
    )
    assert "amounts of each day" in got.message


def test_text_asked_joined_by_a_separator_is_passed_on_before_ontop_is_asked():
    ran: list[str] = []
    translated: list[str] = []
    joined = {"asked": "amounts of each day, comma-separated", "column": "s", "form": "joined"}
    asked = [{"asked": "day", "column": "d"}, joined | {"separator": ", "}]
    got = _path(asked, ran, translated)("날마다 금액을 쉼표로 연결해서", SNAPSHOT)
    assert (got.status, got.failure_code, translated, ran) == (
        "not_answerable",
        UNWRITTEN_FORM,
        [],
        [],
    )
    assert "amounts of each day, comma-separated (joined)" in got.message


def test_a_figure_left_out_that_no_one_was_asked_for_is_passed_on_to_be_asked():
    # Left out only after its formula or mapping was asked and not given (proposals.
    # left_unasked): left out on first sight, never an answer of the rest.
    ran: list[str] = []
    translated: list[str] = []
    asked = [
        {"asked": "day", "column": "d"},
        {"asked": "amount score", "column": "", "needs": "the formula for the amount score"},
    ]
    got = _path(asked, ran, translated)("days with their amount score", SNAPSHOT)
    assert (got.status, translated, ran) == ("not_answerable", [], [])
    [asking] = got.undefined
    assert (asking.term, asking.reads_as) == ("amount score", "computed")


def test_sparql_its_writer_says_leaves_a_document_s_rule_out_is_passed_on():
    """Another figure than the one asked: the SQL the model writes may hold the rule."""
    ran: list[str] = []
    translated: list[str] = []
    rule = "An amount of a cancelled order is not counted."
    known = SNAPSHOT.model_copy(deep=True)
    known._document_rules = [{"kind": "rule", "about": "Amount", "says": rule}]
    asked = [{"asked": "day", "column": "d"}, {"asked": "amount of each day", "column": "s"}]
    got = _path(asked, ran, translated, rules_unheld=[rule])("amount of each day", known)
    assert (got.status, got.failure_code, translated, ran) == (
        "not_answerable",
        RULE_UNHELD,
        [],
        [],
    )
    assert rule in got.message and got.source == KEYED
