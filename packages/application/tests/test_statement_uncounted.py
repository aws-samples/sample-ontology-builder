"""Which rows a document's rules leave out of every figure is read once its calculations are,
compared with what those hold on the data, and kept beside its analysis; the comparison is made
again when they hold otherwise, the reading of other words or tables alone (application.documents.
statement_uncounted, document_pipeline)."""

import json
import logging
import sys
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
)
from application.documents.statement_bearings import CALL_RESERVE_S, WRITE_RESERVE_S, bearings_key
from application.documents.statement_uncounted import (
    left_of,
    load_uncounted,
    read_uncounted,
    told,
    uncounted_key,
)
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.analysis.athena import QueryFailed, QueryResult
from core.documents.bearings import PROMPT_VERSION as BEARINGS_VERSION
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, RuleLeft
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_uncounted import READINGS, TOOL, Counted, DocumentUncounted
from core.query.held import HeldDefinition

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_document_uncounted import BLANK, IN_NONE, OF_ONE, other, out
from test_rows_alike import Asks
from test_statement_units import of_no_unit
from test_uncounted_evidence import (
    ANSWERS,
    BLANKS,
    DONE,
    MARKS,
    PAGES,
    SCORE,
    SHEET_ROWS,
    SHEETS,
    SURVEY,
)

NOW = datetime(2026, 12, 29, tzinfo=UTC)
EACH_LANGUAGE = pytest.mark.parametrize("language", BLANK)
LEFT_OUT = "sheets.state IN ('X', 'T')"


def analysis(*texts: str, document: str = "d", version: int = 3) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id=document,
        version=version,
        content_version=2,
        created_at=NOW,
        model="reader",
        prompt_version="1",
        statements=[
            DocumentStatement(
                id=f"s{n}",
                kind="rule",
                text=text,
                evidence=Evidence(segment=0, start=0, end=len(text), quote=text),
            )
            for n, text in enumerate(texts)
        ],
    )


BOOK = analysis(BLANK["en"], OF_ONE["en"])
ONE = out(1, condition=LEFT_OUT)


def bear(
    files: InMemoryDocumentFiles, *every: bool, document: str = "d", version: int = 3
) -> InMemoryDocumentFiles:
    """What the reading before the calculations says of each statement of a book: that it says
    which rows are counted, of everything it defines or of some of it."""
    kept = {
        "project_id": "p",
        "document_id": document,
        "analysis_version": version,
        "model": "m",
        "prompt_version": BEARINGS_VERSION,
        "created_at": NOW.isoformat(),
        "bearings": [
            {"statement": f"s{n}", "role": "counts", "every": of} for n, of in enumerate(every)
        ],
    }
    files.put_json(bearings_key("p", document, version), json.dumps(kept))
    return files


def filed(*every: bool) -> InMemoryDocumentFiles:
    return bear(InMemoryDocumentFiles(), *(every or (True, False)))


def carries(
    *of: HeldDefinition, says: str = BLANK["en"], by_rows: bool | None = None, **more: Any
) -> list[DocumentDefinition]:
    """Definitions whose calculations carry a statement out; `by_rows`: whether they were told
    which rows it leaves out, where they say."""
    more, rule = {"document_id": "d", **more}, RuleLeft(says=says)
    return [
        DocumentDefinition(
            word=held.term,
            meaning="m",
            calculation=ReadCalculation(
                held=held.model_dump(mode="json"),
                in_it=[rule],
                rows_told=None if by_rows is None else [rule] if by_rows else [],
                rules_of={"d": 3},
            ),
            **more,
        )
        for held in of
    ]


TWO = carries(ANSWERS, PAGES)


def opened(*words: str, says: str = BLANK["en"], **more: Any) -> list[DocumentDefinition]:
    """Definitions that a statement rules, and that were left open."""
    asks = ReadCalculation(why="open", in_it=[RuleLeft(says=says)], rules_of={"d": 3})
    more = {"document_id": "d", **more}
    return [DocumentDefinition(word=w, meaning="m", calculation=asks, **more) for w in words]


class Client:
    """A model that gives every call these rules; `fails`: how many of its first do not
    answer."""

    def __init__(self, *rules: dict[str, Any], fails: int = 0):
        self.rules, self.fails = list(rules) or [ONE], fails
        self.asked: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def converse(self, **request: Any) -> dict[str, Any]:
        with self.lock:
            self.asked.append(request)
            if len(self.asked) <= self.fails:
                raise TimeoutError("throttled")
        use = {"toolUse": {"name": TOOL, "input": {"rules": self.rules}}}
        return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}


class Source:
    """The project's data; the queries it was asked, each of a source within so many bytes."""

    def __init__(self, rows: list[tuple] = SHEET_ROWS, fails: Exception | None = None):
        self.asks, self.fails = Asks({SHEETS: rows}, SURVEY), fails
        self.asked: list[tuple[str, str, int]] = []

    def __call__(self, source: str, sql: str, cap: int) -> QueryResult:
        self.asked.append((source, sql, cap))
        if self.fails is not None:
            raise self.fails
        found: QueryResult = self.asks(cap)(sql)
        return found


def no_model() -> Any:
    pytest.fail("a model was opened")


def no_query(*_: Any) -> QueryResult:
    pytest.fail("a source was asked")


def nothing() -> Any:
    pytest.fail("the knowledge was opened")


