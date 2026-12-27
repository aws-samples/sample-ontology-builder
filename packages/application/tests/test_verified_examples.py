"""Confirmed answers kept as cases and the cases a new question is written with
(application.questions.verified_examples): what a case keeps, its words in each language
as one case, what is shown to whom, whether it still holds, which the question's model
reads usable for it, and that nothing taken away or held out comes back, whatever the
index still holds. The model is a fake answering by the tool asked; synthetic words only."""

import json
import sys
import threading
import time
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
    Deadline,
    ExampleIndex,
    Once,
    PickedCases,
    Picking,
    Reader,
    VerifiedExamples,
    case_id,
    ending_picks,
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
from core.query.explored import Explored, Held, Premise
from core.query.firewall import EVERYTHING, DataScope
from core.query.linking import Linked, linked
from core.query.notes import Note
from core.query.relevant_cases import TOOL
from core.query.spec import Condition, Measure, QuerySpec
from core.query.worked_examples import conversation_definitions
from core.stopping import Cancelled, Spent, StoppedClient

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
    deadline: Deadline | None = None,
) -> PickedCases:
    """What is picked for `question`, read by `model` (every case usable: CaseReader) with
    the metrics its knowledge search found (`found`); `unread`, with no reader; by
    `deadline` (none: PICK_S from now)."""
    held = on(now, definitions)
    reader = Reader(model or CaseReader(), "m", snapshot(), question, found)
    return VerifiedExamples(cases, index).picked(
        "p",
        question,
        asker or everyone(),
        lambda: held,
        None if unread else reader,
        deadline=deadline,
    )


def shown_for(cases, index, question: str, asker=None, **given) -> list[VerifiedQuery]:
    return picked_for(cases, index, question, asker, **given).cases


# ---- what a case keeps (§1)


@pytest.mark.parametrize("pinned", [None, date(2026, 10, 1)])
def test_confirming_later_keeps_the_date_of_the_answer(pinned):
    from application.questions.verified_reference import reference_of

    question = answered().model_copy(
        update={"asked_at": datetime(2026, 11, 19, 16, 30, tzinfo=UTC), "reference_day": pinned}
    )
    expected = pinned or date(2026, 11, 20)
    assert reference_of(question).as_of == expected
    assert kept(question).reference_day == expected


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


VISITS = frozenset({"dw.visits"})
# A document's words naming the column they are about: read by whoever may read both.
REGULAR = DocumentDefinition(
    word="단골",
    meaning="uid가 있는 방문",
    document_id="doc-1",
    candidate_id="cand-9",
    named=[("dw.visits", "uid")],
    read_as_words=True,
)
REGULAR_ASKED = "단골의 재방문율"


def asked_within(documents: frozenset[str], read: list[DocumentDefinition], **given):
    """The case of an answer a person of the visits, granted `documents`, was given."""
    scope = AnsweredScope.of(DataScope(tables=VISITS, documents=documents))
    return kept(answered(text=REGULAR_ASKED, within=scope, documents=read, **given))


def test_a_case_is_checked_with_the_documents_its_asker_read_and_no_other():
    """What its asker was not granted is no definition its question was read with, then or
    now: holding it now changes nothing for the case. What they were granted is."""
    theirs = asked_within(frozenset({"document:doc-1"}), [REGULAR])
    assert set(theirs.document_definitions) == {"doc-1#cand-9"}
    assert holds(theirs, on(definitions=[REGULAR])) == ""
    assert holds(theirs, on(definitions=[])) == "definition_deleted"
    without = asked_within(frozenset(), [], question_id="question-2")
    assert without.document_definitions == {}
    assert holds(without, on(definitions=[REGULAR])) == ""
    # The same words asked by one granted the document since would be read with it: the case
    # of an answer read without it is still checked as it was read.
    other = asked_within(frozenset({"document:doc-2"}), [], question_id="question-3")
    assert holds(other, on(definitions=[REGULAR])) == ""


