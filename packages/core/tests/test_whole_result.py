"""Every row of a cut answer is laid out as its shown rows were (core/query/whole_result.py): the
answers here are made by the product's own paths over a database, their SQL run again, and each
row the engine returns has to give the row the person was shown."""

from datetime import date

import duckdb
import pytest
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    ValueLabel,
)
from core.query.answer import Answer, answer
from core.query.asked_words import READER
from core.query.engines import ReplayEngine
from core.query.key_names import named_keys
from core.query.shown_values import NO_VALUE, shown
from core.query.spec import AskedOutput, Dimension, Measure, QuerySpec
from core.query.whole_result import Named, Unproved, returned_by, shown_columns

TODAY = date(2026, 1, 1)
SALES, STORES = "shop.sales", "shop.stores"


def column(name, kind="varchar", **known):
    return ColumnKnowledge(name=name, type=kind, **known)


KNOWN = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at="2026-01-01T00:00:00Z",
    tables=[
        TableKnowledge(
            id=SALES,
            source_id="s",
            database="shop",
            name="sales",
            role="event",
            columns=[
                column("day", "date", role="time", label="Day"),
                column("store_id", role="identifier", label="Store"),
                column("channel", role="code", label="Channel", code_domain="channels"),
                column(
                    "state",
                    role="code",
                    label="State",
                    value_labels={
                        "P": ValueLabel(meaning="Paid"),
                        "R": ValueLabel(meaning="Returned", display="Sent back"),
                    },
                ),
                column("amount", "decimal(12,3)", role="measure", label="Amount"),
            ],
        ),
        TableKnowledge(
            id=STORES,
            source_id="s",
            database="shop",
            name="stores",
            role="dimension",
            label="Stores",
            key_columns=["store_id"],
            key_verified=True,
            names={"store_id": "store_name"},
            columns=[
                column("store_id", role="identifier", label="Store"),
                column("store_name", role="attribute", label="Store name"),
            ],
        ),
    ],
    joins=[
        JoinKnowledge(
            id="sales-stores",
            child_table=SALES,
            parent_table=STORES,
            pairs=[("store_id", "store_id")],
            cardinality="N:1",
            inner_safe=True,
            parent_unique=True,
        )
    ],
    metrics=[],
    concepts=[],
    code_domains=[
        CodeDomain(
            id="channels",
            table="shop.channels",
            code_column="channel",
            label_column="label",
            values={"W": "Web", "S": "Shop"},
        )
    ],
    analysis_runs=[],
)


@pytest.fixture
def run():
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("CREATE SCHEMA shop")
        db.execute(
            "CREATE TABLE shop.sales(day DATE, store_id VARCHAR, channel VARCHAR, state VARCHAR,"
            " amount DECIMAL(12,3))"
        )
        db.execute("CREATE TABLE shop.stores(store_id VARCHAR, store_name VARCHAR)")
        db.execute("INSERT INTO shop.stores VALUES ('1', 'North'), ('2', 'South')")
        db.execute(
            "INSERT INTO shop.sales VALUES "
            "('2025-01-01', '1', 'W', 'P', 264.475), ('2025-01-01', '2', 'S', 'R', 0.1), "
            "('2025-02-01', '1', 'X', NULL, 0.2), ('2025-02-01', '3', NULL, '', 1000000.125), "
            "('2025-02-02', NULL, 'W', 'Z', 7)"
        )

        def query(_table, sql, *_checked, **_options):
            found = db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in found.description],
                [[None if v is None else str(v) for v in row] for row in found.fetchall()],
                0,
            )

        yield query


def by_spec(run, spec, known=KNOWN, question="sales"):
    made = answer(
        question,
        known,
        engine=ReplayEngine(spec),
        client=None,
        model_id="synthetic",
        run_sql=run,
        today=TODAY,
        check=False,
    )
    assert made.status == "answered" and made.engine == "queryspec", made.message
    return made


def again(run, made, known=KNOWN):
    """The answer's rows laid out from its SQL run again."""
    found = run(None, made.sql)
    assert returned_by(made.sql) == found.columns
    columns = shown_columns(made, known, found.columns)
    return [[c.of(row) for c in columns] for row in found.rows]


def by(column_name, label, table=SALES, **more):
    return Dimension(table=table, column=column_name, label=label, **more)


def total(label="Total", **more):
    return Measure(table=SALES, column="amount", aggregation="sum", label=label, **more)


