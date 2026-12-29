"""A person kept to one zone's rows, where the knowledge holds a relationship of another zone's
alone beside the one that says whose a job is: whichever path writes the SQL, it runs over the
same jobs (ScopedSql), read here from real rows."""

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from application.questions.paths import sparql_path
from application.questions.scoped_sql import ScopedSql
from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.engines import ReplayEngine
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.row_scope import RowScope
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_default_filter import Writing
from test_query_semantics import column, join, snapshot, table
from trino_duckdb import to_duckdb

DAY = date(2026, 12, 29)
JOB, NOTE = "ops.job", "ops.note"
QUESTION = "Which jobs are there?"
SQL = f"SELECT job_id, COUNT(*) AS jobs FROM {JOB} GROUP BY job_id"


def _of(zone=""):
    """The note of a job, or its note in one zone."""
    held = {"parent_conditions": [("zone", zone)] if zone else [], "id": f"note {zone}"}
    return join(JOB, NOTE, ("job_id", "job_id")).model_copy(update=held)


def known(*zones):
    return snapshot(
        [
            table(JOB, [column("job_id", "string", "identifier")], key_columns=["job_id"]),
            table(
                NOTE,
                [
                    column("note_id", "string", "identifier"),
                    column("job_id", "string", "identifier"),
                    column("zone", "string", "dimension", values=["East", "West"]),
                ],
                role="dimension",
                key_columns=["note_id"],
            ),
        ],
        [_of(zone) for zone in zones],
    )


def kept_to(*zones):
    return DataScope(rows=(RowScope(table=NOTE, column="zone", values=frozenset(zones)),))


@pytest.fixture
def runner():
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("CREATE SCHEMA ops")
        db.execute(
            "CREATE TABLE ops.job AS FROM (VALUES ('J1'),('J2'),('J3'),('J4'),('J5')) t(job_id)"
        )
        db.execute(
            "CREATE TABLE ops.note AS FROM (VALUES ('N1','J1','East'),('N2','J2','East'),"
            "('N3','J3','West'),('N4','J4','East')) t(note_id, job_id, zone)"
        )

        def execute(sql):
            result = db.execute(to_duckdb(sql))
            rows = [[None if v is None else str(v) for v in row] for row in result.fetchall()]
            return QueryResult([c[0] for c in result.description], rows, 0)

        made = ScopedSql()
        made.sources = SimpleNamespace(get=lambda _, source: SimpleNamespace(id=source))
        made.scoped_query = None
        made.query_factory = lambda *_, **__: execute
        yield made


def by_queryspec(runner, seen, scope):
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [{"table": JOB, "aggregation": "count", "label": "jobs"}],
            "dimensions": [{"table": JOB, "column": "job_id", "label": "job"}],
        }
    )
    return answer(
        QUESTION,
        seen,
        client=None,
        model_id="offline",
        run_sql=runner.sql_runner("p", seen, scope),
        engine=ReplayEngine(spec),
        today=DAY,
        split=False,
        check=False,
        later=(),
    )


def by_ontop(runner, seen, scope):
    written = {"answerable": True, "sparql": "SELECT ?job WHERE { ?job a <urn:test:job> }"}
    said = {"message": {"content": [{"toolUse": {"input": written}}]}}
    model = SimpleNamespace(
        converse=lambda **_: {"output": said, "usage": {"inputTokens": 1, "outputTokens": 1}}
    )
    return sparql_path(
        project_id="p",
        client=model,
        model_id="offline",
        today=DAY,
        translate=lambda *_: {"sql": SQL},
        run_sql=runner.later_runner("p", scope),
    )(QUESTION, seen)


def by_the_model_s_sql(runner, seen, scope):
    return answer_directly(
        QUESTION,
        seen,
        client=Writing(SQL),
        model_id="offline",
        run_sql=runner.later_runner("p", scope)(seen),
        today=DAY,
    )


@pytest.mark.parametrize("path", [by_queryspec, by_ontop, by_the_model_s_sql])
@pytest.mark.parametrize("held", [("",), ("", "West"), ("West", ""), ("East", "West")])
def test_every_path_reads_the_person_s_own_jobs(runner, path, held):
    """J3's note is of the west and J5 has none: neither is the east's, whatever else is known."""
    whole = known(*held)
    for zones, jobs in [(("East",), ["J1", "J2", "J4"]), (("West",), ["J3"])]:
        scope = kept_to(*zones)
        got = path(runner, visible(whole, scope), scope)
        assert got.status == "answered", got.message
        assert sorted(got.rows) == [[job, "1"] for job in jobs]
    everyone = path(runner, whole, EVERYTHING)
    assert sorted(everyone.rows) == [[f"J{n}", "1"] for n in range(1, 6)]


@pytest.mark.parametrize("path", [by_queryspec, by_ontop, by_the_model_s_sql])
def test_no_path_reads_a_job_that_only_another_zone_s_relationship_leads_to(runner, path):
    scope = kept_to("East")
    got = path(runner, visible(known("West"), scope), scope)
    assert got.rows == []
