"""The model smoke's checks of what the model answers, beyond whether it is accepted."""

import contextlib
import json
import sys
from pathlib import Path

import pytest

from adapters.models.evaluation_sources import read_source
from core.analysis.interpret import ColumnMeaning, TableInterpretation
from core.bedrock import SHORT_ANSWER_TOKENS
from core.documents.example_checks import Unanswered

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from model_smoke import Recorder, call_sites, named, paths, registration_example
finally:
    sys.path.pop(0)


def _meaning(label: str, column_label: str) -> TableInterpretation:
    return TableInterpretation(
        label=label,
        description="게임별 결제 거래 한 건씩.",
        role="event",
        grain="1건",
        grain_columns=[],
        concepts=[],
        columns=[
            ColumnMeaning(column="amt", label=column_label, description="결제 금액", role="measure")
        ],
    )


def test_an_interpretation_leaving_a_name_empty_or_its_description_fails_the_smoke():
    assert named(_meaning("매출 거래", "결제 금액(원)")) == ""
    assert "unnamed ['table']" in named(_meaning("", "결제 금액(원)"))
    assert "named by the description ['table']" in named(_meaning("게임별 결제 거래 한 건씩.", "x"))
    assert "unnamed ['amt']" in named(_meaning("매출 거래", " "))


def test_registration_smoke_reads_an_actual_scanned_pdf_in_private_memory():
    services, session = registration_example()
    assert services.references is None
    [file] = session.files
    assert file.ready and file.version and file.digest
    source = read_source(file, services.files.read(file.key, file.version))
    assert source.vision and source.pages == 1
    assert source.rows[0].location == "page 1"
    assert any("knoria_evaluator/agent.py:" in site for site in call_sites())


def test_every_place_the_source_asks_the_model_is_reached_by_a_path():
    """The release's build asks each of them for real, and stops at one no path reaches: a
    new call is told here, before a build is."""
    reached = set()
    for path in paths("global.anthropic.claude-sonnet-5-5"):
        if path.live:  # answered by the model itself, over calls the other paths reach
            continue
        recorder = Recorder()
        with contextlib.suppress(Exception):  # an empty answer is not one each can finish on
            path.run(recorder, "global.anthropic.claude-sonnet-5-5")
        assert recorder.calls, f"{path.name} sends nothing"
        reached |= {where for where, _ in recorder.calls}
    # Built as they are served and asked a turn of their own (model_smoke.main).
    served = ("knoria_steward/agent.py:", "knoria_evaluator/agent.py:", "document_embeddings.py:")
    left = [site for site in call_sites() if site not in reached]
    assert [site for site in left if not any(of in site for of in served)] == []


def test_the_smoke_of_a_documents_rules_takes_only_an_answer_that_places_its_rule():
    path = next(p for p in paths("test-model") if p.name == "bearings.read")
    recorder = Recorder()
    path.run(recorder, "test-model")
    asked = json.loads(recorder.calls[0][1]["messages"][0]["content"][0]["text"])
    assert [d["n"] for d in asked["defines"]] == [1, 2] and [r["n"] for r in asked["rules"]] == [3]

    def reply(value):
        use = {"toolUse": {"name": "record_bearings", "input": value}}
        return {"output": {"message": {"content": [use]}}}

    assert path.check(reply({"rules": [{"n": 3, "on": [1], "role": "counts"}]})) == ""
    assert "not answered" in path.check(reply({"rules": []}))
    assert path.check(reply({"rules": [{"n": 3, "role": "no such role"}]}))


def test_the_smoke_of_what_a_definition_leaves_open_takes_only_the_rule_that_answers_it():
    path = next(p for p in paths("test-model") if p.name == "open_answers.read")
    recorder = Recorder()
    path.run(recorder, "test-model")
    [document] = json.loads(recorder.calls[0][1]["system"][2]["text"])["documents"]
    asked = json.loads(recorder.calls[0][1]["messages"][0]["content"][0]["text"])
    assert asked["given"] == [1] and [s["n"] for s in document["statements"]] == [1, 2, 3]
    rule = document["statements"][2]["says"]

    def reply(*answers):
        use = {"toolUse": {"name": "record_answers", "input": {"answers": [*answers]}}}
        return {"output": {"message": {"content": [use]}}}

    by = {"n": 3, "quote": rule[10:40]}
    assert path.check(reply({"question": 1, "by": [by]})) == ""
    assert "not answered" in path.check(reply({"question": 1, "by": []}))
    assert "not answered" in path.check(reply({"question": 1, "by": [by | {"n": 2}]}))
    assert path.check(reply({"question": "the first"}))


