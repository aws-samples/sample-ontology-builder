"""Roles come from the executed output, never its labels, cells or an earlier attempt."""

from datetime import date
from importlib import import_module

import pytest
from test_key_names import GROUPED, KNOWN
from test_query import JULY_ASKED, SNAPSHOT, FakeModel, by_country
from test_query_semantics import PAYING, _monthly, column, snapshot, table
from test_row_identity import _named_people
from test_shown_values import asked, labelled

from core.analysis.athena import QueryResult
from core.query.answer import Answer, _planned, _render, _spec_read, _sql_read, answer
from core.query.column_schema import ColumnRole, ColumnSchema, unknown_schema
from core.query.key_names import named_keys
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.plan import compile_plan
from core.query.spec import (
    Derived,
    Dimension,
    Funnel,
    Measure,
    MeasureCompare,
    QuerySpec,
    RelativePeriod,
    Step,
)

TODAY = date(2026, 9, 27)
DIM_MEASURE = ColumnSchema(columns=(ColumnRole(role="dimension"), ColumnRole(role="measure")))


def roles(schema):
    assert schema is not None
    return [(column.role, column.of) for column in schema.columns]


def saved(**updates):
    fields = {
        "question": "질문",
        "status": "answered",
        "knowledge_version": 1,
        "columns": ["d", "m"],
        "column_types": ["varchar", "bigint"],
        "column_schema": DIM_MEASURE,
        "rows": [["key", "3"]],
        "sql": "SELECT d, COUNT(*) AS m FROM t GROUP BY d",
        "spec": by_country(),
    }
    return Answer(**(fields | updates))


def rendered(spec, known=SNAPSHOT, rows=None):
    compiled = compile_plan(known, spec, today_is=TODAY)
    # Types and cell values are intentionally unknown; neither is a role's evidence.
    raw = QueryResult(list(compiled.labels), rows or [], 0)
    return compiled, _render(spec, _planned(compiled), raw, known)


def test_joined_and_code_names_keep_their_dimension_after_columns_are_inserted():
    spec = by_country(
        dimensions=[
            Dimension(table="dw.sales", column="user_type_cd", label="doubled label"),
            Dimension(table="dw.sales", column="country_cd", label="doubled label"),
        ]
    )
    compiled, (columns, _, rows, schema) = rendered(spec, rows=[["NEW", "KR", "대한민국", "3"]])
    assert compiled.column_schema is not None
    assert roles(compiled.column_schema) == [
        ("dimension", None),
        ("dimension", None),
        ("dimension_label", 1),
        ("measure", None),
    ]
    assert len(columns) == 5
    assert rows == [["NEW", "신규", "KR", "대한민국", "3"]]
    assert roles(schema) == [
        ("dimension", None),
        ("dimension_label", 0),
        ("dimension", None),
        ("dimension_label", 2),
        ("measure", None),
    ]
    # Empty, numeric-looking or misleading cells cannot change the contract.
    assert rendered(spec, rows=[["1", "0", "999", None]])[1][3] == schema
    assert rendered(spec)[1][3] == schema


def test_actual_queryspec_answer_keeps_roles_through_final_wording_and_readings():
    spec = by_country(
        reason="같은 이름으로 표시합니다.",
        measures=[
            Measure(metric="dw.sales.revenue", label="same"),
            Measure(label="same", derive=Derived(op="share", of=0)),
        ],
    )
    result = answer(
        "국가별 매출과 비중",
        SNAPSHOT,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="fake",
        run_sql=lambda *_: QueryResult(
            ["d0", "d0_name", "m0", "m1"],
            [["KR", "대한민국", "10", "0.5"]],
            0,
            types=("varchar", "varchar", "double", "double"),
        ),
        today=TODAY,
    )
    assert result.status == "answered"
    assert roles(result.column_schema) == [
        ("dimension", None),
        ("dimension_label", 0),
        ("measure", None),
        ("measure", None),
    ]
    restored = Answer.model_validate_json(result.model_dump_json())
    assert restored.column_schema == result.column_schema


def test_row_identity_kind_and_joined_name_reference_the_same_dimension():
    known, _ = _named_people()
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.people", column="account_ref", label="who")],
        measures=[Measure(table="dw.people", aggregation="count", label="n")],
    )
    _, (_, _, _, schema) = rendered(spec, known)
    assert roles(schema) == [
        ("dimension", None),
        ("dimension_kind", 0),
        ("dimension_label", 0),
        ("measure", None),
    ]


