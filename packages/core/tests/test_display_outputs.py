"""Typed requested fields and one duplicate used to order a page through the normal answer path."""

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.display_outputs import _ordering_column
from core.query.spec import QuerySpec

TAB = table(
    "lab.readings",
    [
        column("station", "string", "dimension"),
        column("batch", "bigint", "dimension"),
        column("volume", "double", "measure"),
    ],
)
KNOWN = snapshot([TAB])
DATA = {TAB.id: [("A", 1, 4.0), ("A", 2, 7.0), ("B", None, 9.0), ("C", 3, 5.0), ("D", 4, 5.0)]}


def authored(**fields):
    spec = {
        "answerable": True,
        "dimensions": [
            {"table": TAB.id, "column": "station", "label": "Station"},
            {"table": TAB.id, "column": "batch", "label": "Batch"},
        ],
        "measures": [
            {"table": TAB.id, "column": "volume", "aggregation": "sum", "label": "Measured"},
            {
                "table": TAB.id,
                "column": "station",
                "aggregation": "min",
                "label": "ordering reference",
            },
        ],
        "sort": {"measure": 1, "lowest": True},
        "outputs": [{"asked": w, "column": w} for w in ("Station", "Batch", "Measured")],
    }
    return spec | fields


def get(draft, question="Report Station, Batch and Measured, ordered by station.", answered=None):
    db = loaded(KNOWN, DATA)
    writes = Writes([draft])
    sqls = []

    def query(_table, sql, *_checked):
        rel = db.sql(to_duckdb(sql))
        sqls.append(sql)
        return QueryResult(
            rel.columns,
            [[None if v is None else str(v) for v in row] for row in rel.fetchall()],
            0,
            types=tuple(str(v) for v in rel.types),
        )

    found = answer(
        question,
        KNOWN,
        engine=writes,
        client=NoModel(),
        model_id="test",
        run_sql=query,
        today=TODAY,
        check=False,
        later=(),
        answered=answered,
    )
    return found, sqls, db


def test_complete_output_contract_keeps_one_sort_key_in_the_query_and_exposes_one_copy():
    draft = authored(offset=1, top={"n": 3, "measure": 1, "lowest": True})
    found, sqls, db = get(draft)
    assert found.status == "answered" and len(sqls) == 1
    assert found.columns == ["Station", "Batch", "Measured"]
    assert [row[0] for row in found.rows] == ["A", "B", "C"]
    assert found.rows[1][1] == "(값 없음)"  # the null group uses the existing display label
    assert [c.role for c in found.column_schema.columns] == ["dimension", "dimension", "measure"]
    assert len(found.column_types) == 3
    replay = db.sql(to_duckdb(found.sql))
    assert len(replay.columns) == 3 and [r[0] for r in replay.fetchall()] == ["A", "B", "C"]
    assert (
        found.spec.measures[1].label == "ordering reference"
        and found.spec.top.n == 3
        and found.spec.offset == 1
    )
    assert found.written.measures[1].column == "station"


@pytest.mark.parametrize(
    "restriction",
    [
        "Do not show the ordering reference.",
        "Use ordering reference only to sort.",
        "Sort by ordering reference.",
        "ordering reference는 표시하지 마세요.",
        "ordering referenceは表示しないでください。",
    ],
)
def test_sort_or_excluded_label_is_not_an_extra_output(restriction):
    original = "Report Station, Batch and Measured only."
    result, _, db = get(authored(), question=original + " " + restriction)
    assert result.columns == ["Station", "Batch", "Measured"]
    assert len(db.sql(to_duckdb(result.sql)).columns) == len(result.rows[0]) == 3
    changed, _, _ = get(
        authored(),
        question=original + " Also show the ordering reference.",
        answered=[{"term": "outputs", "meaning": restriction}],
    )
    if restriction in ("Sort by ordering reference.", "Use ordering reference only to sort."):
        assert changed.columns[-1] == "ordering reference"
    else:
        assert changed.columns == result.columns
    restored, _, _ = get(
        authored(),
        question=original + " " + restriction,
        answered=[{"term": "outputs", "meaning": "Now also show the ordering reference."}],
    )
    assert restored.columns[-1] == "ordering reference"


