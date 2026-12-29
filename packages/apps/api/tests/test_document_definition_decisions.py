"""A document defining a word otherwise than a metric: one card in the decision box with
both definitions and the citations, the pending definition a question and the agent's
knowledge tool read, for a whole-data member only. Synthetic documents and tables."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
from test_document_definitions import (
    ACTIVE,
    BANDS_DOC,
    BANDS_READ,
    COMPARER,
    CONTRACT,
    POLICY,
    POLICY_DOC,
    POLICY_READ,
    knowledge_snapshot,
)

from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.knowledge_store import publish_version
from application.projects.access import Role
from core.query.firewall import EVERYTHING, DataScope
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client


def seeded(app, client, as_user, *, proposals: bool = False) -> str:
    project = client.post("/projects", json={"name": "Vendors"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "bob", Role.VIEWER)
    app.state.projects.set_scope(project, "bob", DataScope(tables=frozenset({"shop.purchase"})))
    known = knowledge_snapshot().model_copy(update={"project_id": project})
    if proposals:
        # Two calculation alternatives not yet judged, beside the document's conflict.
        vendor = known.tables[0]
        vendor.columns[1].proposed_exclusion = "N"
        known.tables[1].columns[0].proposed_exclusion = "0"
    publish_version(
        app.state.artifacts, app.state.knowledge, known, origin="test", applied="automatic",
        replaces=None,
    )  # fmt: skip
    # As the deployed observe mode registers each document after it publishes.
    intake = ExpansionIntake(
        app.state.expansion_registry,
        "observe",
        app.state.identifiers,
        app.state.knowledge,
    )
    for document, analysis in ((POLICY_DOC, POLICY_READ), (BANDS_DOC, BANDS_READ)):
        document = document.model_copy(update={"project_id": project})
        app.state.documents.put(document)
        intake.document(
            document, analysis.model_copy(update={"project_id": project}), comparer=COMPARER
        )
    return project


def test_the_card_shows_both_definitions_cited_and_questions_read_them(app, client, as_user):
    project = seeded(app, client, as_user)
    root = f"/projects/{project}/knowledge/decisions"
    listed = client.get(root + "?limit=20", headers=as_user("alice")).json()
    [card] = [item for item in listed["items"] if "definitions" in item]
    assert listed["total"] == 1  # the agreeing and unmatched definitions ask nothing
    assert (
        card["kind"] == "registry" and card["title"] == "'Active vendor'을(를) 어떤 정의로 볼까요?"
    )
    shown = card["definitions"]
    # The contract's definition maps onto no column: pending, not on the card.
    assert {d["meaning"] for d in shown["documents"]} == {POLICY}
    assert all(d["citations"] for d in shown["documents"])
    assert shown["data"] == [
        {"metric": ACTIVE.id, "label": "Active vendors", "conditions": "active_flag = Y"}
    ]
    assert POLICY in card["reason"] and "active_flag = Y" in card["reason"]
    # The registry's review lists it as a decision; the other definitions are source only.
    cases = client.get(f"/projects/{project}/knowledge/review/cases", headers=as_user("alice"))
    assert [c["target"] for c in cases.json()["items"]] == ["active vendor"]

    pending = client.get(root + "/definitions", headers=as_user("alice")).json()
    assert {d["meaning"]: d["metrics"] for d in pending["items"]} == {
        POLICY: [ACTIVE.id],
        CONTRACT: [],
    }
    assert client.get(root + "/definitions", headers=as_user("bob")).status_code == 403
    # A question of a whole-data member reads them; one kept to part of the data does not.
    runner = app.state.question_runner
    read = runner.snapshot(project, "alice")._document_definitions
    assert len([d for d in read if not d.read_as_words]) == 2
    assert runner.snapshot(project, "bob")._document_definitions == []


def test_the_agent_knowledge_tool_sees_the_pending_definition(app, client, as_user):
    project = seeded(app, client, as_user)

    async def listed(user: str, query: str):
        async with project_client(app, Principal(user, user), project) as tools:
            return await tools.call("list_metrics", query=query)

    found = asyncio.run(listed("alice", "active"))
    # Confirmed conflicts only: the pending one asks nothing.
    assert {d["meaning"] for d in found["pending_definitions"]} == {POLICY}
    assert found["pending_definitions"][0]["metrics"] == [ACTIVE.id]
    assert "Do not choose one" in found["pending_definitions_rule"]
    # Another word: none; a member kept to part of the data: none, the metrics as before.
    assert "pending_definitions" not in asyncio.run(listed("alice", "subtotal"))
    assert "pending_definitions" not in asyncio.run(listed("bob", "active"))


COUNTED = {"answerable": True, "measures": [{"metric": ACTIVE.id, "label": "거래처"}]}
REFUSED = {"answerable": False, "reason": "발주 승인 기록이 없습니다."}


def asking(client, as_user, project, user, text, conversation=None):
    body = {"question": text, **({"conversation_id": conversation} if conversation else {})}
    return client.post(f"/projects/{project}/questions", json=body, headers=as_user(user)).json()


def picked(client, as_user, project, asked, *, remember):
    return client.post(
        f"/projects/{project}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": remember},
        headers=as_user("alice"),
    ).json()


def test_a_question_asks_which_definition_and_the_pick_holds_in_its_conversation(
    app, client, as_user, model
):
    project = seeded(app, client, as_user)
    model.spec = COUNTED
    asked = asking(client, as_user, project, "alice", "How many active vendors do we have?")
    assert asked["status"] == "needs_clarification", asked
    clarification = asked["answer"]["clarification"]
    assert clarification["kind"] == "choice" and clarification["term"] == "Active vendor"
    labels = [o["label"] for o in clarification["options"]]
    # An English question is asked back in English.
    assert labels[0] == "Document definition (Purchasing policy.pdf)"
    assert labels[1].startswith("Active vendors") and len(labels) == 2
    assert asked["answer"]["sql"] == ""
    # Picked for this question only (not kept): the conversation's choice, no knowledge.
    model.spec = REFUSED
    again = picked(client, as_user, project, asked, remember=False)
    assert again["applied_answer"]["term"] == "Active vendor" and not again["knowledge_added"]
    assert app.state.knowledge_changes.pending(project) == []
    # Asked again in the same conversation: read with the pick, not asked again.
    model.spec = COUNTED
    later = asking(
        client, as_user, project, "alice", "active vendors this month", asked["conversation_id"]
    )
    assert later["status"] != "needs_clarification"
    assert POLICY in str(model.calls[-1])
    # Another conversation of theirs, and the project's default: still undecided.
    elsewhere = asking(client, as_user, project, "alice", "active vendors this month")
    assert elsewhere["status"] == "needs_clarification"
    root = f"/projects/{project}/knowledge/decisions"
    assert client.get(root, headers=as_user("alice")).json()["total"] == 1


def test_a_pick_kept_for_everyone_waits_as_a_change_and_once_applied_settles_the_card(
    app, client, as_user, model
):
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import apply_changes

    project = seeded(app, client, as_user)
    app.state.projects.add_member(project, "carol", Role.VIEWER)
    model.spec = COUNTED
    asked = asking(client, as_user, project, "alice", "How many active vendors do we have?")
    model.spec = REFUSED
    kept = picked(client, as_user, project, asked, remember=True)
    added = kept["knowledge_added"]
    assert added["term"] == "Active vendor" and POLICY in added["meaning"]
    # Kept for everyone means proposed: a change waiting for review, not the project's yet.
    [change] = app.state.knowledge_changes.pending(project)
    assert change.id == added["change_id"]
    active = app.state.knowledge.active(project)
    assert load_snapshot(app.state.artifacts, active).terms == []
    model.spec = COUNTED
    assert asking(client, as_user, project, "carol", "active vendors")["status"] == (
        "needs_clarification"
    )
    root = f"/projects/{project}/knowledge/decisions"
    listed = client.get(root + "?limit=20", headers=as_user("alice")).json()
    assert {item["kind"] for item in listed["items"]} == {"registry", "pending"}
    # Applied (the knowledge-edit flow): the project's definition; the card is settled.
    applied = apply_changes(load_snapshot(app.state.artifacts, active), change.changes)
    publish_version(
        app.state.artifacts, app.state.knowledge, applied.model_copy(update={"version": 2}),
        origin="change", applied="approved", replaces=1,
    )  # fmt: skip
    app.state.knowledge_changes.put(change.model_copy(update={"status": "applied"}))
    assert client.get(root, headers=as_user("alice")).json()["total"] == 0
    assert client.get(root + "/definitions", headers=as_user("alice")).json()["items"] == []
    assert asking(client, as_user, project, "carol", "active vendors")["status"] != (
        "needs_clarification"
    )


def test_the_box_puts_a_card_a_question_was_asked_back_on_first_then_conflicts(
    app, client, as_user, model
):
    project = seeded(app, client, as_user, proposals=True)
    root = f"/projects/{project}/knowledge/decisions"

    def home():
        return client.get(root, headers=as_user("alice")).json()["items"]

    first = home()
    assert len(first) == 3 and "definitions" in first[0] and not first[0]["blocked"]
    assert [i["kind"] for i in first[1:]] == ["proposals", "proposals"]
    model.spec = {"answerable": True, "measures": [{"metric": ACTIVE.id, "label": "n"}]}
    asked = client.post(
        f"/projects/{project}/questions",
        json={"question": "How many active vendors?"},
        headers=as_user("alice"),
    ).json()
    assert asked["status"] == "needs_clarification"
    [blocked, *_] = home()
    assert blocked["blocked"] and blocked["definitions"]["word"] == "Active vendor"


def test_the_order_is_blocked_then_confirmed_conflicts_then_the_rest_by_rank():
    from knoria_api.knowledge_decisions import _order

    items = [
        {"id": "definition_pair:a", "priority": 1},
        {"id": "exclusion:b", "priority": 2},
        {"id": "case-c", "priority": 2, "definitions": {"word": "c"}},
        {"id": "case-d", "priority": 2, "definitions": {"word": "d"}, "blocked": True},
    ]
    assert [i["id"] for i in sorted(items, key=_order)] == [
        "case-d",
        "case-c",
        "definition_pair:a",
        "exclusion:b",
    ]


def test_a_document_shows_its_definitions_as_compared_with_the_data(app, client, as_user):
    project = seeded(app, client, as_user)
    root = f"/projects/{project}/knowledge/project-graph/documents/"

    def compared(document, user="alice"):
        read = client.get(root + document.id, headers=as_user(user))
        assert read.status_code == 200, read.text
        return [
            (d["word"], [(c["label"], c["verdict"]) for c in d["compared"]])
            for d in read.json()["metrics"]
        ]

    # As registered against the data: defined otherwise first, then the one that agrees.
    assert compared(POLICY_DOC) == [
        ("Active vendor", [("Active vendors", "different")]),
        ("Purchase amount", [("Purchase amount", "equivalent")]),
    ]
    assert compared(BANDS_DOC) == [("active Vendor", [("Active vendors", "pending")])]
    # A reader kept to the purchases is not told of the vendors' metric or its verdict.
    grant = {
        "target_kind": "document",
        "target_id": POLICY_DOC.id,
        "readers": ["bob"],
        "reason": "r",
    }
    access = f"/projects/{project}/knowledge/project-graph/document-access"
    assert client.put(access, json=grant, headers=as_user("alice")).status_code == 200
    assert compared(POLICY_DOC, "bob") == [("Purchase amount", [("Purchase amount", "equivalent")])]


def test_a_metric_shows_the_documents_defining_it_and_how_each_compared(app, client, as_user):
    from application.documents.document_store import save_analysis, save_segment
    from core.documents.model import Segment

    project = seeded(app, client, as_user)
    for document, analysis in ((POLICY_DOC, POLICY_READ), (BANDS_DOC, BANDS_READ)):
        # As a stored document is: its segments and content version, its analysis saved.
        document = document.model_copy(
            update={
                "project_id": project,
                "segments": len(analysis.statements),
                "content_version": 1,
            }
        )
        app.state.documents.put(document)
        save_analysis(
            app.state.document_files,
            analysis.model_copy(update={"project_id": project, "content_version": 1}),
        )
        # Each segment's text holds its quotes where the evidence says they are.
        texts: dict[int, list[str]] = {}
        for e in [s.evidence for s in analysis.statements] + [
            m for entity in analysis.entities for m in entity.mentions
        ]:
            text = texts.setdefault(e.segment, [])
            text.extend(" " * max(0, e.end - len(text)))
            text[e.start : e.end] = list(e.quote)
        for index, text in texts.items():
            save_segment(
                app.state.document_files,
                project,
                document.id,
                Segment(index=index, kind="section", text="".join(text)),
                document.analysis_version,
            )
    root = f"/projects/{project}/knowledge/project-graph"
    assert client.post(root + "/refresh", json={}, headers=as_user("alice")).status_code == 200
    read = client.get(root + "/data", params={"metric": ACTIVE.id}, headers=as_user("alice"))
    assert read.status_code == 200, read.text
    found = [
        (d["name"], d["reasons"][0]["own"]["label"], [c["verdict"] for c in d["compared"]])
        for d in read.json()["documents"]
    ]
    # Each document saying what its word means (written otherwise too), defined otherwise
    # first; the one defining another word not at all.
    assert found == [
        ("Purchasing policy.pdf", "Active vendor", ["different"]),
        ("Approval bands.pdf", "active  Vendor", ["pending"]),
    ]
    # A table or metric outside the reader's scope is not found; one must be named.
    assert (
        client.get(root + "/data", params={"metric": ACTIVE.id}, headers=as_user("bob")).status_code
        == 404
    )
    assert client.get(root + "/data", headers=as_user("alice")).status_code == 422
    table = client.get(root + "/data", params={"table": "shop.purchase"}, headers=as_user("bob"))
    assert table.status_code == 200, table.text


def test_a_compared_definition_and_metric_carry_their_words_in_the_other_languages():
    from core.knowledge.model import TextForm
    from knoria_api.project_graph import _forms

    def form(label, description=""):
        return TextForm(label=label, description=description, origin="generated", basis="b")

    assert _forms({}) == {}
    assert _forms({"en": form("Active vendor", "A vendor with a paid order"), "ja": form("")}) == {
        "i18n": {"en": {"label": "Active vendor", "description": "A vendor with a paid order"}}
    }


def _weight_setup(app, client, as_user):
    from datetime import UTC, datetime

    sys.path.insert(0, str(Path(__file__).parents[3] / "core" / "tests"))
    from test_document_pairs import review_example

    from application.knowledge.document_definitions import (
        Comparer,
        register,
    )
    from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence

    project = client.post("/projects", json={"name": "Storage"}, headers=as_user("alice")).json()[
        "id"
    ]
    for user, role in (("bob", Role.VIEWER), ("jun", Role.EDITOR), ("kim", Role.OWNER)):
        app.state.projects.add_member(project, user, role)
    app.state.projects.set_scope(project, "kim", DataScope(tables=frozenset({"shop.items"})))
    view, d = review_example()
    from core.knowledge.identifiers import FIRST_VERSION_SCOPED

    view.project_id = project
    view.identifier_format = "scoped-v1"
    view.identifier_manifest = FIRST_VERSION_SCOPED
    view.schema_version = 4
    view.tables.pop(2)
    view.joins = [view.joins[0], view.joins[-1]]
    ids = {t.id: f"table_{i:032x}" for i, t in enumerate(view.tables, 1)}
    for table in view.tables:
        table.id = ids[table.id]
    facts, link, owner = view.tables
    link.columns[0].source_description = "References items(sku)"
    view.concepts[0].identifiers = [facts.id + ".sku"]
    view.concepts[1].identifiers = [owner.id + ".id"]
    for c in view.concepts:
        c.bindings = []
    d.calculation.held["table"] = facts.id
    d.calculation.held["measures"][0]["table"] = facts.id
    for edge in view.joins:
        edge.verification.project_id = project
        edge.parent_table = ids[edge.parent_table]
        edge.child_table = ids[edge.child_table]
        edge.coverage = 1.0
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        view,
        origin="test",
        applied="automatic",
        replaces=None,
    )
    now = datetime.now(UTC)
    doc = Document(
        id=d.document_id,
        project_id=project,
        name="Guide",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=now,
        status="analyzed",
        analysis_version=1,
    )
    app.state.documents.put(doc)
    q = d.quotes[0]
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=doc.id,
        version=1,
        created_at=now,
        model="fixed",
        prompt_version="1",
        knowledge_version=1,
        statements=[
            DocumentStatement(
                id="s",
                kind="metric",
                term=d.word,
                text=d.meaning,
                evidence=Evidence(segment=0, quote=q, start=0, end=len(q)),
            )
        ],
    )
    from application.documents.document_store import analysis_key, original_key

    app.state.document_files.write(original_key(doc), q.encode(), doc.media_type)
    app.state.document_files.put_json(analysis_key(project, doc.id, 1), analysis.model_dump_json())
    registry = app.state.expansion_registry
    comparer = Comparer(
        structure=lambda *args: None,
        calculations=lambda v, items, r: [
            i.model_copy(update={"calculation": d.calculation}) for i in items
        ],
    )
    register(registry, doc, analysis, view, comparer)
    root = f"/projects/{project}/knowledge/project-graph/documents/{doc.id}"

    def read(user="alice"):
        response = client.get(root, headers=as_user(user))
        assert response.status_code == 200, response.text
        return response.json().get("calculation_review", [])

    def submit(question, choice, user="alice", **extra):
        return client.post(
            root + "/weight",
            headers=as_user(user),
            json={
                "candidate": question["candidate"],
                "token": question["token"],
                "choice": choice,
                **extra,
            },
        )

    def current():
        snapshot = app.state.question_runner.snapshot(project, "bob")
        return next(item for item in snapshot._document_definitions if item.word == d.word)

    def repeat_registration(meaning="", quote="", **more):
        """The document analysed and registered once more, as it says it now."""
        stated = analysis.statements[0]
        text, said = meaning or stated.text, quote or q
        evidence = Evidence(segment=0, quote=said, start=0, end=len(said))
        now = stated.model_copy(update={"text": text, "evidence": evidence, **more})
        anew = bool(meaning or quote or more)
        again = analysis.model_copy(
            update={"version": doc.analysis_version + anew, "statements": [now]}
        )
        doc.analysis_version = again.version
        app.state.documents.put(doc)
        app.state.document_files.put_json(
            analysis_key(project, doc.id, again.version), again.model_dump_json()
        )
        register(registry, doc, again, view, comparer)

    return view, root, d, read, submit, current, repeat_registration


def _publish_next(app, view, change):
    changed = view.model_copy(deep=True, update={"version": view.version + 1})
    change(changed)
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        changed,
        origin="test",
        applied="approved",
        replaces=view.version,
    )
    assert app.state.knowledge.active(view.project_id).version == changed.version
    return changed


def test_a_decision_and_an_unanswered_card_outlive_an_unrelated_knowledge_change(
    app, client, as_user
):
    view, _, _, read, submit, current, _ = _weight_setup(app, client, as_user)
    waiting = read()[0]["questions"][0]

    def renamed(knowledge):
        knowledge.tables[0].label += " (inventory)"

    second = _publish_next(app, view, renamed)
    # Nobody answered it: it is still asked, and may be answered from the page opened before.
    assert read()[0]["questions"][0] == waiting
    assert not read("jun")
    assert submit(waiting, "once").status_code == 200
    _publish_next(app, second, renamed)
    kept = read()[0]["questions"][0]
    assert kept["current"] == "once" and "previous" not in kept
    assert current()._weight.policy == "once"
    assert submit(waiting, "each").status_code == 409
    assert submit(kept, "clear").status_code == 200
    assert current()._weight is None
    assert read()[0]["questions"][0]["current"] == ""


def test_a_decision_outlives_the_document_analysed_again_until_it_says_something_else(
    app, client, as_user
):
    _, _, _, read, submit, current, register_again = _weight_setup(app, client, as_user)
    first = read()[0]["questions"][0]
    assert submit(first, "once").status_code == 200
    # Read again in other words, what it quotes the same: another candidate, one decision.
    register_again(meaning="The mean of the values of a warehouse's products.")
    again = read()[0]["questions"][0]
    assert again["candidate"] != first["candidate"] and again["current"] == "once"
    assert current()._weight.policy == "once"
    # Confirmed so, it holds for those words too.
    assert submit(again, "once").status_code == 200
    assert len(current()._weight.wordings) == 3
    other = "At a warehouse, the average product value is of its goods in stock."
    register_again(meaning="The mean of the values of a warehouse's products.", quote=other)
    assert read()[0]["questions"][0]["current"] == "once"
    # Neither what it means nor what it quotes is what was decided on: asked again, the
    # definition itself still there.
    register_again(meaning="Goods in stock, averaged.", quote=other)
    asked = read()[0]["questions"][0]
    assert asked["current"] == "" and asked["previous"] == "once"
    assert current()._weight is None
    assert submit(asked, "each").status_code == 200
    assert current()._weight.policy == "each" and len(current()._weight.wordings) == 2


def test_an_unrestricted_owner_alone_is_asked_which_of_its_two_figures_a_document_means(
    app, client, as_user
):
    """The document rules of a word one way and works it out in numbers another. No one else's
    screen of it has either number, and who may not open the document learns of neither."""
    from core.documents.model import ExampleApart

    view, root, d, read, _, current, analysed_again = _weight_setup(app, client, as_user)
    project = view.project_id
    analysed_again(example_apart=ExampleApart(by_rule="12.50", written="10.00"))
    [asked] = read()
    assert (asked["word"], asked["quote"]) == (d.word, d.quotes[0])
    assert asked["questions"] == [{"kind": "example_apart", "by_rule": "12.50", "written": "10.00"}]
    assert current().example_apart is not None
    for user in ("bob", "jun"):
        shown = client.get(root, headers=as_user(user))
        assert shown.status_code == 200
        assert not any(n in shown.text for n in ("calculation_review", "12.50", "10.00"))
    # An owner kept to some of the data, before the document is given them and after.
    analysis = f"/projects/{project}/documents/{d.document_id}/analysis"
    for granted in (False, True):
        if granted:
            app.state.document_access.set_grant(
                project, "alice", f"document:{d.document_id}", ["kim"], "reads it", None
            )
        for path in (root, analysis):
            shown = client.get(path, headers=as_user("kim"))
            assert shown.status_code == (200 if granted else 404), path
            assert not any(n in shown.text for n in ("calculation_review", "12.50", "10.00"))
    # Its owner corrects the document, and it says one thing.
    analysed_again(quote=d.quotes[0] + " ")
    assert all(q["kind"] != "example_apart" for item in read() for q in item["questions"])


def test_a_document_whose_reading_was_rejected_is_no_longer_decided_about(app, client, as_user):
    """The card was open on the owner's screen when another owner rejected what was read of it."""
    view, _, d, read, submit, current, _ = _weight_setup(app, client, as_user)
    card = read()[0]["questions"][0]
    key = "SOURCE_BLOCK#" + d.document_id
    records = app.state.expansion_registry.records
    records.transact(view.project_id, {key: None}, {key: {}})
    assert submit(card, "once").status_code == 409
    records.transact(view.project_id, {key: 1}, {}, {key})
    assert submit(card, "once").status_code == 200 and current()._weight.policy == "once"


