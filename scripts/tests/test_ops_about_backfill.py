"""about-backfill says what each document read by code is about, once: its analysis's and
record's summary, its search records indexed again with it."""

import sys
from datetime import UTC, datetime
from pathlib import Path

from application.documents.document_search import DocumentSearch
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    save_analysis,
    save_segment,
)
from application.search.search_index import DOCUMENTS, InMemorySearchIndex
from core.documents.about import TOOL
from core.documents.model import Document, DocumentAnalysis, DocumentSource, Segment

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from ops.stack import say_about
finally:
    sys.path.pop(0)

SAID = "삼성 계정 비밀번호를 재설정하는 방법을 설명합니다. 설정에서 누릅니다."


def converse(**_request):
    answer = {"summary": SAID, "names": ["Settings"]}
    return {"output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": answer}}]}}}


def stored(search, id, reading):
    document = Document(
        project_id="p",
        id=id,
        name=f"{id}.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        content_version=1,
        processing_version=1,
        segments=1,
        summary="Reset your password Open Settings",
        source=DocumentSource(
            collection_id="c", import_id="i", path=f"{id}.md", title="Reset", reading=reading
        ),
    )
    segment = Segment(index=0, kind="section", text="Open **Settings** to reset.")
    save_segment(search.files, "p", id, segment, 1)
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=id,
        version=1,
        content_version=1,
        created_at=datetime.now(UTC),
        model="code",
        prompt_version="code",
        summary=document.summary,
    )
    save_analysis(search.files, analysis)
    marker = search.index(document, analysis, [segment])
    search.documents.put(
        document.model_copy(update={"search_indexed": True, "search_index": marker})
    )


def test_a_page_read_by_code_is_said_once_and_indexed_again_with_it():
    memory = InMemorySearchIndex(2)
    search = DocumentSearch(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        lambda *_: [1.0, 0.0],
        "test",
        memory.index(),
        2,
    )
    stored(search, "kb", "C")
    stored(search, "guide", "A")  # read by a model: its summary is its reading's
    run = lambda apply: say_about(  # noqa: E731
        search.documents,
        search.files,
        search,
        converse,
        "haiku-id",
        lambda _project: ("ko", "en"),
        ["p"],
        apply=apply,
    )
    assert run(False) == {"documents": 1, "said": 0, "changed": 0, "failed": 0}
    assert load_analysis(search.files, "p", "kb", 1).summary.startswith("Reset")
    assert run(True)["documents"] == 1
    analysis = load_analysis(search.files, "p", "kb", 1)
    assert analysis.summary == f"{SAID}\nSettings"
    assert search.documents.get("p", "kb").summary == analysis.summary
    # Its English summary is to be written for these words: preparing, on both.
    assert analysis.texts.languages == {"en": "preparing"}
    assert search.documents.get("p", "kb").texts == {"en": "preparing"}
    card = memory.items[DOCUMENTS]["p#kb#1#1"]
    assert SAID in card.fields["text"]
    assert run(True) == {"documents": 0, "said": 1, "changed": 0, "failed": 0}
