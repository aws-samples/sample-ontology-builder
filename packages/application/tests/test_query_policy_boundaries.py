import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ValidationError

from application.questions.newest_data import NewestData
from application.questions.pins import Pins, pinned
from application.questions.scoped_sql import ScopedSql
from core.analysis.athena import QueryResult
from core.query import direct
from core.query.data_availability import DataUnavailable
from core.query.firewall import DataScope, Refused, visible
from core.query.prompt_knowledge import detail, needed_tables
from core.query.row_policy import protect_row_policies, require_row_policies

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, join, loaded, snapshot, table


def policy_knowledge():
    parent = table(
        "d.users",
        [
            column("uid", "string", "identifier"),
            column("test", "string", "code", excludes_rows_when="Y", exclusion_scope="entity"),
        ],
        role="dimension",
        key_columns=["uid"],
        key_verified=True,
    )
    child = table(
        "d.sales",
        [
            column("id", "string", "identifier"),
            column("uid", "string", "identifier"),
            column("amount", "double", "measure"),
        ],
        key_columns=["id"],
    )
    return snapshot([child, parent], [join(child.id, parent.id, ("uid", "uid"))])


def scoped_runner(known, execute):
    runner = SimpleNamespace(
        sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id="s")),
        query_factory=lambda *args, **kwargs: execute,
        scoped_query=None,
    )
    return ScopedSql.sql_runner(runner, "p", known)


@pytest.mark.parametrize("compact", [False, True])
def test_required_parent_and_marking_survive_projection_and_raw_sql_cannot_drop_them(compact):
    known = policy_knowledge()
    assert needed_tables(known, ["d.sales"], "매출") == {"d.sales", "d.users"}
    shown = detail(known, ["d.sales"], "매출", compact=compact)
    assert {t.id for t in shown.tables} == {"d.sales", "d.users"}
    assert "test" in {c.name for c in shown.table("d.users").columns}
    assert "NOT" in str(direct.catalog(shown)["tables"][0]["rules"])
    with pytest.raises(Refused, match="policy_missing"):
        scoped_runner(known, lambda _: pytest.fail("unguarded SQL ran"))(
            "d.sales", "SELECT SUM(amount) FROM d.sales"
        )


def test_direct_applies_full_approved_rules_even_if_the_model_omits_them(monkeypatch):
    known = policy_knowledge()
    monkeypatch.setattr(
        direct,
        "write_sql",
        lambda *a, **k: (
            direct.WrittenSql(answerable=True, sql="SELECT SUM(amount) AS total FROM d.sales"),
            {},
        ),
    )
    with loaded(
        known,
        {
            "d.sales": [("a", "normal", 10), ("b", "test", 1000)],
            "d.users": [("normal", "N"), ("test", "Y")],
        },
    ) as database:
        queries = []

        def execute(sql):
            queries.append(sql)
            cursor = database.execute(sql)
            return QueryResult(
                [c[0] for c in cursor.description],
                [[None if v is None else str(v) for v in row] for row in cursor.fetchall()],
                0,
            )

        answer = direct.answer_directly(
            "매출",
            known,
            client=None,
            model_id="fake",
            run_sql=scoped_runner(known, execute),
            today=date(2026, 9, 1),
        )
    assert answer.status == "answered" and float(answer.rows[0][0]) == 10
    assert len(queries) == 1
    require_row_policies(known, answer.sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(s.amount), MAX(u.test) FROM d.sales s JOIN d.users u ON s.uid=u.uid",
        "SELECT SUM(amount) FROM d.sales WHERE 1=1 OR NOT EXISTS "
        "(SELECT 1 FROM d.users u WHERE u.uid=sales.uid AND u.test='Y')",
    ],
)
def test_mentions_and_optional_predicates_do_not_prove_an_exclusion(sql):
    with pytest.raises(Refused, match="policy_missing"):
        require_row_policies(policy_knowledge(), sql)


