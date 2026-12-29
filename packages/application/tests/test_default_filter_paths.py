"""Every SQL path enforces a declared default before reading other customers' rows."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
import sqlglot

from application.questions.paths import sparql_path
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.firewall import DataScope, visible
from core.query.notes import note
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer
from core.query.spec import StatedScope
from core.query.stated_scopes import reading

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_default_filter import Writing
from test_query_semantics import column, snapshot, table

DAY = date(2026, 10, 27)
TABLE = "dw.licenses"
SQL = "SELECT SUM(remaining) AS total FROM dw.licenses WHERE name = 'shared-license'"
HELD = SQL + " AND customer_id = 'customer-a'"
QUESTION = "shared-license 라이선스의 잔여 수량"


def known():
    return snapshot(
        [
            table(
                TABLE,
                [
                    column("id", "string", "identifier"),
                    column("customer_id", "string", "identifier", label="고객사"),
                    column("name", "string", "dimension"),
                    column("remaining", "bigint", "measure"),
                ],
            )
        ],
        terms=[
            TermKnowledge(
                term="우리 회사",
                meaning="현재 고객",
                refers=[TermRef(table=TABLE, column="customer_id", values=["customer-a"])],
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
        db.execute(
            "CREATE TABLE dw.licenses("
            "id VARCHAR, customer_id VARCHAR, name VARCHAR, remaining BIGINT)"
        )
        db.executemany(
            "INSERT INTO dw.licenses VALUES (?, ?, ?, ?)",
            [
                ("one", "customer-a", "shared-license", 236),
                ("two", "customer-b", "shared-license", 1428),
            ],
        )
        yield db


def runner(database, ran):
    def run(_table, sql, *_checked):
        ran.append(sql)
        result = database.execute(sql)
        return QueryResult(
            [c[0] for c in result.description],
            [[None if v is None else str(v) for v in row] for row in result.fetchall()],
            0,
        )

    return run


class Relating:
    """A model that writes one SPARQL question of the amounts left."""

    def converse(self, **_):
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "answerable": True,
                                    "sparql": (
                                        "SELECT (SUM(?v) AS ?total) WHERE { "
                                        "?r <urn:test:remaining> ?v }"
                                    ),
                                }
                            }
                        }
                    ]
                }
            },
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def ontop(sql, run_sql):
    return sparql_path(
        project_id="p",
        client=Relating(),
        model_id="test",
        today=DAY,
        translate=lambda *_: {"sql": sql},
        run_sql=lambda _: run_sql,
    )


def test_ontop_missing_default_never_reaches_database(database):
    ran = []
    result = ontop(SQL, runner(database, ran))(QUESTION, known())
    assert result.status == "not_answerable"
    assert result.failure_code == "scope.default_filter_unapplied"
    assert result.rows == [] and ran == []


@pytest.mark.parametrize("path", ["ontop", "direct"])
def test_each_path_only_counts_the_requested_customer(database, path):
    ran = []
    run_sql = runner(database, ran)
    if path == "ontop":
        result = ontop(HELD, run_sql)(QUESTION, known())
    else:
        result = answer_directly(
            QUESTION,
            known(),
            client=Writing(SQL, HELD),
            model_id="test",
            run_sql=run_sql,
            today=DAY,
        )
    assert result.status == "answered", result.message
    assert result.rows == [["236"]]
    assert len(ran) == 1 and "customer-a" in ran[0]


def unread():
    """What one who may not read the document that says the default sees."""
    [said] = known().terms
    terms = [said.model_copy(update={"source": "document:policy#1"})]
    return visible(
        known().model_copy(update={"terms": terms}), DataScope(tables=frozenset({TABLE}))
    )


@pytest.mark.parametrize("path", ["ontop", "direct"])
def test_one_its_asker_may_not_read_is_in_what_runs_and_in_nothing_said(database, path):
    ran = []
    run_sql = runner(database, ran)
    if path == "ontop":
        result = ontop(SQL, run_sql)(QUESTION, unread())
    else:
        client, more = Writing(SQL), {"model_id": "test", "run_sql": run_sql, "today": DAY}
        result = answer_directly(QUESTION, unread(), client=client, **more)
    assert result.status == "answered", result.message
    assert result.rows == [["236"]] and ran == [result.ran]
    assert "'customer-a'" in result.ran and "customer-a" not in result.model_dump_json()
    # Asked of every customer, it is none's: what runs is what is shown.
    with reading([StatedScope(reading="every", of="고객사", quote="전체 고객사")]):
        wider = ontop(SQL, run_sql)("전체 고객사 " + QUESTION, unread())
    assert wider.rows == [["1664"]] and wider._ran == "" and wider.ran == wider.sql


@pytest.mark.parametrize("path", ["ontop", "direct"])
@pytest.mark.parametrize("default", [True, False])
def test_what_ran_reaches_the_answer_through_the_runner_and_is_said_only_where_it_is_of_a_default(
    database, path, default
):
    """The runner shows a later path's SQL with the cap it ran under: what ran keeps its own."""
    scope, ran = DataScope(tables=frozenset({TABLE})), []
    view = unread()
    if not default:
        [term] = known().terms
        plain = term.model_copy(update={"source": "document:policy#1", "default_filter": False})
        view = visible(known().model_copy(update={"terms": [plain]}), scope)
    client, run_sql = Writing(SQL), runner(database, ran)
    questions = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id="s")),
        verified=SimpleNamespace(list=lambda *_: []),
        model_id="test",
        model_client=lambda: Relating() if path == "ontop" else client,
        query_factory=lambda *_, **__: lambda sql: run_sql(TABLE, sql),
        direct=path == "direct",
        translate=(lambda *_: {"sql": SQL}) if path == "ontop" else None,
        review=False,
        operational=False,
    )
    got = answer(
        QUESTION,
        view,
        client=client,
        model_id="test",
        run_sql=questions.sql_runner("p", view, scope),
        today=DAY,
        later=questions.later("p", scope, today=DAY),
        check=False,
    )
    assert (got.status, got.engine) == ("answered", path), got.message
    assert got.rows == [["236" if default else "1664"]]
    noted = [n.code for n in got.notes if n.code.startswith("scope.default")]
    assert noted == (["scope.default_withheld"] if default else [])
    assert "customer-a" not in got.model_dump_json() and got.sql.endswith("LIMIT 1001")
    assert ("'customer-a'" in got.ran) is default and got.ran.endswith("LIMIT 1001")
    assert [sqlglot.parse_one(q) for q in ran] == [sqlglot.parse_one(got.ran)]


