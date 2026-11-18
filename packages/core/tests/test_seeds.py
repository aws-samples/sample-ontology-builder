"""Seeds found by an approved name: the item, its meaning's other members, their tables;
never an item the person's view does not hold."""

from datetime import UTC, datetime

from core.knowledge import meanings
from core.knowledge.edit import MeaningLink, apply_changes
from core.knowledge.model import MetricKnowledge, TermKnowledge, TermRef
from core.query import linking
from core.query.seeds import Seeds, named
from packages.core.tests.test_query_semantics import column, snapshot, table

WHEN = datetime(2026, 11, 17, tzinfo=UTC)


def known():
    visits = table("d.visits", [column("uid", "string", "identifier")])
    users = table("d.users", [column("uid", "string", "identifier")])
    noise = [table(f"d.noise{i}", [column("x", "string", "attribute")]) for i in range(30)]
    held = snapshot([visits, users, *noise], [])
    held.metrics = [
        MetricKnowledge(
            id="d.visits.return_rate",
            name="return_rate",
            label="재방문율",
            table="d.visits",
            aggregation="count_distinct",
            target_column="uid",
            time_column=None,
        )
    ]
    held.terms = [
        TermKnowledge(
            term="청솔지표",
            meaning="사내에서 재방문율을 부르는 이름",
            refers=[TermRef(table="d.users")],
            source="approved",
            added_by="owner",
            added_at=WHEN,
        )
    ]
    mid = meanings.new_meaning_id()
    return apply_changes(
        held,
        [
            MeaningLink(
                meaning=mid,
                metrics=["d.visits.return_rate"],
                terms=["청솔지표"],
                evidence=["지표 정의서"],
                decided_by="owner",
                decided_at=WHEN,
            )
        ],
    )


def test_a_name_of_one_member_seeds_every_member_and_their_tables():
    held = known()
    seeds = named(held, "지난달 청솔지표 추이")
    assert seeds.metrics == {"d.visits.return_rate"} and seeds.terms == {"청솔지표"}
    assert seeds.table_ids(held) == {"d.visits", "d.users"}
    assert any("청솔지표" in r for r in seeds.reasons)


def test_a_seed_outside_the_view_is_dropped():
    held = known()
    narrowed = held.model_copy(update={"metrics": [], "terms": held.terms})
    seeds = Seeds(metrics=frozenset({"d.visits.return_rate"}), terms=frozenset({"x"}))
    assert not seeds.within(narrowed)


def test_linking_starts_from_the_seeded_tables_whatever_bm25_ranks(monkeypatch):
    held = known()
    monkeypatch.setattr(linking, "pick_tables", lambda *a, **k: ([], {}))
    chosen = linking.link("청솔지표 알려줘", held, client=None, model_id="m", most=1)
    assert {"d.visits", "d.users"} <= chosen.tables
    assert chosen.ranked[:2] == ("d.users", "d.visits")
    assert chosen.seeds.metrics == {"d.visits.return_rate"}
    searched = Seeds(tables=frozenset({"d.noise7"}))
    wider = linking.link("아무 말", held, client=None, model_id="m", most=1, found=searched)
    assert "d.noise7" in wider.tables


def test_a_concept_the_question_names_seeds_no_table():
    from core.knowledge.model import Concept

    held = known()
    held.concepts = [
        Concept(
            name="service",
            label="서비스",
            identifiers=[f"d.noise{i}.x" for i in range(20)],
        )
    ]
    seeds = named(held, "서비스별 재방문율")
    assert "service" in seeds.concepts
    # The metric and its meaning's term bring theirs; the concept brings none.
    assert seeds.table_ids(held) == {"d.visits", "d.users"}


def test_a_name_many_items_share_adds_no_table_but_keeps_them_where_linked(monkeypatch):
    from core.query.seeds import named_widely

    held = known()
    held.metrics = [
        *held.metrics,
        *[
            MetricKnowledge(
                id=f"d.noise{i}.devices",
                name=f"devices_{i}",
                label="단말 수",
                table=f"d.noise{i}",
                aggregation="count",
                target_column=None,
                time_column=None,
            )
            for i in range(10)
        ],
    ]
    question = "단말 수 알려줘"
    assert not named(held, question).metrics
    assert len(named_widely(held, question).metrics) == 10
    monkeypatch.setattr(linking, "pick_tables", lambda *a, **k: ([], {}))
    chosen = linking.link(question, held, client=None, model_id="m", most=1)
    assert len(chosen.tables) < 5
    assert len(chosen.found.metrics) == 10


def test_lean_linking_keeps_the_pick_and_the_seeds_whole_and_bm25_s_by_their_keys(monkeypatch):
    held = known()
    monkeypatch.setattr(linking, "pick_tables", lambda *a, **k: (["d.noise3"], {}))
    lean = linking.link("청솔지표 noise7 x", held, client=None, model_id="m", most=2, lean=True)
    # BM25 alone named noise7: linked, by its keys (not whole) once the model picked.
    assert "d.noise7" in lean.tables and "d.noise7" not in lean.whole
    assert {"d.noise3", "d.visits", "d.users"} <= lean.tables
    assert lean.whole == {"d.noise3", "d.visits", "d.users"}
    # id, label, role and identity; no description
    assert lean.tier0 == linking.tier0(held, described=False)
    assert all(len(line) == 4 for line in lean.tier0)
    wide = linking.link("청솔지표 noise7 x", held, client=None, model_id="m", most=2)
    assert "d.noise7" in wide.tables and not wide.whole and len(wide.tier0[0]) == 4


def test_lean_linking_falls_back_to_bm25_when_the_pick_fails(monkeypatch):
    held = known()

    def failing(*_a, **_k):
        raise RuntimeError("model down")

    monkeypatch.setattr(linking, "pick_tables", failing)
    lean = linking.link("noise7 x", held, client=None, model_id="m", most=2, lean=True)
    assert "d.noise7" in lean.tables and not lean.whole
