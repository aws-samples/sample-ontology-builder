"""Confirmed answers kept as cases and the cases a new question is written with
(application.questions.verified_examples): what a case keeps, its words in each language
as one case, what is shown to whom, whether it still holds, and that nothing taken away
or held out comes back, whatever the index still holds."""

import sys
import threading
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_knowledge_search import DIM, embed_of, snapshot

from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_models import EvaluationCheck, ReferenceCase
from application.knowledge.evaluation_runner import EvaluationExamples
from application.knowledge.knowledge_search import EXAMPLE, KnowledgeSearch
from application.questions import verified_examples
from application.questions.answer_scope import relations
from application.questions.question_store import AnsweredScope, Question
from application.questions.verified_examples import (
    Asker,
    Current,
    ExampleIndex,
    VerifiedExamples,
    case_id,
    forget_cases,
    holds,
    kept_case,
    on_linked,
    prepare_case,
    prepared,
    sql_examples,
    suspend_unread,
    worked,
)
from application.questions.verified_store import InMemoryVerifiedRepository, VerifiedQuery
from application.search.search_index import KNOWLEDGE, InMemorySearchIndex, SearchIndex
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.forms import Generated
from core.knowledge.impact import compiled
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.knowledge.translate import Batch
from core.query.answer import Answer
from core.query.definitions_read import read_with
from core.query.execution_trace import Trace, span, tracing
from core.query.firewall import EVERYTHING, DataScope
from core.query.linking import Linked, linked
from core.query.notes import Note
from core.query.spec import Condition, Measure, QuerySpec
from core.query.worked_examples import conversation_definitions

WHEN = datetime(2026, 12, 1, 9, tzinfo=UTC)
DAY = date(2026, 12, 1)
ASKED = "고객 'A'의 재방문율"
RATE = QuerySpec(
    answerable=True,
    measures=[Measure(metric="dw.visits.return_rate", label="재방문율")],
    filters=[Condition(table="dw.visits", column="uid", op="=", value="A")],
    time_sense="period",
)
# Each language's words for what is sent, its quoted value held by a mark.
WORDS = {
    "en": {"고객 ⟦1⟧의 재방문율": "Revisit rate of customer ⟦1⟧"},
    "ja": {"고객 ⟦1⟧의 재방문율": "顧客⟦1⟧の再訪問率"},
}


@pytest.fixture(autouse=True)
def fresh_holds():
    """`holds` is kept once a version for the process: each test its own."""
    verified_examples._HELD.clear()
    verified_examples._READ.clear()
    yield
    verified_examples._HELD.clear()
    verified_examples._READ.clear()


def on(knowledge: KnowledgeSnapshot | None = None, definitions=()) -> Current:
    """The project as a case is checked on: `knowledge` (the test's), and the documents'
    definitions the registry holds."""
    return Current(snapshot() if knowledge is None else knowledge, list(definitions))


def answered(
    spec: QuerySpec | None = RATE,
    *,
    engine: str = "queryspec",
    written: QuerySpec | None = RATE,
    notes: list[Note] | None = None,
    definitions: dict[str, str] | None = None,
    question_id: str = "question-1",
    within: AnsweredScope | None = None,
    conversation: str = "c1",
    text: str = ASKED,
    documents: list[DocumentDefinition] | None = None,
    legacy: bool = False,
) -> Question:
    """A question answered and stored as the question runner stores it: the documents'
    definitions it was read with recorded (definitions_read) of `documents`, as its asker's
    snapshot held them (none: a project whose documents define nothing); `legacy`, one
    answered before they were recorded."""
    sql = (
        compiled(snapshot(), RATE, text, DAY)[0]
        if spec is not None
        else 'SELECT 1 FROM "dw"."visits"'
    )
    read = None if legacy else read_with(snapshot(), documents or [], text, sql)
    return Question(
        id=question_id,
        project_id="p",
        conversation_id=conversation,
        question=text,
        asked_by="alice",
        asked_at=WHEN,
        status="answered",
        finished_at=WHEN,
        reference_day=DAY,
        answered_within=AnsweredScope.of(EVERYTHING) if within is None else within,
        answer=Answer(
            question=text,
            status="answered",
            spec=spec,
            engine=engine,
            sql=sql,
            knowledge_version=1,
            notes=notes or [],
            written=written,
            conversation_definitions=definitions or {},
            document_definitions=read,
        ),
    )


