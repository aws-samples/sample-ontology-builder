import json
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import document_pipeline as pipeline_module
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_queue import QueueTurns, job_of, queued
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    original_key,
)
from application.documents.knowledge_input import capture_basis, input_key, input_snapshot
from application.knowledge.change_store import InMemoryChangeRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.extract import Extraction
from core.documents.model import Document, PageAnalysis
from core.documents.reading import SegmentReading
from core.knowledge.model import Concept, KnowledgeSnapshot


@pytest.fixture
def world():
    files, artifacts = InMemoryDocumentFiles(), InMemoryArtifactStore()
    knowledge, documents = InMemoryKnowledgeRepository(), InMemoryDocumentRepository()
    pipeline = DocumentPipeline(
        documents,
        files,
        artifacts,
        knowledge,
        InMemoryChangeRepository(),
        "fake",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: pytest.fail("This test must not call a model"),
        read_text=lambda segment, context, whole: SegmentReading(
            page=PageAnalysis(summary=segment.text),
            pieces=[([segment], Extraction(summary=segment.text))],
        ),
    )
    document = Document(
        id="doc",
        project_id="p",
        name="memo.md",
        media_type="text/markdown",
        uploaded_by="editor",
        uploaded_at=datetime.now(UTC),
    )
    documents.put(document)
    files.write(
        original_key(document),
        b"# First\nFirst section.\n\n# Second\nSecond section.",
        "text/markdown",
    )
    return pipeline, document


def publish(pipeline, number):
    previous = pipeline.knowledge.active("p")
    return publish_version(
        pipeline.artifacts,
        pipeline.knowledge,
        KnowledgeSnapshot(
            project_id="p",
            version=number,
            created_at=datetime.now(UTC),
            analysis_runs=[],
            tables=[],
            joins=[],
            code_domains=[],
            metrics=[],
            concepts=[Concept(name=f"epoch_{number}", label=f"Epoch {number}")],
        ),
        origin="test",
        applied="approved",
        replaces=previous.version if previous else None,
    )


def enqueue(pipeline, document):
    started = queued(document, 1, knowledge_basis=capture_basis(pipeline.knowledge, "p"))
    pipeline.documents.start(started, document.status)
    return job_of(started)


def begin(pipeline, job):
    turn = QueueTurns(pipeline.documents, lambda _: None).claim(job)
    assert turn["run"]
    return {
        "project_id": "p",
        "document_id": "doc",
        "request": {"started_at": turn["input"]["started_at"]},
    }


@pytest.mark.parametrize("had_knowledge", [False, True])
def test_admission_basis_survives_queue_wait_batches_and_publication(
    world, monkeypatch, had_knowledge
):
    pipeline, document = world
    if had_knowledge:
        publish(pipeline, 1)
    job = enqueue(pipeline, document)
    publish(pipeline, 2)
    event = begin(pipeline, job)
    prepared = pipeline.prepare(event)
    batches = pipeline.batches({**event, **prepared})["batches"]
    contexts = []
    read = pipeline.read_text

    def reading(segment, context, whole):
        contexts.append(context)
        return read(segment, context, whole)

    pipeline.read_text = reading
    results = []
    for i, batch in enumerate(batches):
        results.append(pipeline.extract({**event, "version": prepared["version"], **batch}))
        if i == 0:
            publish(pipeline, 3)
    publish(pipeline, 4)
    resolved_on = []
    resolve = pipeline_module.resolve

    def resolving(parts, snapshot, *args, **kwargs):
        resolved_on.append(snapshot.version if snapshot else None)
        return resolve(parts, snapshot, *args, **kwargs)

    monkeypatch.setattr(pipeline_module, "resolve", resolving)
    proposed_on = []
    propose = pipeline._propose

    def proposing(doc, analysis, snapshot):
        proposed_on.append(snapshot.version)
        return propose(doc, analysis, snapshot)

    monkeypatch.setattr(pipeline, "_propose", proposing)
    pipeline.publish({**event, "version": prepared["version"], "batches": results})
    expected = 1 if had_knowledge else None
    analysis = load_analysis(pipeline.files, "p", "doc", prepared["version"])
    assert analysis.knowledge_version == expected
    assert len(contexts) == 2
    assert all(
        [c["name"] for c in ctx["concepts"]] == (["epoch_1"] if had_knowledge else [])
        for ctx in contexts
    )
    assert resolved_on == [expected]
    assert proposed_on == []
    receipt = json.loads(pipeline.files.get_json(input_key("p", "doc", prepared["version"])))
    assert receipt["knowledge_version"] == expected
    assert receipt["analysis_version"] == analysis.version


