from datetime import UTC, datetime

import pytest

from core.knowledge.edit import (
    ColumnUpdate,
    EditError,
    ExclusionSet,
    RowIdentityAdd,
    recorded,
    replay,
)
from core.knowledge.merge import replace_source
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, RowIdentity, TableKnowledge
from core.knowledge.value_semantics import annotated, column_basis
from core.query.firewall import DataScope, visible
from core.query.plan import compile_plan
from core.query.spec import Measure, QuerySpec
from core.sources.value_semantics import ValueDecision, ValueObservation, resolve_value


def snapshot():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=f"d.{name}",
                source_id=source,
                database="d",
                name=name,
                columns=[
                    ColumnKnowledge(
                        name="code",
                        type="string",
                        values=["_", "NA", " A "],
                        proposed_no_value_marker="_",
                        proposed_no_value_share=0.25,
                        value_observations=[ValueObservation(value="_", count=25, share=0.25)],
                    )
                ],
            )
            for name, source in [("a", "s"), ("b", "s"), ("other", "other")]
        ],
        joins=[],
        metrics=[],
        concepts=[],
        code_domains=[],
    )


def decision(known, table="d.a", value="_", meaning="valid_code", members=None, rule="r"):
    target = known.table(table)
    return ColumnUpdate(
        table=table,
        column="code",
        value_decision=ValueDecision(
            project_id=known.project_id,
            value=value,
            meaning=meaning,
            basis=column_basis(target, target.columns[0]),
            rule_id=rule,
            members=members or [f"{table}.code"],
            evidence="Reviewed convention",
        ),
    )


def test_unknown_claims_are_not_missing_or_confirmed_normal_codes():
    for description in ["", "some strange description", "_ = unfamiliar business state"]:
        result = resolve_value("_", description)
        assert result.state == "unresolved" and result.meaning == "unknown"
        assert result.join_policy == "raw_equality" and result.row_policy == "preserve"
    # The entry's meaning is the analysis's reading of it, a claim only.
    result = resolve_value("_", "_ = Normal", meanings={"_": "valid_code"})
    assert result.meaning == "unknown" and result.claims[0].meaning == "valid_code"
    assert result.source_conflict
    # Not read: a claim of no known meaning, a conflict with any decision all the same.
    assert resolve_value("_", "_ = Normal").claims[0].meaning == "unknown"


def test_observations_survive_and_do_not_all_become_review_tasks():
    known = annotated(snapshot())
    for table in known.tables:
        column = table.columns[0]
        assert column.value_observations[0].count == 25 and "_" in column.values
        assert column.value_resolutions[0].state == "unresolved"
        assert not column.value_review_required


def test_explicit_rules_bind_exact_members_and_do_not_spread_to_other_sources():
    known = snapshot()
    members = ["d.a.code", "d.b.code"]
    saved = recorded(
        known, [decision(known, members=members), decision(known, "d.b", members=members)]
    )
    assert len(saved.edits) == 2
    assert annotated(saved).table("d.a").columns[0].value_resolutions[0].state == "confirmed"
    assert annotated(saved).table("d.other").columns[0].value_resolutions[0].state == "unresolved"
    with pytest.raises(EditError, match=r"value\.scope"):
        recorded(saved, [decision(saved, "d.other", members=[*members, "d.other.code"])])
    changed = saved.model_copy(deep=True)
    changed.table("d.a").columns[0].source_description = "Different source contract"
    with pytest.raises(EditError, match=r"value\.basis_changed"):
        recorded(changed, [decision(known, members=members)])
    another_customer = known.model_copy(update={"project_id": "another-customer"})
    with pytest.raises(EditError, match=r"value\.scope"):
        recorded(another_customer, [decision(known, members=members)])


def test_multiple_raw_values_and_rejection_have_distinct_meanings():
    known = snapshot()
    saved = recorded(
        known,
        [
            decision(known, value="_", rule="r1"),
            decision(known, value=" A ", meaning="not_collected", rule="r2"),
            ColumnUpdate(table="d.b", column="code", declined_no_value_marker="_"),
        ],
    )
    values = {r.value: r for r in annotated(saved).table("d.a").columns[0].value_resolutions}
    assert values["_"].meaning == "valid_code"
    assert values[" A "].meaning == "not_collected"
    assert all(v.row_policy == "preserve" for v in values.values())
    assert annotated(saved).table("d.b").columns[0].value_resolutions[0].state == "unresolved"


def test_one_explicit_missing_convention_reuses_only_its_members_without_changing_sql():
    known = snapshot()
    members = ["d.a.code", "d.b.code"]
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="d.a", aggregation="count_distinct", column="code", label="Codes"),
        ],
    )
    before = compile_plan(known, spec).sql
    saved = recorded(
        known,
        [
            decision(known, "d.a", meaning="missing", members=members),
            decision(known, "d.b", meaning="missing", members=members),
        ],
    )
    assert compile_plan(saved, spec).sql == before
    assert saved.table("d.a").columns[0].no_value_marker == "_"
    assert saved.table("d.b").columns[0].value_decisions[0].rule_id == "r"
    assert saved.table("d.other").columns[0].no_value_marker is None
    from core.knowledge.registration import snapshot_decisions

    assert snapshot_decisions(saved) == []
    hidden = visible(saved, DataScope(tables=["d.a"]))
    assert hidden.table("d.a").columns[0].value_decisions[0].members == ["d.a.code"]


