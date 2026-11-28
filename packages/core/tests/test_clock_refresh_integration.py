"""Clock selection must refresh executed partitions and retain the execution catalog."""

from datetime import date

from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import _fresh_for_plan, answer
from core.query.engines import ReplayEngine
from core.query.spec import Condition, Dimension, QuerySpec

TODAY = date(2026, 11, 1)
BASE = "inventory.devices"


def fixture():
    devices = table(
        BASE,
        [
            column("id", "string", "identifier"),
            column("base_dt", "string", "time", partition_key=True),
        ],
        key_columns=["id"],
        key_verified=True,
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-10-01"},
    )
    unrelated = [
        table(f"other.catalog_{i}", [column(f"field_{i}", "string", "dimension")])
        for i in range(67)
    ]
    known = snapshot([devices, *unrelated])
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=BASE, column="id", label="Device")],
        filters=[Condition(table=BASE, column="id", op="=", value="device-1")],
    )
    return known, spec


def refreshed(known):
    return known.model_copy(
        update={
            "tables": [
                t.model_copy(update={"latest_partition": {"base_dt": "2026-10-31"}})
                if t.id == BASE
                else t
                for t in known.tables
            ]
        }
    )


def test_only_required_clock_is_measured_and_execution_uses_its_new_partition():
    known, spec = fixture()
    requested, sql = [], []

    def fresh(selected):
        requested.append({t.id for t in selected.tables})
        return refreshed(selected)

    def run(_table, query, *_checked, **_limits):
        sql.append(query)
        return QueryResult(["id"], [["device-1"]], 0)

    got = answer(
        "Show device-1",
        known,
        engine=ReplayEngine(spec),
        client=None,
        model_id="fake",
        run_sql=run,
        today=TODAY,
        fresh=fresh,
    )
    assert got.status == "answered"
    assert requested == [{BASE}]
    assert "2026-10-31" in got.sql and "2026-10-01" not in got.sql
    baseline = answer(
        "Show device-1",
        refreshed(known),
        engine=ReplayEngine(spec),
        client=None,
        model_id="fake",
        run_sql=run,
        today=TODAY,
    )
    assert (got.sql, got.rows, got.columns) == (baseline.sql, baseline.rows, baseline.columns)
    assert len(known.tables) == 68
    assert known.table(BASE).latest_partition == {"base_dt": "2026-10-01"}


def test_refresh_merges_dates_into_full_snapshot_and_preserves_private_scope():
    known, spec = fixture()
    known._scoped = True
    known._scope_orphans = frozenset({"hidden-rule"})
    after = _fresh_for_plan(refreshed, known, spec, "Show device-1", TODAY)
    assert [t.id for t in after.tables] == [t.id for t in known.tables]
    assert after._scoped and after._scope_orphans == known._scope_orphans
    assert after.table(BASE).latest_partition == {"base_dt": "2026-10-31"}


def test_model_greeting_starts_no_measurement_or_source_query():
    known, _ = fixture()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("A greeting must not refresh or query data")

    got = answer(
        "Hello there",
        known,
        engine=ReplayEngine(QuerySpec(answerable=False, chat="Hello")),
        client=None,
        model_id="fake",
        run_sql=forbidden,
        today=TODAY,
        fresh=forbidden,
    )
    assert got.status == "chat"


def test_a_refusal_starts_no_measurement_or_source_query():
    """A spec the model refuses (no question back) says its reason: it reads no data, so
    it never waits for every table's newest data to be measured."""
    known, _ = fixture()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("A refusal must not refresh or query data")

    got = answer(
        "Show device-1's patch history",
        known,
        engine=ReplayEngine(QuerySpec(answerable=False, reason="이력 테이블이 없습니다.")),
        client=None,
        model_id="fake",
        run_sql=forbidden,
        today=TODAY,
        fresh=forbidden,
    )
    assert got.status == "not_answerable"
