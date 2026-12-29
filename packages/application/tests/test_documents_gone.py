"""A definition computed by what another document says, once that one is there no more
(application/knowledge/document_definitions.pending, application/documents/documents_gone.py): a
memo deleted, or a page of a wiki that its import replaced, left out or never brought. The rule of
one that is gone is nobody's: no question's figure is counted by it, and what was read with it is
read again. While it is there, who may not read it is given nothing it rules, and all the rest."""

import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.collection_store import (
    InMemoryCollectionRepository,
    VisibleDocuments,
)
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
)
from application.documents.documents_gone import DocumentsGone
from application.documents.statement_bearings import bearings_key
from application.knowledge.document_definitions import (
    PENDING,
    _keep_pending,
    counted_with,
    listed,
    pending,
    read_with_one_gone,
    usable_documents,
)
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, held_in_view
from core.knowledge.model import TermKnowledge
from core.query.document_calculation import as_read, document_id

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import (
    NOW,
    published,
    publishing,
    registered,
    ruled,
    said,
    unplaced,
)
from test_document_collections import analyzed, prepared, service  # noqa: F401
from test_query_semantics import column, snapshot, table

KNOWN = snapshot(
    [
        table(
            "dw.repairs",
            [
                column("fee", "double", "measure"),
                column("state", "string", "code"),
                column("covered", "string", "code"),
            ],
        )
    ]
)
# A figure of a guide's, what it says of it, and two rules another document says of its word.
SAID = {
    "en": (
        "Takings",
        "What the customers paid for the repairs, added up.",
        "From the Takings, repairs called off are left out.",
        "From the Takings, repairs under warranty are left out.",
    ),
    "ko": (
        "수리 매출",
        "고객이 낸 수리비를 모두 더한 값.",
        "수리 매출에서 취소된 수리는 뺀다.",
        "수리 매출에서 보증 수리는 뺀다.",
    ),
    "ja": (
        "修理売上",
        "お客様が支払った修理代の合計。",
        "修理売上から取り消された修理を除く。",
        "修理売上から保証修理を除く。",
    ),
}
# What each of the two leaves out, as the reading of them writes it.
OFF = {"table": "dw.repairs", "column": "state", "op": "!=", "value": "C"}
COVERED = {"table": "dw.repairs", "column": "covered", "op": "!=", "value": "Y"}


