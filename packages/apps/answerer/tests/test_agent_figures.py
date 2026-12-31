"""Through the whole turn (the answerer, the shared tools, the question engine): an agent's
words are held to the rows it was given, by this turn or an earlier one of the conversation."""

import json
from itertools import count
from types import SimpleNamespace

import pytest

from application.questions import agent_loop
from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentLimits
from core.analysis.athena import QueryResult
from packages.apps.answerer.tests.test_agent import (
    SALES,
    create,
    run,
    tool,
)
from packages.apps.answerer.tests.test_agent import Model as Written
from packages.apps.answerer.tests.test_document_streaming import SectionModel, snapshots
from packages.apps.answerer.tests.test_source_answer_continuity import document

BY_USER = {
    "answerable": True,
    "dimensions": [{"table": "game_dw.sales_txn", "column": "guid", "label": "User"}],
    "measures": [{"metric": SALES, "label": "결제 건수"}],
}
# In no order of theirs: U12 paid most often, U03 second.
ROWS = [["U07", "31"], ["U03", "88"], ["U12", "90"], ["U05", "12"], ["U09", "40"], ["U21", "12"]]
WRONG = "결제가 가장 많은 사용자는 U03이며 88건입니다."
RIGHT = "결제가 가장 많은 사용자는 U12이며 90건입니다."


class Model(Written):
    """As the product's: it can be made to answer by one named tool."""

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        assert forced in (None, "record_sentences")
        return await super().complete(model_id, messages, tools, output_tokens)


def mended(text: str) -> ModelReply:
    reply = tool("record_sentences", {"sentences": [{"number": 1, "text": text, "arithmetic": ""}]})
    return ModelReply(reply.content, input_tokens=5, output_tokens=7)


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    return app.state.agent_service


@pytest.fixture
def by_user(model, source_queries):
    model.spec = BY_USER
    source_queries.result = QueryResult(
        ["User", "결제 건수"], ROWS, 10, types=("varchar", "bigint")
    )


@pytest.fixture
def answered(app, client, as_user, connected, by_user, enabled):
    """A turn whose words called the second highest the highest, and its model."""
    receipt = create(client, as_user, connected, question="사용자별 결제 건수")
    model = Model(
        tool("ask", {"question": "사용자별 결제 건수"}),
        ModelReply(
            [{"text": f"사용자는 6명입니다.\n\n- {WRONG}"}], input_tokens=20, output_tokens=10
        ),
        mended(RIGHT),
    )
    events = run(app, model, connected, receipt["turn"]["id"])
    assert events[-1]["type"] == "done"
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed", turn.error
    return turn, model, events


def followed(client, as_user, connected, turn, question):
    return create(
        client,
        as_user,
        connected,
        nonce="a-follow-up-question",
        conversation_id=turn.conversation_id,
        question=question,
    )["turn"]["id"]


def test_the_words_shown_are_the_right_ones_and_the_wrong_ones_never_are(answered):
    turn, model, events = answered
    said = events[-2]["question"]["answer"]["message"]
    assert said == turn.text == f"사용자는 6명입니다.\n\n- {RIGHT}"
    assert "U03" not in json.dumps(
        [e["turn"].get("draft") for e in events if "turn" in e], ensure_ascii=False
    )
    # One short call more, counted with the turn's, asked by one tool of that sentence alone.
    assert (turn.model_calls, turn.input_tokens, turn.output_tokens) == (3, 25, 17)
    review = model.requests[-1]
    assert [t["toolSpec"]["name"] for t in review["tools"]] == ["record_sentences"]
    (message,) = review["messages"]
    assert WRONG in message["content"][0]["text"] and '"highest_row": "U12"' in str(message)


def test_an_answer_written_by_the_last_call_of_a_turn_is_asked_about_once_all_the_same(
    app, client, as_user, connected, by_user, enabled, monkeypatch
):
    """Left out unasked, the right lines of an answer went with the doubted ones and it said
    "all nine" of five (2026-12-31)."""
    monkeypatch.setattr(enabled, "limits", AgentLimits(model_calls=2))
    receipt = create(client, as_user, connected, question="사용자별 결제 건수")
    model = Model(
        tool("ask", {"question": "사용자별 결제 건수"}),
        ModelReply([{"text": f"사용자는 6명입니다.\n\n- {WRONG}"}]),
        mended(RIGHT),
    )
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed", turn.error
    assert (turn.model_calls, len(model.requests)) == (3, 3)
    assert turn.text == f"사용자는 6명입니다.\n\n- {RIGHT}"


