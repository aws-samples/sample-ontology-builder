"""A saved membership answer keeps meaning and privacy when its reader's scope shrinks."""

import json

import pytest

from application.questions.membership_scope import projected
from application.questions.question_store import AnsweredScope, Question, stored_json
from core.knowledge.model import STORED
from core.query.firewall import EVERYTHING
from core.query.notes import Note
from core.query.read import (
    Read,
    ReadMembership,
    ReadMembershipColumn,
    ReadMembershipJoin,
    ReadTable,
)
from core.query.scan_estimate import ReadEstimate
from core.query.spec import (
    ColumnRef,
    Dimension,
    InnerQuery,
    Measure,
    Membership,
    MembershipBridge,
    QuerySpec,
)
from packages.application.tests.test_answer_scope import answered, kept_to, within_scope

F, ITEMS, E, B, C = ("dw.facts", "dw.items", "dw.entities", "dw.memberships", "dw.categories")
TABLES = (F, ITEMS, E, B, C)
PUBLIC_SQL = f"SELECT count(*) AS n FROM {F}"
FULL_SQL = (
    f"SELECT count(distinct f.id) AS n FROM {F} f "
    f"JOIN {ITEMS} i ON f.item_id = i.id JOIN {E} e ON i.entity_id = e.id "
    f"JOIN {B} b ON b.entity_id = e.id JOIN {C} c ON b.category_id = c.id"
)


def membership_question(sql=PUBLIC_SQL) -> Question:
    tables = {table: ReadTable(id=table, label=table.removeprefix("dw.")) for table in TABLES}

    def join(id, child, parent, left, right):
        return ReadMembershipJoin(
            id=id,
            child=tables[child],
            parent=tables[parent],
            pairs=[(left, right)],
            parent_conditions=[],
        )

    reading = ReadMembership(
        fact=ReadMembershipColumn(table=F, column="id"),
        entity=ReadMembershipColumn(table=E, column="id"),
        category=ReadMembershipColumn(table=C, column="id"),
        category_name=ReadMembershipColumn(table=C, column="name"),
        bridge=tables[B],
        fact_path=[
            join("j_f_i", F, ITEMS, "item_id", "id"),
            join("j_i_e", ITEMS, E, "entity_id", "id"),
        ],
        entity_join=join("j_b_e", B, E, "entity_id", "id"),
        category_join=join("j_b_c", B, C, "category_id", "id"),
        time_basis="current",
        null_policy="keep",
    )
    spec = QuerySpec(
        answerable=True,
        reason="분류별 건수",
        measures=[Measure(table=F, column="id", aggregation="count_distinct", label="건수")],
        dimensions=[
            Dimension(
                table=C,
                column="id",
                label="분류",
                membership=Membership(
                    version=1,
                    entity=ColumnRef(table=E, column="id", via=["j_f_i", "j_i_e"]),
                    bridge=MembershipBridge(table=B, entity_join="j_b_e", category_join="j_b_c"),
                    time_basis="current",
                    null_policy="keep",
                ),
            )
        ],
    )
    question = answered(
        sql,
        engine="queryspec",
        spec=spec,
        read=Read(knowledge_version=1, tables=list(tables.values()), membership=reading),
        estimate=ReadEstimate(sql_digest="synthetic", bytes=1, measured=True, table=B),
        notes=[
            Note(code="membership.current"),
            Note(code="membership.overlap"),
            Note(code="membership.unclassified", params={"count": 2}),
        ],
        message="원래 질문의 해석",
    )
    return question.model_copy(update={"answered_within": AnsweredScope.of(kept_to(*TABLES))})


def test_bound_membership_and_notes_survive_an_unrelated_permission_change():
    question = membership_question(FULL_SQL).model_copy(
        update={"answered_within": AnsweredScope.of(kept_to(*TABLES, "dw.unrelated"))}
    )
    shown = within_scope(question, kept_to(*TABLES))
    assert shown.answer is not None and question.answer is not None
    assert shown.answer.read == question.answer.read
    assert (
        shown.answer.spec.dimensions[0].membership == question.answer.spec.dimensions[0].membership
    )
    assert shown.answer.notes == question.answer.notes
    assert shown.answer.message == ""
    assert shown.answer.spec.reason == ""
    assert question.answer.message == "원래 질문의 해석"