class World:
    """A guide that defines a figure, published, and what is published beside it; each document
    read as the product reads it once it is analysed, a model computing the rules it is given."""

    def __init__(
        self,
        monkeypatch,
        lang: str,
        collections: Any = None,
        *,
        rules_itself: bool = False,
        is_held: bool = True,  # else no reading of the figure is, and the guide rules nothing of it
    ) -> None:
        self.word, self.says, self.off, self.covered = SAID[lang]
        self.is_held = is_held
        if collections is None:
            self.documents = InMemoryDocumentRepository()
            files, heads = InMemoryDocumentFiles(), InMemoryCollectionRepository()
        else:
            self.documents, files, heads = (
                collections.documents,
                collections.files,
                collections.records,
            )
        self.shown = VisibleDocuments(self.documents, heads)
        self.reader = CalculationReader(files, self.documents, "synthetic", object)
        self.pipeline: DocumentPipeline
        self.pipeline, self.records = publishing(self.reader, KNOWN)
        self.pipeline.source_knowledge = SimpleNamespace(collections=heads)
        self.usable = usable_documents(self.shown, self.records)
        self.asked: list[str] = []
        self.started: list[str] = []
        self.gone = DocumentsGone(self.records, self.shown, self._start)
        monkeypatch.setattr(module.dc, "read", self._read)
        self.publish("guide", {self.off: self.word} if rules_itself else {})

    def _start(self, project: str, document: str) -> None:
        self.started.append(document)
        self.pipeline.bearings_round(project, document)

    def _read(self, _client, _model, _snapshot, d, _others, _shown, rules, **_: Any) -> Any:
        self.asked.append(d.word)
        if not self.is_held:
            return ReadCalculation(why="readings_apart")
        leaves = {self.off: OFF, self.covered: COVERED}
        carried = [n for n, rule in enumerate(rules, 1) if rule.says in leaves]
        rows = list(leaves[says] for says in dict.fromkeys(rules[n - 1].says for n in carried))
        fee = {"expression": {"column": {"table": "dw.repairs", "column": "fee"}}}
        made = {"table": "dw.repairs", "aggregation": "sum", "label": d.word, "filters": rows} | fee
        by = {"id": document_id(d.document_id, d.word), "term": d.word, "kind": "measures"}
        whole = {"table": "dw.repairs", "words": "-", "whole": True, "measures": [made]}
        return ReadCalculation(held={**by, **whole, "figure": None}, carried=carried)

    def publish(self, document: str, rules: dict[str, str], stored: bool = True) -> None:
        """The guide as it defines the figure and rules of it; any other as it defines a thing of
        its own and rules of the figure in passing."""
        if stored:
            self.documents.put_new(published(document))
        if document == "guide":
            each = {"A repair is one visit.": self.word, **rules}
            ruled(self.reader, document, each, self.says)
        else:
            ruled(
                self.reader, document, rules or {"A bench is cleaned daily.": "Bench"}, "A bench."
            )
        if document != "guide" or not self.is_held:
            self._of_nothing_it_defines(document)
        analysis = load_analysis(self.reader.files, "p", document, 1)
        self.pipeline._after_publish(self.documents.get("p", document), analysis)

    def _of_nothing_it_defines(self, document: str) -> None:
        key = bearings_key("p", document, 1)
        kept = json.loads(self.reader.files.get_json(key))
        kept["bearings"] = [b | {"on": []} for b in kept["bearings"]]
        self.reader.files.put_json(key, json.dumps(kept))

    def given(self) -> str | list[str]:
        """What a question is given of the word: the columns its rows are left out by, of a figure
        computed; or that it is its document's words."""
        held = pending(self.records, "p", usable=self.usable)
        view, theirs = held_in_view(KNOWN, held, whole=True, reads=lambda _: True)
        [d] = [d for d in theirs if d.word == self.word]
        if (read := as_read(view, d, theirs)) is None:
            assert d.read_as_words and d.meaning == self.says
            return "its words"
        return [c.column for c in read.measures[0].filters]


@pytest.mark.parametrize("lang", SAID)
def test_a_rule_of_a_memo_that_is_deleted_is_no_part_of_a_guide_s_figure(monkeypatch, lang):
    world = World(monkeypatch, lang)
    assert world.given() == []
    world.publish("memo", {world.off: "Bench"})
    assert world.given() == ["state"]
    world.documents.withdraw(world.documents.get("p", "memo"))
    assert world.given() == "its words"
    # The guide read again, no one else: by what it says alone, as before the memo.
    world.asked.clear()
    world.gone("p")
    assert world.given() == [] and world.started == ["guide"]
    world.gone("p")
    assert world.started == ["guide"]


