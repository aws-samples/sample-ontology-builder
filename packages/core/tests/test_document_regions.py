import io
import json

from PIL import Image

from core.documents.extract import locate
from core.documents.model import Segment
from core.documents.pages import analyze_page, with_analysis


def image():
    out = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(out, "PNG")
    return out.getvalue()


def result(content):
    return {"output": {"message": {"content": content}}}


def final():
    return result(
        [
            {
                "toolUse": {
                    "name": "record_page",
                    "toolUseId": "final",
                    "input": {
                        "summary": "구독 정책",
                        "document_type": "정책",
                        "purpose": "구독 기간 확인",
                        "figures": [],
                        "key_information": ["기간 30일"],
                        "uncertainties": [],
                        "transcriptions": [
                            {
                                "text": "기간 30일",
                                "box": {
                                    "left": 0.5,
                                    "top": 0.0,
                                    "width": 0.5,
                                    "height": 1.0,
                                },
                            }
                        ],
                    },
                }
            }
        ]
    )


def request(id="r", **changes):
    return result(
        [
            {
                "toolUse": {
                    "name": "read_region",
                    "toolUseId": id,
                    "input": {
                        "question": "기간의 숫자를 확인하세요",
                        "left": 0.5,
                        "top": 0,
                        "width": 0.5,
                        "height": 1.0,
                        "rotation": 90,
                        **changes,
                    },
                }
            }
        ]
    )


def test_region_reading_crops_the_source_and_keeps_visual_evidence_distinct():
    calls = []

    def converse(**body):
        calls.append(body)
        if len(calls) == 1:
            return request()
        if "toolConfig" not in body:
            data = body["messages"][0]["content"][0]["image"]["source"]["bytes"]
            with Image.open(io.BytesIO(data)) as crop:
                assert crop.size == (100, 100)
            return result([{"text": "기간 30일"}])
        assert body["messages"][-1]["content"][0]["toolResult"]["status"] == "success"
        return final()

    source = Segment(index=0, kind="page", text="구독 정책")
    analysis = analyze_page(source, image(), converse, "test")
    assert len(analysis.checks) == 1 and analysis.checks[0].status == "read"
    page = with_analysis(source, analysis)
    assert page.source_text == "구독 정책"
    evidence = locate(page, "기간 30일")
    assert evidence.origin == "vision" and evidence.box.left == 0.5


def test_an_out_of_bounds_request_is_refused_without_invoking_the_image_reader():
    calls = 0

    def converse(**body):
        nonlocal calls
        calls += 1
        assert "toolConfig" in body
        return request(width=0.8) if calls == 1 else final()

    analysis = analyze_page(Segment(index=0, kind="page", text="정책"), image(), converse, "test")
    assert analysis.checks[0].status == "refused"
    assert analysis.status == "partial"


def test_extra_region_requests_cannot_exceed_three_model_readings():
    outer = inner = 0

    def converse(**body):
        nonlocal outer, inner
        if "toolConfig" not in body:
            inner += 1
            return result([{"text": "기간 30일"}])
        outer += 1
        return request(str(outer)) if outer <= 4 else final()

    analysis = analyze_page(Segment(index=0, kind="page", text="정책"), image(), converse, "test")
    assert inner == 3
    assert analysis.checks[-1].status == "refused"
    assert analysis.status == "partial"


def test_long_native_text_is_all_read_without_silently_losing_the_tail():
    seen = []
    text = "begin " + "x" * 41000 + " LAST_SECTION"

    def converse(**body):
        supplied = json.loads(body["messages"][0]["content"][-1]["text"])
        seen.append(supplied["text"])
        return final()

    analysis = analyze_page(Segment(index=0, kind="sheet", text=text), None, converse, "test")
    assert "".join(seen) == text
    assert analysis.status == "complete"
    assert not analysis.transcriptions  # no visual evidence can be invented for text-only input
