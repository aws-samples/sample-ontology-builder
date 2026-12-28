"""What an analysis read of a document's words stands when the document is analysed again from
the same file and columns (application/knowledge/kept_definitions.py): where the new analysis
holds nothing of the word, and where it means the same. A synthetic library's handbook; what the
model reads of each statement is given."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge import kept_definitions
from application.knowledge.document_definitions import (
    CONTEXT,
    PENDING,
    Comparer,
    pending,
    with_calculations,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_models import Candidate
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.analysis.interpret import Filter
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.definition_structure import CodeLabel, DefinedCondition, StructuredDefinition
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    for_questions,
)
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    ValueLabel,
)
from core.query.document_calculation import CHECKS
from core.query.document_held import document_id

NOW = datetime(2026, 12, 26, tzinfo=UTC)
PROJECT, LOANS = "p", "library.loan"
WORDS = {
    "en": ("Overdue loan", "A loan kept more than 21 days", "A loan that lasted beyond 21 days"),
    "ko": ("연체 대출", "21일을 넘긴 대출", "대출 일수가 21일보다 긴 대출"),
    "ja": ("延滞貸出", "21日を超えた貸出", "貸出日数が21日より長い貸出"),
}


def rows(*conditions, table=LOANS, **more) -> StructuredDefinition:
    held = [DefinedCondition(table=table, column=c, op=op, value=v) for c, op, v in conditions]
    return StructuredDefinition(
        mapped=True, table=table, **{"aggregation": "count", "conditions": held, **more}
    )


OVERDUE = rows(("days", ">", "21"))
UNREAD = StructuredDefinition(mapped=False, unmapped=["kept"])


def catalog(**columns) -> KnowledgeSnapshot:
    """`columns`: what is another of a column than here."""
    every = {
        "loan_id": ColumnKnowledge(name="loan_id", type="bigint"),
        "days": ColumnKnowledge(name="days", type="bigint", source_description="days on loan"),
        "state": ColumnKnowledge(name="state", type="varchar", values=["out", "back", "lost"]),
        "branch": ColumnKnowledge(name="branch", type="varchar", values=["north", "south"]),
        "taken_at": ColumnKnowledge(name="taken_at", type="timestamp", values=["2031-05-02 09:10"]),
    }
    loan = TableKnowledge(
        id=LOANS,
        database="library",
        name="loan",
        source_id="s",
        key_columns=["loan_id"],
        columns=[c.model_copy(update=columns.get(n, {})) for n, c in every.items()],
    )
    return KnowledgeSnapshot(
        project_id=PROJECT,
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[loan],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


class Library:
    """The handbook analysed one time after another, each time read as it is told."""

    def __init__(self, snapshot: KnowledgeSnapshot | None = None) -> None:
        artifacts, self.knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
        self.artifacts, self.version = artifacts, 0
        self.publish(snapshot or catalog())
        self.registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
        self.intake = ExpansionIntake(
            self.registry, identifiers=InMemoryIdentifierRepository(), knowledge=self.knowledge
        )

    def publish(self, snapshot: KnowledgeSnapshot) -> None:
        active = self.knowledge.active(PROJECT)
        self.snapshot = snapshot.model_copy(update={"version": active.version + 1 if active else 1})
        publish_version(
            self.artifacts,
            self.knowledge,
            self.snapshot,
            origin="test",
            applied="approved" if active else "automatic",
            replaces=active.version if active else None,
        )

    def analysed(
        self, *said, text=None, anew=True, calculations=None, **document
    ) -> list[DocumentDefinition]:
        """`said`: each statement's word, its words, and the structure they are read as.
        What a question is read with after it. Not `anew`: the same analysis registered again.
        `calculations`: what is read of them with the rules, where those are known already."""
        if anew:
            self.version, self.read_on = self.version + 1, self.snapshot.version
        read = {words: structure for _, words, structure in said}
        page = text if text is not None else "\n".join(w for forms in WORDS.values() for w in forms)
        analysis = DocumentAnalysis(
            project_id=PROJECT,
            document_id="handbook",
            version=self.version,
            created_at=NOW,
            model="synthetic",
            prompt_version="1",
            knowledge_version=self.read_on,
            statements=[
                DocumentStatement(
                    id=f"s{i}",
                    kind="definition",
                    term=term,
                    text=words,
                    evidence=Evidence(segment=0, quote=words, start=0, end=len(words)),
                )
                for i, (term, words, _) in enumerate(said)
            ],
        )
        self.document = of = Document(
            id="handbook",
            project_id=PROJECT,
            name="Handbook.pdf",
            media_type="application/pdf",
            uploaded_by="alice",
            uploaded_at=NOW,
            status="analyzed",
            analysis_version=self.version,
            **{"sha256": "a" * 64, **document},
        )
        comparer = Comparer(
            structure=lambda _snapshot, _tables, _word, words: read.get(words),
            text=lambda n: page if n == 0 else None,
            calculations=calculations,
        )
        self.intake.document(of, analysis, comparer=comparer)
        return self.asked()

    def ruled(self, word: str, *conditions) -> list[DocumentDefinition]:
        """What was read since of a word with the rules of the handbook, onto its definitions: the
        loans of `conditions`, or nothing that could be held."""
        read = self.reads(word, *conditions)
        with_calculations(self.registry.records, self.document, self.snapshot, read)
        return self.asked()

    def read_since(self, read: ReadCalculation) -> list[DocumentDefinition]:
        """`read`, read since of each of its definitions."""
        with_calculations(
            self.registry.records,
            self.document,
            self.snapshot,
            lambda _known, found, _records: [
                d.model_copy(update={"calculation": read}) for d in found
            ],
        )
        return self.asked()

    def reads(self, word: str, *conditions):
        """Who reads a word so, with the rules."""
        each = [{"table": LOANS, "column": c, "op": op, "value": v} for c, op, v in conditions]
        of = {"id": document_id("handbook", word), "term": word, "words": "-", "table": LOANS}
        held = {**of, "kind": "condition", "whole": True, "condition": {"all_of": each}}
        read = ReadCalculation(held=held, checks=CHECKS)
        read = read if each else ReadCalculation(why="readings_apart")
        return lambda _known, found, _records: [
            d.model_copy(update={"calculation": read}) for d in found
        ]

    def asked(self) -> list[DocumentDefinition]:
        return for_questions(self.snapshot, pending(self.registry.records, PROJECT))

    def stored(self) -> list[DocumentDefinition]:
        """What is kept of its definitions, whatever was decided of them."""
        rows, _ = self.registry.records.page(PROJECT, PENDING)
        return [DocumentDefinition.model_validate(r.data["definition"]) for r in rows]

    def decide(self, candidate: str, status: str) -> None:
        row = self.registry.records.get(PROJECT, "CANDIDATE#" + candidate)
        now = Candidate.model_validate(row.data).model_copy(update={"status": status})
        self.registry.records.transact(
            PROJECT, {row.key: row.revision}, {row.key: now.model_dump(mode="json")}
        )


def limits(found: list[DocumentDefinition]) -> list[tuple[str, list[str]]]:
    """Each definition's word with the conditions a question counts it by."""
    return [
        (
            d.word,
            [f"{c['column']} {c['op']} {c['value']}" for c in (d.structure or {})["conditions"]]
            if d.usable and d.structure
            else [],
        )
        for d in found
    ]


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("again", ["unread", "in other words", "not said", "not answered"])
def test_what_was_read_stands_where_the_new_analysis_holds_nothing_of_the_word(lang, again):
    word, words, otherwise = WORDS[lang]
    library = Library()
    [before] = library.analysed((word, words, OVERDUE))
    second = {
        "unread": [(word, words, UNREAD)],
        "in other words": [(word, otherwise, UNREAD)],
        "not said": [],
        "not answered": [(word, words, None)],
    }[again]
    [after] = library.analysed(*second)
    assert limits([after]) == [(word, ["days > 21"])]
    # The document's, as it was, cited in the analysis it is published with now.
    assert (after.candidate_id, after.meaning) == (before.candidate_id, words)
    assert after.citations == ["document:handbook#analysis-2/segment-0"]
    # And once more: what is kept is kept from what it was kept from.
    assert limits(library.analysed()) == [(word, ["days > 21"])]