def test_another_key_of_the_links_is_asked_about_anew(app, client, as_user):
    view, _, _, read, submit, current, _ = _weight_setup(app, client, as_user)
    assert submit(read()[0]["questions"][0], "each").status_code == 200
    old = read()[0]["questions"][0]
    link_id = current()._weight.route.table

    def replaced(knowledge):
        link = next(t for t in knowledge.tables if t.id == link_id)
        key = next(c for c in link.columns if c.name == link.key_columns[0])
        link.columns.append(key.model_copy(update={"name": "replacement_id"}))
        link.key_columns = ["replacement_id"]

    _publish_next(app, view, replaced)
    asked = read()[0]["questions"][0]
    # What was decided of the other key is said, and decides nothing until it is chosen again.
    assert asked["current"] == "" and asked["previous"] == "each"
    assert submit(old, "once").status_code == 409
    assert current()._weight is None
    assert submit(asked, "once").status_code == 200
    assert "previous" not in read()[0]["questions"][0]


def test_a_decision_outlives_the_concept_of_its_group_merged_into_another(app, client, as_user):
    """The tables and keys it was decided on are the same: the name the group goes by is not."""
    from core.knowledge.edit import ConceptMerge, apply_changes
    from core.query.document_pairs import linked_average

    view, _, _, read, submit, current, _ = _weight_setup(app, client, as_user)
    assert submit(read()[0]["questions"][0], "once").status_code == 200
    decided = current()._weight

    def merged(knowledge):
        depot = knowledge.concepts[1].model_copy(
            update={"name": "depot", "label": "Depot", "identifiers": [], "synonyms": []}
        )
        knowledge.concepts.append(depot)
        after = apply_changes(knowledge, [ConceptMerge(concept="warehouse", into="depot")])
        knowledge.concepts[:] = after.concepts

    _publish_next(app, view, merged)
    snapshot = app.state.question_runner.snapshot(view.project_id, "bob")
    assert "warehouse" not in {c.name for c in snapshot.concepts}
    kept = read()[0]["questions"][0]
    assert kept["current"] == "once" and "previous" not in kept
    assert current()._weight == decided
    assert linked_average(snapshot, current(), snapshot._document_definitions) is not None
    # Confirmed on the concept as it is named now, it is one decision still.
    assert submit(kept, "once").status_code == 200
    again = current()._weight
    assert again.wordings == decided.wordings
    assert again.route.group_scope != decided.route.group_scope


