"""A document's definition of a word the project's data defines otherwise.

A document's analysis states what its words mean (DocumentStatement of kind definition or
metric: "active vendor: a vendor with an approved purchase order in the last 90 days").
Each is matched to the metrics its word names (named: the word as the knowledge's
concepts name it, with a plural or a count's ending), and compared with each by
structure (definition_structure.py): equivalent (nothing to decide), different (a
confirmed conflict: a card, and a question saying the word over that metric is asked
which definition it means, query/definition_choice.py), or pending (it does not map onto
the catalog whole: said beside an answer, never asked).
"""

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, Field, PrivateAttr, field_validator

from core.documents.model import ExampleApart
from core.knowledge.model import (
    KnowledgeSnapshot,
    MetricKnowledge,
    SameRows,
    TableKnowledge,
    TermKnowledge,
    TextForm,
    ValueLabel,
)
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm, label_language
from core.knowledge.wording import as_read
from core.knowledge.written_formula import numbers_of, read_formula

# The endings a word may have beyond a name and still name its figure: a plural, or a
# count's or a total's ending (compacted).
_ENDINGS = frozenset(
    {"s", "es", "수", "건", "건수", "개수", "합계", "총계", "총합", "count", "total"}
)


def stem(written: str) -> str:
    """A word (canonical) without the count's ending it ends with ("품질이슈건" ->
    "품질이슈"), as a question says the thing counted; itself without one."""
    for ending in sorted(_ENDINGS, key=len, reverse=True):
        if written.endswith(ending) and len(written) - len(ending) >= 2:
            return written[: -len(ending)]
    return written


LackKind = Literal[
    "no_column", "no_numbers_given", "which_rows", "which_join", "operation", "other"
]


class CalculationLack(BaseModel):
    """One thing a definition's calculation needs that its words, or the data, leave open:
    for the definition's owner to say, never filled in by a reading."""

    name: str = Field(description="what is not settled, in the document's words")
    why: LackKind = Field(
        description="no_column: no column holds it. no_numbers_given: values the words give no "
        "number. which_rows: which of several rows is read. which_join: which of several "
        "relations. operation: an operation these fields do not write. other"
    )
    asks: str = Field(default="", description="the question its owner would have to answer")
    ways: list[list[str]] = Field(
        default=[],
        exclude_if=lambda v: not v,
        description="of which_join: each relation the question is between, two at least, by the "
        "ids of its joins in order, from the table whose rows are read to the other. None where "
        "one of them is no relation of the catalog",
    )

    @field_validator("ways", mode="before")
    @classmethod
    def _as_ways(cls, wrote: Any) -> Any:
        """Written in another form they say nothing of the relations, and the question stands:
        no fault of what else was read."""
        whole = isinstance(wrote, list) and all(
            isinstance(way, list) and all(isinstance(i, str) for i in way) for way in wrote
        )
        return wrote if whole else []


class SettledRelation(BaseModel):
    """A question of which relation is meant that leaves nothing to choose: each relation it is
    between takes every row to one row, so whichever is meant computes the same
    (core.query.asked_relations). Kept with what was read, for whoever reviews it, and because
    that stands no longer than this does: on knowledge that says it of them no more, the
    question is open again."""

    name: str
    asks: str = ""
    # Each relation by the ids of its joins, the one the calculation is read by first.
    ways: list[list[str]]
    # What was read of them for this question, where the knowledge did not say it already, and
    # the analysis whose knowledge they were read beside: a later one reads them again.
    fact: SameRows | None = Field(default=None, exclude_if=lambda v: v is None)
    analysis: str = Field(default="", exclude_if=lambda v: not v)


class PairWords(BaseModel):
    """The document explicitly counts a subject once within each group."""

    model_config = {"extra": "forbid"}
    table: str = Field(description="link table id, whose rows can repeat the same subject")
    subject_reference: str = Field(description="foreign key to the subject on the link table")
    group_key: str = Field(description="group identifier on that same link table")
    quote: str = Field(
        min_length=1, max_length=300, description="verbatim evidence of both keys and deduplication"
    )


class PairBinding(BaseModel):
    words: PairWords
    relation: str
    subject_key: str
    basis: str


# Among the words a calculation was written with (ReadCalculation.written_with), that it stands on
# another document (stands_on), which is told beside it by a release that knows how. One that does
# not leaves that out where it writes the definition again, and keeps this. No definition is of a
# word written so.
OF_ANOTHER = "document:"


class RuleLeft(BaseModel):
    """A rule that a calculation was read with, told in its document's words: one that is left to
    what is asked ("those still open on the day asked of"), or one that is part of what its word
    counts (ReadCalculation.not_in_it, in_it)."""

    says: str
    # The other documents that say it, where the definition's own does not: who may not read them
    # is given what is computed without it.
    of: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # It says which day puts a row in a period, and the number is the same by it until one is
    # asked of: who is given the documents' rules of their tables has it there.
    of_day: bool = Field(default=False, exclude_if=lambda v: not v)


class CalculatedFrom(BaseModel):
    """What a calculation was read from, each piece by its digest: whether it would be read from
    anything else now (application/documents/calculation_readings)."""

    # The checks, the model and what it is told to do and by what form.
    by: str
    # Its own words, those of the definitions beside them, and what they stand under.
    words: str
    # What the catalog says, the documents' own words among it: not of the columns it does not
    # read, where they do not say its word either.
    catalog: str
    # The rules it was given.
    rules: list[str]


class Wrote(NamedTuple):
    """A record that a reading of a definition wrote, None where it wrote none, and all it had been
    asked of the records before (document_calculation.Fault.asks)."""

    record: dict[str, Any] | None
    asked: frozenset[str] = frozenset()


class ReadCalculation(BaseModel):
    """How a document's words compute a definition, read onto the catalog once and held to
    those words by code (core.query.document_calculation): what a question saying its word
    refers to by id instead of writing it out. The document's, not approved, as the
    definition itself is; no part of what was observed of it. Read and not held, it says
    why: the definition stays its words, and its owner is told what they leave open."""

    pair: PairBinding | None = Field(default=None, exclude_if=lambda v: v is None)
    # The structure (core.query.held.HeldDefinition, as stored): bound again on the
    # knowledge a question reads before it is given to one. None: not held (`why`).
    held: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Why it is not held: `open` where the words or the data leave something open (`lacks`),
    # else what of the reading did not hold to the words, with what was said of it.
    why: str = Field(default="", exclude_if=lambda v: not v)
    detail: list[str] = Field(default=[], exclude_if=lambda v: not v)
    lacks: list[CalculationLack] = Field(default=[], exclude_if=lambda v: not v)
    # The clauses of the words that state a number the calculation does not use, as written
    # (how a result is read, an example): said beside it, never dropped in silence.
    left_out: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What it took from the data itself, where the document's words alone do not say it: each
    # column found by what its source says of it, with those words, each code read as the short
    # form of a word of the document's, and each number added up over its days as the catalog says
    # of its column. For whoever reviews it, never part of the number.
    grounds: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # The numbers its words write in letters, each by those letters ("twelve": 12), as two
    # readings took them.
    in_letters: dict[str, float] = Field(default={}, exclude_if=lambda v: not v)
    # The questions of which relation is meant that it was read with and that the data left
    # nothing of: it stands while they do.
    settled: list[SettledRelation] = Field(default=[], exclude_if=lambda v: not v)
    # The other definitions its words name, each by what it said when this was read: one
    # that says something else now makes this one not read. Of a word its document says in
    # several statements, by the calculation's own id, what they said together.
    written_with: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    # The analysis of each other document whose rules it was read with: one analysed again
    # makes this one not read.
    rules_of: dict[str, int] = Field(default={}, exclude_if=lambda v: not v)
    # The file of each of those, by its hash: analysed again, it rules what it did.
    rules_in: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    # The other documents something of it is taken from: a rule it carries out, what a code it
    # reads is, or a word it is made of, said by none of its own. None: read before that was
    # kept, and it may be any of `rules_of`.
    taken_from: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Those of them that give it no more than what a word it is made of means: whether that is
    # said still, and to whom, the definitions a question is given tell (written_with).
    words_from: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # The digest of all the words it was read from, its own and those given beside them: read
    # again from the same, another figure is another reading of them, no news.
    given: str = Field(default="", exclude_if=lambda v: not v)
    # The same by piece, and what it was read by: read from just that it is not read again.
    # Additive: absent, read before that was kept.
    made_from: CalculatedFrom | None = Field(default=None, exclude_if=lambda v: v is None)
    # What a later reading of the same words computes, where that is another thing: neither is
    # surer, so this one stands (core.query.read_again) with the other kept beside it.
    read_anew: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    # The words of other definitions that its own word holds ("Fleet load": "Load"): what is
    # ruled of them it was read with too.
    of_words: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # The words that say what the codes it reads are, or the rows (core.knowledge.codes_told),
    # and are ruled of: it was read with those rules too. None: read before they were given.
    of_codes: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)
    # The other documents that define its word and were read to nothing held, or to another
    # figure: while one of them says the word, this one is not used.
    otherwise: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # The rules that make it another number, or say which day a row is of, and are none of it:
    # every reading it was held by left them to what is asked. Told beside it to whoever writes a
    # question's query.
    not_in_it: list[RuleLeft] = Field(default=[], exclude_if=lambda v: not v)
    # The rules on rows written twice it was read without, by their ids (query/repeated_rows.
    # Upheld): code holds them wherever a question counts those rows. Without one of them what is
    # computed is another number, and it is given to no question.
    leans_on: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # Of the rules it was read with, the numbers of all that are left so. A reading's alone: which
    # of them are told is `not_in_it`.
    asked: list[int] = Field(default=[], exclude_if=lambda v: not v)
    # Of those, the ones that are so of its word whatever is asked (definition_rules.always_so) and
    # that it is held with left so all the same: one kept before that was asked of a reading names
    # none, and is read again where it left one. A reading's alone.
    left_again: list[int] = Field(default=[], exclude_if=lambda v: not v)
    # The rules that are part of what its word counts: those it carries out or, where it is not
    # held, those that make the number another whatever is asked. The sentence that defines the
    # word says less by them: who is given that sentence and not what is computed is told them
    # beside it (rules_beside). Additive: absent, none, or read before they were kept.
    in_it: list[RuleLeft] = Field(default=[], exclude_if=lambda v: not v)
    # Of one held, the rules it was told the rows of, as each was read to them by itself (query/
    # document_uncounted): what it holds of those rows it holds for having been told, and that
    # bears nothing of the rule out. None: no rule of it was read so, or whether it was told them
    # was not kept yet. Told to no question.
    rows_told: list[RuleLeft] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Of one held once it was told them, what it had asked before and neither those rules nor
    # their rows answer: it is what the word is computed by, and its owner is asked that still.
    still_asks: list[CalculationLack] = Field(default=[], exclude_if=lambda v: not v)

    # Of the rules it was read with, the numbers of those something of it is of, by any of the
    # readings it was held by (document_calculation.held_to_words); of what is not held, those
    # that not every reading says change nothing of it. A reading's alone: which documents those
    # are is `taken_from`. None: read before that was kept.
    carried: list[int] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Of one not held: it is one sentence, and no rule of any document it was read with bears on
    # it. What was not held is then no more than that sentence says, and where that was read whole
    # (`structure`) it is the whole definition (definition_meaning.short_of_rules).
    unruled: bool = Field(default=False, exclude_if=lambda v: not v)
    # Of one held: the checks it was held to its words by (document_calculation.CHECKS). One held
    # by others is not kept over what is read of the same words now. None: before that was kept.
    checks: int | None = Field(default=None, exclude_if=lambda v: v is None)
    # The number that what its readings wrote is kept by, with all they were read from
    # (application/documents/kept_answers): a release with other checks holds that to them, and
    # asks no model again. Additive: absent, it was not kept.
    readings: str = Field(default="", exclude_if=lambda v: not v)
    # The other names its words give the word itself, held or not, each by how many of the
    # readings found it, 0 where one of them says it is another thing's (with_names_read).
    also_called: dict[str, int] = Field(default={}, exclude_if=lambda v: not v)

    # Of one reading that is open, what alone leaves it so where what it wrote holds to the
    # words: a rule it says is not in it, or a day from which on it says the many rows of each
    # thing are counted so. Never stored.
    _but_for: Literal["", "rule", "day"] = PrivateAttr(default="")
    # What each of its readings wrote, one record after another. Never stored here (`readings`).
    _wrote: list[list[Wrote]] = PrivateAttr(default_factory=list)

    @property
    def comes_from(self) -> list[str]:
        """The documents something of it is taken from. Of one read before those were kept, all it
        was read with; of one that says it is of another and no longer of which (OF_ANOTHER), one
        nobody can name, which is there for no one and nobody kept to part reads."""
        if self.taken_from is not None:
            return list(self.taken_from)
        lost = self.held is not None and OF_ANOTHER in self.written_with
        return [""] if lost else list(self.rules_of)

    @property
    def stands_on(self) -> list[str]:
        """Of those, the ones that give it more than a word's meaning: it is computed so while
        each of them is there, for who may read them all."""
        return [at for at in self.comes_from if at not in self.words_from]

    @property
    def told_by(self) -> list[str]:
        """The documents whose words may be in it, a word's meaning apart: those it stands on, those
        that alone say a rule told beside it, and, where anything else stands beside what is
        computed, each it was read with."""
        asked = self.still_asks or any(q.name or q.asks for q in self.settled)
        beside = self.left_out or self.grounds or self.read_anew or asked
        rules = [at for rule in self.not_in_it for at in rule.of]
        return [*dict.fromkeys([*self.stands_on, *rules, *(self.rules_of if beside else [])])]

    def decided_on(self) -> dict[str, Any]:
        """What a person's decision on how it is counted holds for: all of it but that decision
        (`pair`), and whether it was told a rule's rows, known only once those are read."""
        return self.model_dump(mode="json", exclude={"pair", "rows_told"})


