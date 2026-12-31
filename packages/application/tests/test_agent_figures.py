"""An agent's final words are held to its data results (agent_figures): one short call, and
only when something they say is in doubt; what stays in doubt is left out, never shown."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from mcp_contract.views import answer_view

from application.questions.agent_context import compact, model_result
from application.questions.agent_figures import (
    EARLIER_BYTES,
    REVIEW_TOOL,
    UNSAID,
    earlier_results,
    hold,
    in_doubt,
    put_right,
    results_read,
    shown_so_far,
    stored_table,
    table_of,
)
from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.agent_words import untrusted
from application.questions.answer_grounding import references
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING
from core.query.said_figures import Results, Table
from core.tests.test_nobodys_columns import FIGURES, SAY, Regions, markdown
from core.tests.test_said_figures import ABOVE, BELOW, COLUMNS, ROWS

RIGHT = f"판매자는 81명이고, above {ABOVE}명, below {BELOW}명입니다."
WRONG = "반품률이 가장 높은 판매자는 SP0817이며 0.6071입니다."
MENDED = "반품률이 가장 높은 판매자는 SP0452이며 0.654입니다."


def question(rows=ROWS, columns=COLUMNS, id="q1", **answer):
    """A data question as the API serves it once answered."""
    return {
        "id": id,
        "status": "answered",
        "question": "내부 계산 문장",
        "answer": {
            "status": "answered",
            "message": "계산했습니다.",
            "columns": columns,
            "rows": rows,
            "knowledge_version": 3,
            **answer,
        },
    }


def transcript(*results, before=None):
    """A turn's messages: what the host put before the question, then each tool's result."""
    said = [{"text": untrusted(before)}] if before else []
    messages = [{"role": "user", "content": [*said, {"text": "판매자별 반품률을 보여줘"}]}]
    for n, result in enumerate(results):
        messages += [
            {"role": "assistant", "content": [{"toolUse": {"toolUseId": f"t{n}", "name": "ask"}}]},
            {
                "role": "user",
                "content": [
                    {"toolResult": {"toolUseId": f"t{n}", "content": [{"text": untrusted(result)}]}}
                ],
            },
        ]
    return messages


def turn(text, messages=None, **fields):
    now = datetime.now(UTC)
    return AgentTurn(
        id="turn", project_id="p", user="u", request_id="r" * 16, conversation_id="c",
        question="판매자별 반품률을 보여줘", model_id="claude", scope=AnsweredScope.of(EVERYTHING),
        created_at=now, deadline=now + timedelta(minutes=5), text=text,
        messages=transcript(answer_view("p", question())) if messages is None else messages,
        **fields,
    )  # fmt: skip


class Writer:
    """The turn's model asked again: `back` is what its tool call says, by sentence."""

    def __init__(self, back):
        self.back, self.requests = back, []

    async def __call__(self, request, tool, tokens):
        assert tool is REVIEW_TOOL and tokens
        self.requests.append(request)
        if self.back is None:
            return None
        return {
            "sentences": [
                {"number": n, "text": text, "arithmetic": arithmetic}
                for n, (text, arithmetic) in enumerate(self.back, 1)
            ]
        }


def read(messages, question=""):
    """What the transcript gives, each result as far as it is there."""
    return results_read(messages, question)[0]


def held(turn, back=None):
    writer = Writer(back)
    asyncio.run(hold(turn, read(turn.messages, turn.question), writer))
    return writer


def test_words_the_results_bear_out_cost_no_call_and_are_left_as_they_are():
    said = turn(f"{RIGHT}\n\n**{MENDED}**")
    before = said.model_dump()
    assert held(said).requests == [] and said.model_dump() == before