def kept(question: Question | None = None, then: KnowledgeSnapshot | None = None) -> VerifiedQuery:
    whole = snapshot() if then is None else then
    return kept_case(question or answered(), "editor", WHEN, whole, relations(whole))


def translator(words: dict[str, dict[str, str]] = WORDS):
    """The knowledge's translator's stand-in: each language's words for a text as sent,
    and every text sent (never a quoted value)."""
    sent: list[str] = []

    def translated(items, base: str) -> Batch:
        forms = []
        for item, languages in items:
            sent.append(item.description)
            for lang in languages:
                if said := words.get(lang, {}).get(item.description):
                    forms.append(Generated("document_text", item.id, lang, "", "", said, ()))
        return Batch(forms=forms)

    return translated, sent


def store_with(*cases: VerifiedQuery) -> InMemoryVerifiedRepository:
    held = InMemoryVerifiedRepository()
    for case in cases:
        held.create(case)
    return held


def indexed(
    cases: InMemoryVerifiedRepository, *ids: str, languages=("ko", "en", "ja")
) -> tuple[ExampleIndex, InMemorySearchIndex]:
    memory = InMemorySearchIndex(DIM)
    index = ExampleIndex(memory.index(), embed_of([]))
    for one in ids:
        prepare_case(cases, index, "p", one, snapshot(), languages, translator()[0])
    return index, memory


def everyone(conversation: dict[str, str] | None = None) -> Asker:
    return Asker(EVERYTHING, relations(snapshot()), conversation or {})


def shown_for(
    cases,
    index,
    question: str,
    asker: Asker | None = None,
    now: KnowledgeSnapshot | None = None,
    definitions=(),
) -> list[VerifiedQuery]:
    held = on(now, definitions)
    return VerifiedExamples(cases, index).picked("p", question, asker or everyone(), lambda: held)


# ---- what a case keeps (§1)


def test_a_case_keeps_its_spec_only_where_the_queryspec_computed_the_answer_whole():
    case = kept()
    assert case.spec == RATE and case.written == RATE and case.format == 2
    assert case.compiled_sql == case.sql and case.read_tables == ["dw.visits"]
    assert case.checked_version == 1 and case.reference_day == DAY
    # A later path answered (the spec failed first): its SQL is an example alone.
    assert kept(answered(engine="direct")).spec is None
    assert kept(answered(engine="ontop")).spec is None
    # The reading it was answered by not recorded (a recount wrote its SQL anew).
    assert kept(answered(written=None)).spec is None
    # A figure it was asked for left out: no computation of what was asked.
    left_out = Note(code="answer.figure_left_out", params={"figure": "x"})
    assert kept(answered(notes=[left_out])).spec is None
    # The knowledge it was answered on gone: an SQL example alone.
    no_knowledge = kept_case(answered(), "editor", WHEN, None, relations(snapshot()))
    assert no_knowledge.spec is None and no_knowledge.sql


def test_one_answer_confirmed_again_or_by_two_at_once_is_one_case():
    first, again = (
        kept(),
        kept_case(
            answered(), "bob", datetime(2026, 12, 2, tzinfo=UTC), snapshot(), relations(snapshot())
        ),
    )
    assert first.id == again.id == case_id("question-1", first.answer_rev)
    cases = InMemoryVerifiedRepository()
    made: list[VerifiedQuery] = []
    runs = [
        threading.Thread(target=lambda c=c: made.append(cases.create(c)))
        for c in (first, again) * 4
    ]
    for run in runs:
        run.start()
    for run in runs:
        run.join()
    [one] = cases.list("p")
    assert {m.revision for m in made} == {one.revision}
    # Another answer of the same question is another case.
    other = answered(spec=None, engine="direct")
    assert kept(other).id != first.id


# ---- its words, one case in every language


