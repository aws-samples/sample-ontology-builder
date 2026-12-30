"""A publish has the columns their names leave unsaid read once for what they refer to, and
joins them as the link stage measured them (core.knowledge.reference_readings). The source is
a small company's parcels and warehouses in DuckDB, its whole analysis run but for the model.
"""

import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from application.analysis import analysis, table_inputs
from application.analysis.analysis import Pipeline
from application.analysis.analysis_store import (
    AnalysisRun,
    InMemoryAnalysisRepository,
    references_key,
    save_profile,
)
from application.analysis.round_reads import ROUND_RESERVE_S, RoundPaused
from application.artifacts import ArtifactNotFound, InMemoryArtifactStore
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, load_snapshot
from application.projects.source_store import CaptureSummary, InMemorySourceRepository, Source
from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import LOW_CARDINALITY_PARENT
from core.analysis.profile import PartitionPin
from core.knowledge.reference_readings import read_references
from core.query.subjects import names_another
from core.sources.athena_glue import AthenaGlueConfig
from core.sources.catalog import Catalog, Column, Table

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
import linkbench

NOW = datetime(2026, 12, 26, tzinfo=UTC)
SENT_BACK = "Code of the depot the parcel was sent back to."
MEANT = {
    "site": {
        "site_cd": ("identifier", "Warehouse code", "Code of the warehouse."),
        "site_nm": ("attribute", "Warehouse name", "Name of the warehouse."),
    },
    "parcel": {
        "parcel_no": ("identifier", "Parcel number", "Number of the parcel."),
        "back_to": ("code", "Sent back to", SENT_BACK),
        "sup_loc": ("code", "Supplier's site", "Code of the supplier's own site it came from."),
    },
}


@pytest.fixture(scope="module")
def lake():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.site AS SELECT printf('W%02d', i) site_cd, 'Depot ' || i site_nm "
        "FROM range(1, 13) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.parcel AS SELECT 7000 + i * 3 AS parcel_no, "
        "CASE WHEN i % 5 = 0 THEN NULL ELSE printf('W%02d', 1 + hash(i) % 12) END back_to, "
        "printf('W%02d', 1 + hash(i * 7) % 12) sup_loc FROM range(0, 900) t(i)"
    )
    return db, linkbench.profiles(db)