@pytest.mark.parametrize("lang", SAID)
@pytest.mark.parametrize("change", ["ruled otherwise", "ruled no more", "left out"])
def test_a_rule_of_a_page_that_an_import_replaced_is_no_part_of_it(
    monkeypatch,
    service,  # noqa: F811
    lang,
    change,
):
    """The page is stored as it was, analysed, and nobody is shown it: neither a question nor the
    guide read again is told its rule."""
    world = World(monkeypatch, lang, service)
    now: dict[str, str] = {world.off: "Bench"}
    analyse: Callable[..., None] = service.queue.run

    def run(document: Any) -> None:
        analyse(document)
        world.publish(document.id, now if document.source.path == "memo.md" else {}, stored=False)

    service.queue.run = run
    head, first = prepared(service, {"memo.md": f"# Memo\n{world.off}", "how.md": "# How\n-"})
    analyzed(service, first)
    [old] = [d for d in service.visible("p") if d.source and d.source.path == "memo.md"]
    assert world.given() == ["state"]
    now = {world.covered: "Bench"} if change == "ruled otherwise" else {}
    files = {"how.md": "# How\n-", "memo.md": f"# Memo\nof {change}"}
    if change == "left out":
        del files["memo.md"]
    _, second = prepared(service, files, head.id)
    analyzed(service, second, removals=["memo.md"] if change == "left out" else [])
    assert old.id not in {d.id for d in service.visible("p")}
    assert world.documents.get("p", old.id).status == "analyzed"
    # Read with the page now in its place as that was published; else its words, until it is.
    left = change != "ruled otherwise"
    assert world.given() == ("its words" if left else ["covered"])
    world.gone("p")
    assert world.started == (["guide"] if left else [])
    assert world.given() == ([] if left else ["covered"])
    world.pipeline.register_again("p", "guide")
    assert world.given() == ([] if left else ["covered"])


@pytest.mark.parametrize("ends", ["cancelled", "failed", "overdue"])
def test_a_rule_of_a_page_an_import_given_up_had_brought_is_no_part_of_it(
    monkeypatch,
    service,  # noqa: F811
    ends,
):
    """And the import that takes them away has what was read with them read again."""
    world = World(monkeypatch, "en", service)
    service.documents_gone = world.gone
    head, first = prepared(service, {"how.md": "# How\n-"})
    analyzed(service, first)
    _, second = prepared(service, {"how.md": "# How\n-", "memo.md": "# Memo\nx"}, head.id)
    second = service.confirm("p", second.id, second.version, [])
    [page] = [u["document_id"] for u in service.manifest(second)["units"] if u["path"] == "memo.md"]
    whole = world.documents.get("p", page).model_copy(
        update={"status": "analyzed", "analysis_version": 1, "sha256": "b" * 64}
    )
    world.documents.put(whole)
    world.publish(page, {world.off: "Bench"}, stored=False)
    assert world.given() == ["state"]
    event = {"project_id": "p", "import_id": second.id, "token": second.run_token}
    told: list[tuple[str, str]] = []
    service.source_knowledge = SimpleNamespace(reconcile_collection=lambda *of: told.append(of))
    if ends == "cancelled":
        service.cancel("p", second.id, second.version)
    elif ends == "failed":
        service.fail({**event, "error": "The model was gone."})
    else:
        ago = datetime.now(UTC) - timedelta(days=99)
        service.records.put_import(second.model_copy(update={"started_at": ago}), second.version)
        assert service.imported("p", second.id).phase == "failed"
    assert told == [("p", head.id)]
    assert world.started == ["guide"]
    assert world.given() == []


@pytest.mark.parametrize("stopped", [False, True])
def test_the_import_that_takes_a_page_away_has_what_was_read_with_it_read_again(
    monkeypatch,
    service,  # noqa: F811
    stopped,
):
    """At its last step, or where that `stopped` with the import the collection's already, as
    the state machine calls it again."""
    world = World(monkeypatch, "en", service)
    service.documents_gone = world.gone
    analyse = service.queue.run

    def run(document: Any) -> None:
        analyse(document)
        memo = document.source.path == "memo.md"
        world.publish(document.id, {world.off: "Bench"} if memo else {}, stored=False)

    service.queue.run = run
    head, first = prepared(service, {"memo.md": f"# Memo\n{world.off}", "how.md": "# How\n-"})
    analyzed(service, first)
    assert world.given() == ["state"] and world.started == []
    if stopped:
        service.documents_gone = None
    _, second = prepared(service, {"how.md": "# How\n-"}, head.id)
    second = analyzed(service, second, removals=["memo.md"])
    assert world.started == ([] if stopped else ["guide"])
    assert world.given() == ("its words" if stopped else [])
    # Called again: nothing is left to read, where it was read.
    service.documents_gone = world.gone
    event = {"project_id": "p", "import_id": second.id, "token": second.run_token}
    assert service.finish(event) == {"done": True, "documents": 1}
    assert world.started == ["guide"] and world.given() == []