def test_its_words_in_each_language_are_one_case_found_by_any_of_them():
    cases = store_with(kept())
    memory = InMemorySearchIndex(DIM)
    index = ExampleIndex(memory.index(), embed_of([]))
    translated, sent = translator()
    prepare_case(cases, index, "p", kept().id, snapshot(), ("ko", "en", "ja"), translated)
    # Its question alone is sent, its quoted value held by a mark: no id, no SQL, no value.
    assert sent == ["고객 ⟦1⟧의 재방문율"]
    case = cases.get("p", kept().id)
    assert set(case.texts) == {"ko", "en", "ja"}
    assert case.texts["en"].question == "Revisit rate of customer 'A'"
    assert case.texts["ja"].question == "顧客'A'の再訪問率"
    # What it computes, in the knowledge's words (a column's label, never its name).
    assert case.texts["ko"].computes == "재방문율; 사용자 = A"
    # One record a language, every one the case's own.
    assert len(case.indexed) == 3 == len(memory.items[KNOWLEDGE])
    assert {r.fields["item_id"] for r in memory.items[KNOWLEDGE].values()} == {case.id}
    # Asked in each language: the one case, once, with its records found.
    for question in ("고객 A 재방문율", "revisit rate of customer A", "顧客Aの再訪問率"):
        [(found, keys)] = index.found("p", question)
        assert found == case.id and set(keys) <= set(case.indexed)
        assert [c.id for c in shown_for(cases, index, question)] == [case.id]
    # A language the project offers later: its words added, the others' records kept.
    before = set(case.indexed)
    more = {**WORDS, "fr": {"고객 ⟦1⟧의 재방문율": "Taux de revisite du client ⟦1⟧"}}
    done = prepare_case(
        cases, index, "p", case.id, snapshot(), ("ko", "en", "ja", "fr"), translator(more)[0]
    )
    assert done["put"] == 4 and done["dropped"] == 0
    assert before < set(cases.get("p", case.id).indexed)


def test_a_translation_that_loses_a_quoted_value_leaves_its_language_preparing():
    lost = {"en": {"고객 ⟦1⟧의 재방문율": "Revisit rate of a customer"}}
    ready = prepared(kept(), snapshot(), ("ko", "en"), translator(lost)[0], "ko")
    assert set(ready.texts) == {"ko"}


def test_its_words_prepared_again_drop_the_records_of_its_words_before():
    cases = store_with(kept())
    index, memory = indexed(cases, kept().id, languages=("ko",))
    before = cases.get("p", kept().id).indexed
    # The knowledge's labels changed what it computes is written in: its words anew.
    relabelled = snapshot(version=2)
    relabelled.metrics[0] = relabelled.metrics[0].model_copy(update={"label": "다시 방문한 비율"})
    done = prepare_case(cases, index, "p", kept().id, relabelled, ("ko",), None)
    after = cases.get("p", kept().id)
    assert done["put"] == 1 and done["dropped"] == 1
    assert set(memory.items[KNOWLEDGE]) == set(after.indexed) and after.indexed != before


# ---- what is never shown


def test_a_record_of_a_case_taken_away_or_of_words_it_no_longer_has_is_never_shown():
    cases = store_with(kept())
    index, memory = indexed(cases, kept().id)
    case = cases.get("p", kept().id)
    # Its words since others (prepared anew): the records of the old ones are no longer its.
    assert cases.replace(case.model_copy(update={"indexed": ["p#example#other"]}))
    assert (
        VerifiedExamples(cases, index).excluded(
            cases.get("p", case.id), case.indexed, everyone(), on()
        )
        == "stale_record"
    )
    assert shown_for(cases, index, "고객 A 재방문율") == []
    # Taken away, its records left behind: read again, it is not there.
    cases.delete("p", case.id)
    assert memory.items[KNOWLEDGE] and shown_for(cases, index, "고객 A 재방문율") == []


def test_a_generalization_case_is_written_with_no_case_whatever_the_index_holds():
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    held_out = ReferenceCase(
        id="g",
        project_id="p",
        title="t",
        question="고객 A의 재방문율",
        created_by="editor",
        updated_at=WHEN,
        purpose="generalization",
        checks=[EvaluationCheck(kind="status", value="answered")],
    )
    regression = held_out.model_copy(update={"purpose": "regression"})
    for question in ("고객 A 재방문율", "revisit rate of customer A", "顧客Aの再訪問率"):
        assert shown_for(EvaluationExamples(cases, held_out), index, question) == []
        assert worked(shown_for(EvaluationExamples(cases, held_out), index, question)) == []
        assert shown_for(EvaluationExamples(cases, regression), index, question)


