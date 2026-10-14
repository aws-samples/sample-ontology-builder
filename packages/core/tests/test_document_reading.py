import json

from core.bedrock import LONG_OUTPUT_TOKENS
from core.documents.bundle_reading import read_bundle_document
from core.documents.extract import validate
from core.documents.model import Segment
from core.documents.reading import TOOL, read_segment, request, structural_page

TEXT = "라이브운영팀은 신규 서비스를 운영한다. 환불 기한은 결제 후 7일이다."
ANSWER = {
    "kind": "content",
    "document_type": "운영 안내",
    "purpose": "담당과 환불 기한",
    "summary": "라이브운영팀이 운영하고 환불 기한은 7일이다.",
    "key_information": ["담당: 라이브운영팀", "환불 기한: 결제 후 7일"],
    "entities": [
        {
            "ref": "e1",
            "name": "라이브운영팀",
            "concept": "team",
            "new_concept": {"name": "team", "label": "팀", "description": "조직"},
            "mentions": [{"segment": 0, "quote": "라이브운영팀은"}],
        }
    ],
    "statements": [
        {"kind": "rule", "text": "환불 기한은 7일", "quote": "환불 기한은 결제 후 7일이다."}
    ],
}


def answering(*answers):
    asked = []

    def converse(**body):
        asked.append(body)
        return answers[min(len(asked), len(answers)) - 1]

    return converse, asked


def tool(answer):
    return {"output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": answer}}]}}}


def test_a_text_segment_is_read_and_extracted_in_one_call():
    segment = Segment(index=0, kind="section", title="안내", text=TEXT)
    converse, asked = answering(tool(ANSWER))
    read = read_segment(segment, {"concepts": []}, converse, "model", whole=False)
    assert len(asked) == 1
    [call] = asked
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": TOOL}}
    assert call["inferenceConfig"]["maxTokens"] == LONG_OUTPUT_TOKENS
    schema = call["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"summary", "document_type", "entities", "statements"} <= set(schema["properties"])
    assert "findings" not in schema["properties"]  # not the whole document: no overview
    assert read.page.key_information == ["환불 기한은 7일"] and read.overview is None
    [(pieces, extraction)] = read.pieces
    validated = validate(extraction, pieces, set(), set(), "b1-")
    # Every quote is found in the segment's own words.
    assert validated.rejected == []
    assert [e.name for e in validated.entities] == ["라이브운영팀"]
    assert validated.statements[0].evidence.quote == "환불 기한은 결제 후 7일이다."


def test_a_document_of_one_segment_has_its_overview_in_the_same_call():
    segment = Segment(index=0, kind="section", text=TEXT)
    whole = {
        **ANSWER,
        "topics": ["환불"],
        "findings": [
            {"text": "환불 기한은 7일", "quotes": [{"segment": 0, "quote": "결제 후 7일"}]}
        ],
    }
    converse, asked = answering(tool(whole))
    read = read_segment(segment, {}, converse, "model", whole=True)
    schema = asked[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert "topics" in schema["properties"] and "findings" not in schema["properties"]
    # Its findings are its statements, each with its quote.
    assert read.overview is not None and read.overview.topics == ["환불"]
    [finding] = read.overview.findings
    assert (
        finding.text == "환불 기한은 7일" and finding.quote.quote == "환불 기한은 결제 후 7일이다."
    )


def test_a_blank_segment_is_described_and_nothing_is_extracted_from_it():
    segment = Segment(index=0, kind="section", text="— 끝 —")
    blank = {"summary": "구분선만 있다."}
    converse, _ = answering(tool(blank))
    read = read_segment(segment, {}, converse, "model")
    [(_, extraction)] = read.pieces
    assert read.page.kind == "decorative" and extraction.entities == []


def test_an_answer_cut_at_its_ceiling_is_read_again_by_halves_of_the_text():
    long = "\n\n".join([TEXT] * 60)
    segment = Segment(index=0, kind="section", text=long)
    cut = {"output": {"message": {"content": [{"text": "{"}]}}, "stopReason": "max_tokens"}
    converse, asked = answering(cut, tool(ANSWER))
    read = read_segment(segment, {}, converse, "model", whole=True)
    sizes = [
        len(json.loads(c["messages"][0]["content"][0]["text"])["segments"][0]["text"])
        for c in asked
    ]
    assert len(asked) == 3 and sizes[0] == len(long) and sizes[1] + sizes[2] <= len(long)
    # Read in halves, it is no whole-document reading: the overview is asked for after.
    assert read.overview is None and len(read.pieces) == 2
    assert "topics" not in json.dumps(asked[1]["toolConfig"])


def test_a_page_of_front_matter_alone_is_read_without_a_model():
    [segment] = read_bundle_document(
        "text/markdown", b"---\ntitle: Reference\ndescription: Index.\n---\n"
    ).segments
    page = structural_page(segment)
    assert page.model == "structural" and page.key_information == [
        "title: Reference",
        "description: Index.",
    ]


def test_the_reading_tells_the_model_the_segment_s_context_and_missing_pictures():
    from core.documents.model import ReferencedImage

    segment = Segment(
        index=2,
        kind="section",
        text="![화면](a.png)",
        document_context={"path": "guides/a.md", "metadata.owner": "운영팀"},
        referenced_images=[ReferencedImage(alt="화면", src="a.png", start=0, end=13)],
    )
    body = json.loads(request(segment, {}, "m", False)["messages"][0]["content"][0]["text"])
    [said] = body["segments"]
    assert said["document_context"]["path"] == "guides/a.md"
    assert said["images_not_included"] == [{"alt": "화면", "file": "a.png"}]
