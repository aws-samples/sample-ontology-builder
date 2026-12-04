"""A column's placeholder for "no value": measured on the profile, proposed, and in force
only once a person confirms it. Every table, column and value here is synthetic."""

from datetime import UTC, datetime

import pytest

from core.analysis.profile import ColumnProfile, TableProfile, ValueCount, no_value_marker
from core.knowledge.edit import ColumnUpdate, EditError, apply_changes, recorded, replay
from core.knowledge.merge import replace_source
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge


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


def assembled(
    counts: dict[str, int], description: str = "", said: dict[str, str] | None = None
) -> KnowledgeSnapshot:
    """`said`: what the interpreting model read each value the description assigns as."""
    from core.analysis.interpret import (
        ColumnMeaning,
        InterpretationResult,
        SourceValue,
        TableInterpretation,
    )
    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    profile = sampled(counts).model_copy(update={"name": "c"})
    table = Table(
        database="d",
        name="t",
        columns=[Column(name="c", type="string", description=description)],
    )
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
        interpretations={
            "d.t": InterpretationResult(
                database="d",
                table="t",
                status="interpreted",
                interpretation=TableInterpretation(
                    description="",
                    role="event",
                    grain="",
                    grain_columns=[],
                    concepts=[],
                    columns=[
                        ColumnMeaning(
                            column="c",
                            label="",
                            description="",
                            role="code",
                            source_values=[
                                SourceValue(value=v, meaning=m) for v, m in said.items()
                            ],
                        )
                    ],
                ),
            )
        }
        if said
        else {},
    )


def column_of(snapshot: KnowledgeSnapshot) -> ColumnKnowledge:
    return snapshot.tables[0].columns[0]


def test_the_analysis_proposes_the_marker_with_its_share_and_does_not_apply_it():
    column = column_of(assembled({"_": 25, "A1": 60, "B2": 15}))
    assert (column.proposed_no_value_marker, column.proposed_no_value_share) == ("_", 0.25)
    assert column.no_value_marker is None
    assert "_" in column.values
    # Named after the analysis that proposed it, once published.
    published = replace_source(None, assembled({"_": 25, "A1": 60, "B2": 15}), "s")
    assert column_of(published).proposed_no_value_marker_by == "run1"


@pytest.mark.parametrize(
    "description",
    [
        "등록 유형 (정상:_ / 로그 미발생:NO_LOG)",
        "Normal: _; No log: NO_LOG",
        "`_` = Normal | NO_LOG = No log",
        "正常\uff1a_ / ログなし\uff1aNO_LOG",
        "Normal: _; missing: _",  # source conflict, not permission to infer absence
        "유형 (로그없음:NO_LOG / 정상:_)",
        "유형 ((로그없음:NO_LOG / 정상:_))",
        "User's status (normal: _ / missing: '-')",
        "Users' status (normal: _ / missing: '-')",
        "Owner's user's status (normal: _ / missing: '-')",
        "Cafe\u0301's status (normal: _ / missing: '-')",
    ],
)
def test_explicit_source_codes_are_kept_and_not_proposed(description):
    snapshot = assembled({"_": 95, "NO_LOG": 5}, description)
    column = column_of(snapshot)
    assert column.proposed_no_value_marker is None
    assert column.values == ["_", "NO_LOG"]
    with pytest.raises(EditError, match=r"no_value\.source_conflict"):
        apply_changes(snapshot, [ColumnUpdate(table="d.t", column="c", no_value_marker="_")])


@pytest.mark.parametrize(
    ("description", "said"),
    [
        ("Missing: _", {"_": "missing"}),
        ("_ = 해당 없음", {"_": "not_applicable"}),
        ("Normal: A_B", {"A_B": "valid_code"}),
        ("a_code has an underscore", {}),
        ("유형 (값 없음:_ / A:정상)", {"_": "missing", "A": "valid_code"}),
        ("유형 (A:정상 / 값 없음:_)", {"_": "missing", "A": "valid_code"}),
    ],
)
def test_absence_definition_or_unrelated_text_still_requires_review(description, said):
    # The source's entry read by the analysis as no value is no code: the marker is
    # proposed for a person to confirm, as any.
    column = column_of(assembled({"_": 25, "A_B": 75}, description, said))
    assert column.proposed_no_value_marker == "_"
    assert "_" in column.values


def test_declining_a_legacy_measured_proposal_restores_its_code_and_removes_derived_fallback():
    from core.knowledge.model import RowIdentity

    before = assembled({"_": 25, "A1": 75})
    table = before.tables[0].model_copy(
        update={
            "columns": [
                column_of(before).model_copy(
                    update={
                        "values": ["A1"],
                        "no_value_groups": {"g": ["x"]},
                    }
                )
            ],
            "row_identities": [RowIdentity(column="c", marker="_", instead="other")],
        }
    )
    before = before.model_copy(update={"tables": [table]})
    change = ColumnUpdate(table="d.t", column="c", declined_no_value_marker="_")
    after = apply_changes(before, [change])
    assert column_of(after).values == ["A1", "_"]
    assert not column_of(after).no_value_groups
    assert not after.tables[0].row_identities
    assert apply_changes(after, [change]) == after


