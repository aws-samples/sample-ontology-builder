"""A question back of rows outside the default, settled by the question's other parts
(application/questions/outside_parts.py; a license found within the default in one
region's table was asked back of the other region's, "0건 / 1건").

Synthetic region copies of one licenses table, by hand (customer-a the default):
    EU: LIC-NAME-0002 customer-a (remaining 236), LIC-NAME-0007 customer-b
    US: LIC-NAME-0002 customer-b (remaining 900), LIC-NAME-0007 customer-b
"""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pytest
from mcp_contract.views import answer_view

from application.questions.agent_loop import person_asked
from application.questions.outside_parts import found_values, settled, settled_against
from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.path import Path as AnswerPath

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_default_filter import Writing
from test_query_semantics import column, snapshot, table

DAY = date(2026, 10, 29)
REGIONS = ("eu", "us")
SQL = (
    "SELECT name, remaining FROM dw.licenses_{region} "
    "WHERE name = '{name}' AND customer_id = 'customer-a'"
)


def known():
    columns = [
        column("name", "string", "identifier", label="라이선스 이름"),
        column("customer_id", "string", "identifier", label="고객사"),
        column("remaining", "bigint", "measure", label="잔여 수량"),
    ]
    return snapshot(
        [table(f"dw.licenses_{r}", columns, role="dimension") for r in REGIONS],
        terms=[
            TermKnowledge(
                term="우리 회사",
                meaning="현재 고객",
                refers=[
                    TermRef(table=f"dw.licenses_{r}", column="customer_id", values=["customer-a"])
                    for r in REGIONS
                ],
                default_filter=True,
                source="test",
                added_by="tester",
                added_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        ],
    )


@pytest.fixture
def database():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        rows = {
            "eu": [("LIC-NAME-0002", "customer-a", 236), ("LIC-NAME-0007", "customer-b", 5)],
            "us": [("LIC-NAME-0002", "customer-b", 900), ("LIC-NAME-0007", "customer-b", 7)],
        }
        for region, kept in rows.items():
            db.execute(
                f"CREATE TABLE dw.licenses_{region}(name VARCHAR, customer_id VARCHAR, "
                "remaining BIGINT)"
            )
            db.executemany(f"INSERT INTO dw.licenses_{region} VALUES (?, ?, ?)", kept)
        yield db


def part(database, region, name, response_language=None):
    """One region's part of the question, answered on its own as a split's part is, and
    as the agent reads it (the question's view)."""

    def run_sql(_table, sql, *_checked, **_limits):
        found = database.execute(str(sql))
        return QueryResult(
            [c[0] for c in found.description],
            [[None if v is None else str(v) for v in row] for row in found.fetchall()],
            0,
        )

    model = Writing(SQL.format(region=region, name=name))

    def direct(q, seen, periods):
        return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=DAY)

    given = answer(
        f"{region.upper()} 라이선스 {name}의 잔여 수량",
        known(),
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=DAY,
        later=[AnswerPath("direct", direct)],
        part=True,
        response_language=response_language,
    )
    question = {"id": f"q-{region}", "status": given.status, "answer": given.model_dump()}
    return given, answer_view("p", question)


def test_each_part_alone_asks_where_it_found_nothing(database):
    found, _ = part(database, "eu", "LIC-NAME-0002")
    asked, _ = part(database, "us", "LIC-NAME-0002")
    assert found.status == "answered" and found.rows == [["LIC-NAME-0002", "236"]]
    assert asked.status == "needs_clarification"  # alone, the US part knows no sibling


def test_an_entity_one_region_found_within_the_default_is_answered_not_asked(database):
    _, eu = part(database, "eu", "LIC-NAME-0002")
    _, us = part(database, "us", "LIC-NAME-0002")
    parts = settled([eu, us])
    assert [p["status"] for p in parts] == ["answered", "answered"]
    assert parts[0] == eu and parts[0]["rows"] == [["LIC-NAME-0002", "236"]]
    assert "clarification" not in parts[1] and parts[1]["rows"] == []
    assert "LIC-NAME-0002" in parts[1]["message"] and "다른 부분" in parts[1]["message"]
    # No "0건" beside a part that holds the row: nothing is asked of the split at all.
    assert person_asked({"status": "split", "part_results": parts}) is None


