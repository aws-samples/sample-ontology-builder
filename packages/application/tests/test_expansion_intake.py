from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.registration_review import classification
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from packages.application.tests.test_metric_readings import keep_readings


def test_document_replay_keeps_one_publication_observation_without_creating_approval_work():
    now = datetime(2026, 10, 1, tzinfo=UTC)
    document = Document(
        id="doc",
        project_id="project",
        name="Definitions",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=now,
        status="analyzed",
        analysis_version=1,
    )
    analysis = DocumentAnalysis(
        project_id="project",
        document_id="doc",
        version=1,
        created_at=now,
        model="synthetic",
        prompt_version="1",
        knowledge_version=7,
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind="definition",
                term="Customer",
                text="Account holder",
                evidence=Evidence(segment=i, quote="Account holder", start=0, end=14),
            )
            for i in range(300)
        ],
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    intake = ExpansionIntake(registry)
    first = intake.document(document, analysis)
    # Its one definition, said 300 times: one source candidate, no review task.
    assert len(first) == 1
    assert intake.document(document, analysis) == first
    [case] = registry.cases("project")[0]
    assert classification(registry, "project", case) == "source"
    assert len(registry.records.page("project", "CANDIDATE#")[0]) == 1
    observations, following = registry.records.page("project", "OBSERVATION#")
    # The publication's receipt, and its definition's.
    assert len(observations) == 2 and following is None
    observations = [o for o in observations if o.data["observation"]["kind"] == "source_knowledge"]
    import json

    payload = json.loads(
        registry.artifacts.get_json(observations[0].data["observation"]["payload_key"])
    )
    assert payload["counts"]["statements"] == 300
    assert payload["classification"]["disposition"] == "source"


def test_conversation_table_references_use_registry_ids_before_migration():
    import json

    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import KnowledgeSnapshot, TableKnowledge, TermKnowledge, TermRef

    now = datetime(2026, 10, 1, tzinfo=UTC)
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    identifiers = InMemoryIdentifierRepository()
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=now,
        analysis_runs=[],
        tables=[
            TableKnowledge(id="db.users", database="db", name="users", source_id="s", columns=[])
        ],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[],
    )
    publish_version(
        artifacts, knowledge, snapshot, origin="test", applied="approved", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, identifiers=identifiers, knowledge=knowledge)
    change = TermAdd(
        term=TermKnowledge(
            term="Code",
            meaning="Customer's code is 'A  B'",
            refers=[TermRef(table="db.users", values=["A  B"])],
            source="person:alice",
            added_by="alice",
            added_at=now,
        )
    )
    [id] = intake.conversation("p", "chat", [change], 1, "alice", "message-1")
    candidate = registry.candidate("p", id)
    value = json.loads(artifacts.get_json(candidate.payload_key))["term"]
    assert value["refers"][0]["table"] == identifiers.table("p", "s", "db", "users").id
    assert value["refers"][0]["values"] == ["A  B"]
    assert value["meaning"] == "Customer's code is 'A  B'"
    assert intake.conversation("p", "chat", [change], 1, "alice", "message-1") == [id]


