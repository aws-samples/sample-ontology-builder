"""A question that asked back which relationship is meant is answered, once its person picks one,
by the spec that asked, with what the documents say of its tables as when it was written: its writer
wrote nothing of rows recorded twice, since code counts them once, and no one did (2026-12-28).
Made-up parcels, one of them recorded twice, from a depot to another."""

import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, join, on_duck, snapshot, table
from test_rows_alike import Asks
from test_whole_list import Model, said

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    KnowledgeAdded,
    Question,
    TermAnswer,
)
from application.questions.question_terms import _read_with
from application.questions.scoped_sql import Billed
from core.documents.evidence import GivenRule
from core.knowledge.model import DefinitionStructure, KnowledgeSnapshot, TermKnowledge
from core.knowledge.rows_alike import read_alike
from core.query.answer import Answer, answer
from core.query.document_repeats import Repeats
from core.query.engines import ReplayEngine
from core.query.firewall import EVERYTHING, DataScope
from core.query.held import HeldDefinition, held_id
from core.query.repeated_rows import Upheld
from core.query.rules_unheld import RULE_UNHELD
from core.query.spec import (
    Clarification,
    ConditionTree,
    Dimension,
    Measure,
    OneRow,
    QuerySpec,
)

PARCELS, DEPOTS = "x.parcels", "x.depots"
KNOWN = snapshot(
    [
        table(
            PARCELS,
            [
                column("parcel_id", "bigint", "identifier"),
                column("slip_no", "string", "identifier", label="Slip number"),
                column("sent_from", "string", "identifier", label="Sent from"),
                column("sent_to", "string", "identifier", label="Sent to"),
                column("kilos", "bigint", "measure", label="Weight"),
            ],
            label="Parcels",
            key_columns=["parcel_id"],
            key_verified=True,
        ),
        table(
            DEPOTS,
            [
                column("depot_id", "string", "identifier"),
                column("town", "string", "attribute", label="Town"),
            ],
            role="dimension",
            label="Depots",
            key_columns=["depot_id"],
            key_verified=True,
        ),
    ],
    [
        join(PARCELS, DEPOTS, (name, "depot_id")).model_copy(update={"id": name, "coverage": 0.99})
        for name in ("sent_from", "sent_to")
    ],
)
# Slip a was recorded twice, alike in all it says. In APART so were c and d, and its two records
# differ in the weight.
ALIKE = {
    PARCELS: [(1, "a", "n", "s", 5), (2, "a", "n", "s", 5), (3, "b", "s", "n", 7)],
    DEPOTS: [("n", "Norton"), ("s", "Sutton"), ("w", "Weston")],
}
APART = ALIKE | {
    PARCELS: [
        *[(1, "a", "n", "s", 5), (2, "a", "n", "s", 6), (3, "b", "s", "n", 7)],
        *[(i, "cd"[i // 6], "s", "n", i // 6 + 1) for i in range(4, 8)],
    ]
}
ASKED = {
    "en": "How many parcels by town?",
    "ko": "도시별 소포는 몇 개야?",
    "ja": "町ごとの荷物はいくつですか。",
}
LANGUAGES = pytest.mark.parametrize("language", list(ASKED))
COUNT = Measure(table=PARCELS, aggregation="count", label="parcels")
KILOS = Measure(table=PARCELS, aggregation="sum", column="kilos", label="kilos")
HEAVY = {"en": "six kilos or more", "ko": "6킬로 이상", "ja": "6キロ以上"}
SAYS = "Two records of one slip number are one parcel."
LISTED = "A table by town shows each of them; one with no parcel is left empty."


def told_of(rows: dict[str, list[tuple]], listed: str = "") -> list[GivenRule]:
    data = read_alike(KNOWN, PARCELS, ["slip_no"], Asks(rows, KNOWN), 10**6)
    row = OneRow(table=PARCELS, each=["slip_no"])
    repeats = Repeats(data=data, row=row, statements=["s1"], quote=SAYS)
    rule = GivenRule({"document": "desk.md", "kind": "rule", "says": SAYS})
    rule.repeats = [Upheld(document_id="desk", document="desk.md", repeats=repeats)]
    if not listed:
        return [rule]
    every = GivenRule({"document": "desk.md", "kind": "rule", "says": listed})
    every.groups = True
    return [rule, every]


def taught(words: str, least: int, source: str = "conversation:c", **more: Any) -> TermKnowledge:
    """A parcel that is "heavy", as `words` have it: of `least` kilos or more."""
    of_it = {"table": PARCELS, "column": "kilos", "op": ">=", "value": str(least)}
    said = {"term": "heavy", "words": words, "whole": True, "kind": "condition"}
    said |= {"table": PARCELS, "condition": of_it, "id": held_id(source, "heavy")}
    held = HeldDefinition.model_validate(said | more)
    return TermKnowledge(
        term="heavy",
        meaning=words,
        source=source,
        added_by="member",
        added_at=datetime.now(UTC),
        held=held.model_dump(mode="json"),
    )


def counts_on(rule: GivenRule) -> dict[str, Any]:
    """What a document's definition that `rule` is counted by says of itself."""
    return {"id": "doc:aaaaaaaa", "leans_on": [one.id for one in rule.repeats]}


def knowing(*terms: TermKnowledge) -> KnowledgeSnapshot:
    return KNOWN.model_copy(update={"terms": [*terms]})


def concept(word: str, *uses: str) -> TermKnowledge:
    """A word a person defined for the project as a concept: parcels of nine kilos or more."""
    nine = {"table": PARCELS, "column": "kilos", "op": ">=", "value": "9"}
    of_it = DefinitionStructure(table=PARCELS, conditions=[nine], uses=[*uses])
    said = "nine kilos or more"
    update = {"term": word, "meaning": said, "source": "person", "structure": of_it, "held": None}
    return taught(said, 9).model_copy(update=update)


def heavy(term: TermKnowledge) -> Measure:
    assert term.held is not None
    return COUNT.model_copy(update={"filters": [ConditionTree(definition=term.held["id"])]})


class Run:
    """The question, asked back which relationship is meant, and its person's pick of one."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        spec: QuerySpec,
        language: str = "en",
        known: KnowledgeSnapshot = KNOWN,
    ):
        self.patch, self.known = monkeypatch, known
        self.asked: list[tuple[list[str], list[str]]] = []
        self.turns: list[Question] = []
        self.replaced: dict[str, Any] = {}
        first = answer(
            ASKED[language],
            known,
            client=None,
            model_id="m",
            engine=ReplayEngine(spec),
            run_sql=lambda *_: pytest.fail("no query before one is picked"),
            today=date(2031, 7, 1),
            check=False,
        )
        assert first.status == "needs_clarification" and first.clarification is not None
        now = datetime.now(UTC)
        base = {"project_id": "p", "conversation_id": "c", "question": ASKED[language]}
        base |= {"asked_by": "member", "response_language": language}
        self.before = Question(id="first", asked_at=now, status="clarified", answer=first, **base)
        ways = [o.join_path.via for o in first.clarification.options if o.join_path is not None]
        picked = TermAnswer(question_id="first", option=ways.index(["sent_from"]))
        later = now + timedelta(seconds=1)
        self.now = Question(
            id="reply", asked_at=later, status="running", term_answer=picked, **base
        )

    def told_first(self, term: TermKnowledge) -> None:
        """What `term` is was asked back before the relationship was, and answered in words: the
        spec that asked for the relationship was written with it, the knowledge holds none."""
        asking = Clarification(kind="term", term=term.term, question="What is it?", options=[])
        shown = {"question": self.now.question, "message": "?", "knowledge_version": 1}
        first = Answer(status="needs_clarification", clarification=asking, **shown)
        at = self.before.asked_at - timedelta(seconds=1)
        self.turns = [
            self.before.model_copy(update={"id": "zero", "asked_at": at, "answer": first})
        ]
        told = TermAnswer(question_id="zero", text=term.meaning)
        read = {"term_answer": told, "applied_answer": KnowledgeAdded.of(term)}
        self.before = self.before.model_copy(update=read)
        self.known = KNOWN

    def __call__(
        self,
        rows: dict[str, list[tuple]] = ALIKE,
        *,
        listed: str = "",
        scope: DataScope = EVERYTHING,
        client: Any = None,
        **settings: Any,
    ) -> Any:
        """The answer. `settings`: the runner's own."""
        store = InMemoryQuestionRepository()
        within = AnsweredScope.of(scope)
        for asked in (*self.turns, self.before, self.now):
            store.put(asked.model_copy(update={"answered_within": within}))

        def rules(_project: str, view: Any, tables: list[str], asked: Any) -> list[GivenRule]:
            self.asked.append((tables, [*asked]))
            return told_of(rows, listed)

        runner = QuestionRunner(
            store,
            InMemoryKnowledgeRepository(),
            InMemoryArtifactStore(),
            InMemorySourceRepository(),
            "unused",
            model_client=lambda: client,
            query_factory=lambda *_: None,
            **{"review": False, "select_always": True, "graph_rules": rules} | settings,
        )
        replaced = {
            "snapshot": lambda *_: self.known,
            "relations": lambda *_: lambda name: name,
            "_kept_newest": lambda *_: {},
            "_measure_on_demand": lambda *_: None,
            "sql_runner": lambda *_: on_duck(KNOWN, rows),
            "later": lambda *_a, **_k: [],
        } | self.replaced
        for name, way in replaced.items():
            self.patch.setattr(runner, name, way)
        stop = Stop("p", self.now.id, lambda: False)
        return runner._answered(self.now, scope, None, stop, Billed())["answer"]


def late(*_: Any) -> None:
    raise TimeoutError


def spec(*measures: Measure) -> QuerySpec:
    town = Dimension(table=DEPOTS, column="town", label="town")
    return QuerySpec(answerable=True, measures=[*measures], dimensions=[town])


def codes(found: Any) -> list[str]:
    return [n.code for n in found.notes]


@LANGUAGES
def test_a_parcel_recorded_twice_is_counted_once_after_a_relationship_is_picked(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    run = Run(monkeypatch, spec(COUNT), language)
    found = run()
    assert (found.status, found.engine) == ("answered", "queryspec")
    assert sorted(found.rows) == [["Norton", "1"], ["Sutton", "1"]]
    assert "document.rows_once" in codes(found) and "join.selected" in codes(found)
    # They are read for the tables of its spec, the one it counts first, and what it asks.
    [(tables, asked)] = run.asked
    assert tables == [PARCELS, DEPOTS] and asked[0] == ASKED[language]


def test_a_follow_up_s_rules_are_of_what_the_answer_before_it_was_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = Run(monkeypatch, spec(COUNT))
    at = run.before.asked_at - timedelta(minutes=1)
    shown = {"question": "How many heavy parcels?", "knowledge_version": 1, "sql": "SELECT 1"}
    said = Answer(status="answered", engine="queryspec", spec=spec(COUNT), rows=[["1"]], **shown)
    update = {"id": "asked", "asked_at": at, "status": "answered", "answer": said}
    run.turns = [run.before.model_copy(update=update | {"question": shown["question"]})]
    assert run().status == "answered"
    assert [asked for _, asked in run.asked] == [[ASKED["en"], shown["question"]]]


def test_a_person_kept_to_part_of_the_data_is_told_of_no_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = Run(monkeypatch, spec(COUNT))
    found = run(scope=DataScope(tables=frozenset({PARCELS, DEPOTS})))
    assert sorted(found.rows) == [["Norton", "2"], ["Sutton", "1"]]
    assert run.asked == [] and "document.rows_once" not in codes(found)


@LANGUAGES
def test_a_rule_the_spec_cannot_hold_is_what_it_is_refused_in(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    """The two records of slip a weigh 5 and 6: nothing says which is the parcel's."""
    found = Run(monkeypatch, spec(KILOS), language)(APART)
    assert (found.status, found.rows, found.sql) == ("not_answerable", [], "")
    assert SAYS in found.message and RULE_UNHELD in [f.code for f in found.fallthrough]


def test_a_definition_that_counts_on_the_rule_is_computed_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the rule it would be another number, and the spec that computes by it stops."""
    [rule] = told_of(ALIKE)
    term = taught("five kilos or more", 5, "document:desk", **counts_on(rule))
    found = Run(monkeypatch, spec(heavy(term)), known=knowing(term))()
    assert (found.status, found.engine) == ("answered", "queryspec")
    assert sorted(found.rows) == [["Norton", "1"], ["Sutton", "1"]]


@LANGUAGES
def test_every_registered_one_is_listed_as_where_a_model_wrote_the_spec(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    """Whether a document has such a table list each of them is asked of a table that has
    figures: the question back came before it had any."""
    model = Model(spec(COUNT), listing=said(nothing="zero"))
    found = Run(monkeypatch, spec(COUNT), language)(listed=LISTED, client=model)
    assert sorted(found.rows) == [["Norton", "1"], ["Sutton", "1"], ["Weston", "0"]]
    assert {"document.whole_list", "document.rows_once", "join.selected"} <= {*codes(found)}
    assert len(model.read) == 1 and not model.wrote


@LANGUAGES
def test_a_word_told_before_the_relationship_is_of_what_is_asked(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    term = taught(HEAVY[language], 6)
    run = Run(monkeypatch, spec(heavy(term)), language, knowing(term))
    run.told_first(term)
    model = Model(spec(COUNT))
    found = run(client=model, review=True)
    assert sorted(found.rows) == [["Norton", "0"], ["Sutton", "1"]]
    # What the documents say of it is looked for, and the review reads the answer by it.
    assert [asked for _, asked in run.asked] == [[ASKED[language], HEAVY[language]]]
    [reviewed] = model.reviewed
    assert [(t["term"], t["meaning"]) for t in reviewed["told"]] == [("heavy", HEAVY[language])]


def test_a_word_of_the_question_it_is_a_part_of_is_kept_beside_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What was told of the question it is a part of is of it too (_inherited_terms)."""
    term = taught(HEAVY["en"], 6)
    light = term.model_copy(update={"term": "light", "meaning": "under two kilos", "held": None})
    run = Run(monkeypatch, spec(heavy(term)), known=knowing(term))
    run.told_first(term)
    run.replaced["_inherited_terms"] = lambda _question, known, _turns: (known, [light])
    model = Model(spec(COUNT))
    assert run(client=model, review=True).status == "answered"
    [reviewed] = model.reviewed
    assert {t["term"] for t in reviewed["told"]} == {"heavy", "light"}


def test_a_concept_others_are_made_of_stays_as_the_project_defines_it() -> None:
    light = taught("under two kilos", 2).model_copy(update={"term": "light", "held": None})
    project = knowing(concept("heavy"), concept("bulky", "heavy"))
    known, read = _read_with(project, [taught(HEAVY["en"], 6), light])
    assert [t.term for t in read] == ["light"]
    assert known.terms == [*project.terms, light]


def test_a_definition_whose_rule_is_not_read_now_is_not_computed_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [rule] = told_of(ALIKE)
    term = taught("five kilos or more", 5, "document:desk", **counts_on(rule))
    found = Run(monkeypatch, spec(heavy(term)), known=knowing(term))(graph_rules=late)
    assert (found.status, found.rows) == ("not_answerable", []) and "heavy" in found.message


def test_a_project_whose_writer_is_given_no_rule_is_resumed_without_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = Run(monkeypatch, spec(COUNT))
    assert sorted(run(select_always=False).rows) == [["Norton", "2"], ["Sutton", "1"]]
    assert run.asked == []
