"""A document analysis's words in the project's other languages, kept on the analysis
(core/documents/texts.py), in its graph beside the base words (kn:shownText) and read back
with an answer's evidence. Synthetic analysis; the translator's answers are given."""

from datetime import UTC, datetime

from rdflib import Dataset, URIRef

from core.documents.evidence import document_graph_name, evidence_sparql, read_evidence
from core.documents.model import (
    ClassProposal,
    Document,
    DocumentAnalysis,
    DocumentStatement,
    Evidence,
)
from core.documents.rdf import document_graph
from core.documents.texts import items, missing, readiness, reused, with_generated
from core.knowledge.forms import Generated, basis

NOW = datetime(2026, 10, 23, tzinfo=UTC)
TEXT = "NPU는 첫 결제일이 기준일인 유저다."
QUOTE = "NPU는 첫 결제일이 기준일인 유저"


def analysis(**update) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        summary="운영 정책과 용어",
        statements=[
            DocumentStatement(
                id="s1",
                kind="definition",
                term="NPU",
                text=TEXT,
                evidence=Evidence(segment=1, quote=QUOTE, start=0, end=len(QUOTE)),
            )
        ],
        class_proposals=[
            ClassProposal(
                name="team",
                label="팀",
                description="조직 단위",
                evidence=[Evidence(segment=0, quote="팀은", start=0, end=2)],
            )
        ],
    ).model_copy(update=update)


def written(item_kind, item_id, lang, label, description, words=None) -> Generated:
    found = next(i for i in items(analysis()) if (i.kind, i.id) == (item_kind, item_id))
    return Generated(
        kind=item_kind,
        id=item_id,
        lang=lang,
        basis=words or found.basis,
        label=label,
        description=description,
        synonyms=(),
    )


ENGLISH = [
    written("summary", "summary", "en", "", "Operating policy and terms"),
    written("statement", "s1", "en", "NPU", "An NPU is a user whose first payment day is the day."),
    written("concept", "team", "en", "Team", "An organizational unit"),
]


def test_only_the_words_are_items_never_quotes_ids_or_evidence():
    found = items(analysis())
    assert [(i.kind, i.id) for i in found] == [
        ("summary", "summary"),
        ("statement", "s1"),
        ("concept", "team"),
    ]
    said = " ".join(f"{i.label} {i.description} {' '.join(i.synonyms)}" for i in found)
    assert QUOTE not in said.replace(TEXT, "")  # the quote only as the statement's own text
    assert all(i.label != "d1" for i in found)


def test_each_language_is_kept_ready_or_said_preparing_never_the_base_words():
    languages = ("ko", "en", "ja")
    assert {lang for _, lang in missing(analysis(), languages)} == {"en", "ja"}
    done, dropped = with_generated(analysis(), ENGLISH, languages)
    assert dropped == 0
    assert done.statements[0].i18n["en"].description.startswith("An NPU")
    assert done.summary_i18n["en"].description == "Operating policy and terms"
    assert done.class_proposals[0].i18n["en"].label == "Team"
    assert done.texts is not None and done.texts.base == "ko"
    assert done.texts.languages == {"en": "ready", "ja": "preparing"}
    # What is missing is Japanese alone: a retry asks that, nothing prepared again.
    assert {lang for _, lang in missing(done, languages)} == {"ja"}
    # Nothing but the forms changed: the meaning, the evidence and the quotes stay.
    assert done.statements[0].evidence == analysis().statements[0].evidence
    assert done.statements[0].text == TEXT and done.summary == analysis().summary


def test_a_late_form_for_words_changed_since_is_dropped():
    stale = written("statement", "s1", "en", "NPU", "Old words", words=basis("NPU", "old", ()))
    done, dropped = with_generated(analysis(), [stale], ("ko", "en"))
    assert dropped == 1 and "en" not in done.statements[0].i18n
    assert done.texts is not None and done.texts.languages == {"en": "preparing"}