def test_rejection_memory_ignores_unrelated_edits_but_expires_when_its_definition_changes():
    from application.knowledge.expansion_basis import review_basis
    from application.knowledge.expansion_decisions import ExpansionDecisions
    from application.knowledge.expansion_models import ReviewedCandidate
    from application.knowledge.identifier_manifest import empty_snapshot
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import TermKnowledge

    base = empty_snapshot("p")
    term = TermKnowledge(
        term="Customer",
        meaning="Account holder",
        source="person:alice",
        added_by="alice",
        added_at=datetime(2026, 10, 1, tzinfo=UTC),
    )
    change = TermAdd(term=term)
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())

    def observe(snapshot):
        return registry.observe(
            "p",
            change,
            source_kind="person",
            source_id="alice",
            content_version="1",
            locator="term",
            extractor="test",
            run_id="r",
            knowledge_version=0,
            review_basis=review_basis(change, snapshot),
        )

    candidate = observe(base)
    ExpansionDecisions(registry).prepare(
        "p",
        candidate.case_id,
        1,
        [ReviewedCandidate(id=candidate.id, semantic_revision=1, support_revision=1)],
        "reject",
        "Not our definition",
        "alice",
        "reject",
        base,
        0,
    )
    unrelated = base.model_copy(
        update={"version": 1, "terms": [term.model_copy(update={"term": "Other"})]}
    )
    assert observe(unrelated).status == "rejected"
    changed = base.model_copy(
        update={"version": 2, "terms": [term.model_copy(update={"meaning": "A buyer"})]}
    )
    reopened = observe(changed)
    assert reopened.id == candidate.id and reopened.status == "open"
    assert reopened.support_revision == 1 and reopened.semantic_revision == 1
    assert registry.review("p", candidate.case_id).state == "open"