@pytest.mark.parametrize("lang", SAID)
def test_what_a_replaced_page_defines_is_no_second_definition_of_the_word(service, lang):  # noqa: F811
    """A wiki page that defines a word, imported again with the definition changed: a question had
    the one before and the one now, and was given neither."""
    word, says, *_ = SAID[lang]
    records = InMemoryExpansionRepository()

    def register(document: str, column: str) -> None:
        read = {"mapped": True, "table": "dw.repairs", "column": column}
        of = {"document_id": document, "candidate_id": f"c-{column}", "structure": read}
        _keep_pending(records, "p", said(word, f"{says} ({column})", usable=True, **of))
        key = f"CANDIDATE#c-{column}"
        records.transact("p", {key: None}, {key: {"status": "open"}})

    usable = usable_documents(VisibleDocuments(service.documents, service.records), records)
    head, first = prepared(service, {"memo.md": "# Memo\nOne"})
    analyzed(service, first)
    [old] = service.visible("p")
    register(old.id, "state")
    assert [d.document_id for d in pending(records, "p", usable=usable)] == [old.id]
    _, second = prepared(service, {"memo.md": "# Memo\nTwo"}, head.id)
    analyzed(service, second)
    [now] = service.visible("p")
    register(now.id, "covered")
    assert now.id != old.id and service.documents.get("p", old.id).status == "analyzed"
    assert [d.document_id for d in pending(records, "p", usable=usable)] == [now.id]


def test_a_page_and_the_one_replacing_it_are_one_document_while_the_import_is_under_way(
    service,  # noqa: F811
):
    """Of the two, asked of together, the one a person is shown; the other alone is there until
    its import is the collection's."""
    head, first = prepared(service, {"memo.md": "# Memo\nOne"})
    analyzed(service, first)
    [old] = service.visible("p")
    _, second = prepared(service, {"memo.md": "# Memo\nTwo"}, head.id)
    second = service.confirm("p", second.id, second.version, [])
    [new] = [u["document_id"] for u in service.manifest(second)["units"]]
    shown = VisibleDocuments(service.documents, service.records)
    assert [d.id for d in shown.among("p", [old.id, new])] == [old.id]
    done = {"status": "analyzed", "analysis_version": 1}
    service.documents.put(service.documents.get("p", new).model_copy(update=done))
    assert [d.id for d in shown.among("p", [old.id, new])] == [new]
    assert [d.id for d in shown.among("p", [new, "nobody's"])] == [new]
    # Of none, nothing is read.
    nowhere: Any = None
    assert VisibleDocuments(nowhere, nowhere).among("p", []) == []


def test_what_a_page_nobody_is_shown_defines_is_read_again_by_no_rule():
    """Its definitions are registered still: another document that rules of their word has none of
    them to change."""
    word, says, rule, _ = SAID["en"]
    records = registered(
        [
            said(word, says, kind="metric", document_id=at, candidate_id=f"c-{at}")
            for at in ("guide", "replaced")
        ]
    )
    ruled_by = (records, published("memo"), KNOWN, unplaced, [rule])
    assert counted_with(*ruled_by) == ["guide", "replaced"]
    assert counted_with(*ruled_by, lambda _project, _asked: {"guide"}) == ["guide"]


