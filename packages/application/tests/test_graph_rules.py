"""What the documents state about a question's tables, read off the graph before it is
written: shown to the writer as `document_rules` with its rule, for a person reading the
whole data; nothing otherwise, and nothing when the read fails."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from adapters.execution.evidence import graph_rules
from application.questions.question_runner import QuestionRunner
from core.documents.model import Document
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query import direct, intent, sparql
from core.query.firewall import EVERYTHING

SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id="pu.vendor",
            source_id="pu",
            database="pu",
            name="vendor",
            columns=[ColumnKnowledge(name="credit_rating", type="int", role="dimension")],
        )
    ],
    joins=[],
    code_domains=[],
    metrics=[],
    concepts=[],
)
RULE = {"document": "규정.pdf", "kind": "rule", "about": "신용등급", "says": "4등급은 재무 검토"}


@pytest.mark.parametrize("written_from", [intent.catalog, direct.catalog, sparql.vocabulary])
def test_every_writer_is_shown_the_rules_and_told_how_to_read_them_only_when_there_are_some(
    written_from,
):
    """Every path alike: a question the first path passed on was written in SQL by a writer
    told nothing of what the first had read (2026-12-23: connections a policy leaves out
    were counted, "the source does not say what an empty left_at means")."""
    path = {intent.catalog: intent, direct.catalog: direct, sparql.vocabulary: sparql}[written_from]
    plain = SNAPSHOT.model_copy()
    assert "document_rules" not in written_from(plain)
    assert "document_rules" not in path.system_for(plain)
    assert path.system_for(plain) == path.system()
    ruled = SNAPSHOT.model_copy()
    ruled._document_rules = [RULE]
    assert written_from(ruled)["document_rules"] == [RULE]
    assert "document_rules" in path.system_for(ruled)
    assert "document_rules" in path.system_all()


def test_the_rules_are_read_for_the_tables_and_kept_to_rules_and_definitions():
    asked = []

    def call(_function, event, **_):
        asked.append(event)
        row = {
            "doc": {"value": "urn:knoria:p:document/d"},
            "name": {"value": "규정.pdf"},
            "text": {"value": "4등급은 재무 검토"},
            "quote": {"value": "4등급"},
            "segment": {"value": "0"},
            "of": {"value": "urn:knoria:p:document/d/entity/e1"},
            "label": {"value": "신용등급"},
        }
        return {
            "bindings": [
                row | {"kind": {"value": "rule"}},
                row | {"kind": {"value": "fact"}, "text": {"value": "그 밖의 사실"}},
            ]
        }

    document = Document(
        id="d",
        project_id="p",
        name="규정.pdf",
        media_type="application/pdf",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        analysis_version=1,
    )
    documents = SimpleNamespace(list=lambda _p: [document])
    said = graph_rules("reader", documents, call=call)("p", SNAPSHOT, ["pu.vendor", "gone"])
    assert said == [RULE]
    [event] = asked
    assert len(event["items"]) == 1 and "table/" in event["items"][0]
    # The terms referring to the tables are asked too: most documents link their names
    # to a term of the knowledge.
    worded = SNAPSHOT.model_copy(
        update={
            "terms": [
                TermKnowledge(
                    term="협력사 등급",
                    meaning="vendor credit rating",
                    refers=[TermRef(table="pu.vendor", column="credit_rating")],
                    source="",
                    added_by="u",
                    added_at=datetime.now(UTC),
                )
            ]
        }
    )
    graph_rules("reader", documents, call=call)("p", worded, ["pu.vendor"])
    assert [i.split(":")[-1].split("/")[0] for i in asked[-1]["items"]] == ["table", "term"]
    # A read that fails says nothing; the question is written as before.
    failing = graph_rules("reader", documents, call=lambda *_a, **_k: 1 / 0)
    assert failing("p", SNAPSHOT, ["pu.vendor"]) == []


def test_a_person_kept_to_part_of_the_data_is_not_shown_them():
    runner = SimpleNamespace(graph_rules=lambda *_: [RULE])
    tables = SimpleNamespace(ranked=("pu.vendor",), tables=frozenset({"pu.vendor"}))
    view = SNAPSHOT.model_copy()
    whole = QuestionRunner._with_rules(runner, "p", EVERYTHING, view, tables, ["q"])
    assert whole._document_rules == [RULE]
    part = QuestionRunner._with_rules(runner, "p", object(), SNAPSHOT.model_copy(), tables, ["q"])
    assert part._document_rules == []


def test_a_definition_that_counts_on_a_rule_is_computed_only_for_who_is_given_it():
    """Rows written twice are counted once by code (query/repeated_rows), and what was read of a
    definition without that is another number where it is not."""
    counts_on = {"id": "doc:aaaaaaaa", "leans_on": ["once_a"]}
    computed = TermKnowledge(
        term="등급 협력사",
        meaning="-",
        source="",
        added_by="u",
        added_at=datetime.now(UTC),
        held=counts_on,
    )
    known = SNAPSHOT.model_copy(update={"terms": [computed]})
    tables = SimpleNamespace(ranked=("pu.vendor",), tables=frozenset({"pu.vendor"}))

    def seen(rules, scope=EVERYTHING):
        runner = SimpleNamespace(graph_rules=rules)
        view = QuestionRunner._with_rules(runner, "p", scope, known.model_copy(), tables, ["q"])
        [term] = view.terms
        return view._document_rules, term.held

    # Kept to part of the data, no reader of them, a read that fails, or none of that rule.
    assert seen(lambda *_: [RULE], object()) == ([], None)
    assert seen(None) == ([], None)
    assert seen(lambda *_: 1 / 0) == ([], None)
    assert seen(lambda *_: [RULE]) == ([RULE], None)
    assert known.terms[0].held == counts_on


def test_every_attempt_is_written_with_the_rules_of_its_own_tables():
    """The widened retry as the first (2026-11-30 review: the retry was written without the
    documents' rules the first attempt had, and computed what they ruled out), and with what
    is asked: the question, then the one it follows."""
    asked = []

    def rules(_project, _view, order, texts):
        asked.append((order, texts))
        return [RULE]

    runner = SimpleNamespace(graph_rules=rules)
    runner._with_rules = lambda *a: QuestionRunner._with_rules(runner, *a)
    first = SimpleNamespace(ranked=(), tables=frozenset({"pu.vendor"}), repair=())
    texts = ["지역별로는?", "재무 검토가 필요한 협력사 수"]
    view = QuestionRunner._linked_view(runner, "p", EVERYTHING, SNAPSHOT, first, texts)
    assert view._document_rules == [RULE] and asked == [(["pu.vendor"], texts)]


def test_a_projects_documents_are_listed_once_for_its_rules_and_evidence_within_the_window():
    from application.documents.collection_store import RecentDocuments

    listed = []
    now = [0.0]
    inner = SimpleNamespace(
        list=lambda project, **kw: listed.append((project, kw)) or ["d"], get=lambda *_: "x"
    )
    recent = RecentDocuments(inner, seconds=30, clock=lambda: now[0])
    assert recent.list("p") == ["d"] and recent.list("p") == ["d"]
    assert listed == [("p", {})]
    now[0] = 31.0  # past the window: read again
    recent.list("p")
    recent.list("p", standalone=True)  # another listing is never kept
    assert listed == [("p", {}), ("p", {}), ("p", {"standalone": True})]
    assert recent.get("p", "d") == "x"
