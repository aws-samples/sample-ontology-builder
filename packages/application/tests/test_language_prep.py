"""Words prepared in the project's languages where they are made, read as they are kept:
a document's analysis (application/documents/analysis_texts.py), its definitions as
proposals (document_definitions: the card, the candidate and its case) and the decisions
an analysis registers (candidate_texts.CandidateTexts). Synthetic documents and knowledge;
the translator is a fake that counts what it is asked."""

from datetime import UTC, datetime

import pytest
from pydantic import BaseModel

from application.artifacts import InMemoryArtifactStore
from application.documents.analysis_texts import prepared, same_meaning
from application.knowledge import candidate_texts
from application.knowledge.display_texts import TextPreparer
from application.knowledge.document_definitions import CONTEXT, Comparer, card_view, pending
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.analysis.interpret import Filter
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.edit import MetricAdd, MetricDefinition
from core.knowledge.forms import Generated, basis
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TextForm,
)
from core.knowledge.translate import Batch

NOW = datetime(2026, 10, 23, tzinfo=UTC)
PROJECT = "p"
LANGUAGES = ("ko", "en", "ja")
WORD = "활성 거래처"
MEANING = "최근 90일 안에 승인된 구매 주문이 한 건 이상 있는 거래처"
ACTIVE = MetricKnowledge(
    id="shop.vendor.active_vendors",
    name="active_vendors",
    label="활성 거래처",
    table="shop.vendor",
    aggregation="count_distinct",
    target_column="vendor_id",
    filters=[Filter(column="active_flag", op="=", value="Y")],
    time_column=None,
)
# The document's definition read onto the catalog: a structure other than the metric's.
COMPARER = Comparer(
    structure=lambda _s, _t, _w, _m: StructuredDefinition(
        mapped=True, table="shop.vendor", aggregation="count_distinct", column="vendor_id"
    )
)


class Translator:
    """A fake translator: each item's words said in each language asked, but the
    languages in `refuse`; every call kept."""

    def __init__(self, refuse: set[str] | None = None) -> None:
        self.calls: list[list[tuple[str, str, tuple[str, ...]]]] = []
        self.refuse = refuse or set()

    def __call__(self, items, base):
        self.calls.append([(i.kind, i.id, tuple(langs)) for i, langs in items])
        forms = [
            Generated(
                kind=item.kind,
                id=item.id,
                lang=lang,
                basis=item.basis,
                label=f"{item.label}[{lang}]" if item.label else "",
                description=f"{item.description}[{lang}]" if item.description else "",
                synonyms=(),
            )
            for item, langs in items
            for lang in langs
            if lang not in self.refuse
        ]
        return Batch(forms=forms, error="refused" if self.refuse else "")

    def asked(self) -> set[tuple[str, str, str]]:
        return {(k, i, lang) for call in self.calls for k, i, langs in call for lang in langs}


def snapshot() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id=PROJECT,
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="shop.vendor",
                database="shop",
                name="vendor",
                source_id="s",
                rows=100,
                columns=[
                    ColumnKnowledge(name="vendor_id", type="string"),
                    ColumnKnowledge(name="active_flag", type="string"),
                ],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[ACTIVE],
    )


def document() -> Document:
    return Document(
        id="doc-policy",
        project_id=PROJECT,
        name="구매 정책.pdf",
        media_type="application/pdf",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
        sha256="ab" * 32,
    )


def analysis(version: int = 1, text: str = MEANING) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id=PROJECT,
        document_id="doc-policy",
        version=version,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1,
        summary="구매 정책과 용어",
        statements=[
            DocumentStatement(
                id="s1",
                kind="definition",
                term=WORD,
                text=text,
                evidence=Evidence(segment=0, quote=text, start=0, end=len(text)),
            ),
            DocumentStatement(
                id="s2",
                kind="fact",
                text="구매본부가 승인한다.",
                evidence=Evidence(segment=1, quote="구매본부가", start=0, end=5),
            ),
        ],
    )


