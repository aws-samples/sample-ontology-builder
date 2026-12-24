"""knoria_ops document-words: which documents gave each text of the knowledge a project is on,
said beside a version that a release before it was kept has published. Until it is, a member
kept to part of the data is shown no text a change ever wrote, a person's included.

Run as an operator runs it: no KNORIA_ variable set and no Settings stubbed (test_ops_json_fields).
"""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).parents[2] / "packages" / "core" / "tests"))
import knoria_ops
from test_query_semantics import column, snapshot, table

from application.artifacts import InMemoryArtifactStore
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from application.knowledge import evidence
from application.knowledge.change_store import InMemoryChangeRepository, new_change_set
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    publish_version,
)
from application.knowledge.views import view_of
from core.knowledge.edit import TermAdd, apply_changes, recorded
from core.knowledge.model import TermKnowledge
from core.knowledge.wording import mark
from core.query.firewall import DataScope

NOW = datetime(2026, 12, 24, tzinfo=UTC)
TABLE, ARTIFACTS, DOCUMENTS = "knoria-test", "knoria-artifacts-test", "knoria-documents-test"
KNOWN = snapshot([table("shop.vendor", [column("vendor_id", "string", "identifier")])])
VERA = DataScope(tables=frozenset({"shop.vendor"}))
SAID = "a vendor the purchasing board lists first and pays within ten days of the invoice"


class _Lambda:
    def get_function_configuration(self, FunctionName):
        assert FunctionName == "fn-ApiFunction"
        variables = {
            "KNORIA_TABLE_NAME": TABLE,
            "KNORIA_ARTIFACT_BUCKET": ARTIFACTS,
            "KNORIA_DOCUMENT_BUCKET": DOCUMENTS,
            "KNORIA_COGNITO_REGION": "ap-northeast-2",
            "KNORIA_COGNITO_USER_POOL_ID": "ap-northeast-2_test",
            "KNORIA_COGNITO_CLIENT_ID": "client",
        }
        return {"Environment": {"Variables": variables}}


class _Table:
    def scan(self, **_scan):
        return {"Items": [{"PK": "PROJECT#p"}, {"PK": "PROJECT#empty"}]}


class _Dynamo:
    def Table(self, name):
        assert name == TABLE
        return _Table()


def _changed(store, word: str, meaning: str, origin: str) -> None:
    """A term added in a change set of `origin`, as a release before published it: which
    documents gave the knowledge its words is not said beside the version."""
    before = store.knowledge.active("p")
    known = load_snapshot(store.artifacts, before)
    term = TermKnowledge(term=word, meaning=meaning, source=origin, added_by="alice", added_at=NOW)
    made = new_change_set(
        "p", [TermAdd(term=term)], title=word, author="alice",
        base_version=before.version, origin=origin,
    )  # fmt: skip
    store.changes.put(made.model_copy(update={"status": "applied", "evidence_complete": True}))
    after = recorded(apply_changes(known, made.changes), made.changes)
    version = publish_version(
        store.artifacts,
        store.knowledge,
        after.model_copy(update={"version": before.version + 1, "created_at": NOW}),
        origin=f"change:{made.id}",
        applied="approved",
        replaces=before.version,
    )
    at = evidence.key("p", version.version)
    kept = json.loads(store.artifacts.get_json(at))
    store.artifacts.delete(at)
    store.artifacts.put_json(at, json.dumps({k: v for k, v in kept.items() if k != "words"}))


@pytest.fixture
def deployed(monkeypatch):
    from application.settings import get_settings

    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        monkeypatch.delenv(name)
    get_settings.cache_clear()
    store = type("Store", (), {})()
    store.knowledge, store.artifacts = InMemoryKnowledgeRepository(), InMemoryArtifactStore()
    store.changes = InMemoryChangeRepository()
    publish_version(
        store.artifacts,
        store.knowledge,
        KNOWN,
        origin="analysis",
        applied="automatic",
        replaces=None,
    )
    _changed(store, "Board vendor", SAID, "document:d1")
    _changed(store, "Our vendor", "those we would rather buy from", "edit")
    monkeypatch.setattr(knoria_ops.boto3, "client", lambda _service, **_: _Lambda())
    monkeypatch.setattr(knoria_ops.boto3, "resource", lambda _service, **_: _Dynamo())
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda prefix: f"fn-{prefix}")
    for of, made in {
        "knowledge_store.DynamoKnowledgeRepository": store.knowledge,
        "artifacts.S3ArtifactStore": store.artifacts,
        "change_store.DynamoChangeRepository": store.changes,
        "document_store.DynamoDocumentRepository": InMemoryDocumentRepository(),
        "document_store.S3DocumentFiles": InMemoryDocumentFiles(),
        "document_collections.DynamoCollectionRepository": None,
    }.items():
        monkeypatch.setattr(f"adapters.persistence.{of}", lambda _name, made=made: made)
    yield store
    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        del os.environ[name]  # load_deployed_settings set them
    get_settings.cache_clear()


def _run(monkeypatch, capsys, *argv: str) -> list[str]:
    monkeypatch.setattr(sys, "argv", ["knoria_ops.py", "document-words", *argv])
    knoria_ops.main()
    return capsys.readouterr().out.splitlines()


def _shown(store) -> list[str]:
    active = store.knowledge.active("p")
    known = view_of(store.artifacts, load_snapshot(store.artifacts, active), VERA)
    return [t.term for t in known.terms]


def test_whose_the_words_are_is_said_once_and_a_persons_are_shown_again(
    deployed, monkeypatch, capsys
):
    assert _shown(deployed) == []  # A person's term is kept from them too, until it is said.
    said = _run(monkeypatch, capsys)
    assert said == ["p v3: does not say", "1 of 2 project(s) (dry run)"]
    assert evidence.read(deployed.artifacts, "p", 3).words is None
    said = _run(monkeypatch, capsys, "--apply")
    assert said == ["p v3: said now", "1 of 2 project(s) "]
    words = evidence.read(deployed.artifacts, "p", 3).words
    assert words == {"term:board vendor": {mark(SAID): [["document:d1"]]}}
    assert _shown(deployed) == ["Our vendor"]
    assert _run(monkeypatch, capsys, "--apply", "--project", "p") == ["0 of 1 project(s) "]