@pytest.mark.parametrize("denied_table", [ITEMS, E, B, C])
def test_revoking_a_table_that_the_sql_reads_withholds_the_entire_result(denied_table):
    shown = within_scope(
        membership_question(FULL_SQL), kept_to(*(t for t in TABLES if t != denied_table))
    )
    assert shown.withheld == "access.narrowed"
    assert shown.answer is None


@pytest.mark.parametrize("denied_table", [ITEMS, E, B, C])
def test_saved_metadata_is_checked_even_if_the_saved_sql_does_not_name_its_tables(denied_table):
    question = membership_question()
    before = stored_json(question)
    shown = within_scope(question, kept_to(*(t for t in TABLES if t != denied_table)))
    assert shown.answer is not None
    assert (shown.answer.read, shown.answer.spec, shown.answer.estimate) == (None, None, None)
    assert shown.answer.sql == PUBLIC_SQL
    assert shown.answer.rows == question.answer.rows
    assert shown.answer.notes == question.answer.notes
    assert denied_table not in shown.model_dump_json()
    assert stored_json(question) == before
    with pytest.raises(ValueError, match="as served"):
        stored_json(shown)


@pytest.mark.parametrize(
    "column",
    [
        f"{F}.id",
        f"{F}.item_id",
        f"{ITEMS}.id",
        f"{ITEMS}.entity_id",
        f"{E}.id",
        f"{B}.entity_id",
        f"{B}.category_id",
        f"{C}.id",
        f"{C}.name",
    ],
)
def test_every_bound_key_pair_and_display_column_is_checked_without_using_sql_as_a_proxy(column):
    question = membership_question()
    shown = within_scope(question, kept_to(*TABLES, denied=(column,)))
    assert shown.answer is not None
    assert (shown.answer.read, shown.answer.spec, shown.answer.estimate) == (None, None, None)
    assert shown.answer.rows == question.answer.rows


def test_parent_conditions_are_checked_and_their_values_do_not_escape():
    question = membership_question()
    member = question.answer.read.membership
    category_join = member.category_join.model_copy(
        update={"parent_conditions": [("kind", "confidential-dictionary")]}
    )
    member = member.model_copy(update={"category_join": category_join})
    answer = question.answer.model_copy(
        update={"read": question.answer.read.model_copy(update={"membership": member})}
    )
    shown = projected(answer, kept_to(*TABLES, denied=(f"{C}.kind",)))
    assert (shown.read, shown.spec, shown.estimate) == (None, None, None)
    assert "confidential-dictionary" not in shown.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [
        {"entity": ColumnRef(table=E, column="id", via=["j_i_e", "j_f_i"])},
        {"entity": ColumnRef(table=ITEMS, column="id", via=["j_f_i"])},
        {"bridge": MembershipBridge(table=B, entity_join="not-bound", category_join="j_b_c")},
        {"bridge": MembershipBridge(table=B, entity_join="j_b_e", category_join="not-bound")},
        {"time_basis": "event_time"},
        {"version": True},
        {"entity": None},
        {"bridge": None},
    ],
)
def test_spec_must_match_its_bound_reading_and_is_never_changed_into_an_ordinary_spec(change):
    question = membership_question()
    answer = question.answer
    dimension = answer.spec.dimensions[0]
    altered = dimension.model_copy(
        update={"membership": dimension.membership.model_copy(update=change)}
    )
    answer = answer.model_copy(
        update={"spec": answer.spec.model_copy(update={"dimensions": [altered]})}
    )
    shown = projected(answer, kept_to(*TABLES))
    assert shown.spec is None and shown.estimate is None
    assert shown.read == answer.read
    assert shown.rows == answer.rows


