"""Business meanings: a person links items as one meaning (with evidence), the link is
replayed over a re-analysis, the names find every member, and an item is of one meaning."""

from datetime import UTC, datetime

import pytest

from core.knowledge import meanings
from core.knowledge.edit import (
    EditError,
    MeaningLink,
    MeaningUnlink,
    apply_changes,
    lost_edits,
    recorded,
    replay,
)
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)

VISITS = TableKnowledge(
    id="dw.visits",
    source_id="s1",
    database="dw",
    name="visits",
    columns=[ColumnKnowledge(name="uid", type="string"), ColumnKnowledge(name="dt", type="date")],
)
RETURN_RATE = MetricKnowledge(
    id="dw.visits.return_rate",
    name="return_rate",
    label="재방문율",
    table="dw.visits",
    aggregation="count_distinct",
    target_column="uid",
    time_column="dt",
)
WHEN = datetime(2026, 11, 17, tzinfo=UTC)


def term(name: str, meaning: str) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=meaning, source="conversation:c1", added_by="alice", added_at=WHEN
    )


TERM = term("청솔지표", "재방문율을 부르는 사내 이름")


def snapshot(**changes) -> KnowledgeSnapshot:
    base = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=WHEN,
        analysis_runs=[],
        tables=[VISITS],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[RETURN_RATE],
        terms=[TERM],
    )
    return base.model_copy(update=changes)


def link(meaning_id: str, **fields) -> MeaningLink:
    return MeaningLink(
        meaning=meaning_id,
        evidence=["지표 정의서 3쪽: 청솔지표 = 재방문율"],
        decided_by="person:alice",
        decided_at=WHEN,
        **fields,
    )


def test_a_meaning_id_is_minted_random_and_well_formed():
    first, second = meanings.new_meaning_id(), meanings.new_meaning_id()
    assert first != second
    assert meanings.MEANING_ID.match(first) and meanings.MEANING_ID.match(second)


def test_a_link_marks_its_members_and_keeps_the_decision_with_its_evidence():
    mid = meanings.new_meaning_id()
    linked = apply_changes(
        snapshot(),
        [
            link(
                mid,
                labels={"ko": "재방문율", "en": "Return Visit Rate"},
                alt_labels={"ko": ["리텐션"]},
                metrics=[RETURN_RATE.id],
                terms=["청솔지표"],
            )
        ],
    )
    assert linked.metrics[0].meaning_id == mid and linked.terms[0].meaning_id == mid
    (meaning,) = linked.meanings
    assert meaning.labels["en"] == "Return Visit Rate"
    assert meaning.decision.decided_by == "person:alice"
    assert meaning.decision.evidence == ["지표 정의서 3쪽: 청솔지표 = 재방문율"]
    # The item keeps its own definition: a link changes no formula.
    assert linked.metrics[0].aggregation == RETURN_RATE.aggregation


def test_every_name_of_a_meaning_finds_all_of_its_members():
    mid = meanings.new_meaning_id()
    linked = apply_changes(
        snapshot(),
        [
            link(
                mid,
                labels={"en": "Return Visit Rate"},
                metrics=[RETURN_RATE.id],
                terms=["청솔지표"],
            )
        ],
    )
    for question in ("지난주 청솔지표 알려줘", "return visit rate last week", "재방문율 추이"):
        found = meanings.expanded(linked, meanings.named_in(linked, question))
        assert ("metric", RETURN_RATE.id) in {(n.kind, n.id) for n in found}, question
        assert ("term", "청솔지표") in {(n.kind, n.id) for n in found}, question


def test_a_name_inside_a_longer_found_name_is_not_counted_again():
    extra = term("재방문", "다시 온 방문")
    found = meanings.named_in(snapshot(terms=[TERM, extra]), "재방문율 보여줘")
    assert [(n.kind, n.id) for n in found] == [("metric", RETURN_RATE.id)]


def test_a_short_latin_name_matches_only_as_a_word():
    held = snapshot(terms=[term("DAU", "일간 활성 사용자")])
    assert meanings.named_in(held, "어제 DAU 알려줘")
    assert not meanings.named_in(held, "daughter accounts")