def test_a_label_chosen_by_an_identifier_has_no_kind_of_its_own():
    known, _ = _named_people()
    empty = {"table": "dw.people", "column": "account_ref", "op": "is null"}
    labels = {"branches": [{"when": empty, "label": "none"}], "otherwise": "some"}
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "dimensions": [{"table": "dw.people", "label": "who", "labels": labels}],
            "measures": [{"table": "dw.people", "aggregation": "count", "label": "n"}],
        }
    )
    _, (columns, _, rows, schema) = rendered(spec, known, rows=[["some", "4"]])
    assert (columns, rows) == (["who", "n"], [["some", "4"]])
    assert roles(schema) == [("dimension", None), ("measure", None)]


def test_value_labels_added_after_sql_are_tied_to_the_dimension_that_added_them():
    result = asked(labelled(), "state_cd", "count")
    assert roles(result.column_schema) == [
        ("dimension", None),
        ("dimension_label", 0),
        ("measure", None),
    ]


def test_scalar_and_dimension_only_outputs_have_no_invented_companions():
    scalar = QuerySpec(
        answerable=True, measures=[Measure(table="dw.sales", aggregation="count", label="name")]
    )
    assert roles(rendered(scalar)[1][3]) == [("measure", None)]
    listed = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.sales", column="guid", label="count")],
    )
    assert roles(rendered(listed)[1][3]) == [("dimension", None)]


def test_derived_measures_and_funnel_have_roles_for_their_actual_shape():
    moving = _monthly(
        Measure(label="2개월 평균", derive=Derived(op="moving_average", of=0, periods=2))
    ).model_copy(update={"compare": [MeasureCompare(measure=0, op=">", value=0)]})
    compiled, (_, _, _, schema) = rendered(moving, PAYING)
    assert compiled.carried  # Lookback-only columns are not public output columns.
    assert len(schema.columns) == len(compiled.labels)
    assert roles(schema) == [("dimension", None), ("measure", None), ("measure", None)]
    funnel = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="dw.sales",
            subject="guid",
            time="payment_time",
            steps=[Step(label="first"), Step(label="last")],
        ),
        period=JULY_ASKED,
    )
    assert roles(rendered(funnel)[1][3]) == [
        ("dimension", None),
        ("dimension_label", 0),
        ("measure", None),
        ("measure", None),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"version": 2, "columns": [{"role": "dimension"}, {"role": "measure"}]},
        {"version": 1, "columns": [{"role": "measure"}]},
        {"version": 1, "columns": [{"role": "dimension"}, {"role": "dimension_label", "of": 9}]},
    ],
)
def test_legacy_or_invalid_metadata_does_not_make_an_answer_unreadable(bad):
    result = saved(column_schema=bad)
    assert result.column_schema is None
    assert result.rows == [["key", "3"]]
    assert "column_schema" not in result.model_dump()


@pytest.mark.parametrize(
    "update",
    [
        {"columns": ["m", "d"]},
        {"sql": "SELECT COUNT(*), d FROM t GROUP BY d"},
        {"source": "SELECT ?d ?m WHERE { ?d ?p ?m }"},
        {"engine": "ontop"},
        {"spec": by_country(measures=[Measure(table="dw.sales", aggregation="count", label="n")])},
        {"status": "not_answerable"},
        {"status": "cancelled"},
    ],
)
def test_unchecked_result_replacements_cannot_keep_an_earlier_schema(update):
    assert saved().model_copy(update=update).column_schema is None


def test_wording_only_updates_and_explicit_fresh_metadata_survive_copy():
    old = saved()
    assert (
        old.model_copy(
            update={"spec": old.spec.model_copy(update={"reason": "정확한 설명"})}
        ).column_schema
        == DIM_MEASURE
    )
    changed = old.model_copy(
        update={"columns": ["one"], "column_schema": unknown_schema(1), "spec": None}
    )
    assert roles(changed.column_schema) == [("unknown", None)]
    # model_copy may carry raw input, so it has the same validation as storage reads.
    assert old.model_copy(update={"column_schema": {"version": 99}}).column_schema is None


@pytest.mark.parametrize("schema", [None, unknown_schema(1)])
def test_fallback_uses_only_the_pathanswer_metadata(monkeypatch, schema):
    module = import_module("core.query.answer")
    prior = saved()
    monkeypatch.setattr(
        module,
        "_by_spec",
        lambda *_, **__: (
            prior,
            Fallthrough(engine="queryspec", kind="run_failed", reason="could not run"),
        ),
    )
    monkeypatch.setattr(module, "_held", lambda first, fell, *_: (first, fell))
    native = PathAnswer(
        status="answered",
        sql='SELECT COUNT(*) AS "n" FROM "dw"."sales"',
        columns=["n"],
        column_types=["bigint"],
        rows=[["7"]],
        column_schema=schema,
    )
    result = module._cascade(
        "행 수",
        SNAPSHOT,
        client=None,
        model_id="fake",
        run_sql=lambda *_: QueryResult(["n"], [["7"]], 0),
        today=TODAY,
        later=[Path(engine="direct", run=lambda *_: native)],
    )
    assert result.engine == "direct"
    assert result.column_schema == schema
    assert result.spec is not None  # Diagnostic spec cannot become role evidence.