def test_only_the_wrong_sentence_goes_back_once_with_the_facts_and_comes_back_right():
    said = turn(f"{RIGHT}\n\n- {WRONG}\n- 판매자마다 다릅니다.")
    writer = held(said, [(MENDED, "")])
    assert said.text == f"{RIGHT}\n\n- {MENDED}\n- 판매자마다 다릅니다."
    (request,) = writer.requests
    listed = json.loads(request.rsplit("<untrusted_tool_result>\n", 1)[1].split("\n<", 1)[0])
    (sentence,) = listed
    assert sentence["text"] == WRONG
    (doubt,) = sentence["doubts"]
    assert (doubt["why"], doubt["said"]) == ("chosen", "SP0817")
    rate = next(c for c in doubt["columns"] if c["column"] == "return_rate")
    assert (rate["place"], rate["highest_row"], rate["highest"]) == (2, "SP0452", "0.654")


@pytest.mark.parametrize(
    "back",
    [
        None,  # no call left, or it failed
        [("", "")],  # its writer takes it back
        [("반품률이 가장 높은 판매자는 SP0943이며 0.5656입니다.", "")],  # wrong again, another way
        [("반품률이 가장 높은 판매자는 SP0452이며 0.6071입니다.", "")],
        [("반품률은 평균의 세 배인 0.9021입니다.", "")],  # a figure nothing holds
    ],
)
def test_what_stays_in_doubt_is_left_out_and_the_rest_is_kept(back):
    said = turn(f"{RIGHT}\n\n- {WRONG}\n- 판매자마다 다릅니다.")
    held(said, back)
    assert said.text == f"{RIGHT}\n\n- 판매자마다 다릅니다."


def test_a_row_its_writer_stands_by_is_said_as_an_example():
    said = turn(f"{RIGHT} 예를 들어 SP0817의 반품률은 0.6071입니다.")
    assert len(held(said, [("예를 들어 SP0817의 반품률은 0.6071입니다.", "")]).requests) == 1
    assert said.text.endswith("예를 들어 SP0817의 반품률은 0.6071입니다.")


def test_a_figure_worked_out_is_kept_with_its_calculation_and_left_out_without():
    rate = "가장 높은 두 판매자의 반품률 평균은 0.631입니다."
    for arithmetic, kept in (
        ("(0.654 + 0.6071) / 2", True),
        ("(0.654 + 0.6071) / 3", False),  # gives another figure
        ("0.654 - 0.023", False),  # of a number its writer was never given
        ("", False),
    ):
        said = turn(f"{RIGHT}\n{rate}")
        held(said, [(rate, arithmetic)])
        assert (rate in said.text) is kept, arithmetic


def test_when_nothing_is_left_the_results_speak_for_themselves():
    said = turn(WRONG)
    held(said)
    assert said.text == "계산했습니다."
    # An earlier turn's result is not this one's to repeat: what is left out is said.
    follow = turn(WRONG, transcript(before={"earlier_conversation": []}), response_language="en")
    results = replace(read(follow.messages), tables=read(turn("").messages).tables)
    asyncio.run(hold(follow, results, Writer(None)))
    assert follow.text == UNSAID["en"]


def test_each_section_is_held_and_one_with_nothing_left_goes():
    section = {"kinds": ["calculation"], "references": [{"id": "q1"}]}
    said = turn("", answer_sections=[{"text": RIGHT, **section}, {"text": WRONG, **section}])
    held(said)
    assert [s["text"] for s in said.answer_sections] == [RIGHT]
    assert said.text == f"**계산 결과**\n{RIGHT}"
    said = turn("", answer_sections=[{"text": RIGHT, **section}, {"text": WRONG, **section}])
    held(said, [(MENDED, "")])
    assert [s["text"] for s in said.answer_sections] == [RIGHT, MENDED]
    assert said.text == f"**계산 결과**\n{RIGHT}\n\n**계산 결과**\n{MENDED}"