def test_existing_metric_candidate_prepares_update_and_explicitly_clears_old_denominator():
    from application.knowledge.expansion_decisions import ExpansionDecisions
    from application.knowledge.expansion_models import ReviewedCandidate
    from application.knowledge.identifier_manifest import empty_snapshot
    from core.knowledge.edit import MetricAdd, MetricDefinition, MetricUpdate, apply_changes
    from core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge

    snapshot = empty_snapshot("p").model_copy(
        update={
            "tables": [
                TableKnowledge(
                    id="db.sales",
                    database="db",
                    name="sales",
                    source_id="s",
                    columns=[ColumnKnowledge(name="amount", type="double")],
                )
            ],
            "metrics": [
                MetricKnowledge(
                    id="db.sales.revenue",
                    name="revenue",
                    label="Revenue",
                    table="db.sales",
                    aggregation="sum",
                    target_column="amount",
                    divide_by="db.sales.payers",
                    time_column=None,
                )
            ],
        }
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    candidate = registry.observe(
        "p",
        MetricAdd(
            table="db.sales",
            name="revenue",
            definition=MetricDefinition(label="Revenue", aggregation="sum", target_column="amount"),
        ),
        source_kind="person",
        source_id="alice",
        content_version="1",
        locator="metric",
        extractor="test",
        run_id="r",
        knowledge_version=0,
    )
    decisions = ExpansionDecisions(registry)
    decision = decisions.prepare(
        "p",
        candidate.case_id,
        1,
        [ReviewedCandidate(id=candidate.id, semantic_revision=1, support_revision=1)],
        "adopt",
        "Revenue without a ratio",
        "alice",
        "metric",
        snapshot,
        0,
    )
    [prepared] = decisions.changes("p", decision.id)
    [change] = prepared.changes
    assert isinstance(change, MetricUpdate) and change.clear_divide_by
    after = apply_changes(snapshot, prepared.changes)
    assert after.metrics[0].id == "db.sales.revenue" and after.metrics[0].divide_by is None


def test_partial_edits_keep_their_batch_and_do_not_become_competing_definitions():
    import json

    from core.knowledge.edit import ColumnUpdate

    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    intake = ExpansionIntake(registry, mode="review")
    changes = [
        ColumnUpdate(table="db.users", column="a", label="A"),
        ColumnUpdate(table="db.users", column="b", label="B"),
    ]
    assert intake.conversation("p", "chat", changes, 1, "alice", "m") == []
    assert registry.cases("p")[0] == []
    rows, _ = registry.records.page("p", "OBSERVATION#")
    assert len(rows) == 1
    original = json.loads(registry.artifacts.get_json(rows[0].data["observation"]["payload_key"]))
    assert [change["column"] for change in original["changes"]] == ["a", "b"]


def test_observe_boundary_does_not_fail_document_processing_but_review_does():
    from types import SimpleNamespace

    import pytest

    from application.knowledge.expansion_intake import observe_document
    from application.knowledge.expansion_store import ExpansionConflict

    def busy(*args, **kwargs):
        raise ExpansionConflict("busy")

    doc = SimpleNamespace(project_id="p", id="doc")
    assert observe_document(SimpleNamespace(mode="observe", document=busy), doc, None) == []
    with pytest.raises(ExpansionConflict):
        observe_document(SimpleNamespace(mode="review", document=busy), doc, None)


def test_replayed_document_receipt_does_not_write_artifacts_again(monkeypatch):
    from packages.application.tests.test_expansion_performance import MeasuredStore

    now = datetime(2026, 10, 1, tzinfo=UTC)
    doc = Document(
        id="doc",
        project_id="p",
        name="Doc",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=now,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="doc",
        version=1,
        created_at=now,
        model="test",
        prompt_version="1",
        statements=[
            DocumentStatement(
                id="s1",
                kind="definition",
                term="Customer",
                text="Account holder",
                evidence=Evidence(segment=0, quote="Account holder", start=0, end=14),
            )
        ],
    )
    store = MeasuredStore()
    registry = ExpansionRegistry(InMemoryExpansionRepository(), store)
    intake = ExpansionIntake(registry)
    first = intake.document(doc, analysis)
    writes = len(store.writes)
    assert intake.document(doc, analysis) == first
    assert len(store.writes) == writes


def _metrics_snapshot(count):
    from core.knowledge.model import (
        ColumnKnowledge,
        KnowledgeSnapshot,
        MetricKnowledge,
        TableKnowledge,
    )

    metrics = [
        MetricKnowledge(
            id=f"db.users.m{i}",
            table="db.users",
            name=f"m{i}",
            label=f"Metric {i}",
            aggregation="sum",
            target_column="amount",
            time_column=None,
        )
        for i in range(count)
    ]
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 21, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.users",
                database="db",
                name="users",
                source_id="source",
                columns=[ColumnKnowledge(name="amount", type="double")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=metrics,
    )
    return known


def test_an_analysis_writes_its_decisions_first_and_its_receipts_while_time_is_left(caplog):
    from application.knowledge.expansion_intake import RECEIPT_RESERVE_S
    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    known = _metrics_snapshot(40)
    publish_version(artifacts, knowledge, known, origin="t", applied="approved", replaces=None)
    analysed = known.model_copy(deep=True)
    analysed.version = 2
    # One metric computed otherwise by the new analysis: a decision; the rest receipts.
    analysed.metrics[0] = analysed.metrics[0].model_copy(
        update={
            "proposed": analysed.metrics[0].model_copy(update={"aggregation": "avg"}),
            "proposed_by": "run",
        }
    )
    publish_version(
        artifacts,
        knowledge,
        analysed,
        origin="run",
        applied="automatic",
        replaces=1,
    )

    def intake():
        registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
        registry.records.knowledge_version = knowledge.pointer
        keep_readings(registry.records, analysed, "run")
        return registry, ExpansionIntake(
            registry, "observe", InMemoryIdentifierRepository(), knowledge
        )

    def receipts(registry):
        rows = registry.records.page("p", "OBSERVATION#", 100)[0]
        return [r for r in rows if r.data["observation"]["kind"] == "metric"]

    registry, short = intake()
    [decision] = short.analysis(
        analysed, "run", "source", remaining_s=lambda: RECEIPT_RESERVE_S - 1
    )
    assert registry.candidate("p", decision).kind == "metric.add"
    assert receipts(registry) == []
    assert "expansion.receipts_left" in caplog.text

    registry, timely = intake()
    assert len(timely.analysis(analysed, "run", "source")) == 1
    assert len(receipts(registry)) == 39
    # Written again by a retry of the same run: the same receipts, none twice.
    timely.analysis(analysed, "run", "source")
    assert len(receipts(registry)) == 39

    # No time even for decisions: none written, every one counted as left, and the
    # resumed call writes them all (a version's registration can run past 15 min).
    from application.knowledge.expansion_intake import DECISION_RESERVE_S

    registry, none = intake()
    assert none.register_analysis(
        analysed, "run", "source", remaining_s=lambda: DECISION_RESERVE_S - 1
    ) == ([], 40)
    assert receipts(registry) == []
    [_], left = none.register_analysis(analysed, "run", "source")
    assert left == 0 and len(receipts(registry)) == 39


def test_a_change_its_schema_refuses_is_left_out_and_the_rest_of_the_source_registered(caplog):
    """A name the analysis wrote that its slug (assemble._slug) leaves no identifier of (a
    name in Korean alone is empty, one may begin with a digit) fails the pattern MetricAdd's
    and ConceptAdd's names keep: listing the source's changes ended on it, so none of its
    decisions or receipts was registered, in any round of the publish. It is left out, said
    by its kind and fields alone; the rest of the source is registered."""
    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
    from core.knowledge.model import ColumnKnowledge, Concept, TableKnowledge

    def keyed(name, column):
        return TableKnowledge(
            id=f"db.{name}", database="db", name=name, source_id="source",
            columns=[ColumnKnowledge(name=column, type="string")], unique_sets=[[column]],
        )  # fmt: skip

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    known = _metrics_snapshot(4)
    for i, name in ((1, ""), (2, "1st_purchase")):
        known.metrics[i] = known.metrics[i].model_copy(
            update={"id": f"db.users.{name}", "name": name, "label": f"Metric {i}"}
        )
    # Each concept the identity of a table of the source (concepts.derive_concepts).
    known.tables += [keyed("devices", "device_id"), keyed("customers", "customer_id")]
    known.concepts = [
        Concept(name="2fa_device", label="2FA device", identifiers=["db.devices.device_id"]),
        Concept(name="customer", label="Customer", identifiers=["db.customers.customer_id"]),
    ]
    publish_version(artifacts, knowledge, known, origin="t", applied="approved", replaces=None)
    analysed = known.model_copy(deep=True)
    analysed.version = 2
    # One metric computed otherwise by the new analysis: a decision; the rest receipts.
    analysed.metrics[0] = analysed.metrics[0].model_copy(
        update={
            "proposed": analysed.metrics[0].model_copy(update={"aggregation": "avg"}),
            "proposed_by": "run",
        }
    )
    publish_version(artifacts, knowledge, analysed, origin="run", applied="automatic", replaces=1)
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    registry.records.knowledge_version = knowledge.pointer
    keep_readings(registry.records, analysed, "run")
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), knowledge)
    [decision], left = intake.register_analysis(analysed, "run", "source")
    assert left == 0
    assert registry.candidate("p", decision).kind == "metric.add"
    rows = registry.records.page("p", "OBSERVATION#", 100)[0]
    assert sorted(r.data["observation"]["locator"] for r in rows) == [
        "concept:customer",
        "metric:db.users.m0",
        "metric:db.users.m3",
    ]
    said = sorted(m for m in caplog.messages if m.startswith("expansion.change_unread"))
    assert said == [
        "expansion.change_unread kind=concept.add fields=name",
        "expansion.change_unread kind=metric.add fields=name",
        "expansion.change_unread kind=metric.add fields=name",
    ]
    assert "1st_purchase" not in caplog.text and "2fa_device" not in caplog.text
    # Written again by a retry of the same run: the same, none twice, nothing left.
    assert intake.register_analysis(analysed, "run", "source") == ([decision], 0)
    assert len(registry.records.page("p", "OBSERVATION#", 100)[0]) == 3