def test_reexecuted_spec_replaces_metadata_and_raw_sql_does_not_invent_it():
    spec = by_country()
    compiled = compile_plan(SNAPSHOT, spec, today_is=TODAY)

    def runner(*_):
        return QueryResult(list(compiled.labels), [["KR", "한국", "3"]], 0)

    found = _spec_read(SNAPSHOT, spec, _planned(compiled), runner)
    assert roles(found["column_schema"]) == [
        ("dimension", None),
        ("dimension_label", 0),
        ("measure", None),
    ]
    raw = _sql_read(SNAPSHOT, "dw.sales", compiled.sql, runner)
    assert roles(raw["column_schema"]) == [("unknown", None)] * 3


def test_period_recount_keeps_the_new_computation_schema_without_another_model_call():
    known = snapshot(
        [
            table(
                "shop.orders",
                [column("order_id", "string", "identifier"), column("order_date", "date", "time")],
                newest_date="2025-09-21",
                earliest_date="2011-04-16",
            )
        ]
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="shop.orders", aggregation="count", label="주문 수")],
        period_relative=RelativePeriod(relative="last_n_months", n=6),
    )
    model = FakeModel(spec.model_dump(mode="json"))
    ran = []

    def run(_, sql, *_checked):
        ran.append(sql)
        return QueryResult(["m0"], [["79"] if "2025-" in sql else [None]], 0)

    result = answer(
        "최근 6개월 주문 수",
        known,
        client=model,
        model_id="fake",
        run_sql=run,
        today=date(2026, 10, 22),
        count_to_the_data=True,
    )
    assert result.status == "answered"
    assert result.rows == [["79"]]
    assert roles(result.column_schema) == [("measure", None)]
    assert len(model.calls) == 1 and len(ran) == 2


@pytest.mark.parametrize("known_parent", [True, False])
def test_native_name_lookup_adds_roles_only_when_its_parent_role_is_known(known_parent):
    schema = DIM_MEASURE if known_parent else unknown_schema(2)
    original = saved(
        engine="ontop",
        sql=GROUPED,
        columns=["genre_id", "rentals"],
        column_types=["bigint", "bigint"],
        rows=[["13", "8"]],
        column_schema=schema,
    )
    result = named_keys(
        KNOWN,
        original,
        lambda *_: QueryResult(["key", "name"], [["13", "New"]], 0),
    )
    expected = (
        [("dimension", None), ("dimension_label", 0), ("measure", None)]
        if known_parent
        else [("unknown", None)] * 3
    )
    assert roles(result.column_schema) == expected
    assert result.rows == [["13", "New", "8"]]
    legacy = original.model_copy(update={"column_schema": None})
    assert (
        named_keys(
            KNOWN, legacy, lambda *_: QueryResult(["key", "name"], [["13", "New"]], 0)
        ).column_schema
        is None
    )


def test_native_name_insertion_remaps_a_later_dimensions_existing_companion():
    region = KNOWN.table("dw.genre").model_copy(update={"id": "dw.region", "name": "region"})
    known = KNOWN.model_copy(update={"tables": [*KNOWN.tables, region]})
    sql = (
        "SELECT g.genre_id AS g, r.genre_id AS r, r.name AS name, COUNT(*) AS n "
        'FROM "dw"."genre" g CROSS JOIN "dw"."region" r GROUP BY 1, 2, 3'
    )
    original = saved(
        engine="ontop",
        sql=sql,
        columns=["g", "r", "name", "n"],
        column_types=["bigint", "bigint", "varchar", "bigint"],
        rows=[["13", "1", "north", "8"]],
        column_schema=ColumnSchema(
            columns=(
                ColumnRole(role="dimension"),
                ColumnRole(role="dimension"),
                ColumnRole(role="dimension_label", of=1),
                ColumnRole(role="measure"),
            )
        ),
    )
    result = named_keys(
        known, original, lambda *_: QueryResult(["key", "name"], [["13", "New"]], 0)
    )
    assert result.rows == [["13", "New", "1", "north", "8"]]
    assert roles(result.column_schema) == [
        ("dimension", None),
        ("dimension_label", 0),
        ("dimension", None),
        ("dimension_label", 2),
        ("measure", None),
    ]
