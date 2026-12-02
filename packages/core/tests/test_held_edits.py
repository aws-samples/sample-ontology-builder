"""A person's edit the source changed under, said after a re-analysis replays it
(core.knowledge.held_edits): a decision its column's evidence no longer bears, and an edit
naming values the column no longer holds."""

from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter

from core.analysis.interpret import Filter
from core.knowledge.edit import (
    Change,
    ColumnUpdate,
    EditError,
    MetricAdd,
    MetricDefinition,
    TermAdd,
    TermUpdate,
    recorded,
    replay,
)
from core.knowledge.held_edits import (
    basis_held,
    held_edits,
    may_hold,
    rebuilt,
    still_held,
    values_held,
)
from core.knowledge.merge import replace_source
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.knowledge.value_semantics import column_basis
from core.sources.value_semantics import ValueDecision


def snapshot(values=("_", "NA", "A"), description="", columns=("code",), rows=12, partition=None):
    """A branch table of `rows` rows (fewer than one sample: read whole), unpartitioned
    unless `partition` names its pinned one."""
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="d.branch",
                source_id="s",
                database="d",
                name="branch",
                label="지점",
                rows=rows,
                temporal_partition_keys=["dt"] if partition else [],
                latest_partition={"dt": partition} if partition else {},
                columns=[
                    ColumnKnowledge(
                        name=name,
                        type="string",
                        values=list(values),
                        source_description=description,
                    )
                    for name in columns
                ],
            )
        ],
        joins=[],
        metrics=[],
        concepts=[],
        code_domains=[],
    )


def analysed(saved, fresh):
    """The knowledge a re-analysis of source s publishes over `saved`: its edits replayed."""
    merged, _ = replay(replace_source(saved, fresh, "s"))
    return merged


def term(word, refers):
    return TermKnowledge(
        term=word,
        meaning=f"{word}의 뜻",
        refers=refers,
        source="conversation:c1",
        added_by="u",
        added_at=datetime.now(UTC),
    )


def change(held):
    return TypeAdapter(Change).validate_python(held.change)


def test_a_no_value_decision_the_source_moved_under_is_said_with_the_evidence_then_and_now():
    saved = recorded(
        snapshot(description="코드"),
        [ColumnUpdate(table="d.branch", column="code", no_value_marker="_")],
    )
    published = analysed(saved, snapshot(description="코드: _ = 본점"))
    assert published.table("d.branch").columns[0].no_value_marker is None  # not replayed
    [held] = basis_held(published, saved, "s")
    assert held.code == "no_value.basis_changed"
    assert held.target == "d.branch.code"
    assert "지점.code" in held.question
    assert "'코드' → '코드: _ = 본점'" in held.reason
    assert "그대로 다시 적용" in held.reason and "버리기" in held.reason
    # Adopted, it is applied again on the evidence now, and asked no more.
    again = recorded(published, [change(held)])
    assert again.table("d.branch").columns[0].no_value_marker == "_"
    assert basis_held(again, saved, "s") == []
    assert not still_held(again, held)
    # Asked of another source, nothing.
    assert basis_held(published, saved, "other") == []


def test_a_value_meaning_decided_on_other_evidence_is_restated_on_the_evidence_now():
    known = snapshot(description="코드")
    column = known.table("d.branch").columns[0]
    decided = ColumnUpdate(
        table="d.branch",
        column="code",
        value_decision=ValueDecision(
            project_id="p",
            value="NA",
            meaning="not_applicable",
            basis=column_basis(known.table("d.branch"), column),
            members=["d.branch.code"],
        ),
    )
    saved = recorded(known, [decided])
    published = analysed(saved, snapshot(description="새 설명"))
    [held] = basis_held(published, saved)
    assert held.code == "value.basis_changed"
    assert "'NA'" in held.reason and "해당 없음" in held.reason
    now = column_basis(published.table("d.branch"), published.table("d.branch").columns[0])
    assert held.change["value_decision"]["basis"] == now
    assert still_held(published, held)
    # The same finding of the next analysis is the same, by its key.
    assert [
        h.key for h in basis_held(analysed(published, snapshot(description="새 설명")), None)
    ] == [held.key]


