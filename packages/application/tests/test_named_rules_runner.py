"""The rules of a document a question names, read for it and given to it (adapters/execution/
named_rules, QuestionRunner.named_rules, settings.named_rules): no file read for a question
naming none, nothing of a document that cannot be read whole or in time, nothing for a
person kept to part of the data, and nothing at all unless the deployment turns it on."""

import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.execution.named_rules import PAGES, named_rules
from application.documents.document_store import (
    InMemoryDocumentFiles,
    save_analysis,
    save_segment,
)
from application.settings import Settings
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentStatement,
    Evidence,
    Segment,
)
from core.query.execution_trace import Trace, tracing

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_query import SHAPE, FakeModel
from test_query_semantics import column, snapshot, table
from test_spend_on_any_exit import world

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.query.firewall import EVERYTHING, DataScope

NOW = datetime(2026, 12, 23, tzinfo=UTC)
KNOWN = snapshot([table("lib.loans", [column("late_days", "int", "measure")])])
RULE = "Count a loan as late when late_days is over 14."
ASKED = "Which loans are late under our Late Return Rules?"


def _published(files, name: str = "late-return-rules.txt", *pages: str, **extra) -> Document:
    """A document stating a rule on each of its pages, its analysis and pages kept."""
    pages = pages or (RULE,)
    document = Document(
        **{
            "id": name,
            "project_id": "p",
            "name": name,
            "media_type": "text/plain",
            "uploaded_by": "u",
            "uploaded_at": NOW,
            "analysis_version": 1,
            "content_version": 2,
            **extra,
        }
    )
    at = [Evidence(segment=i, start=0, end=len(t), quote=t) for i, t in enumerate(pages)]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=name,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        content_version=2,
        statements=[
            DocumentStatement(id=f"s{i}", kind="rule", text=e.quote, evidence=e)
            for i, e in enumerate(at)
        ],
    )
    save_analysis(files, analysis)
    for i, text in enumerate(pages):
        save_segment(files, "p", name, Segment(index=i, kind="section", text=text), 2)
    return document


class _Files(InMemoryDocumentFiles):
    """Files counting what is read of them, one of them failing or held."""

    def __init__(self):
        super().__init__()
        self.opened, self.fails, self.held = [], "", None

    def get_json(self, key):
        self.opened.append(key)
        if self.fails and self.fails in key:
            raise OSError("unread")
        if self.held is not None:
            self.held.wait(5)
        return super().get_json(key)


def _listing(*documents):
    return SimpleNamespace(list=lambda _project: list(documents))


def test_only_a_document_the_question_names_is_read_and_whole():
    files = _Files()
    named = _published(files, "late-return-rules.txt", RULE, "Leave out a loan of a child.")
    other = _published(files, "opening-hours-rules.txt", "Open from 9.")
    rules = named_rules(_listing(named, other), files)
    assert rules("p", KNOWN, "How many loans are late?") == [] and files.opened == []
    [found] = rules("p", KNOWN, ASKED)
    assert found.meaning == f"{RULE}\n\nLeave out a loan of a child." and found.rules == 2
    assert found.named == [("lib.loans", "late_days")] and found.read_as_words
    assert files.opened and all("late-return-rules" in key for key in files.opened)
    assert sum("/content/v0002/segments/" in key for key in files.opened) == 2


def test_a_document_whose_statements_a_person_turned_down_is_none_of_them():
    files, read = _Files(), []
    named, other = _published(files), _published(files, "opening-hours-rules.txt")

    def claims(_project, documents):
        read.append([d.id for d in documents])
        return []

    rules = named_rules(_listing(named, other), files, claims=claims)
    # Nothing is read of what a person turned down for a question naming none.
    assert rules("p", KNOWN, "How many loans are late?") == [] and read == []
    assert rules("p", KNOWN, ASKED) == [] and files.opened == []
    assert read == [[named.id]]


def test_one_that_cannot_be_read_whole_or_in_time_gives_nothing_and_is_counted():
    files = _Files()
    read = _published(files)
    broken = _published(files, "early-return-rules.txt", RULE, "Two.")
    files.fails = "early-return-rules.txt/content/v0002/segments/00001"
    trace = Trace({})
    with tracing(trace):
        found = named_rules(_listing(read, broken), files)(
            "p", KNOWN, f"{ASKED} And the Early Return Rules?"
        )
    assert [d.document_id for d in found] == ["late-return-rules.txt"]
    [seen] = [s for s in trace.spans if s["kind"] == "documents.named"]
    assert (seen["documents"], seen["unread"], seen["rules"], seen["unstated"]) == (2, 1, 1, 0)
    # More pages of rules than a question is given, and a document stating none.
    many = _published(files, "late-return-rules.txt", *[f"Rule {i}." for i in range(PAGES + 1)])
    files.fails = ""
    assert named_rules(_listing(many), files)("p", KNOWN, ASKED) == []
    files.held = threading.Event()
    began = time.monotonic()
    assert named_rules(_listing(read), files, deadline=0.05)("p", KNOWN, ASKED) == []
    assert time.monotonic() - began < 2
    files.held.set()
    # Their listing late, no question waits for it: it is asked as one naming none.
    held = threading.Event()
    listing = SimpleNamespace(list=lambda _project: held.wait(5) and [])
    began = time.monotonic()
    with pytest.raises(TimeoutError):
        named_rules(listing, files, deadline=0.05)("p", KNOWN, ASKED)
    assert time.monotonic() - began < 2
    held.set()


