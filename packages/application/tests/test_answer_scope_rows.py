"""An answer made over some rows is shown to a reader whose rows those cover: one made
over store 3's to a reader of store 3's, not to one of store 4's, nor one made over
every row to a reader kept to store 3's (answer_scope._covers, B2)."""

import pytest

from application.artifacts import InMemoryArtifactStore
from application.questions.answer_scope import _covers
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import RowScope


def _of(*values, concept="store"):
    return DataScope(rows=(RowScope(values=frozenset(values), concept=concept),))


@pytest.mark.parametrize(
    "now, then, shown",
    [
        (_of("3"), _of("3"), True),
        (_of("3", "4"), _of("3"), True),
        (_of("3"), _of("3", "4"), False),
        (_of("4"), _of("3"), False),
        (_of("3"), EVERYTHING, False),
        (EVERYTHING, _of("3"), True),
        (_of("3"), _of("3", concept="region"), False),
        (
            DataScope(rows=(RowScope(values=frozenset({"1"}), table="DW.Sales", column="Staff"),)),
            DataScope(rows=(RowScope(values=frozenset({"1"}), table="dw.sales", column="staff"),)),
            True,
        ),
    ],
)
def test_rows_made_within_are_shown_to_a_reader_they_are_within(now, then, shown):
    assert _covers(now, then) is shown


def test_a_pinned_scope_keeps_its_rows():
    scope = DataScope(tables=frozenset({"dw.sales"}), rows=_of("3", "4").rows)
    pinned = AnsweredScope.of(scope)
    assert AnsweredScope.model_validate_json(pinned.model_dump_json()).as_scope() == scope
    assert "rows" not in AnsweredScope.of(EVERYTHING).model_dump()


def _knowledge():
    from datetime import UTC, datetime

    from core.knowledge.model import (
        ColumnKnowledge,
        JoinKnowledge,
        KnowledgeSnapshot,
        TableKnowledge,
    )

    def table(name, *columns):
        return TableKnowledge(
            id="db." + name,
            source_id="s",
            database="db",
            name=name,
            columns=[ColumnKnowledge(name=c, type="string") for c in columns],
        )

    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table("jobs", "id", "kind"), table("notes", "ref", "region")],
        joins=[
            JoinKnowledge(
                id="by_region",
                child_table="db.jobs",
                parent_table="db.notes",
                pairs=[("id", "ref")],
                parent_conditions=[("region", "West")],
                cardinality="1:1",
                inner_safe=False,
            )
        ],
        metrics=[],
        code_domains=[],
        concepts=[],
    )


def _region(*values):
    return DataScope(rows=(RowScope(values=frozenset(values), table="db.notes", column="region"),))


def _sql(on):
    return "SELECT COUNT(*) FROM db.jobs j JOIN db.notes n ON j.id=n.ref AND " + on


def _question(sql, scope):
    from datetime import UTC, datetime

    from application.questions.question_store import Question
    from core.query.answer import Answer

    return Question(
        id="q",
        project_id="p",
        conversation_id="c",
        question="Count",
        asked_by="v",
        asked_at=datetime.now(UTC),
        status="answered",
        answered_within=AnsweredScope.of(scope),
        answer=Answer(
            question="Count",
            status="answered",
            sql=sql,
            columns=["n"],
            rows=[["0"]],
            knowledge_version=1,
            document_definitions={},
        ),
    )