class Reader:
    """The model asked what the columns refer to, each reading `says`: the words copied and
    the table, by the column's name (nothing said of it: no item)."""

    def __init__(self, says=None):
        self.says, self.asked = {"back_to": (SENT_BACK, "T0")} if says is None else says, 0

    def __call__(self, snapshot):
        self.asked += 1
        return read_references(snapshot, self, "global.anthropic.claude-sonnet-5-5")

    def converse(self, **request):
        if self.says == "away":
            raise RuntimeError("the model is away")
        columns = json.loads(request["messages"][0]["content"][0]["text"])["columns"]
        items = [
            {"id": c["id"], "words": words, "holds": "a depot", "table": of}
            for c in columns
            for words, of in [self.says.get(c["column"]["name"], ("", ""))]
        ]
        call = {"name": "record_references", "input": {"references": items}}
        return {
            "output": {"message": {"content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 10, "outputTokens": 2},
        }


def meant(table, profile, relationships, neighbours, *, language="ko", held=()):
    return InterpretationResult(
        database=table.database, table=table.name, status="interpreted",
        interpretation=TableInterpretation(
            label={"site": "Warehouse", "parcel": "Parcel"}[table.name],
            description=f"Each {table.name}, one a row.",
            role="dimension" if table.name == "site" else "event",
            grain=f"a {table.name}", grain_columns=[table.columns[0].name], concepts=[],
            columns=[
                ColumnMeaning(column=c, role=role, label=label, description=said)
                for c, (role, label, said) in MEANT[table.name].items()
            ],
        ),
    )  # fmt: skip


class Company:
    """Its analyses, published one over the other."""

    def __init__(self, lake):
        self.db, self.profiles = lake
        self.artifacts, self.sql = InMemoryArtifactStore(), []
        self.knowledge, self.runs = InMemoryKnowledgeRepository(), InMemoryAnalysisRepository()
        self.sources, self.identifiers = InMemorySourceRepository(), InMemoryIdentifierRepository()
        catalog = Catalog(
            captured_at=NOW, databases=["tpch"],
            tables=[
                Table(database="tpch", name=p.table, location=f"s3://lake/{p.table}/",
                      columns=[Column(name=c.name, type=c.type) for c in p.columns])
                for p in self.profiles
            ],
        )  # fmt: skip
        self.artifacts.put_json("catalog", catalog.model_dump_json())
        config = AthenaGlueConfig(
            role_arn="arn:aws:iam::123456789012:role/R", region="ap-northeast-2",
            databases=["tpch"], output_location="s3://results/",
        )  # fmt: skip
        self.sources.put(
            Source(
                id="source", project_id="p", kind="athena_glue", name="DW", config=config,
                created_at=NOW, updated_at=NOW,
                capture=CaptureSummary(captured_at=NOW, table_count=2, catalog_key="catalog"),
            )
        )  # fmt: skip

    def querying(self, source, consume, max_scanned_bytes=None, *, stop=None):
        asked = linkbench.querier(self.db)

        def query(sql):
            self.sql.append(sql)
            return asked(sql)

        return query

    def analysed(self, name, reader):
        """A run with everything before its publish done, and its pipeline."""
        run = AnalysisRun(
            id=name, project_id="p", source_id="source", catalog_key="catalog",
            status="running", stage="profile", budget_bytes=10**12, table_count=2, started_at=NOW,
        )  # fmt: skip
        self.runs.put(run)
        pipeline = Pipeline(
            self.runs, self.sources, self.artifacts, profile_fn=lambda *_: None,
            query_factory=self.querying, interpret_fn=meant, references_fn=reader,
            knowledge=self.knowledge, identifiers=self.identifiers,
            languages=lambda _: ("en",),
        )  # fmt: skip
        ids = {"project_id": "p", "run_id": name}
        for profile in self.profiles:
            save_profile(self.artifacts, run, profile)
        pipeline.link(ids)
        for profile in self.profiles:
            pipeline.interpret({**ids, "database": "tpch", "table": profile.table})
        return pipeline, run

    def newest(self):
        """The last version made (of a second analysis, a candidate where it means another
        thing), its status and what it holds."""
        version = max(self.knowledge.list("p"), key=lambda v: v.version)
        return version.status, *of_parcels(load_snapshot(self.artifacts, version))


def of_parcels(snapshot):
    """Each join of the parcels' and each pair kept to confirm, by their columns."""
    names = {t.id: t.name for t in snapshot.tables}
    joins = {
        (names[j.child_table], j.pairs[0], names[j.parent_table]): j for j in snapshot.joins
    }  # fmt: skip
    pairs = {(p.column, p.other_column): p.reason for p in snapshot.unconfirmed_pairs}
    return joins, pairs


BACK = ("parcel", ("back_to", "site_cd"), "site")
BOTH = {("back_to", "site_cd"), ("sup_loc", "site_cd")}


def test_a_publish_joins_what_a_column_was_read_to_refer_to_as_it_was_measured(lake, monkeypatch):
    spent = []
    monkeypatch.setattr(
        analysis.cost_metrics, "spent", lambda *args, **more: spent.append((args, more))
    )
    company, reader = Company(lake), Reader()
    pipeline, run = company.analysed("first", reader)
    spent.clear()
    said = pipeline.publish({"project_id": "p", "run_id": run.id})

    assert (said["continue"], reader.asked) == (False, 1)
    status, joins, pairs = company.newest()
    assert (status, joins.keys()) == ("published", {BACK})
    # Four in five name one, and every one of these is found.
    assert (joins[BACK].coverage, joins[BACK].cardinality) == (0.8, "N:1")
    assert joins[BACK].by_reading and joins[BACK].parent_unique
    assert pairs == {("sup_loc", "site_cd"): LOW_CARDINALITY_PARENT}
    # What was read is the run's, with its words, and what it took is told once.
    kept = json.loads(company.artifacts.get_json(references_key(run)))
    assert [(r["column"], r["said"]) for r in kept["readings"]] == [("back_to", SENT_BACK)]
    [((tokens, model), more)] = spent
    assert (tokens["input"], tokens["output"], model, more) == (
        20, 4, "global.anthropic.claude-sonnet-5-5", {"engine": "analysis"},
    )  # fmt: skip


def test_the_interpreter_is_told_of_the_columns_that_hold_another_table_s_keys(lake, monkeypatch):
    """Of the table they are a column of, and of no other: the other's request is as it was."""
    told, interpreting = {}, meant

    def recording(table, *given, language, held=()):
        told[table.name] = [(h.column, h.table, h.key) for h in held]
        return interpreting(table, *given, language=language, held=held)

    monkeypatch.setitem(globals(), "meant", recording)
    Company(lake).analysed("first", Reader())
    depots = [("back_to", "tpch.site", "site_cd"), ("sup_loc", "tpch.site", "site_cd")]
    assert {name: sorted(held) for name, held in told.items()} == {"parcel": depots, "site": []}
    # Where what columns refer to is not read, neither is what they are named for.
    Company(lake).analysed("first", None)
    assert told == {"parcel": [], "site": []}


@pytest.fixture(scope="module")
def sent_again():
    """Parcels, one in seventeen sent again under a number of its own beside the first's."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.site AS SELECT printf('W%02d', i) site_cd, 'Depot ' || i site_nm "
        "FROM range(1, 13) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.parcel AS SELECT 7000 + i * 3 AS parcel_no, "
        "CASE WHEN i % 17 = 16 THEN 7000 + of * 3 END AS prv, printf('W%02d', 1 + hash(of) % 12) "
        "back_to, 'c' || hash(of * 5) % 200 AS whose FROM "
        "(SELECT i, CASE WHEN i % 17 = 16 THEN i - 9 ELSE i END AS of FROM range(0, 900) t(i))"
    )
    return db, linkbench.profiles(db)


def test_the_interpreter_is_told_of_the_columns_that_name_other_rows_of_their_own_table(
    sent_again, monkeypatch
):
    told, interpreting = {}, meant

    def recording(table, *given, language, held=()):
        told[table.name] = [(h.column, h.table, h.key, h.alike) for h in held]
        return interpreting(table, *given, language=language, held=held)

    def measured(company):
        return sum("lag(" in sql for sql in company.sql)

    monkeypatch.setitem(globals(), "meant", recording)
    company = Company(sent_again)
    company.analysed("first", Reader())
    of_parcels = [
        ("back_to", "tpch.site", "site_cd", []),
        ("prv", "tpch.parcel", "parcel_no", ["whose", "back_to"]),
    ]
    assert told == {"parcel": of_parcels, "site": []} and measured(company) == 1
    # Where what columns refer to is not read, their own rows are not looked up either.
    company = Company(sent_again)
    company.analysed("first", None)
    assert told == {"parcel": [], "site": []} and measured(company) == 0


def test_the_columns_of_own_rows_are_measured_in_the_partition_profiled(sent_again):
    """And one whose comment says which row of its table it names is a join of the table with
    itself already."""
    db, profiles = sent_again
    of = {"back_to": "W03"}
    pinned = PartitionPin(values=of, partition_count=12, first=of, last=of)
    company = Company((db, [
        p.model_copy(update={"partition": pinned}) if p.table == "parcel" else p for p in profiles
    ]))  # fmt: skip
    catalog = json.loads(company.artifacts.get_json("catalog"))
    [parcel] = [t for t in catalog["tables"] if t["name"] == "parcel"]
    parcel["partition_keys"] = [c for c in parcel["columns"] if c["name"] == "back_to"]
    parcel["columns"] = [c for c in parcel["columns"] if c["name"] != "back_to"]
    company.artifacts.put_json("catalog", json.dumps(catalog))
    company.analysed("first", Reader())
    [asked] = [sql for sql in company.sql if "lag(" in sql]
    assert asked.count("""FROM "tpch"."parcel" WHERE "back_to" = 'W03')""") == 2

    company = Company(sent_again)
    catalog = json.loads(company.artifacts.get_json("catalog"))
    [said] = [c for t in catalog["tables"] for c in t["columns"] if c["name"] == "prv"]
    said["description"] = "Foreign key to parcel.parcel_no"
    company.artifacts.put_json("catalog", json.dumps(catalog))
    company.analysed("first", Reader())
    assert not any("lag(" in sql for sql in company.sql)


def test_a_round_that_runs_out_among_the_columns_of_own_rows_is_gone_on_with(
    sent_again, monkeypatch
):
    """The link stage says that it is to be gone on with, and the next round measures them."""
    company, measuring = Company(sent_again), analysis.own_rows

    def out_of_time(*given):
        monkeypatch.setattr(analysis, "own_rows", measuring)
        raise RoundPaused

    linked, link = [], Pipeline.link

    def in_rounds(self, ids):
        linked.append(link(self, ids))
        if linked[-1]["continue"]:
            linked.append(link(self, ids | {"round": linked[-1]["round"]}))
        return linked[-1]

    monkeypatch.setattr(analysis, "own_rows", out_of_time)
    monkeypatch.setattr(Pipeline, "link", in_rounds)
    _, run = company.analysed("first", Reader())
    assert [(said["continue"], said["round"]) for said in linked] == [(True, 1), (False, 1)]
    held = [
        (h.column, h.table)
        for h in table_inputs.read(company.artifacts, run, "interpret", "tpch", "parcel").held
    ]
    assert held == [("back_to", "tpch.site"), ("prv", "tpch.parcel")]


def of_a_parcel_before(monkeypatch, role="identifier"):
    """The parcels interpreted: which one a parcel was sent again in place of, said without a word
    of the column that numbers them."""
    parcels = {
        "parcel_no": ("identifier", "Parcel number", "Number of the parcel."),
        "prv": (role, "Earlier one", "The one sent before, where this was sent in its place."),
        "back_to": MEANT["parcel"]["back_to"],
        "whose": ("identifier", "Customer", "Who it was sent to."),
    }
    monkeypatch.setitem(MEANT, "parcel", parcels)


def joined_to_itself(company, run, pipeline):
    pipeline.publish({"project_id": "p", "run_id": run.id})
    joins = company.newest()[1]
    return joins.get(("parcel", ("prv", "parcel_no"), "parcel"))


def test_a_publish_joins_the_rows_of_a_table_that_were_measured_to_name_others_of_it(
    sent_again, monkeypatch
):
    of_a_parcel_before(monkeypatch)
    company = Company(sent_again)
    pipeline, run = company.analysed("first", Reader())
    join = joined_to_itself(company, run, pipeline)
    assert join is not None and (join.cardinality, join.parent_unique) == ("1:1", True)
    # One in seventeen names another, and every one of these is found.
    assert join.coverage == pytest.approx(52 / 900, abs=0.001) and not join.inner_safe
    # The one relation of the parcels with themselves tells which of them another names.
    snapshot = load_snapshot(company.artifacts, company.knowledge.list("p")[-1])
    [parcel] = [t for t in snapshot.tables if t.name == "parcel"]
    assert names_another(snapshot, parcel) == ("prv", "parcel_no")


def test_only_what_was_measured_of_a_table_s_own_rows_by_its_own_key_is_kept(monkeypatch):
    """Of the tables of the source this run read: a column measured to hold another table's keys
    says nothing of its own rows, nor one measured by a key the table no longer has."""

    def held(column, key="no", alike=("day",)):
        return HeldKeys(
            column=column, table="t", key=key, found=1.0, keys=9, values=9, alike=list(alike)
        )

    measured = {
        "slip": [held("first"), held("seen", alike=()), held("old", key="id"), held("copied")],
        "yard": [held("hut", alike=())],
        "elsewhere": [held("first")],
    }

    def read(artifacts, run, phase, database, name):
        assert phase == "interpret"
        if name not in measured:
            return None  # what was measured of it was not kept
        return SimpleNamespace(held=measured[name])

    monkeypatch.setattr(table_inputs, "read", read)
    kept = [
        SimpleNamespace(
            id=f"id-{name}", name=name, database="d", source_id=source, key_columns=["no"]
        )
        for name, source in (("slip", "s"), ("yard", "s"), ("unread", "s"), ("elsewhere", "other"))
    ]
    pipeline = Pipeline.__new__(Pipeline)
    pipeline.artifacts = None
    run, known = SimpleNamespace(source_id="s"), SimpleNamespace(tables=kept)
    assert pipeline._own_rows(run, known) == {"id-slip": ["first", "copied"]}


def test_what_was_measured_joins_nothing_the_interpretation_reads_as_another_thing(
    sent_again, monkeypatch
):
    """Read as a figure or a code, and not as naming anything: its values are those of keys as any
    count of them may be. Nor where nothing was measured."""
    of_a_parcel_before(monkeypatch, role="measure")
    company = Company(sent_again)
    pipeline, run = company.analysed("first", Reader())
    assert joined_to_itself(company, run, pipeline) is None
    of_a_parcel_before(monkeypatch)
    company = Company(sent_again)
    pipeline, run = company.analysed("first", None)
    assert joined_to_itself(company, run, pipeline) is None


def test_with_no_reader_the_columns_wait_for_a_person_as_they_did(lake):
    company = Company(lake)
    pipeline, run = company.analysed("first", None)
    pipeline.publish({"project_id": "p", "run_id": run.id})

    _, joins, pairs = company.newest()
    assert joins == {}
    assert pairs.keys() == BOTH and {*pairs.values()} == {LOW_CARDINALITY_PARENT}
    with pytest.raises(ArtifactNotFound):
        company.artifacts.get_json(references_key(run))


def test_a_publish_resumed_or_made_again_reads_what_was_kept(lake):
    company, reader = Company(lake), Reader()
    pipeline, run = company.analysed("first", reader)
    ids = {"project_id": "p", "run_id": run.id}
    # Its time is up once the columns are read.
    first = pipeline.publish(ids, lambda: 0.0 if reader.asked else math.inf)
    assert (first, reader.asked) == ({"continue": True, "round": 1}, 1)
    reader.says = {}
    assert pipeline.publish({**ids, "round": 1})["continue"] is False
    assert (reader.asked, company.newest()[1].keys()) == (1, {BACK})

    pipeline.publish({**ids, "publication_job_id": "again"})
    assert (reader.asked, company.newest()[1].keys()) == (1, {BACK})


def stopped_at(lake, turn):
    """A publish with too little time left from the `turn`th time it asks what is left: what it
    came to, and how often the model was asked."""
    company, reader, turns = Company(lake), Reader(), []
    pipeline, run = company.analysed("first", reader)

    def left():
        turns.append(None)
        return ROUND_RESERVE_S - 1 if len(turns) >= turn else math.inf

    ids = {"project_id": "p", "run_id": run.id}
    said = pipeline.publish(ids, left)
    return company, reader, lambda: pipeline.publish({**ids, "round": 1}), said["continue"]


def test_the_model_is_asked_only_with_the_time_to_wait_for_it(lake):
    turn = 1
    while not (after := stopped_at(lake, turn + 1))[1].asked:
        turn += 1
    # At this turn the model is next, every read before it made (as many as when it was
    # asked): with too little left it is the next round's to ask.
    company, reader, resume, stopped = stopped_at(lake, turn)
    assert (reader.asked, stopped, len(company.sql)) == (0, True, len(after[0].sql))
    resume()
    assert (reader.asked, company.newest()[1].keys()) == (1, {BACK})


def test_a_model_that_does_not_answer_stops_no_publish_and_is_asked_again(lake):
    company, reader = Company(lake), Reader("away")
    pipeline, run = company.analysed("first", reader)
    ids = {"project_id": "p", "run_id": run.id}
    assert pipeline.publish(ids)["continue"] is False
    status, joins, pairs = company.newest()
    assert (status, joins, pairs.keys()) == ("published", {}, BOTH)

    reader.says = {"back_to": (SENT_BACK, "T0")}
    pipeline.publish({**ids, "publication_job_id": "again"})
    assert (reader.asked, company.newest()[1].keys()) == (2, {BACK})


@pytest.mark.parametrize("says", [None, {}])
def test_a_join_published_stays_whether_or_not_a_later_analysis_reads_it_again(lake, says):
    """Read no more, its pair is beside it again for a person to drop it, in a version that
    waits for them; it still says it was read."""
    company = Company(lake)
    for name, answer in (("first", None), ("second", says)):
        pipeline, run = company.analysed(name, Reader(answer))
        pipeline.publish({"project_id": "p", "run_id": run.id})
    status, joins, pairs = company.newest()
    assert len(company.knowledge.list("p")) == 2
    assert joins.keys() == {BACK} and joins[BACK].by_reading
    again = ("candidate", BOTH) if says == {} else ("published", BOTH - {BACK[1]})
    assert (status, pairs.keys()) == again
