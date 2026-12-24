"""Output roles survive storage and current-scope reads without exposing knowledge refs."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from application.questions.agent_context import compacted, model_result
from application.questions.answer_scope import QuestionReads, within_scope
from application.questions.calculation_preview import publish
from application.questions.question_store import (
    InMemoryQuestionRepository,
    OntopRun,
    Question,
    RunLease,
    stored_json,
)
from core.query.answer import Answer
from core.query.column_schema import ColumnRole, ColumnSchema
from core.query.firewall import EVERYTHING, DataScope
from core.query.spec import Measure, QuerySpec

SCHEMA = ColumnSchema(
    columns=(
        ColumnRole(role="dimension"),
        ColumnRole(role="dimension_label", of=0),
        ColumnRole(role="measure"),
    )
)
SQL = "SELECT region_id, region_name, SUM(amount) AS n FROM dw.sales GROUP BY 1, 2"


def answer() -> Answer:
    return Answer(
        question="Regional sales",
        status="answered",
        knowledge_version=1,
        sql=SQL,
        columns=["Region", "Name", "Sales"],
        column_types=["integer", "varchar", "decimal(12,2)"],
        column_schema=SCHEMA,
        rows=[["7", "North", "12.34"]],
        spec=QuerySpec(
            answerable=True,
            measures=[Measure(table="dw.sales", column="amount", aggregation="sum", label="Sales")],
            reason="Private diagnostic",
        ),
    )


def question() -> Question:
    return Question(
        id="q",
        project_id="p",
        conversation_id="c",
        question="Regional sales",
        asked_by="u",
        asked_at=datetime.now(UTC),
        status="answered",
        answer=answer(),
        ontop=OntopRun(
            status="answered",
            sql=SQL,
            columns=["Region", "Name", "Sales"],
            column_schema=SCHEMA,
            rows=[["7", "North", "12.34"]],
            sparql="Private diagnostic",
        ),
    )


def test_storage_roundtrip_keeps_only_public_role_fields():
    stored = stored_json(question())
    restored = Question.model_validate_json(stored)
    assert restored.answer.column_schema == restored.ontop.column_schema == SCHEMA
    public = json.loads(restored.model_dump_json())
    for result in (public["answer"], public["ontop"]):
        assert result["column_schema"] == {
            "version": 1,
            "columns": [
                {"role": "dimension"},
                {"role": "dimension_label", "of": 0},
                {"role": "measure"},
            ],
        }


def test_legacy_storage_is_not_enriched_from_spec_or_column_labels():
    value = json.loads(stored_json(question()))
    for result in (value["answer"], value["ontop"]):
        result.pop("column_schema")
    restored = Question.model_validate(value)
    served = within_scope(restored, EVERYTHING, lambda name: name)
    assert served.answer.column_schema is None
    assert served.ontop.column_schema is None
    assert "column_schema" not in served.model_dump_json()


@pytest.mark.parametrize(
    "broken",
    [
        {"version": 2, "columns": []},
        {"version": 1, "columns": [{"role": "measure"}]},
        {"version": 1, "columns": [{"role": "dimension_label", "of": 9}] * 3},
        {"version": 1, "columns": [{"role": "measure", "binding": "private"}] * 3},
    ],
)
def test_invalid_stored_metadata_does_not_break_or_change_the_answer(broken):
    value = json.loads(stored_json(question()))
    for result in (value["answer"], value["ontop"]):
        result["column_schema"] = broken
    restored = Question.model_validate(value)
    assert restored.answer.column_schema is None and restored.ontop.column_schema is None
    assert restored.answer.rows == restored.ontop.rows == [["7", "North", "12.34"]]


def test_current_scope_keeps_roles_but_removes_diagnostic_spec_on_fallback():
    stored = question()
    stored.answer = stored.answer.model_copy(update={"engine": "ontop", "column_schema": SCHEMA})
    stored.answer.document_definitions = {}
    undocumented = QuestionReads(lambda name: name, dict, lambda version, scope: False)
    served = within_scope(stored, DataScope(tables=frozenset({"dw.sales"})), undocumented)
    assert served.answer.spec is None and served.ontop.sparql == ""
    assert served.answer.column_schema == served.ontop.column_schema == SCHEMA
    assert "Private diagnostic" not in served.model_dump_json()
    assert stored.answer.spec is not None


def test_withheld_answer_contains_no_role_metadata():
    served = within_scope(question(), DataScope(tables=frozenset()), lambda name: name)
    assert served.answer is None and served.ontop is None
    assert "column_schema" not in served.model_dump_json()


def test_preview_uses_the_same_schema_and_scope_fence_as_final_answers():
    pending = question().model_copy(
        update={
            "answer": None,
            "ontop": None,
            "status": "running",
            "lease": RunLease(token="lease", until=datetime.now(UTC) + timedelta(minutes=5)),
        }
    )
    store = InMemoryQuestionRepository()
    store.put(pending)
    assert publish(store, pending, answer(), EVERYTHING)
    private = store.get("p", "q")
    assert "column_schema" not in private.model_dump_json()
    restored = Question.model_validate_json(stored_json(private)).at_rev(private.rev)
    shown = within_scope(restored, EVERYTHING, lambda name: name)
    assert shown.calculation_preview.answer.column_schema == SCHEMA
    denied = within_scope(restored, DataScope(tables=frozenset()), lambda name: name)
    assert denied.calculation_preview is None
    assert "column_schema" not in denied.model_dump_json()


@pytest.mark.parametrize(
    "update", [{"columns": ["X", "Y", "Z"]}, {"sql": "SELECT 1"}, {"status": "failed"}]
)
def test_ontop_copy_cannot_carry_roles_to_a_different_result(update):
    original = question().ontop
    assert original.model_copy(update=update).column_schema is None
    assert original.column_schema == SCHEMA
    assert original.model_copy(update={"sparql": ""}).column_schema == SCHEMA


def test_compacted_agent_rows_omit_roles_without_changing_the_stored_answer():
    result = answer().model_dump(mode="json")
    compact = compacted(result, keep_rows=True)
    assert "column_schema" not in compact
    assert compact["columns"] == result["columns"] and compact["rows"] == result["rows"]
    assert result["column_schema"] == SCHEMA.model_dump(mode="json")
    dropped = compacted(compact)
    assert "columns" not in dropped and "rows" not in dropped and "column_schema" not in dropped


def test_agent_column_cut_omits_roles_without_changing_the_stored_answer():
    columns = ["col" + str(i) + "x" * 190 for i in range(30)]
    roles = [{"role": "dimension"}] * 30
    roles[0] = {"role": "dimension_label", "of": 29}
    full = {
        "status": "answered",
        "columns": columns,
        "rows": [],
        "column_schema": {"version": 1, "columns": roles},
    }
    cut = model_result(full, 4_000)
    assert 0 < len(cut["columns"]) < len(columns)
    assert "column_schema" not in cut
    assert full["column_schema"]["columns"][0]["of"] == 29