def test_words_are_shown_as_they_are_written_but_for_what_is_in_doubt():
    results = read(turn("").messages)
    whole = f"{RIGHT}\n\n{WRONG} 판매자마다 다릅니다."
    seen = [shown_so_far(whole[:end], results) for end in range(1, len(whole) + 1)]
    # A name said of no first row is not seen for a moment; the rest is, as it comes.
    assert not any("SP0817" in text for text in seen)
    assert seen[len(RIGHT) - 1] == RIGHT and seen[-1].endswith("판매자마다 다릅니다.")
    # A number still being written is not judged: 0.6 is not yet 0.654.
    assert "0.6" in shown_so_far("반품률이 가장 높은 판매자는 SP0452이며 0.6", results)
    assert shown_so_far(WRONG, read(transcript())) == WRONG


def test_a_writer_s_own_words_and_the_host_s_ids_are_no_evidence():
    result = {**answer_view("p", question()), "elapsed_ms": {"total": 777}, "question_id": "q-888"}
    own = {"status": "grounded_answer", "message": "평균은 999입니다."}
    definition = {"id": "rate", "description": "반품률은 최근 45일 기준"}
    results = read(transcript(result, own, definition), "목표 0.25")
    said = [d.said for d in results.doubts("목표 0.25, 최근 45일. 777, 888, 999.")]
    assert said == ["777", "888", "999"]


def test_a_result_the_transcript_no_longer_holds_whole_is_read_as_it_is_stored():
    asked = question()
    whole = answer_view("p", asked)
    compacted_since = transcript(whole, {"status": "completed"})
    compact(compacted_since, 100_000, keep_last=False)
    cut_to_its_bound = transcript(model_result(whole, 3_000))
    one_page = transcript(answer_view("p", asked, offset=20, limit=20))
    for messages in (compacted_since, cut_to_its_bound, one_page):
        results, cut = results_read(messages, "")
        assert results.tables == [] and list(cut) == ["q1"]
    assert results_read(transcript(whole), "")[1] == {}
    # Read again whole after a page of it: nothing of it is missing.
    both = [*one_page, *transcript(whole)[1:]]
    assert results_read(both, "")[1] == {} and len(read(both).tables) == 1
    # Every row of it, past the page a view of it holds.
    rows = [[f"SP{n:05}", str(n)] for n in range(700)]
    table = stored_table("p", question(rows, ["seller", "orders"]))
    assert table.whole and [row[0] for row in table.rows] == [row[0] for row in rows]
    assert stored_table("p", question(rows, ["seller", "orders"], truncated=True)).whole is False
    assert stored_table("p", {**asked, "status": "failed", "answer": None}) is None


def test_an_earlier_turn_s_results_are_given_as_facts_within_the_room_there_is():
    big = question()
    small = question([["Harbor", "3"], ["Mill", "9"]], ["store", "orders"], "q2")
    given = earlier_results("p", [big, small], EARLIER_BYTES)
    assert [r["question_id"] for r in given] == ["q1", "q2"]
    assert given[0]["total_rows"] == 81 and "rows" not in given[0]
    rate = next(f for f in given[0]["column_extremes"] if f["column"] == "return_rate")
    assert (rate["highest_row"], rate["lowest_tied"]["rows"]) == ("SP0452", 2)
    assert given[0]["value_counts"][0]["counts"] == {"above": ABOVE, "below": BELOW}
    assert given[1]["rows"] == [["Harbor", "3"], ["Mill", "9"]]
    # What was asked of the engine within the turn is no message of the person's.
    assert "내부 계산 문장" not in json.dumps(given, ensure_ascii=False)
    # With less room, less of each; its id is what the rest is read by.
    assert earlier_results("p", [big], 100) == [{"question_id": "q1"}]
    assert earlier_results("p", [big], 10) == []


def test_what_this_person_may_not_see_or_was_never_answered_is_not_given():
    withheld = {**question(), "withheld": "access.narrowed"}
    failed = {**question(), "status": "failed", "answer": None, "error": "실패"}
    assert earlier_results("p", [withheld, failed], EARLIER_BYTES) == []