@pytest.mark.parametrize(
    "changed",
    [
        {"sha256": "b" * 64},
        {"instructions": "Read the loan periods"},
        {"text": "The handbook says nothing of it any more"},
    ],
)
def test_of_another_file_or_another_reading_of_it_nothing_is_kept(changed):
    word, words, _ = WORDS["en"]
    library = Library()
    library.analysed((word, words, OVERDUE))
    assert limits(library.analysed((word, words, UNREAD), **changed)) == [(word, [])]


@pytest.mark.parametrize(
    ("column", "changed", "stands"),
    [
        ("days", {"type": "varchar"}, False),
        ("days", {"source_description": "days until due"}, False),
        ("days", {"description": "How long it was out", "label": "Days"}, True),
        ("branch", {"type": "bigint", "source_description": "its number"}, True),
        ("state", {"values": ["out", "back"]}, False),
        ("state", {"values": ["out", "back", "lost", "sold"]}, True),
    ],
)
def test_it_stands_while_the_columns_it_is_computed_by_are_as_they_were(column, changed, stands):
    word = "Written off"
    words = "A loan lost, or kept more than 21 days"
    library = Library()
    library.analysed((word, words, rows(("days", ">", "21"), ("state", "=", "lost"))), text=words)
    library.publish(catalog(**{column: changed}))
    [after] = library.analysed((word, words, UNREAD), text=words)
    assert bool(after.structure and after.usable) is stands


