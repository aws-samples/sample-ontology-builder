"""The knowledge's words written in the project's other languages after a version
(application/knowledge/translation.py): in batches, resumable by rounds, fenced against a
change published meanwhile, and the knowledge standing when the model fails."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge import translation as translation_module
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    publish_version,
)
from application.knowledge.translation import (
    CALL_RESERVE_S,
    InlineTranslationStarter,
    Translation,
    after_publish,
    last_record,
)
from application.projects.repository import InMemoryProjectRepository, Project
from core.knowledge.edit import FormSet, MetricUpdate, apply_changes, recorded
from core.knowledge.forms import Generated, missing
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.translate import Batch

AT = datetime(2026, 10, 1, tzinfo=UTC)


def knowledge() -> KnowledgeSnapshot:
    columns = [ColumnKnowledge(name=f"c{i}", type="string", label=f"컬럼{i}") for i in range(5)]
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=AT,
        analysis_runs=["run"],
        tables=[
            TableKnowledge(
                id="dw.t", source_id="s", database="dw", name="t", label="표", columns=columns
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            MetricKnowledge(
                id="dw.t.n",
                name="n",
                label="건수",
                table="dw.t",
                aggregation="count",
                target_column=None,
                time_column=None,
            )
        ],
    )


class Model:
    """Writes each item's label as `<label> [<lang>]`; `fail` batches are not answered."""

    def __init__(self, fail: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail
        self.before = None

    def __call__(self, items, base):
        self.calls.append([item.id for item, _ in items])
        if self.before:
            self.before()
        if self.fail:
            self.fail -= 1
            return Batch(tokens={"input": 10}, error="model call failed: throttled")
        return Batch(
            forms=[
                Generated(item.kind, item.id, lang, item.basis, f"{item.label} [{lang}]", "", ())
                for item, langs in items
                for lang in langs
            ],
            tokens={"input": 100, "output": 50},
        )


@pytest.fixture
def world():
    artifacts = InMemoryArtifactStore()
    store = InMemoryKnowledgeRepository()
    projects = InMemoryProjectRepository()
    projects.create(
        Project("p", "p", "", AT, AT, knowledge_languages=("ko", "en", "ja")), owner_sub="a"
    )
    publish_version(artifacts, store, knowledge(), origin="run", applied="automatic", replaces=None)
    loaded: list[int] = []
    model = Model()
    job = Translation(
        artifacts=artifacts,
        knowledge=store,
        projects=projects,
        translate=model,
        model_id="global.anthropic.claude-sonnet-5-5",
        load_graph=lambda project_id, version: loaded.append(version),
        batch=3,
    )
    return job, model, loaded


def active(job: Translation) -> KnowledgeSnapshot:
    version = job.knowledge.active("p")
    assert version is not None
    return load_snapshot(job.artifacts, version)


def test_a_failed_round_without_a_new_version_notifies_after_its_record_is_durable(world):
    job, model, _ = world
    model.fail = 100
    notified = []
    job.changed = lambda project: notified.append(last_record(job.artifacts, project))
    record = job.run("p")
    assert record.version is None and record.failed > 0
    assert notified == [record]


def test_a_round_writes_every_missing_form_in_batches_as_one_version(world, monkeypatch):
    job, model, loaded = world
    spent = []
    monkeypatch.setattr(
        translation_module.cost_metrics, "spent", lambda t, m, e: spent.append((e, t))
    )
    record = job.run("p")
    # The table, its five columns and the metric: 7 items, both languages each, 3 a call.
    assert [len(c) for c in model.calls] == [3, 3, 1]
    assert (record.version, record.written, record.failed, record.more) == (2, 14, 0, False)
    assert record.missing == {"en": 0, "ja": 0}
    snapshot = active(job)
    assert snapshot.metrics[0].i18n["ja"].label == "건수 [ja]"
    assert missing(snapshot, ["ko", "en", "ja"]) == []
    assert loaded == [2]
    # Counted apart, once a round, under its own engine.
    assert spent == [("translate", {"input": 300, "output": 150})]
    assert last_record(job.artifacts, "p") == record
    # Nothing left: a second round asks nothing and publishes nothing.
    assert job.run("p").version is None and len(model.calls) == 3


def test_publish_retries_when_active_moves_after_translation_read_before_classification(
    world, monkeypatch
):
    job, _, loaded = world
    next_version = translation_module.next_version
    raced = False

    def allocate_after_other_publish(repo, project):
        nonlocal raced
        if not raced:
            raced = True
            before = active(job)
            edited = before.model_copy(
                update={
                    "version": 2,
                    "tables": [before.tables[0].model_copy(update={"label": "새 표"})],
                }
            )
            publish_version(
                job.artifacts, repo, edited, origin="person", applied="approved", replaces=1
            )
        # The stale translation gets the free number 3, so only the base check (not
        # a duplicate-number claim) can trigger its retry.
        return next_version(repo, project)

    monkeypatch.setattr(translation_module, "next_version", allocate_after_other_publish)
    record = job.run("p")
    assert record.version == job.knowledge.active("p").version == 3
    assert active(job).tables[0].label == "새 표"
    assert record.missing == {"en": 1, "ja": 1}
    assert record.fenced == 2
    assert loaded == [3]
    assert all(v.status == "published" for v in job.knowledge.list("p"))


def test_a_round_stops_before_a_call_it_has_no_time_for_and_the_next_goes_on(world):
    job, model, _ = world
    left = iter([CALL_RESERVE_S + 1, CALL_RESERVE_S - 1])
    first = job.run("p", 0, lambda: next(left))
    assert first.more and len(model.calls) == 1 and first.version == 2
    second = job.run("p", 1)
    assert not second.more and second.version == 3
    # What the first round wrote is not asked again.
    assert {i for call in model.calls[1:] for i in call}.isdisjoint(model.calls[0])


def test_a_failed_batch_leaves_the_knowledge_standing_and_its_forms_missing(world):
    job, model, _ = world
    model.fail = 1
    record = job.run("p")
    assert record.failed == 6 and "throttled" in record.error
    assert record.missing == {"en": 3, "ja": 3}
    snapshot = active(job)
    assert snapshot.version == 2 and len(missing(snapshot, ["en", "ja"])) == 6
    # The next job writes them.
    assert job.run("p").missing == {"en": 0, "ja": 0}


def test_partial_translation_publishes_good_forms_and_reports_missing_names(world):
    job, model, _ = world

    def partial(items, base):
        batch = model(items, base)
        # A final model response still lacks one requested translation after retry.
        return Batch(forms=batch.forms[1:], tokens=batch.tokens, error="label is required")

    job.translate = partial
    record = job.run("p")
    assert record.failed == 3
    assert record.written == 11
    assert sum(record.missing.values()) == 3
    assert record.error == "label is required"
    assert job.knowledge.active("p").status == "published"
    assert job.knowledge.active("p").version == record.version


def test_a_change_published_meanwhile_fences_out_the_forms_of_what_it_changed(world):
    job, model, _ = world

    def a_person_renames_the_metric():
        model.before = None
        current = active(job)
        renamed = apply_changes(current, [MetricUpdate(metric="dw.t.n", label="행 수")])
        publish_version(
            job.artifacts,
            job.knowledge,
            renamed.model_copy(update={"version": 2}),
            origin="change:x",
            applied="approved",
            replaces=current.version,
        )

    model.before = a_person_renames_the_metric
    record = job.run("p")
    snapshot = active(job)
    # Published over the person's version, their label kept; the metric's late forms
    # (for "건수") dropped, the rest written.
    assert snapshot.version == 3 and snapshot.metrics[0].label == "행 수"
    assert snapshot.metrics[0].i18n == {} and record.fenced == 2
    assert snapshot.tables[0].i18n["en"].label == "표 [en]"


def test_a_persons_form_is_never_written_over(world):
    job, _, _ = world
    current = active(job)
    edited = recorded(current, [FormSet(target="metric", id="dw.t.n", lang="en", label="Rows")])
    publish_version(
        job.artifacts,
        job.knowledge,
        edited.model_copy(update={"version": 2}),
        origin="change:y",
        applied="approved",
        replaces=1,
    )
    job.run("p")
    assert active(job).metrics[0].i18n["en"].label == "Rows"


def test_a_project_in_one_language_starts_nothing_after_a_change(world):
    job, _, loaded = world
    started = []
    published = after_publish(
        lambda project_id, version: loaded.append(version),
        started.append,
        lambda project_id: ("ko",),
    )
    published("p", 7)
    assert loaded == [7] and started == []
    after_publish(lambda *_: None, started.append, lambda project_id: ("ko", "en"))("p", 8)
    assert started == ["p"]
    # Inline, every round of the job in the call.
    InlineTranslationStarter(job, background=False)("p")
    assert missing(active(job), ["ko", "en", "ja"]) == []