@pytest.mark.parametrize(
    "on,readable",
    [
        ("n.region = 'West'", False),
        ("'West' = n.region", False),
        ("n.region = CAST('West' AS VARCHAR)", False),
        ("n.region IN ('East', 'West')", False),
        ("n.region = 'East'", True),
        ("j.kind = 'West'", True),
        ("j.id='42'", True),
        ("n.region IS NOT NULL", True),
    ],
)
def test_sql_evidence_obeys_the_readers_row_values_on_reuse(on, readable):
    from application.questions.answer_scope import (
        QuestionReads,
        batch_reads,
        case_readable,
        lazily,
        within_scope,
    )

    knowledge = _knowledge()
    east = _region("East")
    names = batch_reads(QuestionReads(QuestionReads(lazily(lambda: knowledge), dict), dict))
    query = _question(_sql(on), east)
    shown = within_scope(query, east, names)
    assert (shown.answer is not None) is readable
    assert case_readable(query.answer.sql, query.answered_within, east, names) is readable
    assert within_scope(query, _region("East", "West"), names).answer == query.answer
    assert within_scope(query, EVERYTHING, names) is query


def test_a_join_condition_in_saved_sql_remains_private_after_the_join_is_removed():
    from datetime import timedelta

    from application.questions.answer_scope import CONDITION, relations, within_scope
    from application.questions.conversation_state import history_of, previous_of
    from application.questions.question_store import Question, stored_json

    scope = _region("East")
    names = relations(_knowledge().model_copy(update={"joins": []}))
    sql = _sql("n.region='West'")
    saved = stored_json(_question(sql, scope))
    query = Question.model_validate_json(saved)
    shown = within_scope(query, scope, names)
    assert shown.withheld == CONDITION and shown.answer is None
    assert "West" not in shown.model_dump_json()
    following = query.model_copy(
        update={"id": "next", "asked_at": query.asked_at + timedelta(seconds=1)}
    )
    assert history_of([shown], following) == []
    assert previous_of([shown], following) is None
    with pytest.raises(ValueError):
        stored_json(shown)
    assert query.answer.sql == sql
    assert within_scope(query, _region("East", "West"), names).answer.sql == sql


def test_private_conditions_are_not_shown_in_a_comparison_preview_or_earlier_path():
    from datetime import timedelta

    from application.questions.answer_scope import relations, within_scope
    from application.questions.question_store import OntopRun, PendingCalculation, RunLease
    from core.query.path import Fallthrough

    scope = _region("East")
    names = relations(_knowledge())
    public = _question(_sql("n.region='East'"), scope)
    private = _question(_sql("n.region='West'"), scope).answer
    comparison = OntopRun(
        status="answered", sql=private.sql, compared_within=public.answered_within
    )
    shown = within_scope(public.model_copy(update={"ontop": comparison}), scope, names)
    assert shown.withheld and "West" not in shown.model_dump_json()
    path = Fallthrough(engine="queryspec", kind="refused", reason="West", sql=private.sql)
    prior = public.answer.model_copy(update={"fallthrough": [path]})
    settled = within_scope(public.model_copy(update={"answer": prior}), scope, names)
    assert settled.answer.sql == public.answer.sql
    assert not settled.answer.fallthrough[0].sql
    assert "West" not in settled.model_dump_json()
    pretty = public.answer.model_copy(update={"sql_pretty": private.sql})
    assert within_scope(public.model_copy(update={"answer": pretty}), scope, names).withheld
    lease = RunLease(token="worker", until=public.asked_at + timedelta(minutes=5))
    pending = PendingCalculation(
        id="preview",
        revision=1,
        created_at=public.asked_at,
        expires_at=lease.until,
        run_token=lease.token,
        answer=private,
    )
    running = public.model_copy(
        update={"answer": None, "lease": lease, "status": "running", "pending_calculation": pending}
    )
    assert within_scope(running, scope, names).calculation_preview is None
    again = within_scope(running, _region("East", "West"), names)
    assert again.calculation_preview.answer.sql == private.sql