class RulesBeside(NamedTuple):
    """The rules of a definition's word that are told beside its sentence, as its calculation was
    read with them (ReadCalculation): those that are part of what it counts, and those left to
    what is asked."""

    in_it: list[RuleLeft]
    not_in_it: list[RuleLeft]

    @classmethod
    def of(cls, read: ReadCalculation) -> RulesBeside:
        return cls(read.in_it, read.not_in_it)

    def only(self, told: Callable[[RuleLeft], bool]) -> RulesBeside:
        return RulesBeside(*([rule for rule in rules if told(rule)] for rules in self))


class WeightRoute(BaseModel, frozen=True):
    """The grouping an owner weighs a repeated subject in, as the catalog holds it. Only the
    server builds one. It says what was decided about, never when it was read: a version of
    the knowledge, an analysis of the document or a candidate's id is no part of it."""

    project: str
    # The average weighed, as it is computed: its table, its column.
    average: str
    # The rows linking subjects to groups: which column names each, and their own key.
    table: str
    subject_reference: str
    subject_key: str
    group_key: str
    link_key: str
    relation: str
    group_relation: str
    group_scope: str
    # The physical tables, keys and types of the three, which an id reused names otherwise.
    evidence: str


class ReviewedWeight(BaseModel, frozen=True):
    """An owner's decision about one word of a document: what a subject repeated in a group
    weighs in its average there."""

    route: WeightRoute
    policy: Literal["once", "each"]
    # What the document said of the word each time it was decided (calculation_review.
    # wordings): the decision holds while the document still says one of them.
    wordings: list[str]


class ReadFrom(BaseModel, frozen=True):
    """What a definition was read onto the catalog from (application/knowledge/
    kept_definitions): its document's file, and each column it is computed by as it was then
    ("table.column": the digest of its type, its source's words and the values compared)."""

    file: str
    columns: dict[str, str]


class DocumentDefinition(BaseModel):
    """One document's definition of a word, held against the data's while undecided."""

    # The owner's decision, where it holds of this definition on the knowledge read
    # (calculation_review.weighed). Set from the registry's row alone, never from an
    # extraction, a term's payload or a model's rendering of the document.
    _weight: ReviewedWeight | None = PrivateAttr(default=None)
    # An owner's decision as the registry lists it beside the definitions (weight_reviews.
    # decided): it names the word it is about and is no definition of it.
    _decided: ReviewedWeight | None = PrivateAttr(default=None)
    # The statements it is, where its document says its word in several (together), in the
    # document's order. Each is registered by itself: never stored.
    _parts: list[DocumentDefinition] = PrivateAttr(default_factory=list)
    # Of a rule, read for the class it puts rows in before it is a definition of any word:
    # what its document calls it. Never stored.
    _ruled: str = PrivateAttr(default="")
    # Of `also_called` those that name nothing else a question may mean, where one is read with
    # it (with_names). Never stored.
    _names: list[str] = PrivateAttr(default_factory=list)
    # Of what a rule says of the word it puts rows in the class of (its reading `assigns`),
    # where a question is read with it (for_questions): `own` where its document defines the
    # word, or none does; `another` where another document alone defines it. Never stored.
    _by_rule: Literal["", "own", "another"] = PrivateAttr(default="")
    # The documents that state it, where several do and it is what each of them says (of_each):
    # its own first. Never stored.
    _stated_in: list[str] = PrivateAttr(default_factory=list)
    # Of one a question is given in its words alone (for_questions): the tables, columns and
    # values a reading made of it, for whose data it is of (read_to). Never stored.
    _read_to: dict[str, Any] | None = PrivateAttr(default=None)
    # The column its word is the name of, where a question is read with it: what it says is
    # then shown beside that column (knowledge/columns_told). Never stored.
    _of_column: tuple[str, str] | None = PrivateAttr(default=None)
    # The passage of its document it stands in, where that is of its word alone (core.
    # documents.passages): what its calculation is read from, its quotes a sentence of it.
    # Never stored: looked for while one is read (None: not yet).
    _passage: str | None = PrivateAttr(default=None)
    # The rules of its word, where what was read of its calculation does not stand on it: of one
    # not held whose words alone a question is given (application/knowledge/
    # document_definitions.pending), and of each that a person kept to part of the data is given,
    # those that are theirs to be told (scoped). Never stored.
    _beside: RulesBeside = PrivateAttr(default_factory=lambda: RulesBeside([], []))
    word: str = Field(description="The word as the document writes it")
    meaning: str = Field(description="What the document says it means, its own words")
    kind: Literal["definition", "metric"] = "definition"
    document_id: str
    document_name: str = ""
    # Where it is said: document:{id}#analysis-{v}/segment-{n}, and the words quoted.
    citations: list[str] = []
    quotes: list[str] = []
    # The registry's case and candidate it is held as (empty before it is registered).
    case_id: str = ""
    candidate_id: str = ""
    # The concepts of the entities its statements name: what it is a definition of.
    concepts: list[str] = []
    # The metrics the word names that the document defines otherwise (confirmed: by
    # structure or measured), and the words of a person's terms of another meaning.
    metrics: list[str] = []
    terms: list[str] = []
    # The metrics it was found equivalent to, and those whose comparison is pending (it
    # does not map onto the catalog whole). Additive: absent, none.
    equivalent: list[str] = []
    pending: list[str] = []
    # Of no metric's word, read whole onto the catalog: a question saying it may use it as
    # the document's definition (source-based, not approved), said so.
    usable: bool = False
    # A word the document defines as a list of figures (핵심 지표는 매출, 대여 건수, 미반납
    # 건수): each listed word with the metric it names, or the document's own definition of
    # it ({"word", "metric"} or {"word", "definition"}). Read by no structure: a question
    # saying the word asks for each figure. Additive: absent, none.
    members: list[dict[str, str]] = Field(default=[], exclude_if=lambda v: not v)
    # Its shape as the reading model said it (core.documents.model.StatementShape): it
    # turns around what it lists (negated: None when no reading said its shape, an analysis
    # before 2026-12-03, read as its words only), the items it lists, and the other word of
    # the document it is the rest of. Additive: absent, unknown.
    negated: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    items: list[str] = Field(default=[], exclude_if=lambda v: not v)
    complement_of: str = Field(default="", exclude_if=lambda v: not v)
    # The other names its document gives its word, as written: those the analysis read beside its
    # statement (StatementShape.synonyms); where the definitions a question may be read with are
    # listed, those that two readings found (with_names_read). No part of what was observed.
    # Additive: absent, none.
    also_called: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # Why, by metric id, in the person's words (the card's and the note's).
    reasons: dict[str, str] = {}
    # The definition as a structure of the catalog (definition_structure), when read.
    structure: dict[str, Any] | None = None
    # What a reading made of it that is not the whole of it (a condition of it no column
    # says, one of several that is enough): the structure as read, with what it leaves out
    # and what each is (definition_structure.LeftOut). No figure is counted by it, and no
    # question is read with it: why the definition is its words alone, for its owner and
    # for the reading of its calculation. No part of what was observed. Additive: absent,
    # not read or read whole.
    partial: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: not v)
    # Read by no structure, of no metric or term of the data, naming the catalog's columns
    # (a formula: "CCS = (1 - FalsePosProb) x DecodeConf"): (table, column) of each it
    # names. A question saying its word is given the document's words (formulas). Additive:
    # absent, none.
    named: list[tuple[str, str]] = Field(default=[], exclude_if=lambda v: not v)
    # Read by nothing else (no structure, metric, term, list), yet a definition the
    # document states: a question saying its word is given its words, and asks back only
    # what they leave undefined (2026-12-03: a trader class built on two figures the
    # document does not define was asked back whole). Additive: absent, False.
    read_as_words: bool = Field(default=False, exclude_if=lambda v: not v)
    # Its word (label) and meaning (description) in the project's other languages, from
    # the statement it was read from (prepared with the document's analysis: core.
    # documents.texts), for the words it holds now (their basis). Display only: no
    # candidate, decision or comparison reads it. Additive: absent, none prepared.
    i18n: dict[str, TextForm] = Field(default_factory=dict, exclude_if=lambda value: not value)
    # The formula the document writes for its word, as written, found by code in its
    # statement's segment (core.documents.model.DocumentStatement.formula): what a question
    # saying its word is given beside its meaning, never the meaning alone (2026-12-08
    # audit: "Spread Percentage divided by volmeter times 0.1" lost the denominator's
    # group). No part of what was observed (its candidate's original): an analysis before
    # it observed the same definition. Additive: absent, none.
    formula: str = Field(default="", exclude_if=lambda value: not value)
    # How its words compute it, read onto the catalog (ReadCalculation). No part of what was
    # observed, as the formula is not. Additive: absent, its words alone.
    # Readers before diagnostics require a held calculation in every stored definition.
    # Keep incomplete readings in the analysis record, outside the reusable definition.
    calculation: ReadCalculation | None = Field(
        default=None, exclude_if=lambda v: v is None or v.held is None
    )
    # What it was read from, where it is computed: analysed again from the same, it stands. No
    # part of what was observed. Additive: absent, read again as if never read.
    read_from: ReadFrom | None = Field(default=None, exclude_if=lambda v: v is None)
    # What a later analysis read of its word, where that means another thing: neither is surer,
    # so this one stands with the other kept beside it. No question is read with it, and it is
    # no part of what was observed. Additive: absent, none.
    read_anew: list[dict[str, Any]] = Field(default=[], exclude_if=lambda v: not v)
    # How many rules its meaning is: the word is a document's own name, and what it means
    # every rule the document states, as written (core.documents.rule_sets). Read for the
    # question that names it, never registered. Additive: absent, a word's definition.
    rules: int = Field(default=0, exclude_if=lambda value: not value)
    # Where its document works the word out in numbers to another figure than its own rule gives:
    # what either comes to (DocumentStatement.example_apart). No calculation is read of it, for
    # which of the two is meant is its owner's to say. No part of what was observed. Additive:
    # absent, its document says one thing of it.
    example_apart: ExampleApart | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def parts(self) -> list[DocumentDefinition]:
        """The statements it is: itself, where its document says its word in one."""
        return self._parts or [self]

    @property
    def stated_in(self) -> list[str]:
        """The documents whose definition it is, where they are several (of_each)."""
        return self._stated_in

    @property
    def read_to(self) -> dict[str, Any] | None:
        """The structure a reading made of it, whether figures are counted by it, it is not
        the whole of it (partial) or a question is given its words in its place: a person
        kept to part of the data is given it by what this reads (within_view, row_values.
        definition_kept), its words saying less of whose it is."""
        return self.structure or self.partial or self._read_to

    @property
    def said_whole(self) -> dict[str, Any]:
        """The structure its sentence was read as whole, where a question is given its words in
        its place too (_as_words): what is counted of its rows is another thing then, and what
        its codes are called and which tables it is about are the same. A reading in part says
        neither: the number each value takes stands there for a name."""
        read = self.structure or self._read_to or {}
        return read if self.structure or read.get("mapped") else {}

    @property
    def by_rule(self) -> bool:
        """Whether a rule says it, for the rows it puts in the word's class: a definition's
        own reading assigns none (definition_structure.StructuredDefinition.assigns)."""
        read = self.structure or self.partial or {}
        return bool(self._by_rule or read.get("assigns"))

    @property
    def only_remarks(self) -> bool:
        """Whether its reading found nothing in it of how its word is counted or which rows it
        means, only what is said beside that: another name of it, what it is good for. Not of
        one no reading was made of, or that is read as a calculation: what it says is not known,
        or is more."""
        read = self.partial or self.structure or {}
        left = read.get("left_out") or []
        more = any(v for k, v in read.items() if k != "left_out")
        if not left or more or figured(self) or self.members or self.calculation:
            return False
        return all(part.get("what") == "remark" for part in left)

    @property
    def of_another(self) -> bool:
        """Whether it is what a rule says of a word another document defines: what the
        handbook charges a no-show is no second meaning of the glossary's no-show, and
        neither hides the other (definition_choice: a word two documents define apart is
        read with neither). A rule of the document that defines the word is said with it. So
        is what only remarks on such a word: a memo saying what the yard calls the figure
        hid the handbook that says how it is made (2026-12-27)."""
        return self._by_rule == "another"


