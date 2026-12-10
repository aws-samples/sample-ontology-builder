"""Confirmed answers kept as cases and the cases a new question is written with
(application.questions.verified_examples): what a case keeps, its words in each language
as one case, what is shown to whom, whether it still holds, which the question's model
reads usable for it, and that nothing taken away or held out comes back, whatever the
index still holds. The model is a fake answering by the tool asked; synthetic words only."""

import json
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
    Once,
    PickedCases,
    Picking,
    Reader,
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
from core.query.definitions_read import UNVERIFIABLE, read_with
from core.query.document_held import MOST_PARTS
from core.query.execution_trace import Trace, annotate, span, tracing
from core.query.firewall import EVERYTHING, DataScope
from core.query.linking import Linked, linked
from core.query.notes import Note
from core.query.relevant_cases import TOOL
from core.query.spec import Condition, Measure, QuerySpec
from core.query.worked_examples import conversation_definitions
from core.stopping import Cancelled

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


class CaseReader:
    """The question's model as it reads the cases listed for it (core.query.relevant_cases):
    each case's verdict what `verdict` says of it as listed (usable, by default), with a
    reason; `answer`, its whole answer instead; `fails`, it raises; `wait`, it answers once
    set. Every request kept."""

    def __init__(self, verdict=lambda case: "usable", answer=None, fails=False, wait=None):
        self.verdict, self.answer, self.fails, self.wait = verdict, answer, fails, wait
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        if self.wait is not None:
            self.wait.wait(1)
        if self.fails:
            raise RuntimeError("model down")
        if self.answer is not None:
            return self.answer
        said = [
            {"id": c["id"], "why": f"{v}: {c['question']}", "verdict": v}
            for c in self.listed(request)
            for v in [self.verdict(c)]
        ]
        use = {"toolUse": {"name": TOOL, "input": {"cases": said}}}
        return {
            "output": {"message": {"content": [use]}},
            "usage": {"inputTokens": 900, "cacheReadInputTokens": 300, "outputTokens": 40},
        }

    @staticmethod
    def listed(request) -> list[dict]:
        return json.loads(request["messages"][0]["content"][0]["text"])["cases"]


def picked_for(
    cases,
    index,
    question: str,
    asker: Asker | None = None,
    now: KnowledgeSnapshot | None = None,
    definitions=(),
    model=None,
    found=None,
    unread=False,
) -> PickedCases:
    """What is picked for `question`, read by `model` (every case usable: CaseReader) with
    the metrics its knowledge search found (`found`); `unread`, with no reader."""
    held = on(now, definitions)
    reader = Reader(model or CaseReader(), "m", snapshot(), question, found)
    return VerifiedExamples(cases, index).picked(
        "p", question, asker or everyone(), lambda: held, None if unread else reader
    )