def asked(*dimensions, measures=None, **more):
    return QuerySpec(
        answerable=True, dimensions=list(dimensions), measures=measures or [total()], **more
    )


@pytest.mark.parametrize("reader", ["ko", "en", "ja"])
def test_a_specs_codes_have_their_names_and_no_value_is_said(run, reader):
    spec = asked(
        by("channel", "Channel"),
        by("state", "State"),
        measures=[total(), Measure(table=SALES, column=None, aggregation="count", label="Sales")],
    )
    token = READER.set(reader)
    try:
        made = by_spec(run, spec)
    finally:
        READER.reset(token)
    assert len(made.columns) == 6  # a name beside each code
    assert again(run, made) == made.rows
    assert {row[0] for row in made.rows} == {"W", "S", "X", NO_VALUE}
    assert {tuple(row[:2]) for row in made.rows} >= {("W", "Web"), ("X", None), (NO_VALUE, None)}
    assert {tuple(row[2:4]) for row in made.rows} >= {("R", "Sent back"), ("Z", None)}


def test_a_joined_name_and_a_share_of_exact_numbers(run):
    average = Measure(table=SALES, column="amount", aggregation="avg", label="Average")
    made = by_spec(run, asked(by("store_id", "Store"), measures=[total(), average]))
    assert made.columns == ["Store", "Store name", "Total", "Average"]
    assert ["1", "North", "264.675", "132.3375"] in made.rows
    assert again(run, made) == made.rows


def test_a_month_and_the_order_the_question_lists_its_columns_in(run):
    spec = asked(
        by("day", "Month", time_grain="month"),
        by("state", "State"),
        outputs=[
            AskedOutput(asked="total", column="Total"),
            AskedOutput(asked="month", column="Month"),
        ],
    )
    made = by_spec(run, spec)
    assert again(run, made) == made.rows


def test_a_columns_new_order_is_read_from_the_sql_it_was_written_into(run):
    known = KNOWN.model_copy(deep=True)
    known.tables[0].columns[3].value_labels = {}
    spec = asked(
        by("state", "State"),
        outputs=[
            AskedOutput(asked="total", column="Total"),
            AskedOutput(asked="state", column="State"),
        ],
    )
    made = by_spec(run, spec, known)
    assert made.columns == ["Total", "State"]
    assert again(run, made, known) == made.rows


def written(run, sql, known=KNOWN, engine="direct"):
    """A later path's answer over `sql`, laid out as those paths lay theirs."""
    found, notes = shown(known, sql, run(None, sql))
    made = Answer(
        question="sales",
        status="answered",
        engine=engine,
        knowledge_version=1,
        sql=sql,
        columns=found.columns,
        column_types=list(found.types),
        rows=found.rows,
        notes=notes,
    )
    return named_keys(known, made, run)


@pytest.mark.parametrize("engine", ["direct", "ontop"])
def test_sql_a_later_path_wrote_is_shown_by_its_own_names(run, engine):
    made = written(
        run,
        'SELECT t.state AS "State", SUM(t.amount) AS "Total" FROM shop.sales t GROUP BY t.state'
        " ORDER BY 2 DESC",
        engine=engine,
    )
    assert made.columns == ["State", "State 이름", "Total"]
    assert again(run, made) == made.rows


def test_rows_of_no_group_are_as_the_engine_returns_them(run):
    made = written(run, "SELECT s.state, s.amount FROM shop.sales s ORDER BY 2")
    assert made.columns == ["state", "amount"] and [None, "0.200"] in made.rows
    assert again(run, made) == made.rows


def test_a_keys_name_is_the_table_of_names_to_read(run):
    made = written(
        run,
        "SELECT t.store_id AS store, COUNT(*) AS n FROM shop.sales t GROUP BY t.store_id "
        "ORDER BY 1",
    )
    assert made.columns == ["store", "Store name", "n"]
    found = run(None, made.sql)
    columns = shown_columns(made, KNOWN, found.columns)
    assert columns[1].named_by == Named(STORES, "store_id", "store_name")
    named = columns[1].naming({"1": "North", "2": "South"})
    columns = [columns[0], named, columns[2]]
    assert [[c.of(row) for c in columns] for row in found.rows] == made.rows
    assert [NO_VALUE, None, "1"] in made.rows and ["3", None, "1"] in made.rows