def test_a_default_filter_s_unreached_columns_are_one_decision_for_a_person():
    """A person's default filter ("our company") that does not
    reach a table of the analysed source holding its kind of column is proposed as one
    decision (the columns added), never applied unasked."""
    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
    from core.knowledge.model import (
        ColumnKnowledge,
        Concept,
        ConceptBinding,
        KnowledgeSnapshot,
        TableKnowledge,
        TermKnowledge,
        TermRef,
    )

    def table(name):
        return TableKnowledge(
            id=f"db.{name}", database="db", name=name, source_id="source",
            columns=[ColumnKnowledge(name="customer_id", type="string")],
        )  # fmt: skip

    ours = TermKnowledge(
        term="우리 회사", meaning="이 프로젝트를 쓰는 고객사", default_filter=True,
        refers=[TermRef(table="db.devices", column="customer_id", values=["c-001"])],
        source="person", added_by="alice", added_at=datetime(2026, 10, 23, tzinfo=UTC),
    )  # fmt: skip
    known = KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime(2026, 10, 23, tzinfo=UTC),
        analysis_runs=[], tables=[table("devices"), table("uploads")], joins=[],
        code_domains=[], metrics=[], terms=[ours],
        concepts=[
            Concept(
                name="customer", label="고객사",
                    identifiers=["db.devices.customer_id", "db.uploads.customer_id"],
                bindings=[
                    ConceptBinding(table="db.devices", columns=["customer_id"]),
                    ConceptBinding(table="db.uploads", columns=["customer_id"]),
                ],
            )
        ],
    )  # fmt: skip
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, knowledge, known, origin="t", applied="approved", replaces=None)
    analysed = known
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    registry.records.knowledge_version = knowledge.pointer
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), knowledge)
    decisions, left = intake.register_analysis(analysed, "run", "source")
    assert left == 0
    found = [registry.candidate("p", d) for d in decisions]
    [gap] = [c for c in found if c.kind == "term"]
    assert gap.target == "우리 회사"
    # Its question as code says it too, for the screen to say in the reader's language.
    rows, _ = registry.records.page("p", "DECISION_CONTEXT#", 100, "")
    [need] = [r.data["need"] for r in rows if r.data.get("need", {}).get("said")]
    assert need["said"] == {
        "code": "default_filter_spread",
        "params": {"term": "우리 회사", "count": 1, "columns": "uploads.customer_id"},
    }
    # Another source's analysis proposes nothing for these tables.
    assert all(
        registry.candidate("p", d).kind != "term"
        for d in intake.register_analysis(analysed, "run2", "other")[0]
    )