def test_a_decision_on_the_same_evidence_is_held_by_nothing():
    saved = recorded(
        snapshot(), [ColumnUpdate(table="d.branch", column="code", no_value_marker="_")]
    )
    published = analysed(saved, snapshot())
    assert held_edits(published, saved) == []
    # Nothing that could be held: the version before is not worth reading.
    assert not may_hold(published, "s")
    # An edit naming values the data holds: nothing to read it for either.
    worded = recorded(
        published,
        [TermAdd(term=term("주요", [TermRef(table="d.branch", column="code", values=["A"])]))],
    )
    assert not may_hold(worded, "s")
    # One naming a value the data does not hold now: of its source alone.
    missing = recorded(
        published,
        [TermAdd(term=term("폐점", [TermRef(table="d.branch", column="code", values=["Z"])]))],
    )
    assert may_hold(missing, "s") and not may_hold(missing, "other")


def test_a_terms_value_gone_from_its_column_is_said_and_dropped_on_adoption():
    saved = recorded(
        snapshot(),
        [
            TermAdd(
                term=term(
                    "운영 지점",
                    [TermRef(table="d.branch", column="code", values=["NA", "A"])],
                )
            ),
            TermAdd(term=term("폐점", [TermRef(table="d.branch", column="code", values=["NA"])])),
        ],
    )
    published = analysed(saved, snapshot(values=("_", "A")))
    held = {h.target: h for h in values_held(published, saved, "s")}
    assert set(held) == {"운영 지점", "폐점"}
    assert held["운영 지점"].values == ["NA"]
    assert "'NA'" in held["운영 지점"].question and "지점.code" in held["운영 지점"].reason
    assert still_held(published, held["운영 지점"])
    dropped = recorded(published, [change(held["운영 지점"])])
    [ref] = next(t for t in dropped.terms if t.term == "운영 지점").refers
    assert ref.values == ["A"]
    assert not still_held(dropped, held["운영 지점"])
    # A refer that would be left no value is not emptied: with none it would mean the
    # whole column. The card says the term names nothing now; its change keeps it as is.
    assert held["폐점"].empties and not held["운영 지점"].empties
    assert "아무것도 가리키지 않습니다" in held["폐점"].question
    assert any("바꾸지 않음" in a for a in held["폐점"].alternatives)
    kept = recorded(published, [change(held["폐점"])])
    [ref] = next(t for t in kept.terms if t.term == "폐점").refers
    assert ref.values == ["NA"]


def test_a_value_not_known_before_or_a_column_of_values_not_all_known_is_not_said():
    with_term = [
        TermAdd(term=term("주요", [TermRef(table="d.branch", column="code", values=["Z"])]))
    ]
    saved = recorded(snapshot(), with_term)
    # Z was never listed: nothing says it went.
    assert values_held(analysed(saved, snapshot(values=("_", "A"))), saved) == []
    listed = recorded(snapshot(values=("Z", "A")), with_term)
    # Now too many values to list: none is known gone.
    assert values_held(analysed(listed, snapshot(values=())), listed) == []


def test_a_value_missing_from_a_sample_or_a_partition_is_not_said_gone():
    """The profile lists one pinned partition's sample: a code absent from today's
    partition (R, returns made on other days), or from a sample of a larger table, is no
    code gone from the data."""
    with_term = [
        TermAdd(term=term("반품", [TermRef(table="d.branch", column="code", values=["R"])]))
    ]
    for read in ({"partition": "2026-12-01"}, {"rows": 1_000_000}, {"rows": None}):
        saved = recorded(snapshot(values=("R", "A"), **read), with_term)
        published = analysed(saved, snapshot(values=("A",), **read))
        assert values_held(published, saved) == []
        assert not may_hold(published, "s")
    # Read whole (no partition, fewer rows than one sample): R is gone.
    saved = recorded(snapshot(values=("R", "A")), with_term)
    [held] = values_held(analysed(saved, snapshot(values=("A",))), saved)
    assert held.values == ["R"]


