import asyncio
import json
from datetime import UTC, datetime

import pytest
from strands.models import Model

from application.artifacts import InMemoryArtifactStore
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
)
from application.knowledge.change_store import InMemoryChangeRepository, new_change_set
from application.knowledge.chat_store import InMemoryChatRepository, load_transcript
from application.projects.repository import InMemoryProjectRepository, Project
from application.questions.answer_scope import QuestionReads, relations
from application.questions.question_store import InMemoryQuestionRepository, Question
from core.documents.model import Document, DocumentAnalysis
from core.knowledge.edit import TermAdd
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.steward import Check
from core.query.firewall import EVERYTHING
from knoria_steward.conversation import Services, turn

NOW = datetime(2026, 9, 24, 10, tzinfo=UTC)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=NOW,
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id="dw.sales",
            source_id="s",
            database="dw",
            name="sales",
            role="event",
            columns=[ColumnKnowledge(name="guid", type="string", role="identifier")],
        )
    ],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


def term(word: str, by: str = "bob") -> TermAdd:
    return TermAdd(
        term=TermKnowledge(
            term=word,
            meaning=f"{word}의 뜻",
            refers=[{"table": "dw.sales"}],
            source="document:d1",
            added_by=by,
            added_at=NOW,
        )
    )


class Scripted(Model):
    """A model that says the given things, one reply per call: text, or a tool use."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen: list[list] = []

    def update_config(self, **config):
        pass

    def get_config(self):
        return {}

    async def structured_output(self, *args, **kwargs):
        raise NotImplementedError
        yield

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.seen.append([m["role"] for m in messages])
        reply = self.replies.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if isinstance(reply, str):
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": reply}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            return
        name, given, use_id = reply
        yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": use_id, "name": name}}}}
        yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(given)}}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use"}}


@pytest.fixture
def services():
    projects = InMemoryProjectRepository()
    projects.create(Project("p", "p", "", NOW, NOW), "alice")
    documents = InMemoryDocumentRepository()
    documents.put(
        Document(
            id="d1",
            project_id="p",
            name="memo.md",
            media_type="text/markdown",
            uploaded_by="alice",
            uploaded_at=NOW,
            status="analyzed",
            summary="운영 계획",
        )
    )
    measured: list = []

    def measurer(project_id, user):
        def run(request):
            measured.append((project_id, user, request))
            return Check(label=request.measures[0].label, columns=["n"], rows=[["7"]])

        return run

    found = Services(
        projects=projects,
        chats=InMemoryChatRepository(),
        changes=InMemoryChangeRepository(),
        documents=documents,
        questions=InMemoryQuestionRepository(),
        artifacts=InMemoryArtifactStore(),
        files=InMemoryDocumentFiles(),
        snapshot=lambda project_id, user: SNAPSHOT,
        read_by=lambda project_id, turns, scope, versions: [],
        relations=lambda project_id: QuestionReads(
            relations(SNAPSHOT), dict, lambda version, scope: False
        ),
        measurer=measurer,
        model_id="m",
        region="ap-northeast-2",
    )
    found.measured = measured
    return found


def talk(services, payload, user="alice"):
    async def run():
        return [event async for event in turn(services, user, payload)]

    return asyncio.run(run())


def test_a_turn_about_a_document_sees_what_waits_and_proposes_combining_it(services):
    first = new_change_set("p", [term("결제건")], title="문서", author="bob", base_version=3)
    second = new_change_set("p", [term("결제 건")], title="문서", author="bob", base_version=3)
    for change in (first, second):
        services.changes.put(change.model_copy(update={"origin": "document:d1"}))
    services.model = Scripted(
        ("pending_changes", {"origin": "document:d1"}, "t1"),
        ("measure", {"measures": [{"metric": "dw.sales.rows", "label": "건수"}]}, "t2"),
        (
            "propose",
            {"summary": "같은 용어 둘을 하나로", "applies": [second.id], "replaces": [first.id]},
            "t3",
        ),
        "같은 뜻의 대기 변경 둘을 하나로 묶었습니다. 반영할까요?",
    )
    events = talk(
        services,
        {
            "project_id": "p",
            "message": "이 문서 제안 정리해 줘",
            "about": {"kind": "document", "id": "d1"},
        },
    )
    kinds = [e["type"] for e in events]
    assert kinds[0] == "chat" and kinds[-1] == "done"
    assert [e["name"] for e in events if e["type"] == "tool"] == [
        "pending_changes",
        "measure",
        "propose",
    ]
    assert [e["check"]["rows"] for e in events if e["type"] == "check"] == [[["7"]]]
    assert "".join(e["text"] for e in events if e["type"] == "text").endswith("반영할까요?")

    chat = events[-1]["chat"]
    assert (chat["status"], chat["about"]["title"]) == ("idle", "memo.md")
    reply = chat["messages"][-1]
    assert reply["proposal"]["applies"] == [second.id]
    assert reply["proposal"]["replaces"] == [first.id]
    # The measurement ran for this person in this project.
    assert services.measured[0][:2] == ("p", "alice")
    # The steward was told what the conversation is about, and continues from it.
    stored = services.chats.get("p", chat["id"])
    transcript = load_transcript(services.artifacts, stored)
    assert "memo.md" in transcript[0]["content"][0]["text"]
    assert [m["role"] for m in transcript][-1] == "assistant"


def test_a_proposal_naming_what_does_not_wait_goes_back_to_the_model(services):
    services.model = Scripted(
        ("propose", {"summary": "없는 것", "applies": ["change-gone"]}, "t1"),
        "그 변경은 이미 처리되었네요.",
    )
    events = talk(services, {"project_id": "p", "message": "반영해 줘"})
    chat = events[-1]["chat"]
    assert chat["messages"][-1]["proposal"] is None
    stored = services.chats.get("p", chat["id"])
    result = load_transcript(services.artifacts, stored)[2]["content"][0]["toolResult"]
    assert "기다리는 변경이 아닙니다" in json.dumps(result, ensure_ascii=False)


def test_only_members_talk_and_a_conversation_is_its_starters(services):
    [refused] = talk(services, {"project_id": "p", "message": "안녕"}, user="mallory")
    assert (refused["type"], refused["status"]) == ("error", 404)
    services.model = Scripted("안녕하세요")
    chat = talk(services, {"project_id": "p", "message": "안녕"})[-1]["chat"]
    services.projects.add_member("p", "bob", services.projects.role_of("p", "alice"))
    [other] = talk(services, {"project_id": "p", "message": "이어서", "chat_id": chat["id"]}, "bob")
    assert (other["type"], other["status"]) == ("error", 404)


def test_a_silent_stretch_of_a_turn_is_filled_with_heartbeats():
    from knoria_api.streaming import beating

    async def slow():
        yield {"data": "a"}
        await asyncio.sleep(0.05)
        yield {"data": "b"}

    async def run():
        return [e async for e in beating(slow(), 0.01)]

    events = asyncio.run(run())
    assert events[0] == {"data": "a"} and events[-1] == {"data": "b"}
    assert None in events


def test_the_steward_reads_a_documents_analysis_where_documents_are_kept_and_asks_to_decide(
    services,
):
    document = services.documents.get("p", "d1")
    services.documents.put(document.model_copy(update={"analysis_version": 2}))
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=2,
        created_at=NOW,
        model="m",
        prompt_version="x",
        summary="신규 캐릭터 출시",
    )
    save_analysis(services.files, analysis)
    question = {
        "question": "캐릭터와 게임의 관계 이름을 무엇으로 통일할까요?",
        "header": "관계 이름",
        "options": [
            {"label": "released_in", "description": "출시된다"},
            {"label": "belongs_to_game", "description": "게임에 속한다"},
        ],
    }
    services.model = Scripted(
        ("look_up", {"kind": "document", "id": "d1"}, "t1"),
        ("ask", {"questions": [question]}, "t2"),
        "두 문서가 같은 관계를 다른 이름으로 제안했습니다.",
    )
    events = talk(services, {"project_id": "p", "message": "캐릭터 제안 있어?"})
    chat = events[-1]["chat"]
    stored = services.chats.get("p", chat["id"])
    read = load_transcript(services.artifacts, stored)[2]["content"][0]["toolResult"]
    assert "신규 캐릭터 출시" in json.dumps(read, ensure_ascii=False)
    [asked] = chat["messages"][-1]["questions"]
    assert [o["label"] for o in asked["options"]] == ["released_in", "belongs_to_game"]


def test_a_conversation_about_a_concept_starts_from_what_is_known_of_it(services):
    from core.knowledge.model import Concept

    snapshot = SNAPSHOT.model_copy(update={"concepts": [Concept(name="character", label="캐릭터")]})
    services.snapshot = lambda project_id, user: snapshot
    services.model = Scripted("캐릭터는 두 테이블에 묶여 있습니다.")
    events = talk(
        services,
        {"project_id": "p", "message": "넓혀 줘", "about": {"kind": "concept", "id": "character"}},
    )
    chat = events[-1]["chat"]
    assert chat["about"] == {"kind": "concept", "id": "character", "title": "캐릭터"}
    stored = services.chats.get("p", chat["id"])
    assert "개념 '캐릭터'" in load_transcript(services.artifacts, stored)[0]["content"][0]["text"]


def test_a_member_kept_to_part_of_the_data_is_shown_no_documents_or_waiting_changes(services):
    from application.projects.access import Role
    from core.query.firewall import DataScope
    from knoria_steward.desk import Desk

    waiting = new_change_set("p", [term("결제건")], title="문서", author="bob", base_version=3)
    services.changes.put(waiting.model_copy(update={"origin": "document:d1"}))

    def desk(whole):
        return Desk(
            project_id="p",
            user="vera",
            snapshot=SNAPSHOT,
            changes=services.changes,
            documents=services.documents,
            artifacts=services.artifacts,
            files=services.files,
            measurer=services.measurer("p", "vera"),
            whole=whole,
        )

    everything = desk(True)
    assert everything.find_documents()["total"] == 1
    assert len(everything.pending_changes()["pending"]) == 1
    part = desk(False)
    assert "error" in part.find_documents() and "error" in part._document("d1")
    assert part.pending_changes() == {"pending": []}

    # In a turn, the steward's desk is set by the member's scope.
    services.projects.add_member("p", "vera", Role.VIEWER)
    services.projects.set_scope("p", "vera", DataScope(tables=frozenset({"dw.sales"})))
    services.model = Scripted(("find_documents", {}, "t1"), "볼 수 있는 문서가 없습니다.")
    events = talk(services, {"project_id": "p", "message": "문서 보여 줘"}, user="vera")
    assert events[-1]["type"] == "done"


def test_a_member_kept_to_part_of_the_data_opens_no_conversation_about_a_document(services):
    from application.projects.access import Role
    from core.query.firewall import DataScope

    services.projects.add_member("p", "vera", Role.VIEWER)
    services.projects.set_scope("p", "vera", DataScope(tables=frozenset({"dw.sales"})))
    services.model = Scripted("무엇을 도와드릴까요?")
    payload = {"project_id": "p", "message": "이 문서", "about": {"kind": "document", "id": "d1"}}
    [refused] = talk(services, payload, user="vera")
    assert (refused["type"], refused["status"]) == ("error", 403)
    assert "d1" not in str(refused) and not services.chats.list("p", "vera")


def test_each_step_of_a_turn_reads_what_came_before_from_the_cache(monkeypatch):
    """A turn is several model calls (each tool's result goes back): the conversation so
    far is cached, not billed again in full at each step. The knowledge is cached by the
    system prompt's own cache point."""
    from datetime import date

    from knoria_steward import agent as steward

    monkeypatch.setattr(steward, "context_of", lambda snapshot, today, language: [{"text": "k"}])
    monkeypatch.setattr(steward, "tools_for", lambda desk, source: [])
    made = steward.steward_agent(
        type("Desk", (), {"snapshot": None})(),
        model_id="global.anthropic.claude-sonnet-5-5",
        region="ap-northeast-2",
        today=date(2026, 9, 30),
        source="",
        messages=[],
    )
    assert made.model.config["cache_config"].strategy == "auto"


def test_what_a_turn_cost_is_said_as_a_question_s_is(services, monkeypatch):
    """One line of the Knoria metrics a turn (cost_metrics), by Engine steward and the
    steward's model: its tokens across every model call of the turn, the cache written
    and read included."""
    from application.questions import cost_metrics

    said = []
    monkeypatch.setattr(
        cost_metrics,
        "spent",
        lambda tokens, model_id, engine: said.append((engine, model_id, tokens)),
    )
    services.model = Scripted("안녕하세요")

    talk(services, {"project_id": "p", "message": "안녕"})

    [(engine, model_id, tokens)] = said
    assert (engine, model_id) == ("steward", services.model_id)
    assert set(tokens) == {"input", "cached", "written", "output"}


def test_a_conversation_about_an_answer_its_asker_may_no_longer_read_opens_on_the_question(
    services,
):
    """The steward is told of the answer as its asker may see it now (answer_scope): one
    that read a table their scope no longer covers is the question alone, never its rows."""
    from application.projects.access import Role
    from application.questions.question_store import Question
    from core.query.answer import Answer
    from core.query.firewall import DataScope

    services.projects.add_member("p", "vera", Role.VIEWER)
    services.projects.set_scope("p", "vera", DataScope(tables=frozenset({"dw.sales"})))
    services.questions.put(
        Question(
            id="question-1",
            project_id="p",
            question="매출 합계",
            asked_by="vera",
            asked_at=NOW,
            status="answered",
            answer=Answer(
                question="매출 합계",
                status="answered",
                sql="SELECT sum(amount) AS n FROM dw.sales",
                columns=["n"],
                rows=[["424242"]],
                knowledge_version=3,
                document_definitions={},
            ),
        )
    )

    def opening():
        services.model = Scripted("이 답을 봅시다.")
        payload = {
            "project_id": "p",
            "message": "이 답",
            "about": {"kind": "question", "id": "question-1"},
        }
        chat = talk(services, payload, user="vera")[-1]["chat"]
        stored = services.chats.get("p", chat["id"])
        return load_transcript(services.artifacts, stored)[0]["content"][0]["text"]

    assert "424242" in opening()  # within the scope it was asked in
    services.projects.set_scope("p", "vera", DataScope(tables=frozenset()))
    said = opening()
    assert "매출 합계" in said and "424242" not in said and "dw.sales" not in said


def test_each_steward_turn_uses_selected_language_instead_of_conversation_history(services):
    class LanguageModel(Scripted):
        def __init__(self):
            super().__init__("English reply", "日本語の返答")
            self.systems = []

        async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
            self.systems.append(system_prompt)
            async for event in super().stream(messages, tool_specs, system_prompt, **kwargs):
                yield event

    services.model = LanguageModel()
    events = talk(services, {"project_id": "p", "message": "こんにちは", "response_language": "en"})
    chat = next(event["chat"] for event in events if event["type"] == "done")
    talk(
        services,
        {"project_id": "p", "message": "Next", "chat_id": chat["id"], "response_language": "ja"},
    )
    assert "selected English as the interface language" in str(services.model.systems[0])
    assert "selected Japanese as the interface language" in str(services.model.systems[1])


def _kept_to_part(services, granted: set[str], user: str = "vera") -> None:
    """`user` a viewer of one table, granted those of the documents that `granted` holds when
    they are asked for."""
    from application.projects.access import Role
    from core.query.firewall import DataScope

    services.projects.add_member("p", user, Role.VIEWER)
    services.projects.set_scope("p", user, DataScope(tables=frozenset({"dw.sales"})))
    services.projects.granted_documents = lambda project_id, sub: (frozenset(granted), {})


def test_a_conversation_is_not_gone_on_with_by_who_reads_less_than_it_was_answered_with(services):
    """All of it is sent to the model again with the next message: while its person reads what
    they did, and no longer."""
    granted = {"document:d1"}
    _kept_to_part(services, granted)
    services.model = Scripted("first", "second", "third")
    chat = talk(services, {"project_id": "p", "message": "hello"}, user="vera")[-1]["chat"]
    assert "answered_within" not in chat
    held = services.chats.get("p", chat["id"])
    assert held.answered_within.documents == ["document:d1"]
    again = {"project_id": "p", "message": "and then", "chat_id": chat["id"]}
    assert talk(services, again, user="vera")[-1]["type"] == "done"
    granted.clear()
    [refused] = talk(services, again, user="vera")
    assert (refused["type"], refused["status"]) == ("error", 404)
    assert len(services.model.replies) == 1
    granted.add("document:d1")
    assert talk(services, again, user="vera")[-1]["type"] == "done"
    # One kept before what its person could read was, to a person of part of the data.
    services.chats.put(
        services.chats.get("p", chat["id"]).model_copy(update={"answered_within": None})
    )
    [refused] = talk(services, again, user="vera")
    assert refused["status"] == 404


def test_a_turn_during_which_its_person_was_given_or_lost_a_document_is_nobodys_kept_to_part(
    services,
):
    """Each of its reads was held to the scope of its own moment: which it was answered with
    is not known."""
    granted = {"document:d1"}
    _kept_to_part(services, granted)

    class Losing(Scripted):
        async def stream(self, *args, **kwargs):
            granted.clear()
            async for event in super().stream(*args, **kwargs):
                yield event

    services.model = Losing("said")
    chat = talk(services, {"project_id": "p", "message": "hello"}, user="vera")[-1]["chat"]
    assert services.chats.get("p", chat["id"]).answered_within is None
    # Its person, of all of the data, goes on with theirs whatever happened meanwhile.
    services.model = Scripted("one", "two")
    mine = talk(services, {"project_id": "p", "message": "hello"})[-1]["chat"]
    services.chats.put(
        services.chats.get("p", mine["id"]).model_copy(update={"answered_within": None})
    )
    again = {"project_id": "p", "message": "and then", "chat_id": mine["id"]}
    assert talk(services, again)[-1]["type"] == "done"


def test_a_reply_keeps_what_its_turn_read_of_the_documents(services):
    """Shown by a list, looked at, named by a change that waits, or what the conversation is
    about: what it says and proposes after may be in their words."""
    waiting = new_change_set(
        "p",
        [term("결제건")],
        title="문서",
        author="bob",
        base_version=3,
        evidence_by_change={0: ["document:d2#analysis-1/segment-0"]},
    )
    services.changes.put(waiting.model_copy(update={"origin": "collection:manuals:import-1"}))
    said = "말했습니다."
    for replies, about, read in (
        ((said,), None, []),
        ((("find_documents", {}, "t1"), said), None, ["document:d1"]),
        ((said,), {"kind": "document", "id": "d1"}, ["document:d1"]),
        ((("pending_changes", {}, "t1"), said), None, ["document:d2"]),
    ):
        services.model = Scripted(*replies)
        payload = {"project_id": "p", "message": "보여 줘"} | ({"about": about} if about else {})
        chat = talk(services, payload)[-1]["chat"]
        kept = services.chats.get("p", chat["id"])
        assert kept.messages[-1].read_with == read, replies
        # What a later turn says of it is said after reading them too.
        services.model = Scripted(said)
        talk(services, {"project_id": "p", "message": "더", "chat_id": chat["id"]})
        kept = services.chats.get("p", chat["id"])
        assert kept.messages[-1].read_with == [] and kept.read_with(3) == read


def test_a_turn_had_read_all_that_the_knowledge_says_of_the_documents(services):
    """Its model is given the whole of it, looked up or not: what it proposes may be in any of
    those words, said otherwise or in another language. A word kept of a conversation says
    itself what it was kept with, and the answer a conversation is about what it was made
    with."""
    taught = TermKnowledge(
        term="우대 거래처",
        meaning="위원회가 먼저 올린 거래처",
        source="conversation:c1",
        added_by="alice",
        added_at=NOW,
        documents=["d5"],
    )
    snapshot = SNAPSHOT.model_copy(update={"terms": [taught]})
    services.snapshot = lambda project_id, user: snapshot
    services.questions.put(
        Question(
            id="q1",
            project_id="p",
            question="매출은?",
            asked_by="alice",
            asked_at=NOW,
            status="answered",
        )
    )
    asked = []

    def read_by(project_id, turns, scope, versions):
        asked.append((project_id, [turn.id for turn in turns], scope, list(versions)))
        return ["document:d2"] if versions else ["document:d7"]

    services.read_by = read_by
    knowledge = ("p", [], EVERYTHING, [3])
    for steps, about, read, asked_of in (
        ([], None, ["document:d2", "document:d5"], [knowledge]),
        (
            [("look_up", {"kind": "table", "id": "dw.sales"}, "t1")],
            None,
            ["document:d2", "document:d5"],
            [knowledge],
        ),
        (
            [("find_documents", {}, "t1")],
            None,
            ["document:d1", "document:d2", "document:d5"],
            [knowledge],
        ),
        (
            [],
            {"kind": "question", "id": "q1"},
            ["document:d2", "document:d5", "document:d7"],
            [knowledge, ("p", ["q1"], EVERYTHING, [])],
        ),
    ):
        asked.clear()
        services.model = Scripted(*steps, "말했습니다.")
        payload = {"project_id": "p", "message": "정리해 줘"} | ({"about": about} if about else {})
        chat = talk(services, payload)[-1]["chat"]
        assert chat["status"] == "idle", chat["error"]
        assert services.chats.get("p", chat["id"]).messages[-1].read_with == read
        assert sorted(asked, key=str) == sorted(asked_of, key=str)


def test_what_a_turn_wrote_where_nothing_tells_whose_the_words_it_read_are_is_no_readers(services):
    services.read_by = lambda project_id, turns, scope, versions: ["document:"]
    services.model = Scripted("말했습니다.")
    chat = talk(services, {"project_id": "p", "message": "정리해 줘"})[-1]["chat"]
    assert services.chats.get("p", chat["id"]).messages[-1].read_with == ["document:"]
    # More documents than are named beside each message are one nobody can name as well.
    services.read_by = lambda project_id, turns, scope, versions: [
        f"document:n{number}" for number in range(65)
    ]
    services.model = Scripted("말했습니다.")
    chat = talk(services, {"project_id": "p", "message": "정리해 줘"})[-1]["chat"]
    assert services.chats.get("p", chat["id"]).messages[-1].read_with == ["document:"]
