"""A document's words stay its readers' through whatever is done to the item they are in.

test_document_leaks holds every route, tool and prompt to a version as it stands. Here the
version is made the way it is made in use: a change in a document's words is approved, and
the item is then edited, merged, written again, restored, or read under an evidence that
says less. vera may read the tables and neither document, ivan the same tables and both
(test_document_leaks.World)."""

import json

import pytest

from application.documents.document_store import original_key
from application.knowledge import evidence
from application.knowledge.change_store import new_change_set
from application.knowledge.chat_store import ChatMessage, ChatProposal, KnowledgeChat
from application.knowledge.knowledge_store import load_snapshot, next_version, publish_version
from application.projects.access import Role
from application.questions.question_store import AnsweredScope
from core.analysis.athena import QueryResult
from core.knowledge.edit import (
    ColumnUpdate,
    ConceptAdd,
    ConceptUpdate,
    MetricUpdate,
    TermAdd,
    TermUpdate,
)
from core.knowledge.model import ColumnKnowledge, TermKnowledge, TermRef
from core.query.firewall import EVERYTHING, DataScope

from . import test_document_leaks as leaks
from .test_document_leaks import (
    ACTIVE,
    AMOUNT,
    BUNDLED,
    CITED,
    COLLECTION,
    GUIDE,
    IMPORT,
    NOW,
    OWN,
    SPENT,
    TABLES,
    World,
    _forms,
    every_get,
    says,
)

FLAGGED = [TermRef(table="shop.vendor", column="active_flag", values=["Y"])]
APPROVED = [{"column": "active_flag", "op": "=", "value": "A"}]


@pytest.fixture
def world(app, client, as_user, model):
    built = World(app, client, as_user, model)
    model.spec = SPENT
    return built


def page(world, who: str) -> str:
    response = world.client.get(f"{world.root}/knowledge/pages", headers=world.as_user(who))
    assert response.status_code == 200, response.text
    return response.text


def shown(world, who: str) -> dict:
    return json.loads(page(world, who))["data"]["snapshot"]


def terms(world, who: str) -> dict[str, dict]:
    return {t["term"]: t for t in shown(world, who)["terms"]}


def told(world, who: str) -> bool:
    """Whether the screen of the knowledge, or what a model is sent to answer them, says any
    of what a document does."""
    return says(page(world, who)) or says(world.ask(who)[1])


def active(world) -> int:
    return world.app.state.knowledge.active(world.project).version


def edit(world, *changes: dict) -> None:
    """An editor's own edit, applied as the editor's screen applies it: all of it one draft."""
    alice, number = world.as_user("alice"), active(world)
    read = world.client.post(
        f"{world.root}/knowledge/impact", json={"changes": list(changes)}, headers=alice
    )
    assert read.status_code == 200, read.text
    made = world.client.post(
        f"{world.root}/knowledge/changes",
        json={
            "changes": list(changes),
            "apply": True,
            "base_version": number,
            "impact_token": read.json()["impact_token"],
        },
        headers=alice,
    )
    assert made.status_code == 201, made.text


def approve(world, *change_ids: str) -> None:
    """Waiting changes approved, several of them together."""
    alice, number = world.as_user("alice"), active(world)
    applies = list(change_ids)
    read = world.client.post(
        f"{world.root}/knowledge/impact", json={"applies": applies}, headers=alice
    )
    assert read.status_code == 200, read.text
    given = {"base_version": number, "impact_token": read.json()["impact_token"]}
    [one, *more] = applies
    made = world.client.post(
        f"{world.root}/knowledge/changes/{'apply' if more else f'{one}/apply'}",
        json={**given, "ids": applies} if more else given,
        headers=alice,
    )
    assert made.status_code == 200, made.text


def document_says(world, *changes, origin: str = f"document:{GUIDE}", wait: bool = False) -> str:
    """A document's proposal, approved, or waiting."""
    state = world.app.state
    held = state.documents.get(world.project, GUIDE)
    state.document_files.write(original_key(held), b"the policy", held.media_type)
    change = new_change_set(
        world.project,
        list(changes),
        title="from the document",
        author="alice",
        base_version=active(world),
        origin=origin,
        evidence_by_change={i: [CITED] for i in range(len(changes))},
    )
    state.knowledge_changes.put(change)
    if not wait:
        approve(world, change.id)
    return change.id