@pytest.mark.parametrize(
    "sql, readable",
    [
        (
            "WITH d AS (SELECT region AS label FROM db.notes) SELECT * FROM d WHERE label='West'",
            False,
        ),
        ("SELECT * FROM (SELECT region AS label FROM db.notes) d WHERE d.label='West'", False),
        (
            "SELECT * FROM db.notes n WHERE n.region='West' AND EXISTS (SELECT 1 FROM db.jobs n)",
            False,
        ),
        (
            "WITH d AS (SELECT ref AS region FROM db.notes) SELECT * FROM d WHERE region='West'",
            True,
        ),
        ("SELECT COUNT(CASE WHEN n.region='West' THEN 1 END) FROM db.notes n", False),
        ("SELECT COUNT(*) FROM db.notes n WHERE CAST(n.region AS VARCHAR)='West'", False),
    ],
)
def test_sql_evidence_follows_the_column_through_aliases(sql, readable):
    from application.questions.answer_scope import relations, within_scope

    scope = _region("East")
    item = _question(sql, scope)
    shown = within_scope(item, scope, relations(_knowledge()))
    assert (shown.answer is not None) is readable


def test_a_value_in_the_request_does_not_grant_access_to_a_private_relationship():
    from application.questions.answer_scope import relations, within_scope

    scope = _region("East")
    item = _question(_sql("n.region='West'"), scope)
    item.question = "Count records excluding West"
    shown = within_scope(item, scope, relations(_knowledge()))
    assert shown.question == item.question
    assert shown.withheld and shown.answer is None


def _requested(sql, words, *, field="region", agent=False):
    from core.query.spec import Condition, QuerySpec

    item = _question(sql, _region("East"))
    item.answer.spec = QuerySpec.model_construct(
        filters=[Condition(table="db.notes", column=field, op="in", value=["West", "East"])]
    )
    item.question = "West" if agent else words
    if agent:
        item.agent_turn_id = "turn"
        item.person_words = words
    return item


@pytest.mark.parametrize("agent", [False, True])
def test_only_the_persons_explicit_filter_can_name_the_other_value(agent):
    from application.questions.answer_scope import (
        CONDITION,
        NARROWED,
        case_readable,
        relations,
        within_scope,
    )

    scope = _region("East")
    names = relations(_knowledge())
    sql = "SELECT count(*) FROM db.notes WHERE region IN ('East', 'West')"
    item = _requested(sql, "East and West", agent=agent)
    assert within_scope(item, scope, names).answer == item.answer
    assert not case_readable(sql, item.answered_within, scope, names)
    assert within_scope(item, _region("North"), names).withheld == NARROWED
    for hidden in [
        _requested(sql, "East and Western", agent=agent),
        _requested(sql, "East and West", field="ref", agent=agent),
        _requested(sql, "Compare regions", agent=agent),
        _requested(sql.replace("East", "North"), "East and West", agent=agent),
        _requested(_sql("n.region = 'West'"), "East and West", agent=agent),
    ]:
        assert within_scope(hidden, scope, names).withheld == CONDITION
    if not agent:
        item.parent_id = "original"
        assert within_scope(item, scope, names).withheld == CONDITION


@pytest.mark.parametrize(
    "value,words",
    [
        ("남부", "남부의 건수"),
        ("남부", "남부와 북부를 비교해 줘"),
        ("南区", "北区と南区の件数"),
        ("Harbour", "harbour의 건수"),
        ("Harbour", "How many at HARBOUR?"),
    ],
)
@pytest.mark.parametrize("agent", [False, True])
def test_the_persons_own_filter_survives_particles_and_letter_case(value, words, agent):
    from application.questions.answer_scope import CONDITION, relations, within_scope
    from core.query.spec import Condition

    scope, names = _region("East"), relations(_knowledge())
    sql = f"SELECT count(*) FROM db.notes WHERE region = '{value}'"
    item = _requested(sql, words, agent=agent)
    item.answer.spec.filters = [Condition(table="db.notes", column="region", op="=", value=value)]
    assert within_scope(item, scope, names).answer == item.answer
    # The same value on a private relationship is still not the person's filter.
    item.answer.sql = _sql(f"n.region = '{value}'")
    assert within_scope(item, scope, names).withheld == CONDITION


