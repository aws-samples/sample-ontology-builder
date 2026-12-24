"""knoria_ops: which documents gave each text of the knowledge a project is on.

document-words says it beside a version that a release before it was kept has published. Until
it does, a member kept to part of the data is shown no text a change ever wrote, a person's
included. apply-pending and apply-edits say it of what they publish, as the API does: a
document's words applied by an operator are shown to nobody who was granted none of it.

Run as an operator runs it: no KNORIA_ variable set and no Settings stubbed (test_ops_json_fields).
"""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).parents[2] / "packages" / "core" / "tests"))
import knoria_ops
from test_query_semantics import column, snapshot, table

from application.artifacts import InMemoryArtifactStore
from application.documents.document_store import (
    Document,
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    analysis_key,
    original_key,
)
from application.knowledge import evidence
from application.knowledge.change_store import InMemoryChangeRepository, new_change_set
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    publish_version,
)
from application.knowledge.views import view_of
from application.projects.repository import InMemoryProjectRepository, Project
from core.knowledge.edit import ConceptAdd, TermAdd, apply_changes, recorded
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


SCANNED = [{"PK": "PROJECT#p"}, {"PK": "PROJECT#empty"}]


class _Table:
    def scan(self, **_scan):
        return {"Items": SCANNED}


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
    store.documents, store.files = InMemoryDocumentRepository(), InMemoryDocumentFiles()
    store.projects = InMemoryProjectRepository()
    store.projects.create(Project("p", "Shop", "", NOW, NOW), "alice")
    for of, made in {
        "knowledge_store.DynamoKnowledgeRepository": store.knowledge,
        "artifacts.S3ArtifactStore": store.artifacts,
        "change_store.DynamoChangeRepository": store.changes,
        "document_store.DynamoDocumentRepository": store.documents,
        "document_store.S3DocumentFiles": store.files,
        "document_collections.DynamoCollectionRepository": None,
        "repository.DynamoProjectRepository": store.projects,
    }.items():
        monkeypatch.setattr(f"adapters.persistence.{of}", lambda _name, made=made: made)
    yield store
    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        del os.environ[name]  # load_deployed_settings set them
    get_settings.cache_clear()


def _run(monkeypatch, capsys, *argv: str, command: str = "document-words") -> list[str]:
    monkeypatch.setattr(sys, "argv", ["knoria_ops.py", command, *argv])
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
    told = "1 text(s) in documents' words, 0 of a document nothing names"
    assert said == [f"p v3: does not say, {told}", "1 of 2 project(s) (dry run)"]
    assert evidence.read(deployed.artifacts, "p", 3).words is None
    said = _run(monkeypatch, capsys, "--apply")
    assert said == [f"p v3: said now, {told}", "1 of 2 project(s) "]
    words = evidence.read(deployed.artifacts, "p", 3).words
    assert words == {"term:board vendor": {mark(SAID): [["document:d1"]]}}
    assert _shown(deployed) == ["Our vendor"]
    assert _run(monkeypatch, capsys, "--apply", "--project", "p") == ["0 of 1 project(s) "]


def test_what_a_model_wrote_before_what_it_had_read_was_kept_is_counted(
    deployed, monkeypatch, capsys
):
    _changed(deployed, "Late vendor", "one that a chat said is often late", "chat:c1")
    _changed(deployed, "Linked vendor", "one that several documents name", "document-links")
    said = _run(monkeypatch, capsys)
    told = "3 text(s) in documents' words, 2 of a document nothing names"
    assert said == [f"p v5: does not say, {told}", "1 of 2 project(s) (dry run)"]


def test_a_text_that_the_knowledge_says_no_more_is_not_counted(deployed, monkeypatch, capsys):
    """One a chat wrote and a person has since written anew: its version still says whose the
    old text was, and nobody is kept from anything by it."""
    _changed(deployed, "Late vendor", "one that a chat said is often late", "chat:c1")
    known = load_snapshot(deployed.artifacts, deployed.knowledge.active("p"))
    ledger = evidence.EvidenceLedger(
        project_id="p",
        version=known.version,
        words={
            "term:board vendor": {mark(SAID): [["document:d1"]]},
            "term:late vendor": {
                mark("one that a chat said is often late"): [["document:"]],
                mark("one that a chat had said before"): [["document:"]],
            },
            "term:our vendor": {mark("what several name"): [["document:document-links"]]},
        },
    )
    assert evidence.counted(ledger, known) == (2, 1)
    several = {mark("those we would rather buy from"): [["document:document-links"]]}
    linked = ledger.model_copy(update={"words": {**ledger.words, "term:our vendor": several}})
    assert evidence.counted(linked, known) == (3, 2)
    assert evidence.counted(None, known) == (0, 0)