def shown_for(cases, index, question: str, asker=None, **given) -> list[VerifiedQuery]:
    return picked_for(cases, index, question, asker, **given).cases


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
    never shown (its question asked again, and that new answer confirmed, is a case of its
    own: test_questions). The registry unread, none holds."""
    legacy = kept(answered(legacy=True))
    assert legacy.document_definitions is None
    cases = store_with(legacy)
    index, _ = indexed(cases, legacy.id)
    assert holds(legacy, on()) == "definitions_unrecorded"
    assert shown_for(cases, index, "고객 A 재방문율") == []
    assert holds(kept(), Current(snapshot(), None)) == "definitions_unread"
    assert holds(kept(), on()) == ""


def test_a_case_read_past_what_code_reads_in_full_then_or_now_is_not_shown():
    """A formula its question says composed of more parts than code composes (document_held.
    MOST_PARTS): its answer keeps no definitions as if they were all (definitions_read.
    UNVERIFIABLE), and its case is never shown, whatever is held now. One kept whole whose
    question reads so now is not shown either, and holds again once it reads whole."""
    names = tuple(f"Rate{chr(65 + i // 26)}{chr(97 + i % 26)}" for i in range(MOST_PARTS + 2))

    def parts(n: int) -> list[DocumentDefinition]:
        return [
            DocumentDefinition(
                word=w,
                meaning=f"{w}: the document's figure",
                formula=f"{w} = {names[i + 1]} * 2" if i + 1 < n else f"{w} = amount * 2",
                document_id="doc-3",
                candidate_id=f"cand-{i}",
                read_as_words=True,
            )
            for i, w in enumerate(names[:n])
        ]

    asked = f"{names[0]} 알려줘"
    past = kept(answered(text=asked, documents=parts(MOST_PARTS + 2)))
    assert past.document_definitions == {UNVERIFIABLE: "part_limit"}
    assert holds(past, on(definitions=parts(MOST_PARTS + 2))) == "definitions_unverifiable"
    assert holds(past, on(definitions=parts(3))) == "definitions_unverifiable"
    whole = kept(answered(text=asked, documents=parts(3), question_id="question-2"))
    assert len(whole.document_definitions or {}) == 3
    assert holds(whole, on(definitions=parts(3))) == ""
    assert holds(whole, on(definitions=parts(MOST_PARTS + 2))) == "definitions_unverifiable"
    cases = store_with(whole)
    index, _ = indexed(cases, whole.id)
    assert shown_for(cases, index, asked, definitions=parts(MOST_PARTS + 2)) == []
    assert [c.id for c in shown_for(cases, index, asked, definitions=parts(3))] == [whole.id]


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


# ---- the definitions a question reads, as their source holds them now (question_runner)


def warm_runners(n: int = 2):
    """`n` question runners as the API and the worker wire them (app.py, deployed_runner:
    the documents' definitions read from the registry itself, document_definitions.pending,
    their documents still usable, kept by the source's revision, pending_revision), each its
    own process's, on one project's stores (in memory, as DynamoDB holds them for every
    process): the knowledge published, LOYAL and SALARY_BAND pending of their documents,
    and the case of LOYAL_ASKED confirmed on the definitions its question was read with."""
    from application.documents.document_store import InMemoryDocumentRepository
    from application.knowledge.document_definitions import (
        _keep_pending,
        pending,
        pending_revision,
        usable_documents,
    )
    from application.knowledge.expansion_store import InMemoryExpansionRepository
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
    from application.projects.source_store import InMemorySourceRepository
    from application.questions.question_runner import QuestionRunner
    from application.questions.question_store import InMemoryQuestionRepository
    from core.documents.model import Document

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, snapshot(), origin="t", applied="automatic", replaces=None)
    records, documents = InMemoryExpansionRepository(), InMemoryDocumentRepository()
    documents.source_epoch, documents._lock = versions.source_epoch, versions.source_epoch.lock
    for d in (LOYAL, SALARY_BAND):
        documents.put_new(
            Document(
                id=d.document_id,
                project_id="p",
                name=d.document_id,
                media_type="application/pdf",
                uploaded_by="alice",
                uploaded_at=WHEN,
                status="analyzed",
                analysis_version=1,
                sha256=d.document_id * 8,
            )
        )
        candidate = "CANDIDATE#" + d.candidate_id
        records.transact("p", {candidate: None}, {candidate: {"status": "open"}})
        _keep_pending(records, "p", d)
    memory = InMemorySearchIndex(DIM)
    runners = [
        QuestionRunner(
            InMemoryQuestionRepository(),
            versions,
            artifacts,
            InMemorySourceRepository(),
            "m",
            model_client=lambda: None,
            query_factory=lambda *_: None,
            definitions=lambda project: pending(
                records, project, usable=usable_documents(documents, records)
            ),
            definitions_revision=pending_revision(records, versions),
            knowledge_search=KnowledgeSearch(artifacts, memory.index(), embed_of([]), "nova-t"),
        )
        for _ in range(n)
    ]
    view = runners[0].snapshot("p")
    case = kept(answered(text=LOYAL_ASKED, documents=view._document_definitions))
    assert set(case.document_definitions or {}) == {"doc-1#cand-1"}
    cases = store_with(case)
    index = ExampleIndex(memory.index(), embed_of([]))
    prepare_case(cases, index, "p", case.id, snapshot(), ("ko", "en", "ja"), translator()[0])
    for runner in runners:
        runner.verified = cases
    return runners, records, documents, case


def next_question(runner) -> tuple[list[str], list[str]]:
    """The cases a runner's next question of LOYAL_ASKED is written with, and why each one
    found was left out: the question read as the runner reads one (its snapshot, the
    documents' definitions held in it), its cases picked and checked on that runner."""
    trace = Trace({"project_id": "p", "question_id": "q"})
    with tracing(trace):
        view = runner.snapshot("p")
        picked = runner.cases("p", LOYAL_ASKED, view, EVERYTHING, None, CaseReader())
    said = [s["cases"] for s in trace.payload()["spans"] if "cases" in s]
    return [c.id for c in picked.cases], [r for c in said for r in c.get("reasons", [])]


def test_the_next_question_reads_its_definitions_as_their_source_holds_them_in_every_process():
    """The registry rewritten or a definition taken away (pruned, its candidate decided,
    its document withdrawn), by any process: the next question of each runner, its caches
    as warm as they were (the definitions read kept, each case's check kept), reads them
    as they are and is shown no case read with them otherwise; one its question was not
    read with rewritten leaves the case shown, and one back to what it said shows it
    again (2026-12-10 review: a read kept 30 s gave the old list)."""
    from application.knowledge.document_definitions import _keep_pending

    runners, records, documents, case = warm_runners()
    for runner in runners:
        assert next_question(runner) == ([case.id], ["shown"])
        assert runner._definitions_read  # warm: the read kept, never cleared below
    pruned = "DOCUMENT_DEFINITION_PENDING#doc-1#cand-1"
    candidate = "CANDIDATE#cand-1"

    def each(shown: list[str], reasons: list[str]) -> None:
        for runner in runners:
            assert next_question(runner) == (shown, reasons)

    _keep_pending(records, "p", LOYAL.model_copy(update={"meaning": "방문 7회 이상인 사용자"}))
    each([], ["definition_changed"])
    _keep_pending(records, "p", LOYAL)
    each([case.id], ["shown"])
    _keep_pending(records, "p", SALARY_BAND.model_copy(update={"meaning": "급여액 700 이상"}))
    each([case.id], ["shown"])
    row = records.get("p", pruned)
    assert row is not None
    records.transact("p", {pruned: row.revision}, {}, {pruned})
    each([], ["definition_deleted"])
    _keep_pending(records, "p", LOYAL)
    each([case.id], ["shown"])
    opened = records.get("p", candidate)
    assert opened is not None
    records.transact("p", {candidate: opened.revision}, {candidate: {"status": "rejected"}})
    each([], ["definition_deleted"])
    decided = records.get("p", candidate)
    assert decided is not None
    records.transact("p", {candidate: decided.revision}, {candidate: {"status": "open"}})
    each([case.id], ["shown"])
    held = documents.get("p", "doc-1")
    assert held is not None
    documents.withdraw(held)
    each([], ["definition_deleted"])


def test_a_definitions_source_unread_or_of_no_revision_is_read_anew_each_question():
    """Its revision unreadable, or none wired: the definitions are read again for each
    question, never kept past what they were read at; the source unread, no case holds."""
    runners, _, _, case = warm_runners(1)
    [runner] = runners
    reads: list[int] = []
    source = runner.definitions
    assert source is not None

    def counted(project: str) -> list[DocumentDefinition]:
        reads.append(1)
        return source(project)

    def unreadable(_project: str) -> object:
        raise RuntimeError("throttled")

    runner.definitions = counted
    runner.definitions_revision = unreadable
    for _ in range(2):
        assert next_question(runner)[0] == [case.id]
    assert len(reads) == 4  # the question's reading and its cases' check, each question
    runner.definitions_revision = None
    assert next_question(runner)[0] == [case.id] and len(reads) == 6

    def down(_project: str) -> list[DocumentDefinition]:
        raise RuntimeError("registry down")

    runner.definitions = down
    assert next_question(runner) == ([], ["definitions_unread"])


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
        {
            "found": [kept().id],
            "reasons": ["shown"],
            "shown": [kept().id],
            "relevance": {kept().id: {"verdict": "usable", "why": f"usable: {ASKED}"}},
        },
        {"found": [kept().id], "reasons": ["needs_review"], "shown": []},
    ]


# ---- which of them the question's model reads usable for it (relevant_cases)


def three_alike() -> tuple[InMemoryVerifiedRepository, ExampleIndex, dict[str, str]]:
    """Three cases found for a question of the revisit rate (each says it), and each one's
    id by the customer its question names."""
    made = {
        who: kept(answered(text=f"고객 '{who}'의 재방문율", question_id=f"question-{who}"))
        for who in "ABC"
    }
    cases = store_with(*made.values())
    index, _ = indexed(cases, *(c.id for c in made.values()), languages=("ko",))
    return cases, index, {who: c.id for who, c in made.items()}


def by_customer(**verdicts: str):
    return lambda case: next(v for who, v in verdicts.items() if f"'{who}'" in case["question"])


def test_only_the_cases_read_usable_for_the_question_are_shown_each_other_with_its_verdict():
    cases, index, ids = three_alike()
    model = CaseReader(by_customer(A="usable", B="unrelated", C="conflicts"))
    trace = Trace({"project_id": "p", "question_id": "q"})
    with tracing(trace), span("search.examples"):
        picked = picked_for(cases, index, "고객 A 재방문율", model=model)
    assert [c.id for c in picked.cases] == [ids["A"]]
    # One request read the three, beside the question; its tokens are the question's.
    [request] = model.calls
    assert len(CaseReader.listed(request)) == 3
    assert picked.tokens == {"input": 900, "cached": 300, "written": 0, "output": 40}
    [said] = [s["cases"] for s in trace.payload()["spans"]]
    assert dict(zip(said["found"], said["reasons"], strict=True)) == {
        ids["A"]: "shown",
        ids["B"]: "relevance_unrelated",
        ids["C"]: "relevance_conflicts",
    }
    assert said["shown"] == [ids["A"]]
    # Each one read keeps its verdict and the model's reason, in the trace alone.
    assert said["relevance"][ids["B"]] == {
        "verdict": "unrelated",
        "why": "unrelated: 고객 'B'의 재방문율",
    }


def test_a_case_read_unclear_unanswered_or_with_the_reading_failing_late_or_unread_is_not_shown(
    monkeypatch, caplog
):
    """It fails closed: no verdict of usable, no case."""
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    question = "고객 A 재방문율"

    def reasons(**given) -> list[str]:
        trace = Trace({"project_id": "p", "question_id": "q"})
        with tracing(trace), span("search.examples"):
            assert shown_for(cases, index, question, **given) == []
        [said] = [s["cases"] for s in trace.payload()["spans"]]
        return said["reasons"]

    def answering(*blocks) -> CaseReader:
        return CaseReader(answer={"output": {"message": {"content": list(blocks)}}})

    def use(given, name=TOOL):
        return {"toolUse": {"name": name, "input": given}}

    usable = {"cases": [{"id": "C0", "why": "same", "verdict": "usable"}]}
    assert reasons(model=CaseReader(lambda _: "unclear")) == ["relevance_unclear"]
    # Said nothing of it, said in words, by another tool, twice, or two verdicts of it.
    assert reasons(model=answering(use({"cases": []}))) == ["relevance_unanswered"]
    assert reasons(model=answering({"text": "C0 usable"})) == ["relevance_unanswered"]
    assert reasons(model=answering(use(usable, name="record_query"))) == ["relevance_unanswered"]
    assert reasons(model=answering(use(usable), use(usable))) == ["relevance_unanswered"]
    two = {"cases": [*usable["cases"], {"id": "C0", "why": "other", "verdict": "unrelated"}]}
    assert reasons(model=answering(use(two))) == ["relevance_unanswered"]
    # The reading failing, or past its time: none, the failure logged without its words.
    with caplog.at_level("WARNING"):
        assert reasons(model=CaseReader(fails=True)) == ["relevance_failed"]
    assert "relevant.read_failed error=RuntimeError" in caplog.text
    monkeypatch.setattr(verified_examples, "READ_S", 0.01)
    held = threading.Event()
    assert reasons(model=CaseReader(wait=held)) == ["relevance_late"]
    held.set()
    monkeypatch.undo()
    # No reader: none read, none shown.
    assert reasons(unread=True) == ["relevance_unread"]
    # Read usable, it is.
    assert [c.id for c in shown_for(cases, index, question, model=answering(use(usable)))] == [
        kept().id
    ]


def test_a_case_is_read_with_what_it_computes_and_the_code_s_evidence_of_its_metrics():
    """Listed: its question, what it computes, its spec as written, each metric by id as the
    knowledge computes it now, and of those the ones the question's knowledge search found
    (none ran: None) and the ones it names. None found or named is no exclusion: the model
    reads it as it reads the others (an aggregate of columns names no metric)."""
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    rate = "dw.visits.return_rate"

    def listed(question: str, found=None) -> dict:
        model = CaseReader()
        assert shown_for(cases, index, question, model=model, found=found)
        [request] = model.calls
        [one] = CaseReader.listed(request)
        return one

    one = listed("고객 A 재방문율")
    assert one["id"] == "C0" and one["question"] == ASKED
    assert one["computes"] == "재방문율; 사용자 = A"
    assert one["spec"]["measures"] == [{"metric": rate, "label": "재방문율"}]
    assert "sql" not in one and one["definitions"] == []
    assert one["metrics"] == {
        rate: {
            "label": "재방문율",
            "computes": "count_distinct(uid)",
            "table": "dw.visits",
            "description": "한 번 이상 다시 찾은 사용자의 비율",
        }
    }
    assert one["metric_evidence"] == {"found": None, "named": [rate]}
    assert listed("고객 A 재방문율", found=frozenset({rate}))["metric_evidence"]["found"] == [rate]
    other = listed("고객 A 재방문율", found=frozenset({"hr.salaries.total"}))
    assert other["metric_evidence"] == {"found": [], "named": [rate]}
    # Asked in other words, its metric named by none of its names: read all the same.
    assert listed("고객 A가 다시 찾은 비율")["metric_evidence"] == {"found": None, "named": []}
    # An SQL example alone: its SQL, no metric.
    alone = kept(answered(engine="direct", spec=None, written=None, question_id="question-2"))
    sql_cases = store_with(alone)
    sql_index, _ = indexed(sql_cases, alone.id, languages=("ko",))
    model = CaseReader()
    assert [c.id for c in shown_for(sql_cases, sql_index, "고객 A 재방문율", model=model)] == [
        alone.id
    ]
    [one] = CaseReader.listed(model.calls[0])
    assert one["sql"] == alone.sql and "spec" not in one and one["metrics"] == {}


def test_a_case_is_read_with_the_definitions_it_was_read_with_as_they_are_held_now():
    """The documents' definitions it was read with (by their keys, as the registry holds
    them now: alike, or it would not hold) and its conversation's (as the question's own
    conversation holds them alike)."""
    case = kept(answered(text=LOYAL_ASKED, documents=[LOYAL, SALARY_BAND]))
    cases = store_with(case)
    index, _ = indexed(cases, case.id)
    model = CaseReader()
    assert shown_for(cases, index, LOYAL_ASKED, model=model, definitions=[LOYAL, SALARY_BAND])
    [one] = CaseReader.listed(model.calls[0])
    assert one["definitions"] == [
        {"word": "충성 고객", "meaning": "방문 10회 이상인 사용자", "source": "document"}
    ]
    three = defined("구매 3회 이상", "c1")
    mine = kept(answered(definitions=three, text="우수 고객의 재방문율", question_id="question-2"))
    cases = store_with(mine)
    index, _ = indexed(cases, mine.id)
    term = TermKnowledge(
        term="우수 고객", meaning="구매 3회 이상", source="conversation:c3", added_by="bob",
        added_at=WHEN,
    )  # fmt: skip
    asker = Asker(EVERYTHING, relations(snapshot()), defined("구매 3회 이상", "c3"))
    model = CaseReader()
    reader = Reader(model, "m", snapshot(terms=[term]), "우수 고객 재방문율")
    picked = VerifiedExamples(cases, index).picked(
        "p", "우수 고객 재방문율", asker, lambda: on(), reader
    )
    assert [c.id for c in picked.cases] == [mine.id]
    sent = json.loads(model.calls[0]["messages"][0]["content"][0]["text"])
    [one] = sent["cases"]
    assert one["definitions"] == [
        {"word": "우수 고객", "meaning": "구매 3회 이상", "source": "conversation"}
    ]
    # And the question's own definitions in hand, beside the cases.
    assert {"word": "우수 고객", "meaning": "구매 3회 이상", "source": "conversation"} in sent[
        "in_hand"
    ]


def test_of_those_read_usable_the_first_most_are_shown_and_only_so_many_are_read(monkeypatch):
    cases, index, _ = three_alike()
    trace = Trace({"project_id": "p", "question_id": "q"})
    reader = Reader(CaseReader(), "m", snapshot(), "고객 A 재방문율")
    with tracing(trace), span("search.examples"):
        picked = VerifiedExamples(cases, index).picked(
            "p", "고객 A 재방문율", everyone(), lambda: on(), reader, most=1
        )
    [said] = [s["cases"] for s in trace.payload()["spans"]]
    assert len(picked.cases) == 1 and said["reasons"].count("shown") == 1
    assert said["reasons"].count("past_most") == 2
    # Past the most listed, none is read further; one too long to list is left out unread.
    monkeypatch.setattr(verified_examples, "MOST_LISTED", 2)
    model = CaseReader()
    assert len(shown_for(cases, index, "고객 A 재방문율", model=model)) == 2
    assert len(CaseReader.listed(model.calls[0])) == 2
    monkeypatch.setattr(verified_examples, "LISTED_CHARS", 10)
    model = CaseReader()
    trace = Trace({"project_id": "p", "question_id": "q"})
    with tracing(trace), span("search.examples"):
        assert shown_for(cases, index, "고객 A 재방문율", model=model) == []
    [said] = [s["cases"] for s in trace.payload()["spans"]]
    assert said["reasons"] == ["relevance_unlisted"] * 2 and model.calls == []


def test_a_question_s_cases_are_picked_once_in_its_trace_whichever_path_reads_them_first():
    """Picking: none picked before a path reads them or the runner begins them, one pick
    however many read them, in the question's trace from whichever thread; what it spent
    once it is done, none while it is read (not waited for); a stop reaches the reader."""
    picks_made: list[int] = []

    def pick() -> PickedCases:
        picks_made.append(1)
        with span("search.examples"):
            annotate(cases={"found": [kept().id]})
        return PickedCases([kept()], {"input": 900})

    trace = Trace({"project_id": "p", "question_id": "q"})
    with tracing(trace):
        picks = Picking(pick)
    assert picks.tokens() == {} and picks_made == []
    picks.begin()
    picks.begin()
    assert [c.id for c in picks.get()] == [kept().id] == [c.id for c in picks.get()]
    assert picks_made == [1] and picks.tokens() == {"input": 900}
    assert [s["cases"] for s in trace.payload()["spans"]] == [{"found": [kept().id]}]
    reading = threading.Event()
    late = Picking(lambda: PickedCases([], {"input": 1}) if reading.wait(5) else PickedCases())
    late.begin()
    assert late.tokens() == {}
    reading.set()
    assert late.get() == [] and late.tokens() == {"input": 1}

    def stopped() -> PickedCases:
        raise Cancelled()

    with pytest.raises(Cancelled):
        Picking(stopped).get()
    # Once: computed at its first call alone, and known without waiting while it is.
    entered, done = threading.Event(), threading.Event()
    computed: list[int] = []

    def value() -> int:
        entered.set()
        done.wait(5)
        computed.append(1)
        return 7

    once = Once(value)
    first = threading.Thread(target=once)
    first.start()
    assert entered.wait(5) and once.known() is None
    done.set()
    first.join(5)
    assert once() == 7 == once.known() and computed == [1]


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