def test_protected_sql_is_idempotent_and_does_not_expose_hidden_policy_dependencies():
    known = policy_knowledge()
    fixed = protect_row_policies(known, "SELECT SUM(amount) FROM d.sales")
    assert protect_row_policies(known, fixed) == fixed
    scoped = visible(known, DataScope(tables=frozenset({"d.sales"})))
    shown = detail(scoped, ["d.sales"], "매출", compact=True)
    assert {t.id for t in shown.tables} == {"d.sales"}
    assert not direct.catalog(shown)["tables"]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(s.amount) FROM d.sales s LEFT JOIN d.users u ON s.uid=u.uid",
        "SELECT SUM(d.sales.amount) FROM d.sales",
        "WITH s AS (SELECT * FROM d.sales) SELECT SUM(amount) FROM s",
        "SELECT SUM(amount) FROM (SELECT id, uid, amount FROM d.sales "
        "UNION ALL SELECT id, uid, amount FROM d.sales) s",
        "SELECT SUM(s.amount) FROM d.sales s WHERE NOT EXISTS "
        "(SELECT 1 FROM d.users u WHERE u.uid=s.uid AND u.test='Y')",
    ],
)
def test_rules_protect_ctes_each_union_branch_and_joins_without_filtering_policy_probes(sql):
    known = policy_knowledge()
    protected = protect_row_policies(known, sql)
    assert protect_row_policies(known, protected) == protected
    with loaded(
        known,
        {
            "d.sales": [("a", "normal", 10), ("b", "test", 1000)],
            "d.users": [("normal", "N"), ("test", "Y")],
        },
    ) as database:
        assert database.execute(protected).fetchone()[0] == (20 if "UNION ALL" in sql else 10)


def test_rule_protection_retains_sampling_and_its_non_reusable_status():
    from application.questions.calculation_reuse import deterministic

    protected = protect_row_policies(
        policy_knowledge(), "SELECT SUM(amount) FROM d.sales TABLESAMPLE BERNOULLI (50)"
    )
    assert "TABLESAMPLE" in protected and "50" in protected
    assert not deterministic(protected)


def test_a_compiler_receipt_cannot_skip_a_changed_policy_in_the_same_version():
    from core.query.row_policy import certified_sql

    before = policy_knowledge()
    before.table("d.users").columns[1].excludes_rows_when = "X"
    sql = protect_row_policies(before, "SELECT SUM(amount) FROM d.sales")
    receipt = certified_sql(before, sql, "d.sales")
    require_row_policies(before, receipt)
    with pytest.raises(Refused, match="policy_missing"):
        require_row_policies(policy_knowledge(), receipt)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(s.amount) FROM d.sales s LEFT JOIN d.users u ON s.uid=u.uid",
        "SELECT SUM(s.amount) FROM d.sales s LEFT JOIN (SELECT * FROM d.users) u ON s.uid=u.uid",
        "WITH people AS (SELECT * FROM d.users) "
        "SELECT SUM(s.amount) FROM d.sales s LEFT JOIN people u ON s.uid=u.uid",
    ],
)
def test_a_lookup_does_not_turn_a_parent_row_only_rule_into_an_entity_exclusion(sql):
    known = policy_knowledge()
    known.table("d.users").columns[1].exclusion_scope = "row"
    protected = protect_row_policies(known, sql)
    with loaded(
        known,
        {
            "d.sales": [("a", "normal", 10), ("b", "test", 1000)],
            "d.users": [("normal", "N"), ("test", "Y")],
        },
    ) as database:
        assert database.execute(protected).fetchone()[0] == 1010