def read_of(
    files: InMemoryDocumentFiles,
    client: Any = None,
    source: Any = None,
    book: DocumentAnalysis = BOOK,
    definitions: Sequence[DocumentDefinition] = TWO,
    view: KnowledgeSnapshot | None = SURVEY,
    **more: Any,
) -> DocumentUncounted | None:
    opened = (lambda: client) if client is not None else no_model
    return read_uncounted(
        files, book, lambda: definitions, lambda: view, opened, "m", source, **more
    )


def is_left(
    files: InMemoryDocumentFiles,
    definitions: Sequence[DocumentDefinition] = TWO,
    book: DocumentAnalysis = BOOK,
    view: KnowledgeSnapshot = SURVEY,
) -> bool:
    return left_of(files, book, lambda: definitions, lambda: view).any


@EACH_LANGUAGE
def test_the_rows_in_no_figure_are_read_once_compared_and_kept_beside_the_analysis(
    language: str, caplog: pytest.LogCaptureFixture
):
    files, book = filed(), analysis(BLANK[language], OF_ONE[language])
    client, source = Client(out(1, IN_NONE[language], LEFT_OUT)), Source()
    given = carries(ANSWERS, PAGES, SCORE, says=BLANK[language])
    with caplog.at_level(logging.INFO):
        found = read_of(files, client, source, book, given)
    assert found is not None and len(client.asked) == READINGS
    assert (found.document_id, found.analysis_version, found.model) == ("d", 3, "m")
    assert found.kinds == {"s0": "uncounted"}
    [kept] = found.kept
    assert kept.data is not None and (kept.data.out, kept.data.only) == (2, ["voided_on"])
    assert kept.upheld and kept.by == ["Answers", "Pages", "Score"]
    assert kept.tables == [Counted(table=SHEETS), Counted(table=MARKS)]
    # Its table's source alone is asked, within what one table's measuring may scan.
    assert {s for s, _, _ in source.asked} == {"s"} and source.asked[0][2] == 2 * 1024**3
    assert uncounted_key("p", "d", 3).endswith("/analysis/v0003.uncounted.json")
    assert load_uncounted(files, "p", "d", 3) == found
    assert '"upheld": 1' in caplog.text and '"compared": ["read"]' in caplog.text
    # Read again with its next registration, nothing is asked.
    assert read_of(files, None, no_query, book, given) == found
    assert not is_left(files, given, book)


def test_the_model_is_asked_of_the_rule_alone_and_shown_no_calculation():
    client = Client()
    read_of(filed(), client, Source())
    told = [b["text"] for b in client.asked[0]["system"] if "text" in b]
    assert any(t.startswith("CATALOG") for t in told)
    [asked] = [b["text"] for b in client.asked[0]["messages"][0]["content"]]
    beside = [{"n": 1, "says": BLANK["en"]}, {"says": OF_ONE["en"]}]
    assert json.loads(asked) == {"sections": [{"heading": "", "statements": beside}]}
    assert not any("Answers" in t or "Pages" in t for t in [*told, asked])


def listing(names: dict[str, str], document: str = "d") -> DocumentDefinition:
    """What a document's own list of them calls the states of a sheet."""
    labels = [
        {"table": SHEETS, "column": "state", "value": code, "label": name}
        for code, name in names.items()
    ]
    return DocumentDefinition(
        word=f"State of a sheet in {document}",
        meaning=", ".join(f"{code}: {name}" for code, name in names.items()),
        document_id=document,
        document_name=f"{document}.md",
        structure={"mapped": True, "code_labels": labels},
    )


@EACH_LANGUAGE
def test_the_rule_is_read_by_the_names_the_documents_give_the_codes(language: str):
    """Where the source says of no code what it means, a document's list of them does, wherever in
    it that stands and in whichever of them."""
    files, book = filed(), analysis(BLANK[language], OF_ONE[language])
    called = {
        "en": {"X": "Blank", "T": "Trial"},
        "ko": {"X": "빈 답안지", "T": "시험용"},
        "ja": {"X": "白紙", "T": "試験用"},
    }[language]
    lists = [listing({"X": called["X"]}), listing({"T": called["T"]}, "e")]
    given = [*carries(ANSWERS, PAGES, says=BLANK[language]), *lists]
    client = Client(out(1, IN_NONE[language], LEFT_OUT))
    first = read_of(files, client, Source(), book, given)
    assert first is not None and first.kept[0].upheld
    told = [b["text"] for b in client.asked[0]["system"] if "text" in b]
    [catalog] = [t for t in told if t.startswith("CATALOG")]
    assert all(name in catalog for name in called.values())
    # In whatever order they are registered it is the same catalog; by another name it is not.
    assert not is_left(files, given[::-1], book)
    now = [*given[:2], listing({"X": "Lost"}), lists[1]]
    assert is_left(files, now, book)
    assert read_of(files, Client(other(1)), no_query, book, now) != first


def test_a_code_the_documents_name_and_no_row_holds_yet_is_one():
    """A state the business has a name for is no invented one."""
    ruled = Client(out(1, condition="sheets.state IN ('X', 'T', 'V')"))
    found = read_of(filed(), ruled, no_query)
    assert found is not None and not found.kept and found.apart == {"s0": "value_unheld"}
    given = [*TWO, listing({"V": "void"})]
    found = read_of(filed(), ruled, Source(), definitions=given)
    assert found is not None and found.kept[0].upheld


def test_a_document_that_says_so_of_nothing_opens_nothing():
    for files in (filed(False, False), InMemoryDocumentFiles()):
        assert read_uncounted(files, BOOK, nothing, nothing, no_model, "m", no_query) is None
        assert not left_of(files, BOOK, nothing, nothing).any
    # A project with no table has none to tell the rows on.
    for view in (None, SURVEY.model_copy(update={"tables": []})):
        assert read_of(filed(), None, no_query, view=view) is None