def test_a_case_is_shown_to_a_reader_whose_scope_covers_the_one_it_was_made_in():
    visits = DataScope(tables=frozenset({"dw.visits"}))
    made_in = AnsweredScope.of(visits)
    cases = store_with(kept(answered(within=made_in)))
    index, _ = indexed(cases, kept(answered(within=made_in)).id)
    names = relations(snapshot())

    def shown(scope: DataScope) -> bool:
        return bool(shown_for(cases, index, "고객 A 재방문율", Asker(scope, names)))

    assert shown(EVERYTHING) and shown(visits)
    assert not shown(DataScope(tables=frozenset({"hr.salaries"})))
    assert not shown(
        DataScope(tables=frozenset({"dw.visits"}), denied_columns=frozenset({"dw.visits.uid"}))
    )
    # Its validity is the knowledge's, within the scope it was made in: one reader's scope
    # leaves it as it is for the others.
    case = cases.get("p", kept(answered(within=made_in)).id)
    assert holds(case, on(snapshot(version=2))) == "" and case.status == "usable"


def test_a_case_kept_before_its_scope_was_is_shown_to_a_reader_of_all_the_data_alone():
    legacy = kept().model_copy(update={"answered_within": None})
    cases = store_with(legacy)
    index, _ = indexed(cases, legacy.id)
    names = relations(snapshot())
    assert shown_for(cases, index, "고객 A 재방문율", Asker(EVERYTHING, names))
    visits = DataScope(tables=frozenset({"dw.visits"}))
    assert shown_for(cases, index, "고객 A 재방문율", Asker(visits, names)) == []


def defined(meaning: str, conversation: str) -> dict[str, str]:
    term = TermKnowledge(
        term="우수 고객",
        meaning=meaning,
        source=f"conversation:{conversation}",
        added_by="alice",
        added_at=WHEN,
    )
    return conversation_definitions(snapshot(terms=[term]))


def test_two_conversations_defining_a_word_otherwise_never_read_each_other_s_case():
    """ "우수 고객" is three purchases or more in one conversation, sales of a million or
    more in another: a case confirmed in the first is shown to neither the second nor one
    that defines nothing, as a spec or as SQL; to one defining it alike, it is."""
    three = defined("구매 3회 이상", "c1")
    case = kept(answered(definitions=three, text="우수 고객의 재방문율"))
    assert case.conversation_definitions == three
    cases = store_with(case)
    index, _ = indexed(cases, case.id)
    names = relations(snapshot())
    examples = VerifiedExamples(cases, index)
    other = Asker(EVERYTHING, names, defined("매출 100만원 이상", "c2"))
    none = Asker(EVERYTHING, names, {})
    alike = Asker(EVERYTHING, names, defined("구매 3회 이상", "c3"))
    held = cases.get("p", case.id)
    for asker in (other, none):
        assert examples.excluded(held, held.indexed, asker, on()) == "conversation_definition"
        picked = shown_for(cases, index, "우수 고객 재방문율", asker)
        assert picked == [] and sql_examples(picked) == [] and worked(picked) == []
    assert [c.id for c in shown_for(cases, index, "우수 고객 재방문율", alike)] == [case.id]
    # One that used no conversation's definition is anyone's.
    plain = store_with(kept())
    plain_index, _ = indexed(plain, kept().id)
    for asker in (other, none, alike):
        assert shown_for(plain, plain_index, "고객 A 재방문율", asker)


# ---- whether it still holds


def test_a_case_holds_while_its_spec_compiles_to_the_sql_it_compiled_to():
    case = kept()
    assert holds(case, on(snapshot(version=2))) == ""
    changed = snapshot(version=3)
    changed.metrics[0] = changed.metrics[0].model_copy(update={"aggregation": "count"})
    assert holds(case, on(changed)) == "needs_review"
    gone = snapshot(version=4)
    gone.metrics = gone.metrics[1:]
    assert holds(case, on(gone)) == "suspended"
    # An SQL example alone: while each table it read is known.
    alone = kept(answered(engine="direct"))
    assert holds(alone, on(snapshot(version=5))) == ""
    assert holds(alone, on(snapshot(version=6, tables=snapshot().tables[1:]))) == "suspended"


def test_a_case_that_no_longer_holds_is_not_shown():
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    changed = snapshot(version=3)
    changed.metrics[0] = changed.metrics[0].model_copy(update={"aggregation": "count"})
    assert shown_for(cases, index, "고객 A 재방문율", now=changed) == []
    assert shown_for(cases, index, "고객 A 재방문율", now=snapshot(version=2))