def figured(d: DocumentDefinition) -> bool:
    """Whether a definition's words say how a number is computed: a figure, or a formula."""
    return bool(d.word and (d.formula or d.kind == "metric") and not d.members)


def together(stated: Sequence[DocumentDefinition]) -> DocumentDefinition:
    """What a document says of one word in several statements, as the one definition they
    are: a sentence of its chapter, the next one's exception, the example worked at the end.
    A reading also states one sentence twice (as a figure and as a definition, alone and with
    the one after). In the document's order, each kept (`parts`): what is read of the word is
    read of all of them, and stands while they are these."""
    first = stated[0]
    parts = [p for d in stated for p in d.parts]
    if len(parts) == 1:
        return first
    parts.sort(key=first_passage)
    said = {" ".join(p.meaning.casefold().split()): p.meaning for p in parts}
    # A sentence another one holds whole says nothing beside it.
    meanings = [m for p, m in said.items() if not any(p != o and p in o for o in said)]
    whole = first.model_copy(
        update={
            "meaning": " ".join(meanings),
            "quotes": list(dict.fromkeys(q for p in parts for q in p.quotes)),
            "named": list(dict.fromkeys(n for p in parts for n in p.named)),
            "formula": next((d.formula for d in stated if d.formula), ""),
            "citations": list(dict.fromkeys(c for p in parts for c in p.citations)),
            "calculation": next((p.calculation for p in parts if p.calculation), None),
            "example_apart": next((p.example_apart for p in parts if p.example_apart), None),
        }
    )
    whole._beside = next((p._beside for p in parts if any(p._beside)), first._beside)
    whole._parts = parts
    return whole


def one_passage(stated: Sequence[DocumentDefinition]) -> bool:
    """Whether statements of a word stand in one passage of its document (one alone does)."""
    first, *more = stated
    return not more or bool(set(first.citations).intersection(*(d.citations for d in more)))


def formulas_written(stated: Iterable[DocumentDefinition]) -> list[str]:
    """The formulas several statements of one word write, one written twice once."""
    found = {_squeezed(d.formula): d.formula for d in stated if d.formula}
    return list(found.values())


def first_passage(d: DocumentDefinition) -> int:
    """The segment of its document a definition is first said in."""
    return min((_segment(c) for c in d.citations), default=0)


def _segment(citation: str) -> int:
    """The segment of its document a citation names (document:{id}#analysis-{v}/segment-{n})."""
    number = citation.rpartition("/segment-")[2]
    return int(number) if number.isdigit() else 0


# A quote is kept to this many characters (application.knowledge.document_definitions): one
# as long may be cut off.
QUOTED = 300
# What sets a formula apart in a line (TeX's $ and brackets), and the stop of its sentence.
_SET_APART = re.compile(r"^\s*(?:\$+|\\[\[(])\s*|[\s.,;]*(?:\$+|\\[\])])?[\s.,;]*$")


def as_quoted(d: DocumentDefinition) -> DocumentDefinition:
    """A definition with no other's formula. `formula` is found in the segment by its word's
    forms, and two words of one page may share one (Content Authenticity Score and Coordinated
    Activity Score, both CAS): the second was given the first's, as its document's own. Where
    its quote writes a formula of that name that is no part of the one found, the quoted one
    is its own; quoted in part (its meaning says numbers the quote does not), it has none but
    its words. The columns it named were the other formula's too: unread again (read_unread)."""
    if "=" not in d.formula:
        return d
    found = _squeezed(d.formula)
    for quoted in (line for q in d.quotes if len(q) < QUOTED for line in q.splitlines()):
        line = _SET_APART.sub("", quoted)
        own = _squeezed(line)
        name, wrote, _ = own.partition("=")
        if not wrote or name != found.partition("=")[0] or own in found or found in own:
            continue
        if read_formula(line):
            whole = numbers_of(d.meaning) <= numbers_of(line)
            own_formula = {"formula": line if whole else ""}
            return d.model_copy(update={**own_formula, "named": [], "read_as_words": False})
    return d


def _squeezed(formula: str) -> str:
    """A formula as two copies of it compare: neither its spaces nor what sets it apart."""
    return "".join(_SET_APART.sub("", formula).split())


def _compact(text: str) -> str:
    """Lower-cased, every space taken out: Korean compounds are spaced either way
    ("구매오더", "구매 오더")."""
    return "".join(_norm(text).split())


Canon = Callable[[str], str]


def canonical(snapshot: KnowledgeSnapshot) -> Canon:
    """A word as the knowledge's concepts name it: each concept's label, name or synonym
    in it written as the concept ("공급사" and "공급업체" are one supplier), compacted. A
    synonym of two concepts ("거래처" of customers and suppliers) stays as written; a
    one-letter one, and a Latin one of fewer than four, too (inside other words)."""
    owners: dict[str, set[str]] = {}
    for c in snapshot.concepts:
        for written in {c.name, c.label, *c.synonyms}:
            key = _compact(written)
            if len(key) >= (4 if key.isascii() else 2):
                owners.setdefault(key, set()).add(c.name)
    unique = sorted((k for k, v in owners.items() if len(v) == 1), key=len, reverse=True)
    if not unique:
        return _compact
    pattern = re.compile("|".join(re.escape(k) for k in unique))
    return lambda text: pattern.sub(
        lambda found: f"<{next(iter(owners[found.group(0)]))}>", _compact(text)
    )


def named(word: str, name: str, canon: Canon = _compact) -> bool:
    """Whether `word` is `name`, its words as the knowledge's concepts name them
    (canonical), or one is the other with a plural or a count's ending after it
    ("vendors", "거래처 수", "구매 금액 합계"). Another ending is another figure
    ("활성 공급업체 비율" is no count of them)."""
    a, b = canon(word), canon(name)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    # Only an ending after it: a word before it ("활성" of "활성 거래처 수") is another name.
    return long.startswith(short) and long[len(short) :] in _ENDINGS


def defined_by[By](words: Iterable[tuple[str, By]], canon: Canon) -> Callable[[str], set[By]]:
    """Who defines a word, of the `words` each defines: one said as another's whole word or as
    a form a text says it by ("No-show" and "No-show (NS)"), as the knowledge's concepts name
    it, its spacing, hyphens and a plural's or a count's ending either way. Two words of one
    short form are not one for it."""
    from core.query.definition_choice import word_forms

    def spelt(written: str) -> set[str]:
        key = _JOINT.sub("", canon(written))
        return {key, stem(key)} - {""}

    whole: dict[str, set[By]] = defaultdict(set)
    forms: dict[str, set[By]] = defaultdict(set)
    for word, by in words:
        for key in spelt(word):
            whole[key].add(by)
        for key in {k for form in word_forms(word) for k in spelt(form)}:
            forms[key].add(by)

    def found(word: str) -> set[By]:
        said = {k for form in word_forms(word) for k in spelt(form)}
        return set().union(
            *(forms.get(k, ()) for k in spelt(word)), *(whole.get(k, ()) for k in said)
        )

    return found


# What may follow a word in a question and leave it the word: a particle, a count's or
# a grouping ending (공급사는, 공급사별, 이슈 건수). Anything else joined to it makes another
# word (반품률, 이탈리아).
_PARTICLES = (
    "은|는|이|가|을|를|의|에|에서|에게|로|으로|와|과|도|만|별|들|마다|당|이란|란|이라|라|"
    "부터|까지|보다|처럼|수|건|건수|개수|s|es"
)
_WORD_EDGE = r"[0-9a-z가-힣]"
# What joins a word to another in a longer one: in a language that puts no space between words,
# an ideograph or katakana (a particle is in hiragana), and in one that does a hyphen.
_JOINED = r"[々ァ-ヺー\u3400-\u9fff\uf900-\ufaff]"
_JOINED_BEFORE = rf"(?<!{_JOINED})(?<![^\W\d_][-\u2010\u2011])"
_JOINED_AFTER = rf"(?!{_JOINED})(?![-\u2010\u2011][^\W\d_])"


def concept_names(snapshot: KnowledgeSnapshot) -> dict[str, set[str]]:
    """Each concept's names (its name, label and synonyms, normalised) that no other
    concept has: the words a word of it may be written as, one for another (_variants).
    Read once for many words (said_at's `names`)."""
    owners: dict[str, set[str]] = {}
    for c in snapshot.concepts:
        for written in {c.name, c.label, *c.synonyms}:
            owners.setdefault(_norm(written), set()).add(c.name)
    names: dict[str, set[str]] = {}
    for c in snapshot.concepts:
        names[c.name] = {
            _norm(w) for w in {c.name, c.label, *c.synonyms} if len(owners[_norm(w)]) == 1
        }
    return names


