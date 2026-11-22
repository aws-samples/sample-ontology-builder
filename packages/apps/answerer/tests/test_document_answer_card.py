"""A chat answer drawn from documents keeps the passages it cites, for its result card."""

from datetime import UTC, datetime

from application.projects.access import Role
from application.questions.agent_evidence import cited, kept_from
from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentTurn, TurnInput, passages_shown, view
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING, DataScope
from packages.apps.answerer.tests.test_agent import Model, create, run, tool
from packages.apps.answerer.tests.test_source_answer_continuity import document, project


def answered_from(doc_id, *, search=True, compose=True):
    replies = []
    if search:
        replies.append(tool("search_documents", {"query": "Published price"}, "call-search"))
    replies.append(
        tool("get_document_evidence", {"document_id": doc_id, "segment_index": 0}, "call-read")
    )
    replies.append(
        tool(
            "compose_answer",
            {"sections": [{"text": "The published price is 10 USD.", "references": [doc_id]}]},
            "call-compose",
        )
        if compose
        else ModelReply([{"text": "The published price is 10 USD."}])
    )
    return Model(*replies)


def turn_events(events):
    return [e["turn"] for e in events if e["type"] == "agent_turn"]


def test_a_document_answer_keeps_the_passages_it_cites(app, client, as_user):
    p = project(app, client, as_user)
    doc = document(app, p)
    document(app, p, "unrelated")
    receipt = create(client, as_user, p, question="가격은 얼마인가?")
    events = run(app, answered_from(doc.id), p, receipt["turn"]["id"])
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert turn.status == "completed", turn.error
    # The search hit of the place it then read is the evidence read; the other document,
    # found by the search but not cited, is not kept.
    [passage] = turn.document_evidence
    assert passage.document_id == doc.id and passage.via == "get_document_evidence"
    assert passage.document_name == "price.md" and passage.segment == 0
    assert passage.text == "Published price is 10 USD."
    assert passage.last_modified == doc.uploaded_at.isoformat().replace("+00:00", "Z")
    assert passage.uri.startswith(f"knoria://projects/{p}/documents/{doc.id}/")
    # Served by the turn API and the stream's last agent_turn, as the reader may see it.
    served = client.get(f"/projects/{p}/chat/turns/{turn.id}", headers=as_user("alice")).json()
    assert [e["document_id"] for e in served["turn"]["document_evidence"]] == [doc.id]
    listed = client.get(
        f"/projects/{p}/chat/conversations/{turn.conversation_id}/turns",
        headers=as_user("alice"),
    ).json()
    assert listed["turns"][0]["document_evidence"][0]["text"] == passage.text
    assert turn_events(events)[-1]["document_evidence"][0]["document_id"] == doc.id
    # Not while it runs: only an ended answer has passages it cites.
    assert all(not t["document_evidence"] for t in turn_events(events)[:-1])


def test_an_answer_in_words_alone_shows_the_evidence_it_read(app, client, as_user):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="가격은 얼마인가?")
    run(app, answered_from(doc.id, search=False, compose=False), p, receipt["turn"]["id"])
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert turn.status == "completed", turn.error
    assert [p.via for p in turn.document_evidence] == ["get_document_evidence"]


def test_a_withheld_turn_carries_no_passage(app, client, as_user):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="가격은 얼마인가?")
    run(app, answered_from(doc.id), p, receipt["turn"]["id"])
    url = f"/projects/{p}/chat/turns/{receipt['turn']['id']}"
    assert client.get(url, headers=as_user("alice")).json()["turn"]["document_evidence"]
    app.state.projects.set_scope(p, "alice", DataScope(tables=frozenset()))
    served = client.get(url, headers=as_user("alice")).json()
    assert served["turn"]["withheld"] and served["turn"]["document_evidence"] == []
    assert "Published price" not in client.get(url, headers=as_user("alice")).text


def test_a_scoped_reader_sees_passages_only_while_their_document_grant_holds(app, client, as_user):
    p = project(app, client, as_user)
    doc = document(app, p)
    reader = "scoped-document-reader"
    app.state.projects.add_member(p, reader, Role.VIEWER)
    app.state.projects.set_scope(p, reader, DataScope(tables=frozenset()))
    app.state.document_access.set_grant(p, "alice", f"document:{doc.id}", [reader], "Guide", None)
    turn = app.state.agent_service.create(
        p, reader, TurnInput(request_id="document-card-0001", question="가격은 얼마인가?")
    )
    run(app, answered_from(doc.id, search=False), p, turn.id, user=reader)
    url = f"/projects/{p}/chat/turns/{turn.id}"
    shown = client.get(url, headers=as_user(reader)).json()["turn"]
    assert [e["document_id"] for e in shown["document_evidence"]] == [doc.id]
    app.state.document_access.set_grant(p, "alice", f"document:{doc.id}", [], "Revoked", 1)
    revoked = client.get(url, headers=as_user(reader)).json()["turn"]
    assert revoked["withheld"] and revoked["document_evidence"] == []


def turn_with(**fields):
    now = datetime.now(UTC)
    return AgentTurn(
        id="t",
        project_id="p",
        user="u",
        request_id="r" * 16,
        conversation_id="c",
        question="q",
        model_id="m",
        created_at=now,
        deadline=now,
        scope=AnsweredScope.of(EVERYTHING),
        **fields,
    )