@pytest.mark.parametrize("apply", [[], ["--apply"]])
def test_one_project_that_cannot_be_read_is_named_and_the_rest_are_done(
    deployed, monkeypatch, capsys, apply
):
    known = deployed.knowledge.active

    def active(project):
        if project == "empty":
            raise KeyError("projects/empty/knowledge/v0001/snapshot.json")
        return known(project)

    monkeypatch.setattr(deployed.knowledge, "active", active)
    monkeypatch.setattr(_Table, "scan", lambda *_a, **_k: {"Items": list(reversed(SCANNED))})
    with pytest.raises(SystemExit) as ended:
        _run(monkeypatch, capsys, *apply)
    assert ended.value.code == "1 project(s) could not be read: empty"
    first, second, last = capsys.readouterr().out.splitlines()
    assert first == "empty: KeyError: 'projects/empty/knowledge/v0001/snapshot.json'"
    assert second.startswith("p v3: said now" if apply else "p v3: does not say")
    assert last.startswith("1 of 2 project(s)")
    assert (evidence.read(deployed.artifacts, "p", 3).words is not None) is bool(apply)


def test_a_project_there_is_not_is_said(deployed, monkeypatch, capsys):
    with pytest.raises(SystemExit) as ended:
        _run(monkeypatch, capsys, "--project", "gone")
    assert ended.value.code == "there is no project gone"
    assert capsys.readouterr().out == ""


HEARD = "a vendor whose shelf the warehouse fills before any other on a Monday"


def _term(source: str) -> TermAdd:
    said = TermKnowledge(
        term="Blue shelf", meaning=HEARD, source=source, added_by="alice", added_at=NOW
    )
    return TermAdd(term=said)


def _document(store) -> None:
    document = Document(
        id="d1", project_id="p", name="board.md", media_type="text/markdown",
        uploaded_by="alice", uploaded_at=NOW, status="analyzed", analysis_version=1,
    )  # fmt: skip
    store.documents.put(document)
    store.files.write(original_key(document), HEARD.encode(), "text/markdown")
    store.files.put_json(analysis_key("p", "d1", 1), "{}")


def _waiting(origin: str, change, **said):
    """A change set that waits for review, of the origin the product gives it."""
    return new_change_set(
        "p", [change], title="t", author="alice", base_version=3, origin=origin, **said
    )


@pytest.mark.parametrize(
    ("change", "whose"),
    [
        (_waiting("document:d1", _term("document:d1")), [["document:d1"]]),
        (
            _waiting(
                "document-links",
                _term("document-links"),
                evidence_by_change={0: ["document:d1", "document:d2"]},
            ),
            [["document:d1", "document:d2"]],
        ),
        (
            _waiting(
                "hierarchy",
                ConceptAdd(
                    name="party", label="Blue shelf", description=HEARD, source="hierarchy:1"
                ),
                evidence_by_change={0: ["why", "document-kind:vendor"]},
            ),
            [["document:"]],
        ),
        (
            _waiting("chat:c1", _term("chat:c1")).model_copy(update={"read_with": ["document:d1"]}),
            [["document:d1"]],
        ),
    ],
    ids=["a document's", "what several name together", "of every document's kinds", "a chat's"],
)
def test_a_document_s_words_an_operator_applies_are_kept_as_the_api_keeps_them(
    deployed, monkeypatch, capsys, change, whose
):
    _document(deployed)
    deployed.changes.put(change)
    said = _run(monkeypatch, capsys, "p", change.id, command="apply-pending")
    assert said == [f"{change.id}: v3 -> v4"]
    known = load_snapshot(deployed.artifacts, deployed.knowledge.active("p"))
    assert HEARD in known.model_dump_json()
    ledger = evidence.read(deployed.artifacts, "p", 4)
    assert whose in [texts.get(mark(HEARD)) for texts in ledger.words.values()]
    assert HEARD not in view_of(deployed.artifacts, known, VERA).model_dump_json()
    # A version before said nothing: what a person wrote then is said to be theirs with it.
    assert "Our vendor" in _shown(deployed)


