"""A CSV table imported again that stopped part way: the record says the table the
warehouse holds (the new one once it replaced the old, else the old one), and the
knowledge's column types follow it. Synthetic tables only."""

from datetime import UTC, datetime

from application.analysis.analysis_store import InMemoryAnalysisRepository
from application.analysis.deadlines import failed_import
from application.artifacts import InMemoryArtifactStore
from application.knowledge.column_types import ColumnTypes
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    publish_version,
)
from application.projects.csv_import import CsvImportPipeline, InMemoryUploadRepository
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    CsvTable,
    InMemorySourceRepository,
    ReplacedTable,
    Source,
)
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sources.catalog import Catalog, Column, Table
from core.sources.csv_files import CsvColumn, CsvTableSpec

DATABASE = "knoria_source_r"
WHEN = datetime(2026, 12, 1, tzinfo=UTC)


def spec(amount: str) -> CsvTableSpec:
    return CsvTableSpec(
        table_name="orders",
        columns=[CsvColumn(name="id", type="bigint"), CsvColumn(name="amount", type=amount)],
    )


def reimporting() -> Source:
    """A source whose one table is being imported again: from u2, its amount a decimal,
    in place of the one from u1 whose amount is a double."""
    table = CsvTable(
        table_name="orders",
        upload_id="u2",
        file_name="orders.csv",
        spec=spec("decimal"),
        encoding="utf-8-sig",
        delimiter=",",
        status="importing",
        replaces=ReplacedTable(
            upload_id="u1",
            file_name="orders-old.csv",
            spec=spec("double"),
            encoding="utf-8-sig",
            delimiter=",",
            imported_at=WHEN,
        ),
    )
    return Source(
        id="source-r",
        project_id="p",
        kind="csv_upload",
        name="orders",
        config=CsvConfig(glue_database=DATABASE, tables=[table]),
        status="importing",
        created_at=WHEN,
        updated_at=WHEN,
        capture=CaptureSummary(captured_at=WHEN, table_count=1, catalog_key="old/catalog.json"),
    )


class Warehouse:
    """Our lake's catalog as it stands: the orders table of `amount`'s type."""

    def __init__(self, amount: str) -> None:
        self.amount = amount

    def capture(self, database: str) -> Catalog:
        return Catalog(
            captured_at=datetime.now(UTC),
            databases=[database],
            tables=[
                Table(
                    database=database,
                    name="orders",
                    columns=[
                        Column(name="id", type="bigint"),
                        Column(name="amount", type=self.amount),
                    ],
                )
            ],
        )


def setup(amount: str):
    sources = InMemorySourceRepository()
    source = reimporting()
    sources.put(source)
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    publish_version(
        artifacts,
        knowledge,
        KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at=WHEN,
            tables=[
                TableKnowledge(
                    id="t_orders",
                    source_id=source.id,
                    database=DATABASE,
                    name="orders",
                    columns=[
                        ColumnKnowledge(name="id", type="bigint", role="identifier"),
                        ColumnKnowledge(name="amount", type="double", label="금액", role="measure"),
                    ],
                )
            ],
            analysis_runs=[],
            concepts=[],
            metrics=[],
            joins=[],
            code_domains=[],
        ),
        origin="test",
        applied="automatic",
        replaces=None,
    )
    published: list[int] = []
    pipeline = CsvImportPipeline(
        sources,
        InMemoryUploadRepository(),
        Warehouse(amount),  # type: ignore[arg-type]
        artifacts,
        InMemoryAnalysisRepository(),
        1,
        column_types=ColumnTypes(knowledge, artifacts, lambda _p, v: published.append(v)),
    )
    return pipeline, sources, source, knowledge, artifacts, published


def stopped(pipeline: CsvImportPipeline, source: Source) -> None:
    pipeline.fail(
        {"project_id": "p", "source_id": source.id, "import_id": "", "error": {"Cause": "died"}}
    )


def test_stopped_after_the_new_table_replaced_the_old_the_record_and_knowledge_say_it():
    pipeline, sources, source, knowledge, artifacts, published = setup("decimal(6,3)")

    stopped(pipeline, source)

    found = sources.get("p", source.id)
    assert found is not None and found.status == "ready"
    [orders] = found.config.tables
    assert (orders.status, orders.upload_id, orders.replaces) == ("ready", "u2", None)
    assert [c.type for c in orders.spec.columns] == ["bigint", "decimal"]
    assert found.capture is not None and found.capture.catalog_key != "old/catalog.json"
    assert "died" in found.last_error
    active = knowledge.active("p")
    assert active is not None and published == [active.version]
    [table] = load_snapshot(artifacts, active).tables
    assert [(c.name, c.type, c.label) for c in table.columns] == [
        ("id", "bigint", ""),
        ("amount", "decimal(6,3)", "금액"),
    ]


def test_stopped_before_it_the_old_table_is_kept_as_it_was():
    pipeline, sources, source, knowledge, _, published = setup("double")

    stopped(pipeline, source)

    found = sources.get("p", source.id)
    assert found is not None and found.status == "ready"
    [orders] = found.config.tables
    assert (orders.status, orders.upload_id, orders.file_name) == ("ready", "u1", "orders-old.csv")
    assert orders.spec == spec("double") and orders.imported_at == WHEN
    assert orders.replaces is None
    assert "orders: 다시 가져오지 못해 이전 테이블을 그대로 둡니다" in found.last_error
    active = knowledge.active("p")
    assert active is not None and active.version == 1 and published == []


def test_an_import_that_never_started_or_ran_past_its_deadline_keeps_the_old_table():
    source = reimporting()

    failed = failed_import(source, "시작하지 못했습니다.")

    assert failed.status == "ready"
    [orders] = failed.config.tables
    assert (orders.status, orders.upload_id, orders.error) == ("ready", "u1", "")
    assert orders.spec == spec("double") and orders.replaces is None