def evidence(id, name, index=0, text="words"):
    return {
        "document": {
            "id": id,
            "name": name,
            "uploaded_at": "2026-10-01T00:00:00Z",
            "source": {
                "collection_id": "site",
                "path": "guide/a.md",
                "metadata": {"sourceUrl": "https://example.com/a", "lastmod": "2026-09-30"},
            },
        },
        "location": {"index": index, "title": "Setup", "page": None},
        "uri": f"knoria://{id}/{index}",
        "text": text,
    }


def test_cited_passages_follow_the_sections_and_names_and_only_readable_documents_show():
    turn = turn_with()
    kept_from(turn, "get_document_evidence", evidence("a", "alpha.md"))
    kept_from(turn, "get_document_evidence", evidence("b", "beta.md"))
    kept_from(
        turn,
        "search_documents",
        {"matches": [{"document_id": "c", "document_name": "gamma.md", "quote": "hit"}]},
    )
    [first] = [p for p in turn.document_evidence if p.document_id == "a"]
    assert first.source_url == "https://example.com/a"
    assert first.last_modified == "2026-09-30" and first.section == "Setup"
    assert first.collection_id == "site" and first.path == "guide/a.md"
    # Sections cite b; the words name gamma.md: both, the evidence read first.
    turn.answer_sections = [{"references": [{"kind": "source", "document_id": "b"}]}]
    turn.text = "As gamma.md says"
    assert [p.document_id for p in cited(turn)] == ["b", "c"]
    # Nothing cited: the evidence read.
    turn.answer_sections, turn.text = [], "An answer"
    assert [p.document_id for p in cited(turn)] == ["a", "b"]
    # Shown: an ended answer's, of the documents readable now.
    turn.document_evidence = cited(turn)
    assert passages_shown(turn, {"a"}) == []
    turn.status = "completed"
    assert [p.document_id for p in passages_shown(turn, {"a"})] == ["a"]
    assert view(turn).document_evidence == []
    assert view(turn, withheld="access.narrowed", readable_documents={"a"}).document_evidence == []


def test_kept_passages_are_bounded_and_a_web_link_is_only_http():
    from application.questions.agent_evidence import KEPT_DOCUMENTS, KEPT_PER_DOCUMENT, TEXT

    turn = turn_with()
    for index in range(KEPT_PER_DOCUMENT + 3):
        kept_from(turn, "get_document_evidence", evidence("a", "alpha.md", index, "x" * 5000))
    # A document's newest places.
    assert [p.segment for p in turn.document_evidence] == [3, 4, 5]
    assert {len(p.text) for p in turn.document_evidence} == {TEXT}
    for n in range(KEPT_DOCUMENTS + 2):
        kept_from(turn, "get_document_evidence", evidence(f"d{n}", f"d{n}.md"))
    # Of the documents read latest: the first ones read go first.
    assert len({p.document_id for p in turn.document_evidence}) == KEPT_DOCUMENTS
    assert "a" not in {p.document_id for p in turn.document_evidence}
    unsafe = evidence("b", "beta.md")
    unsafe["document"]["source"]["metadata"]["sourceUrl"] = "javascript:alert(1)"
    kept_from(turn, "get_document_evidence", unsafe)
    assert turn.document_evidence[-1].source_url == ""
    kept_from(turn, "get_document_evidence", {"tool_error": True, "message": "no"})
    kept_from(turn, "list_documents", {"documents": [{"id": "z"}]})
    assert turn.document_evidence[-1].document_id == "b"


def hits(id, name, segments):
    return {
        "matches": [
            {
                "document_id": id,
                "name": name,
                "analysis_version": 1,
                "evidence": {"segment": segment, "quote": f"{name} {segment}"},
            }
            for segment in segments
        ]
    }


def test_a_later_search_of_another_document_does_not_push_out_the_one_the_answer_cites():
    # The answer cites the invoices the first search found; the second search's many
    # hits are of an unrelated drawing. Kept by passage, those hits pushed the invoices'
    # out and the answer's card had nothing to show once it was read again.
    turn = turn_with()
    kept_from(turn, "search_documents", hits("invoice", "invoice.pdf", [0]))
    kept_from(turn, "search_documents", hits("receipt", "receipt.pdf", [0]))
    kept_from(turn, "search_documents", hits("drawing", "drawing.pdf", range(20)))
    turn.answer_sections = [
        {
            "text": "two invoices",
            "kinds": ["source"],
            "references": [
                {"id": "invoice", "kind": "source", "document_id": "invoice"},
                {"id": "receipt", "kind": "source", "document_id": "receipt"},
            ],
        }
    ]
    assert [(p.document_id, p.segment) for p in cited(turn)] == [("invoice", 0), ("receipt", 0)]
    # A document's evidence read stays over its newer search hits.
    kept_from(turn, "get_document_evidence", evidence("drawing", "drawing.pdf", 99))
    kept_from(turn, "search_documents", hits("drawing", "drawing.pdf", range(30, 40)))
    drawing = [p for p in turn.document_evidence if p.document_id == "drawing"]
    assert len(drawing) == 3 and drawing[0].via == "get_document_evidence"