BY_THE_CLOCK = {
    "en": ("Night loan", "A loan taken from 22 to 6"),
    "ko": ("밤에 나간 대출", "22시부터 6시까지 나간 대출"),
    "ja": ("夜間貸出", "22時から6時までに貸し出したもの"),
}


@pytest.mark.parametrize("lang", BY_THE_CLOCK)
@pytest.mark.parametrize(
    ("changed", "stands"),
    [
        ({}, True),
        ({"description": "When it was taken", "label": "Taken"}, True),
        # Which moments there are is nothing its hours are read by.
        ({"values": []}, True),
        ({"type": "varchar"}, False),
        ({"source_description": "When it was last asked for"}, False),
        (None, False),
    ],
)
def test_what_is_told_by_a_part_of_a_date_stands_while_the_date_is_as_it_was(lang, changed, stands):
    word, words = BY_THE_CLOCK[lang]
    library = Library()
    library.analysed((word, words, UNREAD), text=words)
    [before] = library.ruled(word, ("taken_at.hour_of_day", ">=", "22"))
    assert before.calculation.held and [*before.read_from.columns] == [f"{LOANS}.taken_at"]
    if changed is None:
        [loan] = catalog().tables
        rest = [c for c in loan.columns if c.name != "taken_at"]
        without = loan.model_copy(update={"columns": rest})
        library.publish(catalog().model_copy(update={"tables": [without]}))
    else:
        library.publish(catalog(taken_at=changed))
    [after] = library.analysed((word, words, UNREAD), text=words)
    assert bool(after.calculation and after.calculation.held) is stands


def test_a_day_read_of_a_time_is_none_of_the_values_the_time_is_listed_with():
    """Which days there are is another list with each day's rows."""
    word, words = "Loan of that day", "A loan taken on 2 May 2031"
    library = Library(catalog(taken_at={"values": ["2031-05-02"]}))
    library.analysed((word, words, UNREAD), text=words)
    library.ruled(word, ("taken_at.date", "=", "2031-05-02"))
    library.publish(catalog(taken_at={"values": ["2031-06-30"]}))
    [after] = library.analysed((word, words, UNREAD), text=words)
    assert after.calculation and after.calculation.held