def test_the_analysis_before_lends_its_forms_for_the_same_words_only():
    before, _ = with_generated(analysis(), ENGLISH, ("ko", "en"))
    again = analysis(version=2)
    changed = again.model_copy(
        update={
            "statements": [again.statements[0].model_copy(update={"text": "다른 정의다."})],
        }
    )
    kept = reused(again, before)
    assert kept.statements[0].i18n["en"] == before.statements[0].i18n["en"]
    assert missing(kept, ("ko", "en")) == []
    moved = reused(changed, before)
    assert moved.statements[0].i18n == {}  # other words: asked again, never reused
    assert moved.summary_i18n["en"] == before.summary_i18n["en"]


def test_one_language_alone_is_ready_with_nothing_to_prepare():
    assert readiness(analysis(), ("ko",)) is not None
    assert readiness(analysis(), ("ko",)).languages == {}  # type: ignore[union-attr]
    assert missing(analysis(), ("ko",)) == []


def test_the_graph_keeps_the_base_comment_and_each_language_beside_it_for_evidence():
    done, _ = with_generated(analysis(), ENGLISH, ("ko", "en"))
    document = Document(
        id="d1",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
    )
    graph = document_graph(document, done, set(), "ko")
    plain = document_graph(document, analysis(), set(), "ko")
    # The base words are the one rdfs:comment as before: a release before reads the same.
    comments = {
        (str(s), str(o), o.language) for s, p, o in graph if str(p).endswith("rdf-schema#comment")
    }
    assert comments == {
        (str(s), str(o), o.language) for s, p, o in plain if str(p).endswith("rdf-schema#comment")
    }
    name = document_graph_name("p", "d1", 1)
    store = Dataset()
    context = store.graph(URIRef(name))
    for triple in graph:
        context.add(triple)
    rows = store.query(evidence_sparql([name], [], ["NPU"]))
    bindings = [
        {str(k): {"value": str(v)} for k, v in row.asdict().items() if v is not None}
        for row in rows
    ]
    [found] = read_evidence(bindings, ["NPU"])
    assert found.text == TEXT and found.quote == QUOTE
    assert found.texts == {"en": "An NPU is a user whose first payment day is the day."}
    # An analysis with no forms reads as before: no texts, the same evidence.
    bare = Dataset()
    other = bare.graph(URIRef(name))
    for triple in plain:
        other.add(triple)
    rows = bare.query(evidence_sparql([name], [], ["NPU"]))
    [same] = read_evidence(
        [
            {str(k): {"value": str(v)} for k, v in row.asdict().items() if v is not None}
            for row in rows
        ],
        ["NPU"],
    )
    assert same.texts == {} and same.model_dump(exclude={"texts"}) == found.model_dump(
        exclude={"texts"}
    )


def test_its_overview_relations_attributes_and_pages_are_prepared_too_and_mean_the_same():
    from core.documents.model import (
        Attribute,
        DocumentEntity,
        DocumentFinding,
        DocumentOverview,
        DocumentRelation,
        PageAnalysis,
    )
    from core.documents.texts import meaning_revision, page_words

    quote = Evidence(segment=0, quote="팀은", start=0, end=2)
    page = PageAnalysis(
        document_type="청구서",
        summary="1월 청구 요약",
        key_information=["총액 USD 22.13", " "],
        uncertainties=["주소가 흐림"],
    )
    read = analysis(
        overview=DocumentOverview(
            document_type="AWS 청구서",
            purpose="요금 청구",
            topics=["청구 기간"],
            findings=[DocumentFinding(text="총액은 USD 22.13이다", evidence=[quote])],
        ),
        entities=[
            DocumentEntity(
                id=f"e{n}",
                name="Amazon CloudWatch",
                concept="service",
                mentions=[quote],
                attributes=[Attribute(name="요금", value="USD 21.00", evidence=quote)],
            )
            for n in (1, 2)
        ],
        relations=[
            DocumentRelation(
                id="r1",
                subject="e1",
                predicate="bills",
                label="청구한다",
                object="e2",
                evidence=quote,
            )
        ],
        page_words=page_words([(0, page), (1, None)]),
    )
    texts = {i.id: i.description for i in items(read) if i.kind == "document_text"}
    # Each one text; an attribute's name once however many entities have it; a named
    # thing's name to show beside it (its own name is never changed); a value and an empty
    # line are not words to prepare.
    assert texts == {
        "entity/e1/name": "Amazon CloudWatch",
        "entity/e2/name": "Amazon CloudWatch",
        "overview/type": "AWS 청구서",
        "overview/purpose": "요금 청구",
        "overview/topic/0": "청구 기간",
        "overview/finding/0": "총액은 USD 22.13이다",
        "relation/r1": "청구한다",
        "attribute/요금": "요금",
        "page/0/document_type": "청구서",
        "page/0/summary": "1월 청구 요약",
        "page/0/key/0": "총액 USD 22.13",
        "page/0/doubt/0": "주소가 흐림",
    }
    kept = {i.id: i for i in items(read)}
    said = [
        Generated(
            kind="document_text", id=id_, lang="ja", basis=kept[id_].basis, label="",
            description=f"ja:{text}", synonyms=(),
        )
        for id_, text in texts.items()
    ]  # fmt: skip
    prepared, dropped = with_generated(read, said, ["ko", "ja"])
    assert dropped == 0
    assert not [i for i, _ in missing(prepared, ["ko", "ja"]) if i.kind == "document_text"]
    assert prepared.document_texts["page/0/summary"]["ja"].description == "ja:1월 청구 요약"
    # What it says is the same: a pin of it (meaning_revision) does not move.
    assert meaning_revision(prepared.model_dump(mode="json")) == meaning_revision(
        read.model_dump(mode="json")
    )
    # A page read again in other words is a new text: its form is for the words before.
    again = prepared.model_copy(
        update={"page_words": {**prepared.page_words, "page/0/summary": "2월"}}
    )
    assert ("document_text", "page/0/summary") in {
        (i.kind, i.id) for i, _ in missing(again, ["ko", "ja"])
    }