def test_a_wrong_sentence_is_not_seen_while_it_is_written_and_the_rest_is(
    app, client, as_user, connected, by_user, enabled, monkeypatch
):
    # Every piece is shown as it comes: the clock the drafts are paced by moves on at once.
    monkeypatch.setattr(agent_loop, "time", SimpleNamespace(monotonic=count().__next__))
    receipt = create(client, as_user, connected, question="사용자별 결제 건수")
    drafts = []

    class Streaming(Model):
        async def stream(self, model_id, messages, tools, output_tokens, on_text):
            reply = await self.complete(model_id, messages, tools, output_tokens)
            for block in reply.content:
                for word in block.get("text", "").split(" "):
                    await on_text(f"{word} ")
                    kept = enabled.get(connected, receipt["turn"]["id"], "alice")
                    drafts.append(kept.draft.strip())
            return reply

    said = f"사용자는 6명입니다.\n\n- {WRONG}\n- 모두 결제한 적이 있습니다."
    model = Streaming(
        tool("ask", {"question": "사용자별 결제 건수"}), ModelReply([{"text": said}]), mended(RIGHT)
    )
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.text == said.replace(WRONG, RIGHT)
    assert "사용자는 6명입니다." in drafts and not any("U03" in draft for draft in drafts)
    assert drafts[-1] == "사용자는 6명입니다.\n\n- 모두 결제한 적이 있습니다."


def test_a_follow_up_is_given_the_result_and_held_to_it_when_it_says_the_same_again(
    app,
    client,
    as_user,
    connected,
    enabled,
    answered,
):
    turn, _, _ = answered
    (data,) = turn.question_ids
    id = followed(client, as_user, connected, turn, "마지막 설명에 오류가 있습니다.")
    model = Model(ModelReply([{"text": f"다시 확인했습니다. {WRONG}"}]), mended(RIGHT))
    run(app, model, connected, id)
    after = enabled.get(connected, id, "alice")
    assert after.text == f"다시 확인했습니다. {RIGHT}"
    assert after.earlier_results == {data: turn.knowledge_version} and not after.question_ids
    said = model.requests[0]["messages"][0]["content"][1]["text"]
    (earlier,) = json.loads(said.split("\n")[1])["earlier_conversation"]
    (result,) = earlier["results"]
    assert result["question_id"] == data and result["total_rows"] == 6
    (facts,) = result["column_extremes"]
    assert (facts["highest_row"], facts["highest"]) == ("U12", "90")
    assert facts["lowest_tied"] == {"rows": 2, "named": ["U05", "U21"]}
    # The rows are few enough to be read there; what was asked of the engine is not a message.
    assert result["rows"] == ROWS and "definitions_changed_since" not in result


def test_a_result_that_cannot_be_read_again_loses_no_answer(
    app, client, as_user, connected, enabled, answered, monkeypatch
):
    turn, _, _ = answered
    (data,) = turn.question_ids
    id = followed(client, as_user, connected, turn, "다시 말해줘")
    get = enabled.questions.get

    def down(project, question):
        if question == data:
            raise OSError("the store is away")
        return get(project, question)

    monkeypatch.setattr(enabled.questions, "get", down)
    run(app, Model(ModelReply([{"text": RIGHT}])), connected, id)
    after = enabled.get(connected, id, "alice")
    assert (after.status, after.text) == ("completed", RIGHT)


def test_an_earlier_result_is_read_again_by_its_id_and_no_other_is(
    app,
    client,
    as_user,
    connected,
    enabled,
    answered,
):
    turn, _, _ = answered
    (data,) = turn.question_ids
    id = followed(client, as_user, connected, turn, "U03은 몇 위였어?")
    model = Model(
        tool("get_question", {"question_id": data}, "again"),
        tool("get_question", {"question_id": "question-of-another"}, "other"),
        ModelReply([{"text": "U03은 88건으로 2위입니다."}]),
    )
    run(app, model, connected, id)
    after = enabled.get(connected, id, "alice")
    assert after.status == "completed" and after.text == "U03은 88건으로 2위입니다."
    results = [
        block["toolResult"]
        for message in model.requests[-1]["messages"]
        for block in message["content"]
        if "toolResult" in block
    ]
    assert [r["status"] for r in results] == ["success", "error"]
    assert '["U12", "90"]' in results[0]["content"][0]["text"]
    # No question was asked of the data again, and no figure of the reply was in doubt.
    assert after.question_ids == [] and after.model_calls == 3


