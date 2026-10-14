"""The rollback gate must reject an in-place deletion marker an old reader ignores."""

import sys
from pathlib import Path

import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rollback_check as rollback

from adapters.persistence.document_store import DynamoDocumentRepository
from core.documents.model import Document


@pytest.mark.parametrize("in_place", [False, True])
def test_deleted_document_gate_catches_old_reader_resurrection(monkeypatch, in_place):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        rollback._create()
        repo = DynamoDocumentRepository(rollback.TABLE)
        if in_place:
            document = Document(
                id=rollback.WITHDRAWN_DOCUMENT,
                project_id=rollback.PROJECT,
                name="withdrawn.md",
                media_type="text/markdown",
                uploaded_by=rollback.USER,
                uploaded_at=rollback.AT,
                status="analyzed",
                analysis_version=1,
            )
            repo.put(document)
            repo._table.update_item(
                Key=repo._key(document.project_id, document.id),
                UpdateExpression="SET withdrawn = :yes",
                ExpressionAttributeValues={":yes": True},
            )
        else:
            rollback._withdrawn_document()

        # The pre-F8 reader has no filtering of withdrawal flags on normal rows.
        def old_get(self, project, id):
            item = self._table.get_item(Key=self._key(project, id)).get("Item")
            return self._read(item) if item else None

        monkeypatch.setattr(DynamoDocumentRepository, "get", old_get)
        gate = dict(rollback._reads({"codes": []}))["deleted document stays deleted"]
        if in_place:
            with pytest.raises(AssertionError, match="deleted document is readable"):
                gate()
        else:
            assert "absent from old detail, list and search" in gate()