def test_ontop_sql_it_cannot_be_added_to_never_reaches_the_database(database):
    ran = []
    sampled = SQL.replace("dw.licenses", "dw.licenses TABLESAMPLE BERNOULLI (50)")
    result = ontop(sampled, runner(database, ran))(QUESTION, unread())
    assert result.status == "not_answerable" and result.rows == [] and ran == []
    assert result.failure_code == "scope.default_filter_unapplied"
    assert result.message == note("scope.default_withheld_unreached").text


@pytest.mark.parametrize("path", ["ontop", "direct"])
def test_explicit_all_customers_still_allows_the_wider_total(database, path):
    ran = []
    run_sql = runner(database, ran)
    question = "전체 고객사 shared-license 라이선스의 잔여 수량"
    # The intent read the question as asking every customer (stated_scopes): the paths
    # after it read it so too.
    every = StatedScope(reading="every", of="고객사", quote="전체 고객사")
    with reading([every]):
        if path == "ontop":
            result = ontop(SQL, run_sql)(question, known())
        else:
            result = answer_directly(
                question,
                known(),
                client=Writing(SQL),
                model_id="test",
                run_sql=run_sql,
                today=DAY,
            )
    assert result.status == "answered", result.message
    assert result.rows == [["1664"]]


def test_empty_customer_result_cannot_fall_back_to_another_customers_total(database):
    database.execute("DELETE FROM dw.licenses WHERE customer_id = 'customer-a'")
    # Both statements run against the same tiny database. The 1428 is demonstrably
    # another customer's data; an empty scoped aggregate must never resurrect it.
    run_sql = runner(database, [])
    loose = run_sql(TABLE, SQL)
    scoped = run_sql(TABLE, HELD)
    assert loose.rows == [["1428"]] and scoped.rows == [[None]]
    paths = [
        AnswerPath(
            "ontop",
            lambda *_: PathAnswer(
                status="answered", sql=SQL, columns=loose.columns, rows=loose.rows
            ),
        ),
        AnswerPath(
            "direct",
            lambda *_: PathAnswer(
                status="answered", sql=HELD, columns=scoped.columns, rows=scoped.rows
            ),
        ),
    ]
    result = answer(
        QUESTION,
        known(),
        client=Writing(),
        model_id="test",
        today=DAY,
        run_sql=run_sql,
        later=paths,
    )
    # The direct path held the default and found nothing: never the other customer's
    # 1428 as the answer, but asked back with what each reading counts.
    assert result.status == "needs_clarification" and result.rows == []
    ours, every = result.clarification.options
    assert "customer-a" in ours.label and every.description.endswith("1428")
    assert [f.kind for f in result.fallthrough][-1] == "scope.default_filter_outside"
