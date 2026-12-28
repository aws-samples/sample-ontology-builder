import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from rdflib import BNode, Dataset, Graph, Literal, URIRef
from rdflib.compare import isomorphic

from application.analysis import table_inputs
from application.analysis.analysis_store import AnalysisRun
from application.analysis.round_reads import RoundReads
from application.artifacts import InMemoryArtifactStore
from application.knowledge.graph_artifacts import module_bodies, save_modules
from core.analysis.athena import QueryResult
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import Relationship
from core.documents.evidence import graph_name
from core.sources.catalog import Catalog, Column, Table


class MeasuredStore(InMemoryArtifactStore):
    def __init__(self):
        super().__init__()
        self.writes = []
        self.reads = []

    def put_json(self, key, body):
        self.writes.append((key, len(body.encode())))
        super().put_json(key, body)

    def get_json(self, key):
        self.reads.append(key)
        return super().get_json(key)


def test_table_input_keeps_relevant_relations_and_parent_first_neighbours():
    store = MeasuredStore()
    run = AnalysisRun(
        id="r",
        project_id="p",
        source_id="s",
        catalog_key="catalog",
        status="running",
        stage="profile",
        budget_bytes=10,
        table_count=5,
        started_at=datetime.now(UTC),
    )
    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["db"],
        tables=[
            Table(database="db", name=name, columns=[Column(name="id", type="bigint")])
            for name in ["child", "parent1", "parent2", "grandchild", "unrelated"]
        ],
    )
    links = [
        Relationship(
            child_table=f"db.{child}",
            parent_table=f"db.{parent}",
            pairs=[],
            evidence=[],
            status="join",
        )
        for child, parent in [
            ("child", "parent2"),
            ("grandchild", "child"),
            ("child", "parent1"),
            ("unrelated", "parent1"),
        ]
    ]
    held = HeldKeys(column="id", table="db.parent2", key="id", found=1.0, keys=6, values=4)
    table_inputs.write(store, run, "interpret", catalog, links, {"db.child": [held]})
    value = table_inputs.read(store, run, "interpret", "db", "child")
    # Of the columns that hold another table's keys, each table its own.
    assert value.held == [held]
    assert table_inputs.read(store, run, "interpret", "db", "parent1").held == []
    assert list(value.neighbours) == ["db.parent2", "db.parent1", "db.grandchild"]
    assert len(value.relationships) == 3 and len(store.reads) == 2
    changed = run.model_copy(update={"context_revision": "new-context"})
    assert table_inputs.read(store, changed, "interpret", "db", "child") is None


def test_incremental_reads_save_each_result_once_and_resume_without_legacy_rewrite():
    store = MeasuredStore()
    reads = RoundReads(store, "run/read", resumed=False, incremental=True)
    count = []

    def factory(source, consume, cap=None):
        def query(sql):
            count.append(sql)
            consume(3)
            return QueryResult(["data"], [["x" * 100_000]], 3)

        return query

    query = reads.factory(factory)(None, lambda _: None)
    for i in range(8):
        query(f"SELECT {i}")
    pieces = [size for key, size in store.writes if ".pieces/" in key]
    assert len(pieces) == 8
    assert sum(size for _, size in store.writes) < 900_000
    resumed = RoundReads(store, "run/read", resumed=True, incremental=True)
    resumed.factory(factory)(None, lambda _: None)("SELECT 7")
    assert len(count) == 8
    resumed.save()
    assert len(json.loads(store.get_json("run/read"))["reads"]) == 8
    # The rollback reader can consume the compatibility checkpoint too.
    older = RoundReads(store, "run/read", resumed=True)
    older.factory(factory)(None, lambda _: None)("SELECT 7")
    assert len(count) == 8