def test_new_attempt_takes_a_new_basis_but_prepare_retry_keeps_the_old_one(world):
    pipeline, document = world
    publish(pipeline, 1)
    event = begin(pipeline, enqueue(pipeline, document))
    prepared = pipeline.prepare(event)
    publish(pipeline, 2)
    again = pipeline.prepare(event)
    assert again["version"] == prepared["version"]
    assert pipeline.documents.get("p", "doc").knowledge_basis.version == 1
    pipeline.fail({**event, "error": {"Cause": "retry later"}})
    failed = pipeline.documents.get("p", "doc")
    next_event = begin(pipeline, enqueue(pipeline, failed))
    newer = pipeline.prepare(next_event)
    assert newer["version"] == prepared["version"] + 1
    assert pipeline.documents.get("p", "doc").knowledge_basis.version == 2


def test_dynamic_waves_keep_the_admitted_knowledge_while_other_documents_join_and_finish(world):
    from application.documents.document_queue import InMemoryModelCalls

    pipeline, document = world
    pipeline.files.write(
        original_key(document),
        "\n\n".join(f"# Section {i}\nSection {i} content." for i in range(70)).encode(),
        "text/markdown",
    )
    publish(pipeline, 1)
    job = enqueue(pipeline, document)
    publish(pipeline, 2)
    event = begin(pipeline, job)
    event["request"]["pages_at_once"] = 3
    prepared = pipeline.prepare(event)
    batches = pipeline.batches({**event, **prepared})["batches"]
    assert len(batches) == 70
    calls = InMemoryModelCalls()
    pipeline.calls = calls
    calls.reserve("other", 3)
    read = pipeline.read_text
    contexts = []

    def reading(segment, context, whole):
        contexts.append([concept["name"] for concept in context["concepts"]])
        return read(segment, context, whole)

    pipeline.read_text = reading
    cursor, widths, results = 0, [], []
    while True:
        wave = pipeline.wave({**event, "items": batches, "cursor": cursor})
        widths.append(wave["width"])
        for batch in wave["items"]:
            results.append(pipeline.extract({**event, "version": prepared["version"], **batch}))
        cursor = wave["cursor"]
        if len(widths) == 1:
            calls.release("other")
            publish(pipeline, 3)
        elif len(widths) == 2:
            for index in range(7):
                calls.reserve(f"new-{index}", 3)
            publish(pipeline, 4)
        if wave["done"]:
            break
    assert widths == [3, 30, 9]
    assert contexts == [["epoch_1"]] * 70
    assert len({result["number"] for result in results}) == 70
    pipeline.publish({**event, "version": prepared["version"], "batches": results})
    analysis = load_analysis(pipeline.files, "p", "doc", prepared["version"])
    receipt = json.loads(pipeline.files.get_json(input_key("p", "doc", prepared["version"])))
    assert analysis.knowledge_version == receipt["knowledge_version"] == 1
    assert pipeline.knowledge.active("p").version == 4


def test_missing_pinned_version_never_falls_forward_to_active_knowledge(world):
    pipeline, document = world
    first = publish(pipeline, 1)
    enqueue(pipeline, document)
    publish(pipeline, 2)
    pipeline.knowledge.release(first)
    with pytest.raises(ValueError, match="v1"):
        input_snapshot(pipeline.knowledge, pipeline.artifacts, pipeline.documents.get("p", "doc"))


def test_a_dangling_active_pointer_is_not_recorded_as_an_empty_ontology(world):
    pipeline, _ = world
    first = publish(pipeline, 1)
    pipeline.knowledge.release(first)
    with pytest.raises(ValueError, match="v1"):
        capture_basis(pipeline.knowledge, "p")


def test_a_pinned_artifact_from_another_project_is_refused(world):

    pipeline, document = world
    first = publish(pipeline, 1)
    enqueue(pipeline, document)
    body = json.loads(pipeline.artifacts.get_json(first.snapshot_key))
    body["project_id"] = "another-project"
    pipeline.artifacts.put_json(first.snapshot_key, json.dumps(body))
    with pytest.raises(ValueError, match="범위나 버전"):
        input_snapshot(pipeline.knowledge, pipeline.artifacts, pipeline.documents.get("p", "doc"))


def test_unpinned_legacy_attempt_is_refused_without_inventing_an_input_version(world):
    pipeline, document = world
    publish(pipeline, 1)
    legacy = queued(document, 1)
    pipeline.documents.start(legacy, document.status)
    event = {"project_id": "p", "document_id": "doc"}
    with pytest.raises(ValueError, match="입력 지식"):
        pipeline.prepare(event)
    assert pipeline.documents.get("p", "doc").knowledge_basis is None
    with pytest.raises(ValueError, match="입력 지식"):
        input_snapshot(pipeline.knowledge, pipeline.artifacts, pipeline.documents.get("p", "doc"))


def proposed_analysis(*meanings):
    from core.documents.model import DocumentAnalysis, DocumentStatement, Evidence

    return DocumentAnalysis(
        project_id="p",
        document_id="doc",
        version=1,
        created_at=datetime.now(UTC),
        model="fake",
        prompt_version="fake",
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind="definition",
                term="AU",
                text=text,
                evidence=Evidence(segment=i, quote=text, start=0, end=len(text)),
            )
            for i, text in enumerate(meanings)
        ],
    )