def intake(translate=None) -> ExpansionIntake:
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    publish_version(
        artifacts, knowledge, snapshot(), origin="test", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    texts = (
        candidate_texts.CandidateTexts(TextPreparer(translate, "m"), lambda _p: LANGUAGES)
        if translate is not None
        else None
    )
    return ExpansionIntake(
        registry, identifiers=InMemoryIdentifierRepository(), knowledge=knowledge, texts=texts
    )


def test_an_analysis_keeps_each_language_its_words_were_prepared_in():
    translate = Translator()
    done, said = prepared(TextPreparer(translate, "m"), analysis(), LANGUAGES)
    assert said.failed == 0 and len(translate.calls) == 1
    [definition, fact] = done.statements
    assert definition.i18n["en"].label == f"{WORD}[en]"
    assert definition.i18n["ja"].description == f"{MEANING}[ja]"
    assert fact.i18n["en"].description == "구매본부가 승인한다.[en]" and not fact.i18n["en"].label
    assert done.summary_i18n["ja"].description == "구매 정책과 용어[ja]"
    assert done.texts is not None and done.texts.languages == {"en": "ready", "ja": "ready"}
    # Only the words were asked: no quote, evidence location or id beyond the item's own.
    assert translate.asked() == {
        (kind, id_, lang)
        for kind, id_ in (("summary", "summary"), ("statement", "s1"), ("statement", "s2"))
        for lang in ("en", "ja")
    }
    assert same_meaning(analysis(), done)


def test_a_language_that_fails_keeps_the_others_and_alone_is_asked_again():
    first = Translator(refuse={"ja"})
    done, said = prepared(TextPreparer(first, "m"), analysis(), LANGUAGES)
    assert said.failed == 3 and said.errors == ["refused"]
    assert done.texts is not None and done.texts.languages == {"en": "ready", "ja": "preparing"}
    assert all("en" in s.i18n and "ja" not in s.i18n for s in done.statements)
    again = Translator()
    finished, _ = prepared(TextPreparer(again, "m"), done, LANGUAGES)
    # The retry asks Japanese alone; English, prepared for the same words, is kept.
    assert {lang for _, _, lang in again.asked()} == {"ja"}
    assert finished.statements[0].i18n["en"] == done.statements[0].i18n["en"]
    assert finished.texts is not None and finished.texts.languages["ja"] == "ready"
    # Prepared whole, a third preparation asks nothing.
    idle = Translator()
    assert prepared(TextPreparer(idle, "m"), finished, LANGUAGES)[0] == finished
    assert idle.calls == []


def test_a_reanalysis_reuses_the_words_it_had_and_asks_only_for_words_changed():
    before, _ = prepared(TextPreparer(Translator(), "m"), analysis(), LANGUAGES)
    translate = Translator()
    changed = analysis(version=2, text="승인된 구매 주문이 있는 거래처")
    after, _ = prepared(TextPreparer(translate, "m"), changed, LANGUAGES, previous=before)
    assert translate.asked() == {("statement", "s1", "en"), ("statement", "s1", "ja")}
    assert after.statements[1].i18n == before.statements[1].i18n


def test_a_late_answer_for_words_changed_since_is_not_written_over_them():
    late = Generated(
        kind="statement",
        id="s1",
        lang="en",
        basis=basis(WORD, "an older meaning", ()),
        label="Active vendor",
        description="An older meaning",
        synonyms=(),
    )

    def answers(items, base):
        return Batch(forms=[late])

    done, _ = prepared(TextPreparer(answers, "m"), analysis(), ("ko", "en"))
    assert "en" not in done.statements[0].i18n
    assert done.texts is not None and done.texts.languages == {"en": "preparing"}


def test_without_a_translator_nothing_is_asked_and_every_other_language_is_preparing():
    done, said = prepared(None, analysis(), LANGUAGES)
    assert said.forms == [] and done.texts is not None
    assert done.texts.languages == {"en": "preparing", "ja": "preparing"}


def registry_rows(registry: ExpansionRegistry) -> dict[str, object]:
    """Every registry row but the kept texts: what a decision, a candidate and its case
    are."""
    rows, after = [], ""
    while True:
        page, after_next = registry.records.page(PROJECT, "", 100, after)
        rows += page
        if after_next is None:
            break
        after = after_next
    found = {}
    for row in rows:
        if row.key.startswith(candidate_texts.KEY):
            continue
        data = dict(row.data)
        for stamp in ("created_at", "updated_at", "changed_at"):
            data.pop(stamp, None)
        found[row.key] = data
    return found


def without_texts(rows: dict[str, object]) -> dict[str, object]:
    """The rows with the definitions' forms taken out of their cards and pending notes."""
    import copy

    found = copy.deepcopy(rows)
    for data in found.values():
        assert isinstance(data, dict)
        for d in (data.get("definition") or {}).get("alternatives", []):
            d.pop("i18n", None)
        if isinstance(data.get("definition"), dict) and "word" not in data["definition"]:
            data["definition"].pop("i18n", None)
    return found


def test_a_definition_carries_its_words_from_the_analysis_to_the_card_list_and_detail():
    words, _ = prepared(TextPreparer(Translator(), "m"), analysis(), LANGUAGES)
    plain, worded = intake(), intake()
    ids = plain.document(document(), analysis(), comparer=COMPARER)
    same = worded.document(document(), words, comparer=COMPARER)
    assert len(ids) == len(same) == 1
    # The same candidates, cases, decision and its premises: the words changed nothing
    # but what is shown (their ids are each registry's own).
    plain_rows, worded_rows = registry_rows(plain.registry), registry_rows(worded.registry)
    assert len(plain_rows) == len(worded_rows)
    [plain_card] = [d for k, d in plain_rows.items() if k.startswith(CONTEXT)]
    [worded_card] = [d for k, d in worded_rows.items() if k.startswith(CONTEXT)]
    assert plain_card["need"] == worded_card["need"]  # type: ignore[index]
    assert plain_card["disposition"] == worded_card["disposition"]  # type: ignore[index]
    [alternative] = worded_card["definition"]["alternatives"]  # type: ignore[index]
    [bare] = plain_card["definition"]["alternatives"]  # type: ignore[index]
    assert {
        k: v for k, v in alternative.items() if k not in {"i18n", "case_id", "candidate_id"}
    } == {k: v for k, v in bare.items() if k not in {"i18n", "case_id", "candidate_id"}}
    candidate = worded.registry.candidate(PROJECT, same[0])
    assert candidate.model_dump(exclude={"id", "case_id", "created_at", "updated_at"}) == (
        plain.registry.candidate(PROJECT, ids[0]).model_dump(
            exclude={"id", "case_id", "created_at", "updated_at"}
        )
    )
    # The same words from the analysis to the card (the decision box) ...
    card = card_view(snapshot(), worded_card, LANGUAGES)  # type: ignore[arg-type]
    assert card is not None
    [shown] = card["documents"]
    assert shown["meaning"] == MEANING
    assert shown["texts"]["forms"]["en"]["description"] == f"{MEANING}[en]"
    assert shown["texts"]["forms"]["ja"]["label"] == f"{WORD}[ja]"
    assert shown["texts"]["languages"] == {"en": "ready", "ja": "ready"}
    bare_card = card_view(snapshot(), plain_card, LANGUAGES)  # type: ignore[arg-type]
    assert bare_card is not None
    assert bare_card["documents"][0]["texts"]["languages"] == {"en": "preparing", "ja": "preparing"}
    # ... to the review list (the case) and its detail (the candidate) ...
    held = candidate_texts.read(worded.registry.records, PROJECT, [candidate.id, candidate.case_id])
    case = worded.registry.review(PROJECT, candidate.case_id)
    listed = candidate_texts.view(held.get(case.id), (case.target, "", ()), LANGUAGES)
    assert listed["languages"] == {"en": "ready", "ja": "ready"}
    assert listed["forms"]["en"]["label"] == f"{WORD}[en]"
    detail = candidate_texts.view(held.get(candidate.id), (WORD, MEANING, ()), LANGUAGES)
    assert detail["forms"]["en"]["description"] == f"{MEANING}[en]"
    # ... and to what a question reads while it is undecided.
    [undecided] = pending(worded.registry.records, PROJECT)
    assert undecided.i18n["en"].description == f"{MEANING}[en]"
    # A document read without its words prepared: the list says each language preparing.
    bare_texts = candidate_texts.read(plain.registry.records, PROJECT, [ids[0]])
    assert bare_texts == {}
    view = candidate_texts.view(None, (WORD, MEANING, ()), LANGUAGES)
    assert view["languages"] == {"en": "preparing", "ja": "preparing"} and view["forms"] == {}


def test_the_same_document_registered_again_with_its_words_writes_no_new_candidate():
    found = intake()
    ids = found.document(document(), analysis(), comparer=COMPARER)
    before = registry_rows(found.registry)
    words, _ = prepared(TextPreparer(Translator(), "m"), analysis(), LANGUAGES)
    # The same analysis, its words prepared since (the backfill): no conflict, no new
    # candidate, the case not reopened, the decision's premises the same.
    assert found.document(document(), words, comparer=COMPARER) == ids
    after = registry_rows(found.registry)
    assert without_texts(after) == without_texts(before)
    held = candidate_texts.read(found.registry.records, PROJECT, ids)
    assert held[ids[0]].forms["en"].label == f"{WORD}[en]"


def test_document_connections_read_prepared_forms_for_the_observed_words():
    from application.knowledge.document_definitions import compared_in

    found = intake()
    [candidate] = found.document(document(), analysis(), comparer=COMPARER)

    def compared():
        [row] = compared_in(found.registry, document())
        return row["definition"]

    assert compared().meaning == MEANING
    assert compared().i18n == {}
    translated, _ = prepared(TextPreparer(Translator(), "m"), analysis(), LANGUAGES)
    assert found.document(document(), translated, comparer=COMPARER) == [candidate]
    assert compared().i18n["en"].description == f"{MEANING}[en]"
    assert compared().i18n["ja"].label == f"{WORD}[ja]"

    changed = basis(WORD, "Another definition", ())
    existing = compared().i18n["en"]
    candidate_texts.put(
        found.registry.records,
        PROJECT,
        candidate,
        changed,
        {"en": existing.model_copy(update={"basis": changed})},
    )
    assert compared().i18n == {}


def test_a_proposals_kept_words_are_never_written_over_by_other_words():
    records = InMemoryExpansionRepository()
    now = basis(WORD, MEANING, ())
    english = TextForm(label="Active vendor", description="d", origin="generated", basis=now)
    assert candidate_texts.put(records, PROJECT, "c1", now, {"en": english})
    # A late answer for other words is not taken; a language held for the same words is
    # kept, a missing one added.
    stale = english.model_copy(update={"basis": basis(WORD, "old", ()), "label": "Old"})
    assert not candidate_texts.put(records, PROJECT, "c1", now, {"en": stale})
    other = english.model_copy(update={"label": "Other"})
    japanese = english.model_copy(update={"label": "アクティブ取引先"})
    assert candidate_texts.put(records, PROJECT, "c1", now, {"en": other, "ja": japanese})
    held = candidate_texts.read(records, PROJECT, ["c1"])["c1"]
    assert (
        held.forms["en"].label == "Active vendor" and held.forms["ja"].label == "アクティブ取引先"
    )
    # A proposal whose words changed shows none of the old ones: its languages preparing.
    view = candidate_texts.view(held, (WORD, "다른 정의", ()), ("ko", "en"))
    assert view["forms"] == {} and view["languages"] == {"en": "preparing"}


def test_an_analysis_decision_reuses_the_knowledge_words_and_asks_only_for_new_ones():
    translate = Translator()
    found = intake(translate)
    texts = found.texts
    assert texts is not None
    known = snapshot()
    english = TextForm(
        label="Active vendors",
        description="",
        origin="generated",
        basis=basis(ACTIVE.label, ACTIVE.description, ACTIVE.synonyms),
    )
    known = known.model_copy(
        update={"metrics": [ACTIVE.model_copy(update={"i18n": {"en": english}})]}
    )
    same_words = MetricAdd(
        table=ACTIVE.table,
        name=ACTIVE.name,
        definition=MetricDefinition.model_validate(
            ACTIVE.model_dump(include=set(MetricDefinition.model_fields)) | {"filters": []}
        ),
    )
    written = texts.prepare(
        found.registry.records,
        PROJECT,
        [("candidate-1", same_words.model_dump(mode="json"))],
        known,
    )
    assert written == 1
    # English was the knowledge's for the same words: Japanese alone was asked.
    assert translate.asked() == {("metric", "candidate-1", "ja")}
    held = candidate_texts.read(found.registry.records, PROJECT, ["candidate-1"])["candidate-1"]
    assert held.forms["en"] == english and held.forms["ja"].label == f"{ACTIVE.label}[ja]"
    # Prepared again, nothing is asked and nothing written.
    assert (
        texts.prepare(
            found.registry.records, PROJECT, [("candidate-1", same_words.model_dump(mode="json"))]
        )
        == 0
    )
    assert len(translate.calls) == 1


@pytest.mark.parametrize("languages", [("ko",), ("en",)])
def test_a_project_of_one_language_asks_nothing(languages):
    translate = Translator()
    done, _ = prepared(TextPreparer(translate, "m"), analysis(), languages)
    assert translate.calls == [] and done.texts is not None and done.texts.languages == {}


def stored_document():
    """A published document of the analysis above, in memory: its record, its analysis
    and a pipeline that prepares its words (a fake translator) and loads its graph."""
    from adapters.models.document_pipeline import document_client
    from adapters.warehouse.analysis import source_query
    from application.documents.document_pipeline import DocumentPipeline
    from application.documents.document_store import (
        InMemoryDocumentFiles,
        InMemoryDocumentRepository,
        save_analysis,
    )

    documents, files = InMemoryDocumentRepository(), InMemoryDocumentFiles()
    documents.put(document())
    save_analysis(files, analysis())
    translate, loaded = Translator(), []
    pipeline = DocumentPipeline(
        documents,
        files,
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        "m",
        graph_loader=lambda *args: loaded.append(args),
        query_factory=source_query,
        model_client=document_client,
        languages=lambda _p: LANGUAGES,
        texts=TextPreparer(translate, "m"),
    )
    return documents, files, pipeline, translate, loaded


def test_the_backfill_counts_without_asking_or_writing_and_writes_words_alone_when_applied():
    from application.documents.document_store import load_analysis
    from application.documents.texts_backfill import backfill
    from application.knowledge.document_definitions import with_texts

    documents, files, pipeline, translate, loaded = stored_document()
    found = intake()
    found.document(document(), analysis(), comparer=COMPARER)
    records = found.registry.records
    before = registry_rows(found.registry)
    lines: list[str] = []
    counted = backfill(
        [PROJECT, "other"],
        lambda p: LANGUAGES if p == PROJECT else ("ko",),
        documents,
        files,
        records,
        apply=False,
        prepare_document=pipeline.prepare_texts,
        say=lines.append,
    )
    # A dry run: the scope said, nothing asked, nothing written.
    assert counted.totals() == {
        "documents": 1,
        "documents_missing": 1,
        "forms_missing": 6,
        "carry_missing": 0,
        "decisions": 0,
        "decisions_missing": 0,
        "written": 0,
        "failed": 0,
    }
    assert "other" not in counted.projects  # one language: nothing to prepare
    assert translate.calls == [] and loaded == []
    assert load_analysis(files, PROJECT, "doc-policy", 1) == analysis()
    applied = backfill(
        [PROJECT],
        lambda _p: LANGUAGES,
        documents,
        files,
        records,
        apply=True,
        prepare_document=pipeline.prepare_texts,
        carry_definitions=lambda d, a: with_texts(records, d, a),
        say=lines.append,
    )
    assert applied.totals()["failed"] == 0 and applied.totals()["written"] > 0
    after = load_analysis(files, PROJECT, "doc-policy", 1)
    assert same_meaning(analysis(), after)
    assert after.texts is not None and after.texts.languages == {"en": "ready", "ja": "ready"}
    assert len(loaded) == 1  # its graph written again with the words, once
    # The card, its candidate and case: the same decision, now with the words.
    rows = registry_rows(found.registry)
    assert without_texts(rows) == without_texts(before)
    [card] = [d for k, d in rows.items() if k.startswith(CONTEXT)]
    [alternative] = card["definition"]["alternatives"]  # type: ignore[index]
    assert alternative["i18n"]["en"]["description"] == f"{MEANING}[en]"
    [candidate_id] = [d["id"] for k, d in rows.items() if k.startswith("CANDIDATE#")]  # type: ignore[index]
    assert candidate_texts.read(records, PROJECT, [candidate_id])[candidate_id].forms["ja"]
    # Again: nothing left to ask.
    calls = len(translate.calls)
    again = backfill(
        [PROJECT],
        lambda _p: LANGUAGES,
        documents,
        files,
        records,
        apply=True,
        prepare_document=pipeline.prepare_texts,
        say=lines.append,
    )
    assert again.totals()["documents_missing"] == 0 and len(translate.calls) == calls


def test_a_document_analyzed_again_meanwhile_is_left_to_its_own_preparation():
    documents, files, pipeline, _translate, loaded = stored_document()
    documents.put(document().model_copy(update={"analysis_version": 2}))
    from application.documents.document_store import save_analysis

    save_analysis(files, analysis(version=2))
    real_get = documents.get
    seen = {"n": 0}

    def moving(project, id_):
        seen["n"] += 1
        found = real_get(project, id_)
        # Read first at version 2, then a third analysis lands before the write.
        if seen["n"] > 1 and found is not None:
            return found.model_copy(update={"analysis_version": 3})
        return found

    documents.get = moving  # type: ignore[method-assign]
    done = pipeline.prepare_texts(PROJECT, "doc-policy")
    assert done["skipped"] == "analyzed again" and loaded == []


def test_a_language_added_since_a_decision_was_prepared_is_asked_by_the_backfill():
    """A decision prepared in English before Japanese was added is
    missing Japanese, though its kept texts are there: the backfill asks for it."""
    import json

    from application.documents.document_store import (
        InMemoryDocumentFiles,
        InMemoryDocumentRepository,
    )
    from application.documents.texts_backfill import backfill

    found = intake()
    change = MetricAdd(
        table=ACTIVE.table,
        name=ACTIVE.name,
        definition=MetricDefinition.model_validate(
            ACTIVE.model_dump(include=set(MetricDefinition.model_fields))
        ),
    )
    candidate = found.registry.observe(
        PROJECT,
        change,
        source_kind="analysis",
        source_id="s",
        content_version="1",
        locator="metric",
        extractor="test",
        run_id="r",
        knowledge_version=1,
    )
    value = json.loads(found.registry.artifacts.get_json(candidate.payload_key))
    records = found.registry.records
    english = candidate_texts.CandidateTexts(
        TextPreparer(Translator(), "m"), lambda _: ("ko", "en")
    )
    english.prepare(records, PROJECT, [(candidate.id, value)])

    def languages():
        held = candidate_texts.read(records, PROJECT, [candidate.id]).get(candidate.id)
        return candidate_texts.view(held, candidate_texts.words_of(value), LANGUAGES)["languages"]

    assert languages() == {"en": "ready", "ja": "preparing"}
    translate = Translator()
    run = dict(
        documents=InMemoryDocumentRepository(),
        files=InMemoryDocumentFiles(),
        records=records,
        decisions=candidate_texts.CandidateTexts(TextPreparer(translate, "m"), lambda _: LANGUAGES),
        payload=lambda key: json.loads(found.registry.artifacts.get_json(key)),
        say=lambda _: None,
    )
    counted = backfill([PROJECT], lambda _: LANGUAGES, apply=False, **run)  # type: ignore[arg-type]
    assert counted.totals()["decisions_missing"] == 1 and translate.calls == []
    backfill([PROJECT], lambda _: LANGUAGES, apply=True, **run)  # type: ignore[arg-type]
    assert translate.asked() == {("metric", candidate.id, "ja")}
    assert languages() == {"en": "ready", "ja": "ready"}
    again = backfill([PROJECT], lambda _: LANGUAGES, apply=True, **run)  # type: ignore[arg-type]
    assert again.totals()["decisions_missing"] == 0 and len(translate.calls) == 1


def test_a_carry_that_failed_after_the_words_were_kept_is_done_by_the_next_backfill():
    """The words kept on the analysis, carrying them to its cards
    failed; the next backfill carries them (the analysis itself misses nothing)."""
    from application.documents.document_store import load_analysis
    from application.documents.texts_backfill import backfill
    from application.knowledge.document_definitions import with_texts

    documents, files, pipeline, translate, _loaded = stored_document()
    found = intake()
    found.document(document(), analysis(), comparer=COMPARER)
    records = found.registry.records

    def card_languages():
        rows, _ = records.page(PROJECT, CONTEXT, 100, "")
        shown = card_view(snapshot(), rows[0].data, LANGUAGES)
        assert shown is not None
        return shown["documents"][0]["texts"]["languages"]

    def interrupted(*_):
        raise RuntimeError("connection lost after the analysis's words were kept")

    run = dict(
        documents=documents,
        files=files,
        records=records,
        prepare_document=pipeline.prepare_texts,
        say=lambda _: None,
    )
    first = backfill(
        [PROJECT], lambda _: LANGUAGES, apply=True, carry_definitions=interrupted, **run
    )  # type: ignore[arg-type]
    assert first.totals()["failed"] == 1
    saved = load_analysis(files, PROJECT, "doc-policy", 1)
    assert saved.texts is not None and saved.texts.languages == {"en": "ready", "ja": "ready"}
    assert card_languages() == {"en": "preparing", "ja": "preparing"}
    # Counted as left to carry, though no word is missing.
    carried: list[str] = []

    def carry(d, a):
        carried.append(d.id)
        return with_texts(records, d, a)

    counted = backfill([PROJECT], lambda _: LANGUAGES, apply=False, carry_definitions=carry, **run)  # type: ignore[arg-type]
    assert counted.totals()["forms_missing"] == 0 and counted.totals()["carry_missing"] == 1
    calls = len(translate.calls)
    second = backfill([PROJECT], lambda _: LANGUAGES, apply=True, carry_definitions=carry, **run)  # type: ignore[arg-type]
    assert second.totals()["failed"] == 0 and carried == ["doc-policy"]
    assert card_languages() == {"en": "ready", "ja": "ready"}
    assert len(translate.calls) == calls  # nothing asked again
    third = backfill([PROJECT], lambda _: LANGUAGES, apply=True, carry_definitions=carry, **run)  # type: ignore[arg-type]
    assert third.totals()["carry_missing"] == 0 and carried == ["doc-policy"]


def test_a_graph_that_failed_after_the_words_were_kept_is_written_by_the_next_run():
    """The analysis's words saved, its graph load failed: the next
    preparation writes the graph, asking nothing again."""
    _documents, _files, pipeline, translate, loaded = stored_document()
    pipeline.graph_loader = lambda *args: (_ for _ in ()).throw(RuntimeError("load failed"))
    with pytest.raises(RuntimeError):
        pipeline.prepare_texts(PROJECT, "doc-policy")
    calls = len(translate.calls)
    pipeline.graph_loader = lambda *args: loaded.append(args)
    done = pipeline.prepare_texts(PROJECT, "doc-policy")
    assert done["graph"] is True and done["written"] == 0 and len(loaded) == 1
    assert len(translate.calls) == calls
    assert pipeline.prepare_texts(PROJECT, "doc-policy")["graph"] is False
    assert len(loaded) == 1


def test_a_definition_whose_kept_texts_failed_to_write_is_written_again():
    """The card took the words, its candidate's kept texts did not (a failed write):
    carrying again writes those alone."""
    from application.knowledge.document_definitions import with_texts

    words, _ = prepared(TextPreparer(Translator(), "m"), analysis(), LANGUAGES)
    found = intake()
    [candidate_id] = found.document(document(), analysis(), comparer=COMPARER)
    records = found.registry.records
    real = candidate_texts.put
    failing = {"on": True}

    def put(*args, **kwargs):
        if failing["on"]:
            raise RuntimeError("write failed")
        return real(*args, **kwargs)

    candidate_texts.put = put  # type: ignore[assignment]
    try:
        with pytest.raises(RuntimeError):
            with_texts(records, document(), words)
        assert candidate_texts.read(records, PROJECT, [candidate_id]) == {}
        failing["on"] = False
        assert with_texts(records, document(), words) >= 1
    finally:
        candidate_texts.put = real  # type: ignore[assignment]
    assert candidate_texts.read(records, PROJECT, [candidate_id])[candidate_id].forms["ja"]
    assert with_texts(records, document(), words) == 0


def test_a_graph_written_again_with_its_words_reads_the_knowledge_its_analysis_was_read_on():
    """Its relations are approved as when it was published (the knowledge it was read
    on), never by the knowledge active now."""
    _, _, pipeline, _, loaded = stored_document()
    asked = []
    read_on = pipeline._read_on

    def now(_project):
        raise AssertionError("the graph was written against the knowledge now")

    pipeline._snapshot = now
    pipeline._read_on = lambda project, version: asked.append(version) or read_on(project, version)
    pipeline.prepare_texts(PROJECT, "doc-policy")
    assert len(loaded) == 1 and asked == [analysis().knowledge_version]


class Definition(BaseModel):
    synonyms: list[str]


# A definition the registry kept, its synonyms one text the document wrote. ASCII: the line
# is JSON written in ASCII, where a word in Korean is escaped, never found as written.
KEPT = {"synonyms": "Active Vendor Policy"}


class Unreadable:
    """A registration reading a definition that does not validate: its error's own message
    quotes the words it holds (`input_value=...`)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []

    def document(self, document, analysis, comparer=None, *, again=False):
        self.calls.append((document.id, again))
        Definition.model_validate(KEPT)


def test_registering_again_on_a_record_that_does_not_validate_says_its_fields_never_their_values(
    caplog,
):
    """A document's definitions registered again on the active knowledge
    (DocumentPipeline.register_again): a registration that fails is said by where and how
    each check failed."""
    import json

    _, _, pipeline, _, _ = stored_document()
    expansion = Unreadable()
    pipeline.expansion = expansion
    assert pipeline.register_again(PROJECT, "doc-policy") is False
    assert expansion.calls == [("doc-policy", True)]
    failed = [
        json.loads(r.getMessage().removeprefix("document.registered_again_failed "))
        for r in caplog.records
        if r.getMessage().startswith("document.registered_again_failed ")
    ]
    assert failed == [
        {
            "project": PROJECT,
            "document": "doc-policy",
            "error": "ValidationError: 1 validation error: synonyms [type=list_type]",
        }
    ]
    assert "Active Vendor Policy" not in caplog.text


def test_web_language_choices_and_translations_cover_project_languages():
    import re
    from pathlib import Path

    from core.languages import LANGUAGES as supported
    from core.response_language import response_instruction

    web = Path(__file__).resolve().parents[2] / "apps/web/src"
    choices = (
        (web / "lib/knowledge.ts").read_text().split("export const KNOWLEDGE_LANGUAGES:", 1)[1]
    )
    assert tuple(re.findall(r"'([^']+)'", choices.split(";", 1)[0])) == supported
    dialog = (web / "pages/projects/CreateProjectDialog.tsx").read_text()
    for language in supported:
        assert response_instruction(language)
        key = f"language{language.capitalize()}"
        assert f"'create.{key}'" in dialog
        for locale in supported:
            labels = (web / f"i18n/locales/{locale}/projects.ts").read_text()
            assert re.search(rf"{key}:\s*'[^']+'", labels)