def test_a_column_gone_takes_what_was_read_by_it():
    word, words, _ = WORDS["en"]
    library = Library()
    library.analysed((word, words, OVERDUE))
    [loan] = catalog().tables
    without = loan.model_copy(update={"columns": [c for c in loan.columns if c.name != "days"]})
    library.publish(catalog().model_copy(update={"tables": [without]}))
    assert limits(library.analysed((word, words, UNREAD))) == [(word, [])]


@pytest.mark.parametrize("lang", WORDS)
def test_read_the_same_in_another_way_the_word_keeps_its_candidate(lang):
    word, words, otherwise = WORDS[lang]
    library = Library()
    [before] = library.analysed((word, words, OVERDUE))
    distinct = rows(("days", ">", "21.0"), aggregation="count_distinct", column="loan_id")
    [after] = library.analysed((word, otherwise, distinct))
    assert (after.candidate_id, after.meaning) == (before.candidate_id, words)


def test_what_was_read_with_more_beside_it_is_read():
    library = Library()
    says = "What state the loan is in: out, back or lost"
    column = StructuredDefinition(mapped=True, table=LOANS, column="state")
    codes = [CodeLabel(table=LOANS, column="state", value=v, label=v) for v in ("out", "back")]
    library.analysed(("Loan state", says, column), text=says)
    [after] = library.analysed(
        ("Loan state", says + ".", column.model_copy(update={"code_labels": codes})), text=says
    )
    assert after.meaning == says + "."
    # And read with less, the one that says more stands.
    [again] = library.analysed(("Loan state", says, column), text=says + ".")
    assert again.meaning == says + "."


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("said_as", ["before", "otherwise"])
def test_read_as_another_thing_it_stands_with_what_the_other_says(lang, said_as):
    """In the same sentence as before, or in another that says it."""
    word, words, otherwise = WORDS[lang]
    again, longer = words if said_as == "before" else otherwise, rows(("days", ">", "28"))
    library = Library()
    [before] = library.analysed((word, words, OVERDUE))
    [after] = library.analysed((word, again, longer))
    assert limits([after]) == [(word, ["days > 21"])]
    assert (after.candidate_id, after.meaning) == (before.candidate_id, words)
    [anew] = after.read_anew
    assert (anew["meaning"], anew["structure"]["conditions"][0]["value"]) == (again, "28")
    assert anew["citations"] == ["document:handbook#analysis-2/segment-0"]
    # Read to nothing, it is still to be chosen; read as it was the first time, it is not.
    [after] = library.analysed((word, words, UNREAD))
    assert (limits([after]), after.read_anew) == ([(word, ["days > 21"])], [anew])
    [after] = library.analysed((word, words, OVERDUE))
    assert (limits([after]), after.read_anew) == ([(word, ["days > 21"])], [])
    # Decided against, what the next analysis reads of it in other words is read.
    library.decide(before.candidate_id, "rejected")
    [after] = library.analysed((word, otherwise, longer))
    assert limits([after]) == [(word, ["days > 28"])] and not after.read_anew