def test_a_metric_filter_left_no_value_is_never_widened_to_every_row():
    """환불 건수 counts the rows of code R: its only value gone, dropping it would count
    every row. The card asks a person, its change keeps the filter."""
    added = MetricAdd(
        table="d.branch",
        name="refunds",
        definition=MetricDefinition(
            label="환불 건수",
            aggregation="count",
            filters=[Filter(column="code", op="=", value="R")],
        ),
    )
    saved = recorded(snapshot(values=("R", "A")), [added])
    published = analysed(saved, snapshot(values=("A",)))
    [held] = values_held(published, saved)
    assert held.empties and "아무것도 가리키지 않습니다" in held.question
    fixed = recorded(published, [change(held)])
    [f] = next(m for m in fixed.metrics if m.name == "refunds").filters
    assert (f.op, f.value) == ("=", "R")
    assert rebuilt(published, held) == change(held)


def test_a_cards_change_adopted_after_its_item_changed_is_refused():
    """The term was edited by a person after the card: adopting the card's copy would put
    back what they changed."""
    saved = recorded(
        snapshot(),
        [
            TermAdd(
                term=term(
                    "운영 지점", [TermRef(table="d.branch", column="code", values=["NA", "A"])]
                )
            )
        ],
    )
    published = analysed(saved, snapshot(values=("_", "A")))
    [held] = values_held(published, saved)
    assert rebuilt(published, held) == change(held)
    edited = recorded(published, [TermUpdate(term="운영 지점", synonyms=["영업 지점"])])
    with pytest.raises(EditError, match="대상 항목이 바뀌었습니다"):
        rebuilt(edited, held)
    # The decision card alike: its column decided on by a person since.
    decided = recorded(
        snapshot(description="코드"),
        [ColumnUpdate(table="d.branch", column="code", no_value_marker="_")],
    )
    moved = analysed(decided, snapshot(description="새 설명"))
    [basis] = basis_held(moved, decided)
    relabelled = recorded(moved, [ColumnUpdate(table="d.branch", column="code", label="지점 코드")])
    with pytest.raises(EditError, match="대상 항목이 바뀌었습니다"):
        rebuilt(relabelled, basis)
    assert rebuilt(moved, basis) == change(basis)


def test_a_column_gone_from_a_table_still_read_is_said():
    saved = recorded(
        snapshot(columns=("code", "kind")),
        [TermAdd(term=term("직영", [TermRef(table="d.branch", column="kind", values=["A"])]))],
    )
    [held] = values_held(analysed(saved, snapshot(columns=("code",))), saved)
    assert "컬럼이 새로 분석한 데이터에 없습니다" in held.reason


def test_a_persons_metric_filter_value_gone_is_said_and_the_filter_dropped_on_adoption():
    added = MetricAdd(
        table="d.branch",
        name="na_branches",
        definition=MetricDefinition(
            label="NA 지점 수",
            aggregation="count",
            filters=[Filter(column="code", op="in", value=["NA", "A"])],
        ),
    )
    saved = recorded(snapshot(), [added])
    published = analysed(saved, snapshot(values=("_", "A")))
    [held] = values_held(published, saved)
    assert held.edit["kind"] == "metric" and "NA 지점 수" in held.question
    fixed = recorded(published, [change(held)])
    [f] = next(m for m in fixed.metrics if m.name == "na_branches").filters
    assert f.value == ["A"]


def test_a_code_label_of_an_adopted_documents_definition_whose_code_went_is_said():
    adopted = term("강남점", []).model_copy(
        update={
            "document_definition": {
                "word": "강남점",
                "meaning": "1번 지점",
                "document_id": "doc",
                "structure": {
                    "code_labels": [
                        {"table": "d.branch", "column": "code", "value": "NA", "label": "강남점"},
                        {"table": "d.branch", "column": "code", "value": "A", "label": "판교점"},
                    ]
                },
            }
        }
    )
    saved = recorded(snapshot(), [TermAdd(term=adopted)])
    published = analysed(saved, snapshot(values=("_", "A")))
    [held] = values_held(published, saved)
    assert held.edit["kind"] == "code_label" and held.values == ["NA"]
    fixed = recorded(published, [change(held)])
    labels = next(t for t in fixed.terms if t.term == "강남점").document_definition["structure"][
        "code_labels"
    ]
    assert [c["value"] for c in labels] == ["A"]