def _variants(
    snapshot: KnowledgeSnapshot, word: str, names: dict[str, set[str]] | None = None
) -> set[str]:
    """The word as it may be said: itself, without its count's ending, and with a word of
    it written as another name of one concept (활성 공급사, 활성 공급업체)."""
    parts = _norm(word).split()
    found = {" ".join(parts)}
    if len(parts) > 1 and _compact(parts[-1]) in _ENDINGS:
        found.add(" ".join(parts[:-1]))  # 품질 이슈 건: 품질 이슈
    elif parts and (cut := stem(_compact(parts[-1]))) != _compact(parts[-1]):
        found.add(" ".join([*parts[:-1], cut]))
    names = concept_names(snapshot) if names is None else names
    for base in list(found):
        tokens = base.split()
        for i, token in enumerate(tokens):
            for written in names.values():
                if token in written:
                    found |= {" ".join([*tokens[:i], other, *tokens[i + 1 :]]) for other in written}
    return {f for f in found if f.strip()}


# Between two letters of a Latin word a hyphen is its spelling, as a space is (re-order,
# reorder; month-end, month end).
_HYPHEN = r"(?<=[^\W\d_])[-\u2010\u2011](?=[^\W\d_])"
_JOINT = re.compile(rf"\s|{_HYPHEN}")


def called(definition: DocumentDefinition) -> list[str]:
    """What a definition is called: its document's word, that word in the project's other
    languages (`i18n`, prepared with the document's analysis: "common menu", of a guide written
    in Japanese), and the other names its document gives it (`_names`: "the crew room calls it
    the full rate"): a question says it by any of them."""
    labels = [form.label for form in definition.i18n.values() if form.label.strip()]
    return list(dict.fromkeys([definition.word, *labels, *definition._names]))


# How many readings of what a document says of a word are to find another name of it: one that a
# single reading took for its name would give the definition to every question that says it. The
# analysis's own is one of them (StatementShape.synonyms), and so is each made of its calculation.
_NAMED_BY = 2


def with_names_read(
    stated: Iterable[tuple[DocumentDefinition, ReadCalculation | None]],
) -> list[DocumentDefinition]:
    """Each definition, beside what was read of its calculation (held or not), with the names two
    readings found its document to give its word, in whichever of its statements; none that one of
    them says is another thing's."""
    each = list(stated)
    said: dict[tuple[str, str], dict[str, tuple[str, set[str], list[int]]]] = {}
    for d, read in each:
        names = said.setdefault((d.document_id, _compact(d.word)), {})
        for name in d.also_called:
            names.setdefault(_compact(name), (name, set(), []))[1].add("analysis")
        for name, by in (read.also_called if read else {}).items():
            names.setdefault(_compact(name), (name, set(), []))[2].append(by)

    def found(d: DocumentDefinition) -> list[str]:
        names = said[d.document_id, _compact(d.word)].values()
        return [
            name
            for name, analysis, read in names
            if 0 not in read and len(analysis) + max(read, default=0) >= _NAMED_BY
        ]

    return [
        d if (names := found(d)) == d.also_called else d.model_copy(update={"also_called": names})
        for d, _ in each
    ]


def with_names(
    view: KnowledgeSnapshot,
    held: Sequence[DocumentDefinition],
    told: Callable[[str], bool] = lambda _: True,
) -> tuple[KnowledgeSnapshot, list[DocumentDefinition]]:
    """A view and `held`, what a question asked in it is read with, each definition found by the
    other names its document gives it too (called), and so each term a person adopted from one
    (its synonyms). Not by a name that is another's here: a word another definition is of or is
    called by, a metric, a person's own term, a table or a column. What a question saying it means
    is then what goes by that name, as it was before anyone wrote that the word has it. `told`:
    whether the words of a document are theirs to be told (_may_be_told)."""
    adopted = [(t.document_definition or {}).get("also_called") or [] for t in view.terms]
    if not any(adopted) and not any(d.also_called for d in held):
        return view, list(held)
    from core.query.definition_choice import word_forms

    canon = canonical(view)
    whose: dict[str, set[str]] = {}

    def go_by(names: Iterable[str], word: str) -> None:
        for form in (form for name in names for form in word_forms(name)):
            whose.setdefault(canon(form), set()).add(word)

    for d in held:
        go_by([*called(d), *d.also_called], canon(d.word))
    for t, names in zip(view.terms, adopted, strict=True):
        go_by([t.term, *t.synonyms, *names], canon(t.term))
    # What goes by a name and is no word a document defines.
    go_by((n for m in view.metrics if m.status == "valid" for n in names_of(m)), "")
    go_by((n for t in view.tables for x in (t, *t.columns) for n in (x.name, x.label)), "")

    def its(word: str, names: Sequence[str]) -> list[str]:
        return [n for n in names if whose.get(canon(n)) == {canon(word)} and told(n)]

    found = []
    for d in held:
        if names := its(d.word, d.also_called):
            d = d.model_copy()
            d._names = names
        found.append(d)
    terms = [
        t.model_copy(update={"synonyms": list(dict.fromkeys([*t.synonyms, *more]))})
        if (more := its(t.term, names))
        else t
        for t, names in zip(view.terms, adopted, strict=True)
    ]
    return (view.model_copy(update={"terms": terms}) if any(adopted) else view), found


def said_at(
    snapshot: KnowledgeSnapshot,
    word: str,
    question: str,
    *,
    exact: bool = False,
    names: dict[str, set[str]] | None = None,
    alone: bool = False,
) -> tuple[int, int] | None:
    """Where the question says `word` as a word of its own (its variants, or itself
    alone when `exact`; a particle after it allowed, a letter of another word not;
    spacing and hyphens either way): the longest such span, or None. `names`: the
    snapshot's concept_names, when read already. `alone`: not where it is a part of a longer
    word either (飼育 in 飼育員, the one who keeps them; keep in keep-well)."""
    asked = _norm(question)
    squeezed = _JOINT.sub("", asked)
    before, after = (_JOINED_BEFORE, _JOINED_AFTER) if alone else ("", "")
    best: tuple[int, int] | None = None
    for variant in {_norm(word)} if exact else _variants(snapshot, word, names):
        compact = _JOINT.sub("", variant)
        # Said in no spacing at all, it is said in none (its pattern spaces it alone).
        if compact not in squeezed:
            continue
        # Spacing either way: a compound written as one or in words (구매금액, 구매 금액).
        spaced = rf"(?:\s|{_HYPHEN})*".join(re.escape(ch) for ch in compact)
        pattern = rf"(?<!{_WORD_EDGE}){before}{spaced}(?:{_PARTICLES})?(?!{_WORD_EDGE}){after}"
        for hit in re.finditer(pattern, asked):
            if best is None or hit.end() - hit.start() > best[1] - best[0]:
                best = (hit.start(), hit.end())
    return best


def metrics_named(
    snapshot: KnowledgeSnapshot, word: str, canon: Canon | None = None
) -> list[MetricKnowledge]:
    """The valid metrics `word` names (named), in the knowledge's order."""
    canon = canon or canonical(snapshot)
    return [
        m
        for m in snapshot.metrics
        if m.status == "valid" and any(named(word, n, canon) for n in names_of(m))
    ]


def names_metric(snapshot: KnowledgeSnapshot, metric: MetricKnowledge, word: str) -> bool:
    """Whether `word` names `metric` as a definition's word is matched to the metrics it
    is compared with (metrics_named)."""
    canon = canonical(snapshot)
    return any(named(word, n, canon) for n in names_of(metric))


# The words of a metric's names a search tries, at most (name_stems).
MOST_STEMS = 64


def name_stems(metric: MetricKnowledge, snapshot: KnowledgeSnapshot | None = None) -> set[str]:
    """What every word naming `metric` begins with, compacted: each of its names, each
    with a concept's word in it written as another name of that concept (canonical: "활성
    공급사 수" is said "활성 공급업체 수" too), and each of those without its ending (named:
    one is the other with an ending after it). A search finds the words that may name it
    by these; `names_metric` says which do."""
    forms: dict[str, set[str]] = {}
    for c in snapshot.concepts if snapshot else []:
        written = {_compact(w) for w in {c.name, c.label, *c.synonyms}}
        written = {w for w in written if len(w) >= (4 if w.isascii() else 2)}
        for w in written:
            forms.setdefault(w, set()).update(written)
    wholes = {_compact(name) for name in names_of(metric)}
    for whole in sorted(wholes):
        for word, others in forms.items():
            if word in whole and len(forms[word]) > 1:
                wholes |= {whole.replace(word, other) for other in others}
        if len(wholes) >= MOST_STEMS:
            break
    stems = set(wholes)
    for whole in wholes:
        stems.update(whole[: -len(e)] for e in _ENDINGS if whole.endswith(e) and whole != e)
    return {s for s in stems if s}


def terms_named(
    snapshot: KnowledgeSnapshot, word: str, canon: Canon | None = None
) -> list[TermKnowledge]:
    """A person's terms `word` is (the term or a synonym, as named)."""
    canon = canon or canonical(snapshot)
    w = canon(word)
    return [t for t in snapshot.terms if w in {canon(x) for x in [t.term, *t.synonyms]}]


def _tokens(m: MetricKnowledge) -> set[str]:
    return {_compact(t) for name in [m.label, *m.synonyms] for t in name.split() if t.strip()}


def head(snapshot: KnowledgeSnapshot, word: str) -> str:
    """The word's head noun, as the metrics' names write words: its last word, or, for
    a compound written as one (구매금액), its longest ending of two letters or more that
    a metric's name holds as a word of its own ("금액"). "" when none does."""
    parts = _norm(word).split()
    last = _compact(parts[-1]) if parts else ""
    words = set().union(*(_tokens(m) for m in snapshot.metrics)) if snapshot.metrics else set()
    for start in range(len(last) - 1):
        if last[start:] in words:
            return last[start:]
    return last if len(parts) > 1 else ""


def shares_head(snapshot: KnowledgeSnapshot, word: str, metric: MetricKnowledge) -> bool:
    """Whether a metric's name (its label or a synonym) holds the word's head as a word:
    a reading of the same word ("총 결제 금액 합계" of 구매 금액), not just another column
    of the same table ("세금 합계")."""
    found = head(snapshot, word)
    return bool(found) and found in _tokens(metric)


def terms_against(snapshot: KnowledgeSnapshot | None, word: str, text: str) -> list[str]:
    """The person's terms of `word` that mean something else than `text`: a card of its
    own (a person's word stands until someone decides), never asked at a question (the
    term defines the word there)."""
    if snapshot is None:
        return []
    meaning = _norm(text)
    return [t.term for t in terms_named(snapshot, word) if _norm(t.meaning) != meaning]