def test_earlier_results_are_told_and_the_person_s_words_are_asked():
    given = earlier_results("p", [question()], EARLIER_BYTES)
    before = {
        "earlier_conversation": [
            {"question": "SP0943도 봐줘", "answer": "0.6071이 최고입니다.", "results": given}
        ]
    }
    fresh = answer_view("p", question(ROWS[:30], id="q9"))
    results = read(transcript(fresh, before=before), "그럼 앞의 30명은?")
    assert "SP0943" in results.asked and "0.654" in results.told and "q1" not in results.told
    assert [len(table.rows) for table in results.tables] == [30]


def test_a_result_read_again_is_cited_with_the_version_it_was_computed_on():
    def again(id):
        now = datetime.now(UTC)
        return ToolCall(
            id=f"call-{id}", name="get_question", arguments={"question_id": id},
            status="completed", started_at=now, finished_at=now,
        )  # fmt: skip

    said = turn(
        "", knowledge_version=7, question_ids=["mine"], earlier_results={"earlier": 5},
        calls=[again("mine"), again("earlier"), again("another's")],
    )  # fmt: skip
    cited = references(said)
    assert {id: ref["knowledge_version"] for id, ref in cited.items()} == {"mine": 7, "earlier": 5}


def test_a_held_markdown_table_keeps_its_header_only_with_a_row_beneath_it():
    heading = "| seller | return_rate |\n|:---|---:|"
    suspect = "| SP0452 | 0.6071 |"
    correct = "| SP0817 | 0.6071 |"
    ending = "다른 내용입니다."
    for last, remaining in [("", ""), (correct, f"{heading}\n| … | … |\n{correct}\n")]:
        text = "\n".join(line for line in (RIGHT, heading, suspect, last, ending) if line)
        said = turn(text)
        assert held(said).requests
        assert said.text == f"{RIGHT}\n{remaining}{ending}"
        assert shown_so_far(text, read(said.messages)) == said.text


def test_when_the_last_table_is_dropped_the_preceding_text_survives():
    said = turn(f"{RIGHT}\n|seller|rate|\n|---|---|\n|SP0452|0.6071|")
    held(said)
    assert said.text == RIGHT


def test_an_empty_first_table_does_not_lend_its_references_to_the_next_section():
    first = {
        "kinds": ["calculation"],
        "references": [{"id": "q1"}],
        "text": "|seller|rate|\n|---|---|\n|SP0452|0.6071|",
    }
    second = {"kinds": ["calculation"], "references": [{"id": "q2"}], "text": RIGHT}
    said = turn("", answer_sections=[first, second])
    held(said)
    assert said.answer_sections == [second]


def test_a_table_without_outside_pipes_can_be_withheld_without_leaving_a_header():
    said = turn(f"{RIGHT}\nseller | return_rate\n--- | ---\nSP0452 | -0.654")
    held(said)
    assert said.text == RIGHT


def test_the_section_reference_selects_its_calculation_even_with_the_same_breakdown():
    def result(key, amount):
        return answer_view(
            "p", question(columns=["Line", "Total"], rows=[["Birch", amount]], id=key)
        )

    def section(key, amount):
        return {
            "kinds": ["calculation"],
            "references": [{"kind": "calculation", "id": key}],
            "text": "| Line | Total |\n| --- | --- |\n| Birch | " + str(amount) + " |",
        }

    for messages in (
        transcript(result("a", "123"), result("b", "345")),
        transcript(result("b", "345"), result("a", "123")),
    ):
        said = turn("", messages, answer_sections=[section("a", "123"), section("b", "345")])
        writer = Writer(None)
        asyncio.run(hold(said, read(messages), writer))
        assert not writer.requests
        assert said.answer_sections == [section("a", "123"), section("b", "345")]
        changed = turn("", messages, answer_sections=[section("a", "123"), section("b", "123")])
        asyncio.run(hold(changed, read(messages), writer))
        assert len(writer.requests) == 1
        assert len(changed.answer_sections) == 1
        assert changed.answer_sections[0]["references"][0]["id"] == "a"