def test_held_and_replaced_analysis_versions_cannot_open_reviews():
    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    base = _metrics_snapshot(1)
    publish_version(
        artifacts, knowledge, base, origin="initial", applied="automatic", replaces=None
    )
    analysed = base.model_copy(deep=True)
    analysed.version = 2
    analysed.metrics[0].proposed = base.metrics[0].model_copy(update={"aggregation": "avg"})
    analysed.metrics[0].proposed_by = "run"
    publish_version(
        artifacts,
        knowledge,
        analysed,
        origin="run",
        applied="automatic",
        replaces=1,
        candidate=True,
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    registry.records.knowledge_version = knowledge.pointer
    keep_readings(registry.records, analysed, "run")
    intake = ExpansionIntake(registry, "review", InMemoryIdentifierRepository(), knowledge)
    assert intake.register_analysis(analysed, "run", "source") == ([], 0)
    assert registry.records.page("p", "OBSERVATION#")[0] == []
    assert registry.cases("p")[0] == []

    published = analysed.model_copy(update={"version": 3})
    publish_version(artifacts, knowledge, published, origin="run", applied="automatic", replaces=1)
    keep_readings(registry.records, published, "run")
    [candidate], left = intake.register_analysis(published, "run", "source")
    assert left == 0
    before = registry.candidate("p", candidate).support_revision
    assert intake.register_analysis(analysed, "run", "source") == ([], 0)
    assert registry.candidate("p", candidate).support_revision == before


def test_publication_during_analysis_registration_cannot_leave_a_stale_candidate(monkeypatch):
    import pytest

    from application.knowledge.expansion_store import ExpansionConflict
    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    base = _metrics_snapshot(1)
    base.metrics[0].proposed = base.metrics[0].model_copy(update={"aggregation": "avg"})
    base.metrics[0].proposed_by = "run"
    publish_version(artifacts, knowledge, base, origin="run", applied="automatic", replaces=None)
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    registry.records.knowledge_version = knowledge.pointer
    keep_readings(registry.records, base, "run")
    intake = ExpansionIntake(registry, "review", InMemoryIdentifierRepository(), knowledge)
    artifact = registry.artifact
    advanced = False

    def publish_before_registration(project, content):
        nonlocal advanced
        if not advanced:
            advanced = True
            newer = base.model_copy(deep=True)
            newer.version = 2
            newer.metrics[0].proposed = None
            newer.metrics[0].proposed_by = None
            publish_version(
                artifacts, knowledge, newer, origin="newer", applied="automatic", replaces=1
            )
        return artifact(project, content)

    monkeypatch.setattr(registry, "artifact", publish_before_registration)
    with pytest.raises(ExpansionConflict):
        intake.register_analysis(base, "run", "source")
    assert knowledge.pointer("p") == 2
    assert registry.cases("p")[0] == []
    assert registry.records.page("p", "CANDIDATE#")[0] == []
    assert intake.register_analysis(base, "run", "source") == ([], 0)


def test_an_unread_legacy_metric_gets_no_new_analysis_receipt():
    from application.knowledge.identifier_store import InMemoryIdentifierRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    unread = _metrics_snapshot(1)
    publish_version(
        artifacts, knowledge, unread, origin="partial", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    registry.records.knowledge_version = knowledge.pointer
    intake = ExpansionIntake(registry, "review", InMemoryIdentifierRepository(), knowledge)
    assert intake.register_analysis(unread, "partial", "source") == ([], 0)
    assert registry.records.page("p", "OBSERVATION#")[0] == []


def test_what_an_assistant_had_read_is_kept_with_its_definition_to_the_decision():
    """A definition it wrote after reading a document may be in the document's words: the
    changes of the decision that adopts it name what it had read, beside what others of the
    same definition, observed without any document, do not. Of one nothing says it of, as an
    earlier release kept it, no document can be named, and it is not taken to be none."""
    from application.knowledge.expansion_decisions import ExpansionDecisions
    from application.knowledge.expansion_models import ReviewedCandidate
    from application.knowledge.identifier_manifest import empty_snapshot
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import TermKnowledge

    def word(name: str) -> TermAdd:
        return TermAdd(
            term=TermKnowledge(
                term=name,
                meaning=f"What {name} is",
                source="chat:chat",
                added_by="alice",
                added_at=datetime(2026, 12, 24, tzinfo=UTC),
            )
        )

    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    intake, decisions = ExpansionIntake(registry), ExpansionDecisions(registry)
    read = ["document:guide", "collection:manuals:import-1"]
    [told] = intake.conversation("p", "chat", [word("Told")], 1, "alice", "m1", read_with=read)
    [unread] = intake.conversation("p", "chat", [word("Unread")], 1, "alice", "m2", read_with=[])
    [untold] = intake.conversation("p", "chat", [word("Untold")], 1, "alice", "m3")

    def adopted(id_: str):
        candidate = registry.candidate("p", id_)
        decision = decisions.prepare(
            "p",
            candidate.case_id,
            1,
            [ReviewedCandidate(id=id_, semantic_revision=1, support_revision=1)],
            "adopt",
            "Ours",
            "alice",
            id_,
            empty_snapshot("p"),
            0,
        )
        [prepared] = decisions.changes("p", decision.id)
        return prepared

    assert adopted(told).read_with == sorted(read)
    assert adopted(unread).read_with == []
    assert adopted(untold).read_with == ["document:"]