def test_the_smoke_of_questions_that_ask_the_same_takes_only_the_one_that_does():
    path = next(p for p in paths("test-model") if p.name == "same_questions.read")
    recorder = Recorder()
    path.run(recorder, "test-model")
    asked = json.loads(recorder.calls[0][1]["messages"][0]["content"][0]["text"])
    assert [q["n"] for q in asked["open"]] == [1, 2] and len(asked["answered"]) == 1

    def reply(*same):
        use = {"toolUse": {"name": "record_same_questions", "input": {"same": [*same]}}}
        return {"output": {"message": {"content": [use]}}}

    assert path.check(reply({"open": 1, "answered": 1})) == ""
    assert "not named" in path.check(reply())
    assert "not named" in path.check(reply({"open": 2, "answered": 1}))
    assert path.check(reply({"open": 1}))


def test_the_smoke_of_a_worked_example_takes_only_what_its_page_computes():
    each = {p.name: p for p in paths("test-model") if p.name.startswith("example_checks.")}
    find, own, elsewhere, again = each.values()

    def asked_by(path):
        recorder = Recorder()
        with pytest.raises(Unanswered):  # it only records what is asked
            path.run(recorder, "test-model")
        [(_, request)] = recorder.calls
        name = request["toolConfig"]["toolChoice"]["tool"]["name"]
        return name, json.loads(request["messages"][0]["content"][0]["text"])

    def reply(name, value):
        use = {"toolUse": {"name": name, "input": value}}
        return {"output": {"message": {"content": [use]}}}

    name, asked = asked_by(find)
    [page] = asked["passages"]
    given = [{"value": n, "words": str(n), "what": "orders"} for n in (40, 6)]
    case = {"n": 1, "told": [], "given": given, "result": {"value": 15, "words": "15 percent"}}
    assert case["result"]["words"] in page["text"] and [w["n"] for w in page["words"]] == [1]
    assert find.check(reply(name, {"worked": [case]})) == ""
    assert "not found" in find.check(reply(name, {"worked": []}))
    assert "not found" in find.check(reply(name, {"worked": [case | {"given": given[:1]}]}))
    for path, by in ((own, "asked"), (elsewhere, "statements")):
        name, asked = asked_by(path)
        [one] = asked["asked"]
        assert [*one["numbers"]] == ["a", "b"] and ("says" in one) is (by == "asked")
        assert "15" not in json.dumps(asked) and all("says" in said for said in asked[by])
        formula = {"n": 1, "takes": [], "formula": "b / a"}
        assert path.check(reply(name, {"formulas": [formula]})) == ""
        wrong = formula | {"formula": "(a - b) / a"}
        assert "does not come to" in path.check(reply(name, {"formulas": [wrong]}))
    name, asked = asked_by(again)
    assert [(f["comes_to"], f["result"]) for f in asked["figures"]] == [("85", "15 percent")]
    assert again.check(reply(name, {"texts": [{"n": 1, "says": "Rejected by placed."}]})) == ""
    assert "not said" in again.check(reply(name, {"texts": [{"n": 1, "says": ""}]}))


def test_the_smoke_of_rows_written_twice_takes_only_an_answer_that_reads_its_rule():
    path = next(p for p in paths("test-model") if p.name == "document_repeats.read")
    recorder = Recorder()
    path.run(recorder, "test-model")
    asked = json.loads(recorder.calls[0][1]["messages"][0]["content"][0]["text"])
    [section] = asked["sections"]
    assert [s["n"] for s in section["statements"]] == [1, 2]

    def reply(value):
        use = {"toolUse": {"name": "record_repeats", "input": value}}
        return {"output": {"message": {"content": [use]}}}

    assert path.check(reply({"rules": [{"n": 2, "kind": "other"}]})) == ""
    assert "not answered" in path.check(reply({"rules": [{"n": 1, "kind": "other"}]}))
    assert path.check(reply({"rules": [{"n": 2, "kind": "no such kind"}]}))