def test_simultaneous_identical_reads_bill_once():
    store = InMemoryArtifactStore()
    reads = RoundReads(store, "run/read", resumed=False, incremental=True)
    began, finish = threading.Event(), threading.Event()
    count = []

    def factory(source, consume, cap=None):
        def query(sql):
            count.append(sql)
            began.set()
            assert finish.wait(3)
            return QueryResult(["n"], [["1"]], 3)

        return query

    query = reads.factory(factory)(None, lambda _: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(query, "SELECT 1")
        assert began.wait(3)
        b = pool.submit(query, "SELECT 1")
        finish.set()
        assert a.result() == b.result()
    assert count == ["SELECT 1"]


def test_modules_preserve_blank_nodes_and_only_changed_content_is_loaded(monkeypatch):
    from knoria_worker import graph_loader

    dataset = Dataset()
    sent = []

    def update(endpoint, text):
        sent.append(text)
        dataset.update(text)

    def select(endpoint, text, **kwargs):
        return [{"g": {"value": str(row.g)}} for row in dataset.query(text)]

    monkeypatch.setattr(graph_loader.graph, "update", update)
    monkeypatch.setattr(graph_loader.graph, "select", select)
    source = Graph().parse(
        data='@prefix ex: <urn:ex:> . ex:a ex:items ("a" "b") . ex:b ex:link [ ex:value "one" ] .',
        format="turtle",
    )
    source.add((URIRef("urn:ex:a"), URIRef("urn:ex:quoted"), Literal("_:cb0 .\nA  B")))
    rebuilt = Graph()
    for body in module_bodies(source):
        rebuilt.parse(data=body, format="nt")
    assert isomorphic(source, rebuilt)
    store = MeasuredStore()
    first = save_modules(store, "p", 1, {"ontology": source, "mapping": Graph()})
    graph_loader.load_modules("local", first, store)
    assert isomorphic(source, dataset.graph(URIRef(graph_name("p", "ontology/v0001"))))
    before = len(sent)
    graph_loader.load_modules("local", first, store)
    assert len(sent) == before + 1  # assemble only, no repeated module insert
    changed = Graph()
    for triple in source:
        changed.add(triple)
    changed.add((URIRef("urn:ex:new"), URIRef("urn:ex:related"), URIRef("urn:ex:a")))
    second = save_modules(store, "p", 2, {"ontology": changed, "mapping": Graph()}, first)
    before = len(sent)
    graph_loader.load_modules("local", second, store)
    assert isomorphic(changed, dataset.graph(URIRef(graph_name("p", "ontology/v0002"))))
    assert isomorphic(source, dataset.graph(URIRef(graph_name("p", "ontology/v0001"))))
    new_digests = {m.digest for m in second.graphs["ontology"]} - {
        m.digest for m in first.graphs["ontology"]
    }
    assert len(sent) - before == len(new_digests) + 1
    # Separate graph kinds must not share the identity of anonymous nodes.
    both = save_modules(store, "p", 3, {"ontology": source, "mapping": source})
    graph_loader.load_modules("local", both, store)
    nodes = [
        {
            node
            for triple in dataset.graph(URIRef(graph_name("p", f"{kind}/v0003")))
            for node in triple
            if isinstance(node, BNode)
        }
        for kind in ("ontology", "mapping")
    ]
    assert nodes[0] and nodes[1] and not nodes[0].intersection(nodes[1])


def test_incremental_index_is_geometric_and_tail_journal_survives_resume(monkeypatch):
    from application.analysis import round_reads

    tick = [0.0]
    monkeypatch.setattr(round_reads.time, "monotonic", lambda: tick[0])
    store = MeasuredStore()
    reader = RoundReads(store, "reads", resumed=False, incremental=True, save_every_s=5)
    query = reader.factory(lambda *_: lambda sql: QueryResult(["n"], [[sql]], 0))(
        None, lambda _: None
    )
    for i in range(100):
        tick[0] += 6
        query(str(i))
    indexes = [key for key, _ in store.writes if key.endswith(".index")]
    assert len(indexes) < 10
    assert len([key for key, _ in store.writes if ".journal/" in key]) == 100
    resumed = RoundReads(store, "reads", resumed=True, incremental=True)
    assert resumed.kept == 100
    cached = resumed.factory(
        lambda *_: lambda sql: (_ for _ in ()).throw(AssertionError("live read"))
    )(None, lambda _: None)
    assert cached("99").rows == [["99"]]