def still_held(
    snapshot: KnowledgeSnapshot | None, held: Sequence[DocumentDefinition]
) -> list[DocumentDefinition]:
    """The definitions as the knowledge now holds their metrics: a metric gone, or now
    equivalent by structure to the document's (an edit made it so), is no longer one it
    conflicts with; one no longer conflicting and pending of nothing is held no more.
    Measured outcomes stand as measured while their metric is unchanged. One whose word is
    written with its abbreviation is compared with the metrics either form names too
    (metric_names). One pending of a metric is told by its calculation where that was read
    since (metrics_told), and so is one a metric may count. One read as rows where its words
    name a figure another defines, whatever document says it, is no more than its words
    (figures_named.built_on); nor is one whose document rules more of its rows than its own
    sentence says, but for what was read of both (definition_meaning.short_of_rules); nor one
    whose document works it out in numbers otherwise than it rules (example_apart)."""
    from core.knowledge.definition_structure import StructuredDefinition, compare
    from core.knowledge.figures_named import built_on
    from core.knowledge.metric_names import MetricNames
    from core.query.definition_meaning import short_of_rules
    from core.query.metrics_told import told_by_calculation

    if snapshot is None:
        return list(held)
    aside = built_on(snapshot, held).keys() | short_of_rules(snapshot, held)
    aside |= {i for i, d in enumerate(held) if d.example_apart is not None}
    held = [_as_words(snapshot, d) if i in aside else d for i, d in enumerate(held)]
    names, kept = MetricNames(snapshot), []
    by_id = names.valid
    for d in held:
        structure = StructuredDefinition.model_validate(d.structure) if d.structure else None
        metrics = [
            i
            for i in d.metrics
            if i in by_id
            and (
                structure is None
                or compare(structure, by_id[i], snapshot).outcome in {"different", "measure"}
            )
        ]
        pending = [i for i in d.pending if i in by_id]
        # An equivalent metric edited since is compared again: now different by structure,
        # it is a conflict (one measured equal stays: its structure was never its own).
        equivalent = [i for i in d.equivalent if i in by_id]
        if structure is not None:
            now = [
                i
                for i in equivalent
                if compare(structure, by_id[i], snapshot).outcome == "different"
            ]
            metrics = list(dict.fromkeys([*metrics, *now]))
            equivalent = [i for i in equivalent if i not in now]
        now_held = {"metrics": metrics, "pending": pending, "equivalent": equivalent}
        d = names.beside(d.model_copy(update=now_held))
        d = told_by_calculation(snapshot, d, held, names.counts(d))
        if d.metrics or d.pending or d.terms or d.usable or d.named or d.read_as_words:
            kept.append(d)
    return kept