def test_the_smoke_of_rows_in_no_figure_takes_only_an_answer_that_reads_its_rule():
    path = next(p for p in paths("test-model") if p.name == "document_uncounted.read")
    recorder = Recorder()
    path.run(recorder, "test-model")
    asked = json.loads(recorder.calls[0][1]["messages"][0]["content"][0]["text"])
    [section] = asked["sections"]
    assert [s["n"] for s in section["statements"]] == [1]

    def reply(value):
        use = {"toolUse": {"name": "record_uncounted", "input": value}}
        return {"output": {"message": {"content": [use]}}}

    assert path.check(reply({"rules": [{"n": 1, "kind": "other"}]})) == ""
    assert "not answered" in path.check(reply({"rules": []}))
    assert path.check(reply({"rules": [{"n": 1, "kind": "no such kind"}]}))


def test_the_smokes_of_a_unit_take_only_an_answer_that_reads_its_statements():
    found, read = (
        next(p for p in paths("test-model") if p.name == f"document_units.{name}")
        for name in ("find", "read")
    )
    shown = []
    for path in (found, read):
        recorder = Recorder()
        path.run(recorder, "test-model")
        shown.append(recorder.calls[0][1])
    asked = [json.loads(x["messages"][0]["content"][0]["text"]) for x in shown]
    assert [s["n"] for s in asked[0]["statements"]] == [1, 2]
    assert [s["n"] for s in asked[1]["sections"][0]["statements"]] == [1, 2]
    assert "shop.purchase_order" in json.dumps(shown[1]["system"])

    def reply(name, value):
        use = {"toolUse": {"name": name, "input": value}}
        return {"output": {"message": {"content": [use]}}}

    one = "record_unit_statements"
    assert found.check(reply(one, {"kept": [1], "given": [2]})) == ""
    assert "is not found" in found.check(reply(one, {"kept": [], "given": [2]}))
    names = {"en": "x", "ko": "x", "ja": "x"}

    def units(by):
        kept = {"n": 1, "quote": "kept in cents", "names": names}
        given = {"n": 2, "quote": "shown in dollars", "names": names, "op": "/", "by": by}
        return {"units": [{"columns": ["c"], "kept": kept, "given": given}]}

    assert read.check(reply("record_units", units(100))) == ""
    assert "not divided by a hundred" in read.check(reply("record_units", units(1)))
    assert read.check(reply("record_units", {"units": [{"columns": ["c"]}]}))


def test_smoke_exercises_the_real_grader_tool_choice_and_validates_its_reply():
    path = next(p for p in paths("test-model") if p.name == "evaluation.grader")
    recorder = Recorder()
    with pytest.raises(ValueError, match="판정 결과"):
        path.run(recorder, "test-model")
    assert len(recorder.calls) == 1 and not path.retry
    assert "evaluation_control.py:" in recorder.calls[0][0]
    request = recorder.calls[0][1]
    assert request["toolConfig"]["toolChoice"] == {"tool": {"name": "grade_response"}}
    assert request["inferenceConfig"]["maxTokens"] == SHORT_ANSWER_TOKENS

    def reply(score):
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "name": "grade_response",
                                "input": {"score": score, "reason": "기준과 일치합니다."},
                            }
                        }
                    ]
                }
            }
        }

    assert path.check(reply(1)) == ""
    assert path.check(reply(2))
    wrong_tool = reply(1)
    wrong_tool["output"]["message"]["content"][0]["toolUse"]["name"] = "not_the_grader"
    assert path.check(wrong_tool)


def test_smoke_sends_the_graders_brief_retry_of_a_cut_grade():
    from adapters.models.evaluation import briefly

    path = next(p for p in paths("test-model") if p.name == "evaluation.grader_brief")
    recorder = Recorder()
    with pytest.raises(ValueError, match="판정 결과"):
        path.run(recorder, "test-model")
    # The cut first answer is the smoke's own; the retry it sends is the grader's.
    [(where, request)] = recorder.calls
    assert "evaluation_control.py:" in where and not path.retry
    assert request["system"][-1] == {"text": briefly()}
    assert request["toolConfig"]["toolChoice"] == {"tool": {"name": "grade_response"}}