def term(word: str, meaning: str, **more) -> TermKnowledge:
    return TermKnowledge(
        term=word, meaning=meaning, source="alice", added_by="alice", added_at=NOW, **more
    )


@pytest.mark.parametrize("who", ["alice", "ivan"])
def test_a_definition_picked_of_a_question_back_and_kept_is_still_its_documents(world, who):
    """The person's word, their conversation's, in the sentence of the document it was picked
    from: once approved it is read by who reads the document."""
    world.model.spec = {"answerable": True, "measures": [{"metric": ACTIVE.id, "label": "n"}]}
    asked, _ = world.ask(who, "How many active vendors are there?")
    assert asked["status"] == "needs_clarification"
    world.model.spec = SPENT
    kept = world.client.post(
        f"{world.root}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": True},
        headers=world.as_user(who),
    ).json()["knowledge_added"]
    approve(world, kept["change_id"])
    assert says(terms(world, "alice")["Active vendor"]["meaning"])
    assert says(terms(world, "ivan")["Active vendor"]["meaning"])
    assert not told(world, "vera")


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "metric.update", "metric": ACTIVE.id, "filters": APPROVED},
        {"kind": "metric.update", "metric": ACTIVE.id, "synonyms": ["our vendors"]},
        {
            "kind": "term.update",
            "term": "House vendor",
            "refers": [{"table": "shop.vendor", "column": "active_flag", "values": ["A"]}],
        },
        {"kind": "term.update", "term": "House vendor", "synonyms": ["our vendor"]},
        # The document's sentence with a word of it corrected.
        {"kind": "term.update", "term": "House vendor", "meaning": "zqx: as our policy says"},
    ],
    ids=["filter", "figure's synonym", "refers", "synonym", "a word corrected"],
)
def test_what_an_editor_changes_beside_a_documents_words_leaves_them_its_readers(world, change):
    document_says(
        world, MetricUpdate(metric=ACTIVE.id, description="zqx: as the policy counts them")
    )
    assert not told(world, "vera")
    edit(world, change)
    assert not told(world, "vera")
    assert told(world, "ivan")


@pytest.mark.parametrize(
    "change, said",
    [
        ({"kind": "term.update", "term": "House vendor", "meaning": "vendors we like"}, "terms"),
        (
            {
                "kind": "metric.update",
                "metric": ACTIVE.id,
                "label": "Our vendors",
                "description": "vendors we like",
                "synonyms": ["ours"],
                "filters": APPROVED,
                "aggregation": "count",
                "clear_target": True,
                "clear_time": True,
                "clear_divide_by": True,
            },
            "metrics",
        ),
    ],
    ids=["term", "figure"],
)
def test_what_a_person_writes_in_a_documents_place_is_everyones_and_no_translation_of_it_is(
    world, change, said
):
    """The document's words in other languages outlive the ones they were written from."""
    state = world.app.state
    version = state.knowledge.active(world.project)
    whole = load_snapshot(state.artifacts, version)
    forms = _forms("zqx: in another language")
    state.artifacts.put_json(
        version.snapshot_key,
        whole.model_copy(
            update={
                "terms": [
                    t.model_copy(update={"i18n": forms}) if t.term == "House vendor" else t
                    for t in whole.terms
                ],
                "metrics": [
                    m.model_copy(update={"i18n": forms}) if m.id == ACTIVE.id else m
                    for m in whole.metrics
                ],
            }
        ).model_dump_json(),
    )
    edit(world, change)
    assert not told(world, "vera")
    # What the person wrote is theirs to read, in the item as it is named.
    assert "vendors we like" in json.dumps(shown(world, "vera")[said])


# The document's sentence put in English, and that with a word or two of it corrected.
IN_ENGLISH = "zqx: a vendor whose order the board has approved at least once this year"
CORRECTED = "zqx: a vendor whose orders the board has approved at least once in this year"
FLAG = {"kind": "column.update", "table": "shop.vendor", "column": "active_flag"}