def test_a_document_is_read_with_the_others_as_one_listing_of_them_gives_them(monkeypatch):
    """However many of its definitions are read, and rules of others looked through: one listing
    for each document whose calculations are read, and the others are never looked up apart."""
    world = World(monkeypatch, "en")
    world.publish("memo", {world.off: "Bench"})
    world.publish("notes", {"The bench is by the door.": "Bench"})
    listed: list[str] = []
    looked: list[str] = []

    class Seen(VisibleDocuments):
        def list(self, project_id: str, **more: Any) -> Any:
            listed.append(project_id)
            return super().list(project_id, **more)

        def get(self, project_id: str, document_id: str) -> Any:
            looked.append(document_id)
            return super().get(project_id, document_id)

    seen = Seen(world.documents, InMemoryCollectionRepository())
    [guide] = [d for d in pending(world.records, "p") if d.document_id == "guide"]
    reader = CalculationReader(world.reader.files, seen, "synthetic", object)
    [read] = reader(KNOWN, [guide], world.records)
    assert read.calculation is not None and read.calculation.taken_from == ["memo"]
    assert listed == ["p"] and set(looked) == {"guide"}


def test_a_document_nobody_is_shown_any_more_is_not_read(monkeypatch):
    """A round begun for it while it was there: no model is asked of what it says."""
    world = World(monkeypatch, "en")
    [guide] = pending(world.records, "p")
    guide = guide.model_copy(update={"calculation": None})

    def read_anew() -> list[DocumentDefinition]:
        files = world.reader.files.items
        world.reader.files.items = {k: v for k, v in files.items() if "/calculations/" not in k}
        world.asked.clear()
        # What it states before any of it is registered: nobody decided against it.
        return world.reader(KNOWN, [guide], InMemoryExpansionRepository())

    [read] = read_anew()
    assert read.calculation is not None and world.asked == [world.word]
    world.documents.withdraw(world.documents.get("p", "guide"))
    assert read_anew() == [guide] and world.asked == []


def test_a_term_adopted_from_a_page_that_was_replaced_is_read_beside_no_definition(monkeypatch):
    """The page in its place says what its word is now, and is read; the term is a person's, and
    a question's as it was."""
    world = World(monkeypatch, "en")
    bench = said("Bench", "Where a repair is made.", document_id="page", document_name="Page")
    term = TermKnowledge(
        term=bench.word,
        meaning=bench.meaning,
        added_by="owner",
        added_at=NOW,
        source="document:page",
        document_definition=bench.model_dump(mode="json"),
    )
    view = KNOWN.model_copy(update={"terms": [term]})
    beside: list[list[str]] = []

    def read(_client, _model, _snapshot, _d, others, _shown, _rules, **_: Any) -> Any:
        beside.append([o.word for o in others])
        return ReadCalculation(why="missing")

    monkeypatch.setattr(module.dc, "read", read)
    guide = said(world.word, f"{world.says} By the Bench.", kind="metric", candidate_id="c")
    ruled(world.reader, "guide", {"A repair is one visit.": world.word}, guide.meaning)
    world.documents.put_new(published("page"))
    ruled(world.reader, "page", {"A bench is cleaned daily.": "Bench"}, bench.meaning)
    world.reader(view, [guide], registered([guide]))
    world.documents.withdraw(world.documents.get("p", "page"))
    world.reader(view, [guide], registered([guide]))
    assert beside == [["Bench"], []]


def test_a_page_that_was_replaced_is_no_document_a_memo_changes(monkeypatch, service):  # noqa: F811
    """What it defines is read again for no memo that rules of its word, and is among the
    definitions the project's people are shown no more."""
    world = World(monkeypatch, "en", service)
    head, first = prepared(service, {"how.md": "# How\n-"})
    analyzed(service, first)
    [page] = [d for d in service.visible("p") if d.id != "guide"]
    [guide] = [d for d in pending(world.records, "p") if d.document_id == "guide"]
    theirs = guide.model_copy(update={"document_id": page.id, "candidate_id": "c-page"})
    _keep_pending(world.records, "p", theirs)
    key = "CANDIDATE#c-page"
    world.records.transact("p", {key: None}, {key: {"status": "open"}})
    memo = published("memo")
    world.documents.put_new(memo)
    ruled(world.reader, "memo", {world.off: "Bench"}, "A bench.")
    assert sorted(world.pipeline._changed_by(memo)) == sorted(["guide", page.id])

    def defining() -> set[str]:
        intake, shown = world.pipeline.expansion, world.pipeline._shown
        return {d.document_id for d in intake.definitions("p", shown)}

    assert defining() == {"guide", page.id}
    _, second = prepared(service, {"how.md": "# How\nother"}, head.id)
    analyzed(service, second)
    assert world.pipeline._changed_by(memo) == ["guide"] and defining() == {"guide"}


