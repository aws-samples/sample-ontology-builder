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