@pytest.mark.parametrize("drafts", ["one draft", "two"])
@pytest.mark.parametrize(
    "said, kind, id_, own, english",
    [
        (
            TermUpdate(
                term="Liked vendor", meaning="이사회가 올해 한 번 이상 주문을 승인한 거래처"
            ),
            "term",
            "Liked vendor",
            {"kind": "term.update", "term": "Liked vendor", "meaning": "vendors we like"},
            ("description", IN_ENGLISH, CORRECTED, "those we go back to"),
        ),
        (
            MetricUpdate(metric=AMOUNT.id, description="이사회가 올해 승인한 주문의 금액"),
            "metric",
            AMOUNT.id,
            {"kind": "metric.update", "metric": AMOUNT.id, "description": "vendors we like"},
            ("description", IN_ENGLISH, CORRECTED, "those we go back to"),
        ),
        (
            ColumnUpdate(**{**FLAG, "description": "이사회가 올해 승인했는지"}),
            "column",
            "shop.vendor.active_flag",
            {**FLAG, "description": "vendors we like"},
            ("description", IN_ENGLISH, CORRECTED, "those we go back to"),
        ),
        (
            ConceptUpdate(concept="seller", label="이사회 승인 판매자"),
            "concept",
            "seller",
            {"kind": "concept.update", "concept": "seller", "label": "vendors we like"},
            ("label", "Zqx approved seller", "Zqx-approved sellers", "those we go back to"),
        ),
    ],
    ids=["term", "figure", "column", "concept's name"],
)
def test_a_translation_corrected_is_still_of_the_documents_sentence(
    world, said, kind, id_, own, english, drafts
):
    """An editor puts the document's sentence in English, a person's sentence takes its place,
    and the editor mends the English: it is what the document says yet."""
    field, first, corrected, anew = english

    def put(text: str) -> dict:
        return {"kind": "form.set", "target": kind, "id": id_, "lang": "en", field: text}

    assert not told(world, "vera")
    document_says(world, said)
    edit(world, put(first))
    assert not told(world, "vera") and first in page(world, "ivan")
    for draft in [[own, put(corrected)]] if drafts == "one draft" else [[own], [put(corrected)]]:
        edit(world, *draft)
        assert not told(world, "vera")
        assert "vendors we like" in page(world, "vera")
    assert corrected in page(world, "ivan")
    edit(world, put(anew))
    assert anew in page(world, "vera") and not told(world, "vera")


def test_a_concept_merged_into_another_takes_its_documents_words_with_it(world):
    edit(world, {"kind": "concept.merge", "concept": "vendor", "into": "seller"})
    [into] = [c for c in shown(world, "alice")["concepts"] if c["name"] == "seller"]
    assert says(json.dumps(into))  # it is called by the other's names too
    assert not told(world, "vera")


def test_an_earlier_version_restored_comes_back_with_whose_its_words_were(world):
    first = active(world)
    edit(world, {"kind": "term.update", "term": "House vendor", "meaning": "our own words now"})
    assert terms(world, "vera")["House vendor"]["meaning"] == "our own words now"
    restored = world.client.post(
        f"{world.root}/knowledge/versions/{first}/restore", headers=world.as_user("alice")
    )
    assert restored.status_code == 200, restored.text
    assert says(terms(world, "alice")["House vendor"]["meaning"])
    assert "House vendor" not in terms(world, "vera") and not told(world, "vera")


def _ledger(world) -> evidence.EvidenceLedger | None:
    return evidence.read(world.app.state.artifacts, world.project, active(world))


@pytest.mark.parametrize("written", ["none", "without whose the words are"])
def test_a_version_whose_evidence_says_less_is_read_from_the_changes_it_records(world, written):
    """One an earlier release published, or wrote the evidence of again: whose its words are
    is not kept, and is not taken to be nobody's."""
    document_says(world, TermUpdate(term="Liked vendor", meaning="zqx: liked as the policy says"))
    edit(world, {"kind": "term.add", "term": json.loads(term("Ours", OWN).model_dump_json())})
    artifacts, at = world.app.state.artifacts, evidence.key(world.project, active(world))
    kept = json.loads(artifacts.get_json(at))
    artifacts.delete(at)
    if written != "none":
        artifacts.put_json(at, json.dumps({k: v for k, v in kept.items() if k != "words"}))
    # Every text a change ever wrote is a document's nobody can name: a person's too.
    assert "Liked vendor" not in terms(world, "vera") and "Ours" not in terms(world, "vera")
    # Its owner keeping another member to part of the data has it read from its change sets.
    world.app.state.projects.add_member(world.project, "nora", Role.VIEWER)
    limited = world.client.put(
        f"{world.root}/members/nora/scope",
        json={"tables": sorted(TABLES), "denied_columns": []},
        headers=world.as_user("alice"),
    )
    assert limited.status_code < 300, limited.text
    now = _ledger(world)
    assert now is not None and now.words is not None
    assert "term:liked vendor" in now.words and "term:ours" not in now.words
    assert terms(world, "nora")["Ours"]["meaning"] == OWN
    assert "Liked vendor" not in terms(world, "nora")
    assert "liked as the policy" not in page(world, "nora")