# ---- the documents' definitions it was read with (definitions_read)

LOYAL = DocumentDefinition(
    word="충성 고객",
    meaning="방문 10회 이상인 사용자",
    document_id="doc-1",
    document_name="고객 정의서",
    candidate_id="cand-1",
    read_as_words=True,
)
SALARY_BAND = DocumentDefinition(
    word="급여 등급",
    meaning="급여액 500 이상이면 상위",
    document_id="doc-2",
    candidate_id="cand-2",
    read_as_words=True,
)
LOYAL_ASKED = "충성 고객의 재방문율"


def test_a_definition_its_question_was_read_with_rewritten_in_place_is_shown_no_more():
    """The knowledge's version unchanged, the document's definition of a word the case's
    question says rewritten in place (a backfill, an edit; "10회" now "7회") or taken away:
    the case is not shown, though it was checked once before (held for the process), its
    trace saying which definition; one its question was not read with rewritten leaves it
    shown, and the definition back to what it said holds it again."""
    case = kept(answered(text=LOYAL_ASKED, documents=[LOYAL, SALARY_BAND]))
    assert set(case.document_definitions) == {"doc-1#cand-1"}
    cases = store_with(case)
    index, _ = indexed(cases, case.id)
    then = [LOYAL, SALARY_BAND]
    assert [c.id for c in shown_for(cases, index, LOYAL_ASKED, definitions=then)] == [case.id]
    seven = LOYAL.model_copy(update={"meaning": "방문 7회 이상인 사용자"})
    trace = Trace({"project_id": "p", "question_id": "q"})
    with tracing(trace), span("search.examples"):
        assert shown_for(cases, index, LOYAL_ASKED, definitions=[seven, SALARY_BAND]) == []
    [said] = [s["cases"] for s in trace.payload()["spans"]]
    assert said == {
        "found": [case.id],
        "reasons": ["definition_changed"],
        "shown": [],
        "definitions": {case.id: ["doc-1#cand-1"]},
    }
    held = cases.get("p", case.id)
    assert holds(held, on(definitions=[seven, SALARY_BAND])) == "definition_changed"
    # Its structure read anew by a backfill, its words the same: changed too.
    backfilled = LOYAL.model_copy(update={"structure": {"table": "dw.visits", "mapped": True}})
    assert holds(held, on(definitions=[backfilled, SALARY_BAND])) == "definition_changed"
    # Taken away (its card decided, its document deleted).
    assert holds(held, on(definitions=[SALARY_BAND])) == "definition_deleted"
    # Back to what it said: it holds again.
    assert holds(held, on(definitions=then)) == ""
    # One its question was not read with, rewritten: it still holds.
    other = SALARY_BAND.model_copy(update={"meaning": "급여액 700 이상이면 상위"})
    assert holds(held, on(definitions=[LOYAL, other])) == ""
    assert [c.id for c in shown_for(cases, index, LOYAL_ASKED, definitions=[LOYAL, other])] == [
        case.id
    ]


def test_a_definition_of_its_word_written_since_holds_it_no_more():
    """Confirmed when no document defined its word: a document defining it since is a
    reading of its question it was never confirmed on."""
    case = kept(answered(text=LOYAL_ASKED))
    assert case.document_definitions == {}
    assert holds(case, on(definitions=[SALARY_BAND])) == ""
    assert holds(case, on(definitions=[LOYAL, SALARY_BAND])) == "definition_added"


def test_a_case_kept_before_its_definitions_were_recorded_or_checked_on_none_read_is_not_shown():
    """Nothing says which definitions one kept before they were recorded was read with:
    never shown (a person confirms an answer made since). The registry unread, none holds."""
    legacy = kept(answered(legacy=True))
    assert legacy.document_definitions is None
    cases = store_with(legacy)
    index, _ = indexed(cases, legacy.id)
    assert holds(legacy, on()) == "definitions_unrecorded"
    assert shown_for(cases, index, "고객 A 재방문율") == []
    assert holds(kept(), Current(snapshot(), None)) == "definitions_unread"
    assert holds(kept(), on()) == ""