def test_rejecting_an_arbitrary_value_does_not_invent_an_enum_or_observation():
    before = assembled({"_": 25, "A1": 75})
    change = ColumnUpdate(table="d.t", column="c", declined_no_value_marker="not_seen")
    assert column_of(apply_changes(before, [change])).values == column_of(before).values
    before.tables[0].columns[0].values = []  # no complete enum was captured
    after = apply_changes(
        before, [ColumnUpdate(table="d.t", column="c", declined_no_value_marker="_")]
    )
    assert column_of(after).values == []


@pytest.mark.parametrize("accept", [False, True])
def test_reviewed_source_basis_survives_samples_but_not_changed_source_definition(accept):
    before = assembled({"_": 25, "A1": 75}, "Status code")
    change = ColumnUpdate(
        table="d.t",
        column="c",
        **({"no_value_marker": "_"} if accept else {"declined_no_value_marker": "_"}),
    )
    decided = recorded(before, [change])
    assert decided.edits[-1]["no_value_basis"]
    again, skipped = replay(
        replace_source(decided, assembled({"_": 10, "A1": 90}, "Status code"), "s")
    )
    assert not skipped
    assert column_of(again).proposed_no_value_marker is None
    changed, skipped = replay(
        replace_source(decided, assembled({"_": 10, "A1": 90}, "A newly defined status"), "s")
    )
    assert any("no_value.basis_changed" in problem for problem in skipped)
    assert column_of(changed).proposed_no_value_marker == "_"
    assert not column_of(changed).declined_no_value_markers


def test_legacy_decisions_are_bound_before_reanalysis_changes_the_definition():
    decided = recorded(
        assembled({"_": 25, "A1": 75}),
        [ColumnUpdate(table="d.t", column="c", declined_no_value_marker="_")],
    )
    decided.edits[0].pop("no_value_basis")
    changed, skipped = replay(
        replace_source(decided, assembled({"_": 10, "A1": 90}, "A new definition"), "s")
    )
    assert any("no_value.basis_changed" in problem for problem in skipped)
    assert column_of(changed).proposed_no_value_marker == "_"


@pytest.mark.parametrize("accept", [False, True])
def test_alias_preview_record_and_replay_use_the_same_column_and_basis(accept):
    snapshot = assembled({"_": 25, "A1": 75})
    snapshot = snapshot.model_copy(
        update={
            "tables": [snapshot.tables[0].model_copy(update={"id": "table-current"})],
            "table_aliases": {"d.t": "table-current"},
        }
    )
    change = ColumnUpdate(
        table="d.t",
        column="c",
        **({"no_value_marker": "_"} if accept else {"declined_no_value_marker": "_"}),
    )
    preview = apply_changes(snapshot, [change])
    applied = recorded(snapshot, [change])
    assert applied.tables == preview.tables
    assert applied.edits[-1]["table"] == "table-current"
    assert applied.edits[-1]["no_value_basis"]
    replayed, skipped = replay(applied)
    assert not skipped
    assert replayed.tables == applied.tables


def test_old_alias_edits_are_bound_before_the_source_is_replaced():
    old = recorded(
        assembled({"_": 25, "A1": 75}),
        [ColumnUpdate(table="d.t", column="c", declined_no_value_marker="_")],
    )
    old.edits[0].pop("no_value_basis")
    old = old.model_copy(
        update={
            "tables": [old.tables[0].model_copy(update={"id": "table-current"})],
            "table_aliases": {"d.t": "table-current"},
        }
    )
    fresh = assembled({"_": 25, "A1": 75}, "New definition")
    fresh = fresh.model_copy(
        update={
            "tables": [fresh.tables[0].model_copy(update={"id": "table-current"})],
        }
    )
    changed, skipped = replay(replace_source(old, fresh, "s"))
    assert any("no_value.basis_changed" in message for message in skipped)
    assert column_of(changed).proposed_no_value_marker == "_"


@pytest.mark.parametrize("quote", ["'", '"'])
@pytest.mark.parametrize("value", ["(none)", "a=b", "a,b", "a / b", "can't (active)", "user's a,b"])
def test_definition_containers_do_not_change_quoted_code_literals(value, quote):
    from core.sources.value_definitions import defined_code, definitions

    description = f"Type (normal: {quote}{value}{quote} / missing: '-')"
    assert definitions(description, value) == ("normal",)
    assert defined_code(description, value)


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


def test_a_confirmed_meaning_is_retained_while_its_evidence_is_unchanged():
    table = TableKnowledge(
        id="d.t",
        source_id="s",
        database="d",
        name="t",
        columns=[ColumnKnowledge(name="c", type="string", no_value_marker="?")],
    )
    published = assembled({"A1": 1}).model_copy(update={"tables": [table]})
    column = column_of(replace_source(published, assembled({"A1": 70, "B2": 30}), "s"))
    assert (column.no_value_marker, column.proposed_no_value_marker) == ("?", None)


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


