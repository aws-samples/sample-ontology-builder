"""Where a decision card waits (application.knowledge.review_sections): a document's
definition against a figure is asked in the flow of a question until one asks it; one
against an approved source's term only changes no answer and waits quietly; every card a
question was asked back on is for now. The review says how many wait where, by origin, and
each document's summary what its analysis made. Synthetic documents and tables."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[3] / "core" / "tests"))
from test_document_definition_decisions import POLICY_DOC, POLICY_READ, seeded
from test_query_semantics import snapshot

from application.documents.document_store import analysis_key
from application.knowledge.review_sections import (
    category,
    origin,
    placed,
    section,
    section_counts,
    term_from,
    terms_shown,
)
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import TermKnowledge


def _card(**definitions):
    return {"id": "case-1", "kind": "registry", "members": [], "definitions": definitions}


@pytest.mark.parametrize(
    "item, kind, where",
    [
        (_card(word="w", data=[{"metric": "m"}], terms=[]), "document_vs_metric", "in_flow"),
        (
            _card(word="w", data=[], terms=[{"term": "w", "from": "source"}]),
            "document_vs_term",
            "quiet",
        ),
        # A person's own word read otherwise by a document: theirs to know.
        (
            _card(
                word="w",
                data=[],
                terms=[{"term": "w", "from": "source"}, {"term": "w2", "from": "person"}],
            ),
            "document_vs_term",
            "now",
        ),
        (
            _card(word="w", data=[], terms=[{"term": "w", "from": "links"}]),
            "document_vs_term",
            "now",
        ),
        ({"id": "metric:sales.amount", "members": ["sales"]}, "calculation", "now"),
        ({"id": "definition_pair:a|b", "members": ["a", "b"]}, "same_name", "now"),
        ({"id": "change:c1", "kind": "pending", "members": []}, "prepared_change", "now"),
    ],
)
def test_a_card_waits_where_its_choice_changes_answers(item, kind, where):
    assert category(item) == kind
    assert section(item) == where
    # Asked back by a recent question: for now, whatever it is.
    assert section({**item, "blocked": True}) == "now"


def test_where_cards_came_from_and_how_many_wait_where():
    items = placed(
        [
            _card(word="w", data=[{"metric": "m"}]),
            {**_card(word="v", data=[{"metric": "m"}]), "state": "deferred"},
            {"id": "change:c1", "kind": "pending", "members": []},
            {"id": "metric:t.x", "members": ["t"]},
        ]
    )
    assert [origin(i) for i in items] == ["document", "document", "person", "analysis"]
    assert section_counts(items) == {
        "document": {"now": 0, "in_flow": 1, "quiet": 0},
        "person": {"now": 1, "in_flow": 0, "quiet": 0},
        "analysis": {"now": 1, "in_flow": 0, "quiet": 0},
    }


def test_the_terms_a_card_conflicts_with_say_whose_words_they_are():
    at = datetime(2026, 12, 3, tzinfo=UTC)
    shot = snapshot([]).model_copy(
        update={
            "terms": [
                TermKnowledge(
                    term="END DATE",
                    meaning="계약 종료일",
                    source="source-context:s1:r1",
                    added_by="alice",
                    added_at=at,
                ),
                TermKnowledge(
                    term="end date",
                    meaning="마감일",
                    source="conversation:c1",
                    added_by="bob",
                    added_at=at,
                ),
            ]
        }
    )
    held = DocumentDefinition(
        word="End Date", meaning="The last day of service", document_id="d1",
        terms=["END DATE", "end date"],
    )  # fmt: skip
    assert terms_shown(shot, [held]) == [
        {"term": "END DATE", "meaning": "계약 종료일", "from": "source"},
        {"term": "end date", "meaning": "마감일", "from": "person"},
    ]
    assert [term_from(s) for s in ("document-links", "document:d1", "edit")] == [
        "links",
        "document",
        "person",
    ]


def test_the_review_places_a_document_s_conflict_with_a_figure_in_the_question_s_flow(
    app, client, as_user
):
    project = seeded(app, client, as_user)
    root = f"/projects/{project}/knowledge/decisions"
    listed = client.get(root + "?limit=20", headers=as_user("alice")).json()
    [card] = [item for item in listed["items"] if "definitions" in item]

    assert (card["category"], card["origin"], card["section"]) == (
        "document_vs_metric",
        "document",
        "in_flow",
    )
    assert card["definitions"]["terms"] == []
    assert listed["counts"]["in_flow"] == 1 and listed["counts"]["now"] == listed["total"] - 1
    assert listed["sections_by_origin"]["document"] == {"now": 0, "in_flow": 1, "quiet": 0}
    flow = client.get(root + "?limit=20&review_state=in_flow", headers=as_user("alice")).json()
    assert [i["id"] for i in flow["items"]] == [card["id"]]
    now = client.get(root + "?limit=20&review_state=now", headers=as_user("alice")).json()
    assert card["id"] not in [i["id"] for i in now["items"]]


def test_a_document_s_summary_says_what_its_analysis_made(app, client, as_user):
    project = seeded(app, client, as_user)
    app.state.document_files.put_json(
        analysis_key(project, POLICY_DOC.id, 1),
        POLICY_READ.model_copy(update={"project_id": project}).model_dump_json(),
    )
    root = f"/projects/{project}/knowledge/decisions"

    said = client.get(root + f"/digest?document={POLICY_DOC.id}", headers=as_user("alice"))

    assert said.status_code == 200, said.text
    digest = said.json()
    # Active vendor (said twice: one) and Purchase amount; no rule of no word.
    assert (digest["definitions"], digest["rules"]) == (2, 0)
    assert (digest["now"], digest["in_flow"], digest["quiet"]) == (0, 1, 0)
    assert (
        client.get(root + "/digest?document=nowhere", headers=as_user("alice")).status_code == 404
    )
    assert (
        client.get(root + f"/digest?document={POLICY_DOC.id}", headers=as_user("bob")).status_code
        == 403
    )