def test_agent_stream_smoke_reaches_the_actual_streaming_adapter_with_real_tool_schemas():
    model = "global.anthropic.claude-sonnet-5"
    path = next(p for p in paths(model) if p.name == "agent_chat.stream")
    assert path.streaming and not path.retry
    recorder = Recorder()
    path.run(recorder, model)
    assert len(recorder.calls) == 1
    location, request = recorder.calls[0]
    assert "agent_streaming.py:" in location
    assert request["toolConfig"]["toolChoice"] == {"auto": {}}
    assert request["inferenceConfig"] == {"maxTokens": 512}
    assert any(t["toolSpec"]["name"] == "ask" for t in request["toolConfig"]["tools"])


def test_coverage_repair_smoke_sends_the_loops_own_request_after_the_repair():
    model = "global.anthropic.claude-sonnet-5-5"
    path = next(p for p in paths(model) if p.name == "agent_chat.coverage_repair")
    recorder = Recorder()
    path.run(recorder, model)
    # A turn field the loop reads that the smoke's turn lacks sent nothing.
    assert len(recorder.calls) == 1
    _, request = recorder.calls[0]
    names = [t["toolSpec"]["name"] for t in request["toolConfig"]["tools"] if "toolSpec" in t]
    assert "compose_answer" in names and "begin_answer" not in names
    results = request["messages"][-1]["content"]
    assert [b["toolResult"]["status"] for b in results if "toolResult" in b] == [
        "success",
        "error",
    ]


def _composed(sections: list[dict]) -> dict:
    import json

    text = json.dumps({"sections": sections}, ensure_ascii=False)
    return {"output": {"message": {"content": [{"text": text}]}}, "stopReason": "end_turn"}


def test_source_label_smoke_sends_the_streamed_final_writer_and_reads_its_rendered_answer():
    from model_smoke import SOURCE_REFERENCES, source_composition_turn

    from application.questions.answer_grounding import references

    model = "global.anthropic.claude-sonnet-5-5"
    path = next(p for p in paths(model) if p.name == "agent_chat.source_label")
    assert path.streaming and not path.retry
    recorder = Recorder()
    with pytest.raises(ValueError):  # the recorder's empty stream composes nothing
        path.run(recorder, model)
    assert len(recorder.calls) == 1
    _, request = recorder.calls[0]
    assert request["inferenceConfig"] == {"maxTokens": 12_288}
    schema = request["outputConfig"]["textFormat"]["structure"]["jsonSchema"]
    assert schema["name"] == "compose_answer" and "toolConfig" not in request
    # The references the smoke's tool results offer are the turn's own.
    assert list(references(source_composition_turn(model)).values()) == SOURCE_REFERENCES

    said = "이 자료에서 활성 사용자는 최근 7일 로그인한 사용자입니다."
    assert path.check(_composed([{"text": said, "references": ["policy"]}])) == ""
    labelled = _composed([{"text": "자료 기준, 미승인: " + said, "references": ["policy"]}])
    assert "label" in path.check(labelled)
    assert "refused" in path.check(_composed([{"text": said, "references": ["segment-0"]}]))


