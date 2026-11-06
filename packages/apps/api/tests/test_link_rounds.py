"""A link with too little of its invocation left for another read stops, what it read
kept, and the next round resumes it as a publish does: no read run twice, none billed
twice, and the relationships written as an uninterrupted link writes them (2026-10-11: a
JSON source's 127 tables were cut off at 15 minutes among the dictionaries).

The source is linkbench's TPC-H shaped schema in DuckDB: its sketches, lookups,
dictionaries, fan-out and alignment are each read as Athena would answer them.
"""

import json
import math
import sys
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from application.analysis.analysis import Pipeline
from application.analysis.analysis_store import (
    AnalysisRun,
    InMemoryAnalysisRepository,
    relationships_key,
    save_profile,
)
from application.analysis.round_reads import ROUND_RESERVE_S, link_reads_key
from application.artifacts import ArtifactNotFound, InMemoryArtifactStore
from application.projects.source_store import CaptureSummary, InMemorySourceRepository, Source
from core.analysis.athena import QueryResult
from core.sources.athena_glue import AthenaGlueConfig
from core.sources.catalog import Catalog, Column, Table

sys.path.insert(0, str(Path(__file__).parents[3] / "core" / "tests"))
import linkbench

NOW = datetime(2026, 10, 11, tzinfo=UTC)


@pytest.fixture(scope="module")
def lake():
    db = duckdb.connect()
    linkbench.generate(db, text_keys=False)
    return db, linkbench.profiles(db)


class Lake:
    """The source's reads, each billed its SQL's length (a read of its own size)."""

    def __init__(self, db):
        self._query = linkbench.querier(db)
        self._lock = threading.Lock()
        self.sql: list[str] = []

    def __call__(self, source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            with self._lock:
                self.sql.append(sql)
            found = self._query(sql)
            consume(len(sql))
            return QueryResult(found.columns, found.rows, len(sql), types=found.types)

        return query


def linking(lake, run_id):
    """A pipeline over the lake, with the run profiled: its link is what is left."""
    db, profiles = lake
    runs, sources, artifacts = (
        InMemoryAnalysisRepository(),
        InMemorySourceRepository(),
        InMemoryArtifactStore(),
    )
    catalog = Catalog(
        captured_at=NOW,
        databases=["tpch"],
        tables=[
            Table(
                database="tpch",
                name=p.table,
                location=f"s3://lake/{p.table}/",
                columns=[Column(name=c.name, type=c.type) for c in p.columns],
            )
            for p in profiles
        ],
    )
    artifacts.put_json("catalog", catalog.model_dump_json())
    sources.put(
        Source(
            id="source-1",
            project_id="project-1",
            kind="athena_glue",
            name="DW",
            config=AthenaGlueConfig(
                role_arn="arn:aws:iam::123456789012:role/R",
                region="ap-northeast-2",
                databases=["tpch"],
                output_location="s3://results/",
            ),
            created_at=NOW,
            updated_at=NOW,
            capture=CaptureSummary(
                captured_at=NOW, table_count=len(profiles), catalog_key="catalog"
            ),
        )
    )
    run = AnalysisRun(
        id=run_id,
        project_id="project-1",
        source_id="source-1",
        catalog_key="catalog",
        status="running",
        stage="profile",
        budget_bytes=10**12,
        table_count=len(profiles),
        started_at=NOW,
    )
    runs.put(run)
    for profile in profiles:
        save_profile(artifacts, run, profile)
    source = Lake(db)
    pipeline = Pipeline(
        runs,
        sources,
        artifacts,
        profile_fn=lambda *_: None,
        query_factory=source,
        interpret_fn=lambda *_, **__: None,
    )
    return pipeline, source, run


def time_for(reads):
    """What is left of an invocation with time for `reads` more reads, then none."""
    left = {"reads": reads}
    lock = threading.Lock()

    def remaining_s():
        with lock:
            left["reads"] -= 1
            return math.inf if left["reads"] >= 0 else ROUND_RESERVE_S - 1

    return remaining_s


def linked(pipeline, run):
    result = json.loads(pipeline.artifacts.get_json(relationships_key(run)))
    # Independent runs have different verification times, with the same measured
    # comparison, scope, cardinality and billing.
    for relation in result["relationships"]:
        proof = relation.get("verification")
        if proof:
            assert proof["measured_at"]
            proof.pop("measured_at")
    return result


def test_an_uninterrupted_link_is_one_round_and_keeps_no_reads(lake):
    pipeline, _, run = linking(lake, "run-whole")
    said = pipeline.link({"project_id": run.project_id, "run_id": run.id})

    assert said["continue"] is False and said["round"] == 0
    assert said["relationships"]["join"] >= 8
    kinds = linked(pipeline, run)["scanned"]
    assert {"sketch", "dictionary", "fanout"} <= set(kinds)
    with pytest.raises(ArtifactNotFound):
        pipeline.artifacts.get_json(link_reads_key(run))


# Stopped among the sketches, the dictionaries, and the fan-out (20 reads in all).
@pytest.mark.parametrize("first", [3, "half", "late"])
def test_a_link_out_of_time_is_resumed_reading_and_billing_each_read_once(lake, first):
    whole, whole_source, whole_run = linking(lake, "run-whole")
    whole_said = whole.link({"project_id": whole_run.project_id, "run_id": whole_run.id})
    asked = whole_source.sql
    assert len(asked) > 10

    pipeline, source, run = linking(lake, "run-rounds")
    ids = {"project_id": run.project_id, "run_id": run.id}
    allowed = {"half": len(asked) // 2, "late": len(asked) - 3}.get(first, first)
    said = [pipeline.link(ids, time_for(allowed))]
    reads = [list(source.sql)]
    while said[-1]["continue"]:
        before = len(source.sql)
        said.append(pipeline.link({**ids, "round": said[-1]["round"]}))
        reads.append(source.sql[before:])

    assert said == [
        {"continue": True, "round": 1},
        {"relationships": whole_said["relationships"], "continue": False, "round": 1},
    ]
    first_reads, second_reads = reads
    assert len(first_reads) == allowed
    # Nothing the first round read is read again, and together they read what one did.
    assert not set(first_reads) & set(second_reads)
    assert Counter(first_reads + second_reads) == Counter(asked)
    # The same relationships, axes, dictionaries and bytes as the uninterrupted link.
    assert linked(pipeline, run) == linked(whole, whole_run)
    stored = pipeline.runs.get(run.project_id, run.id)
    billed = whole.runs.get(whole_run.project_id, whole_run.id)
    assert stored.scanned_by_stage == billed.scanned_by_stage
    assert stored.stage == "link"


def test_the_worker_tells_a_link_what_is_left_of_its_invocation(monkeypatch):
    from knoria_worker import analysis_worker

    told = []
    stub = SimpleNamespace(link=lambda event, remaining_s: told.append(remaining_s()) or {})
    monkeypatch.setitem(analysis_worker.ACTIONS, "link", lambda: stub.link)
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: 321_000)

    analysis_worker.handler({"action": "link", "run_id": "r"}, context)
    assert told == [321.0]