@pytest.mark.parametrize(
    "template",
    [
        "Customer's code is '{}', unlike supplier's code",
        "Don't use '{}' if it isn't supported",
        "'Customer's code' uses '{}', unlike 'supplier's code'",
        "코드 “{}”인 사용자",
        "value b'{}'",
    ],
)
def test_an_active_definition_does_not_hide_a_different_literal_with_apostrophes(world, template):
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.model import TermKnowledge

    pipeline, document = world
    initial = load_snapshot(pipeline.artifacts, publish(pipeline, 1))
    initial = initial.model_copy(
        update={
            "version": 2,
            "terms": [
                TermKnowledge(
                    term="AU",
                    meaning=template.format("A  B"),
                    source="document:original",
                    added_by="editor",
                    added_at=document.uploaded_at,
                )
            ],
        }
    )
    active = publish_version(
        pipeline.artifacts,
        pipeline.knowledge,
        initial,
        origin="test",
        applied="approved",
        replaces=1,
    )
    current = load_snapshot(pipeline.artifacts, active)
    assert pipeline._propose(document, proposed_analysis(template.format("A  B")), current) == []
    [id] = pipeline._propose(document, proposed_analysis(template.format("A B")), current)
    change = pipeline.changes.get("p", id)
    assert change.status == "pending"
    assert change.changes[0].meaning == template.format("A B")


def test_proposal_replacement_does_not_overwrite_a_review_in_progress(world):
    from application.knowledge.change_store import ChangeBusy

    pipeline, document = world
    [old] = pipeline._propose(document, proposed_analysis("7 days"), None)
    lease = pipeline.changes.claim("p", old)
    [new] = pipeline._propose(document, proposed_analysis("30 days"), None)
    assert pipeline.changes.get("p", old).status == "pending"
    with pytest.raises(ChangeBusy):
        pipeline.changes.claim("p", old)
    pipeline.changes.put(
        pipeline.changes.get("p", old).model_copy(update={"status": "applied"}), claimed=lease
    )
    pipeline._propose(document, proposed_analysis("14 days"), None)
    assert pipeline.changes.get("p", old).status == "applied"
    superseded = pipeline.changes.get("p", new)
    assert superseded.status == "discarded"
    assert superseded.decided_by == "system:document_reanalysis"


def test_failed_proposal_replacement_keeps_the_previous_pending_set(world, monkeypatch):
    pipeline, document = world
    [old] = pipeline._propose(document, proposed_analysis("7 days"), None)
    put = pipeline.changes.put
    written = []

    def failing(change, **kwargs):
        written.append(change.id)
        if len(written) == 2:
            raise OSError("write failed")
        put(change, **kwargs)

    monkeypatch.setattr(pipeline.changes, "put", failing)
    with pytest.raises(OSError):
        pipeline._propose(document, proposed_analysis("14 days", "30 days"), None)
    assert pipeline.changes.get("p", old).status == "pending"


def test_source_graph_retry_completes_observation_vector_retirement_and_notification(
    world, monkeypatch
):
    from application.documents.collection_store import InMemoryCollectionRepository
    from application.documents.source_knowledge import SourceKnowledgeStore
    from application.knowledge.expansion_intake import ExpansionIntake
    from application.knowledge.expansion_registry import ExpansionRegistry
    from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository

    pipeline, document = world
    records = InMemoryExpansionRepository()
    source = SourceKnowledgeStore(
        records,
        pipeline.files,
        pipeline.documents,
        InMemoryCollectionRepository(),
        pipeline.knowledge,
    )
    pipeline.source_knowledge = source
    pipeline.expansion = ExpansionIntake(
        ExpansionRegistry(records, pipeline.artifacts), mode="review"
    )
    vectors = {0, 1}
    notified = []
    pipeline.retire_index = lambda document, version: vectors.difference_update(
        {v for v in vectors if v < version}
    )
    pipeline.on_ready = lambda *args: notified.append(args)
    prepared_event = begin(pipeline, enqueue(pipeline, document))
    prepared = pipeline.prepare(prepared_event)
    batches = pipeline.batches({**prepared_event, **prepared})["batches"]
    results = [
        pipeline.extract({**prepared_event, "version": prepared["version"], **b}) for b in batches
    ]
    event = {**prepared_event, "version": prepared["version"], "batches": results}
    original = source.publish
    attempts = 0

    def fail_once(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ExpansionConflict("source counter contention")
        return original(*args)

    monkeypatch.setattr(source, "publish", fail_once)
    with pytest.raises(ExpansionConflict):
        pipeline.publish(event)
    assert pipeline.documents.get("p", "doc").status == "analyzed"
    assert len(records.page("p", "OBSERVATION#")[0]) == 1
    assert vectors == {1} and notified == [("p", "doc")]
    assert pipeline.publish(event)["already_published"]
    assert len(records.page("p", "OBSERVATION#")[0]) == 1
    assert vectors == {1} and notified == [("p", "doc"), ("p", "doc")]
    pipeline.publish(event)
    assert len(records.page("p", "OBSERVATION#")[0]) == 1
    assert vectors == {1}