def test_a_case_s_definitions_are_read_as_its_scope_read_them_never_as_its_reader_s():
    """A document's words naming no column are no definition of a reader of a scope
    (document_definitions.within_view): a case answered within one was read without them,
    and is checked so, whoever reads it (a reader of all of the data, who holds them, is
    shown it as it was). One answered for all of the data was read with them."""
    visits = DataScope(tables=frozenset({"dw.visits"}))
    scoped = kept(answered(text=LOYAL_ASKED, within=AnsweredScope.of(visits)))
    assert scoped.document_definitions == {}
    assert holds(scoped, on(definitions=[LOYAL])) == ""
    whole = kept(answered(text=LOYAL_ASKED, documents=[LOYAL], question_id="question-2"))
    assert holds(whole, on(definitions=[LOYAL])) == ""
    assert holds(whole, on(definitions=[])) == "definition_deleted"


# ---- taken away, and late jobs


def test_a_late_preparation_never_brings_back_a_case_taken_away():
    cases = store_with(kept())
    memory = InMemorySearchIndex(DIM)
    index = ExampleIndex(memory.index(), embed_of([]))
    translated, _ = translator()

    def taken_while_translated(items, base):
        cases.delete("p", kept().id)
        return translated(items, base)

    done = prepare_case(
        cases, index, "p", kept().id, snapshot(), ("ko", "en"), taken_while_translated
    )
    assert done == {"skipped": "changed"} and cases.get("p", kept().id) is None
    assert memory.items[KNOWLEDGE] == {}

    # Taken away while its records were put: those it put dropped again.
    cases = store_with(kept())

    def put_then_taken(name, records):
        memory.put(name, records)
        cases.delete("p", kept().id)

    racing = ExampleIndex(
        SearchIndex(
            put=put_then_taken, delete=memory.delete, search=memory.search, visible=memory.visible
        ),
        embed_of([]),
    )
    assert prepare_case(cases, racing, "p", kept().id, snapshot(), ("ko",), None) == {
        "skipped": "changed"
    }
    assert memory.items[KNOWLEDGE] == {}


def test_a_case_suspended_while_it_is_prepared_stays_suspended_with_no_record():
    cases = store_with(kept())
    memory = InMemorySearchIndex(DIM)

    def put_then_suspended(name, records):
        memory.put(name, records)
        suspend_unread(
            cases,
            ExampleIndex(memory.index(), embed_of([])),
            snapshot(version=2, tables=snapshot().tables[1:]),
        )

    racing = ExampleIndex(
        SearchIndex(
            put=put_then_suspended,
            delete=memory.delete,
            search=memory.search,
            visible=memory.visible,
        ),
        embed_of([]),
    )
    assert prepare_case(cases, racing, "p", kept().id, snapshot(), ("ko",), None) == {
        "skipped": "changed"
    }
    case = cases.get("p", kept().id)
    assert case.status == "suspended" and case.indexed == [] and memory.items[KNOWLEDGE] == {}
    # Suspended, it is prepared no more.
    index = ExampleIndex(memory.index(), embed_of([]))
    assert prepare_case(cases, index, "p", kept().id, snapshot(), ("ko",), None) == {
        "skipped": "suspended"
    }


def test_a_source_removed_suspends_the_cases_that_read_it_and_drops_their_records():
    salary = QuerySpec(
        answerable=True,
        measures=[Measure(metric="hr.salaries.total", label="급여 총액")],
        time_sense="period",
    )
    on_salaries = answered(spec=salary, written=salary, question_id="question-2", text="급여 총액")
    on_salaries.answer.sql = compiled(snapshot(), salary, "급여 총액", DAY)[0]
    pay = kept(on_salaries)
    cases = store_with(kept(), pay)
    index, memory = indexed(cases, kept().id, pay.id, languages=("ko",))
    without_visits = snapshot(version=2, tables=snapshot().tables[1:])
    assert suspend_unread(cases, index, without_visits) == [kept().id]
    gone = cases.get("p", kept().id)
    assert gone.status == "suspended" and gone.status_reason == "source_removed"
    assert set(memory.items[KNOWLEDGE]) == set(cases.get("p", pay.id).indexed)
    assert cases.get("p", pay.id).status == "usable"
    assert shown_for(cases, index, "고객 A 재방문율", now=without_visits) == []


# ---- what is shown