def test_one_name_of_several_items_keeps_them_all_never_one_id():
    other = RETURN_RATE.model_copy(update={"id": "dw.visits.return_rate_web", "name": "rr_web"})
    index = meanings.alias_index(snapshot(metrics=[RETURN_RATE, other]))
    assert {n.id for n in index["재방문율"]} == {RETURN_RATE.id, other.id}


def test_an_item_of_another_meaning_is_refused_until_unlinked():
    first, second = meanings.new_meaning_id(), meanings.new_meaning_id()
    held = apply_changes(snapshot(), [link(first, metrics=[RETURN_RATE.id])])
    with pytest.raises(EditError, match="다른 의미"):
        apply_changes(held, [link(second, metrics=[RETURN_RATE.id])])
    moved = apply_changes(
        held,
        [
            MeaningUnlink(meaning=first, metrics=[RETURN_RATE.id]),
            link(second, metrics=[RETURN_RATE.id]),
        ],
    )
    assert moved.metrics[0].meaning_id == second
    # The first meaning had no other member: it went with its last item.
    assert [m.id for m in moved.meanings] == [second]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (link("K-137", metrics=[RETURN_RATE.id]), "형식"),
        (link(meanings.new_meaning_id(), metrics=["dw.visits.ghost"]), "없는 지표"),
        (link(meanings.new_meaning_id()), "연결할 항목"),
        (MeaningUnlink(meaning=meanings.new_meaning_id(), terms=["청솔지표"]), "없는 의미"),
        (
            link(meanings.new_meaning_id(), broader=meanings.new_meaning_id(), terms=["청솔지표"]),
            "broader",
        ),
    ],
)
def test_links_that_cannot_hold_are_refused(change, reason):
    with pytest.raises(EditError, match=reason):
        apply_changes(snapshot(), [change])


def test_a_link_needs_evidence():
    with pytest.raises(ValueError):
        MeaningLink(
            meaning=meanings.new_meaning_id(),
            evidence=[],
            decided_by="person:alice",
            decided_at=WHEN,
            terms=["청솔지표"],
        )


def test_a_person_link_is_replayed_over_a_re_analysis_and_never_lost():
    mid = meanings.new_meaning_id()
    held = recorded(snapshot(), [link(mid, metrics=[RETURN_RATE.id], terms=["청솔지표"])])
    # A re-analysis writes the items again, with no meaning: the edit puts it back.
    fresh = snapshot().model_copy(update={"edits": held.edits})
    again, skipped = replay(fresh)
    assert skipped == []
    assert again.metrics[0].meaning_id == mid and again.meanings == held.meanings
    assert lost_edits(held, again) == []
    assert lost_edits(held, fresh)  # a candidate without it has lost the decision


def test_linking_again_extends_the_meaning_and_keeps_both_evidences():
    mid = meanings.new_meaning_id()
    first = apply_changes(snapshot(), [link(mid, metrics=[RETURN_RATE.id])])
    more = MeaningLink(
        meaning=mid,
        terms=["청솔지표"],
        evidence=["2026-11 회의록"],
        decided_by="person:bob",
        decided_at=WHEN,
    )
    second = apply_changes(first, [more])
    (meaning,) = second.meanings
    assert meaning.decision.evidence == ["지표 정의서 3쪽: 청솔지표 = 재방문율", "2026-11 회의록"]
    assert meaning.decision.decided_by == "person:bob"
    assert second.terms[0].meaning_id == mid


def test_a_snapshot_without_meanings_reads_and_writes_as_before():
    plain = snapshot()
    dumped = plain.model_dump(mode="json")
    assert "meanings" not in dumped
    assert "meaning_id" not in dumped["metrics"][0]
    assert KnowledgeSnapshot.model_validate(dumped) == plain