def test_asked_when_no_part_found_it_within_the_default(database):
    _, eu = part(database, "eu", "LIC-NAME-0007")
    _, us = part(database, "us", "LIC-NAME-0007")
    parts = settled([eu, us])
    assert [p["status"] for p in parts] == ["needs_clarification"] * 2
    asked = person_asked({"status": "split", "part_results": parts})
    assert asked is not None and asked["term"] == "LIC-NAME-0007"


def test_what_a_turn_found_settles_a_later_ask(database):
    """Not split: the agent asked each region apart in one turn; the turn keeps the
    values its results found rows by (AgentTurn.found_values), its results gone from
    the calls once in the transcript."""
    _, eu = part(database, "eu", "LIC-NAME-0002")
    _, us = part(database, "us", "LIC-NAME-0002")
    found = found_values([eu])
    assert "LIC-NAME-0002" in found and "customer-a" in found
    settled_us = settled_against(us, found)
    assert settled_us["status"] == "answered" and person_asked(settled_us) is None
    # The default's own value is no value the entity was found by.
    assert settled_against(us, {"customer-a"}) == us
    # A split's answered parts count, as the split's result holds them.
    assert found_values([{"status": "split", "part_results": [eu, us]}]) == found


@pytest.mark.parametrize(
    ("language", "expected"),
    [("en", "another part found it"), ("ja", "別の部分で見つかりました")],
)
def test_source_labels_do_not_change_the_language_of_a_settled_part(database, language, expected):
    _, eu = part(database, "eu", "LIC-NAME-0002", response_language=language)
    _, us = part(database, "us", "LIC-NAME-0002", response_language=language)
    assert "우리 회사" in us["clarification"]["question"]
    result = settled([eu, us])[1]
    assert result["status"] == "answered"
    assert expected in result["message"]
    assert "LIC-NAME-0002" in result["message"]


# The QuerySpec path, the split's parts naming each
# region's table, the license looked up by its name (a column of no identifier role),
# each part's rows a document id, its expiry and the sum of what remains.
NAMED_COLUMNS = [
    column("doc_id", "string", "identifier", label="문서 ID"),
    column("name", "string", "dimension", label="이름"),
    column("customer_id", "string", "identifier", label="고객사"),
    column("end_date", "string", "time", label="만료일"),
    column("remaining", "bigint", "measure", label="잔여 수량"),
]


def named_known():
    ours = known().terms[0]
    refers = [
        TermRef(table=f"dw.named_{r}", column="customer_id", values=["customer-a"]) for r in REGIONS
    ]
    return snapshot(
        [table(f"dw.named_{r}", NAMED_COLUMNS, role="dimension") for r in REGIONS],
        terms=[ours.model_copy(update={"refers": refers})],
    )


@pytest.fixture
def named_database():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        rows = {
            "eu": [
                ("doc-1", "license-name-0002", "customer-a", "2027-09-21", 236),
                ("doc-2", "Acme Pro License", "customer-a", "2027-01-01", 3),
            ],
            "us": [
                ("doc-3", "license-name-0002", "customer-b", "2028-01-01", 900),
                ("doc-4", "Acme Pro License", "customer-b", "2028-02-01", 4),
            ],
        }
        for region, kept in rows.items():
            db.execute(
                f"CREATE TABLE dw.named_{region}(doc_id VARCHAR, name VARCHAR, "
                "customer_id VARCHAR, end_date VARCHAR, remaining BIGINT)"
            )
            db.executemany(f"INSERT INTO dw.named_{region} VALUES (?, ?, ?, ?, ?)", kept)
        yield db


def spec_part(database, region, name):
    from test_query import FakeModel

    from core.query.spec import Condition, Dimension, Measure, QuerySpec

    t = f"dw.named_{region}"
    spec = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=t, column="doc_id", label="문서 ID"),
            Dimension(table=t, column="end_date", label="만료일"),
        ],
        measures=[Measure(table=t, aggregation="sum", column="remaining", label="잔여 수량")],
        filters=[Condition(table=t, column="name", op="=", value=name)],
    )

    def run_sql(_table, sql, *_checked, **_limits):
        from trino_duckdb import to_duckdb

        found = database.execute(to_duckdb(str(sql)))
        return QueryResult(
            [c[0] for c in found.description],
            [[None if v is None else str(v) for v in row] for row in found.fetchall()],
            0,
        )

    question = (
        f"라이선스 {region.upper()}(named_{region})에서 이름이 {name}인 라이선스의 "
        "잔여 수량과 만료일"
    )
    given = answer(
        question,
        named_known(),
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=DAY,
        part=True,
    )
    view = {"id": f"q-{region}", "status": given.status, "answer": given.model_dump()}
    return given, answer_view("p", view)