@pytest.mark.parametrize(
    "value,words",
    [
        ("남부", "동남부의 건수"),
        ("남부", "남부지점의 건수"),
        ("남부", "남부의료원 건수"),
        ("南区", "北区と南区役所の件数"),
        ("南区", "東南区の件数"),
        ("북부지점", "북부 지점의 건수"),
        ("Harbour", "Outer-Harbour"),
        ("Harbour", "Harbour.Group"),
        ("Harbour", "HARBOUR_2"),
        ("Harbour", "at Harbours"),
        ("Harbour", "myHarbour의 건수"),
        ("IN", "How many in total?"),
        ("ABC", "abc의 건수"),
        ("AB11", "ab11의 건수"),
        ("South", "\N{LATIN SMALL LETTER LONG S}outh"),
        ("H", "Harbour의 건수"),
        ("61", "61.5"),
    ],
)
def test_a_code_or_a_part_of_a_longer_name_does_not_reveal_the_stored_value(value, words):
    from application.questions.answer_scope import CONDITION, relations, within_scope
    from core.query.spec import Condition

    sql = f"SELECT count(*) FROM db.notes WHERE region = '{value}'"
    item = _requested(sql, words)
    item.answer.spec.filters = [Condition(table="db.notes", column="region", op="=", value=value)]
    shown = within_scope(item, _region("East"), relations(_knowledge()))
    assert shown.withheld == CONDITION and shown.answer is None


def test_a_missing_row_rule_column_withholds_evidence_even_on_a_surviving_column():
    from application.questions.answer_scope import CONDITION, case_readable, relations, within_scope

    scope = _region("East")
    item = _question("SELECT count(*) FROM db.notes WHERE ref = '42'", scope)
    knowledge = _knowledge()
    knowledge.joins = []
    assert within_scope(item, scope, relations(knowledge)).answer == item.answer

    # The query still names a real column, but the row rule no longer does.
    notes = knowledge.tables[1]
    notes.columns = [c for c in notes.columns if c.name != "region"]
    names = relations(knowledge)
    shown = within_scope(item, scope, names)
    assert shown.withheld == CONDITION and shown.answer is None
    assert not case_readable(item.answer.sql, item.answered_within, scope, names)


def test_a_private_relationship_guards_its_row_key_but_not_an_ordinary_detail_lookup():
    from application.questions.answer_scope import CONDITION, case_readable, relations, within_scope
    from core.knowledge.model import ColumnKnowledge

    scope = _region("East")
    knowledge = _knowledge()
    notes = knowledge.tables[1]
    notes.columns.append(ColumnKnowledge(name="note_id", type="string"))
    notes.key_columns = ["note_id"]
    knowledge.joins[0].parent_conditions = [("note_id", "note-17")]
    names = relations(knowledge)
    item = _question(_sql("n.note_id = 'note-17'"), scope)
    shown = within_scope(item, scope, names)
    assert shown.withheld == CONDITION and shown.answer is None
    assert "note-17" not in shown.model_dump_json()
    assert not case_readable(item.answer.sql, item.answered_within, scope, names)

    other = _question("SELECT count(*) FROM db.notes WHERE note_id = 'note-42'", scope)
    assert within_scope(other, scope, names).answer == other.answer


@pytest.mark.parametrize(
    "op,value,predicate",
    [
        ("!=", "West", "NOT (region = 'West')"),
        ("not in", ["West"], "region NOT IN ('West')"),
    ],
)
def test_an_exclusion_is_not_a_request_to_show_the_excluded_filter(op, value, predicate):
    from application.questions.answer_scope import CONDITION, relations, within_scope
    from core.query.spec import Condition

    item = _requested("SELECT count(*) FROM db.notes WHERE " + predicate, "Count except West")
    item.answer.spec.filters = [Condition(table="db.notes", column="region", op=op, value=value)]
    shown = within_scope(item, _region("East"), relations(_knowledge()))
    assert shown.withheld == CONDITION and shown.answer is None


