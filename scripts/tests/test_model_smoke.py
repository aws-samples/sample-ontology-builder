"""The model smoke's checks of what the model answers, beyond whether it is accepted."""

import sys
from pathlib import Path

import pytest

from adapters.models.evaluation_sources import read_source
from core.analysis.interpret import ColumnMeaning, TableInterpretation
from core.bedrock import SHORT_ANSWER_TOKENS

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
    from adapters.models.evaluation import BRIEFLY

    path = next(p for p in paths("test-model") if p.name == "evaluation.grader_brief")
    recorder = Recorder()
    with pytest.raises(ValueError, match="판정 결과"):
        path.run(recorder, "test-model")
    # The cut first answer is the smoke's own; the retry it sends is the grader's.
    [(where, request)] = recorder.calls
    assert "evaluation_control.py:" in where and not path.retry
    assert request["system"][-1] == {"text": BRIEFLY}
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
    # A turn field the loop reads that the smoke's turn lacks sent nothing (bf350f7ff).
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