def two_conditions(sign="<"):
    """Two results of one breakdown, and an answer of a section on each."""
    amounts = {"a": ["91234.56", "45678.05", "812.4"], "b": ["701.5", "8123.45", "99.99"]}
    asked = {
        "a": "위험 점수가 50 미만인 건의 창고별 출고 금액",
        "b": "위험 점수가 80 이상인 건의 창고별 출고 금액",
    }
    names = ["북부 창고", "남부 창고", "동부 창고"]
    messages = transcript(
        *(
            answer_view(
                "p",
                question(
                    id=key,
                    columns=["창고", "출고 금액"],
                    rows=[list(row) for row in zip(names, amounts[key], strict=True)],
                    sql=f'SELECT "k", SUM("x") FROM "db"."t" WHERE "r" {sign} 50 GROUP BY 1',
                ),
            )
            for key in amounts
        )
    )
    calls = [
        ToolCall(
            id=key,
            name="ask",
            arguments={"question": asked[key]},
            status="completed",
            question_id=key,
        )
        for key in amounts
    ]
    return messages, calls


DOTS = "| … | … | … |"
RANKED = """| 순위 | 창고 | 출고 금액 |
|---|---|---|
| 3 | 동부 창고 | 812 |
| 2 | 남부 창고 | 45,678 |
| 1 | 북부 창고 | 91,235 |
| | **합계** | **137,725** |"""


@pytest.mark.parametrize(
    "title", ["기준 1 - 위험 점수 50 미만", "위험 점수 50점 미만", "위험 점수 < 50"]
)
def test_right_lines_stay_under_a_heading_that_says_whose_they_are(title):
    messages, calls = two_conditions()
    section = {"kinds": ["calculation"], "references": [{"kind": "calculation", "id": "a"}]}
    text = f"**{title}**\n\n{RANKED}"
    said = turn("", messages, calls=calls, answer_sections=[{**section, "text": text}])
    assert not held(said).requests
    assert said.answer_sections[0]["text"] == text
    # One wrong amount goes, asked about once; the lines beside it stay.
    wrong = text.replace("45,678", "45,687")
    said = turn("", messages, calls=calls, answer_sections=[{**section, "text": wrong}])
    assert len(held(said).requests) == 1
    assert said.answer_sections[0]["text"].split("\n") == [
        DOTS if "45,687" in line else line for line in wrong.split("\n")
    ]


def test_a_row_withheld_from_a_table_is_told_by_a_line_of_dots():
    messages, calls = two_conditions()
    section = {"kinds": ["calculation"], "references": [{"kind": "calculation", "id": "a"}]}
    title = "**기준 1 - 위험 점수 50 미만**\n"
    head, rule, east, south, north, total = RANKED.split("\n")

    def left(*lines, back=None):
        text = "\n".join([title, head, rule, *lines])
        said = turn("", messages, calls=calls, answer_sections=[{**section, "text": text}])
        held(said, back)
        assert not read(messages).doubts(said.text) or back
        return said.answer_sections[0]["text"].split("\n")[4:]

    wrong_east, wrong_south = east.replace("812", "821"), south.replace("45,678", "45,687")
    # Two one after another leave one, and a line that is no row leaves none.
    assert left(wrong_east, wrong_south, north) == [DOTS, north]
    assert left(north, wrong_east, wrong_south) == [north, DOTS]
    summed = total.replace("| |", "| … |")
    assert left(north, south, wrong_east, summed) == [north, south, DOTS, summed]
    assert left(wrong_east, south, wrong_south.replace("45,687", "1"), north) == [DOTS, north]
    assert left(east, south, north, total.replace("725", "752")) == [east, south, north]
    # A row said again right stays, though the one beside it is not said again.
    back = [(east, ""), ("", "")]
    assert left(wrong_east, wrong_south, north, back=back) == [east, DOTS, north]
    # Nor does a row have to end in a bar.
    bare = wrong_east.removesuffix(" |")
    assert left(bare, south, north) == [DOTS.removesuffix("|"), south, north]
    # A bar written within a cell does not make it two.
    results = [["북부 창고", "a|b", "5"], ["남부 창고", "c", "7"]]
    shown = Results([Table(["창고", "비고", "금액"], results)])
    text = "| 창고 | 비고 | 금액 |\n|---|---|---|\n| 북부 창고 | a\\|b | 7 |\n| 남부 창고 | c | 7 |"
    assert shown_so_far(text, shown) == text.replace("| 북부 창고 | a\\|b | 7 |", DOTS)