@pytest.mark.parametrize("name", ["license-name-0002", "Acme Pro License"])
def test_a_split_by_region_copies_answers_what_one_region_found(named_database, name):
    found, eu = spec_part(named_database, "eu", name)
    alone, us = spec_part(named_database, "us", name)
    assert found.status == "answered" and found.engine == "queryspec", found.message
    if name == "license-name-0002":
        # A lookup: the US part reads the EU copy within the default and says it holds
        # it, its own nothing kept, nothing asked.
        assert alone.status == "answered" and alone.rows == [], alone.message
        said = next(n for n in alone.notes if n.code == "scope.lookup_found_in_copy")
        assert name in said.text and "named_eu" in said.text
    else:
        # A name of words is no lookup: the part asks, the whole question its word.
        assert alone.status == "needs_clarification", alone.message
        word = alone.clarification.term
        assert name in word and word != name
    parts = settled([eu, us])
    assert [p["status"] for p in parts] == ["answered", "answered"]
    assert person_asked({"status": "split", "part_results": parts}) is None


def lookup(database, region, name, *, part=False, sql=False):
    """One question looking `name` up in one region's copy, not split (the US copy read
    alone), by the QuerySpec path or (`sql`) a later path's SQL."""
    from test_query import FakeModel
    from trino_duckdb import to_duckdb

    from core.query.spec import Condition, Dimension, Measure, QuerySpec

    t = f"dw.named_{region}"
    spec = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=t, column="doc_id", label="문서 ID"),
            Dimension(table=t, column="end_date", label="만료일"),
        ],
        measures=[Measure(table=t, aggregation="sum", column="remaining", label="잔여 수량")],
        filters=[Condition(table=t, column="name", op="=", value=name)],
    )
    ran = []

    def run_sql(_table, sql_, *_checked, **_limits):
        ran.append(str(sql_))
        found = database.execute(to_duckdb(str(sql_)))
        return QueryResult(
            [c[0] for c in found.description],
            [[None if v is None else str(v) for v in row] for row in found.fetchall()],
            0,
        )

    question = f"라이선스 {region.upper()}(named_{region})의 {name} 잔여 수량과 만료일"
    if sql:
        written = (
            f"SELECT doc_id, end_date, remaining FROM dw.named_{region} "
            f"WHERE name = '{name}' AND customer_id = 'customer-a'"
        )
        model = Writing(written)

        def direct(q, seen, periods):
            return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=DAY)

        given = answer(
            question, named_known(), client=model, model_id="m", run_sql=run_sql, today=DAY,
            later=[AnswerPath("direct", direct)], part=part,
        )  # fmt: skip
    else:
        given = answer(
            question, named_known(), client=FakeModel(spec.model_dump(mode="json")),
            model_id="m", run_sql=run_sql, today=DAY, part=part,
        )  # fmt: skip
    return given, ran


@pytest.mark.parametrize("sql", [False, True], ids=["queryspec", "direct"])
def test_a_lookup_of_one_copy_answers_from_the_copy_holding_it_within_the_default(
    named_database, sql
):
    given, ran = lookup(named_database, "us", "license-name-0002", sql=sql)
    assert given.status == "answered", (given.message, given.fallthrough)
    assert given.clarification is None
    # The EU copy's row, read with the same conditions and the default held there.
    assert given.rows[0][0] == "doc-1" and given.rows[0][-1] == "236"
    assert "named_eu" in given.sql and "customer-a" in given.sql
    said = next(n for n in given.notes if n.code == "scope.lookup_in_copy")
    assert "license-name-0002" in said.text
    # Never counted without the default: no question of every customer's rows.
    assert all("customer-a" in q for q in ran)


