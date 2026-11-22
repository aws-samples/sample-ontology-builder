"""A document of any size gets through: an extraction cut at the output ceiling is asked
again in halves, a page's description cut is asked again compactly."""

import json
import logging
import threading

import pytest

from core.bedrock import LONG_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS, PAGE_OUTPUT_TOKENS
from core.documents import extract as extracting
from core.documents.extract import (
    MIN_PIECE_CHARS,
    ExtractionFailed,
    extract_split,
    halve,
    joined,
    ontology_context,
    validate,
)
from core.documents.model import Segment
from core.documents.pages import COMPACT_TOKENS, analyze_page, compact
from core.documents.resolve import merge_within

CONTEXT = ontology_context(None)


def paragraphs(index: int, count: int) -> str:
    return "\n\n".join(f"항목{index}-{n}은 운영팀이 관리한다." for n in range(count))


def segment(index: int, count: int = 4) -> Segment:
    return Segment(index=index, kind="section", title=f"절 {index}", text=paragraphs(index, count))


def cut(text: str = '{"summary": "운영') -> dict:
    """What the forced-tool client gives back of a structured answer cut at maxTokens."""
    return {"output": {"message": {"content": [{"text": text}]}}, "stopReason": "max_tokens"}


def called(answer: dict) -> dict:
    return {
        "output": {"message": {"content": [{"toolUse": {"name": "x", "input": answer}}]}},
        "stopReason": "tool_use",
    }


class Model:
    """Answers a batch whose text is at most `fits` characters with one entity a paragraph
    (quoted by its words), and cuts one longer, as a model at its output ceiling."""

    def __init__(self, fits: int) -> None:
        self.fits, self.asked, self._lock = fits, [], threading.Lock()

    def __call__(self, body: dict) -> dict:
        texts = [(s["index"], s["text"]) for s in body["segments"]]
        with self._lock:
            self.asked.append([(i, len(t)) for i, t in texts])
        if sum(len(t) for _, t in texts) > self.fits:
            return cut()
        entities = [
            {
                "ref": f"e{n}",
                "name": line.split("은")[0],
                "concept": "item",
                "new_concept": {"name": "item", "label": "항목", "description": "운영 항목"},
                "mentions": [{"segment": index, "quote": line.split("은")[0]}],
            }
            for n, (index, line) in enumerate(
                ((i, line) for i, t in texts for line in t.split("\n\n") if line.strip()), 1
            )
        ]
        return called({"summary": f"{len(entities)}개 항목", "entities": entities})


def names(pieces) -> list[str]:
    return [e.name for _, extraction in pieces for e in extraction.entities]


def test_a_batch_cut_at_the_ceiling_is_extracted_in_halves_in_order():
    segments = [segment(i) for i in range(4)]
    one = len(segments[0].text)
    model = Model(fits=2 * one)  # two segments fit, four do not
    pieces = extract_split(segments, CONTEXT, model)
    assert [[s.index for s in read] for read, _ in pieces] == [[0, 1], [2, 3]]
    # Every paragraph of every segment, in the document's order, however the calls ended.
    assert names(pieces) == [f"항목{i}-{n}" for i in range(4) for n in range(4)]
    # Asked once whole (cut, not asked the same again), then each half once.
    assert model.asked[0] == [(i, one) for i in range(4)] and len(model.asked) == 3