def test_only_a_row_of_a_table_leaves_dots_and_the_rest_is_as_it_was():
    paired = "SP0452의 반품률은 0.6071입니다."
    said = turn(f"{RIGHT}\n{paired}\n가 | 나\n다 | 라")
    held(said)
    assert said.text == f"{RIGHT}\n가 | 나\n다 | 라"
    # A row named without a reason, with an amount that is not its own, is one as well.
    rows = "|seller|return_rate|\n|---|---|\n|SP0817|0.5656|\n|SP0452|0.654|"
    said = turn(f"{RIGHT}\n{rows}")
    held(said)
    assert said.text == f"{RIGHT}\n{rows}".replace("|SP0817|0.5656|", "| … | … |")
    named = f"|{ROWS[40][0]}|0.777|"
    said = turn(f"{RIGHT}\n{rows.replace('|SP0817|0.5656|', named)}")
    assert {d.kind for d in read(said.messages).doubts(said.text)} == {"chosen", "paired"}
    held(said)
    assert said.text == f"{RIGHT}\n{rows}".replace("|SP0817|0.5656|", "| … | … |")
    # Where nothing is left out, not even an empty table of the writer's is touched.
    empty = "|seller|\n|---|\n\n"
    said = turn(f"{empty}{RIGHT}\n\n{WRONG}")
    held(said, [(MENDED, "")])
    assert said.text == f"{empty}{RIGHT}\n\n{MENDED}"


def rows_left(said, head, rows, title=None, cites=("a",), tables=None, asked=None):
    """How many of a table's rows a person sees in the end, its writer adding nothing when asked
    again; and whether it was asked."""
    tables = tables or said.tables
    lines = markdown([head, ["---"] * len(head), *rows])
    words = turn("\n".join([f"**{title or said.region}**", "", *lines]))
    writer = Writer(None)
    results = Results(
        tables,
        asked=asked or " / ".join(t.question for t in tables),
        section_sources=(frozenset(cites),),
    )
    asyncio.run(hold(words, results, writer))
    shown = words.text.split("\n")
    return sum(line in shown for line in lines[2:]), len(writer.requests)


@pytest.mark.parametrize("many", [4, 14])
@pytest.mark.parametrize("language", SAY)
def test_a_column_nobody_gave_is_not_shown_and_the_places_of_the_rows_are(language, many):
    said = Regions(language, many)
    rank, *others = said.words["places"]
    whole = said.written(rank, "{}")
    for cites, tables in (
        (("a",), None),
        (("a", "b"), None),
        ((), None),
        (("a",), said.tables[:1]),
    ):
        assert rows_left(said, *whole, cites=cites, tables=tables) == (many, 0)
    for heading in others:
        assert rows_left(said, *said.written(heading, "{}")) == (many, 0)
    for at in (0, 3):
        for heading in said.words["nobody's"]:
            for form in ("{}", said.words["points"], *FIGURES):
                assert rows_left(said, *said.written(heading, form, at)) == (0, 1), (heading, form)
        for form in (said.words["points"], *FIGURES):
            assert rows_left(said, *said.written(rank, form, at)) == (0, 1), form


