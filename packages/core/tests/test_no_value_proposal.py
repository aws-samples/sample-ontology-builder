"""A column's placeholder for "no value": measured on the profile, proposed, and in force
only once a person confirms it. Every table, column and value here is synthetic."""

from datetime import UTC, datetime

import pytest

from knoria_core.analysis.profile import ColumnProfile, TableProfile, ValueCount, no_value_marker
from knoria_core.knowledge.edit import ColumnUpdate, EditError, apply_changes, recorded, replay
from knoria_core.knowledge.merge import replace_source
from knoria_core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge


def sampled(counts: dict[str, int], complete: bool = True) -> ColumnProfile:
    return ColumnProfile(
        name="c",
        type="string",
        non_null=sum(counts.values()),
        distinct=len(counts),
        values_complete=complete,
        values=[ValueCount(value=v, count=n) for v, n in counts.items()],
    )


@pytest.mark.parametrize(
    "placeholder",
    ["_", "-", "--", "?", " ", "*", "·", "-/-"],
)
def test_a_value_that_can_name_nothing_is_measured_to_mark_no_value(placeholder):
    # Beside codes of any shape, one frequent or rare, as long as it repeats.
    for others in ({"A1": 40, "B2": 30}, {"10": 5, "20": 5}, {"가나": 9}):
        found = no_value_marker(sampled({placeholder: 3, **others}))
        assert found is not None and found.value == placeholder
    # A column holding nothing else: unused, every row without a value.
    assert no_value_marker(sampled({placeholder: 50})) is not None


@pytest.mark.parametrize(
    "counts",
    [
        # A one-character code, a letter or a digit of any script: a value, not its absence.
        {"Y": 90, "N": 10},
        {"0": 70, "1": 30},
        {"A": 50, "B": 20, "C": 2},
        {"무": 30, "유": 3},
        # Symbols as the column's codes (a sign, a direction): several of them.
        {"+": 40, "-": 35, "0": 25},
        {"<": 3, ">": 4, "=": 5},
        # Seen once: a stray, not the column's convention.
        {"_": 1, "X1": 50},
        # Too long for a placeholder: content of free text.
        {"=====": 4, "free text": 3},
        # Words: their counts cannot tell a code from a placeholder.
        {"none": 30, "X1": 5},
    ],
)
def test_a_code_or_a_stray_symbol_is_not_measured_to_mark_no_value(counts):
    assert no_value_marker(sampled(counts)) is None


def assembled(counts: dict[str, int]) -> KnowledgeSnapshot:
    from knoria_core.knowledge.assemble import assemble
    from knoria_core.sources.catalog import Catalog, Column, Table

    profile = sampled(counts).model_copy(update={"name": "c"})
    table = Table(database="d", name="t", columns=[Column(name="c", type="string")])
    return assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="run1",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[table]),
        profiles={
            "d.t": TableProfile(database="d", table="t", status="profiled", columns=[profile])
        },
        relationships=[],
        interpretations={},
    )


def column_of(snapshot: KnowledgeSnapshot) -> ColumnKnowledge:
    return snapshot.tables[0].columns[0]


def test_the_analysis_proposes_the_marker_with_its_share_and_does_not_apply_it():
    column = column_of(assembled({"_": 25, "A1": 60, "B2": 15}))
    assert (column.proposed_no_value_marker, column.proposed_no_value_share) == ("_", 0.25)
    assert column.no_value_marker is None
    # Named after the analysis that proposed it, once published.
    published = replace_source(None, assembled({"_": 25, "A1": 60, "B2": 15}), "s")
    assert column_of(published).proposed_no_value_marker_by == "run1"