@pytest.mark.parametrize("lang", WORDS)
def test_a_sentence_read_as_before_is_no_news_while_its_rules_are_still_to_be_read(lang):
    """Which rules bear on a word is read after its sentence, and its calculation of both: until
    then the new analysis has read what the old one had first, and there is nothing to choose."""
    word, words, otherwise = WORDS[lang]
    library = Library()
    [before] = library.analysed((word, words, OVERDUE))
    [before] = library.ruled(word, ("days", ">", "21"), ("state", "!=", "lost"))
    assert before.structure is None and before.calculation.held
    for again in (words, otherwise):
        [after] = library.analysed((word, again, OVERDUE))
        assert (after.candidate_id, after.meaning) == (before.candidate_id, words)
        assert after.calculation == before.calculation and not after.read_anew
    # Read as another thing, it is kept beside it; and so is what the sentence says alone, once
    # that is all that is read of it with the rules.
    [after] = library.analysed((word, otherwise, rows(("days", ">", "28"))))
    assert after.calculation == before.calculation
    assert [anew["structure"]["conditions"][0]["value"] for anew in after.read_anew] == ["28"]
    alone = library.reads(word, ("days", ">", "21"))
    [after] = library.analysed((word, otherwise, OVERDUE), calculations=alone)
    assert after.calculation == before.calculation
    [anew] = after.read_anew
    assert [c["value"] for c in anew["calculation"]["held"]["condition"]["all_of"]] == ["21"]
    # Where nothing could be held with the rules there is nothing to keep: the new analysis is
    # read by itself, its rules to be read with it as the first one's were.
    [after] = library.ruled(word)
    assert (after.structure, after.usable, after.read_as_words) == (None, False, True)
    [after] = library.analysed((word, otherwise, OVERDUE))
    assert (after.meaning, limits([after])) == (otherwise, [(word, ["days > 21"])])


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("read_with", ["these checks", "others", "before that was kept"])
def test_what_other_checks_held_a_calculation_by_is_not_kept(monkeypatch, lang, read_with):
    """2026-12-27: a check was made stricter for a figure it had let through, and the document
    analysed again found nothing of the word: what the check had let through was kept."""
    word, words, _ = WORDS[lang]
    library = Library()
    library.analysed((word, words, OVERDUE))
    [before] = library.ruled(word, ("days", ">", "21"), ("state", "!=", "lost"))
    assert before.calculation.held
    if read_with == "others":
        monkeypatch.setattr(kept_definitions, "CHECKS", CHECKS + 1)
    if read_with == "before that was kept":
        [stored] = library.stored()
        library.read_since(stored.calculation.model_copy(update={"checks": None}))
    after = library.analysed((word, words, UNREAD))
    held = [bool(d.calculation and d.calculation.held) for d in after]
    assert held == [read_with == "these checks"]


@pytest.mark.parametrize("lang", WORDS)
def test_one_whose_reading_beside_it_was_not_held_is_kept_by_its_sentence(lang):
    """No rule bears on it: its sentence is all of it, and what checks held it is no question."""
    word, words, _ = WORDS[lang]
    library = Library()
    library.analysed((word, words, OVERDUE))
    [before] = library.read_since(ReadCalculation(why="readings_apart", unruled=True))
    [after] = library.analysed((word, words, UNREAD))
    assert limits([before]) == limits([after]) == [(word, ["days > 21"])]
    assert after.candidate_id == before.candidate_id
    # Where one does, nothing says that its sentence is all of it.
    library.read_since(ReadCalculation(why="readings_apart"))
    [after] = library.analysed((word, words, UNREAD))
    assert limits([after]) == [(word, [])]


def test_one_a_person_adopted_stands_as_it_was_read():
    word, words, _ = WORDS["en"]
    library = Library()
    [before] = library.analysed((word, words, OVERDUE))
    library.decide(before.candidate_id, "adopted")
    library.analysed((word, words, UNREAD))
    assert limits(library.stored()) == [(word, ["days > 21"])]


def test_a_word_said_twice_stands_as_both_say_it_or_not_at_all():
    word, words, _ = WORDS["en"]
    code = CodeLabel(table=LOANS, column="state", value="out", label="still out")
    second = "An overdue loan is one still out"
    told = [
        (word, words, OVERDUE),
        (word, second, StructuredDefinition(mapped=True, code_labels=[code])),
    ]
    library = Library()
    page = f"{words}\n{second}"
    assert len(library.analysed(*told, text=page)) == 2
    assert len(library.analysed(text=page)) == 2
    assert library.analysed(text=words) == []


def test_what_was_read_by_no_column_is_not_kept_nor_what_was_read_from_nothing_known():
    word, words, _ = WORDS["en"]
    library = Library()
    assert limits(library.analysed((word, words, UNREAD))) == [(word, [])]
    assert library.analysed() == []
    # A document of no known file: whether it says what it said cannot be told.
    library.analysed((word, words, OVERDUE), sha256="")
    assert library.analysed(sha256="") == []


