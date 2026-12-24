"""What a model wrote after it had read the documents is read by who may read them all.

A document's sentence said otherwise, or in the language of who asks, is told by no letter of
it: a choice a question back offers, what a question took a word to mean, an answer in words a
model reads, an agent's own question back, a term drafted from an answer. Each is kept with
what its model had read, and an editor's approval changes nothing of that. ivan may read both
documents, nora the one the knowledge is worded by and not the other, and vera neither
(test_document_leaks.World)."""

import json
from datetime import timedelta

import pytest

from application.documents.document_store import save_analysis, save_segment
from application.documents.entity_links import links_key
from application.knowledge.change_store import new_change_set
from application.projects.access import Role
from application.questions.agent_choices import asked_back, taught_term
from application.questions.agent_models import AgentTurn
from application.questions.agent_words import untrusted
from application.questions.question_intake import ClarificationReply
from application.questions.question_store import AnsweredScope
from application.questions.question_terms import proposed
from core.documents.links import DocumentLinks, Link
from core.documents.model import DocumentEntity, Evidence, Segment
from core.knowledge.edit import TermAdd
from core.knowledge.model import TermKnowledge
from core.query.firewall import EVERYTHING, DataScope
from knoria_api.agent_run import read_in_turn

from .test_document_leaks import (
    COLLECTION,
    GUIDE,
    IMPORT,
    NOW,
    SPENT,
    TABLES,
    World,
    _said,
    analysis,
    document,
    every_get,
    every_tool,
)
from .test_document_words import active, approve, document_says, edit, term, terms

# What the document says a listed vendor is, and what a model that has read it may write.
SAID = "zqx a vendor the purchasing board lists first and pays within ten days of the invoice"
WRITTEN = {
    "en": "Suppliers on the board's priority list, whose bills are settled in ten days or less",
    "ko": "구매 위원회가 가장 먼저 올리고 송장을 받은 뒤 열흘 안에 대금을 주는 거래처",
    "ja": "購買委員会が最初に掲載し、請求書から10日以内に支払う仕入先",
}
FLAG = {"table": "shop.vendor", "column": "active_flag", "values": ["Y"]}
ASKED = "How much did the board vendors sell to us?"
BOTH = [f"collection:{COLLECTION}:{IMPORT}", f"document:{GUIDE}"]


def _of_the_guide(known):
    """The knowledge, in nobody's words but the guide's."""
    said = _said(known)
    ours = ("House vendor", "Liked vendor")
    return known.model_copy(
        update={"terms": [t for t in said.terms if t.term in ours], "metrics": said.metrics}
    )


@pytest.fixture
def world(app, client, as_user, model):
    built = World(app, client, as_user, model, said=_of_the_guide)
    app.state.projects.add_member(built.project, "nora", Role.VIEWER)
    app.state.projects.set_scope(built.project, "nora", DataScope(tables=TABLES))
    built.grant("document", GUIDE, ["ivan", "nora"])
    defined = term("Listed vendor", SAID).model_copy(update={"source": f"document:{GUIDE}"})
    document_says(built, TermAdd(term=defined))
    model.spec = SPENT
    return built


def _readers(world, word: str) -> list[str]:
    return [who for who in ("alice", "ivan", "nora", "vera") if word in terms(world, who)]