def test_a_meaning_is_published_as_a_skos_concept_its_members_point_at():
    from rdflib import Literal
    from rdflib.namespace import RDF, SKOS

    from core.knowledge.rdf import KN, ontology_graph

    mid = meanings.new_meaning_id()
    linked = apply_changes(
        snapshot(),
        [
            link(
                mid,
                labels={"ko": "재방문율", "en": "Return Visit Rate"},
                alt_labels={"ko": ["청솔지표"]},
                scope_note="웹과 앱 방문 모두",
                metrics=[RETURN_RATE.id],
                terms=["청솔지표"],
            )
        ],
    )
    graph = ontology_graph(linked)
    (node,) = graph.subjects(RDF.type, KN.Meaning)
    assert (node, RDF.type, SKOS.Concept) in graph
    assert (node, SKOS.prefLabel, Literal("Return Visit Rate", lang="en")) in graph
    assert (node, SKOS.altLabel, Literal("청솔지표", lang="ko")) in graph
    assert (node, SKOS.scopeNote, Literal("웹과 앱 방문 모두", lang="ko")) in graph
    assert (node, KN.decidedBy, Literal("person:alice")) in graph
    assert len(list(graph.subjects(KN.meaning, node))) == 2
    assert str(node).endswith(f"meaning/{mid}")


def test_a_rename_keeps_the_meaning_but_a_changed_definition_waits_for_review():
    from core.knowledge.edit import MetricUpdate

    mid = meanings.new_meaning_id()
    linked = apply_changes(snapshot(), [link(mid, metrics=[RETURN_RATE.id], terms=["청솔지표"])])
    (meaning,) = linked.meanings
    assert set(meaning.decision.definitions) == {f"metric:{RETURN_RATE.id}", "term:청솔지표"}
    renamed = apply_changes(linked, [MetricUpdate(metric=RETURN_RATE.id, label="재방문 비율")])
    assert meanings.stale(renamed) == []
    found = meanings.expanded(renamed, meanings.named_in(renamed, "청솔지표 알려줘"))
    assert ("metric", RETURN_RATE.id) in {(n.kind, n.id) for n in found}
    redefined = apply_changes(linked, [MetricUpdate(metric=RETURN_RATE.id, aggregation="count")])
    assert meanings.stale(redefined) == [(mid, f"metric:{RETURN_RATE.id}")]
    # Its link is kept for review, but the term no longer brings the changed metric...
    assert redefined.metrics[0].meaning_id == mid
    found = meanings.expanded(redefined, meanings.named_in(redefined, "청솔지표 알려줘"))
    assert ("metric", RETURN_RATE.id) not in {(n.kind, n.id) for n in found}
    # ...until a person links it again on its new definition.
    again = apply_changes(redefined, [link(mid, metrics=[RETURN_RATE.id])])
    assert meanings.stale(again) == []


def test_a_replayed_link_keeps_the_definitions_it_was_decided_on():
    from core.knowledge.edit import MetricUpdate

    mid = meanings.new_meaning_id()
    held = recorded(snapshot(), [link(mid, metrics=[RETURN_RATE.id], terms=["청솔지표"])])
    assert held.edits[-1]["definitions"]
    # A re-analysis that defines the metric otherwise: the replayed link sees the change.
    changed = apply_changes(snapshot(), [MetricUpdate(metric=RETURN_RATE.id, aggregation="count")])
    again, skipped = replay(changed.model_copy(update={"edits": held.edits}))
    assert skipped == []
    assert meanings.stale(again) == [(mid, f"metric:{RETURN_RATE.id}")]


def test_a_linked_meaning_reaches_the_catalog_with_every_name_and_its_items():
    from core.query.intent import catalog

    assert "meanings" not in catalog(snapshot())  # none linked: the catalog as it was
    mid = meanings.new_meaning_id()
    linked = apply_changes(
        snapshot(),
        [
            link(
                mid,
                labels={"ko": "재방문율", "en": "Return Visit Rate"},
                alt_labels={"ko": ["청솔지표"]},
                definition="한 번 이상 다시 온 사용자의 비율",
                metrics=[RETURN_RATE.id],
            )
        ],
    )
    (shown,) = catalog(linked)["meanings"]
    assert shown["names"] == ["Return Visit Rate", "재방문율", "청솔지표"]
    assert shown["items"] == [f"metric:{RETURN_RATE.id}"]
    assert shown["definition"].startswith("한 번")