def test_proposals_and_meaning_decisions_do_not_change_execution_policy():
    known = snapshot()
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="d.a", aggregation="count_distinct", column="code", label="Codes"),
        ],
    )
    before = compile_plan(known, spec).sql
    proposed = known.model_copy(deep=True)
    proposed.table("d.a").columns[0].proposed_no_value_marker = "NA"
    proposed.table("d.a").columns[0].proposed_no_value_share = 0.99
    assert compile_plan(proposed, spec).sql == before
    decided = recorded(proposed, [decision(proposed, value="NA", meaning="not_collected")])
    assert compile_plan(decided, spec).sql == before


def test_extraction_failure_keeps_observations_and_existing_approval(monkeypatch):
    import core.sources.value_semantics as semantics

    def fail(*_):
        raise ValueError("Cannot interpret source prose")

    monkeypatch.setattr(semantics, "definitions", fail)
    known = snapshot()
    known = recorded(known, [decision(known)])
    column = annotated(known).table("d.a").columns[0]
    assert column.value_observations[0].value == "_"
    assert column.value_resolutions[0].state == "confirmed"
    assert column.value_resolutions[0].extraction_failed


def test_rule_members_follow_registered_aliases_without_changing_source_evidence():
    from core.knowledge.identifier_references import remap_references

    known = snapshot()
    change = decision(known)
    moved = remap_references(known, {"d.a": "table-current"})
    moved.table_aliases = {"d.a": "table-current"}
    saved = recorded(moved, [change])
    resolved = saved.table("table-current").columns[0].value_decisions[0]
    assert resolved.members == ["table-current.code"]
    assert resolved.evidence == "Reviewed convention"


def test_rejecting_a_meaning_does_not_revoke_an_explicit_identifier_policy():
    known = snapshot()
    known.table("d.a").columns.append(ColumnKnowledge(name="other", type="string"))
    saved = recorded(
        known,
        [
            RowIdentityAdd(table="d.a", column="code", marker="_", instead="other"),
        ],
    )
    changed = recorded(
        saved,
        [
            ColumnUpdate(table="d.a", column="code", declined_no_value_marker="_"),
        ],
    )
    assert changed.table("d.a").row_identities == saved.table("d.a").row_identities


def test_different_values_can_be_reviewed_together_without_masking_real_conflicts():
    from application.knowledge.change_review import conflicting_writes

    known = snapshot()
    first = decision(known, value="_", rule="first")
    second = decision(known, value="NA", rule="second")
    assert conflicting_writes(known, [first, second]) == []
    opposite = decision(known, value="_", meaning="missing", rule="opposite")
    assert conflicting_writes(known, [first, opposite])


@pytest.mark.parametrize("policy", ["identifier", "none"])
def test_changed_source_requires_review_when_a_conflicting_execution_policy_survives(policy):
    old = snapshot()
    old.table("d.a").columns.append(ColumnKnowledge(name="backup", type="string"))
    changes = [ColumnUpdate(table="d.a", column="code", no_value_marker="_")]
    if policy == "identifier":
        changes.append(RowIdentityAdd(table="d.a", column="code", marker="_", instead="backup"))
    saved = recorded(old, changes)
    fresh = snapshot()
    fresh.tables = [t for t in fresh.tables if t.source_id == "s"]
    fresh.table("d.a").columns.append(ColumnKnowledge(name="backup", type="string"))
    fresh.table("d.a").columns[0].source_description = "Normal: _"
    fresh.table("d.a").columns[0].proposed_no_value_marker = None
    changed, skipped = replay(replace_source(saved, fresh, "s"))
    column = annotated(changed).table("d.a").columns[0]
    assert skipped
    resolution = next(r for r in column.value_resolutions if r.value == "_")
    assert resolution.state == "conflict"
    assert column.value_review_required is (policy != "none")
    if policy == "identifier":
        assert resolution.substitute_identifier == "backup"


def test_an_existing_row_exclusion_with_stale_meaning_evidence_still_requires_review():
    known = snapshot()
    saved = recorded(
        known,
        [
            ColumnUpdate(table="d.a", column="code", no_value_marker="_"),
            ExclusionSet(table="d.a", column="code", value="_", scope="row"),
        ],
    )
    saved.table("d.a").columns[0].source_description = "Normal: _"
    column = annotated(saved).table("d.a").columns[0]
    assert column.value_resolutions[0].row_policy != "preserve"
    assert column.value_review_required


def test_approving_an_identity_removes_only_the_accepted_proposal():
    known = snapshot()
    target = known.table("d.a")
    target.columns.append(ColumnKnowledge(name="backup", type="string"))
    accepted = RowIdentity(column="code", marker="_", instead="backup", groups={"segment": ["B"]})
    other = RowIdentity(column="code", marker="NA", instead="backup")
    target.proposed_row_identities = [accepted]
    change = RowIdentityAdd(table=target.id, column="code", marker="_", instead="backup")
    saved = recorded(known, [change])
    assert not saved.table(target.id).proposed_row_identities
    assert not annotated(saved).table(target.id).columns[0].value_review_required
    target.proposed_row_identities.append(other)
    assert recorded(known, [change]).table(target.id).proposed_row_identities == [other]