def test_only_a_visible_project_default_for_the_same_column_keeps_an_implicit_filter():
    from application.questions.answer_scope import CONDITION, relations, within_scope
    from core.knowledge.model import TermKnowledge, TermRef

    east = _region("East")
    query = _question("SELECT COUNT(*) FROM db.notes WHERE region IN ('East', 'West')", east)
    for source, column, default, shown in [
        ("conversation:x", "region", True, True),
        ("document:private", "region", True, False),
        ("conversation:x", "region", False, False),
        ("conversation:x", "ref", True, False),
    ]:
        term = TermKnowledge(
            term="Service area",
            meaning="Covered areas",
            default_filter=default,
            refers=[TermRef(table="db.notes", column=column, values=["East", "West"])],
            added_at=query.asked_at,
            added_by="owner",
            source=source,
        )
        whole = _knowledge().model_copy(update={"terms": [term]})
        assert within_scope(query, east, relations(whole)).withheld == CONDITION
        names = relations(whole, artifacts=InMemoryArtifactStore())
        served = within_scope(query, east, names)
        assert (served.answer is not None) == shown
        assert served.withheld == ("" if shown else CONDITION)
        assert (
            within_scope(_question(_sql("n.region='West'"), east), east, names).withheld
            == CONDITION
        )


def test_a_saved_relationship_choice_is_checked_even_without_sql():
    from application.questions.answer_scope import CONDITION, relations, within_scope
    from core.query.spec import Clarification, JoinPathChoice, Option

    region = _region("East")
    ask = _question("", region)
    option = Option(
        label="Source",
        join_path=JoinPathChoice(
            start="db.jobs",
            table="db.notes",
            field="region",
            via=["by_region"],
            signature="signature",
        ),
    )
    ask.answer.clarification = Clarification(
        kind="choice", term="Path", question="Which?", options=[option]
    )
    names = relations(_knowledge(), artifacts=InMemoryArtifactStore())
    assert within_scope(ask, region, names).withheld == CONDITION
    both = _region("East", "West")
    assert within_scope(ask, both, names).answer is not None
    assert within_scope(ask, region, names).withheld == CONDITION
    removed = relations(
        _knowledge().model_copy(update={"joins": []}), artifacts=InMemoryArtifactStore()
    )
    assert within_scope(ask, both, removed).withheld == CONDITION


def test_words_from_a_withdrawn_document_cannot_authorize_a_default_from_a_conversation():
    from dataclasses import replace

    from application.knowledge import evidence
    from application.questions.answer_scope import CONDITION, relations, within_scope
    from core.knowledge.model import TermKnowledge, TermRef
    from core.knowledge.wording import mark, target_of

    east = _region("East")
    query = _question("SELECT COUNT(*) FROM db.notes WHERE region IN ('East', 'West')", east)
    term = TermKnowledge(
        term="Service area",
        meaning="Covered areas",
        default_filter=True,
        refers=[TermRef(table="db.notes", column="region", values=["East", "West"])],
        added_at=query.asked_at,
        added_by="owner",
        source="conversation:x",
    )
    whole = _knowledge().model_copy(update={"terms": [term]})
    artifacts = InMemoryArtifactStore()
    doc = "document:scope"
    ledger = evidence.EvidenceLedger(
        project_id=whole.project_id,
        version=whole.version,
        words={target_of("term", term.term): {mark(term.meaning): [[doc]]}},
    )
    artifacts.put_json(evidence.key(whole.project_id, whole.version), ledger.model_dump_json())
    names = relations(whole, artifacts=artifacts)
    granted = replace(east, documents=frozenset({doc}))
    assert within_scope(query, east, names).withheld == CONDITION
    assert within_scope(query, granted, names).answer is not None
    assert within_scope(query, east, names).withheld == CONDITION

    # An unreadable receipt cannot grant access, even with permission on the document.
    artifacts.put_json(evidence.key(whole.project_id, whole.version), "{")
    unread = relations(whole, artifacts=artifacts)
    assert within_scope(query, granted, unread).withheld == CONDITION
