"""Analysis confirms physical tables, then registration renames references, then we answer."""

from dataclasses import replace
from datetime import date

from sqlglot import exp, parse_one
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.knowledge.edit import FamilyPartitioned
from core.knowledge.identifier_references import remap_references
from core.knowledge.partitions import confirmed
from core.knowledge.time_partitions import confirm_time_partitions, one_metric_per_family
from core.query.spec import ColumnRef, Measure, Period

from .builders import column, knowledge, metric, read, table
from .model import Case, World
from .runner import database, run_answer, same_table

MONTHS = (5, 6, 7)
IDS = {month: f"ledger.receipts_2026_{month:02}" for month in MONTHS}
# Deliberately not calendar order: the retained family's lead becomes July.
REGISTERED = {IDS[5]: "table_" + "f" * 32, IDS[6]: "table_" + "a" * 32, IDS[7]: "table_" + "1" * 32}


def fixture(june_count):
    counts = {5: 31, 6: june_count, 7: 43}
    tables, metrics, rows = [], [], {}
    for month in MONTHS:
        table_id = IDS[month]
        tables.append(
            table(
                table_id,
                [
                    column("receipt_id", "bigint", "identifier"),
                    column("customer_id", "bigint", "identifier"),
                    column("amount", "double", "measure"),
                    column("occurred_at", "timestamp", "time"),
                    column("channel", "string", "code"),
                ],
                label=f"{month}월 거래",
                key_columns=["receipt_id"],
                key_verified=True,
                rows=counts[month],
                partition_bytes=10_000,
            )
        )
        for kind, aggregation, target in [("count", "count", None), ("amount", "sum", "amount")]:
            metrics.append(
                metric(
                    table_id,
                    kind,
                    "거래 건수" if kind == "count" else "거래 금액",
                    aggregation,
                    target,
                ).model_copy(update={"time_column": "occurred_at"})
            )
        rows[table_id] = [
            (month * 10_000 + i, i % 7, float(month), f"2026-{month:02}-15 12:00:00", "web")
            for i in range(counts[month])
        ]
    initial = knowledge(tables, metrics)
    case = Case(
        "monthly_registration",
        "2026년 6월 거래 건수는?",
        "identifier_registration",
        "Pagila 862a25feb: confirmed family references must move to registered table IDs",
        initial,
        (),
        (),
        "",
        (),
        ("number",),
        today=date(2026, 10, 26),
    )
    world = World(
        "monthly_rows",
        rows,
        ((june_count,),),
        "Different positive counts per month expose a lost or widened family.",
    )
    with database(case, world) as db:

        def run(sql):
            result = db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in result.description],
                [[None if v is None else str(v) for v in r] for r in result.fetchall()],
                0,
            )

        physical, measurements = confirm_time_partitions(
            initial, lambda _cap: run, 10**8, "synthetic"
        )
    assert [r.outcome for r in measurements] == ["confirmed"]
    family = physical.partitioned_families[0]
    edit = FamilyPartitioned(members=family.members, measured=family)
    physical = physical.model_copy(update={"edits": [edit.model_dump(mode="json")]})
    registered = remap_references(physical, REGISTERED)
    return case, world, physical, registered


def reads(sql, snapshot):
    physical = {(t.database, t.name) for t in snapshot.tables}
    return {(t.db, t.name) for t in parse_one(sql, read="trino").find_all(exp.Table)} & physical


def check_registration(june_count):
    case, world, physical, registered = fixture(june_count)
    family = registered.partitioned_families[0]
    expected_ids = set(REGISTERED.values())
    assert set(family.members) == set(family.held) == set(family.ranges) == expected_ids
    assert set(confirmed(registered)) == expected_ids
    original = physical.partitioned_families[0]
    assert family.ranges == {REGISTERED[k]: value for k, value in original.ranges.items()}
    assert family.held == {REGISTERED[k]: value for k, value in original.held.items()}
    saved = registered.edits[0]
    assert set(saved["members"]) == set(saved["measured"]["members"]) == expected_ids
    assert saved["measured"]["ranges"] == family.ranges
    assert saved["measured"]["held"] == family.held
    assert (
        remap_references(registered, {v: k for k, v in REGISTERED.items()}).model_dump()
        == physical.model_dump()
    )

    for snapshot, data in [
        (physical, world),
        (
            registered,
            replace(world, rows={REGISTERED[k]: value for k, value in world.rows.items()}),
        ),
    ]:
        deduped = one_metric_per_family(snapshot)
        assert len(snapshot.metrics) == 6 and len(deduped.metrics) == 2
        periods = (
            (
                "2026년 6월",
                date(2026, 6, 1),
                date(2026, 6, 30),
                june_count,
                june_count * 6,
                {("ledger", "receipts_2026_06")},
            ),
            (
                "2026년",
                date(2026, 1, 1),
                date(2026, 12, 31),
                31 + june_count + 43,
                31 * 5 + june_count * 6 + 43 * 7,
                {("ledger", f"receipts_2026_{month:02}") for month in MONTHS},
            ),
        )
        for quote, start, end, count, amount, expected_reads in periods:
            for aggregation, expected, suffix in [
                ("count", count, "거래 건수는?"),
                ("sum", amount, "거래 금액은?"),
            ]:
                chosen = next(m for m in deduped.metrics if m.aggregation == aggregation)
                reading = read(
                    "family_metric",
                    Measure(metric=chosen.id, label="거래"),
                    period=Period(
                        start=start,
                        end=end,
                        quote=quote,
                        column=ColumnRef(table=chosen.table, column="occurred_at"),
                    ),
                )
                current = replace(
                    case, snapshot=deduped, question=f"{quote} {suffix}", readings=(reading,)
                )
                with database(current, data) as db:
                    expression = "count(*)" if aggregation == "count" else "sum(amount)"
                    union = " UNION ALL ".join(
                        f"SELECT amount FROM {schema}.{name}"
                        for schema, name in sorted(expected_reads)
                    )
                    gold = db.execute(f"SELECT {expression} FROM ({union}) AS receipts").fetchall()
                assert gold == [(expected,)]
                result, executed, _ = run_answer(current, data, reading)
                assert result.status == "answered", (result.message, result.fallthrough)
                assert same_table(result.rows, gold, ("number",))
                assert executed
                # An all-member scan with a date filter may get the number right;
                # check physical reads too, for June and the cross-member year.
                assert set().union(*(reads(sql, deduped) for sql in executed)) == expected_reads
    return {
        "june_count": june_count,
        "metrics_before": 6,
        "metrics_after": 2,
        "id_roundtrip": True,
        "period_pruning": True,
    }