# What a paper says of the figure in passing, ruling nothing of it.
IN_PASSING = {
    "en": "The Takings are put in the safe every evening.",
    "ko": "수리 매출은 저녁마다 금고에 넣는다.",
    "ja": "修理売上は毎晩金庫に入れる。",
}


@pytest.mark.parametrize("lang", SAID)
def test_a_paper_that_rules_nothing_of_a_figure_keeps_nobody_from_what_its_guide_rules(
    monkeypatch, lang
):
    """The guide says which repairs its figure leaves out, and the paper is read beside it. Who
    may read the guide alone is given the figure as the guide rules it, before the paper is there
    and after; but not one that a memo they may not read rules too."""
    world = World(monkeypatch, lang, rules_itself=True)
    fees = {"mapped": True, "table": "dw.repairs", "column": "fee", "aggregation": "sum"}

    def given(*reads: str) -> list[str] | None:
        """The columns its rows are left out by for who may read these, its sentence read whole;
        None where they are given no more than that."""
        held = [
            d.model_copy(update={"structure": fees, "usable": True, "read_as_words": False})
            for d in pending(world.records, "p", usable=world.usable)
            if d.word == world.word
        ]
        _, theirs = held_in_view(KNOWN, held, whole=False, reads=lambda at: at in reads)
        [d] = theirs
        read = as_read(KNOWN, d, theirs)
        return None if read is None else [c.column for c in read.measures[0].filters]

    assert given("guide") == world.given() == ["state"]
    world.publish("evening", {IN_PASSING[lang]: "Bench"})
    assert given("guide") == given("guide", "evening") == world.given() == ["state"]
    world.publish("memo", {world.covered: "Bench"})
    assert world.given() == given("guide", "memo") == ["state", "covered"]
    assert given("guide") is None
    # Each was read with it.
    [d] = [d for d in pending(world.records, "p") if d.word == world.word]
    assert d.calculation.rules_of == {"guide": 1, "evening": 1, "memo": 1}


@pytest.mark.parametrize("lang", SAID)
def test_a_figure_no_rule_bears_on_is_its_sentence_where_its_reading_was_not_held(
    monkeypatch, lang
):
    """2026-12-27: read to a sum by its sentence, and to two things by the readings made beside,
    a figure was given in its words alone, though no document says more of it: the writer that
    named no word for the sum it wrote was refused, 740 being right. Once a memo rules of it, its
    sentence is less than what is said of it."""
    world = World(monkeypatch, lang, is_held=False)
    fees = {"mapped": True, "table": "dw.repairs", "column": "fee", "aggregation": "sum"}

    def given(*reads: str) -> str:
        """How the figure is given to who may read these, or to who may read everything."""
        for d in listed(world.records, "p"):
            whole = {"structure": fees, "usable": True, "read_as_words": False}
            if d.word == world.word:
                _keep_pending(world.records, "p", d.model_copy(update=whole))
        found = pending(world.records, "p", usable=world.usable)
        found = [d for d in found if d.word == world.word]
        view, [d] = held_in_view(KNOWN, found, whole=not reads, reads=lambda at: at in reads)
        assert as_read(view, d, [d]) is None
        return "its sentence" if d.structure == fees and d.usable else "its words"

    assert given() == given("guide") == "its sentence"
    world.publish("memo", {world.off: "Bench"})
    assert given() == given("guide", "memo") == "its words"
    world.documents.withdraw(world.documents.get("p", "memo"))
    world.publish("guide", {}, stored=False)
    assert given() == given("guide") == "its sentence"