@pytest.mark.parametrize(
    "given",
    [
        [],
        TWO[:1],
        carries(ANSWERS, says="Another rule.") * 2,
        # Told its rows as they were read once: no word for it, and nothing waits for them.
        TWO[:1] + carries(PAGES, SCORE, by_rows=True),
    ],
)
def test_a_rule_fewer_than_two_calculations_carry_out_is_not_asked_of(
    given: list[DocumentDefinition],
):
    files = filed()
    assert read_of(files, None, no_query, definitions=given) is None
    assert load_uncounted(files, "p", "d", 3) is None and not is_left(files, given)
    # One word of two calculations is one.
    twice = carries(ANSWERS) + carries(DONE.model_copy(update={"term": ANSWERS.term}))
    assert read_of(files, None, no_query, definitions=twice) is None


@pytest.mark.parametrize("other_now", ["words", "rules", "tables"])
def test_of_other_words_rules_or_tables_it_is_read_again(other_now: str):
    files = filed()
    first = read_of(files, Client(), Source())
    book, view, given = BOOK, SURVEY, TWO
    if other_now == "words":
        said = "Blank and trial sheets are in none of our figures."
        book, given = analysis(said, OF_ONE["en"]), carries(ANSWERS, PAGES, says=said)
    if other_now == "rules":
        bear(files, True, True)
    if other_now == "tables":
        now = SURVEY.table(SHEETS).model_copy(update={"label": "Papers"})
        tables = [now if t.id == SHEETS else t for t in SURVEY.tables]
        view = SURVEY.model_copy(update={"tables": tables})
    assert is_left(files, given, book, view)
    # What was read of the others stays until it is answered.
    assert read_of(files, Client(fails=9), no_query, book, given, view) == first
    client = Client()
    again = read_of(files, client, Source(), book, given, view)
    assert len(client.asked) == READINGS and first is not None and again is not None
    assert again.basis != first.basis and load_uncounted(files, "p", "d", 3) == again


def test_a_document_that_says_so_of_nothing_it_did_keeps_nothing_of_it():
    """Its tables others now, and nothing left that two calculations carry out."""
    files = filed()
    assert read_of(files, Client(), Source()) is not None
    now = SURVEY.table(SHEETS).model_copy(update={"label": "Papers"})
    view = SURVEY.model_copy(
        update={"tables": [now if t.id == SHEETS else t for t in SURVEY.tables]}
    )
    found = read_of(files, None, no_query, definitions=[], view=view)
    assert found is not None and (found.kept, found.kinds) == ([], {})
    assert not is_left(files, [], view=view)


def test_calculations_that_hold_otherwise_are_compared_with_what_was_read_before():
    """No model is asked: the rule says what it did. Of fewer than two nothing is asked of the
    data either, and what they said stands no longer."""
    files = filed()
    first = read_of(files, Client(), Source())
    assert first is not None and first.kept[0].upheld
    against = [*TWO, *carries(BLANKS)]
    assert is_left(files, against)
    found = read_of(files, None, Source(), definitions=against)
    assert found is not None and found.kept[0].data is not None
    assert (found.kept[0].data.counted, found.kept[0].upheld) == (1, False)
    assert not is_left(files, against)
    source = Source()
    found = read_of(files, None, source, definitions=TWO[:1])
    assert found is not None and (found.kept[0].by, found.kept[0].data) == (["Answers"], None)
    assert not found.kept[0].upheld and source.asked == [] and not is_left(files, TWO[:1])
    # One that counts those rows whatever they are takes the rule for another.
    every = HeldDefinition.model_validate(
        {
            **ANSWERS.model_dump(mode="json"),
            "id": "doc:every",
            "term": "Every sheet",
            "measures": [{"aggregation": "count", "table": SHEETS, "label": "n"}],
        }
    )
    found = read_of(files, None, source, definitions=[*TWO, *carries(every)])
    assert found is not None and (found.kept[0].by, found.kept[0].tables) == ([], [])
    assert not found.kept[0].upheld and source.asked == []
    # As it was again, it is as it was; and one more that says the same is named with them.
    again = read_of(files, None, Source())
    assert again is not None and again.kept == first.kept
    more = [*TWO, *carries(ANSWERS.model_copy(update={"id": "doc:more", "term": "Replies"}))]
    again = read_of(files, None, Source(), definitions=more)
    assert again is not None and again.kept[0].by == ["Answers", "Pages", "Replies"]


# ---- a definition left open for want of the rows ------------------------------------------------


@EACH_LANGUAGE
def test_a_rule_that_a_definition_left_open_is_ruled_by_is_read_and_its_rows_are_counted(
    language: str, caplog: pytest.LogCaptureFixture
):
    """No calculation carries it out: how many rows there are of it is all that is asked."""
    files, book = filed(), analysis(BLANK[language], OF_ONE[language])
    given = opened("Answers", says=BLANK[language])
    client, source = Client(out(1, IN_NONE[language], LEFT_OUT)), Source()
    with caplog.at_level(logging.INFO):
        found = read_of(files, client, source, book, given)
    assert found is not None and len(client.asked) == READINGS and len(source.asked) == 1
    [kept] = found.kept
    assert (kept.said, kept.by, kept.tables) == (LEFT_OUT, [], [])
    assert kept.data is not None and (kept.data.rows, kept.data.out) == (5, 2)
    assert kept.told and not kept.upheld and '"told": 1' in caplog.text
    assert told(found, book, given) == {("s0", LEFT_OUT)}
    # With its next registration nothing is asked.
    assert read_of(files, None, no_query, book, given) == found
    assert not is_left(files, given, book)