def _as_words(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> DocumentDefinition:
    """A definition read by no structure: against the metrics of its word pending, else the
    document's words (formulas). A metric its sentence was found to be (`equivalent`) is left to
    be told apart only while no calculation of all its document says of it is held: one that is
    held is another thing than the sentence, and than that metric with it."""
    held = d.calculation is not None and d.calculation.held is not None
    pending = list(dict.fromkeys([*d.pending, *d.metrics, *([] if held else d.equivalent)]))
    words = d.model_copy(
        update={
            "structure": None,
            "usable": False,
            "metrics": [],
            "equivalent": [],
            "pending": pending,
        }
    )
    words._read_to = _places(d.structure)
    return formulas(snapshot, words)


def _places(read: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a reading reads of the data, without what it says in the document's words."""
    said = {"left_out", "unmapped", "assigns"}
    return {k: v for k, v in (read or {}).items() if k not in said} or None


def adopted(snapshot: KnowledgeSnapshot | None) -> list[DocumentDefinition]:
    """The documents' definitions people adopted as terms (TermKnowledge.document_definition),
    read as they were before: usable, conflicting and pending of nothing. A question reads
    their code labels and route rules from them (with_document_labels, route_rules) as it did
    from the candidate; the term itself, a person's now, defines the word (no question back,
    no second reading of it as the document's)."""
    if snapshot is None:
        return []
    found = []
    for t in snapshot.terms:
        if t.document_definition is None:
            continue
        try:
            d = DocumentDefinition.model_validate(t.document_definition)
        except ValueError:
            continue
        found.append(
            d.model_copy(
                update={"word": t.term, "usable": True, "metrics": [], "pending": [], "terms": []}
            )
        )
    return found


# A column name (or a JSON field's key: definition_choice._fields_named) a formula is read as
# naming: as a word of its own, of letters and digits and underscores, three long at least
# (an "ID" or "x" names nothing).
FORMULA_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


# Whose a definition is, as every sentence written of one says it (of_document).
_OF_A_DOCUMENT = re.compile(r"문서 '.+?'의 ")


def of_document(d: DocumentDefinition) -> str:
    """Whose the definition is, in the words of every sentence written of it."""
    return f"문서 '{d.document_name or d.document_id}'의"


def documents_in(term: TermKnowledge) -> list[str]:
    """What of the documents a term's meaning is in the words of, or may be (document:<id>,
    collection:<id>:<import>), all of which its reader reads: what it was kept from
    (TermKnowledge.documents), and the one whose definition it was adopted as. A document's
    sentence kept of a conversation before that was recorded says it is one and not which: a
    document nobody can name, which nobody kept to part of the data reads."""
    known = list(term.documents)
    if term.document_definition is not None:
        known.append(str(term.document_definition.get("document_id", "")))
    if not known and not term.source.startswith("document:"):
        known += [""] if _OF_A_DOCUMENT.search(term.meaning) else []
    return [d if d.startswith("collection:") else f"document:{d}" for d in dict.fromkeys(known)]


def written_with(term: TermKnowledge, read: Iterable[str]) -> TermKnowledge:
    """`term` written by a model that had read `read` of the documents (as `documents_in` names
    them): its meaning may be in their words, said otherwise or in another language."""
    sources = as_read([*documents_in(term), *read])
    return term.model_copy(
        update={"documents": [source.removeprefix("document:") for source in sources]}
    )


def unread(d: DocumentDefinition) -> bool:
    """Whether nothing has read `d`: no structure, no metric or term of the data, no figures
    it lists, not the document's words (one defining no word is none to read). Its document
    analysed before any table's knowledge was published, it is kept so (application/
    knowledge/document_definitions.register) until registered again on the knowledge
    published since (application/documents/documents_before_tables)."""
    return not (
        d.structure
        or d.metrics
        or d.terms
        or d.pending
        or d.usable
        or d.members
        or not d.word
        or d.named
        or d.read_as_words
    )


def _columns(snapshot: KnowledgeSnapshot) -> dict[str, list[tuple[str, str]]]:
    """The catalog's columns by name (casefolded): the tables holding each."""
    by_name: dict[str, list[tuple[str, str]]] = {}
    for t in snapshot.tables:
        for c in t.columns:
            by_name.setdefault(c.name.casefold(), []).append((t.id, c.name))
    return by_name


def formulas(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    columns: dict[str, list[tuple[str, str]]] | None = None,
) -> DocumentDefinition:
    """`d` read as the document's words (read_as_words), where nothing else read it (no
    structure, no metric or term of the data it is held against, no figures it lists): a
    question saying its word is given them, a formula's or a class's alike ("CCS equals
    (1 minus FalsePosProb) times DecodeConf"; "a trader whose OMI is over 30% and ..."),
    and asks back only what they leave undefined. With the catalog's columns its words
    name (named): a column named in more than three tables names none of them, a common
    name (id, name, status) says which column nobody can tell. `columns`: the snapshot's
    (_columns), when read already."""
    if not unread(d):
        return d
    by_name = _columns(snapshot) if columns is None else columns
    named: list[tuple[str, str]] = []
    # The names its formula as written is read of (written_formula), beside its meaning's.
    written = [n for node in read_formula(d.formula) for n in node.names()] if d.formula else []
    for said in dict.fromkeys(m.casefold() for m in [*FORMULA_NAME.findall(d.meaning), *written]):
        places = by_name.get(said, [])
        if 0 < len(places) <= 3:
            named += [p for p in places if p not in named]
    if not d.meaning.strip():
        return d
    return d.model_copy(update={"named": named, "read_as_words": True})


def read_unread(
    whole: KnowledgeSnapshot, held: Sequence[DocumentDefinition]
) -> list[DocumentDefinition]:
    """`held` with each definition kept unread (no knowledge was there to read it on when
    its document was analysed, before any table's knowledge was published: application/
    knowledge/document_definitions.register) read on `whole`, the project's knowledge, as
    the document's words with the columns its formula names (formulas): as it would have
    been read had the tables come first, until its document is registered again on it
    (application/documents/documents_before_tables). One kept with another's formula is
    given its own first (as_quoted). On the whole knowledge, never a person's view: one
    naming a column kept from them is then no definition of theirs (scoped, within_view), and
    one whose word is a column's name is told which it is here (columns_told)."""
    from core.knowledge.columns_told import of_their_columns

    held = [d if d._decided else as_quoted(d) for d in held]
    if any(unread(d) for d in held if not d._decided):
        columns = _columns(whole)
        held = [d if d._decided else formulas(whole, d, columns) for d in held]
    return of_their_columns(whole, held)


# The analysis of its document a definition was read in, as its citation names it
# (document:{id}#analysis-{v}/segment-{n}).
_ANALYSIS = re.compile(r"#analysis-(\d+)(?:/|$)")


def analysis_of(d: DocumentDefinition) -> int | None:
    """The analysis of its document a definition was read in, the newest it cites."""
    found = [int(m.group(1)) for c in d.citations if (m := _ANALYSIS.search(c))]
    return max(found) if found else None


def newest_readings(held: Sequence[DocumentDefinition]) -> list[DocumentDefinition]:
    """Of one document's definitions of one word, those its newest analysis read: an
    older analysis's reading of the same statement, its candidate still open, is that
    document's word read before, not a second definition of it. Held beside the newer
    one, the two worded apart were taken as two documents disagreeing and the word read
    with neither (BIRD-Interact 2026-12-04: 25 to 60% of each project's document words
    held so, a formula a question named answered as no definition at all). One of no
    analysis cited stands as it is."""
    newest: dict[tuple[str, str], int] = {}
    for d in held:
        if (v := analysis_of(d)) is not None:
            key = (d.document_id, _norm(d.word))
            newest[key] = max(newest.get(key, v), v)
    return [
        d
        for d in held
        if (v := analysis_of(d)) is None or v == newest[(d.document_id, _norm(d.word))]
    ]


def for_questions(
    snapshot: KnowledgeSnapshot | None, held: Sequence[DocumentDefinition]
) -> list[DocumentDefinition]:
    """The documents' definitions a question is read with: those still undecided, as the
    knowledge now holds their metrics (still_held), each word of a document as its newest
    analysis read it (newest_readings), and those adopted as terms (adopted). An owner's
    decision listed among them (_decided) is given to each it holds of; one it does not hold
    of now (its document says something else, its tables are not in this view) is read as
    one never decided."""
    decided = {(d.document_id, _norm(d.word)): d._decided for d in held if d._decided}
    theirs = adopted(snapshot)
    read = _rules_told(snapshot, newest_readings([d for d in held if d._decided is None]), theirs)
    kept = []
    for d in still_held(snapshot, read):
        # What a reading left out is its owner's to see: it names columns a reader may not have.
        told = d.model_copy(update={"partial": None})
        if not told.structure:
            told._read_to = _places(d.read_to)
        kept.append(told)
    found = [*kept, *theirs]
    if snapshot is None or not decided:
        return found
    from core.query.calculation_review import weighed

    return [weighed(snapshot, d, decided.get((d.document_id, _norm(d.word)))) for d in found]


def _rules_told(
    snapshot: KnowledgeSnapshot | None,
    read: Sequence[DocumentDefinition],
    adopted: Sequence[DocumentDefinition],
) -> list[DocumentDefinition]:
    """`read`, what a rule says of a word, or a remark on it, told from what a definition does,
    and whether another document's definition is what the word means (DocumentDefinition.
    _by_rule): before what a reading left out is taken off, the mark of a rule read in part,
    and of a remark, with it."""
    if not any(d.by_rule or d.only_remarks for d in read):
        return list(read)
    canon = canonical(snapshot) if snapshot is not None else _compact
    defines = [*(d for d in read if not (d.by_rule or d.only_remarks)), *adopted]
    by = defined_by(((d.word, d.document_id) for d in defines), canon)
    told = []
    for d in read:
        if (rule := d.by_rule) or d.only_remarks:
            theirs = by(d.word)
            d = d.model_copy()
            if theirs and d.document_id not in theirs:
                d._by_rule = "another"
            elif rule:
                d._by_rule = "own"
        told.append(d)
    return told


def defining(stated: Sequence[DocumentDefinition]) -> list[DocumentDefinition]:
    """Of the statements of one word, those of the documents that define it, where one does: what
    another rules of it, or remarks on it, is no second definition (of_another)."""
    own = {d.document_id for d in stated if not (d.of_another or d.by_rule or d.only_remarks)}
    return [d for d in stated if d.document_id in own] if own else [*stated]


def of_each(d: DocumentDefinition, each: Sequence[DocumentDefinition]) -> DocumentDefinition:
    """`d` as the one definition that `each`, one for every document that defines its word, comes
    to: said in the words of them all, by the names of them all, each a document it is of. What
    it is computed by stays its own document's, read of that one's statements."""
    of = [d, *(o for o in each if o.document_id != d.document_id)]
    whole = d.model_copy(
        update={
            "meaning": " ".join(dict.fromkeys(o.meaning for o in of)),
            "document_name": ", ".join(o.document_name or o.document_id for o in of),
        }
    )
    whole._parts = d.parts
    whole._names = list(dict.fromkeys(name for o in of for name in o._names))
    whole._stated_in = [o.document_id for o in of]
    return whole


class ColumnsKept(NamedTuple):
    """The columns a person's view leaves out, as a document may speak of them."""

    # What they are called (casefolded), and none of those the person sees is: the tables
    # that have each, by id, with their own names.
    names: Mapping[str, Mapping[str, str]]
    # Of those, the ones the catalog writes as no word of a sentence is (CODED).
    coded: frozenset[str]
    # The fields of those of JSON, by their own keys: a name where a formula is written of
    # it, for a sentence says such words too (total, status, communication).
    fields: frozenset[str]
    # Those that tell a table's rows apart, by (table, column).
    keys: frozenset[tuple[str, str]]

    def names_one(self, name: str) -> bool:
        """Whether one of a list of names is, whole, what one of these is called, by itself or
        after its table's or its JSON column's: `clm_no` among the other names of a claim's number
        says that there is such a column. A sentence may say the same word of something else."""
        said = " ".join(name.split()).casefold()
        parts = [said] if " " in said else [p for p in _WITHIN.split(said) if p]
        return any(p in self.names for p in parts) or (bool(parts) and parts[-1] in self.fields)


# What stands between the names of a column written with what it is in: claims.clm_no, body["a"].
_WITHIN = re.compile(r"[.\[\]\"]+")


def columns_kept(whole: KnowledgeSnapshot, seen: KnowledgeSnapshot) -> ColumnsKept:
    """The columns of `whole` that `seen`, a person's view of it, leaves out. A name in more
    than three tables is a common word, as where a formula names one (formulas)."""
    columns, fields = _columns(whole), _field_keys(whole)
    theirs = _columns(seen).keys() | _field_keys(seen).keys()
    places = {(t.id, c.name) for t in seen.tables for c in t.columns}

    def none_of_theirs(called: Mapping[str, Sequence[tuple[str, str]]]) -> list[str]:
        return [n for n, at in called.items() if len(at) <= 3 and n not in theirs]

    names, tables = none_of_theirs(columns), {t.id: t.name.casefold() for t in whole.tables}
    return ColumnsKept(
        {n: {table: tables[table] for table, _ in columns[n]} for n in names},
        frozenset(n for n in names if any(CODED.search(c) for _, c in columns[n])),
        frozenset(none_of_theirs(fields)),
        frozenset(
            (t.id, c.name)
            for t in whole.tables
            for c in t.columns
            if (c.role == "identifier" or c.name in t.key_columns) and (t.id, c.name) not in places
        ),
    )


def _field_keys(snapshot: KnowledgeSnapshot) -> dict[str, list[tuple[str, str]]]:
    """The fields of the catalog's JSON columns by their own key (casefolded): the places of
    each."""
    from core.knowledge.json_columns import field_columns

    found: dict[str, list[tuple[str, str]]] = {}
    for table in snapshot.tables:
        for name, (_, field) in field_columns(table).items():
            found.setdefault(field.keys[-1].casefold(), []).append((table.id, name))
    return found


# A name as no word of a sentence is written: fee_amt, st2, EntropyVal. STATUS is one too.
CODED = re.compile(r"_|\d|[a-z][A-Z]")
# A column written with its table (visits.site), a name before each dot and after it.
_WITH_ITS_TABLE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\.(?=([A-Za-z_][A-Za-z0-9_]{2,}))")


def _names_kept(kept: ColumnsKept, d: DocumentDefinition) -> bool:
    """Whether the words a person given `d` reads of it name a column kept from them: its
    word, its meaning, its formula, and what stands beside its structure. Its translations
    are given to no question.

    A structure says what the words mean, but for its formula's names and the words beside it
    or beside its calculation (left_out): each of those may be any column's name, or a JSON
    field's. Of the rest a word is a column's name where the structure reads the table that
    has it, or where it can be nothing else (CODED, visits.site): "a rejected quantity over
    5% of that ordered" says nothing of the `quantity` of the stock (2026-12-25). In words no
    structure says, or one says a part of alone, any column's name may be what they are read
    of."""
    stated = "\n".join([d.word, d.meaning, d.formula])
    written = {n.casefold() for node in read_formula(d.formula) for n in node.names()}
    beside = [str(p.get("words") or "") for p in (d.structure or {}).get("left_out") or []]
    beside += d.calculation.left_out if d.calculation else []
    unsaid = written | {m.casefold() for w in beside for m in FORMULA_NAME.findall(w)}
    if not unsaid.isdisjoint(kept.names) or not unsaid.isdisjoint(kept.fields):
        return True
    said = [
        (m, kept.names[m.casefold()])
        for m in FORMULA_NAME.findall(stated)
        if m.casefold() in kept.names
    ]
    if not d.structure or not d.structure.get("mapped"):
        return bool(said)
    read = {table for table, _, _ in read_by(d.structure)}
    read |= {str(r.get("rows")) for r in d.structure.get("reads") or []}
    with_table = {(a.casefold(), b.casefold()) for a, b in _WITH_ITS_TABLE.findall(stated)}
    return any(
        CODED.search(m)
        or m.casefold() in kept.coded
        or not read.isdisjoint(tables)
        or any((name, m.casefold()) in with_table for name in tables.values())
        for m, tables in said
    )


def read_by(part: Any, table: str = "") -> Iterator[tuple[str, str | None, bool]]:
    """The tables and columns a held calculation reads, each with whether its rows or its
    values are only counted there. The figures of a query of its own (HeldDefinition.over) are
    no table's: what that query reads is."""
    if isinstance(part, list):
        for each in part:
            yield from read_by(each, table)
    if not isinstance(part, dict):
        return
    if part.get("table") == "over":
        return
    if isinstance(part.get("table"), str) and part["table"]:
        table = part["table"]
        yield table, None, False
    counted = part.get("aggregation") in _COUNTED
    for key in ("column", "other", "by", "time_column", "date"):
        if isinstance(part.get(key), str) and part[key]:
            yield table, part[key], counted and key == "column"
    if isinstance(alike := part.get("each"), list):  # what one row of each is kept by
        yield from ((table, name, False) for name in alike if isinstance(name, str))
    for each in part.values():
        yield from read_by(each, table)


# What of a column only its rows, or how many values it holds, is read of.
_COUNTED = frozenset({"count", "count_distinct"})


def within_view(snapshot: KnowledgeSnapshot, definition: DocumentDefinition) -> bool:
    """Whether everything the definition reads is in `snapshot`, a person's view of the
    knowledge (firewall.visible: the tables and columns their scope lets them read): its
    structure's table and column, each condition, comparison, related row, code label and
    route (its rows, its column and every join of its relation), what its calculation reads,
    and the metrics it lists. One reading anything else is not theirs to read with: its
    conditions would count by a column they cannot read, its labels name values of one
    (2026-12-02, A4). One given in its words alone is asked of what it was read to as well
    (DocumentDefinition.read_to): they name some of its columns, or none a scope keeps from
    them. A key its rows are only counted by is none of what those words say. Where no reading
    of those words is whole, and they name no column, nothing says what they are of: they are
    given to no one kept to part of the data. Nor is one theirs whose words name a column kept
    from them, whatever was read of it: beside its structure stand the words that are no part
    of it ("usually with a fee_amt above 500")."""
    from core.knowledge.date_parts import own_name
    from core.knowledge.json_columns import field_names

    kept: ColumnsKept | None = snapshot._columns_kept
    if kept is None and snapshot._scoped:
        return False  # a view that does not say what it leaves out
    kept = kept or ColumnsKept({}, frozenset(), frozenset(), frozenset())
    if _names_kept(kept, definition):
        return False
    tables = {t.id: t for t in snapshot.tables}
    columns = {t.id: {c.name for c in t.columns} for t in snapshot.tables}
    joins = {j.id for j in snapshot.joins}
    metrics = {m.id for m in snapshot.metrics}

    def seen(table: Any, *names: Any) -> bool:
        """Its columns, a field of a JSON column and a part of a date among them: one of a
        column they may not read is none of the view."""
        if table not in columns:
            return False
        others = {own_name(tables[table], n) for n in names if n} - columns[table]
        return not others or others <= field_names(tables[table])

    if definition.calculation and (pair := definition.calculation.pair):
        # The original subject average does not itself reference the link table.
        # The document also names these keys, even for a request without grouping.
        raw = definition.calculation.held or {}
        measures = raw.get("measures")
        if (
            not isinstance(measures, list)
            or len(measures) != 1
            or not isinstance(measures[0], dict)
        ):
            return False
        value = measures[0].get("column")
        parent = next((t for t in snapshot.tables if t.id == raw.get("table")), None)
        edge = next((j for j in snapshot.joins if j.id == pair.relation), None)
        if (
            edge is None
            or parent is None
            or parent.id != edge.parent_table
            or not isinstance(value, str)
            or not (seen(parent.id, value) or value in field_names(parent))
            or edge.child_table != pair.words.table
            or edge.pairs != [(pair.words.subject_reference, pair.subject_key)]
            or not seen(edge.child_table, pair.words.subject_reference, pair.words.group_key)
            or not seen(edge.parent_table, pair.subject_key)
        ):
            return False

    s: dict[str, Any] = definition.read_to or {}
    counts = not definition.structure and s.get("aggregation") in _COUNTED
    by = None if counts and (s.get("table"), s.get("column")) in kept.keys else s.get("column")
    if s.get("table") and not seen(s["table"], by):
        return False
    held = definition.calculation.held if definition.calculation else None
    if not all(
        seen(table, None if counted and (table, column) in kept.keys else column)
        for table, column, counted in read_by(held)
    ):
        return False
    if not all(seen(c.get("table"), c.get("column")) for c in s.get("conditions") or []):
        return False
    if not all(
        seen(c.get("table"), c.get("column"), c.get("other")) for c in s.get("comparisons") or []
    ):
        return False
    for r in s.get("related_rows") or []:
        if not seen(r.get("table"), r.get("time_column")) or not all(
            seen(c.get("table"), c.get("column")) for c in r.get("conditions") or []
        ):
            return False
    if not all(seen(c.get("table"), c.get("column")) for c in s.get("code_labels") or []):
        return False
    for read in s.get("reads") or []:
        if not (
            seen(read.get("rows"))
            and seen(read.get("table"), read.get("column"))
            and all(j in joins for j in read.get("via") or [])
        ):
            return False
    if not all(seen(table, column) for table, column in definition.named):
        return False
    if definition.read_as_words and not (definition.named or definition.said_whole):
        # The document's words alone, reading no column a scope can be checked against:
        # no reader kept to part of the data is given a document's text.
        return False
    return all(m["metric"] in metrics for m in definition.members if m.get("metric"))


def scoped(
    snapshot: KnowledgeSnapshot,
    held: Sequence[DocumentDefinition],
    reads: Callable[[str], bool],
) -> tuple[KnowledgeSnapshot, list[DocumentDefinition]]:
    """A person's view and the documents' definitions they are read with (for_questions):
    of the documents they may read (`reads`, by id: firewall.DataScope.reads_document),
    whatever tables a definition is about, those alone held to one another (what another says
    of a word changes nothing they are given); of what the view holds only (within_view),
    whatever document says it; and, for one kept to some rows, naming none of the others
    (row_values.definition_kept: "2 is the Jeju store, closing in March"). The terms adopted
    from one not theirs are taken out of the view too, their words naming what it reads. What
    a definition of theirs is computed by is given them where nothing of it is taken from a
    document that is not (_as_theirs)."""
    from core.query.row_values import definitions_kept, with_documents_names

    told = _may_be_told(snapshot, held)
    ruled = {(d.document_id, d.word): _rules_as_theirs(d, reads, told) for d in adopted(snapshot)}
    snapshot = _adopted_as_theirs(snapshot, reads, told)
    asked = for_questions(
        snapshot, [_told_as_theirs(d, reads, told) for d in held if reads(d.document_id)]
    )
    for d in asked:  # A term's, as its document's definition was when it was adopted.
        if not any(d._beside):
            d._beside = ruled.get((d.document_id, d.word), d._beside)
    taken = {
        i: DocumentDefinition.model_validate(t.document_definition)
        for i, t in enumerate(snapshot.terms)
        if t.document_definition is not None
    }
    read = [
        d for d in (*asked, *taken.values()) if reads(d.document_id) and within_view(snapshot, d)
    ]
    if (view := snapshot._row_view) is not None:
        written = [t for i, t in enumerate(snapshot.terms) if i not in taken]
        # The rows not theirs are named by every document, one they may not read too: a
        # name left out here would be shown as nobody's.
        read = definitions_kept(with_documents_names(view.names, held), read, written)
    theirs = {id(d) for d in read}
    kept = [d for d in asked if id(d) in theirs]
    terms = [t for i, t in enumerate(snapshot.terms) if i not in taken or id(taken[i]) in theirs]
    if len(terms) != len(snapshot.terms):
        snapshot = snapshot.model_copy(update={"terms": terms})
    return snapshot, kept


def _may_be_told(
    view: KnowledgeSnapshot, held: Sequence[DocumentDefinition]
) -> Callable[[str], bool]:
    """Whether a rule of a document a person may read is theirs to be told beside a calculation:
    none that names a column their view leaves out, as of the words beside a structure
    (_names_kept), or another's rows (row_values.says_another). What is computed is theirs all
    the same."""
    from core.query.row_values import says_another, with_documents_names

    kept: ColumnsKept | None = view._columns_kept
    left_out = {*kept.names, *kept.fields} if kept else set()
    rows = view._row_view
    names = with_documents_names(rows.names, held) if rows is not None else None

    def told(says: str) -> bool:
        written = {m.casefold() for m in FORMULA_NAME.findall(says)}
        another = names is not None and says_another(names, says)
        return written.isdisjoint(left_out) and not another

    return told


def _as_theirs(
    d: DocumentDefinition, reads: Callable[[str], bool], told: Callable[[str], bool]
) -> DocumentDefinition:
    """`d` as a person who may read some documents is given it: computed by a rule of one kept
    from them it is computed by what that one says, which is not theirs to see, nor that there
    is such a document. It is then what its own sentence says, as before any rule was read. Of
    one read beside such a document and taken from none, what is computed alone: what stands
    beside that may be in the words of any it was read with. Of the rules it leaves to a question,
    those they may read and be told (`told`)."""
    if (read := d.calculation) is None:
        return d
    if not all(map(reads, read.stands_on)):
        return d.model_copy(update={"calculation": None})
    rules = _rules_as_theirs(d, reads, told)
    asks = [q for q in read.still_asks if told(f"{q.name}\n{q.asks}")]
    beside: dict[str, Any] = {**rules._asdict(), "still_asks": asks, "rows_told": None}
    if not all(map(reads, read.told_by)):
        asked = [q.model_copy(update={"name": "", "asks": ""}) for q in read.settled]
        beside |= {"left_out": [], "grounds": [], "read_anew": None, "settled": asked}
        beside |= {"still_asks": []}
    elif rules == RulesBeside.of(read) and asks == read.still_asks and read.rows_told is None:
        return d
    return d.model_copy(update={"calculation": read.model_copy(update=beside)})


def rules_beside(d: DocumentDefinition) -> RulesBeside:
    """The rules that what was read of a definition's calculation is told with, held or not."""
    return d._beside if d.calculation is None else RulesBeside.of(d.calculation)


def _rules_as_theirs(
    d: DocumentDefinition, reads: Callable[[str], bool], told: Callable[[str], bool]
) -> RulesBeside:
    """Of the rules of a definition's word, those that a person may read and be told: said by its
    own document, or by others that are all theirs."""
    return rules_beside(d).only(lambda rule: all(map(reads, rule.of)) and told(rule.says))


def _told_as_theirs(
    d: DocumentDefinition, reads: Callable[[str], bool], told: Callable[[str], bool]
) -> DocumentDefinition:
    """`d` as _as_theirs gives it, with the rules of its word that are theirs beside it. What is
    computed goes with a rule of a document kept from them, and its own document's rules went with
    it: they were given its sentence alone, and an answer that counted the rows its document leaves
    out was said to be by its definition (2026-12-28 review). Nobody tells them that anything else
    was in it."""
    beside, now = _rules_as_theirs(d, reads, told), _as_theirs(d, reads, told)
    if any(beside) or any(now._beside):
        now = now.model_copy() if now is d else now
        now._beside = beside
    return now


def _adopted_as_theirs(
    snapshot: KnowledgeSnapshot, reads: Callable[[str], bool], told: Callable[[str], bool]
) -> KnowledgeSnapshot:
    """The view, its terms adopted from a document each as _as_theirs gives it."""

    def theirs(t: TermKnowledge) -> TermKnowledge:
        if not (stored := t.document_definition or {}).get("calculation"):
            return t
        d = DocumentDefinition.model_validate(stored)
        if (now := _as_theirs(d, reads, told)) is d:
            return t
        kept = {key: part for key, part in stored.items() if key != "calculation"}
        if now.calculation is not None:
            kept["calculation"] = now.calculation.model_dump(mode="json")
        return t.model_copy(update={"document_definition": kept})

    terms = [theirs(t) for t in snapshot.terms]
    if all(now is t for now, t in zip(terms, snapshot.terms, strict=True)):
        return snapshot
    return snapshot.model_copy(update={"terms": terms})


# What of a document's definition that document says itself: its words, where they stand, and the
# formula it writes.
_SAID = frozenset(
    {
        "word", "meaning", "kind", "document_id", "document_name", "citations", "quotes",
        "formula", "i18n", "also_called",
    }
)  # fmt: skip


def as_shown(view: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The view of a person kept to part of the data (firewall.visible) where it is shown or told
    them, and no question of theirs is computed: each term adopted from a document with what that
    document says. What it is computed by may be taken from documents they may not read, and one
    read before those were kept does not say so: only a question holds that to what they may read
    (scoped), and nobody is shown it. The tables and columns its sentence was read as are theirs
    where they may read them all (within_view). A name in it that is a column's kept from them is
    not told (_names_told)."""
    kept: ColumnsKept | None = view._columns_kept

    def shown(t: TermKnowledge) -> TermKnowledge:
        if (stored := t.document_definition) is None:
            return t
        said = {key: part for key, part in stored.items() if key in _SAID}
        read = {key: stored[key] for key in ("structure", "named") if stored.get(key)}
        if read and _is_within(view, said | read):
            said |= read
        said = said if kept is None else _names_told(said, kept)
        return t.model_copy(update={"document_definition": said})

    if all(t.document_definition is None for t in view.terms):
        return view
    return view.model_copy(update={"terms": [shown(t) for t in view.terms]})


def _names_told(said: dict[str, Any], kept: ColumnsKept) -> dict[str, Any]:
    """A definition as it is shown, without the names in it that are a column's kept from the
    person: another name its document gives the word, in any language, and the column that a part
    it leaves out is of (LeftOut.of: what "for each site" tells apart)."""

    def theirs(names: Iterable[str]) -> list[str]:
        return [name for name in names if not kept.names_one(name)]

    told = dict(said)
    if names := told.get("also_called"):
        told["also_called"] = theirs(names)
    if forms := told.get("i18n"):
        told["i18n"] = {
            language: form | {"synonyms": theirs(names)}
            if (names := form.get("synonyms"))
            else form
            for language, form in forms.items()
        }
    if left := (told.get("structure") or {}).get("left_out"):
        told["structure"] = told["structure"] | {
            "left_out": [
                part | {"of": ""} if kept.names_one(str(part.get("of") or "")) else part
                for part in left
            ]
        }
    return told


def _is_within(view: KnowledgeSnapshot, stored: dict[str, Any]) -> bool:
    """Whether a definition as stored reads nothing kept from the view's person."""
    try:
        return within_view(view, DocumentDefinition.model_validate(stored))
    except ValueError:
        return False


def held_in_view(
    view: KnowledgeSnapshot,
    held: Sequence[DocumentDefinition],
    *,
    whole: bool,
    reads: Callable[[str], bool],
) -> tuple[KnowledgeSnapshot, list[DocumentDefinition]]:
    """A person's view and the documents' definitions a question asked in it is read
    with, of `held` (read_unread on the whole knowledge): for a person of all of the data
    (`whole`), who reads every document, those still held as the knowledge now holds their
    metrics and those adopted as terms, whose code labels and route rules still read
    (for_questions); for a person of a scope, those of the documents they may read
    (`reads`) that read what their view holds alone (scoped): one of a document kept from
    them, or reading a table or column kept from them, is no definition of theirs. One a
    metric's synonym alone kept from every question is given beside it (_beside_synonyms)."""
    view, kept = (view, for_questions(view, held)) if whole else scoped(view, held, reads)
    kept = _beside_synonyms(view, kept, whole)
    return with_names(view, kept) if whole else with_names(view, kept, _may_be_told(view, held))


def _beside_synonyms(
    view: KnowledgeSnapshot, held: Sequence[DocumentDefinition], whole: bool
) -> list[DocumentDefinition]:
    """`held`, each that no question was given for a metric that has its word as a synonym of the
    analysis's own (metric_names.by_synonym_alone) read as one of a word no metric names is: by
    its structure where that is the whole of it, else in its words. The metric stands against it
    as before: a question computing that is asked which is meant (core.query.definition_choice).
    It stays as it was where its word has another definition a question is given or a metric is,
    which it would hide in turn (definition_choice.as_stated), and for a person of a scope who
    could not be given it so (within_view)."""
    from core.knowledge.metric_names import MetricNames

    hidden = [_kept_back(d) for d in held]
    if not any(d.metrics for d, back in zip(held, hidden, strict=True) if back):
        return list(held)
    names, canon = MetricNames(view), canonical(view)
    others = {canon(d.word) for d, back in zip(held, hidden, strict=True) if not back}
    found = []
    for d, back in zip(held, hidden, strict=True):
        if back and canon(d.word) not in others and names.by_synonym_alone(d):
            told = _of_a_word_unnamed(view, d)
            d = told if whole or within_view(view, told) else d
        found.append(d)
    return found


def _kept_back(d: DocumentDefinition) -> bool:
    """Whether no question is given `d`, and nothing else stands for it: a metric that is what it
    defines, or one not told apart from it, whose answer says that a document defines the word;
    or a person's term of its word."""
    given = d.usable or d.named or d.read_as_words
    return not (given or d.equivalent or d.pending or d.terms)


def _of_a_word_unnamed(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> DocumentDefinition:
    """`d` as a question is given one of a word no metric names, the metrics it is held against
    kept beside it."""
    read = d.structure or {}
    if read.get("mapped") and (read.get("table") or read.get("code_labels")):
        return d.model_copy(update={"usable": True})
    bare = d.model_copy(update={"structure": None, "metrics": []})
    bare._read_to = _places(d.read_to)
    return formulas(snapshot, bare).model_copy(update={"metrics": d.metrics})


def _language_of(labels: Iterable[str]) -> str | None:
    """The language most of the labels are written in, none when it is not told."""
    found = Counter(lang for lang in map(label_language, labels) if lang)
    return found.most_common(1)[0][0] if found else None


class _CodeName(NamedTuple):
    """What one document calls a code: its words of it, and the name shown beside it."""

    document: str
    says: str
    shown: str


# What the documents call a code, in the order they are held.
_CodeNames = list[_CodeName]


def _names_given(
    held: Iterable[DocumentDefinition],
) -> tuple[dict[tuple[str, str], dict[str, _CodeNames]], dict[tuple[str, str, str], list[str]]]:
    """What each document calls each code of a column, by (table, column) and code; and the
    other names the documents call it by, read beside its label (so a question saying 본점
    finds 강남점's code) and shown as the label alone. Of what one document says of a code,
    the name its list of the codes gives it ("Checked out") comes before what the definition
    of a word says of its rows ("the guest has left and the bill is paid"), and either before
    the code itself said again (2026-12-24: whichever was held first was its name). Of two
    lists, one that writes the code beside its name comes before a sentence only read to be
    of it. A code its list calls by itself is shown so, what a definition says of it its
    meaning alone."""
    from core.knowledge.definition_structure import CodeLabel, says

    best: dict[tuple[str, str], dict[str, dict[str, tuple[bool, bool, bool, str]]]] = {}
    called: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    itself: set[tuple[tuple[str, str], str, str]] = set()
    for d in held:
        labels = [CodeLabel.model_validate(c) for c in d.said_whole.get("code_labels") or []]
        if not labels:
            continue
        by = d.document_name or d.document_id
        of = Counter((c.table, c.column) for c in labels)
        written = "\n".join([d.meaning, *d.items])
        for c in labels:
            place = (c.table, c.column)
            again = c.label.strip().casefold() == c.value.strip().casefold()
            if again and of[place] > 1:
                itself.add((place, c.value, by))
            names = best.setdefault(place, {}).setdefault(c.value, {})
            name = (again, of[place] == 1, not says(written, c.value), c.label)
            if by not in names or name[:3] < names[by][:3]:
                names[by] = name
            others = called[(*place, c.value)]
            others += [a for a in c.aliases if a not in others]
    given = {
        place: {
            value: [
                _CodeName(by, called_so, value if (place, value, by) in itself else called_so)
                for by, (*_, called_so) in names.items()
            ]
            for value, names in found.items()
        }
        for place, found in best.items()
    }
    return given, called


def _told_apart(names: _CodeNames) -> _CodeNames:
    """The names documents give one code, those only that say another thing than the first:
    not its words with more or fewer of them ("승인", "승인 완료"), nor another language's."""
    kept: _CodeNames = names[:1]
    for name in names[1:]:
        said = "".join(name.says.casefold().split())
        others = ["".join(n.says.casefold().split()) for n in kept]
        alike = any(said in o or o in said for o in others)
        languages = {label_language(n.says) for n in kept}
        if not alike and label_language(name.says) in {*languages, None}:
            kept.append(name)
    return kept


def _labels_of_the_concept(
    snapshot: KnowledgeSnapshot,
    given: dict[tuple[str, str], dict[str, _CodeNames]],
    called: dict[tuple[str, str, str], list[str]],
) -> None:
    """The names a document gives a concept's instances (강남점: the store whose store_id
    is 1) on every column holding that concept's key alike (a staff member's store_id, a
    rental's copy's): named for the store, not for one column of it, so a breakdown read
    through another relation (route_rules) shows them too. A column labelled already
    keeps its own."""
    alike = columns_of_one_key(snapshot)
    for place, labels in list(given.items()):
        for other in alike.get(place, ()):
            if other in given:
                continue
            given[other] = dict(labels)
            for value in labels:
                called[(*other, value)] = list(called.get((*place, value), []))


def columns_of_one_key(
    snapshot: KnowledgeSnapshot,
) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """By each column holding a concept's key, all that hold it alike: a value of one is the
    same thing in every one."""
    columns: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    of: dict[tuple[str, str], tuple[str, str]] = {}
    for concept in snapshot.concepts:
        for b in concept.bindings:
            if b.aligned and len(b.columns) == 1:
                at = (b.table, b.columns[0])
                of[at] = (concept.name, b.identity_scope)
                columns[of[at]].append(at)
    return {at: columns[key] for at, key in of.items()}


def _with_aliases(label: str, aliases: list[str]) -> str:
    return f"{label} ({', '.join(aliases)})" if aliases else label


def _shown(names: _CodeNames) -> str:
    return " / ".join(n.shown for n in names)


def _documents(found: dict[str, _CodeNames]) -> str:
    """The documents that name a column's codes, as they are said."""
    return ", ".join(dict.fromkeys(n.document for names in found.values() for n in names))


def _labels(
    found: dict[str, _CodeNames],
    called: dict[tuple[str, str, str], list[str]],
    place: tuple[str, str],
) -> dict[str, ValueLabel]:
    """The labels of a column the catalog has none of, by the documents' names of its codes."""
    labels = {}
    for value, names in found.items():
        each = names[0].says
        if len(names) > 1:
            each = " / ".join(f"{n.says} ({n.document})" for n in names)
        others = [a for a in called[(*place, value)] if a != names[0].says]
        meaning = _with_aliases(each, others)
        labels[value] = ValueLabel(meaning=meaning, display=_shown(names))
    return labels


def _fields_of(
    table: TableKnowledge, places: Iterable[tuple[str, str]]
) -> dict[str, dict[str, str]]:
    """The fields of `table`'s JSON columns among `places`, by the column holding them: each
    field's name, and the name it goes by as a column (json_columns.field_name)."""
    from core.knowledge.json_columns import field_columns

    fields = field_columns(table) if any(c.json_fields for c in table.columns) else {}
    found: dict[str, dict[str, str]] = defaultdict(dict)
    for table_id, name in places:
        if table_id == table.id and name in fields:
            source, field = fields[name]
            found[source.name][field.name] = name
    return found


def with_document_labels(snapshot: KnowledgeSnapshot, question: str = "") -> KnowledgeSnapshot:
    """The snapshot with the code labels the documents' definitions give (a structure's
    code_labels), what an answer shows beside each code, said as the document's
    (_document_labels: table.column -> document). On a column no code table or comment
    labels, the document's labels are its labels. A labelled column keeps its own (the
    catalog says which codes there are and what each is), but where they are in another
    language than the question's and the document's are in the question's, each code the
    document names is shown by the document's name with the catalog's beside it
    ("완료 (Complete)"; _labels_beside_catalog). A code two documents name apart is shown by
    both names, each said with its document to who writes the answer, and labels several
    documents gave are said as all of theirs: neither is chosen here (2026-12-24). Those of a
    JSON column's field are kept on the column for the field (_field_labels): its own column
    where the knowledge is read by its fields (json_columns.field_column), and its entry in
    the column's `json_fields` where SQL is written over them.

    Beside the labels, what those definitions say of a column by its own name (columns_told)."""
    from core.knowledge.columns_told import told_in_view
    from core.knowledge.forms import question_language

    # (A runner's knowledge may be none: a question it cannot answer.)
    if snapshot is None:
        return snapshot
    snapshot = told_in_view(snapshot)
    given, called = _names_given(snapshot._document_definitions)
    if not given:
        return snapshot
    _labels_of_the_concept(snapshot, given, called)
    apart = {
        place: {v: _told_apart(names) for v, names in found.items()}
        for place, found in given.items()
    }
    asked = question_language(question, snapshot.base_language) if question.strip() else None
    tables, said, beside = [], {}, set()
    for t in snapshot.tables:
        columns, changed = [], False
        fields = _fields_of(t, apart)
        for col in t.columns:
            if of_fields := fields.get(col.name):
                col = col.model_copy()
                col._field_labels = dict(col._field_labels)
                for field, name in of_fields.items():
                    place = (t.id, name)
                    col._field_labels[field] = _labels(apart[place], called, place)
                    said[f"{t.id}.{name}"] = _documents(apart[place])
                changed = True
            place = (t.id, col.name)
            key = f"{t.id}.{col.name}"
            if place not in apart:
                columns.append(col)
                continue
            named = {v: _shown(names) for v, names in apart[place].items()}
            document = _documents(apart[place])
            own = col.value_labels
            if not own:
                labels = _labels(apart[place], called, place)
                col = col.model_copy(update={"value_labels": labels})
                said[key], changed = document, True
            elif (
                asked is not None
                and (shown := {v: named[v] for v in own if v in named})
                and _language_of(shown.values()) == asked
                and _language_of(x.display or x.meaning for x in own.values()) not in {asked, None}
            ):
                labels = {
                    v: label.model_copy(
                        update={"display": f"{shown[v]} ({label.display or label.meaning})"}
                    )
                    if v in shown
                    else label
                    for v, label in own.items()
                }
                col = col.model_copy(update={"value_labels": labels})
                said[key], changed = document, True
                beside.add(key)
            columns.append(col)
        tables.append(t.model_copy(update={"columns": columns}) if changed else t)
    if not said:
        return snapshot
    labelled = snapshot.model_copy(update={"tables": tables})
    labelled._document_labels = said
    labelled._labels_beside_catalog = frozenset(beside)
    return labelled


def rebased(definition: DocumentDefinition) -> DocumentDefinition:
    """`definition` with its forms for the words it holds now: a form's label (the word in
    that language) kept only while it was written for the same word, its meaning while for
    the same meaning (a rule's word, read from its structure, has none prepared: its label
    is left out). Every form then digests the definition's own words."""
    from core.knowledge.forms import basis

    now = basis(definition.word, definition.meaning, ())
    kept = {}
    for lang, form in definition.i18n.items():
        if form.basis == now:
            kept[lang] = form
        elif form.basis == basis("", definition.meaning, ()) and form.description:
            kept[lang] = form.model_copy(update={"label": "", "basis": now})
    return definition if kept == definition.i18n else definition.model_copy(update={"i18n": kept})