def test_an_analysis_published_over_a_version_of_less_evidence_says_no_more_of_it(world):
    document_says(world, TermUpdate(term="Liked vendor", meaning="zqx: liked as the policy says"))
    state = world.app.state
    before = state.knowledge.active(world.project)
    known = load_snapshot(state.artifacts, before)
    state.artifacts.delete(evidence.key(world.project, before.version))
    publish_version(
        state.artifacts,
        state.knowledge,
        known.model_copy(
            update={"version": next_version(state.knowledge, world.project), "created_at": NOW}
        ),
        origin="analysis",
        applied="approved",
        replaces=before.version,
    )
    assert says(terms(world, "alice")["Liked vendor"]["meaning"])
    assert "Liked vendor" not in terms(world, "vera")
    assert "liked as the policy" not in world.ask("vera")[1]


def test_a_word_waiting_for_review_is_its_persons_while_they_read_its_document(world):
    world.model.spec = {"answerable": True, "measures": [{"metric": ACTIVE.id, "label": "n"}]}
    asked, _ = world.ask("ivan", "How many active vendors are there?")
    world.model.spec = SPENT
    world.client.post(
        f"{world.root}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": True},
        headers=world.as_user("ivan"),
    )
    said = "at least one approved order"
    assert said in world.ask("ivan")[1]
    world.grant("document", GUIDE, [])
    assert said not in world.ask("ivan")[1]


def _chat(world, who: str, within: AnsweredScope | None, **reply) -> KnowledgeChat:
    chat = KnowledgeChat(
        id="chat-1",
        project_id=world.project,
        started_by=who,
        started_at=NOW,
        updated_at=NOW,
        title="Vendor tiers",
        messages=[
            ChatMessage(role="user", text="What are the tiers?", at=NOW),
            ChatMessage(role="assistant", text="zqx: a first tier vendor", at=NOW, **reply),
        ],
        knowledge_version=active(world),
        answered_within=within,
    )
    world.app.state.knowledge_chats.put(chat)
    return chat


def test_a_knowledge_chat_is_read_again_by_who_still_reads_all_it_was_answered_with(world):
    granted = DataScope(
        tables=TABLES, documents=frozenset({f"document:{GUIDE}", f"collection:{COLLECTION}"})
    )
    proposal = ChatProposal(summary="a word", changes=[TermAdd(term=term("Tier", "mine"))])
    root = f"{world.root}/knowledge/chats"

    def reads(who: str) -> tuple[int, int, int]:
        """The chats listed to them, and how this one, and its proposal sent on, answer."""
        headers = world.as_user(who)
        listed = world.client.get(root, headers=headers).json()["chats"]
        read = world.client.get(f"{root}/chat-1", headers=headers)
        assert "answered_within" not in read.text
        sent = world.client.post(f"{root}/chat-1/messages/1/accept", headers=headers)
        return len(listed), read.status_code, sent.status_code

    _chat(world, "ivan", AnsweredScope.of(granted), proposal=proposal)
    assert reads("ivan") == (1, 200, 200)
    world.grant("document", GUIDE, [])
    _chat(world, "ivan", AnsweredScope.of(granted), proposal=proposal)
    assert reads("ivan") == (0, 404, 404)
    # One answered before that was kept, or by a member who read all of the data then.
    for within in (None, AnsweredScope.of(EVERYTHING)):
        _chat(world, "ivan", within, proposal=proposal)
        assert reads("ivan") == (0, 404, 404)
        _chat(world, "alice", within, proposal=proposal)
        assert reads("alice") == (1, 200, 200)