def test_a_label_written_for_a_statement_of_no_term_is_left_out_not_refused():
    from core.knowledge.forms import Item, generated_error, taking

    rule = Item("statement", "s9", "", "모든 도면은 예비 계획으로 시공용이 아니다.", (), {})
    sentence = "All drawings are preliminary plans and are not for construction purposes."
    # The translator gave a sentence as its label though none was asked: the form stands.
    assert generated_error(rule, sentence, sentence) == ""
    said = Generated(
        kind="statement", id="s9", lang="en", basis=rule.basis, label=sentence,
        description=sentence, synonyms=(),
    )  # fmt: skip
    forms, taken = taking(rule, {}, [said], "ko")
    assert taken == 1 and forms["en"].label == "" and forms["en"].description == sentence


def test_a_heading_over_defined_items_defines_its_word_as_them():
    """2026-12-01: "3. 핵심 지표" over 매출, 대여 건수, 미반납 건수 was read as three metrics
    and no word for them; asked "핵심지표로 정리해줘", the engine chose four of its own."""
    from core.documents.extract import heading_definitions
    from core.documents.model import DocumentStatement, Evidence, Segment

    text = (
        "# 3. 핵심 지표\n\n매출: 결제 금액의 합계입니다.\n\n대여 건수: 대여 기록의 수입니다.\n\n"
        "미반납 건수: 반납일이 비어 있는 대여의 수입니다."
    )
    section = Segment(index=5, kind="section", title="3. 핵심 지표", text=text)
    topic = Segment(
        index=3, kind="section", title="1. 목적", text="# 1. 목적\n\n맞춥니다: 이름과 기준을."
    )

    def said(term, segment=5):
        return DocumentStatement(
            id=f"s-{term}", kind="metric", term=term, text=f"{term}은 …",
            evidence=Evidence(segment=segment, quote=term, start=0, end=len(term)),
        )  # fmt: skip

    read = [said("매출"), said("대여 건수", 0), said("미반납 건수")]
    [made] = heading_definitions([section, topic], read, "p-")
    assert (made.kind, made.term) == ("definition", "핵심 지표")
    assert made.text == "핵심 지표는 매출, 대여 건수, 미반납 건수이다."
    assert (
        made.evidence.segment == 5
        and section.text[made.evidence.start : made.evidence.end] == "3. 핵심 지표"
    )
    # Already defined by the reading: not made again; one item alone is no group.
    assert heading_definitions([section], [*read, said("핵심 지표")], "p-") == []
    assert heading_definitions([section], [said("매출")], "p-") == []