def test_sorting_does_not_cancel_the_separate_display_and_quoted_examples_do_not_add_it():
    found, _, _ = get(
        authored(), question="Show the ordering reference, sorted by ordering reference."
    )
    assert found.columns[-1] == "ordering reference"
    example, _, _ = get(
        authored(),
        question='Report Station, Batch and Measured. For example, "show the ordering reference".',
    )
    assert len(example.columns) == 3


def test_an_explicit_request_for_the_second_dimension_reading_survives_writer_omission():
    found, _, _ = get(
        authored(), question="Report Station, Batch, Measured and ordering reference."
    )
    assert "ordering reference" in found.columns
    explained, _, _ = get(
        authored(),
        answered=[{"term": "needed output", "meaning": "Please show the ordering reference too."}],
    )
    assert "ordering reference" in explained.columns


@pytest.mark.parametrize(
    "change",
    [
        "requested",
        "missing",
        "different_key",
        "joined_dimension",
        "filter",
        "label_collision",
        "another_population",
        "none",
    ],
)
def test_incomplete_or_independently_requested_and_transformed_keys_keep_the_original_contract(
    change,
):
    d = authored()
    if change == "requested":
        d["outputs"].append({"asked": "minimum station separately", "column": "ordering reference"})
    if change == "missing":
        d["outputs"].pop()
    if change == "different_key":
        d["measures"][1]["column"] = "volume"
    if change == "joined_dimension":
        d["dimensions"][0]["via"] = ["a distinct relationship"]
    if change == "filter":
        d["measures"][1]["filters"] = [
            {"table": TAB.id, "column": "batch", "op": ">", "value": "0"}
        ]
    if change == "label_collision":
        d["measures"][1]["label"] = "station"
    if change == "another_population":
        d["measures"][0]["table"] = "lab.other"
    if change == "none":
        d.pop("outputs")
    spec = QuerySpec.model_validate(d)
    labels = [x.label for x in spec.dimensions] + [m.label for m in spec.measures]
    assert _ordering_column(spec, labels) is None


def test_a_reference_or_follow_up_keeps_the_original_query_and_restores_the_displayed_width():
    from datetime import UTC, datetime

    from application.knowledge.evaluation_checks import result_judge
    from application.knowledge.evaluation_results import result_of
    from application.questions.answer_scope import within_scope
    from application.questions.question_store import AnsweredScope, Question, stored_json
    from application.questions.verified_reference import expected_checks
    from core.query.firewall import EVERYTHING, DataScope
    from core.query.previous_answer import PreviousAnswer, following, payload

    # Read ordinary non-null rows to compare the API's own displayed data to its
    # independent saved reference. The null-group test above covers presentation.
    found, _, db = get(
        authored(filters=[{"table": TAB.id, "column": "batch", "op": "is not null"}])
    )
    assert found.status == "answered" and found.columns == ["Station", "Batch", "Measured"]
    record = Question(
        id="q",
        project_id="p",
        question=found.question,
        asked_by="u",
        asked_at=datetime.now(UTC),
        status="answered",
        answer=found,
        answered_within=AnsweredScope.of(EVERYTHING),
    )
    saved = Question.model_validate_json(stored_json(record)).answer
    assert (
        saved.rows == found.rows
        and saved.columns == found.columns
        and saved.spec == found.spec
        and saved.sql == found.sql
    )
    assert saved.column_schema == found.column_schema
    ref = next(c for c in expected_checks(saved) if c.kind == "sql_result")

    def rerun(sql):
        rel = db.sql(to_duckdb(sql))
        return QueryResult(
            rel.columns,
            [[None if v is None else str(v) for v in r] for r in rel.fetchall()],
            0,
            types=tuple(str(v) for v in rel.types),
        )

    observed = result_of(saved)
    assert result_judge(ref.value, rerun(ref.value), rerun)(observed).match
    assert len(rerun(saved.sql).columns) == len(saved.columns)
    assert (
        within_scope(
            record, DataScope(denied_columns=frozenset({TAB.id + ".station"})), lambda name: name
        ).answer
        is None
    )
    baseline = PreviousAnswer(
        question=saved.question,
        engine=saved.engine,
        sql=saved.sql,
        spec=saved.spec,
        columns=tuple(saved.columns),
    )
    with following(baseline):
        previous = payload("spec")["previous_answer"]
    assert previous["columns"] == saved.columns and previous["spec"]["sort"]["measure"] == 1