def test_the_model_receives_an_observation_not_a_confirmed_missing_meaning():
    from core.analysis.interpret import ColumnMeaning, evidence
    from core.sources.catalog import Column, Table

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
    assert said["c"]["unusual_value"] == {
        "value": "_",
        "count": 25,
        "share": 0.25,
        "meaning_status": "unresolved",
    }
    assert "no_value_marker" not in said["f"]
    assert "no_value_marker" not in ColumnMeaning.model_json_schema()["properties"]
    # Source codes must not be sent to the model as an already established absence.
    table.columns[0].description = "Normal: _; No log: NO_LOG"
    checked = evidence(table, profile, [], {})["columns"][0]["profile"]
    assert "no_value_marker" not in checked
    assert "_" in checked["frequent_values"]


def test_source_defined_and_declined_codes_are_not_used_for_row_identity_measurement():
    from core.knowledge.row_identity import marked

    snapshot = assembled({"_": 25, "A1": 75})
    column = column_of(snapshot)
    assert marked(snapshot.tables[0]) == {}
    column.no_value_marker = "_"
    assert marked(snapshot.tables[0]) == {"c": "_"}
    column.source_description = "Normal: _"
    assert marked(snapshot.tables[0]) == {}
    column.source_description = ""
    column.declined_no_value_markers = ["_"]
    assert marked(snapshot.tables[0]) == {}


def test_a_word_among_numbers_is_out_of_the_column_s_shape_and_proposed():
    from core.analysis.profile import dominant_shape, out_of_shape

    numbers = {str(n): 9 for n in range(1, 12)}
    column = sampled({**numbers, "N/A": 4})
    assert dominant_shape(column).kinds == frozenset({"9"})
    assert [v.value for v in out_of_shape(column)] == ["N/A"]
    found = no_value_marker(column)
    assert found is not None and found.value == "N/A"
    # Seen once: out of shape, but no convention of the column to propose.
    assert no_value_marker(sampled({**numbers, "none": 1})) is None
    # Two words alike: which one stands for none is not measured.
    assert no_value_marker(sampled({**numbers, "none": 3, "null": 3})) is None


@pytest.mark.parametrize(
    "counts",
    [
        # Codes of one list written with and without a separator or a digit.
        {"AB_CD": 40, "EF_GH": 40, "IJKL": 10, "MN_O7": 10},
        # Ids of one kind written with and without dashes.
        {"a1b2c3d4": 50, "e5f6-a7b8": 45, "9c8d7e6f": 5},
        # A word in a column of words: its counts cannot tell a code from a placeholder.
        {"KR": 50, "JP": 45, "none": 5},
        # No dominant kind: free text mixing words and numbers.
        {"12 units": 30, "box": 30, "7": 40},
    ],
)
def test_values_of_one_list_written_differently_are_not_out_of_shape(counts):
    from core.analysis.profile import out_of_shape

    assert out_of_shape(sampled(counts)) == []
    assert no_value_marker(sampled(counts)) is None


def test_a_column_s_shape_is_what_both_its_values_and_its_rows_hold():
    from core.analysis.profile import dominant_shape, out_of_shape

    # One frequent word among 30 listed numbers of thousands: a number column still.
    listed = {str(1000 + n): 2 for n in range(30)} | {"null": 400}
    column = sampled(listed, complete=False)
    assert dominant_shape(column).kinds == frozenset({"9"})
    assert [v.value for v in out_of_shape(column)] == ["null"]
    # Every value listed and the word on most rows: rare by value, common by row, so
    # no shape is measured (nor for many codes of letters and one number on most rows).
    assert dominant_shape(sampled(listed)) is None
    codes = {f"C{chr(65 + n)}": 1 for n in range(20)} | {"0": 400}
    assert dominant_shape(sampled(codes)) is None
    # A few codes and one word on a few rows: out of shape by both.
    few = sampled({str(n): 10 for n in range(1, 9)} | {"N/A": 6})
    assert [v.value for v in out_of_shape(few)] == ["N/A"]


@pytest.mark.parametrize(
    "ids",
    [[f"U{n:05d}" for n in range(1, 30)], [f"A-{n:04d}" for n in range(1, 30)]],
    ids=["U12345", "A-0012"],
)
def test_a_word_among_ids_of_letters_and_digits_is_out_of_shape(ids):
    from core.analysis.profile import dominant_shape, out_of_shape

    column = sampled({**dict.fromkeys(ids, 3), "none": 5, "N/A": 2})
    assert dominant_shape(column).kinds == frozenset({"9"})
    assert sorted(v.value for v in out_of_shape(column)) == ["N/A", "none"]
    assert no_value_marker(column).value == "none"
    # A number among codes of letters is a code too (a numbered category): letters are
    # no shape.
    codes = sampled(
        {**{c: 4 for c in ["AB", "CD", "EF", "GH", "IJ", "KL", "MN", "OP", "QR", "ST"]}, "0": 3}
    )
    assert dominant_shape(codes) is None
    assert no_value_marker(codes) is None