def test_owner_weight_round_trip_guards_project_scope_and_replays(app, client, as_user):
    from application.knowledge.document_definitions import _keep_pending, pending
    from core.knowledge.model import TextForm
    from core.query.definitions_read import definition_digest

    view, root, d, read, submit, current, repeat_registration = _weight_setup(app, client, as_user)
    project = view.project_id
    registry = app.state.expansion_registry
    first = read()[0]["questions"][0]
    assert first["current"] == ""
    for user in ("bob", "jun", "kim"):
        if user == "kim":
            assert client.get(root, headers=as_user(user)).status_code == 404
        else:
            assert not read(user)
        assert submit(first, "once", user).status_code == 403
    assert submit(first, "each", table="shop.items").status_code == 422
    assert submit(first, "once", token="0" * 64).status_code == 409
    initial = definition_digest(current())
    assert submit(first, "once").status_code == 200
    assert submit(first, "each").status_code == 409
    assert current()._weight.policy == "once" and definition_digest(current()) != initial
    assert all(
        o.word != d.word
        for o in app.state.question_runner.snapshot(project, "kim")._document_definitions
    )
    # Rebuilding just the translated title cannot silently undo a decision
    # or let the first browser view choose again.
    [saved] = pending(registry.records, project)
    translated = saved.model_copy(
        update={"i18n": {"ko": TextForm(label="평균 수량", origin="edited", basis="translated")}}
    )
    _keep_pending(registry.records, project, translated)
    assert current()._weight.policy == "once"
    assert submit(first, "each").status_code == 409
    repeat_registration()
    second = read()[0]["questions"][0]
    assert second["current"] == "once"
    assert submit(second, "each").status_code == 200
    assert current()._weight.policy == "each"
    third = read()[0]["questions"][0]
    assert third["current"] == "each"
    assert submit(third, "clear").status_code == 200
    assert current()._weight is None and definition_digest(current()) == initial
    assert submit(first, "once").status_code == 409
    history, _ = registry.records.page(project, "DOCUMENT_WEIGHT_CHANGE#")
    assert len(history) == 3 and {row.data["by"] for row in history} == {"alice"}

    # Publishing the source as a term should not silently drop the owner's choice.
    assert submit(read()[0]["questions"][0], "once").status_code == 200
    entry = current()
    stored = registry.records.get(project, "CANDIDATE#" + entry.candidate_id)
    case = registry.review(project, entry.case_id)
    review = f"/projects/{project}/knowledge/review"
    prepared = client.post(
        f"{review}/cases/{entry.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": case.revision,
            "selected": [
                {k: stored.data[k] for k in ("id", "semantic_revision", "support_revision")}
            ],
            "action": "adopt",
            "reason": "Publish the calculation",
            "operation_id": "apply-warehouse-mean",
        },
    )
    assert prepared.status_code == 200, prepared.text
    decision = review + "/decisions/" + prepared.json()["id"]
    impact = client.get(decision + "/impact", headers=as_user("alice"))
    assert impact.status_code == 200, impact.text
    applied = client.post(
        decision + "/apply",
        headers=as_user("alice"),
        json={k: impact.json()[k] for k in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text

    assert current()._weight.policy == "once"
    from application.questions.conversation_state import with_documents
    from core.knowledge.document_definitions import held_in_view
    from core.query.held import held_in

    assert not pending(registry.records, project)
    listed = pending(registry.records, project, with_decisions=True)
    published = app.state.question_runner.snapshot(project, "bob")
    assert held_in(with_documents(published, d.word))
    assert not any(
        t.term == d.word for t in app.state.question_runner.snapshot(project, "kim").terms
    )
    for change in ("source", "key", "type", "quote", "inactive"):
        modified = published.model_copy(deep=True)
        proofs = listed
        if change == "source":
            modified.tables[0].name = "substitute"
        elif change == "key":
            modified.tables[1].key_verified = False
        elif change == "type":
            modified.tables[0].columns[1].type = "bigint"
        elif change == "quote":
            modified.terms[0].document_definition["quotes"] = ["Different formula"]
        else:
            # The document is gone: the term people adopted from it stays, as decided.
            proofs = pending(registry.records, project, with_decisions=True, usable=lambda *_: ())
        visible, defs = held_in_view(modified, proofs, whole=True, reads=EVERYTHING.reads_document)
        assert any(t.term == d.word for t in visible.terms), change
        [found] = [item for item in defs if item.word == d.word]
        assert bool(found._weight) == (change == "inactive"), change
    after = read()[0]["questions"][0]
    assert after["current"] == "once"
    assert submit(after, "each").status_code == 200
    assert current()._weight.policy == "each"
    assert submit(read()[0]["questions"][0], "clear").status_code == 200
    assert current()._weight is None