def held_with(
    document: str, of: list[str] | None, read: dict[str, int], **more: Any
) -> DocumentDefinition:
    calculation = ReadCalculation(held={"id": "x"}, taken_from=of, rules_of=read)
    return said(
        f"Figure of {document}", "As it says.", kind="metric", document_id=document,
        candidate_id=f"c-{document}", calculation=calculation, **more,
    )  # fmt: skip


# What a release before it was kept what a calculation is taken from knows of one.
RELEASED = {"pair", "held", "why", "detail", "lacks", "left_out", "written_with"}


@pytest.mark.parametrize("lang", SAID)
def test_a_figure_written_again_without_what_it_was_taken_from_is_its_words(monkeypatch, lang):
    """2026-12-27: that release, put back for a while, leaves out what it does not know wherever it
    writes a definition again. Whose rule the figure is counted by is not known then, nor whether
    that document is there: it is the guide's words until it is read again."""

    def written_again(world: World) -> None:
        for d in pending(world.records, "p"):
            kept = d.calculation.model_dump(mode="json", include=RELEASED)
            again = {"calculation": ReadCalculation.model_validate(kept)}
            _keep_pending(world.records, "p", d.model_copy(update=again))

    world = World(monkeypatch, lang)
    world.publish("memo", {world.off: "Bench"})
    assert world.given() == ["state"]
    written_again(world)
    assert world.given() == "its words"
    world.gone("p")
    assert world.given() == ["state"] and world.started == ["guide"]
    # One the guide's own rules make is the guide's, whoever writes it.
    world = World(monkeypatch, lang, rules_itself=True)
    written_again(world)
    assert world.given() == ["state"]
    world.gone("p")
    assert world.started == []


def test_what_is_read_again_is_what_took_something_from_one_that_is_gone():
    """Not what was only read with it; and all that was, where what it took was not kept. Nor of a
    document that is gone itself."""
    took = held_with("took", ["memo"], {"took": 1, "memo": 1})
    beside = held_with("beside", [], {"beside": 1, "memo": 1})
    before = held_with("before", None, {"before": 1, "memo": 1})
    own = held_with("own", None, {})
    gone = held_with("gone", ["memo"], {"gone": 1, "memo": 1})
    records = registered([took, beside, before, own, gone])
    there = {"took", "beside", "before", "own"}
    asked: list[set[str]] = []

    def usable(_project: str, documents: Any) -> set[str]:
        asked.append({*documents})
        return there

    assert read_with_one_gone(records, "p", usable) == ["before", "took"]
    held = {d.document_id: d.calculation for d in pending(records, "p", usable=usable)}
    assert held.keys() == there
    # The memo asked of, which defines nothing itself.
    assert asked == [{"took", "before", "gone", "memo"}, {*there, "gone", "memo"}]
    assert held["beside"] == beside.calculation and held["own"] == own.calculation
    for of, was in (("took", took), ("before", before)):
        now = held[of]
        assert now.held is None and now.why == "rules_unread"
        # Whose it was is told the same, for who may not read one of them.
        assert now.stands_on == was.calculation.stands_on
    there |= {"memo"}
    assert read_with_one_gone(records, "p", usable) == []
    rows = {r.data["definition"]["document_id"] for r in records.page("p", PENDING)[0]}
    assert rows == {"took", "beside", "before", "own", "gone"}