def test_what_an_assistant_that_had_read_a_document_proposed_is_its_readers(world):
    """Its words may be the document's, and nothing says which: until a person says they are
    the project's own (the evidence review's retain)."""
    read = [f"document:{GUIDE}"]
    proposal = ChatProposal(
        summary="two words",
        changes=[
            TermAdd(term=term("Tier one", "zqx: first tier", refers=FLAGGED)),
            ConceptAdd(name="tier", label="Tier", description="zqx: a tier"),
        ],
    )
    _chat(world, "alice", AnsweredScope.of(EVERYTHING), proposal=proposal, read_with=read)
    sent = world.client.post(
        f"{world.root}/knowledge/chats/chat-1/messages/1/accept", headers=world.as_user("alice")
    ).json()
    change_id = sent["messages"][1]["proposal"]["change_id"]
    assert world.app.state.knowledge_changes.get(world.project, change_id).read_with == read
    approve(world, change_id)
    assert "Tier one" in terms(world, "alice") and "Tier one" in terms(world, "ivan")
    assert not told(world, "vera")


REFUSED = {
    "a word a document defines": ({"kind": "term.remove", "term": "Zqx tier"}, "Zqx tier"),
    "a word nothing defines": ({"kind": "term.remove", "term": "Some tier"}, "Some tier"),
    "a relation": ({"kind": "relation_type.remove", "name": "supplies"}, "supplies"),
    "a concept of a hidden one's name": (
        {"kind": "concept.add", "name": "zqx_party", "label": "Mine", "description": "mine"},
        "",
    ),
}


@pytest.mark.parametrize("what", REFUSED)
def test_a_refusal_says_no_more_than_what_its_person_sees(world, what):
    """What is kept from them is as if it were not there; and what they name that another has
    taken is refused in no name of it."""
    change, named = REFUSED[what]
    for who in ("vera", "alice"):
        refused = world.client.post(
            f"{world.root}/knowledge/changes",
            json={"changes": [change]},
            headers=world.as_user(who),
        )
        if who == "vera":
            assert refused.status_code == 422
            said = refused.json()["detail"]
            assert not says(said.replace(named, "")) and (named in said if named else True)
        elif what == "a word nothing defines":
            assert refused.status_code == 422
        elif what == "a word a document defines":
            assert refused.status_code == 201


def test_a_page_imported_again_is_its_collections_still(world):
    """The page of new text is another document, and what was approved from the one before it
    names that one: who was granted the collection reads both."""
    state, word = world.app.state, "of a manual"
    assert word in page(world, "ivan") and word not in page(world, "vera")
    old = state.documents.get(world.project, BUNDLED)
    again = old.source.model_copy(
        update={"import_id": "import-2", "previous_document_ids": [BUNDLED]}
    )
    state.documents.put(old.model_copy(update={"id": "doc-bundled-2", "source": again}))
    records = state.document_collection_records
    head = records.get(world.project, COLLECTION)
    records.put(
        head.model_copy(update={"document_ids": ["doc-bundled-2"], "active_import": "import-2"}),
        head.version,
    )
    assert word in page(world, "ivan") and word in world.ask("ivan")[1]
    assert word not in page(world, "vera")
    world.grant("collection", COLLECTION, [])
    assert word not in page(world, "ivan")


@pytest.mark.parametrize("source", [CITED, f"collection:{COLLECTION}:{IMPORT}"])
def test_what_a_documents_term_says_of_a_columns_values_goes_with_it(
    app, client, as_user, model, monkeypatch, source
):
    """Written on the column of codes when the version is published (term_labels)."""
    made = leaks._said

    def with_services(known):
        known = made(known)
        vendor = next(t for t in known.tables if t.id == "shop.vendor")
        vendor.columns.append(
            ColumnKnowledge(name="svc_cd", type="string", role="code", values=["AC", "AE", "ADX"])
        )
        at = [TermRef(table="shop.vendor")]
        named = [
            term("AC", "Alpha Configure", refers=at),
            term("AE", "Alpha Engine", refers=at),
            term("ADX", "zqx: AE is written ADX inside").model_copy(update={"source": source}),
        ]
        return known.model_copy(update={"terms": [*known.terms, *named]})

    monkeypatch.setattr(leaks, "_said", with_services)
    built = World(app, client, as_user, model)
    model.spec = SPENT

    def labels(who: str) -> dict:
        [vendor] = [t for t in shown(built, who)["tables"] if t["id"] == "shop.vendor"]
        [codes] = [c for c in vendor["columns"] if c["name"] == "svc_cd"]
        return {value: label["meaning"] for value, label in codes["value_labels"].items()}

    assert says(labels("alice")["ADX"]) and says(labels("ivan")["ADX"])
    assert labels("vera")["AC"] == "Alpha Configure" and not says(json.dumps(labels("vera")))
    assert not told(built, "vera")