def test_one_registered_before_its_basis_was_kept_is_read_as_if_never_read():
    word, words, _ = WORDS["en"]
    library = Library()
    library.analysed((word, words, OVERDUE))
    [row], _ = library.registry.records.page(PROJECT, PENDING)
    without = {k: v for k, v in row.data["definition"].items() if k != "read_from"}
    library.registry.records.transact(
        PROJECT, {row.key: row.revision}, {row.key: {**row.data, "definition": without}}
    )
    assert limits(library.analysed((word, words, UNREAD))) == [(word, [])]


def test_an_analysis_registered_again_observes_what_it_did():
    """What it was read from, and what a later one says, are no part of what the document says:
    the same observation of the same run."""
    word, words, _ = WORDS["en"]
    library = Library()
    library.analysed((word, words, OVERDUE))
    library.publish(catalog(days={"source_description": "days kept"}))
    [after] = library.analysed((word, words, OVERDUE), anew=False)
    assert limits([after]) == [(word, ["days > 21"])]
    library.analysed((word, words, OVERDUE))
    [after] = library.analysed((word, words, rows(("days", ">", "28"))), anew=False)
    assert limits([after]) == [(word, ["days > 21"])] and after.read_anew


def test_the_checks_of_now_read_what_was_read_before():
    """Read whole before a check was made, and not by it: "over 21 is long" as a condition on the
    rows whose days it is of."""
    words = "The days a loan is kept, over 21 being long"
    size = rows(("days", ">", "21"), aggregation=None, column="days")
    library = Library()
    library.analysed(("Loan days", words, size), text=words)
    [after] = library.analysed(("Loan days", words, UNREAD), text=words)
    assert not after.usable


def test_one_a_person_decided_against_is_not_brought_back():
    word, words, otherwise = WORDS["en"]
    library = Library()
    [before] = library.analysed((word, words, OVERDUE))
    library.decide(before.candidate_id, "rejected")
    assert limits(library.analysed((word, otherwise, UNREAD))) == [(word, [])]


@pytest.mark.parametrize(
    ("words", "labelled", "stands"),
    [
        ("A loan that is not running any more", None, False),
        ("A loan that is back", None, True),
        ("A loan brought home", ValueLabel(meaning="brought home"), True),
    ],
)
def test_a_value_its_words_do_not_say_is_no_answer_to_what_is_asked(words, labelled, stands):
    """Which states are "not running" the document does not say: read once for one of them, it
    was a guess, and the new analysis's question stands."""
    labels = {"value_labels": {"back": labelled}} if labelled else {}
    library = Library(catalog(state=labels))
    ended = rows(("state", "=", "back"))
    library.analysed(("Ended loan", words, ended), text=words)
    [after] = library.analysed(("Ended loan", words, UNREAD), text=words)
    assert bool(after.usable and after.structure) is stands


def test_a_sentence_read_under_another_word_is_not_kept_under_the_first():
    word, words, _ = WORDS["en"]
    library = Library()
    library.analysed((word, words, OVERDUE))
    after = library.analysed(("Loan kept too long", words, OVERDUE))
    assert limits(after) == [("Loan kept too long", ["days > 21"])]
    # Read there to nothing, both are: the one as it was, the other as it says.
    library = Library()
    library.analysed((word, words, OVERDUE))
    after = library.analysed(("Loan kept too long", words, UNREAD))
    assert limits(after) == [("Loan kept too long", []), (word, ["days > 21"])]


def test_it_is_compared_with_the_metrics_of_now():
    """A metric of the word made since it was read: the two are a person's to choose of, as
    they are of a definition read now."""
    word, words, _ = WORDS["en"]
    library = Library()
    library.analysed((word, words, OVERDUE))
    late = MetricKnowledge(
        id="library.loan.overdue_loans",
        name="overdue_loan",
        label=word,
        table=LOANS,
        aggregation="count",
        target_column=None,
        filters=[Filter(column="days", op=">", value="30")],
        time_column=None,
    )
    library.publish(catalog().model_copy(update={"metrics": [late]}))
    for _ in range(2):  # and it is kept from its card, as from its words
        [after] = library.analysed((word, words, None))
        assert (after.metrics, limits([after])) == ([late.id], [(word, ["days > 21"])])
        assert library.registry.records.page(PROJECT, CONTEXT)[0]