@pytest.mark.parametrize("many", [4, 14])
@pytest.mark.parametrize("language", SAY)
def test_only_the_wrong_row_of_a_table_with_places_goes(language, many):
    said = Regions(language, many)
    head, rows = said.written(said.words["places"][0], "{}")
    for n, column, cell in ((2, 0, "33"), (2, 0, "4"), (1, 2, "92,010.37"), (3, 3, "38")):
        wrong = [row[:] for row in rows]
        wrong[n][column] = cell
        assert rows_left(said, head, wrong) == (many - 1, 1), cell
    turned = [head[0], head[1], head[3], head[2]]
    assert rows_left(said, turned, rows) == (0, 1)
    # Nor does the other region's name above them, or its result cited, leave any.
    for title, cites in ((said.other, ("a",)), (said.other, ("a", "b")), (None, ("b",)),
                         (said.other, ("b",)), (said.other, ())):  # fmt: skip
        assert rows_left(said, head, rows, title=title, cites=cites) == (0, 1), (title, cites)


def test_a_sql_cut_short_is_not_read():
    result = {"status": "answered", "columns": ["k"], "rows": [["a"]], "sql": "SELECT 1"}
    assert table_of(result).sql == "SELECT 1"
    assert table_of({**result, "sql_truncated": True}).sql == ""
    assert table_of({**result, "sql": None}).sql == ""


def test_a_sign_in_a_heading_is_held_to_the_sql_of_the_result():
    messages, calls = two_conditions(sign=">=")
    section = {"kinds": ["calculation"], "references": [{"kind": "calculation", "id": "a"}]}
    text = f"**위험 점수 < 50**\n\n{RANKED}"
    said = turn("", messages, calls=calls, answer_sections=[{**section, "text": text}])
    assert held(said).requests
    assert "북부 창고" not in said.text


def test_follow_up_can_name_each_visible_result_by_its_original_bound():
    def prior(k, q):
        return {"question": q, "results": [{"question_id": k}]}

    visible = [prior("x", "Revenue under 30"), prior("y", "Revenue over 90")]
    first = stored_table("p", question(columns=["Team", "Total"], rows=[["Plum", "115"]], id="x"))
    second = stored_table("p", question(columns=["Team", "Total"], rows=[["Plum", "255"]], id="y"))
    msg = transcript(before={"earlier_conversation": visible})
    said = turn("|Team|under 30 Total|over 90 Total|\n|---|---|---|\n|Plum|115|255|", msg)
    writer = Writer(None)
    asyncio.run(hold(said, replace(read(msg), tables=[second, first]), writer))
    assert not writer.requests
    assert "115" in said.text and "255" in said.text


def test_suppressed_section_does_not_reassign_other_results_to_a_document():
    msg = transcript(
        *[
            answer_view(
                "p", question(columns=["Line", "Total"], rows=[["Birch", a], ["Cedar", b]], id=i)
            )
            for i, a, b in (("x", "234", "942"), ("y", "345", "412"))
        ]
    )
    section = {
        "kinds": ["project"],
        "references": [{"id": "policy", "kind": "project"}],
        "text": "|Line|Total|\n|---|---|\n|Birch|234|\n|Cedar|942|",
    }
    said = turn("", msg, answer_sections=[section], response_language="en")
    writer = Writer(None)
    asyncio.run(hold(said, read(msg), writer))
    assert writer.requests
    assert not said.answer_sections
    assert said.text == UNSAID["en"]


def test_reference_to_a_parent_expands_only_its_own_parts():
    def data(key, a, b):
        return answer_view(
            "p", question(columns=["Line", "Total"], rows=[["Birch", a], ["Cedar", b]], id=key)
        )

    parent = {
        "question_id": "both",
        "status": "split",
        "part_results": [data("a", "234", "942"), data("b", "345", "412")],
    }
    msg = transcript(parent, data("c", "525", "643"))
    for values, correct in ((("234", "942"), True), (("525", "643"), False)):
        section = {
            "kinds": ["calculation"],
            "references": [{"id": "both", "kind": "calculation"}],
            "text": f"|Line|Total|\n|---|---|\n|Birch|{values[0]}|\n|Cedar|{values[1]}|",
        }
        said = turn("", msg, answer_sections=[section])
        writer = Writer(None)
        asyncio.run(hold(said, read(msg), writer))
        assert bool(writer.requests) is not correct
        assert bool(said.answer_sections) is correct