def test_several_copies_holding_it_are_asked_which(named_database):
    named_database.execute(
        "INSERT INTO dw.named_us VALUES ('doc-5', 'license-name-0002', 'customer-a', "
        "'2029-01-01', 10)"
    )
    named_database.execute("CREATE TABLE dw.named_kr AS SELECT * FROM dw.named_eu WHERE false")
    # Two copies of three: the question read neither holding it (its own is empty).
    named_database.execute("DELETE FROM dw.named_us WHERE customer_id = 'customer-a'")
    named_database.execute(
        "INSERT INTO dw.named_kr VALUES ('doc-6', 'license-name-0002', 'customer-a', "
        "'2029-02-01', 11)"
    )
    from core.query.answer import answer as answered

    known = named_known()
    kr = known.tables[0].model_copy(update={"id": "dw.named_kr", "name": "named_kr"})
    ours = known.terms[0]
    refers = [
        *ours.refers,
        TermRef(table="dw.named_kr", column="customer_id", values=["customer-a"]),
    ]
    known = known.model_copy(
        update={
            "tables": [*known.tables, kr],
            "terms": [ours.model_copy(update={"refers": refers})],
        }
    )
    from test_query import FakeModel
    from trino_duckdb import to_duckdb

    from core.query.spec import Condition, Dimension, QuerySpec, RecordSource

    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table="dw.named_us"),
        dimensions=[Dimension(table="dw.named_us", column="doc_id", label="문서 ID")],
        filters=[Condition(table="dw.named_us", column="name", op="=", value="license-name-0002")],
    )

    def run_sql(_table, sql_, *_checked, **_limits):
        found = named_database.execute(to_duckdb(str(sql_)))
        return QueryResult(
            [c[0] for c in found.description],
            [[None if v is None else str(v) for v in row] for row in found.fetchall()],
            0,
        )

    model = FakeModel(spec.model_dump(mode="json"))
    question = "라이선스 US(named_us)의 license-name-0002 문서"
    given = answered(question, known, client=model, model_id="m", run_sql=run_sql, today=DAY)
    assert given.status == "needs_clarification", given.message
    tables = {r.table for o in given.clarification.options for r in o.refers}
    assert tables == {"dw.named_eu", "dw.named_kr"}


def test_found_in_no_copy_within_the_default_is_asked_as_before(named_database):
    named_database.execute("UPDATE dw.named_eu SET customer_id = 'customer-b'")
    given, _ = lookup(named_database, "us", "license-name-0002")
    assert given.status == "needs_clarification"
    ours, every = given.clarification.options
    assert ours.description.endswith("0건") and every.description.endswith("1건")


def test_a_copy_whose_metric_of_the_figure_is_named_otherwise_is_read_too(named_database):
    """The US copy's sum of what remains was remaining_quantity_total, the EU
    copy's remaining_quantity; the figure read as its metric computes it in the copy."""
    from test_query import FakeModel
    from trino_duckdb import to_duckdb

    from core.knowledge.model import MetricKnowledge
    from core.query.spec import Condition, Dimension, Measure, QuerySpec

    def summed(region, name):
        return MetricKnowledge(
            id=f"m-{region}", name=name, label="잔여 수량", table=f"dw.named_{region}",
            aggregation="sum", target_column="remaining", filters=[], time_column=None,
        )  # fmt: skip

    known = named_known().model_copy(
        update={"metrics": [summed("us", "remaining_total"), summed("eu", "remaining")]}
    )
    us = "dw.named_us"
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=us, column="doc_id", label="문서 ID")],
        measures=[Measure(metric="m-us", label="잔여 수량")],
        filters=[Condition(table=us, column="name", op="=", value="license-name-0002")],
    )

    def run_sql(_table, sql_, *_checked, **_limits):
        found = named_database.execute(to_duckdb(str(sql_)))
        return QueryResult(
            [c[0] for c in found.description],
            [[None if v is None else str(v) for v in row] for row in found.fetchall()],
            0,
        )

    model = FakeModel(spec.model_dump(mode="json"))
    question = "라이선스 US(named_us)의 license-name-0002 잔여 수량"
    given = answer(question, known, client=model, model_id="m", run_sql=run_sql, today=DAY)
    assert given.status == "answered", (given.message, given.fallthrough)
    assert given.rows == [["doc-1", "236"]] and "named_eu" in given.sql


def test_a_part_whose_sql_is_shown_cut_short_reads_no_value_and_ends_nothing():
    """What an agent is shown of a long SQL stops where it is cut, here within a text: the turn
    that had every figure ended with no answer (2026-12-31)."""
    long = {"status": "answered", "rows": [["9"]], "sql_truncated": True}
    parts = [
        long | {"sql": "SELECT count(*) FROM t WHERE code = 'LIC-0017' AND kind = 'Hi"},
        {"status": "answered", "rows": [["1"]], "sql": "SELECT 1 FROM t WHERE code = 'LIC-0042'"},
    ]
    assert found_values(parts) == {"LIC-0042"}
    assert settled(parts) == parts
