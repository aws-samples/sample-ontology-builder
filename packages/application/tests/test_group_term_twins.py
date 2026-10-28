"""A group's term reads the bound collections of its services, and a word the knowledge
alone refuses is refused before the tables are linked (2026-10-28 serial-hash case: a
group's term pointed at its group-level collections, which one material named and no
dataset bound, while another material named the same collections by service and those
were bound; the refusal came only after a linking model call)."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions import question_runner
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.grounding import check
from core.source_context.model import (
    BoundContext,
    Collection,
    Dataset,
    Revision,
    TermChoice,
    UploadOrigin,
)
from core.source_context.project import apply_context, bound_twins, runtime_view

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query import FakeModel

NOW = datetime(2026, 10, 28, tzinfo=UTC)

# One material: the group's overview, its collections named by group alone.
GROUP_ITEMS = Collection(id="g-items", name="items", group="Billing")
GROUP_RUNS = Collection(id="g-runs", name="runs", group="Billing")
# Another: the same collections, by the service within the group, bound to tables.
ITEMS = Collection(id="s-items", name="items", group="Shared", service="billing-intake-api")
RUNS = Collection(id="s-runs", name="runs", group="Shared", service="billing-intake-api")


def revision(collections, bound, terms):
    return Revision(
        id="a" * 64,
        project_id="project",
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=BoundContext(
            source_id="source",
            catalog_key="capture",
            materials=[],
            collections=collections,
            datasets=[
                Dataset(
                    id=c.id,
                    source_id="source",
                    root_table=table,
                    tables=[table],
                    collection_id=c.id,
                    origin=UploadOrigin(region="EU"),
                )
                for c, table in bound
            ],
            bindings=[],
            terms=terms,
        ),
    )


def snapshot(tables):
    return KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=id,
                source_id="source",
                database="db",
                name=id.split(".")[1],
                columns=[ColumnKnowledge(name="id", type="string", role="identifier")],
            )
            for id in tables
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


GROUP_TERM = TermChoice(
    term="Billing",
    meaning="자료가 컬렉션을 묶은 그룹 이름: Billing",
    collections=["g-items", "g-runs"],
)


def projected(collections, bound, terms, tables=("db.items", "db.runs"), whole=False):
    """`whole`: the person sees everything, unavailable terms said (and refused) too."""
    rev = revision(collections, bound, terms)
    found = apply_context(snapshot(tables), rev)
    found._source_context = runtime_view(found, [rev], whole=whole)
    return found, rev


def test_a_groups_term_reads_the_bound_collections_its_services_name_alike():
    found, _ = projected(
        [GROUP_ITEMS, GROUP_RUNS, ITEMS, RUNS],
        [(ITEMS, "db.items"), (RUNS, "db.runs")],
        [GROUP_TERM],
    )
    [term] = found._source_context["terms"]
    assert term["available"] and sorted(term["tables"]) == ["db.items", "db.runs"]
    assert {c["id"] for c in term["collections"]} == {"s-items", "s-runs"}
    assert check(found, "Billing items by day") is None


def test_a_name_two_services_of_the_scope_use_is_no_ones_twin():
    other = Collection(id="o-items", name="items", group="Billing", service="billing-export-api")
    mine = Collection(id="m-items", name="items", group="Billing", service="billing-intake-api")
    group = Collection(id="g-items", name="items", group="Billing")
    assert bound_twins([group, mine, other], {"m-items", "o-items"}) == {}
    found, _ = projected(
        [group, mine, other],
        [(mine, "db.items"), (other, "db.runs")],
        [GROUP_TERM.model_copy(update={"collections": ["g-items"]})],
        whole=True,
    )
    missing = check(found, "Billing items")
    assert missing is not None and missing.code == "grounding.source_unavailable"


def test_a_twin_needs_every_scope_named_and_the_same_name():
    listed = Collection(id="l-users", name="users", service="Alpha, Beta")
    both = Collection(id="b-users", name="users", group="Shared", service="beta, alpha")
    alpha_only = Collection(id="a-users", name="users", service="alpha")
    unscoped = Collection(id="u-users", name="users")
    renamed = Collection(id="r-accounts", name="accounts", group="Billing")
    twins = bound_twins(
        [listed, both, alpha_only, unscoped, renamed, ITEMS], {"b-users", "a-users", "s-items"}
    )
    assert twins == {"l-users": ["b-users"]}


def test_a_twin_outside_the_persons_view_makes_nothing_available():
    found, _ = projected(
        [GROUP_ITEMS, ITEMS],
        [(ITEMS, "db.items")],
        [GROUP_TERM.model_copy(update={"collections": ["g-items"]})],
        tables=("db.runs",),
    )
    assert not found._source_context["terms"]


def test_a_word_the_knowledge_refuses_is_refused_before_any_table_is_linked(monkeypatch):
    found, _ = projected(
        [GROUP_ITEMS, ITEMS],
        [],
        [GROUP_TERM.model_copy(update={"collections": ["g-items"]})],
        whole=True,
    )
    monkeypatch.setattr(question_runner.linking, "needed", lambda _: True)

    def linked(*_, **__):
        raise AssertionError("tables linked for a refused word")

    monkeypatch.setattr(question_runner.linking, "link", linked)
    model = FakeModel({})
    runner = QuestionRunner(
        questions=InMemoryQuestionRepository(),
        knowledge=InMemoryKnowledgeRepository(),
        artifacts=InMemoryArtifactStore(),
        sources=InMemorySourceRepository(),
        model_id="m",
        model_client=lambda: model,
        query_factory=lambda *_, **__: pytest.fail("sql ran"),
        review=False,
        operational=False,
    )
    runner._kept_newest = lambda *_: {}
    runner._measured_beside = lambda *_: None
    result = runner.ask("project", "Billing items 보여줘", found)
    assert result.status == "not_answerable"
    assert result.refusal is not None and result.refusal.code == "grounding.source_unavailable"
    assert not model.calls