class HistoryClient:
    """Exercise the live driver's control flow; these are not provider signature checks."""

    def __init__(self, compacted=False, *, signed=True, refused_at=None):
        self.compacted, self.signed, self.refused_at = compacted, signed, refused_at
        self.requests = []

    def converse_stream(self, **request):
        from botocore.exceptions import ClientError

        index = len(self.requests)
        self.requests.append(request)
        if index == self.refused_at:
            raise ClientError(
                {"Error": {"Code": "ValidationException", "Message": "Invalid signature"}},
                "ConverseStream",
            )

        def events():
            final = "outputConfig" in request
            if final:
                value = json.dumps(
                    {
                        "sections": [
                            {"text": "최근 7일 로그인한 사용자입니다.", "references": ["policy"]}
                        ]
                    }
                )
                yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": value}}}
                yield {"contentBlockStop": {"contentBlockIndex": 0}}
            else:
                read = index < 2 or (self.compacted and index == 2)
                if read and self.signed:
                    yield {
                        "contentBlockDelta": {
                            "contentBlockIndex": 0,
                            "delta": {"reasoningContent": {"text": "private"}},
                        }
                    }
                    yield {
                        "contentBlockDelta": {
                            "contentBlockIndex": 0,
                            "delta": {
                                "reasoningContent": {"signature": "synthetic-test-signature"}
                            },
                        }
                    }
                    yield {"contentBlockStop": {"contentBlockIndex": 0}}
                name = "get_document_evidence" if read else "begin_answer"
                args = (
                    {
                        "document_id": "policy",
                        "segment_index": int(index == 2),
                        "commentary": "문서를 확인하겠습니다.",
                    }
                    if read
                    else {}
                )
                yield {
                    "contentBlockStart": {
                        "contentBlockIndex": 1,
                        "start": {"toolUse": {"toolUseId": f"call-{index}", "name": name}},
                    }
                }
                yield {
                    "contentBlockDelta": {
                        "contentBlockIndex": 1,
                        "delta": {"toolUse": {"input": json.dumps(args)}},
                    }
                }
                yield {"contentBlockStop": {"contentBlockIndex": 1}}
            yield {"messageStop": {"stopReason": "end_turn" if final else "tool_use"}}
            yield {"metadata": {"usage": {"cacheReadInputTokens": 100 if index else 0}}}

        return {"stream": events()}


@pytest.mark.parametrize("compacted", [False, True])
def test_history_smoke_continues_actual_client_replies_instead_of_replaying_one_request(compacted):
    from model_smoke import replay

    name = "agent_chat.history_compacted" if compacted else "agent_chat.history_compose"
    path = next(p for p in paths("test-model") if p.name == name)
    assert path.live and path.streaming and not path.retry
    client = HistoryClient(compacted)
    row = replay(path, "global.anthropic.claude-sonnet-5-5", client)
    assert (row.request, row.answer) == ("ok", "valid"), row.notes
    assert row.calls == (5 if compacted else 4)
    assert client.requests[0] == client.requests[1]
    assert client.requests[0]["additionalModelRequestFields"]["thinking"] == {"type": "adaptive"}
    assert client.requests[0]["additionalModelRequestFields"]["output_config"]["effort"] == "max"
    assert client.requests[0]["inferenceConfig"]["maxTokens"] == 4096
    assert "thinking" not in client.requests[-2].get("additionalModelRequestFields", {})
    assert (
        client.requests[-2]["additionalModelRequestFields"]["output_config"]["effort"] == "medium"
    )
    assert all(
        "reasoningContent" not in block
        for request in client.requests
        for message in request["messages"]
        for block in message["content"]
    )
    if compacted:
        assert "compacted_by_host" in json.dumps(client.requests[3]["messages"])
    for request in client.requests[:-1]:
        assert request["system"][-2].get("cachePoint")
        assert request["toolConfig"]["tools"][-1].get("cachePoint")
        assert request["messages"][-1]["content"][-1].get("cachePoint")
    assert all("cachePoint" not in b for m in client.requests[-1]["messages"] for b in m["content"])


def test_history_smoke_cannot_pass_without_a_signed_provider_reply():
    from model_smoke import replay

    path = next(p for p in paths("test-model") if p.name == "agent_chat.history_compose")
    row = replay(path, "global.anthropic.claude-sonnet-5-5", HistoryClient(signed=False))
    assert row.answer == "INVALID" and row.calls == 2
    assert any("no signed reasoning" in note for note in row.notes)


def test_history_provider_refusal_blocks_gate_without_replaying_an_unsigned_first_request():
    from model_smoke import replay

    path = next(p for p in paths("test-model") if p.name == "agent_chat.history_compose")
    row = replay(path, "global.anthropic.claude-sonnet-5-5", HistoryClient(refused_at=2))
    assert row.request == "REFUSED" and row.answer == "INVALID" and row.calls == 3