def test_a_fractional_gap_is_given_to_the_writer_in_points():
    rows = [["first", "-0.233"], ["second", "0.125"]]
    asked = question(rows, ["name", "gap"], column_readings=["", "percentage_points"])
    view = answer_view("p", asked)
    assert view["rows"] == [["first", "-23.3 pp"], ["second", "12.5 pp"]]
    assert view["column_extremes"][0]["lowest"] == "-23.3 pp"
    assert view["column_extremes"][0]["highest"] == "12.5 pp"
    incomplete = question(
        rows, ["name", "gap"], column_readings=["", "percentage_points", "number"]
    )
    assert answer_view("p", incomplete)["rows"] == rows
    assert rows[0][1] == "-0.233"
    assert read(transcript(view)).doubts("The gap was -23.3 pp.") == []


# Made-up farms and their places this year and last: 가람밭 was 11th and 나래밭 13th.
LAST_YEAR = {
    "가람밭": 11, "나래밭": 13, "다솜밭": 1, "라온밭": 4, "마루밭": 2, "바다밭": 3, "새봄밭": 5,
    "아라밭": 6, "자람밭": 7, "차담밭": 8, "하늘밭": 9, "해솔밭": 10, "이슬밭": 12, "단비밭": 14,
}  # fmt: skip
FARMS = dict(
    columns=["밭", "수확량", "올해 순위", "지난해 순위"],
    rows=[
        [name, f"{90.35 - 3.7 * n:.2f}", str(n), str(last)]
        for n, (name, last) in enumerate(LAST_YEAR.items(), 1)
    ],
)
NAMED = "가람밭은 {}를, 나래밭은 82.95를 거뒀습니다."
OF_THEM = "올해는 1위와 2위지만 지난해에는 11위와 13위였습니다."


@pytest.mark.parametrize(
    ("back", "shown"),
    [
        # Left out: what follows would be said of whoever stands before it.
        (None, "- 밭마다 다릅니다.\n- 비가 잦았습니다."),
        # Said again rightly, it keeps what follows it.
        (
            [(NAMED.format("86.65"), "")],
            f"- 밭마다 다릅니다.\n- {NAMED} {OF_THEM} 비가 잦았습니다.",
        ),
    ],
)
def test_what_is_said_of_the_rows_a_sentence_named_goes_with_it(back, shown):
    messages = transcript(answer_view("p", question(**FARMS)))
    words = f"- 밭마다 다릅니다.\n- {NAMED.format('79.25')} {OF_THEM} 비가 잦았습니다."
    said = turn(words, messages)
    held(said, back)
    assert said.text == shown.format("86.65")
    # As it is written, neither is seen until it is settled.
    seen = shown_so_far(words, read(messages))
    assert "79.25" not in seen and "11위" not in seen and seen.endswith("- 비가 잦았습니다.")


def test_each_line_loses_what_was_said_of_its_own_rows_and_all_are_counted():
    results = read(transcript(answer_view("p", question(**FARMS))))
    other = "이슬밭은 42.25를, 단비밭은 79.25를 거뒀습니다. 지난해에는 12위와 14위였습니다."
    words = f"- {NAMED.format('79.25')} {OF_THEM}\n- 비가 잦았습니다.\n- {other}"
    sentences = in_doubt(words, results.doubts(words))
    assert len(sentences) == 2
    assert put_right(words, sentences, None, results) == ("- 비가 잦았습니다.\n", 4)


def test_a_right_sentence_after_one_left_out_stays():
    messages = transcript(answer_view("p", question(**FARMS)))
    wrong = NAMED.format("79.25")
    for stays in (
        "전체는 14곳입니다.",
        "단비밭은 38.55로 가장 적습니다.",
        "가장 적게 거둔 곳은 38.55입니다.",
    ):
        said = turn(f"{wrong} {stays}", messages)
        held(said)
        assert said.text == stays
    # On a line of its own it does not follow from the one before.
    said = turn(f"{wrong}\n\n{OF_THEM}", messages)
    held(said)
    assert said.text == OF_THEM