def test_a_person_confirms_the_marker_or_declines_it_and_neither_is_asked_again():
    proposed = replace_source(None, assembled({"_": 25, "A1": 75}), "s")
    confirm = ColumnUpdate(table="d.t", column="c", no_value_marker="_")
    decline = ColumnUpdate(table="d.t", column="c", declined_no_value_marker="_")

    confirmed = column_of(apply_changes(proposed, [confirm]))
    assert confirmed.no_value_marker == "_"
    assert (confirmed.proposed_no_value_marker, confirmed.proposed_no_value_marker_by) == (
        None,
        None,
    )
    declined = column_of(apply_changes(proposed, [decline]))
    assert (declined.no_value_marker, declined.proposed_no_value_marker) == (None, None)
    assert declined.declined_no_value_markers == ["_"]
    # A marker in force, declined later, is no longer in force.
    removed = column_of(apply_changes(apply_changes(proposed, [confirm]), [decline]))
    assert (removed.no_value_marker, removed.declined_no_value_markers) == (None, ["_"])

    # The next analysis measures the same: the decision stands, replayed as people's
    # corrections are.
    for change, marker, proposal in [(confirm, "_", None), (decline, None, None)]:
        decided = recorded(apply_changes(proposed, [change]), [change])
        again, skipped = replay(replace_source(decided, assembled({"_": 20, "A1": 80}), "s"))
        column = column_of(again)
        assert not skipped
        assert (column.no_value_marker, column.proposed_no_value_marker) == (marker, proposal)


def test_a_declined_marker_is_not_proposed_again_but_another_one_is():
    declined = apply_changes(
        replace_source(None, assembled({"_": 25, "A1": 75}), "s"),
        [ColumnUpdate(table="d.t", column="c", declined_no_value_marker="_")],
    )
    same = column_of(replace_source(declined, assembled({"_": 30, "A1": 70}), "s"))
    assert same.proposed_no_value_marker is None and same.declined_no_value_markers == ["_"]
    other = column_of(replace_source(declined, assembled({"-": 30, "A1": 70}), "s"))
    assert other.proposed_no_value_marker == "-"


def test_a_marker_in_force_the_analysis_no_longer_measures_waits_as_a_proposal():
    table = TableKnowledge(
        id="d.t",
        source_id="s",
        database="d",
        name="t",
        columns=[ColumnKnowledge(name="c", type="string", no_value_marker="?")],
    )
    published = assembled({"A1": 1}).model_copy(update={"tables": [table]})
    column = column_of(replace_source(published, assembled({"A1": 70, "B2": 30}), "s"))
    assert (column.no_value_marker, column.proposed_no_value_marker) == (None, "?")


def test_a_marker_that_does_not_fit_the_column_type_is_refused():
    table = TableKnowledge(
        id="d.t",
        source_id="s",
        database="d",
        name="t",
        columns=[ColumnKnowledge(name="c", type="bigint")],
    )
    snapshot = assembled({"A1": 1}).model_copy(update={"tables": [table]})
    with pytest.raises(EditError, match="값 없음 표시"):
        apply_changes(snapshot, [ColumnUpdate(table="d.t", column="c", no_value_marker="_")])


def test_the_interpreting_model_is_told_the_measured_marker_not_asked_to_guess_one():
    from knoria_core.analysis.interpret import ColumnMeaning, evidence
    from knoria_core.sources.catalog import Column, Table

    profile = TableProfile(
        database="d",
        table="t",
        status="profiled",
        columns=[
            sampled({"_": 25, "A1": 75}).model_copy(update={"name": "c"}),
            sampled({"Y": 25, "N": 75}).model_copy(update={"name": "f"}),
        ],
    )
    table = Table(
        database="d",
        name="t",
        columns=[Column(name="c", type="string"), Column(name="f", type="string")],
    )
    said = {c["name"]: c["profile"] for c in evidence(table, profile, [], {})["columns"]}
    assert (said["c"]["no_value_marker"], said["c"]["no_value_share"]) == ("_", 0.25)
    assert "no_value_marker" not in said["f"]
    assert "no_value_marker" not in ColumnMeaning.model_json_schema()["properties"]
