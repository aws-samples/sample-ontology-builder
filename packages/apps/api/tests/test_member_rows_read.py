"""What a member kept to some rows is answered, over real rows (DuckDB in the warehouse's place).
Whose a job is, is said by its note. The knowledge also holds the relationship of one zone's
notes alone, as the analysis finds one: it says nothing of the jobs of another zone."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from application.knowledge.knowledge_store import publish_version
from application.projects.access import Role
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, JoinKnowledge

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[3] / "core" / "tests"))
from test_questions import answers_in_knowledge_ids, ask, by_tool, connected  # noqa: F401
from trino_duckdb import to_duckdb

UNSAID = {"answerable": False, "reason": "x", "unsupported": "x"}


class RealRows:
    """The source's own tables: J1, J2 and J4 have a note in the east, J3 one in the west and
    J5 none."""

    def __init__(self):
        self.sql = []
        self.limits = []
        self.db = duckdb.connect(config={"threads": 1})
        self.db.execute(
            "CREATE SCHEMA game_dw; CREATE TABLE game_dw.sales_txn AS FROM (VALUES "
            "('J1','a'),('J2','b'),('J3','a'),('J4','a'),('J5','b')) t(job_id, kind);"
            "CREATE TABLE game_dw.user_mst AS FROM (VALUES ('N1','J1','EastZone'),"
            "('N2','J2','EastZone'),('N3','J3','WestZone'),('N4','J4','EastZone')) "
            "t(note_id, job_ref, region)"
        )

    def __call__(self, source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            self.sql.append(sql)
            consume(0)
            found = self.db.cursor().execute(to_duckdb(sql))
            rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
            return QueryResult([c[0] for c in found.description], rows, 0)

        return query


@pytest.fixture
def source_queries():
    return RealRows()


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


@pytest.fixture
def world(app, client, project_id, as_user, model):
    """The two tables and the relationships between them; what is written of a question, and
    every request made to the writer."""

    class World:
        def __init__(self, zones):
            self.asked: list[str] = []
            connected(client, project_id, as_user)
            app.state.projects.add_member(project_id, "vera", Role.VIEWER)
            known = app.state.question_runner.snapshot(project_id)
            named = {t.name: t for t in known.tables}
            self.jobs, self.notes = (
                named[name].model_copy(
                    update={
                        "key_columns": [next(iter(columns))],
                        "key_verified": True,
                        "columns": [
                            ColumnKnowledge(
                                name=c,
                                label=c,
                                type="string",
                                role=role,
                                values=["EastZone", "WestZone"] if c == "region" else [],
                            )
                            for c, role in columns.items()
                        ],
                    }
                )
                for name, columns in (
                    ("sales_txn", {"job_id": "identifier", "kind": "dimension"}),
                    (
                        "user_mst",
                        {"note_id": "identifier", "job_ref": "identifier", "region": "dimension"},
                    ),
                )
            )
            between = f"{self.jobs.id}->{self.notes.id}:job_id"
            joins = [
                JoinKnowledge(
                    id=f"{between}=job_ref|region={zone}" if zone else between,
                    child_table=self.jobs.id,
                    parent_table=self.notes.id,
                    pairs=[("job_id", "job_ref")],
                    parent_conditions=[("region", zone)] if zone else [],
                    cardinality="1:1",
                    coverage=1.0,
                    inner_safe=not zone,
                )
                for zone in zones
            ]
            new = known.model_copy(
                update={
                    "version": known.version + 1,
                    "created_at": datetime.now(UTC),
                    "tables": [self.jobs, self.notes],
                    "joins": joins,
                    "metrics": [],
                    "code_domains": [],
                    "concepts": [],
                    "terms": [],
                    "edits": [],
                }
            )
            state = app.state
            publish_version(
                state.artifacts,
                state.knowledge,
                new,
                origin="test",
                applied="approved",
                replaces=known.version,
            )

        def keep(self, *zones):
            rows = [{"table": self.notes.id, "column": "region", "values": list(zones)}]
            put = client.put(
                f"/projects/{project_id}/members/vera/scope",
                json={"rows": rows if zones else []},
                headers=as_user("alice"),
            )
            assert put.status_code == 200, put.text

        def written(self, spec=UNSAID, sql=UNSAID):
            """What the writer answers from here on, every request to it kept."""
            by_tool(
                model,
                record_query=spec,
                record_sql=sql,
                record_sparql=UNSAID,
                record_review={"ok": True},
                record_term=UNSAID,
            )
            plain, self.asked = model.converse, []

            def converse(**request):
                self.asked.append(json.dumps(request, ensure_ascii=False, default=str))
                return plain(**request)

            model.converse = converse

        def count(self, *columns):
            return {
                "answerable": True,
                "measures": [{"table": self.jobs.id, "aggregation": "count", "label": "건수"}],
                "dimensions": [
                    {"table": t.id, "column": c, "label": c}
                    for t in (self.jobs, self.notes)
                    for c in columns
                    if c in {x.name for x in t.columns}
                ],
            }

    return World


@pytest.mark.parametrize(
    "zones", [("", "WestZone"), ("WestZone", ""), ("EastZone", "WestZone")], ids="+".join
)
def test_a_member_is_answered_from_their_own_rows_whatever_another_zone_s_relationship_says(
    client, project_id, as_user, source_queries, world, zones
):
    here = world(zones)
    here.keep("EastZone")
    vera, seen = as_user("vera"), []

    def shown(question, headers=vera):
        path = f"/projects/{project_id}/questions/{question['id']}"
        one = client.get(path, headers=headers).json()
        assert one["status"] == "answered" and not one.get("withheld"), one
        assert one["answer"]["rows"] == question["answer"]["rows"]
        return one["answer"]["rows"]

    # Counted by the QuerySpec, and job by job.
    here.written(here.count())
    seen.append(ask(client, project_id, vera, "작업 건수").json())
    assert shown(seen[-1]) == [["3"]]
    here.written(here.count("job_id"))
    seen.append(ask(client, project_id, vera, "작업별 건수").json())
    assert {job for job, _ in shown(seen[-1])} == {"J1", "J2", "J4"}
    assert not any("WestZone" in request for request in here.asked)
    # By a column of the note's: which relationship is meant is asked, the one theirs offered.
    here.written(here.count("region"))
    asked = ask(client, project_id, vera, "지역별 작업 건수").json()
    assert asked["status"] == "needs_clarification"
    assert len(asked["answer"]["clarification"]["options"]) == 1
    reply = f"/projects/{project_id}/questions/{asked['id']}/reply"
    seen += [asked, client.post(reply, json={"option": 0}, headers=vera).json()]
    assert shown(seen[-1]) == [["EastZone", "3"]]
    # SQL the model writes itself.
    here.written(sql={"answerable": True, "sql": "SELECT job_id FROM game_dw.sales_txn"})
    seen.append(ask(client, project_id, vera, "작업 목록").json())
    assert {job for (job,) in shown(seen[-1])} == {"J1", "J2", "J4"}
    listed = client.get(f"/projects/{project_id}/questions", headers=vera).json()
    assert "WestZone" not in json.dumps([seen, listed], ensure_ascii=False)

    # The owner's are every job's, before and after.
    here.written(here.count())
    assert shown(
        ask(client, project_id, as_user("alice"), "작업 건수").json(), as_user("alice")
    ) == [["5"]]


def test_the_rows_follow_the_rule_as_it_is_now(client, project_id, as_user, source_queries, world):
    here = world(("", "WestZone"))
    vera = as_user("vera")
    here.written(here.count("job_id"))
    before = None
    for zones, jobs in [
        (("EastZone",), {"J1", "J2", "J4"}),
        (("WestZone",), {"J3"}),
        (("EastZone", "WestZone"), {"J1", "J2", "J3", "J4"}),
        (("NorthZone",), set()),
        (("EastZone",), {"J1", "J2", "J4"}),
        ((), {"J1", "J2", "J3", "J4", "J5"}),
    ]:
        here.keep(*zones)
        if before is not None:
            # The answer made under the rule before is not theirs to read now, unless it keeps more.
            old = client.get(
                f"/projects/{project_id}/questions/{before['id']}", headers=vera
            ).json()
            assert not old.get("answer") or {j for j, _ in old["answer"]["rows"]} <= jobs
        before = ask(client, project_id, vera, "작업별 건수").json()
        assert before["status"] == "answered", before
        assert {job for job, _ in before["answer"]["rows"]} == jobs


def test_a_member_reads_no_job_only_another_zone_s_relationship_leads_to(
    client, project_id, as_user, world
):
    here = world(("WestZone",))
    here.keep("EastZone")
    here.written(here.count("job_id"))
    got = ask(client, project_id, as_user("vera"), "작업별 건수").json()
    assert got["status"] == "answered" and got["answer"]["rows"] == []