@pytest.mark.parametrize(
    "change",
    [
        {"fact_path": []},
        {"fact_path": None},
        {"fact": None},
        {"category_name": ReadMembershipColumn(table=E, column="name")},
        {"entity_join": None},
        {"bridge": {}},
        {"version": True},
        {"non_additive": False},
    ],
)
def test_damaged_bound_metadata_is_removed_as_a_whole(change):
    answer = membership_question().answer
    answer = answer.model_copy(
        update={
            "read": answer.read.model_copy(
                update={"membership": answer.read.membership.model_copy(update=change)}
            )
        }
    )
    shown = projected(answer, kept_to(*TABLES))
    assert (shown.read, shown.spec, shown.estimate) == (None, None, None)
    assert shown.rows == answer.rows


def test_nested_membership_cannot_bypass_the_new_reference_check():
    answer = membership_question().answer
    spec = answer.spec.model_copy(
        update={
            "dimensions": [],
            "over": InnerQuery(measures=answer.spec.measures, dimensions=answer.spec.dimensions),
        }
    )
    answer = answer.model_copy(update={"spec": spec})
    shown = projected(answer, kept_to(*TABLES))
    assert shown.spec is None and shown.estimate is None
    assert shown.read == answer.read


def test_a_new_spec_without_its_bound_reading_is_not_reconstructed():
    answer = membership_question().answer
    answer = answer.model_copy(update={"read": answer.read.model_copy(update={"membership": None})})
    shown = projected(answer, kept_to(*TABLES))
    assert (shown.read, shown.spec, shown.estimate) == (None, None, None)
    assert shown.rows == answer.rows


def test_legacy_answer_without_membership_is_not_upgraded():
    answer = membership_question().answer
    dimension = answer.spec.dimensions[0].model_copy(update={"membership": None})
    legacy = answer.model_copy(
        update={
            "read": answer.read.model_copy(update={"membership": None}),
            "spec": answer.spec.model_copy(update={"dimensions": [dimension]}),
        }
    )
    assert projected(legacy, kept_to(*TABLES)) is legacy
    body = legacy.model_dump()
    assert "membership" not in body["read"]
    assert "membership" not in body["spec"]["dimensions"][0]


def test_membership_storage_roundtrip_preserves_meaning_without_permission_mutation():
    question = membership_question(FULL_SQL)
    restored = Question.model_validate_json(stored_json(question), context=STORED)
    assert restored.answer.read.membership == question.answer.read.membership
    assert (
        restored.answer.spec.dimensions[0].membership
        == question.answer.spec.dimensions[0].membership
    )
    assert within_scope(restored, EVERYTHING) is restored
    served = within_scope(restored, kept_to(F))
    assert served.answer is None
    assert json.loads(stored_json(restored))["answer"]["read"]["membership"]["version"] == 1


def test_running_preview_uses_the_same_membership_scope_check_as_a_final_answer():
    from application.questions.calculation_preview import publish
    from packages.application.tests.test_calculation_preview import world

    questions, question = world(membership_writes=True)
    answer = membership_question().answer
    assert publish(questions, question, answer, kept_to(*TABLES))
    original = questions.get(question.project_id, question.id)
    shown = within_scope(original, kept_to(*(table for table in TABLES if table != C)))
    preview = shown.calculation_preview
    assert preview is not None and shown.answer is None
    assert preview.answer.rows == answer.rows
    assert preview.answer.notes == answer.notes
    assert (preview.answer.read, preview.answer.spec, preview.answer.estimate) == (None, None, None)
    assert C not in shown.model_dump_json()
    assert original.pending_calculation.answer.read.membership is not None
    with pytest.raises(ValueError, match="as served"):
        stored_json(shown)


def test_compact_model_view_keeps_semantic_notes_without_new_bound_identifiers():
    from mcp_contract.views import answer_view

    from application.questions.agent_context import model_result

    question = membership_question(FULL_SQL)
    shown = within_scope(question, kept_to(*TABLES))
    view = answer_view(question.project_id, shown.model_dump(mode="json"))
    model = model_result(view, 32_000)
    assert {note["code"] for note in model["notes"]} == {
        "membership.current",
        "membership.overlap",
        "membership.unclassified",
    }
    assert "membership" not in model
    assert "read" not in model and "spec" not in model and "column_schema" not in model
    assert "j_b_c" not in json.dumps(model)
    assert shown.answer.read.membership is not None