def test_rows_told_once_are_told_on_and_what_is_held_by_them_bears_nothing_out():
    """However many of those left open are held then, by the rule or with nothing of it in them:
    each is read with the rows again when its document is registered. As they waited for them they
    were told them, though nothing kept of what they hold says so."""
    files = filed()
    first = read_of(files, Client(), Source(), definitions=opened("Answers", "Pages"))
    assert first is not None and first.kept[0].told and len(first.kept[0].told_to) == 2
    for given in (carries(ANSWERS), [], TWO, carries(ANSWERS, PAGES, by_rows=True)):
        # As when they waited: nothing is asked, and nothing of it is other.
        assert not is_left(files, given)
        found = read_of(files, None, no_query, definitions=given)
        assert found == first and not found.kept[0].upheld and found.kept[0].by == []
        assert told(found, BOOK, given) == set()  # nothing waits for them now
    # Two that were not told them bear it out, and it is told on: two others, or those that waited
    # where they were read without them since.
    for given in ([*TWO, *carries(DONE, SCORE)], carries(ANSWERS, PAGES, by_rows=False)):
        assert is_left(files, given)
        found = read_of(files, None, Source(), definitions=given)
        assert found is not None and found.kept[0].upheld and found.kept[0].told
        assert found.kept[0].by == [d.word for d in given[-2:]]
        assert found.kept[0].told_to == first.kept[0].told_to
    # A rule nobody waited for is told to nobody.
    never = read_of(filed(), Client(), Source())
    assert told(never, BOOK, TWO) == told(None, BOOK, opened("Answers")) == set()
    assert never is not None and never.kept[0].told_to == []


# A rule that leaves the trial sheets out, and says that the blank ones count.
TRIAL_ALONE = {
    "en": (
        "Only trial sheets are in none of our figures. Blank sheets are counted.",
        "Only trial sheets are in none of our figures",
    ),
    "ko": (
        "시험용 답안지만 모든 집계에서 뺀다. 빈 답안지는 센다.",
        "시험용 답안지만 모든 집계에서 뺀다",
    ),
    "ja": (
        "試験用の答案だけはどの集計にも入れない。白紙の答案は数える。",
        "試験用の答案だけはどの集計にも入れない",
    ),
}


@EACH_LANGUAGE
def test_a_misreading_told_to_two_is_no_proof_of_itself(language: str):
    """Both readers of the rule leave the blank sheets out too (2026-12-30 review)."""
    says, quote = TRIAL_ALONE[language]
    files, book = filed(True), analysis(says)
    waits = opened("Answers", "Pages", says=says)
    first = read_of(files, Client(out(1, quote, LEFT_OUT)), Source(), book, waits)
    assert first is not None and told(first, book, waits) == {("s0", LEFT_OUT)}
    # Those that waited, and one of another document that was told them when it was read.
    later = carries(SCORE, says=says, by_rows=True, document_id="e")
    later[0].calculation.in_it[0].of = later[0].calculation.rows_told[0].of = ["d"]
    given = [*carries(ANSWERS, PAGES, says=says, by_rows=True), *later]
    found = read_of(files, None, no_query, book, given)
    assert found == first and not found.kept[0].upheld
    # What the words alone were read to counts the blank ones: it is told to nobody then.
    trial = {"table": SHEETS, "column": "state", "op": "=", "value": "T"}
    words = {**ANSWERS.model_dump(mode="json"), "id": "doc:in", "term": "Handed in"}
    counts = {"aggregation": "count", "table": SHEETS, "filters": [{"none_of": [trial]}]}
    by_words = HeldDefinition.model_validate({**words, "measures": [{**counts, "label": "n"}]})
    given += carries(by_words, says=says)
    found = read_of(files, None, Source(), book, given)
    assert found is not None and found.kept[0].by == ["Handed in"]
    assert found.kept[0].data is not None and found.kept[0].data.counted == 1
    assert not found.kept[0].upheld and not found.kept[0].told


@EACH_LANGUAGE
def test_a_rule_borne_out_by_others_is_of_the_tables_that_those_told_its_rows_count_too(
    language: str,
):
    files, book = filed(), analysis(BLANK[language], OF_ONE[language])
    says = BLANK[language]
    own, waits = carries(ANSWERS, PAGES, says=says), opened("Score", says=says)
    client = Client(out(1, IN_NONE[language], LEFT_OUT))
    first = read_of(files, client, Source(), book, [*own, *waits])
    assert first is not None and first.kept[0].upheld and first.kept[0].told
    assert first.kept[0].tables == [Counted(table=SHEETS)]
    given = [*own, *carries(SCORE, says=says, by_rows=True)]
    found = read_of(files, None, Source(), book, given)
    assert found is not None and found.kept[0].upheld and found.kept[0].by == ["Answers", "Pages"]
    assert found.kept[0].tables == [Counted(table=SHEETS), Counted(table=MARKS)]