def test_a_figure_keeps_the_digits_it_was_shown_with():
    unnamed = KNOWN.model_copy(deep=True)
    unnamed.tables[0].columns[3].value_labels = {}

    def laid(figure):
        kept = Answer(
            question="sales",
            status="answered",
            knowledge_version=1,
            spec=asked(by("state", "State")),
            sql='SELECT t0.state AS "d0", CAST(SUM(CAST(t0.amount AS DOUBLE)) AS DOUBLE) AS "m0" '
            "FROM shop.sales AS t0 GROUP BY 1",
            columns=["State", "Total"],
            rows=[["P", figure], ["R", "0.1"], ["Z", None]],
        )
        columns = shown_columns(kept, unnamed, ["d0", "m0"])
        return columns[1].of(["Q", "0.30000000000000004"])

    assert laid("0.3") == "0.3"
    # An answer kept before a double was read back as the decimal it stands for.
    assert laid("0.30000000000000004") == "0.30000000000000004"


def test_a_code_named_otherwise_since_is_not_this_answers_table(run):
    made = by_spec(run, asked(by("state", "State")))
    renamed = KNOWN.model_copy(deep=True)
    renamed.tables[0].columns[3].value_labels["P"] = ValueLabel(meaning="Settled")
    with pytest.raises(Unproved, match="named otherwise"):
        again(run, made, renamed)
    unnamed = KNOWN.model_copy(deep=True)
    unnamed.tables[0].columns[3].value_labels = {}
    with pytest.raises(Unproved):
        again(run, made, unnamed)


@pytest.mark.parametrize(
    "change",
    [
        {"columns": ["State", "State name", "Sum"]},  # a title of no figure
        {"columns": ["State name", "State", "Total"]},
        {"columns": ["State", "State name"]},  # a figure not shown
        {"columns": ["State", "State name", "Total", "Total"]},
        {"spec": None},
    ],
)
def test_columns_that_are_not_certain_are_refused(run, change):
    made = by_spec(run, asked(by("state", "State")))
    other = made.model_copy(update={"column_schema": None, **change})
    with pytest.raises(Unproved):
        shown_columns(other, KNOWN, ["d0", "m0"])


def test_columns_the_sql_returns_and_the_answer_does_not_name_are_refused(run):
    made = by_spec(run, asked(by("state", "State")))
    for returned in (["d0"], ["m0", "d0"], ["d0", "cmpu", "m0"], ["d0", "d1", "m0"], []):
        with pytest.raises(Unproved):
            shown_columns(made, KNOWN, returned)
    # What the plan carries after them, for a note or to tell the rows apart, is no column of it.
    for returned in (["d0", "m0", "cmpu"], ["d0", "m0", "d1"], ["D0", "M0"]):
        assert [c.source for c in shown_columns(made, KNOWN, returned)] == [0, 0, 1]
    plain = written(run, "SELECT s.state, s.amount FROM shop.sales s ORDER BY 2")
    for returned in (["state"], ["state", "amount", "day"], ["amount", "state"]):
        with pytest.raises(Unproved):
            shown_columns(plain, KNOWN, returned)


def test_a_code_shown_without_its_name_is_given_without_it(run):
    unnamed = KNOWN.model_copy(deep=True)
    unnamed.tables[0].columns[3].value_labels = {}
    made = by_spec(run, asked(by("state", "State")), unnamed)
    assert made.columns == ["State", "Total"]
    assert again(run, made) == made.rows


def test_two_columns_of_one_title_are_told_apart_by_their_roles_alone(run):
    # A breakdown titled as the name of the code before it would be.
    made = by_spec(run, asked(by("state", "State"), by("channel", "State name")))
    assert made.columns[:3] == ["State", "State name", "State name"]
    assert again(run, made) == made.rows
    unknown = made.model_copy(update={"column_schema": None})
    with pytest.raises(Unproved, match="one title"):
        again(run, unknown)


@pytest.mark.parametrize(
    ("sql", "names"),
    [
        ('SELECT a AS "d0", b AS "m0" FROM t ORDER BY 2', ["d0", "m0"]),
        ('SELECT * FROM (SELECT a AS "d0" FROM t LIMIT 5) AS x ORDER BY 1', ["d0"]),
        ("SELECT a AS x FROM t UNION ALL SELECT b FROM u", ["x"]),
        ("SELECT * FROM t", None),
        ("SELECT a, COUNT(*) FROM t GROUP BY a", None),
        ("SELECT * FROM (SELECT a FROM t) x JOIN u ON true", None),
        ("SELECT * FROM (SELECT a FROM t) AS x(b)", None),
        ("SELECT FROM", None),
    ],
)
def test_the_names_a_query_returns(sql, names):
    assert returned_by(sql) == names
