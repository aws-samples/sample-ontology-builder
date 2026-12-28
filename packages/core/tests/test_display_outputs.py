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


@pytest.mark.parametrize("reorder", [False, True])
def test_a_reference_or_follow_up_keeps_the_original_query_and_restores_the_displayed_width(
    reorder,
):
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
    draft = authored(filters=[{"table": TAB.id, "column": "batch", "op": "is not null"}])
    expected = ["Station", "Batch", "Measured"]
    if reorder:
        expected = ["Measured", "Station", "Batch", "ordering reference"]
        draft["outputs"] = [{"asked": label, "column": label} for label in expected]
    found, _, db = get(draft)
    assert found.status == "answered" and found.columns == expected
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


def test_declared_order_preserves_all_columns_and_replay_without_explicit_sort():
    draft = authored()
    draft.pop("sort")
    draft["measures"].pop()
    draft["outputs"] = [draft["outputs"][i] for i in [2, 0, 1]]
    found, sqls, db = get(draft, "Report Measured, Station and Batch.")
    assert found.columns == ["Measured", "Station", "Batch"]
    assert [c.role for c in found.column_schema.columns] == ["measure", "dimension", "dimension"]
    original = db.sql(to_duckdb(sqls[0]))
    replay = db.sql(to_duckdb(found.sql))
    assert replay.fetchall() == [(v, s, b) for s, b, v in original.fetchall()]
    assert replay.types == [original.types[i] for i in [2, 0, 1]]
    assert found.spec.dimensions[0].label == "Station"


def test_permutation_keeps_nested_page_and_rebinds_outer_ordinals():
    from core.query.display_outputs import _ordered_sql

    sql = (
        "SELECT * FROM (SELECT a AS d0, b AS m0 FROM t ORDER BY 1 LIMIT 8) AS s "
        "ORDER BY 2 DESC, 1 LIMIT 3 OFFSET 1"
    )
    result = _ordered_sql(sql, ["d0", "m0"], [1, 0])
    assert result is not None
    assert result.args["order"].expressions[0].this.this == "1"
    assert result.args["order"].expressions[1].this.this == "2"
    assert result.args["from_"].this.this.args["order"].expressions[0].this.this == "1"
    assert _ordered_sql(sql, ["m0", "d0"], [1, 0]) is None


def test_full_order_requires_unique_resolved_bindings_and_aligned_metadata():
    from core.query.display_outputs import requested
    from core.query.read import Read, ReadCounted, ReadRatio

    draft = authored()
    draft["outputs"] = []
    found, _, _ = get(draft)
    assert found.spec and len(found.columns) == 4
    labels = [found.columns[i] for i in [2, 0, 3, 1]]
    draft["outputs"] = [{"column": k, "asked": k} for k in labels]
    original = found.model_copy(
        update={
            "spec": QuerySpec.model_validate(draft),
            "column_schema": found.column_schema,
            "column_readings": ["", "", "percent", ""],
            "read": Read(
                knowledge_version=1,
                tables=[],
                ratios=[
                    ReadRatio(
                        column="m0", position=2, numerator=ReadCounted(), denominator=ReadCounted()
                    )
                ],
            ),
        }
    )
    changed = requested(original)
    assert changed.columns == labels
    assert changed.read.ratios[0].position == 0
    assert changed.column_readings == ["percent", "", "", ""]
    assert changed.column_types == [original.column_types[i] for i in [2, 0, 3, 1]]
    assert requested(changed) is changed
    for update in [
        {"column_schema": None},
        {"engine": "direct"},
        {"rows": [["x"]]},
        {"column_types": ["bigint"]},
        {"column_readings": ["percent"]},
    ]:
        skip = original.model_copy(update=update)
        assert requested(skip) is skip
    for replacement in [{"column": labels[1]}, {"column": "missing"}, {"needs": "source"}]:
        spec = original.spec.model_copy(deep=True)
        spec.outputs[0] = spec.outputs[0].model_copy(update=replacement)
        skip = original.model_copy(update={"spec": spec, "column_schema": original.column_schema})
        assert requested(skip) is skip


def test_declared_order_preserves_trailing_comparison_diagnostic():
    draft = authored(compare=[dict(measure=0, op=">", value=4)], sort=dict(measure=0))
    draft["measures"].pop()
    draft["outputs"] = [draft["outputs"][i] for i in [2, 0, 1]]
    found, sqls, db = get(draft, "Report Measured, Station and Batch where Measured is over 4.")
    assert found.columns == ["Measured", "Station", "Batch"]
    original = db.sql(to_duckdb(sqls[0]))
    replay = db.sql(to_duckdb(found.sql))
    assert original.columns == ["d0", "d1", "m0", "cmpu"]
    assert replay.columns == ["m0", "d0", "d1", "cmpu"]
    assert replay.fetchall() == [(v, s, b, n) for s, b, v, n in original.fetchall()]
    assert replay.types == [original.types[i] for i in [2, 0, 1, 3]]
    assert all(len(row) == 3 for row in found.rows)


def test_undeclared_extra_field_cannot_be_treated_as_a_comparison_diagnostic():
    from core.query.display_outputs import requested

    draft = authored(compare=[dict(measure=0, op=">", value=4)], sort=dict(measure=0))
    draft["measures"].pop()
    found, _, _ = get(draft, "Report Station, Batch and Measured where Measured is over 4.")
    found.spec.outputs.reverse()
    other = found.model_copy(update={"sql": found.sql.replace("cmpu", "unexpected")})
    assert requested(other) is other
    found.spec.compare = []
    assert requested(found) is found


def test_a_page_in_the_order_of_a_total_is_in_it_once_its_other_key_is_hidden(monkeypatch):
    """A total is ordered by at the digits a double holds (definition table compare.digits):
    0.1 and 0.2 are tied with 0.3, and what is asked next tells the two apart."""
    rows = [("A", 1, 0.1), ("A", 1, 0.2), ("B", 1, 0.3), ("C", 1, 0.8)]
    monkeypatch.setitem(DATA, TAB.id, rows)
    then = [{"measure": 1, "lowest": False}]
    found, sqls, db = get(authored(sort={"measure": 0, "lowest": False, "then": then}))
    assert found.status == "answered" and "FORMAT(" in sqls[0]
    assert found.columns == ["Station", "Batch", "Measured"]
    assert [r[0] for r in found.rows] == ["C", "B", "A"]
    assert [r[0] for r in db.sql(to_duckdb(found.sql)).fetchall()] == ["C", "B", "A"]