def test_one_whose_rule_is_gone_is_its_words_for_who_may_not_read_who_defines_a_word_of_it():
    """As for everyone: its sentence is less than what it was read with, and is no figure of it.
    Who may not read the one that ruled of it is given it as before any rule was read."""
    fee = {"table": "dw.repairs", "column": "fee", "aggregation": "sum"}
    taken = {"taken_from": ["memo", "manual"], "words_from": ["manual"]}
    read = ReadCalculation(held={"id": "x"}, rules_of={"guide": 1, "memo": 1}, **taken)
    took = held_with("guide", None, {}, structure={"mapped": True, **fee}, usable=True)
    records = registered([took.model_copy(update={"calculation": read})])
    left = pending(records, "p", usable=lambda _project, asked: {*asked} - {"memo"})
    for unread, as_words in (("manual", True), ("memo", False)):
        _, [d] = held_in_view(KNOWN, left, whole=False, reads=lambda at, no=unread: at != no)
        assert (d.structure is None, d.read_as_words) == (as_words, as_words)


def test_one_made_of_a_word_that_is_gone_is_read_again_but_where_someone_adopted_the_word():
    """Whether it may be used meanwhile, the word's definitions tell (document_calculation.
    as_read): it is left with what it was read as. A word adopted as a term is a person's, and
    a question is given it: read again, the figure would be one of a word nobody defines."""
    of_memo = {"taken_from": ["memo"], "rules_of": {"built": 1, "memo": 1}}
    of_memo["written_with"] = {"Settled": "0" * 16}
    held = {"held": {"id": "x"}, **of_memo}
    built = held_with("built", ["memo"], {}).model_copy(
        update={"calculation": ReadCalculation(**held, words_from=["memo"])}
    )
    ruled_too = held_with("ruled", ["memo"], {}).model_copy(
        update={"calculation": ReadCalculation(**held)}
    )
    settled = said("Settled", "Paid in full.", document_id="memo", candidate_id="c-memo")
    records = registered([built, ruled_too, settled])

    def usable(_project: str, asked: Any) -> set[str]:
        return {*asked} - {"memo"}

    assert read_with_one_gone(records, "p", usable) == ["built", "ruled"]
    left = {d.document_id: d.calculation for d in pending(records, "p", usable=usable)}
    assert left["built"] == built.calculation and left["ruled"].held is None
    key = "CANDIDATE#c-memo"
    records.transact("p", {key: records.get("p", key).revision}, {key: {"status": "adopted"}})
    assert read_with_one_gone(records, "p", usable) == ["ruled"]


def test_a_document_is_there_as_its_people_see_it_whatever_is_done_to_it_now():
    """Analysed again, it is as it was published until that is done; one no analysis of was ever
    published says nothing, and one whose reading was rejected neither."""
    documents = InMemoryDocumentRepository()
    whole = published("guide")
    documents.put_new(whole)
    documents.put_new(published("first").model_copy(update={"status": "processing"}))
    documents.put_new(published("rejected"))
    each = ("guide", "first", "rejected")
    records = registered([held_with(at, [], {at: 1}) for at in each])
    records.transact("p", {"SOURCE_BLOCK#rejected": None}, {"SOURCE_BLOCK#rejected": {}})
    usable = usable_documents(VisibleDocuments(documents, InMemoryCollectionRepository()), records)
    assert [d.document_id for d in pending(records, "p", usable=usable)] == ["guide"]
    again = {"status": "processing", "previous_publication": whole.publication()}
    documents.put(documents.get("p", "guide").model_copy(update=again))
    assert [d.document_id for d in pending(records, "p", usable=usable)] == ["guide"]


def test_a_reading_that_cannot_be_started_undoes_nothing(caplog):
    took = held_with("took", ["memo"], {"took": 1, "memo": 1})
    documents = InMemoryDocumentRepository()
    documents.put_new(published("took"))

    def start(_project: str, _document: str) -> None:
        raise TimeoutError("the worker did not answer")

    shown = VisibleDocuments(documents, InMemoryCollectionRepository())
    DocumentsGone(registered([took]), shown, start)("p")
    assert "document.calculations_of_one_gone_unread project=p" in caplog.text
