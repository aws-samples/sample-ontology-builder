"""knoria_ops document queues its upload as the API does: with the knowledge version its
analysis reads (knowledge_basis), which the worker requires of every job."""

import argparse
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import knoria_ops
    from ops import analysis
finally:
    sys.path.pop(0)

import adapters.execution.document_queue as document_queue
import adapters.persistence.document_store as document_store
import adapters.persistence.knowledge_store as knowledge_store


class Documents:
    def __init__(self, _table: str) -> None:
        self.put_records: list = []

    def put(self, record) -> None:
        self.put_records.append(record)
        STORED.append(record)

    def get(self, _project: str, _id: str):
        return STORED[-1].model_copy(update={"status": "analyzed"})


class Files:
    def __init__(self, _bucket: str) -> None:
        pass

    def write(self, *_args) -> None:
        pass


class Queue:
    def __init__(self, *_args) -> None:
        pass

    def tickets(self, n: int) -> list[int]:
        return list(range(1, n + 1))

    def send(self, _jobs) -> None:
        pass


class Knowledge:
    def __init__(self, _table: str) -> None:
        pass

    def pointer(self, _project: str) -> int:
        return 7

    def get(self, project: str, number: int):
        return SimpleNamespace(project_id=project, version=number)


STORED: list = []


def test_an_ops_document_upload_is_queued_with_the_active_knowledge_version(
    monkeypatch, tmp_path: Path
) -> None:
    STORED.clear()
    monkeypatch.setattr(
        knoria_ops,
        "deployed_settings",
        lambda: SimpleNamespace(
            table_name="t",
            document_bucket="b",
            document_queue_url="q",
            document_queue_dispatcher_arn="d",
            document_lanes=1,
        ),
    )
    monkeypatch.setattr(document_store, "DynamoDocumentRepository", Documents)
    monkeypatch.setattr(document_store, "S3DocumentFiles", Files)
    monkeypatch.setattr(document_queue, "SqsDocumentQueue", Queue)
    monkeypatch.setattr(knowledge_store, "DynamoKnowledgeRepository", Knowledge)
    monkeypatch.setattr(analysis.time, "sleep", lambda _s: None)
    file = tmp_path / "guide.pdf"
    file.write_bytes(b"%PDF-1.4")

    analysis.analyze_document(argparse.Namespace(file=str(file), project_id="p", by="ops"))

    (record,) = STORED
    assert record.status == "processing"
    assert record.knowledge_basis is not None and record.knowledge_basis.version == 7