def test_a_follow_up_cites_the_result_it_was_given_without_reading_it_again(
    app, client, as_user, connected, enabled, answered
):
    """Told to read an earlier result where it is given, it cited it, was refused for not
    having read it, read it again and wrote the same answer: two responses more."""
    turn, _, _ = answered
    (data,) = turn.question_ids
    id = followed(client, as_user, connected, turn, "그래서 누가 가장 많이 결제했어?")
    model = Model(
        tool("compose_answer", {"sections": [{"text": WRONG, "references": [data]}]}),
        mended(RIGHT),
    )
    run(app, model, connected, id)
    after = enabled.get(connected, id, "alice")
    assert after.status == "completed", after.error
    assert [c.name for c in after.calls] == ["compose_answer"] and not after.question_ids
    ((said,), (cited,)) = after.answer_sections, after.answer_sections[0]["references"]
    # Its words are held to that result all the same, as this turn's own are.
    assert said["text"] == RIGHT and after.text == f"**계산 결과**\n{RIGHT}"
    assert (said["kinds"], cited["id"]) == (["calculation"], data)
    assert cited["knowledge_version"] == turn.knowledge_version and after.model_calls == 2


def test_an_earlier_result_cited_beside_this_turn_s_own_is_held_to_as_well(
    app, client, as_user, connected, enabled, answered, source_queries
):
    turn, _, _ = answered
    (data,) = turn.question_ids
    source_queries.result = QueryResult(
        ["User", "결제 건수"], [["U77", "5"]], 10, types=("varchar", "bigint")
    )
    id = followed(client, as_user, connected, turn, "다른 기간은 어때?")
    sections = [
        {"text": "그 기간에는 U77이 5건을 결제했습니다.", "references": ["{own}"]},
        {"text": WRONG, "references": [data]},
    ]

    class Comparing(Model):
        """Cites the result its own question gave by the ID it came with."""

        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            reply = await super().complete(model_id, messages, tools, output_tokens, forced=forced)
            use = reply.content[0].get("toolUse", {})
            if use.get("name") == "compose_answer":
                own = enabled.get(connected, id, "alice").question_ids[0]
                use["input"] = json.loads(json.dumps(use["input"]).replace("{own}", own))
            return reply

    model = Comparing(
        tool("ask", {"question": "사용자별 결제 건수"}, "again"),
        tool("compose_answer", {"sections": sections}, "compose"),
        mended(RIGHT),
    )
    run(app, model, connected, id)
    after = enabled.get(connected, id, "alice")
    assert after.status == "completed", after.error
    assert [s["text"] for s in after.answer_sections] == [sections[0]["text"], RIGHT]


@pytest.mark.parametrize(("said", "ended"), [(RIGHT, "completed"), (WRONG, "failed")])
def test_a_section_shown_as_it_is_written_cites_an_earlier_result_it_says_right(
    app, client, as_user, connected, enabled, answered, said, ended
):
    """An answer from documents is shown section by section, and nothing puts one right
    after: one that says an earlier result wrong is never shown. Citing that result ended
    the whole turn until 2026-12-31, however right the words."""
    turn, _, _ = answered
    (data,) = turn.question_ids
    app.state.document_chat = True
    doc = document(app, connected)
    id = followed(client, as_user, connected, turn, "가격은 얼마고, 누가 가장 많이 결제했어?")
    model = SectionModel(doc.id)
    model.sections[1] = {"text": said, "references": [data]}
    events = run(app, model, connected, id)
    last = snapshots(events)[-1]
    assert last["status"] == ended, last.get("error")
    shown = [s["kinds"] for s in last["published_sections"]]
    assert shown == ([["source"], ["calculation"]] if ended == "completed" else [])
    assert WRONG not in json.dumps(snapshots(events), ensure_ascii=False)
    after = enabled.get(connected, id, "alice")
    assert [c.name for c in after.calls][:2] == ["get_document_evidence", "begin_answer"]
    assert not after.question_ids and after.first_result_at is not None