@pytest.mark.parametrize("by_rows", [False, True])
def test_a_rule_whose_rows_were_told_is_asked_of_again_with_other_tables(by_rows: bool):
    """Nothing but what is held by them says it: they are to be told on, as it is read now."""
    files = filed()
    assert read_of(files, Client(), Source(), definitions=opened("Answers", "Pages"))
    now = SURVEY.table(SHEETS).model_copy(update={"label": "Papers"})
    tables = [now if t.id == SHEETS else t for t in SURVEY.tables]
    view = SURVEY.model_copy(update={"tables": tables})
    given, client = carries(ANSWERS, PAGES, by_rows=by_rows), Client()
    assert is_left(files, given, view=view)
    found = read_of(files, client, Source(), definitions=given, view=view)
    assert len(client.asked) == READINGS and found is not None and found.kept[0].told


@pytest.mark.parametrize("rows", [SHEET_ROWS[:3], SHEET_ROWS[3:], []])
def test_rows_the_data_has_none_of_or_no_other_than_are_not_told(rows: list[tuple]):
    files, given = filed(), opened("Answers", "Pages")
    found = read_of(files, Client(), Source(rows), definitions=given)
    assert found is not None and found.kept[0].data is not None
    assert found.kept[0].data.rows == len(rows) and not found.kept[0].told
    assert told(found, BOOK, given) == set() and not is_left(files, given)


def test_rows_that_a_calculation_carrying_the_rule_out_counts_are_not_told():
    """It takes the rule for one of other rows."""
    files, given = filed(), [*carries(BLANKS), *opened("Answers")]
    found = read_of(files, Client(), Source(), definitions=given)
    assert found is not None and found.kept[0].data is not None
    assert (found.kept[0].by, found.kept[0].data.counted) == (["Blanks"], 1)
    assert not found.kept[0].told and told(found, BOOK, given) == set()
    # Of one that carries it out to the same rows, what it leaves out is asked of the data too.
    found = read_of(files, None, Source(), definitions=[*carries(ANSWERS), *opened("Pages")])
    assert found is not None and (found.kept[0].by, found.kept[0].told) == (["Answers"], True)


def test_one_kept_before_its_words_were_is_read_again_where_a_definition_waits_for_it():
    files, key = filed(), uncounted_key("p", "d", 3)
    first = read_of(files, Client(), Source())
    kept = json.loads(files.get_json(key))
    del kept["kept"][0]["said"]
    files.put_json(key, json.dumps(kept))
    before = load_uncounted(files, "p", "d", 3)
    assert before is not None and before.kept[0].upheld and not is_left(files)
    given = [*TWO, *opened("Score")]
    assert is_left(files, given)
    # What was kept stays where no call answers.
    assert read_of(files, Client(fails=9), no_query, definitions=given) == before
    client = Client()
    again = read_of(files, client, Source(), definitions=given)
    assert again is not None and first is not None and len(client.asked) == READINGS
    assert [x.model_copy(update={"on": "", "told_to": []}) for x in again.kept] == [
        x.model_copy(update={"on": ""}) for x in first.kept
    ]
    assert [len(x.told_to) for x in again.kept] == [1]
    assert told(again, BOOK, given) == {("s0", LEFT_OUT)} and not is_left(files, given)
    # Read as another kind this time, nothing of it is kept.
    files.put_json(key, json.dumps(kept))
    found = read_of(files, Client(other(1)), Source(), definitions=given)
    assert found is not None and (found.kept, found.kinds) == ([], {"s0": "other"})


def test_a_rule_a_definition_is_ruled_by_in_another_document_is_waited_for_there():
    files = filed()
    theirs = opened("Answers", document_id="e")
    assert not is_left(files, theirs)
    asks = ReadCalculation(why="open", in_it=[RuleLeft(says=BLANK["en"], of=["d"])])
    given = [d.model_copy(update={"calculation": asks}) for d in theirs]
    found = read_of(files, Client(), Source(), definitions=given)
    assert told(found, BOOK, given) == {("s0", LEFT_OUT)}


def test_a_rule_carried_out_only_now_is_read_beside_what_was_read_before():
    files, book = filed(True, True), analysis(BLANK["en"], "Trial sheets are in no figure.")
    first = read_of(files, Client(), Source(), book)
    assert first is not None and [x.statement for x in first.kept] == ["s0"]
    given = [*TWO, *carries(ANSWERS, PAGES, says="Trial sheets are in no figure.")]
    trial = out(2, "are in no figure", "sheets.state = 'T'")
    client = Client(trial)
    found = read_of(files, client, Source(), book, given)
    assert found is not None and [x.statement for x in found.kept] == ["s0", "s1"]
    assert found.kinds == {"s0": "uncounted", "s1": "uncounted"}
    [asked] = [b["text"] for b in client.asked[0]["messages"][0]["content"]]
    assert [x.get("n") for x in json.loads(asked)["sections"][0]["statements"]] == [None, 2]
    # Each beside the other: what the one leaves out is not unsaid by the other.
    assert [x.upheld for x in found.kept] == [True, True]
    assert not is_left(files, given, book)


def test_a_rule_a_call_did_not_answer_is_read_with_the_next_registration():
    files = filed()
    # Of one reading of two nothing is known.
    assert read_of(files, Client(fails=1), no_query) is None
    assert is_left(files)
    files, book = filed(True, True), analysis(BLANK["en"], "Trial sheets are in no figure.")
    given = [*TWO, *carries(ANSWERS, PAGES, says="Trial sheets are in no figure.")]
    # One it leaves out, told of it too, is of no reading; the other is kept.
    found = read_of(files, Client(ONE), Source(), book, given)
    assert found is not None and (found.unread, len(found.kept)) == (["s1"], 1)
    assert is_left(files, given, book)
    again = read_of(files, Client(other(2)), Source(), book, given)
    assert again is not None and again.unread == [] and again.kinds["s1"] == "other"