def _rule_set(**extra) -> DocumentDefinition:
    return DocumentDefinition(
        **{
            "word": "sales rules",
            "meaning": "Count a sale only when amt is over 25.",
            "document_id": "d1",
            "document_name": "sales-rules.txt",
            "rules": 1,
            "read_as_words": True,
            **extra,
        }
    )


def _asked(question: str, **fields):
    """What each of the QuerySpec writer's requests held, of a question run whole."""

    def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
        return lambda sql: QueryResult(["n"], [["7"]], 0, types=("bigint",))

    from application.questions.question_store import update

    runner, questions, stored = world(factory)
    model = FakeModel(SHAPE)
    runner.model_client = lambda: model
    for name, value in fields.items():
        setattr(runner, name, value)
    update(questions, "p", stored.id, lambda q: q.model_copy(update={"question": question}))
    runner.run({"project_id": "p", "question_id": stored.id})
    return questions.get("p", stored.id), [json.dumps(c, ensure_ascii=False) for c in model.calls]


def test_a_question_naming_a_document_is_written_with_its_rules_and_another_as_before():
    asked = []

    def rules(project, known, question):
        asked.append((project, question))
        return [_rule_set()] if "Sales Rules" in question else []

    question = "Sales by our Sales Rules?"
    _, sent = _asked(question, named_rules=rules)
    # The QuerySpec's writer first, then each path after it.
    assert asked[0] == ("p", question) and len(sent) > 1
    assert all("amt is over 25" in request for request in sent)
    # Naming none, or with no reader, a question is asked in the same words as ever.
    plain = "Sales by country?"
    _, before = _asked(plain)
    _, after = _asked(plain, named_rules=rules)
    assert before == after
    _, off = _asked(question)
    assert "amt is over 25" not in off[0]


def test_its_tables_are_found_by_the_rules_words_too(monkeypatch):
    from application.questions import question_runner

    searched, linked = [], []
    search = SimpleNamespace(
        warm=lambda *_: None,
        standing=lambda _project: (1, 0),
        find=lambda _snapshot, text, **_: searched.append(text),
    )
    link = question_runner.linking.link

    def linking(text, *args, **kwargs):
        linked.append(text)
        return link(text, *args, **kwargs)

    monkeypatch.setattr(question_runner.linking, "link", linking)
    question = "Sales by our Sales Rules?"
    finding = {"knowledge_search": search, "select_always": True}
    _asked(question, named_rules=lambda *_: [_rule_set()], **finding)
    both = f"{question}\n\nCount a sale only when amt is over 25."
    assert searched == [both] and linked and set(linked) == {both}
    searched.clear(), linked.clear()
    _asked(question, named_rules=lambda *_: [], **finding)
    assert searched == [question] and set(linked) == {question}


def test_a_read_that_fails_leaves_the_question_as_it_was():
    def broken(*_):
        raise OSError("no documents")

    question = "Sales by our Sales Rules?"
    _, before = _asked(question)
    _, after = _asked(question, named_rules=broken)
    assert before == after


def test_a_person_kept_to_part_of_the_data_is_given_none_and_a_document_s_own_words_give_way():
    from application.questions.question_runner import QuestionRunner

    runner = SimpleNamespace(named_rules=lambda *_: [_rule_set()])
    known = KNOWN.model_copy()
    # The document's own sentence on its name, and another document's.
    own = _rule_set(word="Sales Rules", meaning="How sales are counted.", rules=0)
    other = _rule_set(document_id="d2", word="Sales Rules", rules=0)
    known._document_definitions = [own, other]
    part = QuestionRunner._with_named_rules(
        runner, "p", DataScope(tables=frozenset({"x"})), known, "q"
    )
    assert part is known
    whole = QuestionRunner._with_named_rules(runner, "p", EVERYTHING, known, "q")
    assert whole._document_definitions == [other, _rule_set()]
    assert known._document_definitions == [own, other]  # the knowledge read stays as it was


@pytest.mark.parametrize(("given", "on"), [(None, False), ("0", False), ("1", True)])
def test_it_is_off_unless_the_deployment_turns_it_on(monkeypatch, given, on):
    monkeypatch.delenv("KNORIA_NAMED_RULES", raising=False)
    if given is not None:
        monkeypatch.setenv("KNORIA_NAMED_RULES", given)
    assert Settings(auth_mode="dev").named_rules is on
