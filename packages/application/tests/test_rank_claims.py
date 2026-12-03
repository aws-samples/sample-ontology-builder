"""An answer's highest and lowest, checked by code against the engine's rows (2026-12-03:
81 traders' averages, "highest: TR81713, 0.6071" while TR52729 held 0.6540)."""

import json

from application.questions.rank_claims import false_claims, tables

ROWS = [["TR27625", 0.0056, "Below"], ["TR81713", 0.6071, "Above"], ["TR52729", 0.654, "Above"]]
RESULT = {"columns": ["trader", "avg_omi", "flag"], "rows": ROWS}


def test_a_highest_the_rows_do_not_hold_is_found():
    said = "- **평균 OMI 최고:** TR81713, 0.6071\n- **평균 OMI 최저:** TR27625, 0.0056"
    [wrong] = false_claims(said, tables([RESULT]))
    assert (wrong["column"], wrong["said"], wrong["highest"]) == ("avg_omi", "0.6071", "0.654")
    assert "TR52729" in wrong["row"]


def test_a_true_extreme_as_rounded_and_other_sentences_are_left_alone():
    results = tables([RESULT])
    assert false_claims("The highest average is TR52729 at 0.65.", results) == []
    assert false_claims("最も低いのは 0.0056 です。", results) == []
    # No highest said; a number in no column; one said between two extremes.
    assert false_claims("TR81713 averages 0.6071.", results) == []
    assert false_claims("The highest is 9.9.", results) == []
    assert false_claims("From the lowest 0.0056 to the highest 0.654.", results) == []


def test_results_are_read_however_the_turn_holds_them():
    message = {
        "role": "user",
        "content": [{"toolResult": {"content": [{"text": json.dumps(RESULT)}]}}],
    }
    [(columns, rows)] = tables([message])
    assert columns == ["trader", "avg_omi", "flag"] and len(rows) == 3


def test_an_answer_naming_a_wrong_highest_is_sent_back_once_to_be_written_again():
    import asyncio
    from datetime import UTC, datetime, timedelta

    from application.questions.agent_loop import AgentLoop
    from application.questions.agent_models import AgentLimits, AgentTurn
    from application.questions.question_store import AnsweredScope
    from core.query.firewall import EVERYTHING

    now = datetime.now(UTC)
    turn = AgentTurn(
        id="t", project_id="p", user="owner", request_id="request-00000001",
        conversation_id="c", question="q", model_id="fake", created_at=now,
        deadline=now + timedelta(minutes=5), scope=AnsweredScope.of(EVERYTHING),
        status="running", limits=AgentLimits(), knowledge_version=None,
        messages=[
            {"role": "user", "content": [{"text": "q"}]},
            {"role": "user", "content": [{"toolResult": {"content": [{"text": json.dumps(RESULT)}]}}]},  # noqa: E501
        ],
    )  # fmt: skip
    turn.text = "평균 OMI 최고: TR81713, 0.6071"
    saved = []

    class Loop:
        _sent_back = staticmethod(AgentLoop._sent_back)

        async def checkpoint(self, t):
            saved.append(t.text)

    loop = Loop()
    assert asyncio.run(AgentLoop._ranks_hold(loop, turn)) is False
    assert turn.rank_repair_attempted and turn.text == ""
    assert turn.composed_fallback["text"] == "평균 OMI 최고: TR81713, 0.6071"
    assert "0.654" in turn.messages[-1]["content"][0]["text"]
    # Written again as wrong: kept, never sent back twice.
    turn.text = "평균 OMI 최고: TR81713, 0.6071"
    assert asyncio.run(AgentLoop._ranks_hold(loop, turn)) is True