def test_a_rule_that_leaves_rows_out_of_the_metrics_table_changes_its_meaning():
    """2026-11-30 review: an excluded-user flag set on the metric's table after the meaning
    was decided changed what it counted, and the meaning still took it."""
    mid = meanings.new_meaning_id()
    linked = apply_changes(snapshot(), [link(mid, metrics=[RETURN_RATE.id], terms=["청솔지표"])])
    flagged = VISITS.model_copy(
        update={
            "columns": [
                *VISITS.columns,
                ColumnKnowledge(name="test_user", type="string", excludes_rows_when="Y"),
            ]
        }
    )
    ruled = linked.model_copy(update={"tables": [flagged]})
    assert meanings.stale(ruled) == [(mid, f"metric:{RETURN_RATE.id}")]
    # The value it leaves out is part of it too.
    other = flagged.model_copy(
        update={
            "columns": [
                *VISITS.columns,
                ColumnKnowledge(name="test_user", type="string", excludes_rows_when="1"),
            ]
        }
    )
    decided = apply_changes(ruled, [link(mid, metrics=[RETURN_RATE.id])])
    assert meanings.stale(decided) == []
    assert meanings.stale(decided.model_copy(update={"tables": [other]})) != []


def test_a_ratio_changes_with_its_denominator():
    visits = MetricKnowledge(
        id="dw.visits.visits", name="visits", label="방문 수", table="dw.visits",
        aggregation="count", target_column=None, time_column="dt",
    )  # fmt: skip
    ratio = RETURN_RATE.model_copy(update={"divide_by": visits.id})
    mid = meanings.new_meaning_id()
    linked = apply_changes(
        snapshot(metrics=[ratio, visits]), [link(mid, metrics=[ratio.id], terms=["청솔지표"])]
    )
    counted = visits.model_copy(update={"aggregation": "count_distinct", "target_column": "uid"})
    changed = linked.model_copy(
        update={"metrics": [m if m.id != visits.id else counted for m in linked.metrics]}
    )
    assert meanings.stale(changed) == [(mid, f"metric:{ratio.id}")]
    # A denominator that names the ratio back is read once, not without end.
    loop = counted.model_copy(update={"divide_by": ratio.id})
    looped = linked.model_copy(
        update={"metrics": [m if m.id != visits.id else loop for m in linked.metrics]}
    )
    assert meanings.definition(looped, "metric", ratio.id) is not None


def test_a_defined_term_changes_its_meaning_with_its_structure_and_the_definitions_it_uses():
    """2026-12-01 review: a base definition changed from 120 이상 to 150 이상 kept the
    digest of a term made of it, and the meaning still took the term."""
    from core.knowledge.model import DefinitionCondition, DefinitionStructure

    def defined(name, *, value="120", uses=()):
        return term(name, f"{name} 정의").model_copy(
            update={
                "structure": DefinitionStructure(
                    table="dw.visits",
                    conditions=[
                        DefinitionCondition(table="dw.visits", column="dt", op=">=", value=value)
                    ],
                    uses=list(uses),
                )
            }
        )

    base, made = defined("장시간 방문"), defined("충성 방문", uses=["장시간 방문"])
    mid = meanings.new_meaning_id()
    linked = apply_changes(snapshot(terms=[base, made]), [link(mid, terms=["충성 방문"])])
    assert meanings.stale(linked) == []
    # The definition it is made of changed: so has it.
    moved = linked.model_copy(
        update={"terms": [defined("장시간 방문", value="150"), *linked.terms[1:]]}
    )
    assert meanings.stale(moved) == [(mid, "term:충성 방문")]
    # Its own structure changed: so has it.
    changed = linked.terms[1].model_copy(
        update={"structure": defined("충성 방문", value="200", uses=["장시간 방문"]).structure}
    )
    own = linked.model_copy(update={"terms": [linked.terms[0], changed]})
    assert meanings.stale(own) == [(mid, "term:충성 방문")]
    # Definitions made of each other are read once each, not without end.
    looped = snapshot(terms=[defined("가", uses=["나"]), defined("나", uses=["가"])])
    assert meanings.definition(looped, "term", "가") is not None
