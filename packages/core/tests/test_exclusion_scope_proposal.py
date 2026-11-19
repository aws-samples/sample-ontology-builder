"""Whom an exclusion is about, as the interpreting model proposes it: stored with its
reason, shown for a person to confirm, never applied by itself. Everything here is
synthetic."""

from datetime import UTC, datetime

from core.analysis.interpret import (
    ColumnMeaning,
    InterpretationResult,
    TableInterpretation,
    check,
    system,
    tool_spec,
)
from core.analysis.profile import TableProfile
from core.knowledge.edit import ExclusionReject, ExclusionSet, apply_changes
from core.knowledge.merge import replace_source
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.sql import rule_scope
from core.sources.catalog import Catalog, Column, Table

TABLE = Table(
    database="d",
    name="t",
    columns=[Column(name="k", type="string"), Column(name="mark", type="string")],
)


def meaning(**mark) -> TableInterpretation:
    return TableInterpretation(
        description="synthetic",
        role="dimension",
        grain="one row per k",
        grain_columns=["k"],
        concepts=[],
        columns=[
            ColumnMeaning(column="k", label="k", description="", role="identifier"),
            ColumnMeaning(column="mark", label="mark", description="", role="code", **mark),
        ],
    )


def assembled(**mark) -> KnowledgeSnapshot:
    from core.knowledge.assemble import assemble

    result = InterpretationResult(
        database="d", table="t", status="interpreted", interpretation=meaning(**mark)
    )
    return assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="run1",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[TABLE]),
        profiles={"d.t": TableProfile(database="d", table="t", status="profiled")},
        relationships=[],
        interpretations={"d.t": result},
    )


def mark_of(snapshot: KnowledgeSnapshot) -> ColumnKnowledge:
    return next(c for c in snapshot.tables[0].columns if c.name == "mark")


FLAGGED = {
    "excludes_rows_when": "X",
    "exclusion_scope": "row",
    "exclusion_scope_reason": "the mark is a state of each row",
}


def test_the_model_is_asked_whom_an_exclusion_is_about_with_a_reason():
    column = tool_spec()["toolSpec"]["inputSchema"]["json"]["$defs"]["ColumnMeaning"]
    scope = column["properties"]["exclusion_scope"]
    assert {"entity", "row"} <= {v for o in scope["anyOf"] for v in o.get("enum", [])}
    assert "exclusion_scope_reason" in column["properties"]
    # The distinction is said generically: a flag on what rows refer to, a state of a row.
    assert '"entity" when' in system() and '"row" when' in system()
    # A scope with no exclusion is reported, not kept.
    stray = meaning(exclusion_scope="entity")
    [issue] = check(stray, TABLE, TableProfile(database="d", table="t", status="profiled"))
    assert issue.where == "column mark"


def test_whom_the_model_says_an_exclusion_is_about_is_a_proposal_not_the_rule():
    column = mark_of(assembled(**FLAGGED))
    assert (column.proposed_exclusion_scope, column.proposed_exclusion_scope_reason) == (
        "row",
        "the mark is a state of each row",
    )
    # Unconfirmed: the rule is scoped as before, not as the model said.
    assert column.exclusion_scope is None
    assert column.excludes_rows_when is None and column.proposed_exclusion == "X"
    table = assembled(**FLAGGED).tables[0]
    assert rule_scope(table, column) == "entity"
    # Named after the analysis that proposed it.
    assert mark_of(replace_source(None, assembled(**FLAGGED), "s")).proposed_exclusion_scope_by == (
        "run1"
    )
    # Without an exclusion there is nothing to be about.
    assert mark_of(assembled(exclusion_scope="entity")).proposed_exclusion_scope is None


def test_a_person_confirms_whom_the_rule_is_about_and_the_proposal_is_settled():
    proposed = replace_source(None, assembled(**FLAGGED), "s")
    for scope in ("row", "entity"):
        change = ExclusionSet(table="d.t", column="mark", value="X", scope=scope)
        column = mark_of(apply_changes(proposed, [change]))
        assert column.exclusion_scope == scope
        assert (column.proposed_exclusion_scope, column.proposed_exclusion_scope_by) == (
            None,
            None,
        )
    # Applied without saying whom: still waiting to be confirmed.
    kept = mark_of(apply_changes(proposed, [ExclusionSet(table="d.t", column="mark", value="X")]))
    assert (kept.exclusion_scope, kept.proposed_exclusion_scope) == (None, "row")


def test_a_held_back_or_declined_exclusion_carries_its_scope_proposal_only_while_it_waits():
    from core.analysis.athena import QueryResult
    from core.knowledge.verify import verify_exclusions

    fresh = assembled(**FLAGGED)
    # A reference table's rows are not left out: the exclusion waits, with whom it is about.
    held = mark_of(verify_exclusions(fresh, lambda sql: QueryResult(["n"], [["1"]], 0)))
    assert (held.proposed_exclusion, held.proposed_exclusion_scope) == ("X", "row")
    waiting = replace_source(None, fresh.model_copy(update={"tables": [_with(fresh, held)]}), "s")
    declined = mark_of(apply_changes(waiting, [ExclusionReject(table="d.t", column="mark")]))
    assert (declined.proposed_exclusion, declined.proposed_exclusion_scope) == (None, None)
    # A later analysis proposing it again, after the decline: neither comes back.
    again = replace_source(
        apply_changes(waiting, [ExclusionReject(table="d.t", column="mark")]), fresh, "s"
    )
    assert (mark_of(again).excludes_rows_when, mark_of(again).proposed_exclusion_scope) == (
        None,
        None,
    )


def test_a_confirmed_scope_outlives_a_reanalysis_that_proposes_another():
    confirmed = apply_changes(
        replace_source(None, assembled(**FLAGGED), "s"),
        [ExclusionSet(table="d.t", column="mark", value="X", scope="entity")],
    )
    again = mark_of(replace_source(confirmed, assembled(**FLAGGED), "s"))
    assert (again.exclusion_scope, again.proposed_exclusion_scope) == ("entity", None)


def _with(snapshot: KnowledgeSnapshot, column: ColumnKnowledge):
    table = snapshot.tables[0]
    return table.model_copy(
        update={"columns": [column if c.name == column.name else c for c in table.columns]}
    )