# A value no other text here has: only the document says which vendors the project counts.
HELD = "n9held"
VENDORS = {
    "answerable": True,
    "measures": [{"table": "shop.vendor", "aggregation": "count", "label": "Vendors"}],
}


@pytest.mark.parametrize("by", ["document", "editor"])
def test_a_default_a_document_says_counts_for_who_may_not_read_it_and_is_none_of_theirs(
    world, source_queries, by
):
    refers = [TermRef(table="shop.vendor", column="active_flag", values=["Y", HELD])]
    said = term("Area nine", "area nine: the vendors counted", refers=refers)
    if by == "document":
        document_says(world, TermAdd(term=said.model_copy(update={"source": f"document:{GUIDE}"})))
    else:
        edit(world, {"kind": "term.add", "term": said.model_dump(mode="json")})
    edit(world, {"kind": "term.update", "term": "Area nine", "default_filter": True})
    world.model.spec = VENDORS
    source_queries.result = QueryResult(["m0"], [["3"]], 0)

    def asked(who, **more):
        source_queries.sql.clear()
        question, sent = world.ask(who, "How many vendors are there?", **more)
        assert question["status"] == "answered", question
        assert question["answer"]["rows"] == [["3"]]
        return question, sent, source_queries.sql[-1]

    def codes(question):
        noted = question["answer"]["notes"]
        return [n["code"] for n in noted if n["code"].startswith("scope.default")]

    def says_it(*texts):
        whole = " ".join(t if isinstance(t, str) else json.dumps(t) for t in texts).casefold()
        return HELD in whole or "area nine" in whole

    # The owner, and a member who may read the document: counted by it, and told what it is.
    for who in ("alice", "ivan"):
        question, _, ran = asked(who)
        assert HELD in ran and codes(question) == ["scope.default_filter"] and says_it(question)
    # A member who may not: the same query, and nothing of what it says.
    first, sent, theirs = asked("vera")
    assert theirs == ran
    if by == "editor":  # no document's: it is everyone's
        assert codes(first) == ["scope.default_filter"]
        return
    assert codes(first) == ["scope.default_withheld"] and not says_it(first, sent)
    assert not says_it(*every_get(world, "vera").values())
    # The question after it, that edits it, is counted so still.
    world.model.spec = VENDORS | {"edits_previous": True}
    after, sent, theirs = asked("vera", conversation_id=first["conversation_id"])
    assert theirs == ran and codes(after) == ["scope.default_withheld"]
    assert not says_it(after, sent)
    # Given leave to read it, they are told what it is from then on, of the same count.
    world.grant("document", GUIDE, ["ivan", "vera"])
    told_of, _, theirs = asked("vera", conversation_id=first["conversation_id"])
    assert theirs == ran and codes(told_of) == ["scope.default_filter"] and says_it(told_of)
    assert not says_it(world.read("vera", first["id"]))
    # Taken back, what was answered while they had it is kept from them, and the count stays.
    world.grant("document", GUIDE, ["ivan"])
    kept = world.read("vera", told_of["id"])
    assert kept["withheld"] and not says_it(kept)
    world.model.spec = VENDORS
    last, sent, theirs = asked("vera")
    assert theirs == ran and codes(last) == ["scope.default_withheld"] and not says_it(last, sent)


def test_a_default_that_waits_for_review_counts_for_no_one_but_who_proposed_it(
    world, source_queries
):
    refers = [TermRef(table="shop.vendor", column="active_flag", values=["Y", HELD])]
    waits = term("Area nine", "area nine: the vendors counted", refers=refers)
    marked = {"source": f"document:{GUIDE}", "default_filter": True}
    document_says(world, TermAdd(term=waits.model_copy(update=marked)), wait=True)
    world.model.spec = VENDORS
    source_queries.result = QueryResult(["m0"], [["3"]], 0)
    for who in ("ivan", "vera"):
        source_queries.sql.clear()
        question, _ = world.ask(who, "How many vendors are there?")
        assert HELD not in source_queries.sql[-1]
        assert not [n for n in question["answer"]["notes"] if "default" in n["code"]]