def _reads_words(model, meaning: str):
    """A model that reads what a person answered into `meaning`, and answers as `model`."""

    class Reading:
        def __getattr__(self, name):
            return getattr(model, name)

        def converse(self, **request):
            offered = (request.get("toolConfig") or {}).get("tools", [])
            if "record_term" not in [t["toolSpec"]["name"] for t in offered if "toolSpec" in t]:
                return model.converse(**request)
            read = {"meaning": meaning, "refers": [FLAG]}
            use = {"toolUseId": "t1", "name": "record_term", "input": read}
            return {
                "output": {"message": {"role": "assistant", "content": [{"toolUse": use}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
                "stopReason": "tool_use",
            }

    return Reading()


@pytest.mark.parametrize("language", list(WRITTEN))
@pytest.mark.parametrize("by", ["an option picked", "an assumption kept", "an answer in words"])
def test_what_a_question_was_answered_with_is_read_by_who_reads_every_document_it_could(
    world, monkeypatch, by, language
):
    """The definitions that wait, the rules and the evidence of the documents its asker reads
    are given with a question, and which were is kept nowhere: any of them."""
    meaning = WRITTEN[language]
    read = {"meaning": meaning, "refers": [FLAG]}
    offered = [
        {"label": "First listed", "description": "on the list", **read},
        {"label": "All vendors", "description": "every vendor", "meaning": "Every vendor"},
    ]
    back = {"kind": "term", "term": "board vendors", "question": "Which are they?"}
    world.model.spec = {
        "an option picked": {"answerable": False, "clarify": {**back, "options": offered}},
        "an assumption kept": {**SPENT, "assumed_terms": [{"term": "board vendors", **read}]},
        "an answer in words": {"answerable": False, "clarify": {**back, "options": []}},
    }[by]
    asked, sent = world.ask("alice", ASKED)
    assert SAID in sent
    world.model.spec = SPENT
    if by == "an answer in words":
        reading = _reads_words(world.model, meaning)
        monkeypatch.setattr(world.app.state.question_runner, "model_client", lambda: reading)
    step, body = {
        "an option picked": ("reply", {"option": 0, "remember": True}),
        "an assumption kept": ("remember", {"assumption": 0}),
        "an answer in words": ("reply", {"text": "the listed ones", "remember": True}),
    }[by]
    kept = world.client.post(
        f"{world.root}/questions/{asked['id']}/{step}", json=body, headers=world.as_user("alice")
    )
    assert kept.status_code in (200, 202), kept.text
    [change] = world.app.state.knowledge_changes.pending(world.project)
    assert change.changes[0].term.meaning.startswith(meaning)
    assert sorted(change.read_with) == BOTH
    approve(world, change.id)
    assert _readers(world, "board vendors") == ["alice", "ivan"]
    for who in ("nora", "vera"):
        assert meaning not in world.ask(who, ASKED)[1]


def _turn(world, who: str, **more) -> AgentTurn:
    return AgentTurn(
        id="t1",
        project_id=world.project,
        user=who,
        request_id="r1",
        question=ASKED,
        model_id="m",
        created_at=NOW,
        deadline=NOW + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        knowledge_version=active(world),
        **more,
    )


@pytest.mark.parametrize(
    "had, readers",
    [
        ("the knowledge", ["alice", "ivan", "nora"]),
        ("a manual it opened", ["alice", "ivan"]),
        ("a question answered before", ["alice", "ivan"]),
    ],
)
def test_an_agents_question_back_is_read_by_who_reads_all_the_agent_had_read(world, had, readers):
    """Whatever items its options stand for."""
    more = {"conversation_id": "talk-1"}
    if had == "a manual it opened":
        more["collection_revisions"] = {COLLECTION: IMPORT}
    elif had == "a question answered before":
        more["conversation_id"] = world.ask("alice", ASKED)[0]["conversation_id"]
    options = [
        {"label": "Listed first", "description": WRITTEN["ko"], "ref": "Liked vendor"},
        {"label": "House", "description": "a vendor of ours", "ref": "House vendor"},
    ]
    refs = {"terms": [{"term": option["ref"], "meaning": "m"} for option in options]}
    given = [{"text": untrusted({"status": "completed", **refs})}]
    messages = [
        {"role": "user", "content": [{"toolResult": {"toolUseId": "u1", "content": given}}]}
    ]
    asks = {"kind": "term", "term": "board vendor", "question": "Which?", "options": options}
    asked = asked_back(asks, messages, read_in_turn(world.app.state, _turn(world, "alice", **more)))
    assert not isinstance(asked, str), asked
    clarification, choices = asked
    reply = ClarificationReply(option=0, remember=True)
    taught = taught_term(clarification, choices, reply, source="conversation:c", added_by="alice")
    kept = proposed(world.app.state.knowledge_changes, world.project, active(world), taught)
    approve(world, kept.change_id)
    assert _readers(world, "board vendor") == readers


class _Fixing:
    """A model that drafts a term from an answer, and answers as `model` whatever else."""

    def __init__(self, model, meaning: str):
        self.model = model
        self.fill = {"term": "board vendors", "meaning": meaning, "said": "added"}

    def __getattr__(self, name):
        return getattr(self.model, name)

    def converse(self, **request):
        use = {"toolUseId": "f1", "name": "record_fix", "input": self.fill}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": use}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
            "stopReason": "tool_use",
        }


@pytest.mark.parametrize("sent_back", [True, False], ids=["with what it read", "without"])
def test_a_term_drafted_from_an_answer_is_read_by_who_reads_what_its_model_had(
    world, monkeypatch, sent_back
):
    """The draft says what its model had read, and the screen sends that with it. What is sent
    without is an edit like any other: its editor's own."""
    asked, _ = world.ask("alice", ASKED)
    runner, alice = world.app.state.question_runner, world.as_user("alice")
    monkeypatch.setattr(runner, "model_client", lambda: _Fixing(world.model, WRITTEN["ko"]))
    drafted = world.client.post(
        f"{world.root}/questions/{asked['id']}/fix",
        json={"kind": "term", "note": "they are those listed", "returns_read": True},
        headers=alice,
    )
    assert drafted.status_code == 200, drafted.text
    monkeypatch.undo()
    draft = drafted.json()
    assert sorted(draft["read_with"]) == BOTH
    said = {"read_with": draft["read_with"]} if sent_back else {}
    made = world.client.post(
        f"{world.root}/knowledge/changes",
        json={"changes": draft["changes"], **said},
        headers=alice,
    )
    assert made.status_code == 201, made.text
    approve(world, made.json()["id"])
    everyone = ["alice", "ivan", "nora", "vera"]
    assert _readers(world, "board vendors") == (everyone[:2] if sent_back else everyone)


def test_a_page_that_does_not_send_back_what_was_read_is_given_the_form_to_fill(world, monkeypatch):
    """One opened before a release that keeps it: Claude's words would be saved for its
    editor's own, and shown to who was granted none of the documents they may be in."""
    asked, _ = world.ask("alice", ASKED)
    runner = world.app.state.question_runner

    def asks_none():
        raise AssertionError("no model is asked")

    monkeypatch.setattr(runner, "model_client", asks_none)
    given = world.client.post(
        f"{world.root}/questions/{asked['id']}/fix",
        json={"kind": "term", "note": "they are those listed"},
        headers=world.as_user("alice"),
    )
    assert given.status_code == 200, given.text
    empty = {"kind": "term", "changes": [], "said": "", "refused": "", "suggested": None}
    assert given.json() == {**empty, "read_with": []}


def test_a_draft_of_nothing_still_says_what_its_model_had_read(world, monkeypatch):
    """What it said may be given as the evidence of a link (AnswerFix.tsx)."""
    asked, _ = world.ask("alice", ASKED)
    empty = _Fixing(world.model, "")
    empty.fill = {"said": "nothing to add"}
    monkeypatch.setattr(world.app.state.question_runner, "model_client", lambda: empty)
    drafted = world.client.post(
        f"{world.root}/questions/{asked['id']}/fix",
        json={"kind": "term", "note": "", "returns_read": True},
        headers=world.as_user("alice"),
    )
    assert drafted.status_code == 200, drafted.text
    draft = drafted.json()
    assert (draft["changes"], draft["said"]) == ([], "nothing to add")
    assert sorted(draft["read_with"]) == BOTH


def test_why_a_document_was_linked_is_read_by_who_reads_all_of_the_data(world):
    """The model that links it is given what each item says, whichever document's words those
    are, and says why in its own. The link is its document's readers' still."""
    why, state, memo = f"the item says: {SAID}", world.app.state, "doc-memo"
    quote = "The vendor is asked first"
    named = DocumentEntity(
        id="e1",
        name="Vendor",
        concept="vendor",
        mentions=[Evidence(segment=0, start=0, end=len(quote), quote=quote)],
    )
    held = document(memo, "Memo.md").model_copy(
        update={"project_id": world.project, "segments": 1, "content_version": 1}
    )
    read = analysis(memo, ("fact", "", quote)).model_copy(
        update={"project_id": world.project, "content_version": 1, "entities": [named]}
    )
    state.documents.put(held)
    save_analysis(state.document_files, read)
    text = Segment(index=0, kind="section", text=quote)
    save_segment(state.document_files, world.project, memo, text, 1)
    judged = Link(
        entity="e1",
        kind="column",
        item="shop.vendor.active_flag",
        relation="same",
        confidence=0.95,
        why=why,
        status="accepted",
    )
    links = DocumentLinks(
        project_id=world.project,
        document_id=memo,
        analysis_version=1,
        knowledge_version=active(world),
        model="m",
        created_at=NOW,
        links=[judged],
    )
    state.document_files.put_json(links_key(world.project, memo, 1), links.model_dump_json())
    world.grant("document", memo, ["ivan"])
    world.grant("document", GUIDE, ["nora"])  # ivan reads what the item says no more
    state.project_graph.refresh(world.project)
    root = f"{world.root}/knowledge/project-graph"

    def linked(who: str) -> list[str]:
        """The label of each judged link shown around what the memo names."""
        reads = world.as_user(who)
        found = world.client.get(root, params={"query": "Vendor", "limit": 100}, headers=reads)
        around = [
            world.client.get(root, params={"node": node["id"]}, headers=reads).json()["links"]
            for node in found.json()["nodes"]
        ]
        edges = {edge["id"]: edge for links in around for edge in links}
        return [e["label"] for e in edges.values() if e["basis"].startswith("judged-")]

    assert (linked("alice"), linked("ivan"), linked("vera")) == ([why], [""], [])
    for who in ("ivan", "vera"):
        said = [*every_get(world, who).values(), *every_tool(world, who).values()]
        assert not [text for text in said if SAID in text]


def test_what_a_model_had_read_is_nobodys_to_name_where_it_is_not_known(world, monkeypatch):
    runner = world.app.state.question_runner
    asked, _ = world.ask("alice", ASKED)
    talk = (world.project, asked["conversation_id"], EVERYTHING)
    assert sorted(runner.conversation_read(*talk)) == BOTH
    # Of no answer yet, what the knowledge says of the documents alone.
    version = [active(world)]
    assert runner.read_by(world.project, [], EVERYTHING, version) == [f"document:{GUIDE}"]
    assert runner.read_by(world.project, [], EVERYTHING) == []
    # A version that is not kept, documents that are not told, or not to be read.
    assert "document:" in runner.read_by(world.project, [], EVERYTHING, [99])
    held = runner.documents
    monkeypatch.setattr(runner, "documents", None)
    assert "document:" in runner.conversation_read(*talk)

    def refused(project_id):
        raise RuntimeError("the table is throttled")

    monkeypatch.setattr(runner, "documents", refused)
    assert "document:" in runner.conversation_read(*talk)
    # More than are named beside each text.
    monkeypatch.setattr(
        runner,
        "documents",
        lambda project_id: [
            document.model_copy(update={"id": f"{document.id}-{n}", "source": None})
            for document in held(project_id)
            for n in range(40)
        ],
    )
    assert runner.conversation_read(*talk) == ["document:"]


def test_a_word_a_release_before_this_kept_of_a_conversation_is_no_readers_of_one_document(world):
    """It said nothing of what its model had read."""
    learned = TermKnowledge(
        term="board vendors",
        meaning=WRITTEN["ko"],
        source="conversation:c1",
        added_by="alice",
        added_at=NOW,
    )
    change = new_change_set(
        world.project,
        [TermAdd(term=learned)],
        title="learned",
        author="alice",
        base_version=active(world),
        origin="conversation:c1",
    )
    world.app.state.knowledge_changes.put(change)
    approve(world, change.id)
    assert _readers(world, "board vendors") == ["alice"]


def test_a_definition_that_waits_and_is_written_by_hand_instead_is_the_documents(world):
    """An editor who would word it a little otherwise than the document does."""
    waits = "zqx a vendor whose goods the harbour office weighs twice before they are paid for"
    defined = term("Weighed vendor", waits).model_copy(update={"source": f"document:{GUIDE}"})
    document_says(world, TermAdd(term=defined), wait=True)
    mine = waits.replace("harbour office", "port office")
    for word, meaning in (("Weighed twice", mine), ("Own", "those weighed by hand at our gate")):
        added = term(word, meaning).model_dump_json()
        edit(world, {"kind": "term.add", "term": json.loads(added)})
    assert _readers(world, "Weighed twice") == ["alice", "ivan", "nora"]
    assert _readers(world, "Own") == ["alice", "ivan", "nora", "vera"]


def test_a_documents_sentence_taken_out_of_the_knowledge_and_written_again_is_the_documents(world):
    """Letter by letter, on whatever item; what it never said is its writer's."""
    edit(world, {"kind": "term.remove", "term": "Listed vendor"})
    again = {"kind": "term.add", "term": json.loads(term("Fast lane", SAID).model_dump_json())}
    edit(world, again)
    assert _readers(world, "Fast lane") == ["alice", "ivan", "nora"]
    own = "those our driver passes on the way to the harbour each morning"
    edit(world, {"kind": "term.add", "term": json.loads(term("Early", own).model_dump_json())})
    assert _readers(world, "Early") == ["alice", "ivan", "nora", "vera"]