@pytest.mark.parametrize("apart", [False, True])
def test_a_rule_read_as_nothing_of_the_kind_or_read_apart_is_not_asked_of_again(apart: bool):
    three = [out(1, condition=f"sheets.pages = {n}") for n in range(3)]
    turns, one_at_a_time = iter(three if apart else [other(1)] * 2), threading.Lock()

    class Turns(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            with one_at_a_time:
                self.rules = [next(turns)]
                return super().converse(**request)

    files = filed()
    found = read_of(files, Turns(), no_query)
    assert found is not None and not found.kept
    said = ({}, {"s0": "rows_apart"}) if apart else ({"s0": "other"}, {})
    assert (found.kinds, found.apart) == said
    assert not is_left(files) and read_of(files, None, no_query) == found


def test_what_the_other_rules_of_its_table_leave_out_alone_is_none_of_what_is_unsaid():
    """One of another table says nothing of these rows."""
    said = (BLANK["en"], "A mark of nothing is in no figure.", "Trial sheets are in no figure.")
    files, book = filed(True, True, True), analysis(*said)
    given = [d for says in said for d in carries(ANSWERS, PAGES, says=says)]
    answers = [
        out(1, condition="sheets.state = 'X'"),
        out(2, "is in no figure", "marks.score = 0"),
        out(3, "are in no figure", "sheets.state = 'T'"),
    ]
    found = read_of(files, Client(*answers), Source(), book, given)
    assert found is not None and [x.upheld for x in found.kept] == [True, False, True]
    alone = read_of(filed(True, True, True), Client(*answers[:2], other(3)), Source(), book, given)
    assert alone is not None and alone.kept[0].data is not None
    assert (alone.kept[0].data.unsaid, alone.kept[0].upheld) == (1, False)


def test_where_no_call_answers_nothing_is_kept(caplog: pytest.LogCaptureFixture):
    files = filed()
    assert read_of(files, Client(fails=9), no_query) is None
    assert load_uncounted(files, "p", "d", 3) is None and "TimeoutError" in caplog.text


def test_what_could_not_be_compared_is_compared_with_the_next_registration():
    files = filed()
    found = read_of(files, Client(), Source(fails=QueryFailed("SLOW")))
    assert found is not None and found.kept[0].data is not None
    assert (found.kept[0].data.outcome, found.kept[0].upheld) == ("failed", False)
    assert is_left(files)
    # The source gone, the rule is kept all the same.
    found = read_of(files, None, Source(fails=LookupError("no such source")))
    assert found is not None and found.kept[0].data is not None
    assert found.kept[0].data.reason == "LookupError"
    again = read_of(files, None, Source())
    assert again is not None and again.kept[0].upheld
    assert load_uncounted(files, "p", "d", 3) == again


def test_what_one_may_not_scan_is_not_asked_again():
    files = filed()

    class Dear(Source):
        def __call__(self, *of: Any) -> QueryResult:
            found = super().__call__(*of)
            return QueryResult(columns=[], rows=found.rows, scanned_bytes=2 * 1024**3)

    found = read_of(files, Client(), Dear())
    assert found is not None and found.kept[0].data is not None
    assert (found.kept[0].data.outcome, found.kept[0].upheld) == ("over_budget", False)
    assert not is_left(files) and read_of(files, None, no_query) == found


def test_without_a_source_to_ask_a_rule_is_kept_and_not_borne_out():
    files = filed()
    found = read_of(files, Client(), None)
    assert found is not None and found.kept[0].data is None and not found.kept[0].upheld
    assert found.kept[0].by == ["Answers", "Pages"] and is_left(files)


def test_a_call_is_begun_only_with_the_time_one_may_take(monkeypatch: pytest.MonkeyPatch):
    from application.documents import statement_uncounted as module

    files = filed()
    assert read_of(files, None, no_query, remaining_s=lambda: CALL_RESERVE_S - 1.0) is None
    assert load_uncounted(files, "p", "d", 3) is None
    # Time enough to read, and none to compare.
    left = [900.0]
    of_core = module.read

    def slow(*of: Any, **more: Any) -> Any:
        found = of_core(*of, **more)
        left[0] = WRITE_RESERVE_S
        return found

    monkeypatch.setattr(module, "read", slow)
    found = read_of(files, Client(), no_query, remaining_s=lambda: left[0])
    assert found is not None and found.kept[0].data is not None
    assert found.kept[0].data.outcome == "over_time" and is_left(files)


def test_nothing_is_kept_of_an_analysis_the_document_no_longer_holds():
    files = filed()
    found = read_of(files, Client(), Source(), current=lambda: False)
    assert found is None and load_uncounted(files, "p", "d", 3) is None


def test_what_this_release_cannot_read_is_as_never_read(caplog: pytest.LogCaptureFixture):
    files = filed()
    files.put_json(uncounted_key("p", "d", 3), '{"kept": 1}')
    assert load_uncounted(files, "p", "d", 3) is None
    assert "document.uncounted_unreadable document=d v3" in caplog.text
    found = read_of(files, Client(), Source())
    assert found is not None and load_uncounted(files, "p", "d", 3) == found
    broken = SimpleNamespace(get_json=lambda _key: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        load_uncounted(broken, "p", "d", 3)  # type: ignore[arg-type]


# ---- in the pipeline ---------------------------------------------------------------------------


class Registry:
    """The definitions' registry: what its calculations hold once they are read (`given`),
    noting in `done` each registration and calculation."""

    def __init__(
        self,
        done: list[str],
        given: Callable[[], list[DocumentDefinition]] = lambda: [*TWO],
        changes: Sequence[str] = (),
        left: Sequence[int] = (),
    ):
        self.done, self.given, self.changes, self.left = done, given, [*changes], [*left]

    def counted_with(self, *_: Any) -> list[str]:
        return self.changes

    def document(self, *_: Any, comparer: Any, **__: Any) -> None:
        read = comparer.calculations is not None
        self.done.append("registered with calculations" if read else "registered")

    def calculate(self, document: Document, calculations: Any) -> int:
        self.done.append(f"calculated {document.id}")
        calculations.left = self.left.pop(0) if self.left else 0
        return 1

    def definitions(self, _project: str, _documents: Any) -> list[DocumentDefinition]:
        return self.given()


class Noting(Client):
    """Which document each call was of, by what its rule says."""

    def __init__(self, done: list[str], *rules: dict[str, Any], fails: int = 0):
        super().__init__(*rules, fails=fails)
        self.done = done

    def converse(self, **request: Any) -> dict[str, Any]:
        if (none := of_no_unit(request)) is not None:
            return none
        with self.lock:
            self.done.append("asked")
        return super().converse(**request)


def pipeline_of(
    client: Client, registry: Registry, source: Any = None, **held: Any
) -> tuple[DocumentPipeline, Document]:
    pipeline = DocumentPipeline(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        "reader",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: client,
        **held,
    )
    pipeline._snapshot = lambda _project: SURVEY  # type: ignore[method-assign]
    pipeline._measure = lambda _document: source or Source()  # type: ignore[method-assign]
    pipeline.expansion = registry  # type: ignore[assignment]
    return pipeline, put(pipeline, "d")


def put(pipeline: DocumentPipeline, document: str, *texts: str, version: int = 3) -> Document:
    """A document published with its rules' roles read already."""
    book = analysis(*(texts or (BLANK["en"], OF_ONE["en"])), document=document, version=version)
    save_analysis(pipeline.files, book)
    assert isinstance(pipeline.files, InMemoryDocumentFiles)
    bear(pipeline.files, *(n == 0 for n in range(len(book.statements))), document=document)
    held = Document(
        id=document,
        project_id="p",
        name=f"{document}.md",
        media_type="text/markdown",
        uploaded_by="editor",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=version,
    )
    pipeline.documents.put_new(held)
    return held


def test_the_rows_in_no_figure_are_read_after_the_calculations():
    done: list[str] = []
    pipeline, _ = pipeline_of(Noting(done), Registry(done))
    # Its rules are read already, and its calculations with its registration.
    assert pipeline.register_again("p", "d")
    asked = ["asked"] * READINGS
    assert done == ["registered with calculations", "calculated d", *asked]
    found = load_uncounted(pipeline.files, "p", "d", 3)
    assert found is not None and [x.upheld for x in found.kept] == [True]
    # Registered again with nothing left to read or compare, nothing more is.
    done.clear()
    assert pipeline.register_again("p", "d") and done == ["registered with calculations"]
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert done == ["registered with calculations", "calculated d"]


@pytest.mark.parametrize("rows", [SHEET_ROWS, SHEET_ROWS[:3]])
@pytest.mark.parametrize("own", [[], carries(DONE, SCORE)])
def test_what_waits_for_a_rule_s_rows_is_read_once_more_when_they_are_read(
    rows: list[tuple], own: list[DocumentDefinition]
):
    """And held then, it bears nothing out: what is held without them does. Of a rule the data has
    no such row of, it is not."""
    done: list[str] = []
    given = [*own, *opened("Answers", "Pages")]

    class Waiting(Registry):
        def calculate(self, document: Document, calculations: Any) -> int:
            read = load_uncounted(pipeline.files, "p", "d", 3)
            if read is not None and read.kept[0].told:
                given[:] = [*own, *carries(ANSWERS, PAGES, by_rows=True)]
            return super().calculate(document, calculations)

    pipeline, _ = pipeline_of(Noting(done), Waiting(done, lambda: given), Source(rows))
    assert pipeline.register_again("p", "d")
    has = len(rows) > 3
    asked = ["asked"] * READINGS
    more = ["calculated d"] if has else []
    assert done == ["registered with calculations", "calculated d", *asked, *more]
    found = load_uncounted(pipeline.files, "p", "d", 3)
    assert found is not None and found.kept[0].by == [d.word for d in own]
    assert (found.kept[0].upheld, found.kept[0].told) == (has and bool(own), has)
    # Told already, each is read once.
    done.clear()
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert done == ["registered with calculations", "calculated d"][1:]


def test_what_waits_for_a_rule_s_rows_is_left_for_the_next_invocation_where_time_is_short():
    done: list[str] = []
    left = [900.0]

    class Slow(Registry):
        def calculate(self, document: Document, calculations: Any) -> int:
            found = super().calculate(document, calculations)
            if done.count("calculated d") == 2:
                calculations.left = 1  # none was begun
            return found

    given = opened("Answers", "Pages")
    pipeline, _ = pipeline_of(Noting(done), Slow(done, lambda: given))
    assert pipeline.bearings_round("p", "d", lambda: left[0]) == {"document": "d", "more": True}
    assert done == ["calculated d", *["asked"] * READINGS, "calculated d"]
    done.clear()
    assert pipeline.bearings_round("p", "d", lambda: left[0]) == {"document": "d", "more": False}
    assert done == ["calculated d"]


def test_they_are_read_in_an_invocation_of_their_own_where_the_rules_are():
    done: list[str] = []
    pipeline, _ = pipeline_of(
        Noting(done), Registry(done, left=[1]), start_bearings=lambda *_: done.append("started")
    )
    assert pipeline.register_again("p", "d")
    assert done == ["registered with calculations", "started"]
    done.clear()
    # Not before the last of its calculations is, nor with too little time for a call.
    assert pipeline.bearings_round("p", "d")["more"] and done == ["calculated d"]
    assert pipeline.bearings_round("p", "d", lambda: 100.0)["more"]
    assert done == ["calculated d"] * 2 and load_uncounted(pipeline.files, "p", "d", 3) is None
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert done == ["calculated d"] * 3 + ["asked"] * READINGS


def test_a_rule_of_another_document_is_compared_with_the_calculations_read_with_it():
    """The other one's calculations are read, and what they hold of this one's rule."""
    done: list[str] = []
    given = [*TWO]
    pipeline, _ = pipeline_of(Noting(done), Registry(done, lambda: given))
    put(pipeline, "e", "Pages are counted by hand.", version=3)
    pipeline.bearings_round("p", "d")
    first = load_uncounted(pipeline.files, "p", "d", 3)
    assert first is not None and first.kept[0].upheld
    given += [
        d.model_copy(
            update={
                "document_id": "e",
                "calculation": d.calculation.model_copy(
                    update={"in_it": [RuleLeft(says=BLANK["en"], of=["d"])]}
                ),
            }
        )
        for d in carries(BLANKS)
        if d.calculation is not None
    ]
    done.clear()
    pipeline.bearings_round("p", "e")
    assert done == ["calculated e"]  # no model is asked of a rule read already
    found = load_uncounted(pipeline.files, "p", "d", 3)
    assert found is not None and not found.kept[0].upheld
    assert load_uncounted(pipeline.files, "p", "e", 3) is None
    # One it was read with that is being read again is passed over, and one there no more.
    of, more = pipeline.documents.get("p", "d"), [d for d in given if d.document_id == "e"]
    assert of is not None and more[0].calculation is not None
    given[:] = [*TWO, *(d.model_copy(update={"word": "Blank ones"}) for d in more)]
    more[0].calculation.rules_of["gone"] = 1
    pipeline.documents.put(of.model_copy(update={"status": "analyzing"}))
    pipeline.bearings_round("p", "e")
    assert load_uncounted(pipeline.files, "p", "d", 3) == found
    pipeline.documents.put(of)
    pipeline.bearings_round("p", "e")
    again = load_uncounted(pipeline.files, "p", "d", 3)
    assert again is not None and again.kept[0].by == ["Answers", "Blank ones", "Pages"]


def test_a_document_that_defines_nothing_has_its_rule_compared_with_the_others_calculations():
    done: list[str] = []
    theirs = [
        d.model_copy(
            update={
                "document_id": "e",
                "calculation": ReadCalculation(
                    held=d.calculation.held,
                    in_it=[RuleLeft(says=BLANK["en"], of=["d"])],
                    rules_of={"e": 3, "d": 3},
                ),
            }
        )
        for d in TWO
        if d.calculation is not None
    ]
    pipeline, _ = pipeline_of(Noting(done), Registry(done, lambda: theirs))
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    found = load_uncounted(pipeline.files, "p", "d", 3)
    assert found is not None and found.kept[0].upheld


def test_none_are_read_where_no_calculation_is_or_no_rule_is_read():
    for off in ("document_calculations", "document_bearings"):
        done: list[str] = []
        pipeline, _ = pipeline_of(Noting(done), Registry(done), **{off: False})
        assert pipeline.register_again("p", "d")
        assert "asked" not in done and load_uncounted(pipeline.files, "p", "d", 3) is None
    pipeline, document = pipeline_of(Noting([]), Registry([]))
    pipeline.expansion = None
    pipeline._bearings_left(document, BOOK, lambda: 900.0, True)
    assert load_uncounted(pipeline.files, "p", "d", 3) is None


def test_nothing_is_kept_of_a_document_published_again_while_its_rows_were_compared():
    done: list[str] = []

    class Later(Source):
        def __call__(self, *of: Any) -> QueryResult:
            pipeline.documents.put(document.model_copy(update={"analysis_version": 4}))
            return super().__call__(*of)

    pipeline, document = pipeline_of(Noting(done), Registry(done), Later())
    pipeline.bearings_round("p", "d")
    assert "asked" in done and load_uncounted(pipeline.files, "p", "d", 3) is None


def test_a_reading_that_fails_leaves_the_document_as_it_was(caplog: pytest.LogCaptureFixture):
    done: list[str] = []
    pipeline, _ = pipeline_of(Noting(done, fails=9), Registry(done))
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert load_uncounted(pipeline.files, "p", "d", 3) is None

    def broken() -> list[DocumentDefinition]:
        raise RuntimeError("the registry did not answer")

    pipeline, _ = pipeline_of(Noting(done), Registry(done, broken))
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert "document.uncounted_skipped error=RuntimeError" in caplog.text
    assert pipeline.register_again("p", "d")
    assert "which rows the rules of d leave out was not found" in caplog.text
    pipeline, _ = pipeline_of(Noting(done), Registry(done))
    pipeline._snapshot = lambda _project: 1 / 0  # type: ignore[method-assign]
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert "which rows the rules of d leave out was not read" in caplog.text