def test_cases_are_shown_within_their_budget_one_too_long_left_out_whole():
    long = kept(answered(text="고객 'A'의 재방문율 " + "아주 " * 400, question_id="question-2"))
    short = kept()
    shown = worked([long, short], budget=worked([short])[0].size() + 10)
    assert [s.question for s in shown] == [short.question]
    # A case with no spec is an SQL example alone: the writer is shown none of it.
    alone = kept(answered(engine="direct"))
    assert worked([alone]) == [] and sql_examples([alone]) == [
        {"question": alone.question, "sql": alone.sql}
    ]


def test_a_reading_past_the_linking_target_is_written_with_the_cases_of_its_tables_alone():
    salary = QuerySpec(
        answerable=True,
        measures=[Measure(metric="hr.salaries.total", label="급여 총액")],
        time_sense="period",
    )
    on_salaries = answered(spec=salary, written=salary, question_id="question-2", text="급여 총액")
    on_salaries.answer.sql = compiled(snapshot(), salary, "급여 총액", DAY)[0]
    rate, pay = kept(), kept(on_salaries)
    # Unlinked, the prompt sends every table: each case.
    assert on_linked([rate, pay], snapshot()) == [rate, pay]

    def reading(*tables: str) -> KnowledgeSnapshot:
        return linked(snapshot(), Linked(tables=frozenset(tables), tier0=[], most=len(tables)))

    assert on_linked([rate, pay], reading("dw.visits")) == [rate]
    assert on_linked([rate, pay], reading("hr.salaries")) == [pay]
    assert on_linked([rate, pay], reading("dw.visits", "hr.salaries")) == [rate, pay]


def test_the_question_s_trace_holds_the_cases_found_why_each_was_left_out_and_those_shown():
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    trace = Trace({"project_id": "p", "question_id": "q"})
    changed = snapshot(version=3)
    changed.metrics[0] = changed.metrics[0].model_copy(update={"aggregation": "count"})
    with tracing(trace):
        for now in (snapshot(version=2), changed):
            with span("search.examples"):
                shown_for(cases, index, "고객 A 재방문율", now=now)
    said = [s["cases"] for s in trace.payload()["spans"]]
    assert said == [
        {"found": [kept().id], "reasons": ["shown"], "shown": [kept().id]},
        {"found": [kept().id], "reasons": ["needs_review"], "shown": []},
    ]


# ---- the knowledge index's own readers and cleaning


def test_the_knowledge_s_readers_never_take_a_case_s_record_and_its_indexing_keeps_them():
    memory = InMemorySearchIndex(DIM)
    search = KnowledgeSearch(InMemoryArtifactStore(), memory.index(), embed_of([]), "nova-test")
    search.index(snapshot())
    cases = store_with(kept())
    index = ExampleIndex(memory.index(), embed_of([]))
    prepare_case(cases, index, "p", kept().id, snapshot(), ("ko", "en"), translator()[0])
    case = cases.get("p", kept().id)
    # Question linking (find): none of its records, and none taking a knowledge item's place.
    seeds = search.find(snapshot(), "고객 A 재방문율")
    assert "dw.visits.return_rate" in seeds.metrics
    assert not any(EXAMPLE in r for r in seeds.reasons)
    # A word looked up (a definition's concept search, a document's entity links).
    assert all(
        kind != EXAMPLE
        for kind, _ in search.lookup(snapshot(), "재방문율", ("metric", "term", EXAMPLE))
    )
    assert search.lookup(snapshot(), "재방문율", (EXAMPLE,)) == []
    # The knowledge indexed again, changed: its records are no knowledge's to delete.
    changed = snapshot(version=2)
    changed.terms = []
    search.index(changed)
    assert set(case.indexed) <= set(memory.items[KNOWLEDGE])
    # The project erased: the knowledge's records and every case's.
    search.forget("p")
    assert forget_cases(cases, index, "p") == len(case.indexed)
    assert memory.items[KNOWLEDGE] == {}


def test_a_failed_or_slow_search_shows_no_case(monkeypatch):
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)

    def failing(name, query):
        raise RuntimeError("down")

    broken = ExampleIndex(SearchIndex(search=failing), embed_of([]))
    assert shown_for(cases, broken, "고객 A 재방문율") == []
    monkeypatch.setattr(verified_examples, "SEARCH_S", 0.01)
    stalled = threading.Event()

    def slow(name, query):
        stalled.wait(1)
        return index.index_records.search(name, query)

    late = ExampleIndex(SearchIndex(search=slow), embed_of([]))
    assert shown_for(cases, late, "고객 A 재방문율") == []
    stalled.set()