def test_a_case_of_a_collection_is_checked_with_the_documents_it_holds_now():
    """The scope kept says the collection granted, never which documents it held: those are
    what the project holds now. Unknown, none of them is read, and the case does not hold."""
    case = asked_within(frozenset({"collection:manuals"}), [REGULAR])
    held = {"doc-1": "collection:manuals"}

    def now(collected: dict[str, str]) -> Current:
        return Current(snapshot(), [REGULAR], collected=collected)

    assert holds(case, now(held)) == ""
    # Moved out of the collection, or of another that its asker was not granted.
    assert holds(case, now({})) == "definition_deleted"
    assert holds(case, now({"doc-1": "collection:others"})) == "definition_deleted"
    assert holds(case, now(held)) == ""


def test_a_case_is_compiled_on_the_knowledge_as_its_asker_sees_it():
    """`view` (views.view_of, from the runner): a figure its asker may not read now is none
    of theirs, whatever the version holds, and the case that computed it is shown no more."""
    case = asked_within(frozenset(), [])
    assert case.spec is not None
    read: list[DataScope] = []

    def without_the_figure(whole: KnowledgeSnapshot, scope: DataScope) -> KnowledgeSnapshot:
        read.append(scope)
        return whole.model_copy(update={"metrics": whole.metrics[1:]})

    later = snapshot(version=2)
    assert holds(case, Current(later, [])) == ""
    verified_examples._HELD.clear()
    verified_examples._READ.clear()
    assert holds(case, Current(later, [], without_the_figure)) == "suspended"
    assert {s.tables for s in read} == {VISITS}
    # Confirmed by its asker's view too: a spec that does not compile on it is not kept.
    asked = answered(
        text=REGULAR_ASKED, within=AnsweredScope.of(DataScope(tables=VISITS)), documents=[]
    )
    names = relations(snapshot())
    assert kept_case(asked, "bob", WHEN, snapshot(), names).spec is not None
    assert kept_case(asked, "bob", WHEN, snapshot(), names, without_the_figure).spec is None


# ---- the definitions a question reads, as their source holds them now (question_runner)