@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize("region_partition", [False, True])
def test_empty_and_unknown_past_availability_never_read_future_rows(
    monkeypatch, failed, region_partition
):
    known = snapshot(
        [
            table(
                "d.daily",
                [column("day", "string", "time")],
                role="snapshot",
                temporal_partition_keys=["day"],
                latest_partition={"day": "20261014"},
            ),
            table("d.other", [column("id", "int", "identifier")]),
        ]
    )
    reader = object.__new__(NewestData)
    if region_partition:
        known.table("d.daily").latest_partition["region"] = "EU"
    reader.artifacts = SimpleNamespace(newest_frozen=True, measurement_day=date(2026, 9, 1))
    monkeypatch.setattr(
        reader,
        "_newest",
        lambda *_: {
            "d.daily": {"version": 1, **({"failed": True} if failed else {})},
            "d.other": {"version": 1},
        },
    )
    pins = reader.pin("p", known, date(2026, 9, 1))
    assert pins.tables["d.daily"].availability == ("unknown" if failed else "empty")
    current = pinned(known, Pins.model_validate_json(pins.model_dump_json()))
    with loaded(known, {"d.daily": [("20261014",)], "d.other": [(1,)]}) as database:
        assert database.execute("SELECT COUNT(*) FROM d.daily").fetchone()[0] == 1
        calls = []

        def execute(sql):
            calls.append(sql)
            cursor = database.execute(sql)
            return QueryResult([c[0] for c in cursor.description], cursor.fetchall(), 0)

        run = scoped_runner(current, execute)
        with pytest.raises(DataUnavailable):
            run("d.daily", "SELECT COUNT(*) FROM d.daily")
        assert not calls
        assert run("d.other", "SELECT COUNT(*) FROM d.other").rows == [(1,)]
        monkeypatch.setattr(
            direct,
            "write_sql",
            lambda *a, **k: (
                direct.WrittenSql(answerable=True, sql="SELECT COUNT(*) FROM d.daily"),
                {},
            ),
        )
        answer = direct.answer_directly(
            "단말 수",
            current,
            client=None,
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert answer.status == "not_answerable" and len(calls) == 1
        from test_query import FakeModel

        from core.query.answer import answer as by_spec

        result = by_spec(
            "단말 수",
            current,
            client=FakeModel(
                {
                    "answerable": True,
                    "measures": [
                        {
                            "table": "d.daily",
                            "aggregation": "count",
                            "label": "count",
                        }
                    ],
                }
            ),
            model_id="fake",
            run_sql=run,
            today=date(2026, 9, 1),
        )
        assert result.status == "not_answerable" and not result.sql and len(calls) == 1
        assert "data." in result.message


def test_an_old_pin_reader_fails_closed_on_new_empty_availability():
    class OldPin(BaseModel):
        latest_partition: dict[str, str] = {}
        newest_date: str | None = None

    from application.questions.pins import TablePin

    empty = TablePin(
        latest_partition=None, availability="empty", availability_as_of=date(2026, 9, 1)
    )
    with pytest.raises(ValidationError):
        OldPin.model_validate_json(empty.model_dump_json())


def test_a_frozen_pin_keeps_the_oldest_day_measured_beside_the_newest(monkeypatch):
    """An evaluation's pins carried a table's newest day only: the oldest, measured in the
    same read, was lost, and a period before the data began was counted as 0. Now it is
    pinned, and a pin kept before it leaves the knowledge's."""
    known = snapshot([table("d.devices", [column("created", "date", "time")])])
    reader = object.__new__(NewestData)
    reader.artifacts = SimpleNamespace(newest_frozen=True, measurement_day=date(2026, 9, 1))
    measured = {"version": 1, "scanned_bytes": 1, "date": "2026-08-31"}
    monkeypatch.setattr(
        reader,
        "_newest",
        lambda *_: {"d.devices": {**measured, "earliest_date": "2024-03-01"}},
    )
    pins = reader.pin("p", known, date(2026, 9, 1))
    assert pins.tables["d.devices"].earliest_date == "2024-03-01"
    current = pinned(known, Pins.model_validate_json(pins.model_dump_json()))
    assert current.table("d.devices").earliest_date == "2024-03-01"
    assert current.table("d.devices").newest_date == "2026-08-31"
    # A pin of before: no oldest day in it; the knowledge's holds.
    older = Pins.model_validate(
        {"today": "2026-09-01", "tables": {"d.devices": {"newest_date": "2026-08-31"}}}
    )
    held = known.model_copy(
        update={
            "tables": [known.table("d.devices").model_copy(update={"earliest_date": "2025-01-01"})]
        }
    )
    assert pinned(held, older).table("d.devices").earliest_date == "2025-01-01"


def test_a_value_probe_reads_through_the_approved_row_rules():
    """An excluded row (test = 'Y') holding the value never decides a pick: the probe's
    SQL carries the rule, passes the runner's own check, and is sent with no proof."""
    import duckdb

    from core.query.value_probe import probing

    known = policy_knowledge()
    for t in known.tables:
        t.partition_bytes = 1000
    db = duckdb.connect()
    db.execute('CREATE SCHEMA "d"')
    db.execute('CREATE TABLE "d"."users" ("uid" VARCHAR, "test" VARCHAR)')
    db.execute("INSERT INTO d.users VALUES ('u-excluded', 'Y'), ('u-kept', 'N')")
    sent = []

    def warehouse(sql):
        sent.append(sql)
        return QueryResult(["held"], [list(r) for r in db.sql(str(sql)).fetchall()], 0)

    probe = probing(known, scoped_runner(known, warehouse))
    assert probe("d.users", "uid", "u-excluded") is False
    assert probe("d.users", "uid", "u-kept") is True
    assert all(type(s).__name__ != "_CompiledSql" for s in sent)
    assert all('"test"' in str(s) for s in sent)


def test_a_kept_probe_answer_is_never_shared_across_row_rules_or_access_scopes():
    """The kept probe answers crossed a candidate of the same version
    with other row rules, and a narrowed view reused the whole data's answer."""
    from core.knowledge.edit import ExclusionSet, apply_changes
    from core.query.firewall import DataScope, visible
    from core.query.value_probe import forget_measured, probing

    before = policy_knowledge()
    for t in before.tables:
        t.partition_bytes = 1000
    after = apply_changes(before, [ExclusionSet(table="d.users", column="test", value=None)])
    assert before.version == after.version
    calls = []

    def warehouse(sql):
        calls.append(str(sql))
        return QueryResult(["held"], [] if "<> 'Y'" in sql else [["1"]], 0)

    forget_measured()
    # The baseline (an excluded row holds it) measured first: the candidate is its own.
    assert probing(before, scoped_runner(before, warehouse))("d.users", "uid", "test") is False
    assert probing(after, scoped_runner(after, warehouse))("d.users", "uid", "test") is True
    assert len(calls) == 2
    # The same knowledge asked again: kept.
    assert probing(before, scoped_runner(before, warehouse))("d.users", "uid", "test") is False
    assert len(calls) == 2

    # A narrowed view never takes the whole data's answer, nor leaves one.
    limited = visible(before, DataScope(denied_columns=frozenset({"d.users.uid"})))
    narrow = visible(before, DataScope(denied_columns=frozenset({"d.sales.amount"})))
    sent = []

    def positive(sql):
        sent.append(str(sql))
        return QueryResult(["held"], [["1"]], 0)

    forget_measured()
    assert probing(before, scoped_runner(before, positive))("d.users", "uid", "u-1") is True
    assert len(sent) == 1
    assert probing(narrow, scoped_runner(narrow, positive))("d.users", "uid", "u-1") is True
    assert len(sent) == 2  # measured for that view, not the whole data's answer
    assert probing(narrow, scoped_runner(narrow, positive))("d.users", "uid", "u-1") is True
    assert len(sent) == 3  # and kept for no one, itself again included
    assert limited._scoped and narrow._scoped and not before._scoped


def test_a_default_of_a_column_kept_from_its_asker_is_read_by_the_compiled_query_alone():
    from test_withheld_defaults import DEVICES, KEPT, PLAIN, devices, read

    from core.query.plan import compile_plan

    scope = DataScope(
        tables=frozenset(t.id for t in KEPT.tables),
        denied_columns=frozenset({f"{DEVICES}.customer_id"}),
    )
    asked, _ = read(KEPT, devices(), PLAIN)
    plan = compile_plan(KEPT, asked, today_is=date(2026, 9, 27))
    ran = []
    runner = SimpleNamespace(
        sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id="s")),
        query_factory=lambda *_, **__: lambda sql: ran.append(sql) or QueryResult(["n"], [], 0),
        scoped_query=None,
    )
    run = ScopedSql.sql_runner(runner, "p", KEPT, scope)
    run(DEVICES, plan.sql, plan.checked_sql)
    assert ran == [plan.sql] and "customer_id" in plan.sql
    # Asked for as their own, the column is refused, and so is SQL that reads it beside the count.
    for sql, checked in (
        (plan.sql, None),
        (plan.sql, plan.sql),
        ("SELECT max(customer_id) FROM dw.devices", None),
    ):
        with pytest.raises(Refused):
            run(DEVICES, sql, checked)
    assert ran == [plan.sql]


def test_a_query_said_without_a_default_still_proves_the_rules_of_its_rows():
    known = policy_knowledge()
    ran = []
    run = scoped_runner(known, lambda sql: ran.append(sql) or QueryResult(["n"], [], 0))
    plain = "SELECT SUM(amount) FROM d.sales"
    # `checked`: the same query without what its asker is not told of. No rule here is that.
    with pytest.raises(Refused, match="policy_missing"):
        run("d.sales", f"{plain} WHERE id = '1'", plain)
    assert ran == []