def test_one_segment_too_long_is_halved_by_its_text_and_quoted_in_the_whole():
    long = segment(7, count=200)
    model = Model(fits=len(long.text) // 3)
    pieces = extract_split([long], CONTEXT, model)
    assert len(pieces) > 1 and all(read[0].index == 7 for read, _ in pieces)
    assert "".join(read[0].text for read, _ in pieces) == long.text  # cut, nothing lost
    assert all(not read[0].text.startswith("\n") for read, _ in pieces[1:])  # at a paragraph
    parts = [
        validate(extraction, [long], {"item"}, set(), f"b1p{n}-")
        for n, (_, extraction) in enumerate(pieces, start=1)
    ]
    part = joined(parts)
    assert [e.name for e in part.entities] == [f"항목7-{n}" for n in range(200)]
    last = part.entities[-1].mentions[0]
    assert long.text[last.start : last.end] == "항목7-199" and last.start > len(long.text) // 2
    assert not part.rejected


def test_a_piece_too_small_to_halve_still_cut_fails_its_batch_and_says_which():
    model = Model(fits=0)  # everything is cut
    with pytest.raises(ExtractionFailed, match="조각 3의") as failed:
        extract_split([segment(3, count=200)], CONTEXT, model)
    assert str(LONG_OUTPUT_TOKENS) in str(failed.value)
    # Halved no further than pieces under MIN_PIECE_CHARS, each asked once: it ends.
    assert len(model.asked) <= 1 + 2 + 4 + 8
    assert min(n for [(_, n)] in model.asked) >= MIN_PIECE_CHARS // 2


def test_an_answer_without_the_call_is_still_asked_once_more_and_not_split():
    asked = []

    def prose(body: dict) -> dict:
        asked.append(body)
        return {"output": {"message": {"content": [{"text": "죄송"}]}}, "stopReason": "end_turn"}

    with pytest.raises(ExtractionFailed, match="도구 호출 없이 답함"):
        extract_split([segment(0), segment(1)], CONTEXT, prose)
    assert len(asked) == 2


def test_halves_are_whole_segments_of_about_the_same_text():
    segments = [segment(0, 6), segment(1, 1), segment(2, 1), segment(3, 1)]
    first, second = halve(segments)
    assert [s.index for s in first] == [0] and [s.index for s in second] == [1, 2, 3]
    assert halve([segment(0, 1)]) is None  # under MIN_PIECE_CHARS


def test_a_batch_read_in_pieces_publishes_as_the_same_pieces_as_batches():
    segments = [segment(i) for i in range(4)]
    pieces = extract_split(segments, CONTEXT, Model(fits=len(segments[0].text)))
    parts = [
        validate(extraction, read, {"item"}, set(), f"b1p{n}-")
        for n, (read, extraction) in enumerate(pieces, start=1)
    ]
    assert merge_within([joined(parts)]) == merge_within(parts)


def test_the_extraction_and_the_page_ask_the_long_ceiling_within_the_models_most():
    sent = {}

    class Client:
        def converse(self, **request):
            sent.update(request)
            return called({"summary": "s"})

    extracting.bedrock_invoke(Client(), "m")({"segments": []})
    assert sent["inferenceConfig"] == {"maxTokens": LONG_OUTPUT_TOKENS}
    assert LONG_OUTPUT_TOKENS <= MAX_OUTPUT_TOKENS == 128_000


def test_a_page_described_past_the_ceiling_is_asked_again_compactly(caplog):
    asked = []

    def model(**request):
        asked.append(request)
        return cut() if len(asked) == 1 else called({"summary": "요약", "key_information": []})

    page = analyze_page(segment(0), None, model, "m")
    assert page.summary == "요약"
    assert asked[0]["inferenceConfig"] == {"maxTokens": PAGE_OUTPUT_TOKENS}
    assert {"text": compact()} not in asked[0]["system"]
    assert asked[1]["inferenceConfig"] == {"maxTokens": COMPACT_TOKENS}
    assert {"text": compact()} in asked[1]["system"]
    assert asked[1]["messages"] == asked[0]["messages"]

    asked.clear()
    with caplog.at_level(logging.WARNING, logger="core.documents.pages"):
        left = analyze_page(segment(5), None, lambda **r: asked.append(r) or cut(), "m")
    assert left.summary == "" and len(asked) == 2  # no third try: the text is still extracted
    [said] = [r.getMessage() for r in caplog.records if "page_undescribed" in r.getMessage()]
    assert json.loads(said.split(" ", 1)[1])["cut"] is True


def test_what_the_code_says_of_a_page_it_could_not_read_is_in_the_knowledges_language():
    """A page's reading is written in the knowledge's base language and its other
    languages prepared from it: the code's own words of it are in that language too,
    never Korean in an English project."""
    for language, said in (
        ("ko", "페이지 설명을 완료하지 못했습니다."),
        ("en", "The page could not be described."),
    ):
        page = analyze_page(segment(5), None, lambda **r: cut(), "m", language)
        assert page.status == "failed" and page.uncertainties == [said]