def warm_runners(n: int = 2):
    """`n` question runners as the API and the worker wire them (app.py, deployed_runner:
    the documents' definitions read from the registry itself, document_definitions.pending,
    their documents still usable, kept by the source's revision, pending_revision), each its
    own process's, on one project's stores (in memory, as DynamoDB holds them for every
    process): the knowledge published, LOYAL and SALARY_BAND pending of their documents,
    and the case of LOYAL_ASKED confirmed on the definitions its question was read with."""
    from application.documents.collection_store import (
        InMemoryCollectionRepository,
        VisibleDocuments,
    )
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
    usable = usable_documents(VisibleDocuments(documents, InMemoryCollectionRepository()), records)
    runners = [
        QuestionRunner(
            InMemoryQuestionRepository(),
            versions,
            artifacts,
            InMemorySourceRepository(),
            "m",
            model_client=lambda: None,
            query_factory=lambda *_: None,
            definitions=lambda project: pending(records, project, usable=usable),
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


def test_withdrawn_raw_document_field_stops_a_case_before_translation_and_indexing():
    case = kept().model_copy(
        update={"document_definitions": {"document:guide#analysis-1/segment-0@0-99": "receipt"}}
    )
    cases = store_with(case)
    memory = InMemorySearchIndex(DIM)
    index = ExampleIndex(memory.index(), embed_of([]))
    done = prepare_case(
        cases,
        index,
        "p",
        case.id,
        snapshot(),
        ("ko", "en"),
        translator()[0],
        current_fields=lambda user: {},
    )
    assert done == {"skipped": "document_changed"} and not cases.get("p", case.id).indexed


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


def test_sql_right_only_while_the_data_keeps_something_is_shown_where_that_is_checked():
    asked = answered(engine="direct")
    asked.answer.explored = Explored(
        knowledge_version=1,
        rests_on=[Held(said="한 고객은 하루 한 번", check="SELECT TRUE AS ok", holds=True)],
    )
    cases = InMemoryVerifiedRepository()
    cases.create(kept(asked))
    [case] = cases.list("p")
    assert case.rests_on == [Premise(said="한 고객은 하루 한 번", check="SELECT TRUE AS ok")]
    assert "rests_on" not in case.model_dump()  # stored, never served

    assert sql_examples([case]) == []
    assert sql_examples([case], checks=True) == [
        {"question": case.question, "sql": case.sql, "rests_on": ["한 고객은 하루 한 번"]}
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
    held = threading.Event()
    assert reasons(model=CaseReader(wait=held), deadline=Deadline(0.05)) == ["relevance_late"]
    held.set()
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

    def pick(deadline: Deadline) -> PickedCases:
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
    late = Picking(lambda _: PickedCases([], {"input": 1}) if reading.wait(5) else PickedCases())
    late.begin()
    assert late.tokens() == {}
    reading.set()
    assert late.get() == [] and late.tokens() == {"input": 1}

    def stopped(_: Deadline) -> PickedCases:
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


def runner_picking(monkeypatch, past: bool, decided: bool = False):
    """A question runner asking a question (QuestionRunner.ask), its stand-ins: the pick
    (`cases`) gives the kept case, saying when it began and with what the knowledge
    search found; past the target (`past`) the knowledge search finds `seeds` and the
    tables' linking waits for the pick to have begun; the question's reading (`answer`)
    waits likewise before its writer and a later path read the cases (`decided`: the
    knowledge decides it first, nothing read)."""
    import application.questions.question_runner as module
    from application.questions.question_runner import QuestionRunner
    from application.questions.verified_examples import picked_now
    from core.query.worked_examples import payload

    runner = QuestionRunner(
        questions=None, knowledge=None, artifacts=None, sources=None, model_id="m",
        models=("m",), model_client=lambda: None, query_factory=lambda *_: None,
    )  # fmt: skip
    runner._kept_newest = lambda *_: {}
    runner._measure_on_demand = lambda *_: None
    runner.sql_runner = lambda *_: None
    began = threading.Event()
    picks: list[object] = []
    seeds = object()
    seen: list[tuple[dict, list[str]]] = []

    def cases(project_id, text, snapshot, scope, engine, client, searched=None, deadline=None):
        picks.append(searched)
        began.set()
        return PickedCases([kept()], {"input": 900})

    def link(text, snapshot, client, model_id, **options):
        assert began.wait(5), "the pick had not begun beside the tables' linking"
        return Linked(tables=frozenset({"dw.visits"}), tier0=[], most=1)

    def answer(text, over, **options):
        if not decided:
            assert began.wait(5), "the pick had not begun before the question was read"
            seen.append((payload(), [c.id for c in picked_now()]))
        return Answer(question=text, status="answered", knowledge_version=over.version)

    runner.cases = cases
    runner._searched = lambda *_: seeds
    monkeypatch.setattr(module.linking, "needed", lambda *_: past)
    monkeypatch.setattr(module.linking, "link", link)
    monkeypatch.setattr(module, "early_choice", lambda *_: "asked" if decided else None)
    monkeypatch.setattr(module, "early_missing", lambda *_: None)
    monkeypatch.setattr(module, "answer", answer)
    return runner, picks, seen, seeds


@pytest.mark.parametrize("past", [False, True])
def test_the_runner_picks_a_question_s_cases_once_as_soon_as_their_inputs_exist(monkeypatch, past):
    """Within the linking target at once (no knowledge search runs before its writer), past
    it once the knowledge search found its metrics and beside its tables' linking: begun
    before anything reads them, picked once however many read them, and what its writer
    and a later path read is that one pick, its reading's tokens the question's."""
    runner, picks, seen, seeds = runner_picking(monkeypatch, past)
    found = runner.ask("p", "고객 A 재방문율", snapshot())
    assert picks == [seeds if past else None]
    [(shown, sql)] = seen
    assert [e["question"] for e in shown["worked_examples"]["examples"]] == [ASKED]
    assert sql == [kept().id]
    assert found.tokens.get("input", 0) >= 900


def test_a_question_past_the_target_its_knowledge_decides_first_picks_no_case(monkeypatch):
    runner, picks, seen, _ = runner_picking(monkeypatch, past=True, decided=True)
    runner.ask("p", "고객 A 재방문율", snapshot())
    assert picks == [] and seen == []


# ---- one time for the whole pick (verified_examples.Deadline), however its steps wait


def held_busy(pool) -> threading.Event:
    """Every worker of `pool` busy (each begun) until the event returned is set."""
    release, begun = threading.Event(), threading.Semaphore(0)

    def hold() -> None:
        begun.release()
        release.wait(10)

    for _ in range(pool._max_workers):
        pool.submit(hold)
    for _ in range(pool._max_workers):
        assert begun.acquire(timeout=5)
    return release


def watched_pick(cases, index, searched: list[str], model, now=None, stopped=None):
    """The pick of ASKED as the question runner makes it (Picking of VerifiedExamples.
    picked, in its trace's span), its index searches kept in `searched`."""

    def counted(name, query):
        searched.append(name)
        return index.index_records.search(name, query)

    watched = ExampleIndex(SearchIndex(search=counted), embed_of([]))
    reader = Reader(model, "m", snapshot(), ASKED, None)

    def pick(deadline: Deadline) -> PickedCases:
        with span("search.examples"):
            return VerifiedExamples(cases, watched).picked(
                "p", ASKED, everyone(), now or (lambda: on()), reader, deadline=deadline
            )

    return Picking(pick, stopped)


@pytest.mark.parametrize("queue", ["_PICKING", "_SEARCHES", "_READINGS"])
def test_no_step_of_a_pick_waiting_past_its_time_in_a_full_queue_ever_runs(monkeypatch, queue):
    """Every worker of its queue busy (other questions' picks, searches or readings): its
    writer waits for its cases until the pick's time at most and is written without them,
    and the step that waited never runs once a worker is free: no search, no model call
    (2026-12-10 review §5). A pick begun and never read, its time past before a worker
    took it, never runs either."""
    monkeypatch.setattr(verified_examples, "PICK_S", 0.3)
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    searched: list[str] = []
    model = CaseReader()
    pool = getattr(verified_examples, queue)
    release = held_busy(pool)
    trace = Trace({"project_id": "p", "question_id": "q"})
    try:
        with tracing(trace):
            picks = watched_pick(cases, index, searched, model)
            unread = watched_pick(cases, index, searched, model)
            began = time.monotonic()
            assert picks.get() == []
            assert time.monotonic() - began < 2
            unread.begin()
            time.sleep(0.4)
    finally:
        release.set()
    pool.submit(lambda: None).result(5)  # what waited before it is taken (or skipped)
    assert unread.get() == []
    if queue != "_READINGS":
        assert searched == []
    assert model.calls == []
    [wait] = [s for s in trace.payload()["spans"] if s["kind"] == "cases.wait"]
    assert wait["waited"] is True
    if queue == "_PICKING":
        assert wait["late"] is True


def test_a_slow_read_of_what_its_cases_are_checked_on_leaves_none_and_begins_no_reading(
    monkeypatch,
):
    """The project's knowledge and definitions its cases are checked on read past the pick's
    time: its writer is given none at that time, not once the read ends, and their reading
    never begins (pick_late)."""
    monkeypatch.setattr(verified_examples, "PICK_S", 0.2)
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    model = CaseReader()
    read = threading.Event()

    def slow() -> Current:
        time.sleep(0.5)
        read.set()
        return on()

    trace = Trace({"project_id": "p", "question_id": "q"})
    with tracing(trace):
        picks = watched_pick(cases, index, [], model, now=slow)
        assert picks.get() == [] and not read.is_set()
    assert read.wait(5)
    assert picks._begun is not None and picks._begun.result(5).cases == []
    assert model.calls == []
    [said] = [s["cases"] for s in trace.payload()["spans"] if "cases" in s]
    assert said["reasons"] == ["pick_late"] and said["late"] == "read"


def test_a_reading_past_the_pick_s_time_is_never_read_and_what_it_spends_is_the_question_s():
    """The model answering the reading of its cases past the pick's time: none is shown,
    its answer never read once it comes; what it spends is counted as the question's model
    calls are (core.stopping.Spent, through the question's StoppedClient), the call still
    being answered while it runs (the run waits for it once its question is kept:
    QuestionRunner._billed_late)."""
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    spent = Spent()
    slow = CaseReader(wait=threading.Event())  # answers after 1 s
    found = picked_for(
        cases, index, ASKED, model=StoppedClient(slow, lambda: False, spent), deadline=Deadline(0.2)
    )
    assert found.cases == [] and found.tokens == {}
    assert not spent.idle(0)
    assert spent.idle(5)
    assert spent.tokens["input"] == 900 and len(slow.calls) == 1


def test_a_question_stopped_begins_no_step_of_its_pick_and_stops_its_reader():
    """Its stop read as each step of its pick begins (Deadline.over): stopped before its
    search, none runs; stopped while it is searched, its reading never begins; its reader's
    model stopped as it is called (StoppedClient), the stop reaches its writer."""
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    searched: list[str] = []
    model = CaseReader()
    stopped = [True]
    picks = watched_pick(cases, index, searched, model, stopped=lambda: stopped[0])
    assert picks.get() == [] and searched == [] and model.calls == []

    stopped[0] = False

    def stopping() -> Current:
        stopped[0] = True
        return on()

    picks = watched_pick(cases, index, searched, model, now=stopping, stopped=lambda: stopped[0])
    assert picks.get() == [] and set(searched) == {KNOWLEDGE} and model.calls == []

    refused = StoppedClient(model, lambda: True)
    with pytest.raises(Cancelled):
        watched_pick(cases, index, [], refused).get()
    assert model.calls == []


def test_a_question_answered_begins_no_step_of_its_pick_not_begun_by_then():
    """ask (ending_picks) ends each pick it made as it returns: a pick still waiting for
    its search to begin never searches, never reads."""
    cases = store_with(kept())
    index, _ = indexed(cases, kept().id)
    searched: list[str] = []
    model = CaseReader()
    go = threading.Event()

    def counted(name, query):
        searched.append(name)
        return index.index_records.search(name, query)

    watched = ExampleIndex(SearchIndex(search=counted), embed_of([]))
    reader = Reader(model, "m", snapshot(), ASKED, None)

    def waiting(deadline: Deadline) -> PickedCases:
        go.wait(5)
        return VerifiedExamples(cases, watched).picked(
            "p", ASKED, everyone(), lambda: on(), reader, deadline=deadline
        )

    @ending_picks
    def asking() -> Picking:
        picks = Picking(waiting)
        picks.begin()
        return picks

    picks = asking()
    go.set()
    assert picks._begun is not None and picks._begun.result(5).cases == []
    assert searched == [] and model.calls == []


def test_a_question_s_cases_are_picked_on_it_as_its_run_reads_it_never_before(monkeypatch):
    """Begun at once within the linking target, the pick reads the question as its run
    reads it (QuestionRunner._answered, then ask): its person's view of the knowledge and
    their scope, the words their conversation defined and the reply it answers; never the
    bare knowledge (2026-12-10 review §5)."""
    import application.questions.question_runner as module
    from application.analysis.analysis import Stop
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
    from application.projects.source_store import InMemorySourceRepository
    from application.questions.question_runner import QuestionRunner
    from application.questions.question_store import InMemoryQuestionRepository, TermAnswer
    from application.questions.scoped_sql import Billed

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, snapshot(), origin="t", applied="automatic", replaces=None)
    questions = InMemoryQuestionRepository()
    reply = Question(
        id="reply",
        project_id="p",
        conversation_id="c1",
        question=ASKED,
        asked_by="alice",
        asked_at=WHEN,
        status="running",
        term_answer=TermAnswer(question_id="first", text="재방문은 7일 안에 다시 온 방문"),
    )
    questions.put(reply)
    runner = QuestionRunner(
        questions, versions, artifacts, InMemorySourceRepository(), "m",
        model_client=lambda: None, query_factory=lambda *_: None,
    )  # fmt: skip

    def said(word: str, meaning: str) -> TermKnowledge:
        return TermKnowledge(
            term=word, meaning=meaning, source="conversation:c1", added_by="alice", added_at=WHEN
        )

    told, taught = said("방문", "로그인한 날"), said("재방문", "7일 안에 다시 온 방문")

    def with_term(shot: KnowledgeSnapshot, term: TermKnowledge) -> KnowledgeSnapshot:
        return shot.model_copy(update={"terms": [*shot.terms, term]})

    runner._told = lambda question, shot, turns, own: (with_term(shot, told), [told])
    runner._learn = lambda question, shot, answered: (with_term(shot, taught), taught, [taught])
    runner.learn = lambda *_: None
    runner.later = lambda *_a, **_k: []
    runner._kept_newest = lambda *_: {}
    runner._measure_on_demand = lambda *_: None
    runner.sql_runner = lambda *_: None
    began = threading.Event()
    seen: list[tuple[set[str], DataScope, list[str]]] = []

    def cases(project_id, text, shot, scope, engine, client, searched=None, deadline=None):
        seen.append(({t.term for t in shot.terms}, scope, [t.id for t in shot.tables]))
        began.set()
        return PickedCases()

    def answer(text, over, **options):
        assert began.wait(5), "the pick had not begun before its writer"
        return Answer(question=text, status="answered", knowledge_version=over.version)

    runner.cases = cases
    monkeypatch.setattr(module.linking, "needed", lambda *_: False)
    monkeypatch.setattr(module, "answer", answer)
    scope = DataScope(tables=frozenset({"dw.visits"}))
    runner._answered(reply, scope, None, Stop("p", reply.id, lambda: False), Billed())
    [(terms, read_in, tables)] = seen
    assert {"방문", "재방문"} <= terms
    assert read_in == scope and tables == ["dw.visits"]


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


def test_case_fusion_uses_current_translations_before_ranking():
    from application.search.search_index import SearchHit

    def hit(case, key, score=1.0):
        return SearchHit(key, score, {"kind": EXAMPLE, "item_id": case})

    words = [hit("b", "old"), hit("a", "ko"), hit("b", "b-en")]
    meaning = [hit("a", "en"), hit("b", "b-en"), hit("a", "ja", 0.1)]
    current = {"a": ["ko", "en", "ja"], "b": ["b-en"]}
    assert verified_examples.ranked_cases(words, meaning, current.__getitem__) == [
        ("a", ("ko", "en")),
        ("b", ("b-en",)),
    ]


def test_seven_matching_cases_list_six_and_show_the_first_three():
    made = [
        kept(answered(text=f"고객 '{letter}'의 재방문율", question_id=f"question-{letter}"))
        for letter in "ABCDEFG"
    ]
    cases = store_with(*made)
    index, _ = indexed(cases, *(case.id for case in made), languages=("ko",))
    model = CaseReader()
    shown = shown_for(cases, index, "고객 재방문율", model=model)
    [call] = model.calls
    listed = CaseReader.listed(call)
    assert len(listed) == 6
    assert [case.question for case in shown] == [item["question"] for item in listed[:3]]


def test_picking_uses_one_repository_read_for_all_distinct_hits(monkeypatch):
    cases, index, ids = three_alike()
    reads = []
    get_many = cases.get_many

    def read(project, keys):
        reads.append((project, set(keys)))
        return get_many(project, keys)

    monkeypatch.setattr(cases, "get_many", read)
    monkeypatch.setattr(cases, "get", lambda *_: pytest.fail("duplicate single-case read"))
    assert len(shown_for(cases, index, "고객 재방문율")) == 3
    assert reads == [("p", set(ids.values()))]


def test_a_confirmed_answer_is_compiled_with_what_its_askers_collections_hold():
    """Which documents a collection granted holds is the project's to say, as it is now: not
    told, none of them is read, and what was approved from one is no part of the compile."""
    read: list[bool] = []

    def view(whole: KnowledgeSnapshot, scope: DataScope) -> KnowledgeSnapshot:
        read.append(scope.reads_document("doc-1"))
        return whole

    granted = DataScope(tables=VISITS, documents=frozenset({"collection:manuals"}))
    asked = answered(text=REGULAR_ASKED, within=AnsweredScope.of(granted), documents=[])
    names = relations(snapshot())
    held = {"doc-1": "collection:manuals", "doc-2": "collection:others"}
    assert kept_case(asked, "bob", WHEN, snapshot(), names, view, held).spec is not None
    kept_case(asked, "bob", WHEN, snapshot(), names, view)
    assert read == [True, False]
