"""Knowledge search over the in-memory index: what is indexed (only what changed is
embedded again), what a question finds (words and meaning), and that a person never gets
a seed their view does not hold, by the filter and by the post-check."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_search import (
    LEDGER,
    KnowledgeSearch,
    hidden,
    records,
)
from application.search.search_index import KNOWLEDGE, InMemorySearchIndex
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.execution_trace import Trace, tracing

WHEN = datetime(2026, 11, 17, tzinfo=UTC)
DIM = 8


def embed_of(calls: list[str]):
    """A stand-in for Nova: the same words give the same vector; 'revisit' and '재방문'
    are near (one meaning in two languages), anything else far."""

    def embed(text: str, purpose: str) -> list[float]:
        calls.append(purpose)
        lowered = text.lower()
        if "revisit" in lowered or "재방문" in lowered or "다시 찾" in lowered:
            return [1.0] + [0.0] * (DIM - 1)
        digest = hashlib.sha256(lowered.encode()).digest()
        return [0.0] + [b / 255 + 0.01 for b in digest[: DIM - 1]]

    return embed


def snapshot(version: int = 1, **changes) -> KnowledgeSnapshot:
    visits = TableKnowledge(
        id="dw.visits",
        source_id="s1",
        database="dw",
        name="visits",
        label="방문 기록",
        columns=[
            ColumnKnowledge(name="uid", type="string", label="사용자"),
            ColumnKnowledge(name="dt", type="date", label="방문일"),
        ],
    )
    salaries = TableKnowledge(
        id="hr.salaries",
        source_id="s1",
        database="hr",
        name="salaries",
        label="급여",
        columns=[ColumnKnowledge(name="amount", type="double", label="급여액")],
    )
    base = KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=WHEN,
        analysis_runs=[],
        tables=[visits, salaries],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            MetricKnowledge(
                id="dw.visits.return_rate",
                name="return_rate",
                label="재방문율",
                description="한 번 이상 다시 찾은 사용자의 비율",
                table="dw.visits",
                aggregation="count_distinct",
                target_column="uid",
                time_column="dt",
            ),
            MetricKnowledge(
                id="hr.salaries.total",
                name="total_salary",
                label="급여 총액",
                description="revisit 보너스를 포함한 급여",
                table="hr.salaries",
                aggregation="sum",
                target_column="amount",
                time_column=None,
            ),
        ],
        terms=[
            TermKnowledge(
                term="청솔지표",
                meaning="재방문율을 사내에서 부르는 이름",
                refers=[TermRef(table="dw.visits", column="uid")],
                source="approved",
                added_by="owner",
                added_at=WHEN,
            )
        ],
    )
    return base.model_copy(update=changes)


def service(calls: list[str]) -> tuple[KnowledgeSearch, InMemorySearchIndex]:
    memory = InMemorySearchIndex(DIM)
    return (
        KnowledgeSearch(InMemoryArtifactStore(), memory.index(), embed_of(calls), "nova-test"),
        memory,
    )


def test_every_item_is_a_record_with_every_table_and_column_it_needs():
    found = {(r.kind, r.item_id): r for r in records(snapshot())}
    rate = found[("metric", "dw.visits.return_rate")]
    assert rate.required_tables == ("dw.visits",)
    assert set(rate.required_columns) == {"dw.visits.uid", "dw.visits.dt"}
    assert found[("term", "청솔지표")].required_columns == ("dw.visits.uid",)
    assert ("column", "hr.salaries.amount") in found and ("table", "dw.visits") in found


def test_indexing_again_embeds_only_what_changed_and_deletes_what_went():
    calls: list[str] = []
    search, memory = service(calls)
    first = search.index(snapshot())
    assert first["put"] == len(records(snapshot())) and first["deleted"] == 0
    calls.clear()
    assert search.index(snapshot(version=2)) == {"put": 0, "deleted": 0, "kept": first["put"]}
    assert calls == []
    changed = snapshot(version=3)
    changed.metrics[0] = changed.metrics[0].model_copy(update={"description": "다른 정의"})
    changed.terms = []
    done = search.index(changed)
    assert done["put"] == 1 and done["deleted"] == 2  # the metric again; the term, the old metric
    ledger = json.loads(search.artifacts.get_json(LEDGER.format(project="p")))
    assert ledger["version"] == 3 and set(ledger["keys"]) == set(memory.items[KNOWLEDGE])
    assert search.indexed_version("p") == 3


def test_a_paraphrase_is_found_by_meaning_and_a_word_by_bm25():
    calls: list[str] = []
    search, _ = service(calls)
    search.index(snapshot())
    found = search.find(snapshot(), "revisit ratio last month")
    assert "dw.visits.return_rate" in found.metrics
    assert "TEXT_RETRIEVAL" in calls
    words = search.find(snapshot(), "방문일 기준으로")
    assert "dw.visits.dt" in words.columns


def test_a_hidden_table_is_refused_by_the_filter_and_again_by_the_view():
    calls: list[str] = []
    search, memory = service(calls)
    whole = snapshot()
    search.index(whole)
    view = whole.model_copy(
        update={
            "tables": [t for t in whole.tables if t.id != "hr.salaries"],
            "metrics": [m for m in whole.metrics if m.table != "hr.salaries"],
        }
    )
    tables, columns = hidden(whole, view)
    assert tables == {"hr.salaries"} and columns == set()
    found = search.find(view, "revisit 급여", hidden_tables=tables, hidden_columns=columns)
    assert "hr.salaries.total" not in found.metrics
    assert not any(t.startswith("hr.") for t in found.tables)
    sent = memory.queries[-1][1].filter
    assert "required_tables" in repr(sent) and "hr.salaries" in repr(sent)
    # Without the filter (as when more is hidden than a filter takes) the view still decides.
    unfiltered = search.find(view, "revisit 급여")
    assert "hr.salaries.total" not in unfiltered.metrics


def test_a_hidden_column_hides_every_item_needing_it():
    whole = snapshot()
    view = whole.model_copy(
        update={
            "tables": [
                t.model_copy(update={"columns": [c for c in t.columns if c.name != "dt"]})
                if t.id == "dw.visits"
                else t
                for t in whole.tables
            ]
        }
    )
    tables, columns = hidden(whole, view)
    assert columns == {"dw.visits.dt"}
    search, _ = service([])
    search.index(whole)
    found = search.find(view, "재방문율", hidden_tables=tables, hidden_columns=columns)
    assert "dw.visits.return_rate" not in found.metrics


def test_a_failing_search_gives_no_seeds_not_an_error():
    def down(*_):
        raise RuntimeError("down")

    memory = InMemorySearchIndex(DIM)
    index = memory.index()
    search = KnowledgeSearch(
        InMemoryArtifactStore(),
        type(index)(put=index.put, delete=index.delete, search=down, visible=index.visible),
        embed_of([]),
        "nova-test",
    )
    assert not search.find(snapshot(), "재방문율")


def test_another_embedding_model_starts_the_ledger_again():
    search, _ = service([])
    search.index(snapshot())
    other = KnowledgeSearch(search.artifacts, search.index_records, search.embed, "nova-other")
    assert other.indexed_version("p") is None
    assert other.index(snapshot())["kept"] == 0


def test_forgetting_a_project_deletes_its_records_and_ledger():
    search, memory = service([])
    search.index(snapshot())
    assert search.forget("p") == len(records(snapshot()))
    assert memory.items[KNOWLEDGE] == {} and search.ledger("p") is None


def runner_with(search, requested):
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
    from application.projects.source_store import InMemorySourceRepository
    from application.questions.question_runner import QuestionRunner
    from application.questions.question_store import InMemoryQuestionRepository

    return QuestionRunner(
        InMemoryQuestionRepository(),
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        knowledge_search=search,
        request_index=requested.append,
    )


def test_a_question_on_an_unindexed_project_asks_for_the_index_once_and_links_without():
    search, _ = service([])
    requested: list[str] = []
    runner = runner_with(search, requested)
    assert runner._searched("p", snapshot(), "재방문율") is None
    assert runner._searched("p", snapshot(), "재방문율") is None
    assert requested == ["p"]


def test_an_index_behind_is_asked_up_and_searched_as_it_is():
    search, _ = service([])
    search.index(snapshot(version=1))
    requested: list[str] = []
    runner = runner_with(search, requested)
    found = runner._searched("p", snapshot(version=2), "revisit ratio")
    assert found is not None and "dw.visits.return_rate" in found.metrics
    assert requested == ["p"]
    assert runner._searched("p", snapshot(version=1), "revisit") is not None
    assert requested == ["p"]  # the version indexed: nothing asked


def test_the_view_read_for_a_person_says_what_it_hides_and_the_search_refuses_it():
    search, memory = service([])
    whole = snapshot()
    search.index(whole)
    view = whole.model_copy(
        update={"tables": [t for t in whole.tables if t.id != "hr.salaries"], "metrics": []}
    )
    view._hidden = (frozenset({"hr.salaries"}), frozenset())
    runner_with(search, [])._searched("p", view, "급여")
    assert "hr.salaries" in repr(memory.queries[-1][1].filter)


def test_a_search_past_its_budget_links_the_question_without_it(monkeypatch):
    import time as clock

    from application.questions import question_runner

    search, _ = service([])
    search.index(snapshot())
    slow = search.find
    monkeypatch.setattr(search, "find", lambda *a, **k: (clock.sleep(0.5), slow(*a, **k))[1])
    monkeypatch.setattr(question_runner, "KNOWLEDGE_SEARCH_S", 0.05)
    assert runner_with(search, [])._searched("p", snapshot(), "재방문율") is None


def test_records_not_found_yet_are_still_held_in_the_ledger(monkeypatch):
    calls: list[str] = []
    search, memory = service(calls)
    search.ready_wait_s = 0

    def busy(*_):
        raise TimeoutError("read timed out")

    index = search.index_records
    search.index_records = type(index)(
        put=index.put, delete=index.delete, search=index.search, visible=busy
    )
    done = search.index(snapshot())
    assert done["not_found_yet"] == 1 and done["put"] == len(memory.items[KNOWLEDGE])
    assert search.indexed_version("p") == 1
    calls.clear()
    assert search.index(snapshot(version=2))["put"] == 0 and calls == []


def waiting(search: KnowledgeSearch, seen: Callable[[], bool]) -> None:
    """The index as it stands while what was just put is not found yet (`seen` says when)."""
    search.ready_wait_s = 0
    index = search.index_records
    search.index_records = type(index)(
        put=index.put, delete=index.delete, search=index.search, visible=lambda *_: seen()
    )


def changed_term(version: int, meaning: str, **changes) -> KnowledgeSnapshot:
    held = snapshot(version=version, **changes)
    held.terms[0] = held.terms[0].model_copy(update={"meaning": meaning})
    return held


def test_a_changed_item_is_found_by_its_record_of_before_until_the_new_one_is_found():
    search, memory = service([])
    search.index(snapshot(version=1))
    said = "청솔지표"
    old = {k for k in memory.items[KNOWLEDGE] if "#term#" in k}
    found = [False]
    waiting(search, lambda: found[0])

    done = search.index(changed_term(2, "revisit, 기준 0.70"))
    assert done["put"] == 1 and done["deleted"] == 0 and done["not_found_yet"] == 1
    both = {k for k in memory.items[KNOWLEDGE] if "#term#" in k}
    assert old < both and len(both) == 2  # neither is given up for the other
    assert search.standing("p") == (2, True)
    # Whichever record is found, the item is said as the version read says it.
    now = changed_term(2, "revisit, 기준 0.70")
    assert said in search.find(now, said).terms

    found[0] = True
    again = search.index(now)
    assert again == {"put": 0, "deleted": 1, "kept": len(memory.items[KNOWLEDGE])}
    assert {k for k in memory.items[KNOWLEDGE] if "#term#" in k} == both - old
    assert search.standing("p") == (2, False)


def test_an_item_that_went_is_deleted_whether_or_not_what_was_put_is_found():
    search, memory = service([])
    search.index(snapshot(version=1))
    waiting(search, lambda: False)
    without = changed_term(2, "다른 뜻", metrics=[snapshot().metrics[0]])
    done = search.index(without)
    assert done["deleted"] == 1 and done["not_found_yet"] == 1
    left = {k.split("#")[1] for k in memory.items[KNOWLEDGE]}
    assert left == {"metric", "term", "table", "column"}
    assert sum("#metric#" in k for k in memory.items[KNOWLEDGE]) == 1


def test_a_question_asks_for_the_pass_that_looks_again_and_says_it_on_its_trace():
    search, _ = service([])
    waiting(search, lambda: False)
    search.index(snapshot(version=1))
    requested: list[str] = []
    runner = runner_with(search, requested)
    with tracing(Trace({"question": "q"})) as trace:
        runner._searched("p", snapshot(version=1), "revisit")
        runner._searched("p", snapshot(version=1), "revisit")
    assert requested == ["p"]  # once a version, as for an index behind
    spans = [s for s in trace.spans if s["kind"] == "search.knowledge"]
    assert [(s["behind"], s["unseen"]) for s in spans] == [(False, True)] * 2
    waiting(search, lambda: True)
    search.index(snapshot(version=1))
    assert search.standing("p") == (1, False)


def test_a_question_wakes_the_collection_with_one_small_search_and_never_fails_for_it():
    search, memory = service([])
    search.dimension = DIM
    search.warm("p")
    assert memory.queries == []  # no index for the project: nothing asked
    search.index(snapshot())
    search.warm("p")
    ((name, query),) = memory.queries
    assert name == KNOWLEDGE and query.size == 1 and query.vector is not None

    def down(*_):
        raise RuntimeError("down")

    index = search.index_records
    search.index_records = type(index)(
        put=index.put, delete=index.delete, search=down, visible=index.visible
    )
    search.warm("p")  # logged, not raised


def test_a_word_of_a_definition_is_looked_up_among_its_kinds_by_words_and_meaning():
    from core.knowledge.model import Individual, RelationType

    known = snapshot(
        individuals=[
            Individual(name="봄날카페", synonyms=["CafeNorth"], description="커피 브랜드")
        ],
        relation_types=[
            RelationType(
                name="근처", label="근처", description="두 장소가 가까이 있음", domain="", range=""
            )
        ],
    )
    found = {(r.kind, r.item_id) for r in records(known)}
    assert {("individual", "봄날카페"), ("relation", "근처")} <= found
    calls: list[str] = []
    search, _ = service(calls)
    search.index(known)
    # Its other word finds it, of its kind only; a question's seeds never hold one (QUOTA).
    assert search.lookup(known, "CafeNorth", ["individual"]) == [("individual", "봄날카페")]
    # Of the kinds asked only (the stand-in's vectors are all near: no floor is read here).
    assert all(kind == "relation" for kind, _ in search.lookup(known, "CafeNorth", ["relation"]))
    assert search.lookup(known, "가까이", ["relation"]) == [("relation", "근처")]
    seeds = search.find(known, "CafeNorth 근처 매장")
    assert not any(" individual " in r or " relation " in r for r in seeds.reasons)


def test_a_definition_s_lookup_asks_an_index_behind_up_once_a_version():
    search, _ = service([])
    search.index(snapshot(version=1))
    requested: list[str] = []
    runner = runner_with(search, requested)
    runner.index_current("p", 1)
    assert requested == []  # current: nothing asked
    runner.index_current("p", 2)
    runner.index_current("p", 2)
    assert requested == ["p"]
    # A question on the same version asks it no more.
    runner._searched("p", snapshot(version=2), "revisit")
    assert requested == ["p"]