METRIC = {"kind": "metric.update", "metric": "shop.vendor.vendors"}
KEPT = {"column": "vendor_id", "op": "=", "value": "v1"}
EDITS = {
    "term.add": {"kind": "term.add", "term": {"term": "Blue shelf", "meaning": HEARD}},
    "term.update": {"kind": "term.update", "term": "Our vendor", "meaning": HEARD},
    "table.update": {"kind": "table.update", "table": "shop.vendor", "description": HEARD},
    "column.update": {
        "kind": "column.update",
        "table": "shop.vendor",
        "column": "vendor_id",
        "description": HEARD,
    },
    "concept.add": {
        "kind": "concept.add",
        "name": "party",
        "label": "Blue shelf",
        "description": HEARD,
    },
}


def _page(store) -> str:
    active = store.knowledge.active("p")
    known = load_snapshot(store.artifacts, active)
    assert HEARD in known.model_dump_json()
    return view_of(store.artifacts, known, VERA).model_dump_json()


def _edits(tmp_path, given) -> str:
    file = tmp_path / "edits.json"
    file.write_text(json.dumps(given))
    return str(file)


@pytest.mark.parametrize("source", [[], ["--source", "document:d1"]], ids=["own", "document's"])
@pytest.mark.parametrize("kind", list(EDITS))
def test_a_file_of_edits_is_an_operators_own_words_unless_its_document_is_named(
    deployed, monkeypatch, capsys, tmp_path, kind, source
):
    _document(deployed)
    file = _edits(tmp_path, {"changes": [EDITS[kind]]})
    _run(monkeypatch, capsys, "p", file, "--title", "t", *source, command="apply-edits")
    assert deployed.knowledge.active("p").version == 4
    page = _page(deployed)
    assert (HEARD in page) is (not source)
    assert "document:d1" not in page


@pytest.mark.parametrize(
    ("given", "unread"),
    [
        ({"changes": [{**EDITS["term.update"], "source": "document:d1"}]}, "term.update.source"),
        (
            {"changes": [EDITS["term.add"], {**EDITS["table.update"], "why": "x"}]},
            "table.update.why",
        ),
        ({"edit": {**METRIC, "filters": [{**KEPT, "of": "d1"}]}}, "metric.update.filters.of"),
        ({"changes": [EDITS["term.add"]], "source": "document:d1"}, "source"),
    ],
    ids=["on a change of what is there", "of the second", "within", "of the file"],
)
@pytest.mark.parametrize("check", [[], ["--check"]])
def test_what_no_edit_reads_is_refused_and_nothing_is_published(
    deployed, monkeypatch, capsys, tmp_path, given, unread, check
):
    """Dropped without a word, an operator who names the document there takes it for kept."""
    with pytest.raises(SystemExit) as ended:
        file = _edits(tmp_path, given)
        _run(monkeypatch, capsys, "p", file, "--title", "t", *check, command="apply-edits")
    assert str(ended.value.code).startswith(f"no edit reads these: {unread}. ")
    assert "--source" in str(ended.value.code)
    assert deployed.knowledge.active("p").version == 3


@pytest.mark.parametrize(
    "source", ["document:gone", "d1", "page:d1", "collection:c1:i2", "collection:c2:i1"]
)
def test_a_document_there_is_not_is_refused(deployed, monkeypatch, capsys, tmp_path, source):
    _document(deployed)
    held = SimpleNamespace(collection_id="c1")
    imports = {("p", "i1"): held}
    collections = SimpleNamespace(get_import=lambda project, id: imports.get((project, id)))
    of = "document_collections.DynamoCollectionRepository"
    monkeypatch.setattr(f"adapters.persistence.{of}", lambda _name: collections)
    file = _edits(tmp_path, {"changes": [EDITS["term.add"]]})
    with pytest.raises(SystemExit) as ended:
        _run(
            monkeypatch, capsys, "p", file, "--title", "t", "--source", source,
            command="apply-edits",
        )  # fmt: skip
    assert ended.value.code == f"--source {source}: no such document in p"
    assert deployed.knowledge.active("p").version == 3
    known = ("p", str(file), "--title", "t", "--check", "--source", "collection:c1:i1")
    [said] = _run(monkeypatch, capsys, *known, command="apply-edits")
    assert said == "1 edit(s) apply to v3; nothing published"
