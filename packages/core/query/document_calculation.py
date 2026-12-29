"""A calculation a document defines, read onto the catalog once, before any question asks for
it, into the structures a QuerySpec computes with, and held to the document's words by code.

Beside core.query.document_held, which reads a formula written in names, numbers and
+ - * / on one table with no model: of the 124 formulas a public benchmark's glossaries
write it holds 22 (2026-12-23). The others write a limit ("capped at 1.0"), values read as
numbers ("Low = 1"), an absolute value, a choice by conditions, a maximum or an average
over rows, columns of two tables: each of which a QuerySpec computes already. What was
missing is the words written in its fields before a question asks, so that the question's
writer refers to the calculation by id and never writes it out.

Nor is it figures alone that are computed. A document says which rows a word means by the
figures it defines ("a risky one is of a wear score above 2 or late twice"), and names the
classes a number falls in ("below 3 is poor, 3 to 6 fair"): what
core.knowledge.definition_structure cannot hold of them (another definition's figure, one of
several conditions that is enough, more than one class) is read here too. Of 403 definitions
of a public benchmark 104 of the 131 conditions and 52 of the 54 lists of classes were
computed by nothing (2026-12-25).

A figure's own sentence is seldom all that says how it is computed: which rows count, what a
missing value is taken for, that a second scan moves nothing stand elsewhere in the document,
and what its codes mean in a table of them (of 27 definitions of six businesses, one was
computed by its own sentence: 2026-12-24). The rules that bear on it are given with it
(core.documents.definition_rules), those of another document that says its word among them (a
memo's "from April a repair no longer lowers it"), and the catalog with the names the documents
give its codes. A word its document says in several places is one definition, given in all of
its statements (core.knowledge.document_definitions.together): of 58 statements of a figure
in the same six, 27 were given to no model because their document says the word again.

The model writes, and code decides (`read`). It is given the document's words, the other
definitions they name, the rules and the catalog, never a question, and writes the calculation
as SQL expressions, which code reads into a spec's structures (core.query.written_sql): what is
no SQL over the catalog is told back, and an operation no spec computes is what the definition
lacks, whatever the model thinks of it. What it wrote is kept only where:

- the clause that says how the number is made, which rows are meant, or what the column that
  holds it measures, is quoted of the words it is written by, and is none that it leaves out:
  of words that only say what a thing is, or tell it from another figure, the readers wrote a
  count of the nearest table's rows, all three alike (2026-12-26). A formula written is that
  clause, and so are the names of its classes (`_how_said`). Rows told by no more than that
  something is recorded of them ("a changed belt is one with the day of its change") are held
  where every reading says the clause tells rows by it, and not what a value is (`_filled`);
- every rule given is answered, by its number: carried out by the calculation, the question's
  to say (its period, its groups, how it is shown), or of no effect on the number; one that has
  an effect and is not written leaves the definition its words (`_unanswered`, `_unwritten`),
  unless what says so has written a calculation all the same that holds to the words of that
  rule too, and two other readings write one (`_but_for_its_word`).
  So is every statement of a word said in several, and what is below is asked of the words of
  them all; two against each other are its owner's to settle, both shown (`_apart`). Of one that
  is so of the word whatever is asked (rows never counted, what the word is), said to be the
  question's all the same, a reading is asked once: a question says no such thing (`_always_left`);
- every number it writes is one the words write, or a rule it carries out, and every number the
  words write is in it or in a clause it quotes exactly as no part of the calculation
  (`_numbers`); where code reads the written formula itself, both compute one value (`_formula`).
  Of one written in letters ("twelve") it quotes the letters, with what they come to: they
  stand in the words (`_in_letters`), and two readings take them for one number (`_one_number`).
  So it does of a unit the column is not kept in, with how many of the column's own that is: the
  "20kHz" of a column of hertz is 20000 there (`_in_another_unit`). The "80%" of a column the
  catalog keeps in % is 80, and no part of a whole (`_off_its_unit`). A 0 written for the rows a
  figure says nothing of is none of its: such a row has no number (`_with_no_zero_unsaid`). What
  a rule that defines another word alone says is that word's (`_of_another`), but for a number
  that only turns what is read, as a unit does, which is asked of once;
- every column and table the written formula names is read by it, a key aside: a key is the
  group the words compute it for, which is the question's to say (`_names`);
- every value it reads as a number, or keeps rows by, is one the words write (a day, however
  they write it), or a code the documents name with the words quoted that mean it (`_values`),
  which are not the name of another code of the column (`_quoted_of_another`);
  and a rule said to be carried out that names a code is one it reads that code's column for
  (`_uncounted`), and so is what the definition's own sentence says of one (`_own_uncounted`).
  That is asked of a reading once: a code's name may be a common word, said in passing. So is
  a rule that tells a step of the computing, a unit among them, and is said to be carried out
  where none of the numbers it writes is in the calculation (`_numbers_unread`);
- a day from which on the words say rows are counted so, with nothing said of those before it,
  is one they write, told by a date the catalog holds of those rows, and no condition of the
  calculation is on it (`_from_day`): it stands beside what is computed (HeldDefinition.since).
  Of what the many rows of each thing come to it is left open, by two readings of three: the
  day a page was changed on is a note, and one of them may take it for such a day;
- every logarithm it takes is to a base the words write; where they write none, which one it
  is is asked of once (`_bases_unsaid`);
- every class it puts rows in is called what the words call it (`_called`);
- the compiler computes it on the catalog (`unbound`), through relations the words leave no
  choice of: of several, which one is its owner's to say (`_relations`). Of several that have
  reached one row so far (core.query.plan.same_rows) it holds the one the words tell, by those
  it quotes of them, and where they tell none it names none (`_told_through`): the day they
  part, the first still counts what the document says, and which is meant is asked of the second.
  Asked which is meant between relations that all reach one row, it is held with the question
  beside it (`_but_for_relations`), and stands while they do;
- a number of each thing by itself, made of its many rows ("hot when its average heat is over
  80"), is gathered by the column of the thing the words give it to, and by no other that the
  same rows are of (core.query.document_things). Where the words tell the thing anew each month,
  it is by the rows of that month alone, told by the date of theirs that the words name, and which
  month is meant is the question's to say (`_told_anew`): a reading that holds a thing to a number
  and says nothing of it is asked once;
- how a thing stood on a day ("boarded up on the first night of winter") is read of no table that
  keeps only how each stands now (`_on_a_day`): the definition stays its words;
- a second reading, made with no sight of the first, computes the same (core.query.
  same_figures). Two readings can be wrong alike, so this is asked last, never alone. A share
  of its whole that one of them tells in hundreds is one thing (`_one_share`). Where one of the
  two does not hold to the words, or they part, a third is made: two of three that compute one
  thing are held, and none where all part (`read`).

Words or numbers misread are told to the model once, to write again. What the words leave
open is not: the model says what is missing and the question its owner would have to answer
(ReadCalculation.lacks), and the definition stays its words, as before. Of classes, those the
words give a limit are held beside one they give none, which stays a question for whoever needs
its rows (core.query.open_classes), where the words leave no doubt which rows are theirs
(`_told_beside`, `_of_none`); a class one reading gives a limit and another gives none has none.

What was read is kept with the definition (DocumentDefinition.calculation) and given to a
question only as it still stands (`as_read`): the knowledge a question reads binds it, its
document says of its word what it said then, in the same statements, every other definition
whose calculation stands in it does too and is what it takes that word for (`takes_otherwise`),
no other document says its words but those it was read with the rules of, each still in that
analysis, and none defines its word that was read to nothing held, or to another figure
(`read_otherwise`), and is so still (`_is_otherwise`). A word of its that two documents define is
one definition where each was read to one thing by itself, and as long as they are
(`each_as_one`).
"""

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Context, Decimal
from functools import lru_cache
from itertools import pairwise, permutations
from types import MappingProxyType
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from core.bedrock import EXPLORING_ANSWER_TOKENS
from core.documents.definition_rules import LimitSaid, Rule, limits_said
from core.knowledge.codes_told import places_read, places_told
from core.knowledge.date_parts import PARTS, split, with_parts
from core.knowledge.days import day_of
from core.knowledge.definition_structure import _counts_rows, catalog_names
from core.knowledge.document_definitions import (
    OF_ANOTHER,
    CalculationLack,
    DocumentDefinition,
    PairWords,
    ReadCalculation,
    SettledRelation,
    Wrote,
    analysis_of,
    defining,
    figured,
    formulas_written,
    together,
)
from core.knowledge.identifiers import canonical_tables, written_ids
from core.knowledge.json_columns import field_columns, with_field_columns
from core.knowledge.model import MODEL, ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.written_formula import Node, arithmetic_of, checked, numbers_of
from core.knowledge.written_scales import swapped
from core.prompts import text
from core.query import asked_relations, document_dates, document_one_row
from core.query.context import converse_within
from core.query.document_days import State, added_up, days_of
from core.query.document_held import document_id
from core.query.document_names import OtherName, names_found, well_formed
from core.query.document_names import letters as _letters
from core.query.document_one_row import OneRowSaid, told_by_columns
from core.query.document_ratios import (
    hundredfold,
    in_hundreds,
    last_a_hundredfold,
    made_of,
    number_over_itself,
    of_tables,
    over_another,
    over_itself,
    share_of_its_whole,
)
from core.query.document_statements import folded, written
from core.query.document_things import (
    Anew,
    Gathered,
    Words,
    by_all,
    come_to,
    gathered,
    in_place,
    of_the_row,
    one_thing,
    rows_alike,
    told_by_figures,
    told_by_name,
    told_by_numbers,
)
from core.query.held import HeldDefinition, OpenClass, Since
from core.query.in_force import only_from
from core.query.log_base import computed_bases, unbased_log, written_bases
from core.query.plan.expression import exact
from core.query.plan.held import _walk, literals, own_numbers, said_numbers, written_numbers
from core.query.prompt_knowledge import description_shown, documents_say, source_says
from core.query.same_figures import (
    Dates,
    classes_alike,
    conditions_alike,
    dates_of,
    digits_lost,
    figures_alike,
    measures_alike,
    one_name,
)
from core.query.spec import (
    CASE_BRANCHES,
    SPREADS,
    Case,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    LabelBranch,
    Labels,
    Mapped,
    Measure,
    Moment,
    NumbersCompared,
    OneRow,
    QuerySpec,
    condition_columns,
    things_asked,
)
from core.query.text_figures import numbers as figures_said
from core.query.tooluse import decoded
from core.query.written_sql import (
    OVER,
    Each,
    Limit,
    NotComputed,
    NotRead,
    Reader,
    Through,
    any_or_none,
    of_their_parts,
    told_as,
    yes_or_no,
)
from core.untrusted import BLOCK

# ======================================================================================
# What a question is given of it
# ======================================================================================


def says(d: DocumentDefinition) -> str:
    """The digest of what a definition says of its word: its meaning and its formula; of one
    its document says in several statements, of all of them."""
    if len(d.parts) > 1:
        return said_by(d.parts)
    said = " ".join(f"{d.meaning}\n{d.formula}".split())
    return hashlib.sha256(said.encode()).hexdigest()[:16]


def said_by(stated: Iterable[DocumentDefinition]) -> str:
    """The digest of what statements of one word say together, in any order: of one, or of
    one said again, its own."""
    each = sorted({says(d) for d in stated})
    return each[0] if len(each) == 1 else hashlib.sha256("|".join(each).encode()).hexdigest()[:16]


def one_word(a: DocumentDefinition, b: DocumentDefinition) -> bool:
    """Two statements of one word in one document: a calculation of either has one id."""
    return a.document_id == b.document_id and same_word(a, b)


def same_word(a: DocumentDefinition, b: DocumentDefinition) -> bool:
    return a.word.strip().casefold() == b.word.strip().casefold()


def read_otherwise(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    result: ReadCalculation,
    others: Iterable[DocumentDefinition],
) -> list[str]:
    """The other documents whose own reading of the word of `d` holds nothing, or another
    figure than `result`, the same one by another relation among them. Both were read with the
    rules of both: what one could not be computed by, or is computed otherwise by, the other is
    no surer of. One not read yet, or whose words compute nothing, says nothing against it; nor
    does a rule of another document for the rows it puts in the word's class, which defines no
    word (by_rule)."""
    found: list[str] = []
    for o in others:
        read_ = o.calculation
        if o.document_id == d.document_id or o.document_id in found or not same_word(o, d):
            continue
        if o.by_rule:
            continue
        if read_ is None or read_.why == "read_together":
            continue
        if read_.held is None or not _one_figure(view, result.held, read_.held):
            found.append(o.document_id)
    return found


def _one_figure(view: KnowledgeSnapshot, a: Any, b: Any) -> bool:
    """Whether two documents' calculations, as stored, compute one thing by the same relations:
    `alike` tells what is computed of the rows, not by which relation they are reached. Of one in
    a form this release does not know nothing is known."""
    try:
        one, other = (HeldDefinition.model_validate(x) for x in (a, b))
    except ValidationError:
        return False
    return alike(view, one, other) and one_relation(view, _rooted(one), _rooted(other))


@lru_cache(maxsize=256)
def _told_of(_digest: str) -> list[bool]:
    """Where what is told of two calculations once is kept (_one_by_now)."""
    return []


def _one_by_now(view: KnowledgeSnapshot, a: Any, b: Any) -> bool:
    """`_one_figure`, told once for all it is told from: a question reads its words several times
    over, each time on a copy of the same knowledge, and telling it computes both on rows
    (0.1 s)."""
    told_from = view.model_dump_json(exclude={"terms"}) + json.dumps([a, b], default=str)
    kept = _told_of(hashlib.blake2b(told_from.encode(), digest_size=20).hexdigest())
    if not kept:
        kept.append(_one_figure(view, a, b))
    return kept[0]


def _is_otherwise(
    view: KnowledgeSnapshot, d: DocumentDefinition, others: Iterable[DocumentDefinition]
) -> bool:
    """Whether a document that was found to read the word of `d` otherwise (`read_otherwise`)
    does so still. That is told once, as `d` is read; the other may be read again after it, with
    what `d` says beside it, and come to the same: the two are one then, and what `d` keeps of it
    is no longer so (2026-12-29: a handbook's figure and a memo's of it, one to the last number,
    and a question by its name was given neither). One that holds nothing by now took nothing
    back."""
    if d.calculation is None or not d.calculation.otherwise:
        return False
    of: dict[str, list[Any]] = {}
    for o in others:
        if o.document_id in d.calculation.otherwise and same_word(o, d) and not o.by_rule:
            its, read_ = of.setdefault(o.document_id, []), o.calculation
            if read_ is None or read_.why != "read_together":
                its.append(read_.held if read_ is not None else None)
    held = d.calculation.held
    return not all(
        its and all(x and _one_by_now(view, held, x) for x in its) for its in of.values()
    )


def as_read(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, others: Sequence[DocumentDefinition]
) -> HeldDefinition | None:
    """`d`'s calculation as it was read, where it stands on `snapshot` (module doc); None
    where it was not read, or no longer stands."""
    if d.calculation is None or d.calculation.held is None:
        return None
    try:
        held = HeldDefinition.model_validate(d.calculation.held)
    except ValidationError:
        return None
    if held.id != document_id(d.document_id, d.word) or not held.whole:
        return None
    # Another document defines the word and is read otherwise: theirs is to settle first.
    if _is_otherwise(snapshot, d, others):
        return None
    pinned = {w: said for w, said in d.calculation.written_with.items() if w != OF_ANOTHER}
    # What its document says of its word now, in every statement of it: read of one, it
    # stands while that is the only one, and of several, while they are those.
    read_of = pinned.pop(held.id, None) or says(d.parts[0])
    if said_by([*d.parts, *(o for o in others if one_word(o, d))]) != read_of:
        return None
    stated: dict[str, list[DocumentDefinition]] = {word: [] for word in pinned}
    for o in others:
        if o.word in stated:
            stated[o.word].append(o)
    now = {word: defining(of) for word, of in stated.items()}
    if any(not now[word] or said_by(now[word]) != said for word, said in pinned.items()):
        return None
    if any(_read_apart(of, snapshot) for of in now.values()):
        return None
    # What its document works out in numbers otherwise than it rules is open, and what is made
    # of it.
    if any(o.example_apart for of in (d.parts, *now.values()) for o in of):
        return None
    # What its document counts from a day on, whatever is made of it is counted from that day too.
    since = [None, held.since.rows] if held.since is not None else [None]
    if any(_rows_since(o.calculation) not in since for of in now.values() for o in of):
        return None
    if any(
        takes_otherwise(snapshot, d.calculation, o.calculation) for of in now.values() for o in of
    ):
        return None
    # Read with the rules of these documents, each in this analysis: one that says its words
    # and is none of them, or is analysed again since, may count it otherwise.
    told = [*pinned, *d.calculation.of_words]
    if (read_in := d.calculation.rules_of) and any(
        o.document_id not in read_in or analysis_of(o) not in (None, read_in[o.document_id])
        for o in told_by(snapshot, d, told, others)
    ):
        return None
    # Nor where another document says since what a code it reads is, or a table's rows.
    if read_in and d.calculation.of_codes is not None:
        reads = {*places_read(d.calculation.held)}
        if any(o.document_id not in read_in and places_told(o) & reads for o in others):
            return None
    # Relations it was asked to choose between lead to one row no longer: which is meant is open.
    if d.calculation.settled and not asked_relations.stand(
        snapshot, d.calculation.settled, _read_by(snapshot, held)
    ):
        return None
    return held if unbound(snapshot, held) is None else None


def told_by(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    built_on: Collection[str],
    others: Sequence[DocumentDefinition],
) -> list[DocumentDefinition]:
    """The definitions of other documents that say the word of `d`, or one it is built on:
    what those documents rule of it may change how it is computed."""
    from core.query.definition_choice import definitions_said

    said = definitions_said(snapshot, [d.word, *built_on])
    return [
        o
        for o in others
        if o.document_id != d.document_id
        and (o.word in built_on or said(f"{o.word}\n{quoted_words(o)}"))
    ]


# Of the numbers of many rows, the most (or the least) and how it is compared where one row
# compared so says the same of it: there is one above exactly where the most of them is.
_ONE_SAYS = {"max": (">", ">="), "min": ("<", "<=")}


def takes_otherwise(
    snapshot: KnowledgeSnapshot, read: ReadCalculation, of: ReadCalculation | None
) -> bool:
    """Whether what was `read` takes a word it is made of for something else than what that word,
    read by itself (`of`), is: one row's for a number over many (`taken_of_one`), or every row's
    where one of each thing's several rows counts (document_one_row.misses)."""
    if of is None or of.held is None:
        return False
    try:
        held, other = (HeldDefinition.model_validate(x.held) for x in (read, of))
    except ValidationError:
        return False
    if taken_of_one(held, other):
        return True
    if not any(isinstance(m, OneRow) for _, m in _walk(other)):
        return False
    days = dates_of(with_field_columns(snapshot), held, other)
    return document_one_row.misses(held, other, days)


def taken_of_one(held: HeldDefinition, made: HeldDefinition) -> bool:
    """Whether `held`, of one row, takes of that row the number another word makes of many: "a
    patient of a support score of 5 or more", the score the average of the patient's
    assessments, read as the assessments of 5 or more. A calculation of one row writes no
    number over many, so a reading leaves the average out, and both readings alike. That word
    was read by itself (`made`), and says what it is; not where it is no such number (a count
    reads no column)."""
    if made.kind != "measures" or held.measures:
        return False
    measures = made.measures if made.over is None else made.over.measures
    numbers = [
        {(m.table, m.column)} if m.expression is None else {*_read_columns(m.expression)}
        for m in measures
        if m.aggregation not in (None, "count", "count_distinct")
    ]
    parts = [x for x in (held.figure, held.condition, held.labels) if x is not None]
    read_ = {column for part in parts for column in _read_columns(part)}
    if not numbers or not all(number and number <= read_ for number in numbers):
        return False
    one = made.measures[0].aggregation if len(made.measures) == 1 and made.over is None else None
    signs = _ONE_SAYS.get(one or "")
    return signs is None or held.condition is None or not _so(held.condition, numbers[0], signs)


def takes_as_held(snapshot: KnowledgeSnapshot, read: ReadCalculation, of: ReadCalculation) -> bool:
    """Whether what was `read` is made of what another word was read to by itself (`of`), just as
    that is held: the same number of many rows among those it is made of, the same rows kept, the
    same number of a row. One computed over again another way leaves open which is meant. Rows
    that all of its numbers leave out are of the word itself (_own_rows)."""
    try:
        held, other = (HeldDefinition.model_validate(x.held) for x in (read, of))
    except ValidationError:
        return False
    days = dates_of(with_field_columns(snapshot), held, other)
    if other.measures and other.over is None:
        own = _own_rows(held, other)
        of_those = [
            m if m.table is None else m.model_copy(update={"filters": [*m.filters, *own]})
            for m in other.measures
        ]
        return any(measures_alike(m, of_those, days) for m in _of_many_rows(held))
    if other.figure is not None:
        made = (x for part in held.each_part() for _, x in _walk(part))
        return any(isinstance(x, Expression) and figures_alike(x, other.figure, days) for x in made)
    if other.of_things() or other.over is not None:
        return alike(snapshot, held, other)
    kept = [other.condition] if other.condition is not None else []
    if other.labels is not None:
        whens = [b.when for b in other.labels.branches]
        kept = [*whens, ConditionTree(none_of=whens)]  # the class of all the rest is one of them
    return any(_keeps(held, c, days) for c in kept)


def _own_rows(held: HeldDefinition, other: HeldDefinition) -> list[Condition | ConditionTree]:
    """What a calculation keeps each of its numbers of many rows to: the hours a day shift works
    take the breaks off, themselves counted of every shift, of the day's alone. Of one number
    alone, what `other` says nothing of: the rest is how that itself is counted."""
    first, *more = [m.filters for m in held.measures if m.table is not None] or [[]]
    if more:
        return [c for c in first if all(c in filters for filters in more)]
    said = {at for m in other.measures for c in m.filters for at in condition_columns(c)}
    return [c for c in first if said.isdisjoint(condition_columns(c))]


def _of_many_rows(held: HeldDefinition) -> Iterator[list[Measure]]:
    """The numbers of many rows a calculation is made of, each the last of its measures: its own
    and what their formulas put together, those of each thing, and what the rows its things are
    held to come to."""
    for made in (held.measures, held.over.measures if held.over is not None else []):
        for n, m in enumerate(made):
            yield made[: n + 1]
            for _, part in _walk(m.derive) if m.derive is not None else ():
                if isinstance(part, FigureFormula) and part.op is not None and part.reads():
                    of = Derived(op="formula", of=part.reads()[0], formula=part)
                    yield [*made[:n], m.model_copy(update={"derive": of})]
    for rows in held.of_things():
        if rows.having is not None:
            made = come_to(rows.table, rows.having)
            yield [
                m
                if m.table is None
                else m.model_copy(update={"filters": [*rows.filters, *m.filters]})
                for m in made
            ]


def _keeps(held: HeldDefinition, c: Condition | ConditionTree, days: Set[tuple[str, str]]) -> bool:
    """Whether some rows a calculation counts are kept by `c`, or are the rest of those `c` keeps
    (_leave_out, _among_others), by what is said of the columns `c` reads: beside it others may
    keep fewer of them."""
    read = {*condition_columns(c)}
    beside: list[Sequence[Condition | ConditionTree]] = [
        m.filters for part in held.each_part() for _, m in _walk(part) if isinstance(m, Measure)
    ]
    for rows in held.of_things():
        beside += [rows.filters, *(m.filters for m in come_to(rows.table, rows.having))]
    whens = [b.when for b in held.labels.branches] if held.labels is not None else []
    beside += [[x] for x in (held.condition, *whens) if x is not None]
    for each in (said for x in beside for said in _said_together(x)):
        of_those = [x for x in each if read.issuperset(condition_columns(x))]
        if not of_those:
            continue
        if (
            conditions_alike(ConditionTree(all_of=of_those), c, days)
            or _leave_out(of_those, c, days)
            or _among_others(of_those, c, days)
        ):
            return True
    return False


def _said_together(
    said: Sequence[Condition | ConditionTree],
) -> Iterator[Sequence[Condition | ConditionTree]]:
    """What is said of a row all at once, and so in each part of it: a belt is left out where it is
    worn and before May. Of what a row may be any of, a list of values too, each is what the
    others are not."""
    yield said
    for x in said:
        if isinstance(x, Condition):
            if x.op in ("in", "not in") and isinstance(x.value, list):
                each = [x.model_copy(update={"op": "=", "value": value}) for value in x.value]
                yield [ConditionTree(none_of=[one]) for one in each]
            continue
        if x.all_of:
            yield from _said_together(x.all_of)
        for either in (x.any_of, x.none_of):
            if either:
                yield [ConditionTree(none_of=[one]) for one in either]
            for one in either:
                yield from _said_together([one])


def _among_others(
    kept: Sequence[Condition | ConditionTree],
    c: Condition | ConditionTree,
    days: Set[tuple[str, str]],
) -> bool:
    """Whether those `kept` leave out are the rows `c` keeps and others: worn belts, and those on
    trial. A limit that leaves out part of what `c` keeps is another."""
    out = [ConditionTree(none_of=[x]) for x in kept]
    its = [x for x in out if conditions_alike(ConditionTree(all_of=[x, c]), x, days)]
    return bool(its) and conditions_alike(ConditionTree(any_of=its), c, days)


def _leave_out(
    kept: Sequence[Condition | ConditionTree],
    c: Condition | ConditionTree,
    days: Set[tuple[str, str]],
) -> bool:
    """Whether `kept` are the rows `c` leaves out: a sound belt is any that is not worn, and takes
    what a worn one is just as that is held (2026-12-29: nine readings of such a word wrote so,
    all alike, and were put aside for it). What `c` says besides of the rows of both, the belts
    in use alone, is said of these as it is."""
    said = c.all_of if isinstance(c, ConditionTree) and c.all_of else [c]
    own = [x for x in said if not any(conditions_alike(x, y, days) for y in kept)]
    if not own:
        return False
    both = [x for x in said if not any(x is y for y in own)]
    rest = ConditionTree(none_of=[ConditionTree(all_of=own)])
    return conditions_alike(
        ConditionTree(all_of=[*kept]), ConditionTree(all_of=[*both, rest]), days
    )


def _so(c: Condition | ConditionTree, number: Set[Any], signs: Collection[str]) -> bool:
    """Whether a condition compares `number` with a value by one of `signs` alone, wherever it
    reads it."""
    if number.isdisjoint(_read_columns(c)):
        return True
    if isinstance(c, Condition):
        return c.op in signs
    if c.compared is not None:
        return c.compared.op in signs and c.compared.other is None
    return not c.none_of and bool(c.items) and all(_so(x, number, signs) for x in c.items)


def unbound(snapshot: KnowledgeSnapshot, held: HeldDefinition) -> tuple[str, str] | None:
    """Why the compiler does not compute `held` on `snapshot` (its code and its words), or
    None: every column there and of its kind, every mapped value one its column holds,
    every table reached as the figure reads it."""
    from core.query.plan import PlanRefusal, compile_plan

    view = with_field_columns(snapshot)
    try:
        compile_plan(view, alone(held))
    except PlanRefusal as refused:
        return refused.code, _of_each_or_of_one(view, held, refused.params) or refused.text
    except (StopIteration, KeyError) as missing:
        return f"missing.{type(missing).__name__}", ""
    return None


def _of_each_or_of_one(
    view: KnowledgeSnapshot, held: HeldDefinition, told: Mapping[str, Any]
) -> str:
    """What is wrong with a value taken of the last row, or the first, where several things have
    one on the same day (`measure.by_shared`), in the SQL a definition is read into: the
    compiler's own words are of the parts of a question. Nothing of any other refusal."""
    by, whom = told.get("by"), str(told.get("whom", "")).split(", ")
    of = next((m for m in held.measures if m.by is not None and m.by == by), None)
    if of is None or not whom[0]:
        return ""
    name = next(t.name for t in view.tables if t.id == of.table)
    picked = "MAX_BY" if of.aggregation == "last" else "MIN_BY"
    one = f"{picked}({name}.{of.column}, {name}.{by})"
    each = " and ".join(whom)
    said = f"each {each} has a row of its own on one {by}, and {one} is of one of them"
    if len(whom) > 1:
        return f"{said}. EACH tells things apart by one column: all of them are not computed"
    each = f"EACH({name}.{whom[0]}, {one})"
    return (
        f"{said}. The value of each is {each}, and of all of them together an aggregate of that, "
        f"as the words put them together: SUM({each}) for their total"
    )


def alone(held: HeldDefinition) -> QuerySpec:
    """A spec of `held` and nothing else: its measures (over the query of each thing they are
    made of), or a figure averaged, a condition's rows counted and the rows of each class
    counted on its table. Of one told anew of each month the rows it is told by, month by month:
    none of them says which it is of the thing's own row."""
    dimensions = []
    table = held.table
    if held.anew is not None:
        of_one = next(r for r in held.of_things() if r.date is not None)
        table, day = of_one.table, of_one.date or ""
        dimensions = [Dimension(table=table, column=day, time_grain=held.anew, label=held.anew)]
    if held.kind == "measures":
        measures = held.measures
    elif held.labels is not None:
        dimensions.append(Dimension(table=table, label=held.term, labels=held.labels))
        measures = [Measure(aggregation="count", table=table, label="n")]
    elif held.kind == "figure":
        measures = [
            Measure(aggregation="avg", table=held.table, expression=held.figure, label=held.term)
        ]
    else:
        kept = [held.condition] if held.condition is not None else []
        measures = [
            Measure(
                aggregation="count",
                table=table,
                filters=kept,
                rows_in=held.rows_in,
                label=held.term,
            )
        ]
    return QuerySpec(answerable=True, measures=measures, dimensions=dimensions, over=held.over)


# ======================================================================================
# What the model writes
# ======================================================================================


class LeftOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(description="the clause, copied exactly from the words")
    why: Literal["how_a_result_is_read", "example", "range_of_a_value", "part_of_a_name", "note"]


class RuleUse(BaseModel):
    """What the calculation does with one of the rules given."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="the number of the rule")
    use: Literal["computed", "asked", "unchanged", "unwritten"] = Field(
        description="computed: the calculation does what it says. asked: the question's to say "
        "(the period or group a row is in, which groups are shown and how). unchanged: the "
        "number is the same without it. unwritten: it changes the number and is not written"
    )


class StatementUse(BaseModel):
    """What the calculation does with one of the statements that define the word together."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="the number of the statement in `definition`")
    use: Literal["computed", "asked", "unchanged", "unwritten", "against"] = Field(
        description="as of a rule; unchanged too of one that says the same again or works an "
        "example. against: for the same thing it gives another number, another condition or "
        "another way than the statement `of`"
    )
    of: int | None = Field(default=None, description="of against: the number of that other one")
    asks: str = Field(
        default="",
        description="of against: the question its owner would have to answer, in the language "
        "of the words",
    )


class NumberSaid(BaseModel):
    """A number the words write in letters, and what it comes to."""

    model_config = ConfigDict(extra="forbid")

    words: str = Field(description="the letters that write it and no more, copied exactly")
    value: float = Field(description="the number they come to; a share as the part it is")


class CodeSaid(BaseModel):
    """A code of the catalog, and the words that mean it."""

    model_config = ConfigDict(extra="forbid")

    table: str
    column: str
    value: str = Field(description="the code, as the column holds it")
    words: str = Field(description="the words that mean it, copied exactly")


class FromDay(BaseModel):
    """From which day on the words count rows as they say, told by a date of those rows."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(description="the clause that says it, copied exactly from the words")
    day: str = Field(description="that day, YYYY-MM-DD; of a month said alone, its first")
    column: str = Field(description="the date of those rows the clause tells, table.column")


class Written(BaseModel):
    """One aggregate the words name, or a figure made of those before it."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(description="the name the words give that number")
    sql: str = Field(
        description="one aggregate over one table, SUM(table.column) FILTER (WHERE ...); or a "
        'figure made of those before it, each by its label in double quotes: "Repairs" / "Machines"'
    )


class Class(BaseModel):
    """One of the classes the words put rows in."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="what the words call it, copied exactly")
    condition: str | None = Field(
        default=None,
        description="its rows, one SQL condition; omitted only for the class the words make all "
        "the other rows, which stands last",
    )
    rest: str | None = Field(
        default=None,
        description="of that one alone: the words that make it all the others, copied exactly",
    )
    typical: str | None = Field(
        default=None,
        description="of a class the words give no limit, in place of its condition: the clause "
        "that gives a value it is about or one of those it has, copied exactly",
    )
    asks: str = Field(
        default="",
        description="of a class with `typical`: the question its owner would have to answer to "
        "give it a limit, in the language of the words",
    )

    @property
    def unset(self) -> bool:
        """Whether the words name it and give it no limit: a value it is about is none, and a
        condition written of it all the same is no one's."""
        return bool((self.typical or "").strip())


class ToldAnew(BaseModel):
    """That the words tell what EACH tells of a thing anew, by its rows of one month alone."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(description="the clause that says so, copied exactly from the words")
    each: Literal["day", "week", "month", "quarter", "year"]
    dates: list[str] = Field(
        description="for each table whose rows EACH gathers, its date that says which month (or "
        "day, week) a row is of, table.column"
    )


class Record(BaseModel):
    """One reading of a definition as the model writes it (`record_calculation`)."""

    model_config = ConfigDict(extra="forbid")

    # First, so that what the words say is looked for before anything is made of them.
    says_how: str | None = Field(
        default=None,
        description="the clause that says how the number is made, which rows are meant, or what "
        "the column that holds it measures, copied exactly from the definition, one of `others` "
        "or a rule carried out. Omitted of a definition that writes a formula, of classes, and "
        "where no words say it: kind is none",
    )
    kind: Literal["figure", "condition", "classes", "measures", "none"]
    # Before the SQL, which is written of that row alone.
    one_row: OneRowSaid | None = Field(
        default=None,
        description="only where the words say that of the several rows of one thing one counts, "
        "the last or the first of them or one of those written twice: which. All else is written "
        "as if the table held that row alone",
    )
    # So with these: what is written is of the rows of one month, or of now.
    anew: ToldAnew | None = Field(
        default=None,
        description="only of a condition or of classes told by EACH, where the words tell them of "
        "a thing anew for each month (or day, week, quarter, year), by its rows of that one alone: "
        "`a hut is lively each month by that month's stays`. All else is written as if the tables "
        "held one such month; which one is the question's to say",
    )
    on_a_day: str | None = Field(
        default=None,
        description="only where the words tell which rows are meant as they stood on a day "
        "(`huts boarded up on the first night of winter`), and the table keeps what is so of each "
        "now, with no row for each day: the clause that says the day, copied exactly. A condition "
        "on what is so now does not say what was so on that day",
    )
    figure: str | None = Field(
        default=None, description="of a figure: the number of one row, one SQL expression"
    )
    condition: str | None = Field(
        default=None,
        description="of a condition: the rows it means, one SQL condition; omitted only where "
        "they are no less than the rows `one_row` leaves",
    )
    filled: Literal["which_rows", "what_it_is"] | None = Field(
        default=None,
        description="only of a condition that is no more than a column holding something (IS NOT "
        "NULL): `which_rows` where the clause in `says_how` says a row is meant because that is "
        "recorded of it, `what_it_is` where it says what a value is, what it is called or is for",
    )
    classes: list[Class] = Field(
        default=[],
        description="of classes: each the words name, in their order; a row is of the first "
        "whose condition it holds",
    )
    measures: list[Written] = Field(
        default=[], description="of measures: its aggregates, the definition's number last"
    )
    through: list[Through] = Field(
        default=[],
        description="only where the words say which of several relations a table is read through: "
        "the table by a name of its own, written in the SQL",
    )
    repeat_weight: Literal["unchanged", "increases", "unspecified"] | None = Field(
        default=None,
        description="Only when check_repeats is true: effect on one subject's weight in its group.",
    )
    pair: PairWords | None = Field(
        default=None,
        description="Explicitly once per subject per group. Omit for ordinary grouping.",
    )
    stated: list[StatementUse] = Field(
        default=[], description="where `definition` is a list: each of its statements, by number"
    )
    rules: list[RuleUse] = Field(default=[], description="every rule given, by its number")
    codes: list[CodeSaid] = Field(
        default=[],
        description="each code used that the words do not write as the code itself; and each day "
        "of the week, month, or first or last day of one, that the words name in no digits and "
        "rows are kept by: `table` and `column` are the date's own, `value` what the SQL holds "
        "that part to (`on Mondays`: 1)",
    )
    numbers: list[NumberSaid] = Field(
        default=[],
        description="each number written in the SQL that the words write in letters and not in "
        "digits (`twelve` is 12, `three per cent` 0.03)",
    )
    divisor_said: str | None = Field(
        default=None,
        description="only of a variance or a standard deviation: the words that tell whether it "
        "is divided by how many values there are or by one less, copied exactly",
    )
    days_added: str | None = Field(
        default=None,
        description="only of a total, over its days, of a number a table holds of each thing day "
        "by day: the words that say one day's is added to the next day's, or that it is what came "
        "in or went out on that day alone; the document's, or those the catalog shows of that very "
        "column; copied exactly",
    )
    from_day: FromDay | None = Field(
        default=None,
        description="only where the words say of the rows from which day on they are counted so, "
        "and nothing given says how those before it are. The day on which a document, or an "
        "edition of it, was made or came into force is no such day: quote it in `left_out`",
    )
    left_out: list[LeftOut] = []
    missing: list[CalculationLack] = []
    also_called: list[OtherName] = Field(
        default=[],
        description="each other name the words of `definition` themselves give `word`: written out "
        "or shortened, or as some people or another language call it. Not what a part of it, one "
        "of its classes, a code or a column is called",
    )

    @field_validator("also_called", mode="before")
    @classmethod
    def _of_their_form(cls, written: Any) -> list[OtherName]:
        return well_formed(written)

    @property
    def open_classes(self) -> list[OpenClass]:
        return [
            OpenClass(name=c.name, says=(c.typical or "").strip(), asks=c.asks.strip())
            for c in self.classes
            if self.kind == "classes" and c.unset
        ]

    @property
    def aside(self) -> list[LeftOut]:
        """The clauses that are no part of what it computes, those that say of a class what it
        is about, and not its limit, among them, and the one of the day it is counted from."""
        about = [LeftOut(quote=c.says, why="example") for c in self.open_classes]
        return [*self.left_out, *about, *self.dated]

    @property
    def dated(self) -> list[LeftOut]:
        """The clause that says from which day on rows are counted so."""
        return [] if self.from_day is None else [LeftOut(quote=self.from_day.quote, why="note")]


@dataclass(frozen=True)
class Reading:
    """A record as code reads its SQL (core.query.written_sql): what it computes, in a spec's
    structures; every number it wrote; and those the structures need that no SQL writes."""

    record: Record
    figure: Expression | None = None
    condition: Condition | ConditionTree | None = None
    labels: Labels | None = None
    measures: tuple[Measure, ...] = ()
    numbers: frozenset[Decimal] = frozenset()
    free: frozenset[Decimal] = frozenset()
    # The numbers of its lengths of time as it wrote them (the 24 of INTERVAL '24' HOUR).
    lengths: frozenset[Decimal] = frozenset()
    # What a condition, or those of its classes, hold a number of each thing by itself to, by the
    # places they leave for them (written_sql.limit_of); and the number of each that the measures
    # are made of.
    limits: tuple[Limit, ...] = ()
    over: Each | None = None
    # The one row of each thing that all of it is of.
    one_row: OneRow | None = None
    # The units the catalog keeps the columns it reads in.
    kept_in: frozenset[str] = frozenset()
    # The columns it names for parts of dates, each with the date it is of.
    dates: document_dates.Dates = field(default_factory=dict)
    # The dates that say of which month the rows of each thing are, of one told anew.
    dated_by: tuple[ColumnRef, ...] = ()

    def columns(self) -> list[tuple[str, str]]:
        """Each column it reads, by its table, once and in order: of a part of a date the date's
        own, which is what the catalog and the documents say something of."""
        read_ = (column for p in self.parts() for column in _read_columns(p))
        return list(dict.fromkeys(map(self.own, read_)))

    def own(self, column: tuple[str, str]) -> tuple[str, str]:
        of = self.dates.get(column)
        return column if of is None else (of.table, of.column)

    def parts(self) -> list[BaseModel]:
        """What it computes, to be walked."""
        one = (self.figure, self.condition, self.labels, self.over, self.one_row)
        every = (*one, *self.limits, *self.measures, *self.dated_by)
        return [x for x in every if x is not None]

    def of_many(self) -> list[Sequence[Measure]]:
        """The numbers of many rows it computes, with those they are made of: its own, those of
        each thing they are of, and those its things are held to."""
        limits = [x.of.measures for x in self.limits]
        if self.over is None:
            return [self.measures, *limits]
        return [of_their_parts(self.measures, self.over), self.over.measures, *limits]


def structured(view: KnowledgeSnapshot, record: Record) -> Reading | None:
    """`record` with its SQL read; None where the field of its kind is not written. Raises
    what the SQL is not (NotRead) or what no spec computes (NotComputed)."""
    reader = Reader(view, record.through)
    if record.one_row is not None:
        reader.one_row = document_one_row.read(reader, record.one_row)
    figure = condition = labels = None
    measures: list[Measure] = []
    if record.kind == "figure" and record.figure:
        figure = reader.number(record.figure)
    elif record.kind == "condition" and record.condition:
        condition, _ = reader.things(record.condition)
    elif record.kind == "condition" and reader.one_row is not None:
        pass  # the rows it means are the one of each thing
    elif record.kind == "classes" and record.classes:
        labels = _labels(reader, record.classes)
    elif record.kind == "measures" and record.measures:
        measures = reader.figures([(m.label, m.sql) for m in record.measures])
    else:
        return None
    reading = Reading(
        record,
        figure,
        condition,
        labels,
        tuple(measures),
        frozenset(reader.numbers),
        frozenset(reader.free),
        frozenset(reader.lengths),
        tuple(reader.limits),
        reader.over,
        reader.one_row,
        dates=dict(reader.dates),
    )
    read_ = {*reading.columns()}
    units = (c.unit for t in view.tables for c in t.columns if c.unit and (t.id, c.name) in read_)
    return replace(reading, kept_in=frozenset(units))


def _labels(reader: Reader, classes: Sequence[Class]) -> Labels:
    """The classes with a limit as labels chosen on the row: the last may be all that is left."""
    if any(not 0 < len(c.name.strip()) <= _LONGEST_NAME for c in classes):
        raise NotRead("each class is called by a few words of the document's")
    given = [c for c in classes if not c.unset]
    rest = next((c.name for c in given[-1:] if _of_the_rest(c)), None)
    told = [c for c in given if not _of_the_rest(c)]
    if len(told) + (rest is not None) != len(given):
        raise NotRead("one class alone is of all the other rows, and it stands last")
    if not told:
        raise NotRead("a class of every row tells no row from another")
    if len(classes) - (rest is not None) > CASE_BRANCHES:
        raise NotComputed(f"more than {CASE_BRANCHES} classes")
    return Labels(
        branches=[LabelBranch(label=c.name, when=reader.among(c.condition or "")) for c in told],
        otherwise=rest,
    )


# What a class can be called (spec.Labels).
_LONGEST_NAME = 200


def _of_the_rest(c: Class) -> bool:
    return (c.condition or "").strip().casefold() in ("", "true")


def _told_beside(classes: Sequence[Class]) -> bool:
    """Whether the rows of the classes the words give a limit are known, whatever the limit of
    one they give none is: some has one, and none is all the other rows, which may be of it."""
    given = [c for c in classes if not c.unset]
    return bool(given) and not any(map(_of_the_rest, given))


def _of_none(
    view: KnowledgeSnapshot, labels: Labels, about: Sequence[OpenClass], words: str
) -> bool:
    """Whether the value the words say each class without a limit is about is of none of those
    with one (`labels`): by "above 70 is good, and 95 is excellent" a row of 95 is called by
    both, which is its owner's to settle. Those with one are told by one number, and a value is
    read as the calculation writes their limits (_ways_written)."""
    from core.query.class_rows import number_places, told_by_one

    of_one = told_by_one(labels, number_places(view))
    if of_one is None:
        return False
    limits = {n for b in labels.branches for n in literals(b.when)}
    ways = [i for i, numbers in enumerate(_ways_written(words)) if limits <= numbers]
    values = [_ways_written(c.says) for c in about]
    return all(any(of[i] and not any(map(of_one, of[i])) for i in ways) for of in values)


@dataclass(frozen=True)
class Fault:
    """What of a reading does not hold, as the model is told it."""

    code: str
    said: str
    # What it asks of, where code cannot tell for sure that it is wrong: a reading told of it
    # once that writes the same of it again has answered (_once).
    asks: frozenset[str] = frozenset()


# Writes a record of a definition, None where it writes none: by all it is told, and what of that
# it is asked of (Fault.asks).
type _Asks = Callable[[list[dict[str, Any]], Set[str]], dict[str, Any] | None]

TOOL = "record_calculation"
# The numbers no words need to write: an indicator's 1 and 0, the 0 and -1 of a sign.
_ZERO, _ONE = Decimal(0), Decimal(1)


def tool_spec() -> dict[str, Any]:
    schema = Record.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": TOOL,
            "description": "Record how the document's definition is computed on the catalog.",
            "inputSchema": {"json": schema},
        }
    }


def catalog_text(snapshot: KnowledgeSnapshot) -> str:
    """The catalog a definition is read onto: a QuerySpec writer's, no metric or term of it
    (a calculation is written by tables and columns), each column with what its source says of
    it: the name a formula writes may be there alone. One for every definition of a project:
    made once, and kept in the prompt cache from the first."""
    from core.query.intent import fitted_catalog

    shown = with_field_columns(snapshot).model_copy(update={"metrics": [], "terms": []})
    return fitted_catalog(shown, source_words=True).text


class KeptByCode(NamedTuple):
    """What a definition is given of rows written twice that code counts once wherever a question
    counts them (core.query.repeated_rows.left_to_code): of its rules, what each says; of its own
    words and those of the definitions they name, the clauses. Beside those, by what a rule says
    that leaves rows out of every figure, which rows it was read to by itself (core.query.
    document_uncounted), as SQL: the reading carries that out, and asks no more of it."""

    rules: Sequence[str] = ()
    clauses: Sequence[str] = ()
    rows: Sequence[tuple[str, str]] = ()


NONE_KEPT = KeptByCode()


def kept_told(kept: KeptByCode) -> list[str]:
    """What a reading is told of what it is given so, beside it."""
    said = {
        "knowledge/calculation/kept-rules": kept.rules or kept.clauses,
        "knowledge/calculation/ruled-rows": kept.rows,
    }
    return [text(name) for name, some in said.items() if some]


def read(
    client: Any,
    model_id: str,
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    shown: str,
    rules: Sequence[Rule] = (),
    headings: Mapping[str, str] | None = None,
    read_rows: asked_relations.ReadRows | None = None,
    answers: Mapping[str, str] = MappingProxyType({}),
    kept: KeptByCode = NONE_KEPT,
) -> ReadCalculation:
    """`d`'s words read onto `snapshot` (module doc): held where two readings hold and
    compute one thing (of three that part, two on each matter of it: _by_two_on_each,
    _in_hundreds_by_two), else why not and what its owner is to say. `others`: the project's
    other definitions; those its words name are given to the model beside it. `shown`: the
    catalog as the model reads it (catalog_text). `rules`: those that bear on it
    (definition_rules), none for a document whose rules were not read. `headings`: what each
    citation of a definition of several statements stands under, as far as its document has
    headings. `read_rows`: reads the rows by the relations a question is between, where the
    knowledge does not say whether they are one (asked_relations). `answers`: by the word of
    another definition, or by what a rule says, the question of an earlier reading that it
    answers (core.documents.open_answers): each is given with it, that definition though no word
    of `d` names it. `kept`: what code holds of all these, which it is read without."""
    each: list[list[Wrote]] = []

    def ask(messages: list[dict[str, Any]], asked: Set[str]) -> dict[str, Any] | None:
        record = _asked(client, model_id, shown, messages)
        if len(messages) == 1:  # another reading, and not one told what is wrong with it
            each.append([])
        each[-1].append(Wrote(record, frozenset(asked)))
        return record

    found = _by_records(ask, snapshot, d, others, rules, headings or {}, read_rows, answers, kept)
    if each:
        names = [[name for wrote in its for name in _names_in(wrote.record)] for its in each]
        found.also_called = names_found(d.word, own_words(d), names)
        if found.held is None:
            found.carried = _not_unchanged(len(rules), [its[-1].record for its in each])
    found._wrote = each
    return found


class _NotAsked(Exception):
    """More is asked of a reading now than was when it was written."""


def read_of_answers(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    rules: Sequence[Rule],
    wrote: Sequence[Sequence[Wrote]],
    headings: Mapping[str, str] | None = None,
    read_rows: asked_relations.ReadRows | None = None,
    answers: Mapping[str, str] = MappingProxyType({}),
    kept: KeptByCode = NONE_KEPT,
) -> ReadCalculation | None:
    """What the checks of now make of what the readings of `d` wrote once (ReadCalculation._wrote),
    asking no model: each record is held to the same words as if it had just been written, after
    what was wrong with the one before it. None where more is asked now than was then: whoever
    wrote it has not answered that. The rest is as `read` takes it."""
    readings = iter(wrote)
    its: Iterator[Wrote] = iter(())

    def ask(messages: list[dict[str, Any]], asked: Set[str]) -> dict[str, Any] | None:
        nonlocal its
        if len(messages) == 1:
            its = iter(next(readings, ()))
        if (then := next(its, None)) is None or not asked <= then.asked:
            raise _NotAsked
        return then.record

    try:
        return _by_records(
            ask, snapshot, d, others, rules, headings or {}, read_rows, answers, kept
        )
    except _NotAsked:
        return None


def _by_records(
    ask: _Asks,
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    rules: Sequence[Rule],
    headings: Mapping[str, str],
    read_rows: asked_relations.ReadRows | None,
    answers: Mapping[str, str],
    kept: KeptByCode,
) -> ReadCalculation:
    """What the readings of `d` come to, each record of them written by `ask` (read)."""
    named, apart = each_as_one(named_in(snapshot, d, others, also=answers))
    if apart:
        return ReadCalculation(why="ambiguous_dependency", detail=apart)
    view = with_field_columns(snapshot)
    return _of_readings(ask, view, d, named, rules, headings, read_rows, answers, kept)


def _not_unchanged(rules: int, wrote: Sequence[dict[str, Any] | None]) -> list[int]:
    """Of so many rules, the numbers of those that not each of the readings says change nothing of
    the definition: one a reading says nothing of may be all that it asks."""
    said = [decoded((w or {}).get("rules"), overclosed=True) for w in wrote]
    each = [
        {u.get("n") for u in uses if isinstance(u, dict) and u.get("use") == "unchanged"}
        if isinstance(uses, list)
        else set()
        for uses in said
    ]
    return [n for n in range(1, rules + 1) if not each or any(n not in of for of in each)]


def _names_in(wrote: dict[str, Any] | None) -> list[OtherName]:
    """The other names a record writes, whatever else of it is of no form."""
    return well_formed(decoded((wrote or {}).get("also_called"), overclosed=True))


def _of_readings(
    ask: _Asks,
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    rules: Sequence[Rule],
    under: Mapping[str, str],
    read_rows: asked_relations.ReadRows | None,
    answers: Mapping[str, str],
    kept: KeptByCode,
) -> ReadCalculation:
    """What the readings of `d` hold together (read)."""
    held: list[ReadCalculation] = []
    lost: list[ReadCalculation] = []
    asking: ReadCalculation | None = None
    while len(held) + len(lost) + bool(asking) < _READINGS and len(lost) < _READINGS - 1:
        paired = bool(held) and held[0].pair is not None
        found = _once(
            ask,
            view,
            d,
            named,
            rules,
            under,
            check_repeats=paired,
            read_rows=read_rows,
            answers=answers,
            kept=kept,
        )
        if found.held is None:
            if found.why in _SETTLED:
                # One reading answered it by the words, and this one asks: a third tells. So do
                # two others of one that wrote it, and says all the same that a rule is not in it,
                # or that it is counted so from a day on.
                told = not asks_of(held[0], found) if held else found._but_for == "rule"
                if found.why != "open" or asking or not (told or found._but_for == "day"):
                    return asking or found
                asking = found
                continue
            lost.append(found)
            continue
        for other in held:
            if other.pair != found.pair:
                return ReadCalculation(why="readings_apart", written_with=other.written_with)
            if not _one_number(other, found):
                continue
            one, two = (HeldDefinition.model_validate(x.held) for x in (other, found))
            if alike(view, one, two):
                return _with_settled(min((other, found), key=_ever), other, found)
            for told, less, reading in ((one, two, found), (two, one, other)):
                if alike(view, _as_open(told, less), less):
                    return _with_settled(reading, other, found)
            if (share := _one_share(view, other, found)) is not None:
                return _with_settled(share, other, found)
        held.append(found)
    if asking:
        return asking
    # Of a class without a limit its owner is asked, though no two readings hold one thing.
    if asked := next((x for x in map(_limits_asked, [*held, *lost]) if x), None):
        said = {o.word: says(o) for o in named}
        return ReadCalculation(why="open", lacks=asked, written_with=said)
    if len(held) > 1:
        apart = ReadCalculation(why="readings_apart", written_with=held[0].written_with)
        return _by_two_on_each(view, held) or _in_hundreds_by_two(view, held) or apart
    return lost[0]


# How many readings of a definition are made, where the first two do not settle it.
_READINGS = 3
# Why one reading that holds nothing is enough: what the words leave open is its owner's to
# say, whoever reads them, and a repeated subject's weight is never taken from a majority. Any
# other is of the writing (a number no words write, SQL that does not read), told once and not
# mended: another reading may write it. One that says the words tell no rows, and writes some
# all the same, has said what they are. A word that lists two others has no number of its own; and
# what stood so on a day is read of no table that keeps what is so now.
_SETTLED = frozenset(
    {
        "open",
        "statements_apart",
        "unwritten",
        "pair_unverified",
        "pair_weight_unconfirmed",
        "only_filled",
        "words_listed",
        "on_a_day",
    }
)


# What a reading leaves open that no other reading of the words answers: which of several
# relations or rows is meant they do not say, so one that reads one of them took it for granted.
_NOT_SAID = frozenset({"which_join", "which_rows"})


def asks_of(held: ReadCalculation, asking: ReadCalculation) -> bool:
    """Whether a reading that holds nothing finds what `held`, another of the same words, took
    for granted: which of several relations or rows is meant, or a number the words state and
    it does not use (left_out: a scale no column holds). Any other question the words had
    answered; and one lost by how it was written (a fault told and not mended) asks nothing.
    What the document says against itself, or rules and no SQL computes, stands as well; and
    of rows told by no more than that something is recorded of them, whether the words tell any
    is what every reading is to agree on (_filled)."""
    if asking.why != "open":
        return asking.why in _SETTLED
    if _held_by_what_is_filled(held):
        return True
    unused = {n for clause in held.left_out for n in _said(clause)}
    # How the rows before the day are counted is what the held one leaves to a question too.
    day = _from_a_day(held)
    asked = [(lack, f"{lack.name}\n{lack.asks}") for lack in asking.lacks]
    return any(
        lack.why in _NOT_SAID or unused & _said(words)
        for lack, words in asked
        if day is None or day not in _days_said(words)
    )


def _as_open(told: HeldDefinition, less: HeldDefinition) -> HeldDefinition:
    """`told` with no limit for each class that `less`, another reading, gives none: a limit
    the words write is one every reading of them finds. Not so of a class of all the other
    rows: the words that make it theirs are quoted."""
    if told.labels is None or less.labels is None:
        return told
    limited, others = ([b.label for b in x.branches] for x in (told.labels, less.labels))
    every = (
        [*limited, *(c.name for c in told.open_classes)],
        [*others, *(c.name for c in less.open_classes)],
    )
    without = {
        name: c for name in limited for c in less.open_classes if one_name(name, c.name, *every)
    }
    branches = [b for b in told.labels.branches if b.label not in without]
    if not without or not branches:
        return told
    labels = told.labels.model_copy(update={"branches": branches})
    unset = [*told.open_classes, *without.values()]
    return told.model_copy(update={"labels": labels, "open_classes": unset})


def _limits_asked(read: ReadCalculation) -> list[CalculationLack]:
    """What its owner is asked of the classes a reading, held or lost, gives no limit."""
    if read.held is None:
        return read.lacks
    return _asks(HeldDefinition.model_validate(read.held).open_classes)


def _asks(about: Sequence[OpenClass]) -> list[CalculationLack]:
    return [
        CalculationLack(name=c.name, why="no_numbers_given", asks=c.asks or c.says) for c in about
    ]


def _by_two_on_each(
    view: KnowledgeSnapshot, held: Sequence[ReadCalculation]
) -> ReadCalculation | None:
    """Of readings no two of which are one, the one that is with another on what the number of a
    row is, and with another on whose number the word is, each row's or that of all of them added
    up. "The words of a job by weight" is written either way, and of three readings two may agree
    on the one and two on the other, though not the same two (2026-12-27)."""
    of = [(x, HeldDefinition.model_validate(x.held)) for x in held]
    if not all(_from_one_day(a, b) for (_, a), (_, b) in pairwise(of)):
        return None
    for x, a in of:
        others = [(y, b) for y, b in of if y is not x]
        made = [y for y, b in others if _one_number(x, y) and _one_is_the_total(view, a, b)]
        if made and any(_whose(a) == _whose(b) for _, b in others):
            read = _with_settled(x, x, made[0])
            return read.model_copy(update=_ruled_by(held))
    return None


def _one_share(
    view: KnowledgeSnapshot, a: ReadCalculation, b: ReadCalculation
) -> ReadCalculation | None:
    """Of two readings of a share of its whole, the one that tells it as the part it is, where
    the other tells the same in hundreds: 0.59 and 59 are one number, a percentage being how a
    share is shown (core.query.readings)."""
    for x, y in ((a, b), (b, a)):
        share, other = (HeldDefinition.model_validate(z.held) for z in (x, y))
        if not _is_a_hundredth(view, share, other):
            continue
        days = dates_of(view, share)
        [told] = told_by_columns([share], days)
        made = [_rows_counted(view, m) for m in told.measures]
        if made and share_of_its_whole(made, days):
            return x
    return None


def _in_hundreds_by_two(
    view: KnowledgeSnapshot, held: Sequence[ReadCalculation]
) -> ReadCalculation | None:
    """Of readings no two of which are one, that one of two that is told in hundreds, where the
    two are one figure over another but for that hundred, and the third is told in hundreds too:
    two of the three read it in the words, and two are one number but for it. By one alone it is
    not known to be the words' own, where the figure is no share of its whole."""
    of = [(x, HeldDefinition.model_validate(x.held)) for x in held]
    for (x, a), (y, b), (_, c) in permutations(of, 3):
        told = [n for n in (_made(b), _made(c)) if n is not None and over_another(n)]
        if [in_hundreds(n) for n in told] != [True, True] or not _one_number(x, y):
            continue
        if _is_a_hundredth(view, a, b):
            return _with_settled(y, x, y).model_copy(update=_ruled_by(held))
    return None


def _made(d: HeldDefinition) -> Expression | FigureFormula | None:
    """The number a definition is, as what it is made of; None of one that is none."""
    if d.figure is not None:
        return d.figure
    return made_of(d.measures) if d.measures else None


def _is_a_hundredth(view: KnowledgeSnapshot, less: HeldDefinition, more: HeldDefinition) -> bool:
    """Whether a number is one with another that is told in hundreds, but for that."""
    one, other = _made(less), _made(more)
    if one is None or other is None or in_hundreds(one) or not in_hundreds(other):
        return False
    times: dict[str, Any] = {}
    if less.figure is not None:
        times["figure"] = hundredfold(less.figure)
    else:
        times["measures"] = last_a_hundredfold(less.measures)
    if None in times.values():
        return False
    return alike(view, less.model_copy(update=times), more)


def _whose(d: HeldDefinition) -> Literal["each", "all"] | None:
    """Whether a definition is the number of a row, or that of every row added up."""
    if d.figure is not None:
        return "each"
    added = d.over is None and [m.aggregation for m in d.measures] == ["sum"]
    return "all" if added else None


def _one_is_the_total(view: KnowledgeSnapshot, a: HeldDefinition, b: HeldDefinition) -> bool:
    """Whether one of the two is the number of a row and the other the total of it, of just the
    rows that have one: with a 0 in the others the total is the same and the average is not."""
    row, total = (a, b) if a.figure is not None else (b, a)
    if (_whose(row), _whose(total)) != ("each", "all"):
        return False
    days = dates_of(view, row, total)
    row, total = told_by_columns([row, total], days)
    [added], own = total.measures, {"column": None, "expression": row.figure}
    each = added.model_copy(update=own | {"table": row.table, "filters": []})
    return all(
        measures_alike(*([m.model_copy(update={"aggregation": way})] for m in (each, added)), days)
        for way in ("sum", "avg")
    )


def _one_number(a: ReadCalculation, b: ReadCalculation) -> bool:
    """Whether two readings take the same letters for the same number."""
    one, other = ({_letters(k): v for k, v in x.in_letters.items()} for x in (a, b))
    return all(other.get(letters, value) == value for letters, value in one.items())


def _with_settled(read: ReadCalculation, *of: ReadCalculation) -> ReadCalculation:
    """The reading of two that is held, with what either asked and the data left nothing of: a
    question one of them raised is no less open, once the data parts, for the other's not having.
    So of the rules either says it is computed by; and of those each leaves to what is asked, what
    both do."""
    each: dict[str, SettledRelation] = {}
    for question in (q for x in of for q in x.settled):
        each.setdefault(json.dumps(sorted(question.ways)), question)
    return read.model_copy(update={"settled": list(each.values()), **_ruled_by(of)})


def _ruled_by(of: Sequence[ReadCalculation]) -> dict[str, Any]:
    """What readings of one definition say of its rules: those something of any of them is of
    (None where one of them does not say), and those that each leaves to what is asked."""
    each = [read.carried for read in of if read.carried is not None]
    carried = sorted({n for those in each for n in those}) if len(each) == len(of) else None
    asked = [n for n in of[0].asked if all(n in x.asked for x in of)]
    again = [n for n in asked if n in of[0].left_again]
    return {"carried": carried, "asked": asked, "left_again": again}


def _ever(read: ReadCalculation) -> int:
    """How many of the rows a reading keeps things by it says count whenever they are of: of
    two alike, the one that takes less for the words' own is held."""
    if read.held is None:
        return 0
    return sum(r.within == "ever" for r in HeldDefinition.model_validate(read.held).of_things())


def alike(view: KnowledgeSnapshot, a: HeldDefinition, b: HeldDefinition) -> bool:
    """Two readings of one definition compute one thing (core.query.same_figures), and from
    one day on. How many rows a table has is no number told on rows made up, each a row of every
    table: of two tables they are two."""
    if a.kind != b.kind or (a.over is None) != (b.over is None) or not _from_one_day(a, b):
        return False
    days = dates_of(view, a, b)
    a, b = told_by_columns([a, b], days)
    if a.measures:
        one, other = ([_rows_counted(view, m) for m in x.measures] for x in (a, b))
        if a.over is None or b.over is None:
            return of_tables(one) == of_tables(other) and measures_alike(one, other, days)
        if a.table != b.table or not one_thing(view, a.over, b.over, a.table):
            return False
        each, theirs = ([_rows_counted(view, m) for m in x.measures] for x in (a.over, b.over))
        return measures_alike(one, other, days, (each, theirs))
    if a.table != b.table or a.anew != b.anew:
        return False
    if any(any(True for _ in things_asked([x.condition, x.labels])) for x in (a, b)):
        one, other = _as_conditions(a), _as_conditions(b)
        ways = (told(one, other, days) for told in (told_by_numbers, told_by_figures))
        return any(way is not None and _alike_by_row(*way, days) for way in ways)
    return rows_alike(a.rows_in, b.rows_in, days) and _alike_by_row(a, b, days)


def _alike_by_row(a: HeldDefinition, b: HeldDefinition, days: Dates) -> bool:
    """Whether two readings say one thing of a row of their table, whatever rows elsewhere they
    keep it by."""
    if a.rows_in and (a.condition is None or b.condition is None):
        return a.condition is b.condition
    if a.labels is not None and b.labels is not None:
        unset = ([c.name for c in a.open_classes], [c.name for c in b.open_classes])
        return classes_alike(a.labels, b.labels, days, unset)
    if a.figure is not None and b.figure is not None:
        return figures_alike(a.figure, b.figure, days)
    assert a.condition is not None and b.condition is not None
    return conditions_alike(a.condition, b.condition, days)


def _as_conditions(d: HeldDefinition) -> HeldDefinition:
    """A definition with the rows elsewhere it keeps every thing by among the conditions of the
    thing: the same, as a reading that writes them there has it."""
    if not d.rows_in:
        return d
    own = [] if d.condition is None else [d.condition]
    every = [*own, *(ConditionTree(thing_rows=rows) for rows in d.rows_in)]
    return d.model_copy(update={"condition": ConditionTree(all_of=every), "rows_in": []})


def _from_one_day(a: HeldDefinition, b: HeldDefinition) -> bool:
    """Whether two readings count rows from one day on, by one date of theirs, or neither says a
    day. Which words of the clause each quotes tells nothing apart."""
    return (a.since and a.since.rows) == (b.since and b.since.rows)


def _rows_since(read: ReadCalculation | None) -> Condition | None:
    """The rows of the day from which on what was read is counted so (HeldDefinition.since)."""
    since = (read.held or {}).get("since") if read is not None else None
    return Since.model_validate(since).rows if since is not None else None


def _from_a_day(read: ReadCalculation | None) -> date | None:
    rows = _rows_since(read)
    return day_of(str(rows.value)) if rows is not None else None


def _rows_counted(view: KnowledgeSnapshot, m: Measure) -> Measure:
    """A distinct count of a table's own key is its number of rows."""
    if m.table in (None, OVER) or m.aggregation is None:
        return m
    if _counts_rows(view, m.table, m.aggregation, m.column):
        return m.model_copy(update={"aggregation": "count", "column": None})
    return m


def named_in(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    said: Callable[[str], list[str]] | None = None,
    also: Collection[str] = (),
) -> list[DocumentDefinition]:
    """The definitions `d`'s words name, and those theirs name in turn. `said`: which of the
    words of `others` a text says (definitions_said), where it was made for many of them.
    `also`: words that are of it though its own do not name them."""
    if said is None:
        from core.query.definition_choice import definitions_said

        said = definitions_said(snapshot, [o.word for o in others])
    found, its_own = [d], d.word.strip().casefold()
    for at in found:
        named = {w for w in (*said(own_words(at)), *also) if w.strip().casefold() != its_own}
        found += [o for o in others if o.word in named and o not in found]
    return found[1:]


def each_as_one(
    named: Sequence[DocumentDefinition],
    read_as_one: Callable[[list[DocumentDefinition]], bool] = lambda _: False,
    of_column: Callable[[DocumentDefinition], object] = lambda _: None,
) -> tuple[list[DocumentDefinition], list[str]]:
    """Each word of `named` as the one definition its document's statements are (together),
    and the words two documents define otherwise: which is meant is not a reader's to choose.
    Documents that write the same words of it define one, and so do those whose own readings of
    it come to one thing (`read_as_one`: definition_meaning.one_of_documents), and those that
    each say what a column of the catalog is by its name (`of_column`: columns_named). One that
    only rules of the word or remarks on it ("the yard calls it so") defines none beside them."""
    stated: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for o in named:
        stated[o.word].append(o)
    found, apart = [], []
    for word, those in stated.items():
        of = defining(those)
        if _one_in_words(of) or read_as_one(of) or _of_one_column(of, of_column):
            found.append(together(of))
        else:
            apart.append(word)
    return found, apart


def _one_in_words(stated: Sequence[DocumentDefinition]) -> bool:
    """Whether every document that states a word writes the same words of it."""
    by_document: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for o in stated:
        by_document[o.document_id].append(o)
    each = [together(those) for those in by_document.values()]
    return len({says(o) for o in each}) == 1 or len({_flat(quoted_words(o)) for o in each}) == 1


def _of_one_column(
    stated: Sequence[DocumentDefinition], of_column: Callable[[DocumentDefinition], object]
) -> bool:
    """Whether what documents state of a word is what the column is that has it for its name:
    two dictionaries of one table word it each in its own way, and mean that column. Not where
    one says how it is computed, or one was read to another figure than another."""
    each = all(of_column(o) is not None and not o.formula for o in stated)
    return each and not _read_apart(stated)


def _read_apart(
    stated: Sequence[DocumentDefinition], view: KnowledgeSnapshot | None = None
) -> bool:
    """Whether documents that define a word in words of their own are no longer one: one was
    read to nothing held, or to another figure than another of them. With a `view`, whether they
    are so as they are read now (_is_otherwise)."""
    of = {o.document_id for o in stated}
    if not any(o.calculation and of.intersection(o.calculation.otherwise) for o in stated):
        return False
    if _one_in_words(stated):
        return False
    return view is None or any(_is_otherwise(view, o, stated) for o in stated)


def sentences(d: DocumentDefinition) -> list[DocumentDefinition]:
    """The statements a definition is read from, each to be answered for where they are
    several: one whose words another holds whole (a sentence read twice, alone and with the
    next) says nothing of its own."""
    said = [_flat(own_words(p)) for p in d.parts]
    return [
        p
        for i, p in enumerate(d.parts)
        if not any(said[i] in o and (said[i] != o or j < i) for j, o in enumerate(said) if j != i)
    ]


def limits_of_rules(
    held: dict[str, Any], given: Sequence[DocumentDefinition], rules: Sequence[Rule]
) -> frozenset[LimitSaid]:
    """The limits a calculation, as stored, keeps rows by that a rule it was read with writes and
    no word of `given` does, the definition and those it names: what else is ruled by one of
    them is ruled of the same rows (definition_rules.rules_limiting). None of one that is not
    of the form of now, which computes nothing (as_read)."""
    try:
        read = HeldDefinition.model_validate(held)
    except ValidationError:
        return frozenset()
    said = {Decimal(0), Decimal(1)}.union(*(_said(own_words(d)) for d in given))
    taken = {*literals(read)} - said
    each = (limit for rule in rules for limit in limits_said(rule.words()))
    return frozenset((n, of) for n, of in each if taken & {n, n / 100})


def own_words(d: DocumentDefinition) -> str:
    """The document's own words of a definition: the passage it stands in, where that was
    found (core.documents.passages), else what is quoted of it; and its formula as written;
    its meaning (the analysis's wording) only where nothing is. Of several statements, those
    of each in the document's order."""
    if len(d.parts) > 1:
        return "\n".join(own_words(p) for p in sentences(d))
    return _with_formula([d._passage], d.formula) if d._passage else quoted_words(d)


def quoted_words(d: DocumentDefinition) -> str:
    """What is quoted of a definition and its formula as written. A quote that is a piece of
    that formula is said by it whole: of one cut off within ("x (1 - rate)" left out) a
    reading said the document writes two formulas, and asked which."""
    if len(d.parts) > 1:
        return "\n".join(quoted_words(p) for p in sentences(d))
    whole = "".join(d.formula.split())
    quoted = [q for q in d.quotes if q.strip() and "".join(q.split()).rstrip(".,;") not in whole]
    return _with_formula(quoted, d.formula) or d.meaning


def _with_formula(said: list[str], formula: str) -> str:
    written = bool(formula) and not any(formula in each for each in said)
    return "\n".join([*said, formula] if written else said)


def _given(
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    rules: Sequence[Rule],
    headings: Mapping[str, str],
    answers: Mapping[str, str] = MappingProxyType({}),
    kept: KeptByCode = NONE_KEPT,
) -> dict[str, Any]:
    """What the model is given of a definition: its words, or each of its statements by its
    number, with the heading they stand under; the others it names; the rules by their number, with
    theirs; of each of those that `answers` a question, that question; and what of them code
    holds."""

    def answering(what: str) -> dict[str, str]:
        return {"answers": answers[what]} if what in answers else {}

    told = sentences(d)
    under = [{"at": at} if at else {} for at in headings_of(d, headings)]
    given: dict[str, Any] = {
        "word": d.word,
        **(under[0] if len(told) == 1 else {}),
        "definition": own_words(d)
        if len(told) == 1
        else [
            {"n": n} | at | {"says": own_words(s)}
            for n, (s, at) in enumerate(zip(told, under, strict=True), 1)
        ],
        "others": [{"word": o.word, "definition": own_words(o)} | answering(o.word) for o in named],
    }
    if kept.clauses:
        given["kept_by_code"] = [*kept.clauses]
    rows = dict(kept.rows)
    if rules:
        given["rules"] = [
            {"n": n, "says": r.says}
            | ({"quote": shown} if (shown := r.shown()) else {})
            | ({"at": r.at} if r.at else {})
            | ({"document": r.of} if r.of else {})
            | ({"about": r.about} if r.about else {})
            | ({"kinds": r.kinds} if r.kinds else {})
            | ({"kept_by_code": True} if r.says in kept.rules else {})
            | ({"rows": rows[r.says]} if r.says in rows else {})
            | answering(r.says)
            for n, r in enumerate(rules, 1)
        ]
    return given


def headings_of(d: DocumentDefinition, headings: Mapping[str, str]) -> list[str]:
    """What each statement of a definition (`sentences`) stands under. One whose words are said in
    several places, each of theirs: what is ruled of one of those is ruled of it."""
    said = {id(p): _flat(own_words(p)) for p in d.parts}
    found = []
    for s in sentences(d):
        alike = [_under(p, headings) for p in d.parts if said[id(p)] in said[id(s)]]
        found.append("; ".join(dict.fromkeys(filter(None, alike))))
    return found


def _under(statement: DocumentDefinition, headings: Mapping[str, str]) -> str:
    return next((at for c in statement.citations if (at := headings.get(c))), "")


def _as_told(unread: NotRead, named: Sequence[DocumentDefinition]) -> str:
    """What could not be read, and of a column that is none but the word of another definition
    ("SRP > 20") that it is: the catalog's nearest names say nothing of it."""
    from core.query.definition_choice import word_forms

    called = {unread.column.casefold(), unread.column.casefold().rpartition(".")[2]} - {""}
    if any(called & {f.casefold() for f in word_forms(o.word)} for o in named):
        return (
            f"{unread.column} is no column: it is the word of a definition in `others`. Write "
            "what the words of that one compute, by the catalog's columns, in its place"
        )
    return str(unread)


def _once(
    ask: _Asks,
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    rules: Sequence[Rule],
    headings: Mapping[str, str],
    *,
    check_repeats: bool = False,
    read_rows: asked_relations.ReadRows | None = None,
    answers: Mapping[str, str] = MappingProxyType({}),
    kept: KeptByCode = NONE_KEPT,
) -> ReadCalculation:
    """One reading, each kind of fault of it told once: what comes to light when one is
    mended was not told, and what is written again after it was told is not mended by
    telling it more (2026-12-26: a name no column has took the one telling, and what it
    computed was lost three times to the next fault). What a fault only asks (Fault.asks) is
    answered by what is written after it."""
    given = _given(d, named, rules, headings, answers, kept)
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": json.dumps(given, ensure_ascii=False)}]}
    ]
    if check_repeats:
        # The second reader sees neither the first choice nor the keys it picked.
        messages[0]["content"][0]["text"] = json.dumps(
            {**given, "check_repeats": True}, ensure_ascii=False
        )
    messages[0]["content"] += [{"text": said} for said in kept_told(kept)]
    told: set[str] = set()
    answered: set[str] = set()
    while True:
        wrote = ask(messages, answered)
        if wrote is None:
            return ReadCalculation(why="unwritten")
        found = held_to_words(view, d, named, wrote, rules, headings, answered)
        if isinstance(found, ReadCalculation):
            if _ONLY_FILLED.code in told and _held_by_what_is_filled(found):
                # That the words tell rows by it after all is said for having been told.
                return ReadCalculation(why=_ONLY_FILLED.code, detail=[_ONLY_FILLED.said])
            found = _but_for_relations(
                view, d, named, wrote, rules, headings, found, read_rows, answered
            )
            found._but_for = _but_for_its_word(view, d, named, wrote, rules, headings, found)
            if found.pair is not None:
                # A repeated first answer cannot itself confirm the counterfactual.
                effect = wrote.get("repeat_weight")
                if effect != ("unchanged" if check_repeats else None):
                    return ReadCalculation(why="pair_weight_unconfirmed")
            return found
        codes = {f.code for f in found}
        if codes & told or len(messages) > 2 * _TOLD:
            detail = [f.said for f in found]
            return ReadCalculation(
                why=found[0].code, detail=detail, lacks=_asks(_open_classes(wrote))
            )
        told |= codes
        answered.update(*(f.asks for f in found))
        messages += _sent_back(wrote, found, len(messages) // 2)


def _but_for_relations(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    wrote: dict[str, Any],
    rules: Sequence[Rule],
    headings: Mapping[str, str],
    found: ReadCalculation,
    read_rows: asked_relations.ReadRows | None = None,
    answered: Set[str] = frozenset(),
) -> ReadCalculation:
    """What a reading holds where all it asks is which relation is meant, of relations that
    every one take each row to one row (core.query.asked_relations): what it computes is told
    then, whichever its owner would say. Else `found`, its questions standing. What it would only
    be shown (_SHOWN) it was not shown yet, and holds nothing back."""
    if found.why != "open":
        return found
    asked = _recorded(wrote).missing
    if not asked or not all(lack.ways for lack in asked):
        return found
    known = {*answered, *_SHOWN}
    whole = held_to_words(view, d, named, {**wrote, "missing": []}, rules, headings, known)
    if not isinstance(whole, ReadCalculation) or whole.held is None:
        return found
    read_by = _read_by(view, HeldDefinition.model_validate(whole.held))
    tables = {place[0] for place in places_read(whole.held)}
    settled = [asked_relations.settled(view, lack, read_by, read_rows, tables) for lack in asked]
    told = [question for question in settled if question is not None]
    return whole.model_copy(update={"settled": told}) if len(told) == len(asked) else found


def _but_for_its_word(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    wrote: dict[str, Any],
    rules: Sequence[Rule],
    headings: Mapping[str, str],
    found: ReadCalculation,
) -> Literal["", "rule", "day"]:
    """What alone leaves a reading open where what it wrote holds to the words: that it says of a
    rule (or a statement) that it changes the number and is not written, were it carried out, or
    from which day on each thing's rows are counted so, were that a note. What it says of what
    it wrote and what it wrote are then two answers; and a rule that code finds no part of there
    (`_uncounted`, `_undated`, `_numbers_unread`) is not written, as it says. What it would only
    be shown (_SHOWN) says nothing of that."""
    if found.why != "open":
        return ""
    record = _recorded(wrote)
    marked = any(u.use == "unwritten" for u in (*record.rules, *record.stated))
    done: dict[str, Any] = {
        k: [u.model_dump() | ({"use": "computed"} if u.use == "unwritten" else {}) for u in uses]
        for k, uses in (("rules", record.rules), ("stated", record.stated))
    }
    if record.from_day is not None:
        note = LeftOut(quote=record.from_day.quote, why="note")
        done |= {"from_day": None, "left_out": [*record.left_out, note]}
    # (Of which rows a number of each thing is, one that holds it is asked itself.)
    known = _SHOWN | {_ANEW}
    whole = held_to_words(view, d, named, {**wrote, **done}, rules, headings, known)
    if not isinstance(whole, ReadCalculation) or whole.held is None:
        return ""
    return "rule" if marked else "day"


# How many times at most a reading is told what is wrong with it.
_TOLD = 2


def _recorded(wrote: dict[str, Any]) -> Record:
    """What the model wrote as a record; raises what is not of its form. A key the form does not
    know and that holds nothing says nothing: no reading is told of it."""
    record = decoded(wrote, overclosed=True)
    try:
        return Record.model_validate(record, context=MODEL)
    except ValidationError as error:
        beside = [
            e["loc"]
            for e in error.errors(include_url=False)
            if e["type"] == "extra_forbidden" and e["input"] in (None, "", [], {})
        ]
        if not beside:
            raise
        return Record.model_validate(_without(record, beside), context=MODEL)


def _without(record: Any, keys: Iterable[Sequence[int | str]]) -> Any:
    """A record less those keys of it, each by where it stands (among the steps to it, the names
    of the forms a part of it was held against, which are no part of it)."""
    record = deepcopy(record)
    for *path, key in keys:
        at = record
        for step in path:
            of_it = step in at if isinstance(at, dict) else isinstance(step, int)
            at = at[step] if of_it else at
        if isinstance(at, dict):
            at.pop(key, None)
    return record


def _open_classes(wrote: dict[str, Any]) -> list[OpenClass]:
    try:
        return _recorded(wrote).open_classes
    except ValidationError:
        return []


def _asked(
    client: Any, model_id: str, shown: str, messages: list[dict[str, Any]]
) -> dict[str, Any] | None:
    response = converse_within(
        client,
        "definitions",
        modelId=model_id,
        system=[
            {"text": text("knowledge/calculation/system")},
            BLOCK,
            {"text": shown},
            {"cachePoint": {"type": "default"}},
        ],
        messages=messages,
        toolConfig={"tools": [tool_spec()], "toolChoice": {"tool": {"name": TOOL}}},
        inferenceConfig={"maxTokens": EXPLORING_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    return None if call is None else call["input"]


def _sent_back(wrote: dict[str, Any], faults: Sequence[Fault], n: int) -> list[dict[str, Any]]:
    told = "This record does not hold:\n" + "\n".join(f"- {f.said}" for f in faults)
    told += (
        "\nWrite the whole record again. What the words or the catalog do not settle goes to "
        "`missing`; nothing is filled in to make it hold."
    )
    call = {"toolUseId": f"record_calculation_sent_back_{n}", "name": TOOL, "input": wrote}
    result = {"toolUseId": call["toolUseId"], "content": [{"text": told}], "status": "error"}
    return [
        {"role": "assistant", "content": [{"toolUse": call}]},
        {"role": "user", "content": [{"toolResult": result}]},
    ]


# ======================================================================================
# Holding it to the words
# ======================================================================================


# Which checks these are, kept with what they hold (ReadCalculation.checks). One more with every
# change to them: what was held by the ones before is then read again, and stands over no reading
# made since (core.query.read_again, application.knowledge.kept_definitions).
CHECKS = 4


def held_to_words(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    wrote: dict[str, Any],
    rules: Sequence[Rule] = (),
    headings: Mapping[str, str] | None = None,
    answered: Set[str] = frozenset(),
) -> ReadCalculation | list[Fault]:
    """What the model wrote of `d` as a calculation held (or what it says is missing), or
    every fault of it. `view`: the knowledge with its JSON fields as columns. `answered`: what it
    was asked before (Fault.asks) and has written this after."""
    try:
        record = _recorded(wrote)
    except ValidationError as error:
        said = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'record'}: "
            + ("written as text: write the list itself" if _as_text(e) else e["msg"][:160])
            for e in error.errors()[:6]
        )
        return [Fault("form", f"it is not of the tool's form ({said})")]
    # A table by its name is that table, where one table alone has the name.
    record = _of_the_word(canonical_tables(record, written_ids(view)), d.word)
    record = _of_the_rules(record, (d, *named), rules)
    written_with = {o.word: says(o) for o in named}
    if (said_in_all := says(d)) != says(d.parts[0]):
        written_with[document_id(d.document_id, d.word)] = said_in_all
    told = sentences(d) if len(d.parts) > 1 else []
    told = told if len(told) > 1 else []
    if apart := _apart(d, told, record, headings or {}):
        return ReadCalculation(why="statements_apart", lacks=apart, written_with=written_with)
    numbers = [] if record.kind != "measures" else record.measures
    if numbers and (beside := _side_by_side(d.word, [o.word for o in named])):
        return ReadCalculation(why="words_listed", detail=beside, written_with=written_with)
    several = _several_numbers(d.word, numbers)
    of_several = ReadCalculation(why="several_numbers", detail=several, written_with=written_with)
    about = record.open_classes
    limits = _asks(about)
    if record.kind == "none" or record.missing or (about and not _told_beside(record.classes)):
        if several:  # whatever its owner answers makes no one number of them
            return of_several
        lacks = [*record.missing, *limits]
        return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
    stated = _uses(len(told), record.stated)
    use = _uses(len(rules), record.rules)
    if unwritten := [
        *_unwritten([own_words(p) for p in told], stated),
        *_unwritten([r.says for r in rules], use),
    ]:
        lacks = [*unwritten, *limits]
        return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
    # The words it is written by: a rule it does not carry out says nothing of it.
    carried = [r for n, r in enumerate(rules, 1) if use[n] == "computed"]
    done = [r.words() for r in carried]
    theirs = "\n".join(own_words(o) for o in (d, *named))
    whole = "\n".join([theirs, *done])
    through, untold = _told_through(record.through, whole)
    try:
        reading = structured(view, record.model_copy(update={"through": through}))
    except NotComputed as lacking:
        lacks = [CalculationLack(name=lacking.operation, why="operation"), *limits]
        return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
    except NotRead as unread:
        return [Fault("sql", f"the SQL is not read: {_as_told(unread, named)}")]
    if reading is None:
        return [Fault("form", f"kind is {record.kind}, but its field is not written")]
    if several:
        return of_several
    if (lack := _with_one_row(reading)) is not None:
        return ReadCalculation(why="open", lacks=[lack, *limits], written_with=written_with)
    # (Which month or which day is meant a rule left to the question may tell as well.)
    everything = "\n".join([theirs, *(r.words() for r in rules)])
    stood, off_its_day = _on_a_day(view, reading, everything, answered)
    if stood:
        lacks = [CalculationLack(name=stood, why="operation"), *limits]
        return ReadCalculation(why="on_a_day", lacks=lacks, written_with=written_with)
    anew, unsaid_of = _told_anew(view, reading, everything, answered)
    if isinstance(anew, str):
        lacks = [CalculationLack(name=anew, why="operation"), *limits]
        return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
    if anew is not None:
        by = tuple(ColumnRef(table=table, column=day) for table, day in anew.dates.items())
        reading = replace(reading, dated_by=by)
    view = with_parts(view, {name for _, name in reading.dates})
    words = Words(d.word, own_words(d), theirs, whole)
    things = None
    if reading.limits or reading.over is not None:
        labels = reading.labels
        own = reading.condition
        if labels is not None:
            own = ConditionTree(all_of=[b.when for b in labels.branches])
        things = gathered(
            view,
            reading.limits,
            own,
            reading.over,
            reading.measures,
            words,
            classes=labels is not None,
            anew=anew,
        )
        if things.lacks is None and record.from_day is not None:
            # Whether the day is the thing's or each of its rows' own is not told by its date.
            lacks = [CalculationLack(name=record.from_day.quote, why="operation"), *limits]
            return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
        if things.lacks is not None:
            return ReadCalculation(why="open", lacks=[things.lacks], written_with=written_with)
    named_codes = {
        (t.id, c.name, v) for t in view.tables for c in t.columns for v in c.value_labels
    }
    # What the documents say of the very columns it reads: which value of one means what the
    # words say, or none. It is no word of how the number is made.
    of_columns = [said for _, said in _columns_said(view, reading)]
    known = "\n".join([whole, *of_columns])
    reading = _with_no_zero_unsaid(reading, known)
    shortened = _shortened(view, reading, named_codes, known)
    meant = _meant(reading, named_codes, known) | shortened.keys()
    # Of rows gathered as the words do not say there is no calculation: all that is wrong with
    # what was written is told at once.
    astray = [] if things is None else [Fault(*told) for told in things.told]
    if things is not None and not astray:
        reading, things = _with_rows(reading, things, anew)
    given = [*map(own_words, (d, *named)), *done]
    astray += _one_row_astray(view, reading, words, given, answered)
    since, undated = _from_day(view, reading)
    held = None if astray else _held(view, d, named, reading, things, since)
    if held is not None and reading.one_row is not None:
        try:
            held = document_one_row.placed(view, held, reading.one_row)
        except NotComputed as lacking:
            lacks = [CalculationLack(name=lacking.operation, why="operation"), *limits]
            return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
        astray = [] if held is not None else [_ONE_ROW_UNREAD]
    chosen = [] if held is None else _relations(view, held, untold)
    if chosen:
        lacks = [*chosen, *limits]
        return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
    # Another statement, or a rule, that it carries out may take some rows from the formula.
    more = bool(carried) or list(stated.values()).count("computed") > 1
    same = _formula(d, named, reading, apart=more)
    by_code = _rows_left(view, rules, use, (d, *named), reading, answered)
    faults = [
        *_how_said(view, d, reading, whole),
        *_unanswered("statement", "`stated`, one against another with its number in `of`", stated),
        *_unanswered("rule", "`rules`", use),
        *by_code,
        *_always_left(rules, use, told, stated, answered.union(*(f.asks for f in by_code))),
        *_undated("`definition`", [(own_words(p),) * 2 for p in told], reading),
        *_undated("`rules`", [(r.words(), r.quote or r.says) for r in rules], reading),
        *_uncounted(
            view,
            "`definition`",
            [(own_words(p), "") for p in told],
            stated,
            (d, *named),
            reading,
            answered,
        ),
        *_uncounted(
            view, "`rules`", [(r.says, r.quote) for r in rules], use, (d, *named), reading, answered
        ),
        *([] if told else _own_uncounted(view, d, named, reading, answered)),
        *_numbers_unread(view, rules, use, (d, *named), reading, answered),
        *([] if same is not False else [_FORMULA_APART]),
        *([_COLUMN_ALONE] if _column_alone(d, reading) else []),
        *_filled(reading),
        *_numbers(
            view, d, named, reading, same is True, rules, [*done, *of_columns], named_codes, meant
        ),
        *_off_its_unit(view, reading, known),
        *([] if held is None else _names(view, d, named, reading, held)),
        *_called(reading, whole),
        # (A limit whose rows are gathered by no thing is told from no other.)
        *([] if astray else _called_by_two(view, reading, answered)),
        *_rest(reading, whole),
        *_values(view, d, named, reading, known, meant, [r.quote or r.says for r in carried]),
        *_dates_unsaid(reading, known, answered),
        *_quoted_of_another(view, reading),
        *_of_another(view, (d, *named), reading, rules, use, named_codes, answered),
        *_unheld(view, reading),
        *undated,
        *unsaid_of,
        *off_its_day,
        *astray,
        *_ever_unsaid(reading, whole),
        # (Of rows gathered by no thing, what they come to is not told.)
        *([] if astray else _days_added(view, reading, whole)),
        *_over_itself(view, reading),
        *([_ROUNDED] if any(map(digits_lost, reading.of_many())) else []),
        *([_DIVISOR_UNSAID] if _divisor_unsaid(reading, whole) else []),
        *_bases_unsaid(reading, whole, answered),
    ]
    if held is not None and (refused := unbound(view, held)) is not None:
        if refused[0] == "condition.one_row_order":  # nothing given says which row it is
            lacks = [CalculationLack(name=refused[1], why="operation"), *limits]
            return ReadCalculation(why="open", lacks=lacks, written_with=written_with)
        faults.append(Fault(refused[0], f"the catalog does not compute it: {refused[1]}"))
    elif held is not None and (untold_by := _untold_by_day(view, held)) is not None:
        said = f"the date in `from_day` does not tell the rows it counts: {untold_by}"
        faults.append(Fault("from_day_unread", said))
    if faults or held is None:
        return faults
    if about and (reading.labels is None or not _of_none(view, reading.labels, about, whole)):
        return ReadCalculation(why="open", lacks=limits, written_with=written_with)
    result = ReadCalculation(
        held=held.model_dump(mode="json"),
        left_out=_left_out(reading),
        grounds=_grounds(view, d, named, reading, shortened, whole),
        in_letters=_in_letters(reading, whole, _needed(reading, meant) | _of_dates(reading)),
        written_with=written_with,
        carried=_of_rules(held, theirs, rules, use, answered),
        checks=CHECKS,
        asked=[n for n, said in use.items() if said == "asked"],
        left_again=[n for n, r in enumerate(rules, 1) if r.always and use[n] == "asked"],
    )
    if record.pair is not None:
        from core.query.document_pairs import bind_pair

        pair = bind_pair(view, d.model_copy(update={"calculation": result}), named, record.pair)
        if pair is None:
            return ReadCalculation(why="pair_unverified", written_with=written_with)
        result.pair = pair
    return result


def _with_rows(reading: Reading, things: Gathered, anew: Anew | None) -> tuple[Reading, Gathered]:
    """A reading with the rows elsewhere that its limits keep things by, each where the limit
    stands among other conditions, and beside it those that every thing is kept by. Of one told
    anew of each month there are none of these: which month is said of a condition of the row."""
    condition, labels = reading.condition, reading.labels
    every = by_all(labels if labels is not None else condition, things.rows_in)
    if condition is not None:
        condition = in_place(condition, things.rows_in)
    if labels is not None:
        labels = in_place(labels, things.rows_in)
    if anew is not None and every:
        rows = [ConditionTree(thing_rows=x) for x in every]
        own = [condition] if condition is not None else []
        if isinstance(condition, ConditionTree) and condition.all_of:
            own = condition.all_of
        condition, every = ConditionTree(all_of=[*own, *rows]), []
    reading = replace(reading, condition=condition, labels=labels)
    return reading, replace(things, rows_in=tuple(every))


# What is asked of what EACH tells of a thing: of which of its rows it is.
_ANEW = "anew: of each"


def _told_anew(
    view: KnowledgeSnapshot, reading: Reading, words: str, answered: Set[str]
) -> tuple[Anew | str | None, list[Fault]]:
    """Of each of which the words tell anew what EACH tells of a thing (Record.anew), by the dates
    of its rows, with what of it does not hold; the clause itself, where no spec has it: a quarter
    or a year of a thing's rows, and rows of no date of their own. Where a thing is held to a
    number and the reading does not say that it is told anew, it is asked once: "three stays or
    more" of a month is not so of a year. Not of one that says its days itself (_says_its_days):
    asked of "three stays or more in the last 5 months", a reading that had them left them out."""
    said, limits = reading.record.anew, reading.limits
    if said is None:
        open_ = [x for x in limits if not (any_or_none(x) or x.of.ever or _says_its_days(x))]
        told = dict.fromkeys(x.of.sql for x in open_)
        if not told or _ANEW in answered:
            return None, []
        asked = (
            f"a thing is told by a number of its rows, {'; '.join(told)}, and nothing says of "
            "which rows. Where the words, or a rule, tell it of a thing anew for each month (or "
            "day, or week) by the rows of that one alone, say so in `anew`. Where they do not, "
            "write the same again"
        )
        return None, [Fault("anew_unsaid", asked, frozenset({_ANEW}))]
    if not limits:
        told_of_none = (
            "`anew` is of what EACH tells of a thing, in a condition or in classes, and there is "
            "none here. Which month or day the rows of a number are of is the question's to say: "
            "omit it"
        )
        return None, [Fault("anew_of_none", told_of_none)]
    clause = said.quote.strip()
    if not clause or not _written_in(clause, _flat(words)):
        return None, [Fault("misquoted", f"`anew` quotes what the words do not say: {clause!r}")]
    if any(x.of.ever for x in limits):
        both = (
            "what stands third in EACH says that every row counts, whenever it is of, and `anew` "
            f"that those of one {said.each} alone do: it is one or the other"
        )
        return None, [Fault("anew_ever", both)]
    if said.each == "quarter" or said.each == "year":
        return clause, []
    dates, faults = _dates_of_each(view, reading, said, words, answered)
    if dates is None:
        return clause, []
    return (None, faults) if faults else (Anew(said.each, dates), [])


def _says_its_days(limit: Limit) -> bool:
    """Whether what EACH tells of a thing says itself of which days its rows are: each aggregate
    in it is of the rows from a day on, by a date of their own. A last day alone ("due by today")
    leaves open how far back they go."""
    rows = limit.of.figures()
    return bool(rows) and all(any(_kept_from(c, m.table) for c in m.filters) for m in rows)


def _kept_from(c: Condition | ConditionTree, table: str | None) -> bool:
    """Whether a condition keeps the rows of a table from one day on: a day or a year written out,
    or a day counted from the one a question is asked."""
    if isinstance(c, Condition):
        value = c.value[0] if isinstance(c.value, list) and c.value else c.value
        if c.table != table or c.op not in (">=", ">", "=", "between"):
            return False
        part = split(c.column)
        return part[1] is _WHOLE_YEAR if part else _DAY_WRITTEN.match(str(value)) is not None
    if c.all_of:
        return any(_kept_from(x, table) for x in c.all_of)
    lasted = c.compared.expression.elapsed if c.compared is not None else None
    if c.compared is None or lasted is None:
        return False
    # So long after the day at least, or so long before it at most.
    for day, of, ops in (
        (lasted.start, lasted.end, (">=", ">", "=")),
        (lasted.end, lasted.start, ("<=", "<", "=")),
    ):
        if (day.today or day.day is not None) and c.compared.op in ops:
            return {x.table for _, x in _walk(of) if isinstance(x, ColumnRef)} == {table}
    return False


# A day as a condition on a date writes it, and the part of a date that says which days alone.
_DAY_WRITTEN, _WHOLE_YEAR = re.compile(r"\d{4}-\d{2}-\d{2}"), PARTS["year"]


def _dates_of_each(
    view: KnowledgeSnapshot,
    reading: Reading,
    said: ToldAnew,
    words: str,
    answered: Set[str],
) -> tuple[dict[str, str] | None, list[Fault]]:
    """By each table whose rows EACH gathers the date that says which month a row of it is of, as
    `anew` names it or as the only one it has; None where one has none. Of several that the words
    do not name the one meant is asked."""
    reader = Reader(view, reading.record.through)
    rows = dict.fromkeys(m.table for x in reading.limits for m in x.of.figures() if m.table)
    names = {t.id: t.name for t in view.tables}
    dates: dict[str, str] = {}
    for one in said.dates:
        try:
            at = reader.column(one)
        except (NotRead, NotComputed) as unread:
            return {}, [Fault("anew_undated", f"a date in `anew` is not read: {unread}")]
        no_date = at.table not in rows or told_as(view, at.table, at.column) is None
        if no_date or dates.setdefault(at.table, at.column) != at.column:
            of = ", ".join(names[t] for t in rows)
            told = f"`dates` of `anew` holds one date of each table EACH gathers the rows of ({of})"
            return {}, [Fault("anew_undated", f"{told}, and {one} is none of those")]
    faults = []
    for table in rows:
        columns = [c.name for c in view.table(table).columns]
        those = [c for c in columns if told_as(view, table, c) is not None]
        if not those:
            return None, []
        if len(those) > 1 and table not in dates:
            told = f"`dates` of `anew` names no date of {names[table]}, which has several: "
            faults.append(Fault("anew_undated", told + ", ".join(those)))
            continue
        day = dates.setdefault(table, those[0])
        others = [c for c in those if c != day]
        asked = f"anew: {table}.{day}"
        if others and asked not in answered and not told_by_name(view, table, day, others, [words]):
            told = (
                f"{names[table]} has more dates than {day} ({', '.join(others)}), and the words do "
                f"not name the one that says which {said.each} a row is of. Where they do not say, "
                "ask it in `missing`. Where they do, in other words, write the same again"
            )
            faults.append(Fault("anew_date", told, frozenset({asked})))
    return dates, faults


# What is asked of rows told as they stood on a day, of a table with a row for each day.
_STOOD = "on a day: of which table"


def _on_a_day(
    view: KnowledgeSnapshot, reading: Reading, words: str, answered: Set[str]
) -> tuple[str, list[Fault]]:
    """The clause by which the words tell rows as they stood on a day, of a table that keeps what
    is so now (Record.on_a_day), and what of it does not hold to them. "Those in use at the end of
    the month" are not those in use today, and nothing the table holds says who they were."""
    said = (reading.record.on_a_day or "").strip()
    if not said:
        return "", []
    if not _written_in(said, _flat(words)):
        return "", [Fault("misquoted", f"`on_a_day` quotes what the words do not say: {said!r}")]
    read_ = {table for table, _ in reading.columns()}
    read_ |= {m.table for made in reading.of_many() for m in made if m.table is not None}
    daily = [f"{t.name}.{min(days_of(t))}" for t in view.tables if t.id in read_ and days_of(t)]
    if not daily or _STOOD in answered:
        return said, []
    told = (
        f"a row of each thing for each day is held by {', '.join(daily)}: how it stood on a day is "
        "told by the rows of that day, and `on_a_day` is omitted. Which day is meant is the "
        "question's to say, or a condition on that date where the words name it. Where what stood "
        "so is of another table, write the same again"
    )
    return "", [Fault("day_by_day", told, frozenset({_STOOD}))]


def _of_rules(
    held: HeldDefinition,
    theirs: str,
    rules: Sequence[Rule],
    use: Mapping[int, str],
    answered: Set[str] = frozenset(),
) -> list[int]:
    """The rules something of a calculation is of, by their numbers: each it carries out, and each
    that writes what it says beside its numbers, the clause of the day it is counted from and the
    names of its figures, where neither the words of the definition (`theirs`) nor a rule of its
    own document do. What it asks of a class without a limit is in the reading's own words, and
    may be of any.

    One said to be carried out until its numbers were asked of (_numbers_unread) is among them
    whatever its use is said to be since: told that the calculation has none of them, a reading
    writes the same SQL and calls the rule that chose its column one that changes nothing. Who
    may see what is computed, and what is told beside it, are of these rules."""
    if held.open_classes:
        return [*range(1, len(rules) + 1)]
    own = _flat("\n".join([held.term, theirs, *(r.words() for r in rules if not r.of)]))
    told = [m.label for m in held.measures] + ([] if held.since is None else [held.since.says])
    others = [said for said in told if not _written_in(said, own)]

    def writes_one(rule: Rule) -> bool:
        words = _flat(rule.words())
        return any(_written_in(said, words) for said in others)

    return [
        n
        for n, rule in enumerate(rules, 1)
        if use[n] == "computed" or _numbers_of(n) in answered or writes_one(rule)
    ]


def _with_no_zero_unsaid(reading: Reading, words: str) -> Reading:
    """`reading` with no number for the rows its figure gives a 0 that no words write. "The fee of
    a finished repair, less its discount" says nothing of one not finished: a 0 there adds up to
    the same, and is one more number for an average to be of. Left as they are: a number written
    and not read of the row (whether something is so is 1, else 0), and one whose rows are told by
    itself alone, as where it is missing (COALESCE), or below 0."""
    case = None if reading.figure is None else reading.figure.case
    if case is None or case.otherwise is None or case.otherwise.number != 0:
        return reading
    if any(
        b.then.number is not None or {*_read_columns(b.when)} <= {*_read_columns(b.then)}
        for b in case.branches
    ):
        return reading
    if _ZERO in _said(words) or any(n.value == 0 for n in _spelled(reading, words)):
        return reading
    of_those = Expression(case=case.model_copy(update={"otherwise": None}))
    return replace(reading, figure=of_those)


def _of_the_word(record: Record, word: str) -> Record:
    """A record of one class, called by the word itself, as the rows the word means: a class is
    what a row is called beside those of another ("Grade: A from 80 on, B below"), and what a
    page defines one by one, each in a line of its own, is no other thing for being a grade.
    The class stays beside, a number of its name being the name's as the words write it."""
    if record.kind != "classes" or len(record.classes) != 1:
        return record
    [only] = record.classes
    if only.unset or _of_the_rest(only) or _letters(only.name) != _letters(word):
        return record
    return record.model_copy(update={"kind": "condition", "condition": only.condition})


def _of_the_rules(
    record: Record, of: Sequence[DocumentDefinition], rules: Sequence[Rule]
) -> Record:
    """A record with each clause it leaves out as the words have it. A rule is shown from where its
    paragraph begins (Rule.before), and who leaves one out copies the line it stands in, with the
    bar of its table or what the paragraph is of, which are no words of the rule: the clause is
    what it says of the rules there. One that says nothing of them is none: what stands before a
    rule tells where that stands, and nothing is asked of it. Told back as no words of theirs, such
    clauses were in one telling of four (2026-12-29)."""
    from core.query.definition_choice import word_forms

    theirs = [words for o in of for words in (own_words(o), *word_forms(o.word))]
    left_out: list[LeftOut] = []
    for clause in record.left_out:
        shown = [r.shown() for r in rules if clause.quote in r.shown()]
        if not shown or any(clause.quote in words for words in theirs):
            left_out.append(clause)
            continue
        said: dict[str, None] = {}
        for passage in shown:
            start = passage.index(clause.quote)
            for own in (r.quote or r.says for r in rules):
                if (at := passage.find(own)) >= 0:
                    until = min(start + len(clause.quote), at + len(own))
                    said[passage[max(start, at) : until].strip()] = None
        left_out += [clause.model_copy(update={"quote": x}) for x in said if _letters(x)]
    return record.model_copy(update={"left_out": left_out})


def _as_text(error: Any) -> bool:
    """A field of a list or an object written as its JSON text."""
    given = error.get("input")
    return isinstance(given, str) and given.strip()[:1] in {"{", "["}


def _held(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    things: Gathered | None = None,
    since: Since | None = None,
) -> HeldDefinition:
    words = "; ".join([quoted_words(d), *(o.formula for o in named if o.formula)])
    if things is not None:
        table = things.table
    elif reading.measures:
        table = next(m.table for m in reversed(reading.measures) if m.table)
    else:
        table = _whose_rows(view, reading, words)
    condition = reading.condition
    if reading.record.kind == "condition" and condition is None and reading.one_row:
        condition = ConditionTree(one_row=reading.one_row)
    return HeldDefinition(
        id=document_id(d.document_id, d.word),
        term=d.word,
        kind=reading.record.kind,  # type: ignore[arg-type]
        table=table,
        figure=reading.figure,
        condition=condition,
        rows_in=[] if things is None else list(things.rows_in),
        labels=reading.labels,
        open_classes=reading.record.open_classes,
        measures=list(reading.measures),
        over=None if things is None else things.over,
        since=since,
        words=words,
        whole=True,
    )


def _with_one_row(reading: Reading) -> CalculationLack | None:
    """What stands beside the one row of each thing and no question computes of it alone: things
    kept by what their many rows come to, and a day from which on rows are counted so."""
    if reading.one_row is None:
        return None
    said = [x.of.sql for x in reading.limits] + [x.quote for x in reading.record.dated]
    return CalculationLack(name=said[0], why="operation") if said else None


def _one_row_astray(
    view: KnowledgeSnapshot,
    reading: Reading,
    words: Words,
    given: Sequence[str],
    answered: Set[str],
) -> list[Fault]:
    """What of the one row told of each thing does not hold to the words (core.query.
    document_one_row), each statement and rule of them by itself (`given`), and what is asked of
    it once."""
    row, said = reading.one_row, reading.record.one_row
    if row is None or said is None:
        return []
    quote, among = _letters(said.quote), _letters(said.among_said or "")
    holding = [x for x in given if quote and quote in _letters(x)]
    if not holding:
        told = (
            f"`one_row` quotes what the words do not say: {said.quote!r}. The clause that says one "
            "of a thing's several rows counts is copied exactly from the definition, one of "
            "`others` or a rule said to be computed; where none says so, `one_row` is omitted"
        )
        return [Fault("misquoted", told)]
    if row.among and not among:
        told = (
            "`among` of `one_row` leaves rows out before the one is picked, and `among_said` "
            "quotes no clause that says they cannot be it. What that row has to be once it is "
            "picked is a condition of the calculation"
        )
        return [Fault("one_row_among_unsaid", told)]
    if row.among and among not in _letters(words.whole):
        told = f"`among_said` quotes what the words do not say: {said.among_said!r}"
        return [Fault("misquoted", told)]
    read_ = {*reading.columns()}
    found = document_one_row.astray(view, row, [said.quote, *holding], words, read_, answered)
    found = found or document_one_row.undecided(view, row, reading.parts())
    asked = {document_one_row.BY_SIZE}
    return [Fault(code, told, frozenset(asked & {code})) for code, told in found]


_ONE_ROW_UNREAD = Fault(
    "one_row_unread",
    "nothing the calculation counts is a row of the table in `one_row`, or belongs to one of its: "
    "what is counted of each thing is written on that table, and where its several rows change "
    "nothing of the number, `one_row` is omitted",
)


def _read_columns(part: BaseModel) -> Iterator[tuple[str, str]]:
    """Each column a part of a calculation reads, as its table and its name, in order: none of
    the numbers of each thing a figure is made of, which are read where they are made."""
    for _, m in _walk(part):
        table, column = getattr(m, "table", None), getattr(m, "column", None)
        if isinstance(m, OneRow):
            yield from ((m.table, name) for name in m.columns())
        if isinstance(table, str) and isinstance(column, str) and table != OVER:
            yield table, column


def _whose_rows(view: KnowledgeSnapshot, reading: Reading, words: str) -> str:
    """The table whose rows a figure, a condition or a class is of, by one rule whoever wrote it: of
    the tables whose columns it reads, one from whose row each other's is reached. Of several
    (the parts of one record, a row each) the one most of its columns are of, then the one
    its words name first. The model's own choice among them is no part of what the words say:
    two readings of one calculation differed by it alone (2026-12-23: 4 of 114)."""
    from core.query.plan.resolve_tables import candidate_paths

    columns: dict[str, set[str]] = {}
    for table, column in reading.columns():
        columns.setdefault(table, set()).add(column.rpartition(".")[2].casefold())
    whole = [t for t in columns if all(o == t or candidate_paths(view, t, o) for o in columns)]
    if not whole:
        return next(iter(columns), "")
    said = words.replace("\\", "").casefold()

    def said_at(table: str) -> int:
        return min((at for c in columns[table] if (at := said.find(c)) >= 0), default=len(said))

    return min(whole, key=lambda t: (-len(columns[t]), said_at(t), t))


def _rooted(held: HeldDefinition) -> Iterator[tuple[str, BaseModel]]:
    """Each part of a calculation with the table whose rows it is read on, and with each the
    date that says from which day on they are counted so."""
    if held.over is not None:
        yield from ((m.table, m) for m in held.over.measures if m.table is not None)
        yield from ((held.table, d) for d in held.over.dimensions)
    elif held.measures:
        yield from ((m.table, m) for m in held.measures if m.table is not None)
    else:
        found = held.figure if held.figure is not None else held.condition or held.labels
        if found is not None:
            # (What it asks of the thing's rows elsewhere is read on those.)
            yield held.table, of_the_row(found, held.table)
        yield from ((r.table, r) for r in held.of_things())
    if held.since is not None:
        roots = [m.table for m in held.measures if m.table is not None] or [held.table]
        yield from ((root, held.since.rows) for root in dict.fromkeys(roots))


def _paths(
    view: KnowledgeSnapshot, rooted: Iterable[tuple[str, BaseModel]]
) -> dict[tuple[str, str], list[Any]]:
    """The relations each other table's column of a calculation's parts (_rooted) could be read
    through, by the table it is read on and its own."""
    from core.query.plan.resolve_tables import candidate_paths

    known = {t.id for t in view.tables}
    found: dict[tuple[str, str], list[Any]] = {}
    for root, part in rooted:
        for _, m in _walk(part):
            to = getattr(m, "table", None)
            if isinstance(to, str) and to != root and {to, root} <= known:
                found.setdefault((root, to), list(candidate_paths(view, root, to)))
    return found


def one_relation(
    view: KnowledgeSnapshot,
    a: Iterable[tuple[str, BaseModel]],
    b: Iterable[tuple[str, BaseModel]],
) -> bool:
    """Whether the parts of two calculations, each with the table it is read on (_rooted), read
    every other table's column by the same relations. Relations that take each row to one row
    are one (resolve_tables.relationships)."""
    from core.query.plan.resolve_tables import relationships

    def ways(rooted: Iterable[tuple[str, BaseModel]]) -> dict[tuple[str, str], set[Any]]:
        found: dict[tuple[str, str], set[Any]] = {}
        for ends, read in _relations_read(view, [*rooted]).items():
            same = [
                frozenset(tuple(j.id for j in chain) for chain in group)
                for group in relationships(view, *ends)
            ]
            found[ends] = {next((g for g in same if way in g), way) for way in read}
        return found

    return ways(a) == ways(b)


def _read_by(
    view: KnowledgeSnapshot, held: HeldDefinition
) -> dict[tuple[str, str], set[tuple[str, ...]]]:
    """The relation each other table's column of a calculation is read by, by the table it is
    read on and its own: the one it names, else the one the catalog has, or each of several."""
    return _relations_read(view, [*_rooted(held)])


def _relations_read(
    view: KnowledgeSnapshot, rooted: Sequence[tuple[str, BaseModel]]
) -> dict[tuple[str, str], set[tuple[str, ...]]]:
    paths = _paths(view, rooted)
    found: dict[tuple[str, str], set[tuple[str, ...]]] = {}
    for root, part in rooted:
        for _, m in _walk(part):
            ends = (root, getattr(m, "table", None) or "")
            if ends in paths:
                named = tuple(getattr(m, "via", None) or ())
                found.setdefault(ends, set()).update([named] if named else map(tuple, paths[ends]))
    return found


def _told_through(through: Sequence[Through], whole: str) -> tuple[list[Through], set[str]]:
    """The tables read through a relation of their own, each naming it only where the words
    (`whole`) tell it; and those read through several, one of them told by no words: naming none,
    it would be the other."""
    words = _flat(whole)
    told = {(x.table, *x.via) for x in through if x.said.strip() and _written_in(x.said, words)}
    several = {x.table for x in through for y in through if x.table == y.table and x.via != y.via}
    untold = {x.table for x in through if (x.table, *x.via) not in told}
    named = [x.model_copy(update={} if (x.table, *x.via) in told else {"via": []}) for x in through]
    return named, several & untold


def _relations(
    view: KnowledgeSnapshot, held: HeldDefinition, untold: Collection[str] = ()
) -> list[CalculationLack]:
    """The relations a calculation reads another table's column through where the catalog
    has several, or the reading does and tells not each by its words (`untold`): which is meant
    is not the model's to choose, nor the shortest's."""
    names = {t.id: t.name for t in view.tables}
    return [
        CalculationLack(name=f"{names[root]} → {names[to]}", why="which_join")
        for (root, to), paths in _paths(view, _rooted(held)).items()
        if len(paths) > 1 or to in untold
    ]


def _through(view: KnowledgeSnapshot, held: HeldDefinition) -> set[str]:
    """The tables the relations of a calculation pass through."""
    joins = {j.id: j for j in view.joins}
    return {
        table
        for paths in _paths(view, _rooted(held)).values()
        for path in paths
        for j in path
        for table in (joins[j].child_table, joins[j].parent_table)
    }


# ---- what says it is computed --------------------------------------------------------

_NONE_SAY = (
    "Words that only say what a thing or a piece of work is, what it is for, or that another "
    "figure is not to be mixed with this one have no calculation: kind is then none, and "
    "`missing` asks what is counted, and how"
)


def _how_said(
    view: KnowledgeSnapshot, d: DocumentDefinition, reading: Reading, whole: str
) -> list[Fault]:
    """What is wrong with the clause quoted as saying how the number is made, or which rows are
    meant (`says_how`): none is quoted, or only the word itself; no words given write it; or
    the reading leaves it out as no part of the number. The word says it alone where a code it
    reads is called so ("Spare", of a machine in state S)."""
    if reading.record.kind == "classes" or formulas_written(d.parts):
        return []
    clause = reading.record.says_how or ""
    pieces = [x for x in map(_letters, re.split(r"\.{3}|\u2026", clause)) if x]
    read_ = {*reading.columns()}
    codes = {
        _letters(label.meaning)
        for t in view.tables
        for c in t.columns
        if (t.id, c.name) in read_
        for label in c.value_labels.values()
    }
    word = _letters(d.word)
    if pieces == [word] and word in codes:
        return []
    if all(x in word for x in pieces):
        told = (
            "nothing is quoted in `says_how`: copy there exactly the clause of the definition, of "
            "`others` or of a rule said to be computed that says how the number is made, which "
            f"rows are meant, or what the column that holds it measures. {_NONE_SAY}"
        )
        return [Fault("how_unsaid", told)]
    given = _letters(whole)
    if not all(x in given for x in pieces):
        told = (
            f"`says_how` quotes what the words do not say: {clause!r}. It is copied exactly from "
            "the definition, one of `others` or a rule said to be computed"
        )
        return [Fault("how_misquoted", told)]
    aside = [*reading.record.left_out, *reading.record.dated]
    if any(all(x in _letters(o.quote) for x in pieces) for o in aside):
        told = (
            "the clause in `says_how` is quoted in `left_out` or in `from_day` too, as no part of "
            f"the number: it is one or the other. {_NONE_SAY}"
        )
        return [Fault("how_left_out", told)]
    return []


_FILLED_UNSAID = Fault(
    "filled_unsaid",
    "all the condition says is that something is recorded in a column, and `filled` does not say "
    "whether the words tell rows by it. It is `which_rows` where the clause in `says_how` says "
    "that a row is meant because that is recorded of it. Where the words only say what a value "
    "is, what it is called or what it is for, it is `what_it_is`, and there is no such "
    "condition: kind is none",
)
_ONLY_FILLED = Fault(
    "only_filled",
    "the words say what a value is, and that something is recorded there tells no rows apart as "
    "they do. Write what they say of the rows; where they say nothing of which rows are meant, "
    "kind is none, and `missing` asks it",
)


def _filled(reading: Reading) -> list[Fault]:
    """What is wrong with rows told by no more than that something is recorded of them: the
    reading does not say that the words tell rows by it, or says that they do not. "A changed
    belt is one with the day of its change" tells which belts are; "the belt note is what the
    fitter writes of it" says what a value is, and was read as the belts with a note."""
    if reading.condition is None or reading.limits or not _by_what_is_filled(reading.condition):
        return []
    says = reading.record.filled
    return [] if says == "which_rows" else [_ONLY_FILLED if says else _FILLED_UNSAID]


def _by_what_is_filled(rows: Condition | ConditionTree, so: bool = True) -> bool:
    """Whether all that tells rows apart is that columns hold something (`so`), or that they
    hold nothing: an empty text is nothing too."""
    if isinstance(rows, Condition):
        ways = (("is not null", ""), ("!=", "")) if so else (("is null", ""), ("=", ""))
        return (rows.op, rows.value) in ways
    each = [*rows.all_of, *rows.any_of, *rows.none_of]
    return bool(each) and all(_by_what_is_filled(x, so != bool(rows.none_of)) for x in each)


def _held_by_what_is_filled(read: ReadCalculation) -> bool:
    if read.held is None:
        return False
    held = HeldDefinition.model_validate(read.held)
    rows = held.condition
    return rows is not None and not held.rows_in and _by_what_is_filled(rows)


# ---- the rules -----------------------------------------------------------------------


def _side_by_side(word: str, others: Iterable[str]) -> list[str]:
    """The words of `others` that a word is, one beside another with a mark between them ("births
    / deaths"): each has a number of its own, by its own definition, and this one has none. None
    where anything else stands there, a sum's sign among it: a short form in brackets is a name of
    the same thing, and a word of two words is one. (Of a share that is called by its two words
    alone, no more is known than of these: it is left its words as well.)"""
    rest, found = _flat(word), dict[int, str]()
    for other in sorted({_flat(o) for o in others} - {rest, ""}, key=len, reverse=True):
        if (at := rest.find(other)) >= 0:
            found[at] = other
            rest = f"{rest[:at]}{chr(0) * len(other)}{rest[at + len(other) :]}"
    marks = {unicodedata.category(c) for c in rest if c != chr(0) and not c.isspace()}
    return [found[at] for at in sorted(found)] if marks == {"Po"} and len(found) > 1 else []


def _several_numbers(word: str, measures: Sequence[Written]) -> list[str]:
    """What each number of a definition is called, where its words tell several ("the guests who
    came and how often they did"). A reading writes them one after another; the definition's is
    the last, and what that is made of nothing of was dropped without a word. Not where the last
    is called by the word itself: what stands beside it then is a part, written and not used."""
    from core.query.definition_choice import word_forms

    if len(measures) < 2:
        return []
    first: dict[str, int] = {}
    for n, m in enumerate(measures):
        first.setdefault(m.label.strip().casefold(), n)
    used = [len(measures) - 1]
    for n in used:
        named = (first.get(name.strip().casefold()) for name in _LABEL.findall(measures[n].sql))
        used += [at for at in dict.fromkeys(named) if at is not None and at not in used]
    beside = [m.label for n, m in enumerate(measures) if n not in used]
    of_it = {_letters(form) for form in (word, *word_forms(word))}
    if not beside or _letters(measures[-1].label) in of_it:
        return []
    return [*beside, measures[-1].label]


# A measure named in the SQL of another, by its label.
_LABEL = re.compile(r'"([^"]+)"')


def _uses(given: int, answers: Sequence[RuleUse | StatementUse]) -> dict[int, str]:
    """What the reading does with each rule (or statement) given, by its number: nothing
    said of one it leaves out, answers two ways, or puts against none of the others."""
    said: dict[int, set[str]] = {n: set() for n in range(1, given + 1)}
    for a in answers:
        if a.n in said:
            said[a.n].add("" if a.use == "against" else a.use)
    return {n: next(iter(uses)) if len(uses) == 1 else "" for n, uses in said.items()}


def _unwritten(given: Sequence[str], use: dict[int, str]) -> list[CalculationLack]:
    """The words that change the number and are not written: what it needs to be one."""
    return [
        CalculationLack(name=words, why="operation")
        for n, words in enumerate(given, 1)
        if use[n] == "unwritten"
    ]


def _unanswered(what: str, where: str, use: dict[int, str]) -> list[Fault]:
    left = [n for n, said in use.items() if not said]
    if not left:
        return []
    numbers = ", ".join(map(str, left))
    return [
        Fault(
            f"{what}_unanswered",
            f"each {what} is answered once in {where}: say the use of {numbers}",
        )
    ]


def _apart(
    d: DocumentDefinition,
    told: Sequence[DocumentDefinition],
    record: Record,
    headings: Mapping[str, str],
) -> list[CalculationLack]:
    """The statements of the word a reading found against each other, as its owner is asked
    of them: the question, and both as the document writes them. Neither is taken."""
    asked: dict[tuple[int, int], str] = {}
    for a in record.stated:
        pair = (min(a.n, a.of or 0), max(a.n, a.of or 0))
        if a.use == "against" and pair[0] >= 1 and pair[0] < pair[1] <= len(told):
            asked[pair] = asked.get(pair) or " ".join(a.asks.split())
    return [
        CalculationLack(
            name=d.word,
            why="other",
            asks="\n".join(
                [
                    *([ask] if ask else []),
                    *(_quoted(told[n - 1], headings) for n in pair),
                ]
            ),
        )
        for pair, ask in asked.items()
    ]


def _quoted(statement: DocumentDefinition, headings: Mapping[str, str]) -> str:
    """A statement as its owner is shown it: under its heading, as the document writes it."""
    at = _under(statement, headings)
    return (f"[{at}] " if at else "") + f"\u201c{' '.join(own_words(statement).split())}\u201d"


def _counted_by(reading: Reading) -> set[date]:
    """The days a condition of the reading is on, or a time is counted from or to, and those
    beside them: until the 31st is before the 1st. Of a month or a year, those it begins and
    ends at."""
    within = [m for p in reading.parts() for _, m in _walk(p)]
    conditions = [m for m in within if isinstance(m, Condition)]
    on = {day for m in conditions for v in _each(m.value) if (day := day_of(v))}
    on |= {m.day for m in within if isinstance(m, Moment) and m.day is not None}
    on |= document_dates.days_of(document_dates.kept_by(reading.parts(), reading.dates))
    return {day + timedelta(days=n) for day in on for n in (-1, 0, 1)}


def _undated(where: str, given: Sequence[tuple[str, str]], reading: Reading) -> list[Fault]:
    """The rules (or statements) that say a day, each with the document's own words of it,
    where no condition is on it (_counted_by) and it is not said to be of no effect, by the day
    or by all the document says there: what holds from a day on, carried out for every row or
    for none, counts one side of it by the other's rule."""
    quotes = [x.quote for x in reading.record.aside]
    clear = _days("\n".join(quotes)) | _counted_by(reading)
    aside = [_letters(quote) for quote in quotes]
    left = {
        n: next(_dated(words))[0]
        for n, (words, own) in enumerate(given, 1)
        if (days := _days(words))
        and not days & clear
        # The day may stand in the analysis's words alone, and the clause it is of be left out.
        and not any(_letters(own) in clause for clause in aside)
    }
    if not left:
        return []
    each = ", ".join(f"{n} ({day})" for n, day in left.items())
    return [
        Fault(
            "rule_undated",
            f"no condition is on the day said by {each} of {where}: the rows before it and "
            "those from it are each counted by their own rule, through a condition on the date "
            "that puts a row in its period. Where the words say of the rows that they are counted "
            "so from that day on, and nothing given says how those before it are, tell it in "
            "`from_day`. Where the day changes nothing of the number, quote the clause that says "
            "it in `left_out`, copied exactly; where it does and cannot be written, the use is "
            "unwritten",
        )
    ]


def _from_day(view: KnowledgeSnapshot, reading: Reading) -> tuple[Since | None, list[Fault]]:
    """From which day on the words count rows so (Record.from_day), as the rows from it on, or
    what is wrong with it: a day its clause does not write, a date the catalog holds none of, or
    a calculation that counts by the day already. Whether the clause is theirs is asked with the
    others that are no part of the number (_numbers)."""
    said = reading.record.from_day
    if said is None:
        return None, []
    day = day_of(said.day.strip())
    if day is None or day not in _days_said(said.quote):
        told = (
            f"`from_day` says {said.day!r}, and its clause writes no such day: {said.quote!r}. It "
            "is a day the clause writes with its year, or the first of a month it writes so. A "
            "clause of no day is of no `from_day`: what it leaves open goes to `missing`"
        )
        return None, [Fault("from_day_unsaid", told)]
    if day in _counted_by(reading):
        told = (
            f"a condition of the calculation is on {day}, the day in `from_day`. Where something "
            "given says how the rows before it are counted, each side is written by its own rule "
            "and `from_day` is omitted; where nothing does, the calculation is written for every "
            "row, with no condition on that day"
        )
        return None, [Fault("from_day_twice", told)]
    try:
        rows = Reader(view, reading.record.through).rows(f"{said.column} >= DATE '{day}'")
    except (NotRead, NotComputed) as unread:
        return None, [Fault("from_day_unread", f"the date in `from_day` is not read: {unread}")]
    if not isinstance(rows, Condition) or told_as(view, rows.table, rows.column) is None:
        told = f"`column` of `from_day` is one column that holds a date: {said.column!r} is none"
        return None, [Fault("from_day_unread", told)]
    return Since(rows=rows, says=said.quote), []


def _untold_by_day(view: KnowledgeSnapshot, held: HeldDefinition) -> str | None:
    """Why the rows from the day on that a calculation is counted from cannot be told from those
    before, as a person may ask for them alone (in_force.only_from)."""
    if held.since is None:
        return None
    try:
        refused = unbound(view, only_from(held))
    except ValidationError:
        return "with that day it is of more conditions than one calculation holds"
    return None if refused is None else refused[1]


def _rows_left(
    view: KnowledgeSnapshot,
    rules: Sequence[Rule],
    use: Mapping[int, str],
    defined: Sequence[DocumentDefinition],
    reading: Reading,
    answered: Set[str],
) -> list[Fault]:
    """The rules on which rows the word counts (Rule.counts) that a reading leaves to whoever
    asks, where they name a code as the documents call it and the calculation reads no column
    holding one of that name: that "those called off are left out" was said to be the question's
    to say, and they were counted. Whoever asks says the period and the group, and is told of no
    such row. The name may be said in passing all the same: a reading asked of it that says so
    again is taken at its word."""
    named = _codes_unread(view, defined, reading)
    found = {
        n: [name for name in named((r.says, r.quote)) if f"{_left_of(n)}{name}" not in answered]
        for n, r in enumerate(rules, 1)
        if r.counts and use[n] == "asked"
    }
    told = "; ".join(f"{n}: {', '.join(names)}" for n, names in found.items() if names)
    if not told:
        return []
    return [
        Fault(
            "rows_left",
            f"rules said to be `asked` by which the document says which rows this word counts, "
            f"and the calculation reads no column that holds the codes named there ({told}). "
            "Where such a rule takes rows away, whoever asks is not told of them: write it as a "
            "condition on that column, its use `computed`. Where it takes none away from the "
            "number, its use stays as it is",
            frozenset(f"{_left_of(n)}{name}" for n, names in found.items() for name in names),
        )
    ]


def _left_of(n: int) -> str:
    """What is asked of a rule left to whoever asks by the name of a code begins with this."""
    return f"left {n}: "


def _always_left(
    rules: Sequence[Rule],
    use: Mapping[int, str],
    told: Sequence[DocumentDefinition],
    stated: Mapping[int, str],
    answered: Set[str],
) -> list[Fault]:
    """The rules that are so of the word whatever is asked (Rule.always), and the statements of
    the word itself (`told`), that a reading leaves to whoever asks: which rows are not counted,
    and what the word is. They name the day and the group, and are told of no such rule: "one
    called off has no grade" names no code (_rows_left), was said to be theirs to say by both
    readings, and those were graded. A sentence that says what the word is may say no more than
    by which day it is counted, all the same: a reading is asked once, of all of them together,
    and one that writes the same again is taken at its word."""
    if _ALWAYS in answered:
        return []
    by_code = {n for n in use if any(asked.startswith(_left_of(n)) for asked in answered)}
    each = [
        (use[n], f"rule {n}", r.says)
        for n, r in enumerate(rules, 1)
        if r.always and n not in by_code
    ]
    each += [(stated[n], f"statement {n}", own_words(p)) for n, p in enumerate(told, 1)]
    left = [f"{which}: {_start(words)}" for said, which, words in each if said == "asked"]
    if not left:
        return []
    return [
        Fault(
            "always_left",
            "said to be `asked`, and the document says of this very word by it which rows are not "
            f"counted, or what the word is ({'; '.join(left)}). Whoever asks says a day, a period "
            "and what to group by, and is told of none of these. Where the number would be another "
            "by one, the calculation carries it out, its use `computed`: rows are left out by a "
            "condition, and a number of several is made of each one's as it says. Where all it "
            "says is by which day or group a row is counted, or how the number is shown, its use "
            "stays as it is: write the same again",
            frozenset({_ALWAYS}),
        )
    ]


# What is asked of the rules, and of the word's own statements, that are so whatever is asked.
_ALWAYS = "rules: so whatever is asked"


def _start(words: str) -> str:
    """The first of some words, enough to tell them by."""
    words = " ".join(words.split())
    return words if len(words) <= _TOLD_BY else f"{words[:_TOLD_BY]}…"


_TOLD_BY = 120


def _uncounted(
    view: KnowledgeSnapshot,
    where: str,
    given: Sequence[tuple[str, str]],
    use: dict[int, str],
    defined: Sequence[DocumentDefinition],
    reading: Reading,
    answered: Set[str],
) -> list[Fault]:
    """The rules (or statements) said to be carried out that name a code as the documents
    call it, where the calculation reads no column holding a code of that name: "those
    called off are left out" is not done by one that never looks whether a stay was. `given`:
    each as the analysis words it, and in the document's own words where those are others.

    The name may be said in passing, or be a common word ("expected"), which no code can tell: a
    reading asked of it that says again it carries the rule out is taken at its word."""
    named = _codes_unread(view, defined, reading)
    found = {
        n: [name for name in named(ways) if f"{n} of {where}: {name}" not in answered]
        for n, ways in enumerate(given, 1)
        if use[n] == "computed"
    }
    told = "; ".join(f"{n} of {where}: {', '.join(names)}" for n, names in found.items() if names)
    if not told:
        return []
    return [
        Fault(
            "rule_uncounted",
            f"said to be computed, and the calculation reads no column that holds the codes "
            f"named there ({told}). Write what is said of them as a condition on that column. "
            "Named in passing, the clause is quoted in `left_out`; a rule the number is the "
            "same without is unchanged, and one that changes it and cannot be written, "
            "unwritten",
            frozenset(f"{n} of {where}: {name}" for n, names in found.items() for name in names),
        )
    ]


def _own_uncounted(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    answered: Set[str],
) -> list[Fault]:
    """The codes a definition of one statement names itself ("the sum of the fees, but for those
    called off"), of the tables its calculation reads and in no column it does: a number left
    out is told back (`_numbers`), and so is this, once as of a rule (`_uncounted`). Of several
    statements each is answered for. What another table's codes are called is said in passing far
    more often than of a row."""
    of = {table for p in reading.parts() for table, _ in _read_columns(p)}
    names = _codes_unread(view, (d, *named), reading, of)((own_words(d), ""))
    names = [name for name in names if f"its own: {name}" not in answered]
    if not names:
        return []
    return [
        Fault(
            "code_uncounted",
            f"its own words name codes of a table it reads, and it reads no column that holds "
            f"them ({', '.join(names)}). Write what is said of them as a condition on that "
            "column. Where they are named in passing, the clause is quoted in `left_out`",
            frozenset(f"its own: {name}" for name in names),
        )
    ]


def _numbers_unread(
    view: KnowledgeSnapshot,
    rules: Sequence[Rule],
    use: Mapping[int, str],
    defined: Sequence[DocumentDefinition],
    reading: Reading,
    answered: Set[str],
) -> list[Fault]:
    """The rules that tell a step of the computing (Rule.steps) and are said to be carried out,
    where the calculation has none of the numbers they write: "the fees are kept in small units:
    100 are one crown" was said to be computed and the fees were added up as they stand, a hundred
    times what they are. A number of the rule is one that both ways to say it write: what else the
    document's sentence says is another rule's. A 1 and a 0 are carried out by a calculation's
    shape as well ("counted as 1"), and a day is looked for by itself (_undated).

    Such a number may be said in passing ("see part 4.2", "graded from 0 to 50"), which no code
    can tell: a reading is asked once, of all of them together, and one that writes the same again
    is taken at its word."""
    from core.query.definition_choice import word_forms

    if _STEPS_NUMBERS in answered:
        return []
    names = {f for o in defined for f in word_forms(o.word)}
    counted = _counted_by(reading)
    left: dict[int, str] = {}
    for n, r in enumerate(rules, 1):
        if not r.steps or use[n] != "computed":
            continue
        said, unused = [], []
        for words in filter(None, (r.says, r.quote)):
            asked = _but_for_days(words, counted)
            asked = _unquoted(words, asked, reading, names, reading.record.aside)
            said.append(written_numbers(_off_units(_in_digits(_powers(asked)))))
            unused.append({*_unused(view, words, asked, reading)[0]})
        numbers = set.intersection(*said) - {_ZERO, _ONE}
        if numbers and numbers <= set.intersection(*unused):
            told = ", ".join(f"{x:f} (in {_beside(x, r.says)})" for x in sorted(numbers))
            left[n] = f"{n}: {told}"
    if not left:
        return []
    return [
        Fault(
            "rule_number_unused",
            "rules said to be `computed` write numbers, and the calculation has none of them: "
            f"{'; '.join(left.values())}. Where one says how this word is computed (how many of "
            "what a column holds are one, a share, a limit), write it into the SQL. Where it is "
            "said in passing, or what the rule says is done without it, the record is right as it "
            "stands: write the same again",
            frozenset({_STEPS_NUMBERS, *map(_numbers_of, left)}),
        )
    ]


# What is asked of the numbers of the rules that tell a step of the computing.
_STEPS_NUMBERS = "rules: the numbers of their steps"


def _numbers_of(n: int) -> str:
    """That, of the one rule."""
    return f"{_STEPS_NUMBERS}: {n}"


def _but_for_days(words: str, counted: Set[date]) -> str:
    """`words` without the days and the months they write with their year, and without those of
    no year that a condition is on."""
    for (start, end), _ in sorted(day_places(words), reverse=True):
        words = f"{words[:start]} {words[end:]}"
    within = {(day.month, day.day) for day in counted}
    for of_no_year in [day for day, at in _dated_in_a_year(words) if at in within]:
        words = words.replace(of_no_year, " ")
    return words


def _codes_unread(
    view: KnowledgeSnapshot,
    defined: Sequence[DocumentDefinition],
    reading: Reading,
    tables: Collection[str] | None = None,
) -> Callable[[tuple[str, str]], list[str]]:
    """By what is said, in one or two ways to say one thing, the names the documents give the
    codes of a column (of `tables`, or of any) that a calculation reads none of. A field of a
    JSON column whose key is that code holds what is told of it. What the keys of such a column
    are themselves called ("`pol` the pool") tells no row from another, and is no code to a
    calculation that reads none of them. What a word `defined` says is the word ("Repair cost"
    names no code called repair). A name that a clause left out says, and one of the two ways
    says nowhere else, is in that clause in the other too."""
    from core.query.definition_choice import definitions_said

    read_ = {*reading.columns()}
    keys = {name.rpartition(".")[2] for _, name in read_ if "." in name}
    places: dict[str, set[tuple[str, str]]] = defaultdict(set)
    under_key: set[str] = set()
    for t in view.tables:
        for c in t.columns:
            own = _keys_unread(t, c, read_) if c.value_labels and c.json_fields else set()
            for value, label in c.value_labels.items():
                if value in own:
                    continue
                places[label.meaning.strip()].add((t.id, c.name))
                under_key |= {label.meaning.strip()} if value in keys else set()
    unread = [
        n
        for n, of in places.items()
        if n and n not in under_key and not of & read_
        if tables is None or any(table in tables for table, _ in of)
    ]
    # As written: a guest some call a walk-in is any guest, not the code named so.
    by_themselves = definitions_said(view, unread, as_written=True)
    aside = [*(o.word for o in defined), *(x.quote for x in reading.record.aside)]

    def said(words: str) -> list[str]:  # "called-off stays" as "stays called off"
        found = {*by_themselves(f"{words}\n{words.replace('-', ' ')}")}
        return [n for n in unread if n in found or _with_an_ending(n, words)]

    def left(words: str) -> str:
        for of in sorted(aside, key=len, reverse=True):
            words = words.replace(of, " ")
        return words

    in_passing = {*said("\n".join(x.quote for x in reading.record.aside))}

    def named(ways: tuple[str, str]) -> list[str]:
        rest = [left(words) for words in ways if words]
        found = said("\n".join(rest))
        if not in_passing or not all(re.search(r"\w", words) for words in rest):
            return found  # the whole rule left out is not carried out
        still = [{*said(words)} for words in rest]
        return [n for n in found if n not in in_passing or all(n in each for each in still)]

    return named


def _with_an_ending(name: str, words: str) -> bool:
    """Whether words write a name with the ending Korean puts on it to say it of a thing:
    "취소된", called off, of the code called 취소. One syllable begins too many words."""
    written = rf"(?<![^\W\d_]){re.escape(name)}(?=[가-힣])"
    return len(name) > 1 and "가" <= name[-1] <= "힣" and re.search(written, words) is not None


def _keys_unread(
    table: TableKnowledge, column: ColumnKnowledge, read_: Set[tuple[str, str]]
) -> set[str]:
    """The keys of a JSON column of which a calculation reads none."""
    of = {name: f for name, (its, f) in field_columns(table).items() if its.name == column.name}
    if any((table.id, name) in read_ for name in of):
        return set()
    return {str(step) for f in of.values() for step in f.path}


# ---- the formula as code reads it ----------------------------------------------------

_COLUMN_ALONE = Fault(
    "column",
    "this is one column as it stands, or one aggregate of all of it, which the words do not say "
    "is computed: words that say which rows are meant are a condition, those that say what a "
    "column's sizes are called are classes, and what neither can be written from goes to "
    "`missing`",
)


def _column_alone(d: DocumentDefinition, reading: Reading) -> bool:
    """Whether a number is only the column its words are about, of a definition that says none
    is computed: what they say of it (its sizes, its rows) is not in it. An aggregate is so
    where the reading leaves some of the words out ("0 to 90, above 40 is worn", all of it
    added up): "the average price of a stay" is one, whatever kind of statement it was kept
    as, and so are words that say how often each one counts (`pair`), or what a variance is
    divided by, or which of a thing's rows it is of."""
    if any(figured(p) or (p.partial or {}).get("aggregation") for p in d.parts):
        return False
    if reading.one_row is not None:
        return False
    if reading.figure is not None:
        of = reading.figure.column  # the hour of a call is made of its time
        alone = of is not None and (of.table, of.column) not in reading.dates
        return alone or _of_some_rows(reading.figure)
    own = own_words(d)
    if len(reading.measures) != 1 or not any(
        c.why != "part_of_a_name" and c.quote in own for c in reading.record.left_out
    ):
        return False
    (only,) = reading.measures
    said = {"count", "count_distinct"} | SPREADS
    values = only.column is not None and only.aggregation not in said
    return values and not only.filters and reading.record.pair is None


def _of_some_rows(figure: Expression) -> bool:
    """Whether a figure is one column of the rows a rule leaves in, and nothing of the others:
    whose value it is, no more than the column by itself. Two columns chosen between are a
    calculation ("the member's price, else the full one")."""
    if figure.case is None or figure.case.otherwise is not None:
        return False
    of = [branch.then.column for branch in figure.case.branches]
    return None not in of and len({(c.table, c.column) for c in of if c}) == 1


_FORMULA_APART = Fault(
    "formula", "computed on the same values, it gives another number than the written formula"
)


def _formula(
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    *,
    apart: bool = False,
) -> bool | None:
    """Whether the written formula, read by code (core.knowledge.written_formula), computes
    what the reading's figure does; None where code does not read it whole: no formula, one
    of another syntax, a name the figure reads no column of, or a clause of its own numbers
    (a limit, a mapping) the arithmetic does not say. `apart`: other words tell some rows
    from the rest ("one called off pays nothing"), and it is the figure of one side."""
    formulas = formulas_written(d.parts)
    if reading.figure is None or not formulas:
        return None
    named = _told_apart(d, named)
    columns: dict[str, dict[str, Expression]] = {}
    for _, m in _walk(reading.figure):
        if isinstance(m, Expression) and (m.column or m.mapped):
            of = m.column or m.mapped
            assert of is not None
            for name in {of.column.casefold(), of.column.casefold().rpartition(".")[2]}:
                columns.setdefault(name, {})[m.model_dump_json()] = m
    bound = {n: next(iter(e.values())) for n, e in columns.items() if len(e) == 1}
    sides = _sides(reading.figure) if apart else [reading.figure]
    if len(sides) > _MOST_SIDES:
        return None
    written = [_expression(f, d.word, named, bound, ()) for f in formulas]
    same = [None if w is None else any(figures_alike(w, s) for s in sides) for w in written]
    return False if False in same else None if None in same else True


# The sides of its cases a figure is compared with a formula by, at most.
_MOST_SIDES = 32


def _sides(figure: Expression) -> list[Expression]:
    """What a figure is on each side of its cases: one of the numbers each case chooses
    between, in its place. No more than a few past _MOST_SIDES are made."""
    if figure.case is not None:
        chosen = [b.then for b in figure.case.branches]
        chosen += [figure.case.otherwise] if figure.case.otherwise is not None else []
        return [s for c in chosen for s in _sides(c)][: _MOST_SIDES + 1]
    if figure.op is not None and figure.left is not None and figure.right is not None:
        each = [(x, y) for x in _sides(figure.left) for y in _sides(figure.right)]
        return [
            figure.model_copy(update={"left": x, "right": y}) for x, y in each[: _MOST_SIDES + 1]
        ]
    if figure.sqrt is not None:
        return [figure.model_copy(update={"sqrt": s}) for s in _sides(figure.sqrt)]
    if (a := figure.applied) is not None:
        powers = [None] if a.by is None else _sides(a.by)
        of_each = [{"of": s, "by": by} for s in _sides(a.of) for by in powers]
        functions = [a.model_copy(update=x) for x in of_each[: _MOST_SIDES + 1]]
        return [figure.model_copy(update={"applied": x}) for x in functions]
    if (r := figure.rounded) is not None:
        each_way = [r.model_copy(update={"of": s}) for s in _sides(r.of)]
        return [figure.model_copy(update={"rounded": x}) for x in each_way]
    return [figure]


def _expression(
    formula: str,
    word: str,
    named: Sequence[DocumentDefinition],
    bound: dict[str, Expression],
    within: tuple[str, ...],
) -> Expression | None:
    from core.query.definition_choice import word_forms

    node, _ = checked(formula)
    if node is None or numbers_of(formula) - numbers_of(" ".join(arithmetic_of(formula))):
        return None

    def of(n: Node) -> Expression | None:
        if n.number is not None:
            return Expression(number=n.number)
        if n.name is not None:
            if (column := bound.get(n.name.casefold())) is not None:
                return column
            said = [
                o
                for o in named
                if o.word not in within
                and n.name.casefold() in {f.casefold() for f in word_forms(o.word)}
            ]
            theirs = formulas_written(said[0].parts) if len(said) == 1 else []
            if len(theirs) != 1:
                return None
            return _expression(theirs[0], said[0].word, named, bound, (*within, word))
        if n.sqrt is not None:
            inside = of(n.sqrt)
            return None if inside is None else Expression(sqrt=inside)
        assert n.left is not None and n.right is not None and n.op is not None
        left, right = of(n.left), of(n.right)
        if left is None or right is None:
            return None
        return Expression(op=n.op, left=left, right=right)

    try:
        return of(node)
    except ValidationError:  # more nodes than a figure holds
        return None


# ---- numbers -------------------------------------------------------------------------

# A number raised to a whole power is the number it is ("10^6", "10^{-2}").
_POWER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*\^\s*\{?\s*(-?\d{1,2})\s*\}?")
# A number written below zero ("< - 30", "and -0.1 for"): its sign is no subtraction's,
# written against the number and apart from what is before it, or after no operand.
_BELOW = re.compile(r"(?:\s[-\u2212]|(?<![\w.)}\]])\s[-\u2212]\s)(\d+(?:\.\d+)?)(?!\w|\.\d)")
# One that opens its brackets ("exp(-0.5 x)", "x^{-0.3}").
_OPENS_BELOW = re.compile(r"(?<=[({\[])[-\u2212]\s?(\d+(?:\.\d+)?)(?!\w|\.\d)")
# A limit, an index or a power of a name ("\sum_{i=1}^{5}", "x^{0.5}"): said by structure.
_PLACED = re.compile(r"[_^]\s*\{?\s*(?:[a-z]\s*=\s*)?-?\d+(?:\.\d+)?\s*\}?")
# A share: a number with the sign, or with a word after it, as each language writes one
# ("85 per cent", "3퍼센트", "3パーセント"). Which word is a percentage no list here says: a
# hundredth of the number is taken for one the words write, and two readings agree on it.
_SHARE = re.compile("(?<![A-Za-z0-9_.])(\\d+(?:\\.\\d+)?)\\s*(?:\\\\?[%\uff05]|[^\\W\\d_])")
# One with the sign alone, which is a share whatever stands after it.
_SIGNED_SHARE = re.compile("(?<![A-Za-z0-9_.])(\\d+(?:\\.\\d+)?)\\s*\\\\?[%\uff05]")
# A number of a name with the word before it ("Joint 1", "PHQ-9").
_NUMBERED = re.compile(r"([^\W\d_]+)([\s-]*)(\d+(?:\.\d+)?)")
# A number of what a column is called: with the word before it, or of a script that writes no
# space between words the letter ("Joint 1", "関節1"); and with the counter after it ("1번").
_CALLED_BY = (
    re.compile(r"(?:[A-Za-z]+|[^\W\d_])[\s-]*\d+(?:\.\d+)?"),
    re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?[^\W\d_A-Za-z]"),
)
# A number with its unit against it, letters alone to the end of the word ("0.1mm", "-50dBm");
# none of a place in an order ("3rd").
_UNIT = re.compile(
    r"(?<![A-Za-z0-9_.])(\d+(?:[.,]\d+)*)(?!(?:st|nd|rd|th)(?![A-Za-z]))"
    r"(?=[A-Za-z]+(?![A-Za-z0-9_]))"
)


# How a list numbers what it names, each mark before its own words: "(1)", "1)" after a stop or
# at the start of a line, "1." there alone. A number after what it is of is that one's ("Low
# (1), High (2)").
_ITEM = r"(?=\s*[^\s,;.:)\]\u3001\u3002\uff0c\uff1b\uff1a\uff09])"
_MARKS = [
    (re.compile(mark + _ITEM, re.MULTILINE), re.compile(mark, re.MULTILINE))
    for mark in (
        r"(?<![A-Za-z0-9_])[(\uff08](\d{1,2})[)\uff09]",
        r"(?:^[ \t]*|[:;,.\u3001\u3002\uff1a\uff1b\uff0c]\s*)(\d{1,2})[)\uff09]",
        r"^[ \t]*(\d{1,2})\.(?=\s)",
    )
]


# A 1 and no more, in either width.
_BY_ITSELF = re.compile(r"(?<![\d.])[1\uff11](?!\.?\d)")


def _unlisted(asked: str, own: str) -> str:
    """`asked`, what is left of the words `own`, without the marks these number a list by, in
    order from the first ("either (1) at a loss of 5% or (2) after 30 days"): no number of what
    is computed, and none to quote."""
    for item, mark in _MARKS:
        last = 0
        for m in item.finditer(own):
            last += int(m[1]) == last + 1
        if last > 1:
            asked = mark.sub(lambda m, to=last: " " if int(m[1]) <= to else m[0], asked)
    return asked


def _powers(words: str) -> str:
    return _POWER.sub(lambda m: f" {Decimal(m[1]) ** int(m[2]):f} ", words)


def _off_units(words: str) -> str:
    return _UNIT.sub(r"\1 ", words)


def _in_digits(words: str) -> str:
    """`words` with each number of a scale written by its digits ("100만", "1억 5천만", "50
    million"). One of a letter's scale is left: 5M may be of five metres (_of_scale)."""
    for n in reversed(figures_said(words)):
        said = words[n.start : n.end]
        if exact(n.value) not in written_numbers(said) and not (n.percent or said[-1] in "KMB"):
            words = f"{words[: n.start]} {exact(n.value):f} {words[n.end :]}"
    return words


def _of_scale(words: str) -> set[Decimal]:
    """What the numbers of the words come to by their scale ("1.2M")."""
    return {exact(n.value) for n in figures_said(words)}


def _without_written(
    view: KnowledgeSnapshot, words: str, reading: Reading, written: Set[Decimal]
) -> str:
    """`words` without the numbers in them a reading writes in another way than by their digits:
    one of a scale by what it comes to, one of the name of a column by reading that column
    ("PHQ-9", of phq9_score; "Joint 1", of one the catalog calls Joint 1 temperature), one of a
    value by that value ("20FT")."""
    for n in reversed(figures_said(words)):
        if exact(n.value) in written:
            words = f"{words[: n.start]} {words[n.end :]}"
    read_ = {*reading.columns()}
    names = {
        re.sub(r"[\W_]", "", n.casefold())
        for t in view.tables
        for c in t.columns
        if (t.id, c.name) in read_
        for n in catalog_names(c)
    }

    def of_a_name(m: re.Match[str]) -> str:
        said = re.escape(re.sub(r"[\s-]", "", m[0].casefold()))
        return " " if any(re.search(rf"(?<!\d){said}(?!\d)", name) for name in names) else m[0]

    for called_by in _CALLED_BY:
        words = called_by.sub(of_a_name, words)
    for value in sorted(_texts(reading), key=len, reverse=True):
        words = re.sub(re.escape(value), " ", words, flags=re.IGNORECASE)
    return words


def _texts(reading: Reading) -> set[str]:
    """The texts a reading keeps rows by, or reads as numbers: of a pattern, its pieces."""
    found: set[str] = set()
    for p in reading.parts():
        for _, m in _walk(p):
            if isinstance(m, Mapped):
                found |= {n.value for n in m.numbers}
            elif isinstance(m, Condition):
                found |= {x for v in _each(m.value) for x in _pieces(m, v)}
    return {v for v in found if v.strip() and not _is_number(v)}


def _pieces(c: Condition, value: str) -> list[str]:
    """What a condition's value says: of a pattern, the text between its wildcards."""
    return re.split(r"[%_]+", value) if c.op in ("like", "not like") else [value]


def _numbers(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    formula_same: bool,
    rules: Sequence[Rule],
    done: Sequence[str],
    named_codes: Set[Code],
    meant: Set[Code],
) -> list[Fault]:
    """The numbers written that no words say, those the words say that it leaves unsaid, and
    a clause quoted that is not theirs. `formula_same`: the arithmetic's own are held by the
    value it computes. `done`: the words of the rules carried out and those of the columns it
    reads, whose numbers it may write (one it leaves unsaid is not told: a rule may be carried
    out with fewer (_numbers_unread), and a column's line tells more than is read of it).
    `meant`: the codes the words mean, a number itself said by them where rows are kept by it."""
    from core.query.definition_choice import word_forms

    own = own_words(d)
    theirs = [own_words(o) for o in named]
    faults = []
    if invented := sorted(
        _needed(reading, meant) - _says(reading, "\n".join([own, *theirs, *done]))
    ):
        told = (
            f"numbers the words do not write: {_listed(invented)}. One they write in letters is "
            "told in `numbers`, and so are the letters of a unit the column is not kept in, with "
            "how many of its own that is (20kHz of a column of hertz: `kHz`, 1000). A share is the "
            "part it is: 3% is 0.03, not times 100 to show it"
        )
        if any(_is_number(v) and Decimal(v) in invented for _, _, v in named_codes):
            told += f". {_QUOTE_IT}"
        faults.append(Fault("number_invented", told))
    asked = own
    counted = _counted_by(reading)
    for (start, end), day in sorted(day_places(own), reverse=True):
        if day in counted:  # said by the condition on it: a month with its year, by its first
            asked = f"{asked[:start]} {asked[end:]}"
    # Without its year too, which other words have to write for the condition to stand.
    within = {(day.month, day.day) for day in counted}
    for written_day, at in _dated_in_a_year(asked):
        if at in within:
            asked = asked.replace(written_day, " ")
    if formula_same:
        for side in (x for f in formulas_written(d.parts) for x in arithmetic_of(f)):
            asked = asked.replace(side, " ")
    names = {f for o in (d, *named) for f in word_forms(o.word)}
    said_in = (own, *theirs, *(r.words() for r in rules))
    quoted = []
    for clause in reading.record.aside:
        if clause.quote in names or any(clause.quote in t for t in said_in):
            quoted.append(clause)
            continue
        dated = "from_day" if clause in reading.record.dated else "typical"
        where = "left_out" if clause in reading.record.left_out else dated
        faults.append(
            Fault("misquoted", f"{where} quotes what the words do not say: {clause.quote!r}")
        )
    unused, asked = _unused(view, own, _unquoted(own, asked, reading, names, quoted), reading)
    if unused:
        faults.append(
            Fault(
                "number_unused",
                "numbers of the words neither computed with nor quoted in left_out: "
                + "; ".join(f"{n:f} (in {_beside(n, asked)})" for n in unused),
            )
        )
    return faults


def _unquoted(
    own: str, asked: str, reading: Reading, names: Set[str], quoted: Sequence[LeftOut]
) -> str:
    """`asked`, what is left to say of the words `own`, without the clauses a reading quotes as no
    part of the calculation and without what is called by a name (`names`, and its classes), whose
    number is the name's."""
    for clause in quoted:
        asked = asked.replace(clause.quote, " ")
        its_name = clause.quote in names
        if its_name or clause.why == "part_of_a_name":
            # The number of a name is the name's wherever the words write it after the same
            # word. Of a clause that says more than the name, one joined to its word alone
            # ("GAD-7"; never the 10 of "the top 10").
            for m in _NUMBERED.finditer(clause.quote):
                if its_name or m[2] == "-":
                    said_so = rf"(?<!\w){re.escape(m[1])}[\s-]*{re.escape(m[3])}(?!\w|\.\d)"
                    asked = re.sub(said_so, " ", asked, flags=re.IGNORECASE)
    # A class is shown by its name, and a number of the name with it ("5+ saved games").
    classes = {
        c.name
        for c in reading.record.classes
        if written_numbers(c.name) and any(map(str.isalpha, c.name))
    }
    for name in sorted(names | classes, key=len, reverse=True):
        asked = asked.replace(name, " ")
    if (row := reading.record.one_row) is not None:  # "the last 1 counts": it is one row
        asked = asked.replace(row.quote, _BY_ITSELF.sub(" ", row.quote))
    return _unlisted(asked, own)


def _unused(
    view: KnowledgeSnapshot, own: str, asked: str, reading: Reading
) -> tuple[list[Decimal], str]:
    """The numbers of `asked`, what is left to say of the words `own`, that a calculation writes
    in no way a number may be written; and those words as they were looked through."""
    written = {n for p in reading.parts() for n in literals(p)} | reading.numbers
    if any(any_or_none(x) for x in reading.limits):
        written |= {_ZERO, _ONE}  # "at least 1" is "more than 0"
    asked = _off_units(_without_written(view, _in_digits(_powers(asked)), reading, written))
    percent = {Decimal(n): Decimal(n) / 100 for n in _SHARE.findall(asked)}
    put_on = _signed_shares(asked)
    units = _in_another_unit(reading, own)
    written |= document_dates.numbers_used(*_kept_and_said(reading, own))
    unused = sorted(
        n
        for n in written_numbers(_PLACED.sub(" ", asked))
        if n not in written
        and -n not in written
        and percent.get(n) not in written
        and not (n / 100 in put_on and 1 + n / 100 in written)
        and written.isdisjoint(units.get(n, ()))
    )
    return unused, asked


def _says(reading: Reading, words: str) -> set[Decimal]:
    """The numbers words write, in digits or in the letters a reading tells (a hundredth of
    each too, as of one in digits); and of a share, the whole with it put on ("3% on top of
    it": 1.03 of it). What is left with it taken off is another share, which "85% of it" does
    not write: that is written as one less it (_structural)."""
    letters = {exact(n.value) for n in _spelled(reading, words)}
    shares = _signed_shares(words) | {n for n in letters if 0 < n < 1}
    units = {n for of in _in_another_unit(reading, words).values() for n in of}
    return _said(words) | letters | {n / 100 for n in letters} | {1 + n for n in shares} | units


def _signed_shares(words: str) -> set[Decimal]:
    return {n for x in _SIGNED_SHARE.findall(words) if 0 < (n := Decimal(x) / 100) < 1}


def _spelled(reading: Reading, words: str) -> list[NumberSaid]:
    """The numbers a reading says the words write in letters, whose letters they do write: as a
    word by itself, not within a longer one ("one" of "none", "five" of "twenty-five"), with no
    digit, which code reads, and for one number wherever they stand. Which letters are a number
    no list here says, in any language: two readings agree on it (`_one_number`). Not 1: its
    letters are those of a thing of no number too ("one of them", "a belt")."""
    values: dict[str, set[float]] = defaultdict(set)
    for n in reading.record.numbers:
        values[_letters(n.words)].add(n.value)
    return [
        n
        for n in reading.record.numbers
        if len(values[said := _letters(n.words)]) == 1
        and n.value != 1
        and said
        and not any(map(str.isdecimal, said))
        and _stands(n.words.strip(), words, unit=_power_of_ten(n.value), units=reading.kept_in)
    ]


def _in_another_unit(reading: Reading, words: str, *of: NumberSaid) -> dict[Decimal, set[Decimal]]:
    """What each number written with the letters of a unit after it comes to in another, where a
    reading tells those letters as how many of that one it is: "20kHz" as 20000, `kHz` told as
    1000, and "1.5時間" as 90 of a column of minutes. `of`: by those it tells alone."""
    found: dict[Decimal, set[Decimal]] = defaultdict(set)
    for unit in of or _spelled(reading, words):
        letters = r"\s+".join(map(re.escape, unit.words.split()))
        for m in re.finditer(rf"{_COUNTED}[\s-]?{letters}", words, re.IGNORECASE):
            for n in written_numbers(m[1]):
                found[n].add(_TWELVE.multiply(n, exact(unit.value)))
    return found


# A number before what it counts; and the digits its product with how many of one unit another is
# are told apart by (a third of a hundred thirds is what a DOUBLE holds of it).
_COUNTED = r"(?<![A-Za-z0-9_.,])(\d+(?:[.,]\d+)*)"
_TWELVE = Context(prec=12)


def _off_its_unit(view: KnowledgeSnapshot, reading: Reading, words: str) -> list[Fault]:
    """The limits held to a column as the hundredth of a number the words write with the very
    sign, or word, the catalog keeps that column in: 80% of a column of % is 80. It is no part of
    a whole there, as it is of a column of no unit ("80%" of a rate from 0 to 1)."""
    units = {(t.id, c.name): c.unit for t in view.tables for c in t.columns if c.unit}
    said = unicodedata.normalize("NFKC", words)
    off: dict[str, None] = {}
    for table, column, value in _limits_of(reading):
        unit = unicodedata.normalize("NFKC", units.get((table, column)) or "").strip()
        if not unit or value in written_numbers(said):
            continue
        for m in re.finditer(rf"{_COUNTED}\s?\\?{re.escape(unit)}", said, re.IGNORECASE):
            if value * 100 in written_numbers(m[1]):
                off[f"{column} is kept in {unit}, as the words write it: {m[1]}, not {value}"] = (
                    None
                )
    return [Fault("off_its_unit", "; ".join(off))] if off else []


def _limits_of(reading: Reading) -> Iterator[tuple[str, str, Decimal]]:
    """Each number a column as it stands is held against, with its table."""
    for _, m in (x for p in reading.parts() for x in _walk(p)):
        if isinstance(m, Condition):
            yield from ((m.table, m.column, Decimal(v)) for v in _each(m.value) if _is_number(v))
        elif isinstance(m, NumbersCompared) and m.value is not None and m.expression.column:
            yield m.expression.column.table, m.expression.column.column, exact(m.value)


def _in_letters(reading: Reading, words: str, needed: Set[Decimal]) -> dict[str, float]:
    """Of the numbers it writes that words have to say, those they say in letters, and how many
    of one unit another is, where it wrote a number of theirs in that one."""
    return {
        n.words: n.value
        for n in _spelled(reading, words)
        if needed & {v := exact(n.value), v / 100, 1 + v}
        or any(needed & each for each in _in_another_unit(reading, words, n).values())
    }


def _power_of_ten(n: float) -> bool:
    """Whether a number is as one unit is of another by its name (kilo, centi)."""
    _, digits, _ = exact(n).normalize().as_tuple()
    return digits == (1,)


def _stands(letters: str, words: str, *, unit: bool = False, units: Collection[str] = ()) -> bool:
    """Whether letters stand in words as a word by itself. After them another word may be
    written on ("五分", "세시간", "five-minute"); before them none, where a script leaves spaces
    between its words, and of a numeral no other one ("三" of "十三"). Letters that say how many
    of one unit another is (`unit`) are written together with it in every script: they stand
    where the words say that unit by itself too ("kilo" of kilohertz, beside hertz). A number in
    digits before them is what is counted in it ("20kHz"); and the unit the catalog keeps a column
    in (`units`) is as one the words say."""
    written_so = r"\s+".join(map(re.escape, letters.split()))
    for m in re.finditer(written_so, words, re.IGNORECASE):
        before, after = words[: m.start()][-2:], words[m.end() :][:1]
        joined = before[-1:].isalpha() or (before[-1:] == "-" and before[:1].isalpha())
        if _SPACED.match(letters[0]) and joined and not _UNSPACED.match(before[-1:]):
            continue
        if _LATIN.match(letters[-1]) and _LATIN.match(after):
            of = _LATIN_WORD.match(words, m.end())
            if not unit or of is None or not (of[0] in units or _stands(of[0], words)):
                continue
        if _is_numeral(after) or (_is_numeral(before[-1:]) and _is_numeral(letters[:1])):
            continue
        return True
    return False


def _is_numeral(letter: str) -> bool:
    """Whether a letter is of a number by itself, a digit or one of a script's own ("十")."""
    return bool(letter) and unicodedata.numeric(letter, None) is not None


# Scripts that leave spaces between their words, and those that leave none.
_LATIN = re.compile(r"[A-Za-z\u00c0-\u024f]")
_LATIN_WORD = re.compile(rf"{_LATIN.pattern}+")
_SPACED = re.compile(r"[A-Za-z\u00c0-\u024f\uac00-\ud7a3]")
_UNSPACED = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _said(words: str) -> set[Decimal]:
    """The numbers words write, however they do: a power, a share, one below zero, a scale."""
    as_said = _in_digits(_powers(words))
    every = _off_units(as_said)
    below = [*_BELOW.findall(every), *_OPENS_BELOW.findall(every)]
    said = said_numbers(every) | {-Decimal(n) for n in below}
    return said | {Decimal(n) / 100 for n in _SHARE.findall(every)} | _of_scale(as_said)


def _ways_written(words: str) -> tuple[set[Decimal], set[Decimal]]:
    """How a calculation may write the numbers of some words: as each comes to, with its sign
    and its scale ("20 million"), or the shares among them as the hundredths they are."""
    every = f" {_off_units(_in_digits(_powers(words)))}"
    below = {Decimal(n) for n in _BELOW.findall(every)}

    def signed(n: Decimal) -> Decimal:
        return -n if n in below else n

    shares = map(Decimal, _SHARE.findall(every))
    return {signed(n) for n in written_numbers(every)}, {signed(n) / 100 for n in shares}


def _needed(reading: Reading, meant: Set[Code]) -> set[Decimal]:
    """The numbers a reading writes that words have to say: those of the parts of dates are
    looked for as what they are (_dates_unsaid)."""
    needed = {
        n
        for p in reading.parts()
        for _, m in _walk(p)
        if not _of_a_date(reading, m)
        for n in _uncoded(m, meant)
    }
    return (needed - _structural(reading) - reading.free) | reading.lengths


def _of_a_date(reading: Reading, m: BaseModel) -> bool:
    """Whether it is a condition on a part of a date."""
    return isinstance(m, Condition) and (m.table, m.column) in reading.dates


def _of_dates(reading: Reading) -> set[Decimal]:
    """The numbers its conditions on parts of dates write."""
    every = (m for p in reading.parts() for _, m in _walk(p))
    return {n for m in every if _of_a_date(reading, m) for n in own_numbers(m)}


def _kept_and_said(
    reading: Reading, words: str
) -> tuple[list[document_dates.Kept], document_dates.Said]:
    """The values it holds parts of dates to, and what `words` say of such."""
    kept = document_dates.kept_by(reading.parts(), reading.dates)
    if not kept:
        return [], document_dates.Said(set(), set(), set(), set(), {})
    clock, rest = document_dates.times_written(words)
    flat = _flat(words)
    quoted = {
        of: c.words
        for c in reading.record.codes
        if (said := _flat(c.words)) and said in flat
        for of in document_dates.quoted_for([(c.table, c.column, c.value)], reading.dates)
    }
    return kept, document_dates.Said(
        _said(rest),
        {exact(n.value) for n in _spelled(reading, words)},
        clock,
        _days_said(words),
        quoted,
    )


def _dates_unsaid(reading: Reading, words: str, answered: Set[str]) -> list[Fault]:
    """The parts of dates it keeps rows by that `words` do not say, those they say whose number
    may be another's, asked of once (document_dates.in_doubt), and two dates it holds against each
    other by their month alone, which the words may mean of the same year."""
    faults = []
    kept, said = _kept_and_said(reading, words)
    if lacking := document_dates.unsaid(kept, said):
        # One told which day of the week its number is quotes the words for that day.
        shown = frozenset({_AS_COUNTED} if any(map(document_dates.of_a_week, lacking)) else ())
        faults.append(Fault("date_part_unsaid", document_dates.told(lacking), shown))
    if _AS_COUNTED not in answered and (doubted := document_dates.in_doubt(kept, said)):
        told = (
            f"the hours and the days it keeps rows by, as SQL counts them: {doubted}. Where the "
            "words mean another hour or day, or another end of it, write that one. Where they mean "
            "these, the record is right as it stands: write the same again"
        )
        faults.append(Fault("date_part_meant", told, frozenset({_AS_COUNTED})))
    alone = document_dates.of_any_year(reading.parts(), reading.dates)
    if asked := [x for x in alone if x not in answered]:
        told = (
            f"{'; '.join(asked)}: so of two dates years apart. The month a date is of, with its "
            "year, is DATE_TRUNC('month', x), and its day DATE(x). Where the words mean the month, "
            "the quarter or the day of whichever year, write the same again"
        )
        faults.append(Fault("date_part_alone", told, frozenset(asked)))
    return faults


# What is asked of the hours and the days of the week rows are kept by.
_AS_COUNTED = "dates: as SQL counts them"
# What a reading is only shown, to say whether it means it: nothing the words are at odds with.
_SHOWN = frozenset({_AS_COUNTED, _ALWAYS, document_one_row.BY_SIZE})


def _left_out(reading: Reading) -> list[str]:
    """The clauses a reading leaves out, as an answer says them: none that says a class it holds,
    the name with every number of it ("0.2 to 0.5 shows fair wear (a little dust)"), which it
    quotes for what the clause says beside."""
    classes = [] if reading.labels is None else reading.labels.branches

    def is_held(clause: str) -> bool:
        words, said = _flat(clause), written_numbers(clause)
        limits = {n for b in classes if _written_in(b.label, words) for n in literals(b.when)}
        return bool(said) and all(limits & {n, -n, n / 100} for n in said)

    clauses = dict.fromkeys(x.quote for x in reading.record.aside)
    dated = {x.quote for x in reading.record.dated}  # told apart, as the day it is (_from_day)
    return [clause for clause in clauses if clause not in dated and not is_held(clause)]


def _uncoded(m: BaseModel, meant: Set[Code]) -> Iterator[Decimal]:
    """The numbers a part writes in its own fields, but the codes the words mean."""
    if isinstance(m, Condition):
        kept = [v for v in _each(m.value) if (m.table, m.column, v) not in meant]
        m = m.model_copy(update={"value": kept})
    yield from own_numbers(m)


def _beside(number: Decimal, words: str) -> str:
    """The words a number is written in, a few on each side: every place of it, for one that
    two clauses write is quoted from both."""
    places = [
        " ".join(words[max(0, m.start() - 40) : m.end() + 25].split())
        for m in re.finditer(r"(?<![\w.])\d+(?:\.\d+)?", words)
        if Decimal(m[0]) == number
    ]
    return " and in ".join(map(repr, dict.fromkeys(places[:4]))) or f"{number:f}"


def _structural(reading: Reading) -> set[Decimal]:
    """The numbers a structure needs that no words write: 1 and 0 where a condition is
    counted (one branch), 0 and -1 where a sign is taken off, the 1 a share is taken from
    ("less the rebate": x * (1 - rebate) is x - x * rebate) or a written one is put on
    ("3% on top of it": x * (1 + 0.03)); the 0 that says which of two times is first, and the 1
    of a unit the words write alone ("within a day"); the 0 or the 1 a number of rows is held
    against to say that there is one, or none ("never cleaned")."""
    free = {_ZERO, _ONE} if any(any_or_none(x) for x in reading.limits) else set[Decimal]()
    for p in reading.parts():
        for _, m in _walk(p):
            if isinstance(m, Expression) and m.op == "-" and m.left and m.left.number == 1:
                free |= {_ONE}
            if isinstance(m, Expression) and m.op == "+" and m.left and m.right:
                sides = sorted(n for n in (m.left.number, m.right.number) if n is not None)
                if len(sides) == 2 and 0 < sides[0] < 1 == sides[1]:
                    free |= {_ONE}
            if isinstance(m, NumbersCompared) and m.expression.elapsed is not None:
                free |= {_ZERO, _ONE}
            if not isinstance(m, Case):
                continue
            [first, *more] = m.branches
            if not more and m.otherwise is not None and m.otherwise.number == 0:
                free |= {_ZERO} | ({_ONE} if first.then.number == 1 else set())
            if not more and _signed(m):
                free |= {_ZERO, -_ONE}
    return free


def _signed(case: Case) -> bool:
    """A case that is the number without its sign: below 0, 0 less it."""
    then, other = case.branches[0].then, case.otherwise
    if other is None:
        return False
    try:
        return any(
            figures_alike(
                Expression(case=case), Expression(sqrt=Expression(op="*", left=x, right=x))
            )
            for x in (then, other)
        )
    except ValidationError:  # more nodes than a figure holds: no sign alone
        return False


def _listed(numbers: Sequence[Decimal]) -> str:
    return ", ".join(f"{n:f}" for n in numbers)


# ---- names and values ----------------------------------------------------------------

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _names(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    held: HeldDefinition,
) -> list[Fault]:
    """The tables and columns the written formula names that the calculation does not read,
    and those of each definition a name of it stands for; of a definition of no formula,
    the columns its words were found to name (`named`: a word of prose is a column's name by
    chance, "total", "account"). One that is named in no clause but those it quotes as left
    out is answered for; not so one its own word names: a class of that column ("Grade:
    Low") is told by no other column alone."""

    tables, read_ = {held.table, *_through(view, held)}, set()
    for p in reading.parts():
        for _, m in _walk(p):
            if isinstance(t := getattr(m, "table", None), str):
                tables.add(t)
            said_by = [getattr(m, field, None) for field in ("column", "by")]
            for c in m.columns() if isinstance(m, OneRow) else said_by:
                if isinstance(c, str):
                    read_ |= {c.casefold(), *(part.casefold() for part in c.split("."))}
    if (pair := reading.record.pair) is not None:
        tables.add(pair.table)
        read_.update((pair.group_key.casefold(), pair.subject_reference.casefold()))

    def names_of(words: str) -> set[str]:
        return {t.casefold() for t in _NAME.findall(words.replace("\\_", "_"))}

    aside = [clause.quote for clause in (*reading.record.left_out, *reading.record.dated)]
    if sides := _written(d, named, read_):
        words = "\n".join(sides)
        for clause in aside:
            words = words.replace(clause, " ")
        said = names_of(words)
    else:
        rest = own_words(d)
        for clause in aside:
            rest = rest.replace(clause, " ")
        said = names_of(" ".join(column for _, column in d.named))
        said -= names_of(" ".join(aside)) - names_of(f"{d.word}\n{rest}")
    keys = _keys(view)
    lacking = []
    for t in view.tables:
        name = t.name.casefold()
        if name in said and t.id not in tables and name not in read_:
            lacking.append(t.name)
        for c in t.columns:
            forms = {c.name.casefold(), c.name.casefold().rpartition(".")[2]}
            if forms & said and not forms & read_ and not forms & keys:
                lacking.append(c.name)
    if not lacking:
        return []
    names = ", ".join(list(dict.fromkeys(lacking))[:8])
    return [
        Fault(
            "name_unread",
            f"the words name these of the catalog, and it reads none of them: {names}. Read "
            "each as the words use it. Where they limit one and do not say to what, ask that; "
            "where they name it and set nothing on it, there is nothing to ask: quote the "
            "clause that names it in left_out",
        )
    ]


def _written(
    d: DocumentDefinition, named: Sequence[DocumentDefinition], read_: set[str]
) -> list[str]:
    """The arithmetic a definition's formula writes, and that of each definition a name of it
    stands for ("TW = 2 * Wear": Wear's too), one after another. A name the calculation reads
    a column by is that column."""
    from core.query.definition_choice import word_forms

    sides: list[str] = []
    met = [d]
    for at in met:
        own = [side for f in formulas_written(at.parts) for side in arithmetic_of(f)]
        sides += own
        text_ = "\n".join(own).replace("\\_", "_")
        met += [
            o
            for o in _told_apart(at, named)
            if o not in met
            and any(
                f.casefold() not in read_
                and re.search(rf"(?<!\w){re.escape(f)}(?!\w)", text_, re.IGNORECASE)
                for f in word_forms(o.word)
            )
        ]
    return sides


def _told_apart(
    at: DocumentDefinition, named: Sequence[DocumentDefinition]
) -> Sequence[DocumentDefinition]:
    """`named`, of those that share a short form ("HLS") only the one the words of `at` tell:
    they write every word of its name that the others' lack ("heat load"), and so of no
    other. Where they tell none of them, or two, each is still meant: a person says which."""
    from core.query.definition_choice import word_forms

    sharing: dict[str, list[DocumentDefinition]] = {}
    for o in named:
        for f in word_forms(o.word):
            sharing.setdefault(f.casefold(), []).append(o)
    said, other = own_words(at).casefold(), set[str]()
    for those in sharing.values():
        names = [set(re.findall(r"\w+", o.word.casefold())) for o in those]
        told = [
            o.word
            for i, o in enumerate(those)
            if (own := names[i].difference(*names[:i], *names[i + 1 :]))
            and all(w in said for w in own)
        ]
        if len(told) == 1:
            other |= {o.word for o in those} - {*told}
    return [o for o in named if o.word not in other]


def _keys(view: KnowledgeSnapshot) -> set[str]:
    """The columns that say which: an identifier, or a relation's own."""
    found = {c.name.casefold() for t in view.tables for c in t.columns if c.role == "identifier"}
    return found | {c.casefold() for j in view.joins for pair in j.pairs for c in pair}


def _scale_words(
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    quotes: Sequence[str],
    scores: Mapping[str, float],
) -> list[str]:
    """The words a scale is held to, quotes and original formulas only: an analyst's
    paraphrase alone is insufficient to assert which number goes with a category. The
    definition's own where a sentence of them writes each category with a number of it: one it
    names may score the same codes the other way ("unlike Upkeep credit"). Else those of the
    definitions it names and of the rules carried out (`quotes`) too."""
    own, others = (
        [text for o in of for text in (*o.quotes, *formulas_written(o.parts)) if text]
        for of in ([d], named)
    )
    sentences = [x for text in own for x in re.split(r"(?<=[.!?])\s+|[\n;\u3002]", text)]
    return own if any(_scores(x, scores) for x in sentences) else [*own, *others, *quotes]


def _scores(sentence: str, scores: Mapping[str, float]) -> bool:
    """Whether a sentence writes each category once and one number of the scale with it, before
    or after each ("a Low grade adds 1 and a High grade adds 3"): "each Low or High grade
    machine with 1 repair in the last 3 months" scores neither."""
    said, numbers = folded(sentence), {exact(abs(n)) for n in scores.values()}
    places = [[*at.finditer(said)] for v in scores if (at := written(v)) is not None]
    if not all(len(found) == 1 for found in places):
        return False
    edges = sorted((m.start(), m.end()) for [m] in places)
    after = [said[a:b] for a, b in pairwise([*(start for start, _ in edges), len(said)])]
    before = [said[a:b] for a, b in pairwise([0, *(end for _, end in edges)])]
    return any(all(len(said_numbers(x) & numbers) == 1 for x in part) for part in (after, before))


def _called(reading: Reading, whole: str) -> list[Fault]:
    """The classes it calls by a name the words (`whole`) do not write: what a question is
    shown, and says one by."""
    words = _flat(whole)
    names = [c.name for c in reading.record.classes] if reading.labels is not None else []
    unsaid = [name for name in names if not name.strip() or not _written_in(name, words)]
    if not unsaid:
        return []
    return [
        Fault(
            "miscalled",
            "each class is called what the words call it, copied exactly: "
            + "; ".join(repr(name) for name in unsaid),
        )
    ]


def _called_by_two(view: KnowledgeSnapshot, reading: Reading, answered: Set[str]) -> list[Fault]:
    """The classes one row may be two of, by what is written of them (class_rows.of_two). Held as
    they stand, a row is of the first alone: "a long stay" and "a stay with children" are two
    things to say of one stay, and those with children are counted without the long ones. Words
    that call all the other rows by one name more mostly go down their classes in turn: of those
    it is asked, and a reading that writes them so again is taken at its word."""
    from core.query.class_rows import number_places, of_two

    if reading.labels is None:
        return []
    pairs = of_two(reading.labels, number_places(view))
    in_turn = reading.labels.otherwise is not None
    if not pairs or (in_turn and _IN_TURN in answered):
        return []
    told = "; ".join(f"{first!r} and {later!r}" for first, later in pairs[:_MOST_PAIRS])
    as_it_is = (
        "Where they go down the classes in turn, each of the rows those before it leave, it is "
        "right as it stands: write the same again. "
    )
    return [
        Fault(
            "classes_overlap",
            f"one row may be of both, of these classes: {told}. It is counted under the one that "
            "stands first and is missing from the other. Where the words say which of the two "
            "such a row is, write that into the condition of the other (`... AND NOT (...)`). "
            f"{as_it_is if in_turn else ''}"
            "Where each of the names is true of such a row by itself (one tells how old a kiln "
            "is, the other where it stands), these are no classes that part the rows: kind is "
            "`none`, and nothing is asked of it. Where one of them alone is meant and the words "
            "do not say which, `missing` asks that. None is made to stand before another here",
            frozenset({_IN_TURN} if in_turn else ()),
        )
    ]


# What is asked of classes that end in one of all the other rows.
_IN_TURN = "classes: in turn"
# The pairs of classes one row may be of both of, told at most.
_MOST_PAIRS = 6


def _rest(reading: Reading, whole: str) -> list[Fault]:
    """A last class of every row left over, where the words (`whole`) do not say so: one they
    give a limit ("above 40") holds no row whose number is missing."""
    if reading.labels is None or reading.labels.otherwise is None:
        return []
    said = reading.record.classes[-1].rest or ""
    if said.strip() and _written_in(said, _flat(whole)) and not written_numbers(said):
        return []
    return [
        Fault(
            "rest",
            f"the class {reading.labels.otherwise!r} has no condition: write its limit where the "
            "words give it one, and only where they make it all the other rows, quote in `rest` "
            "the words that do (they hold no number)",
        )
    ]


def _ever_unsaid(reading: Reading, whole: str) -> list[Fault]:
    """The words said to have every row of a thing count, whenever it is of, that are not the
    document's (`whole`)."""
    words = _flat(whole)
    unsaid = [x.of.ever for x in reading.limits if x.of.ever and not _written_in(x.of.ever, words)]
    if not unsaid:
        return []
    return [
        Fault(
            "misquoted",
            "what stands third in EACH is copied exactly from the words, and these are not theirs: "
            f"{', '.join(map(repr, dict.fromkeys(unsaid)))}. Where the words do not say that every "
            "row counts whenever it is of, nothing stands there",
        )
    ]


def _days_added(view: KnowledgeSnapshot, reading: Reading, whole: str) -> list[Fault]:
    """The numbers it adds up over the days a table holds them for (core.query.document_days),
    where it quotes none of the words (`whole`, or a column's own) that say so."""
    states = _added_up(view, reading)
    said = (reading.record.days_added or "").strip()
    if not states or (said and (_written_in(said, _flat(whole)) or _day_s_own(view, reading))):
        return []
    names = {t.id: t.name for t in view.tables}
    told = []
    for of in dict.fromkeys(x.of for x in states):
        numbers = [f"{names[x.table]}.{x.column}" for x in states if x.of == of]
        day = f"{names[of]}.{min(days_of(view.table(of)))}"
        told.append(
            f"it adds up {', '.join(numbers)} over every {day}: {names[of]} has a row of each "
            "thing for each of them, and a number that stays as it is counts again on every one. "
            "Quote in `days_added`, copied exactly, the words that say that one day's is added to "
            "the next day's, or that it is what came in or went out on that day alone: the "
            "document's, or those the catalog shows of that very column. Where none say so, one "
            "day's is meant, and which is the words' to say: the last one's is "
            f"MAX_BY({numbers[0]}, {day}) of each thing, in EACH, and that of a day they name has "
            f"a condition on {day}. Where they do not say, ask in `missing` which day's is meant, "
            "or whether the days are added up"
        )
    if said:
        told.append(
            f"`days_added` quotes what neither the words nor the catalog say of it: {said!r}"
        )
    return [Fault("days_added", x) for x in told]


def _added_up(view: KnowledgeSnapshot, reading: Reading) -> list[State]:
    return added_up(view, reading.measures, reading.over, reading.limits, reading.one_row)


def _day_s_own(view: KnowledgeSnapshot, reading: Reading) -> list[tuple[str, str]]:
    """The columns of the numbers it adds up over their days that the catalog shows as the
    reading quotes them in `days_added`: their label, what is said of them, their source's
    words or a document's. One of those a sum is made of is enough: sales, and what was taken
    back of them."""
    said = (reading.record.days_added or "").strip()
    found = []
    for x in _added_up(view, reading) if said else []:
        table = view.table(x.table)
        column = next(c for c in table.columns if c.name == x.column)
        shown = {**description_shown(view, table, column), **source_says(column)}
        words = [column.label, shown.get("description", ""), shown.get("source_says", "")]
        words += [each["says"] for each in shown.get("document_says", [])]
        if x.table == x.of and _written_in(said, _flat("\n".join(words))):
            found.append((x.table, x.column))
    return found


_ROUNDED = Fault(
    "rounding",
    "it takes one total or average of many rows from another as large, and where the values lie "
    "near one another and far from 0 what is left is how the two were rounded. How far apart "
    "values lie is written by its own function: VAR_POP or STDDEV_POP where the words divide by "
    "how many there are, VAR_SAMP or STDDEV_SAMP where by one less",
)
_DIVISOR_UNSAID = Fault(
    "divisor",
    "it computes a variance or a standard deviation, and `divisor_said` quotes no words that tell "
    "whether that is divided by how many values there are or by one less: copy them exactly, or "
    "where the words do not tell, ask in `missing` whether the values are all there are or some "
    "taken from more",
)


# What a logarithm of a base the words do not write asks (Fault.asks).
_THE_BASE = frozenset({"log_base"})


def _bases_unsaid(reading: Reading, whole: str, answered: Set[str]) -> list[Fault]:
    """A logarithm computed to a base the words (`whole`) do not write. Where they write each of
    theirs with its base it is another's, and wrong. Where they write `log` alone, or none in
    signs, which base is meant is not the model's to choose: that is asked of once, since words
    may name it, and an answer computed with it says which was used (log_base.base_notes)."""
    wrote = written_bases(whole)
    unsaid = sorted(computed_bases(*reading.parts()) - wrote)
    if not unsaid:
        return []
    if wrote and not unbased_log(whole):
        theirs = ", ".join(sorted(wrote))
        said = (
            f"it takes a logarithm to base {', '.join(unsaid)}, and the words write base {theirs}"
        )
        return [Fault("log_base", said)]
    if answered >= _THE_BASE:
        return []
    said = (
        f"it takes a logarithm to base {', '.join(unsaid)}, and the words write it with no base. "
        "Where other words of theirs name the base, write it again with that one; where none do, "
        "nothing is computed until its owner says: ask in `missing` which base it is"
    )
    return [Fault("log_base", said, _THE_BASE)]


def _over_itself(view: KnowledgeSnapshot, reading: Reading) -> list[Fault]:
    """A number over the same number: 1 whatever the rows are, and nothing any words compute."""
    parts = reading.parts()
    days = dates_of(view, *parts)
    totals = [[_rows_counted(view, m) for m in each] for each in reading.of_many()]
    named = [name for each in totals if (name := over_itself(each, days))]
    if not named:
        each_row = (m for p in parts for _, m in _walk(p) if isinstance(m, Expression))
        named = ["the figure"] if any(number_over_itself(m, days) for m in each_row) else []
    if not named:
        return []
    return [
        Fault(
            "over_itself",
            f"{named[0]} is a number over itself, the same whatever the rows are: what stands "
            "above the line and what stands below it are one number of the same rows. Write what "
            "the words tell the two apart by; where that is a question's to say (one group, out "
            "of all of them), nothing is computed until it is, and `missing` says so",
        )
    ]


def _divisor_unsaid(reading: Reading, whole: str) -> bool:
    """Whether a variance is computed, or its square root, and what it is divided by is quoted
    from none of the words (`whole`): of the two there are, which one is not the model's to
    choose."""
    if not any(m.aggregation in SPREADS for totals in reading.of_many() for m in totals):
        return False
    said = reading.record.divisor_said or ""
    return not said.strip() or not _written_in(said, _flat(whole))


# A code: its table, its column, and the value as the column holds it.
Code = tuple[str, str, str]

_QUOTE_IT = (
    "Where the catalog names the code, quote in `codes` the words that mean it, exactly, from "
    "the definition or a rule the calculation carries out"
)


def _meant(reading: Reading, named_codes: Set[Code], whole: str) -> set[Code]:
    """The codes said by the words quoted for them: each one the catalog names (what an
    undocumented one means is a guess), its words among those the reading is written by."""
    words = _flat(whole)
    return {
        code
        for c in reading.record.codes
        if (code := (c.table, c.column, c.value)) in named_codes
        and (said := _flat(c.words))
        and said in words
    }


def _quoted_of_another(view: KnowledgeSnapshot, reading: Reading) -> list[Fault]:
    """The codes whose words are what the catalog calls another code of the same column, and no
    part of what it calls this one: rows of the code called "called off" kept by the word
    "finished". Words that say more than that name may mean either, and are the reader's."""
    columns = {(t.id, c.name): c.value_labels for t in view.tables for c in t.columns}
    told = []
    for c in reading.record.codes:
        said = _flat(c.words)
        names = {
            value: [n for n in (_flat(label.meaning), _flat(label.display)) if n]
            for value, label in columns.get((c.table, c.column), {}).items()
        }
        its_own = names.pop(c.value, [])  # none: what it means is a guess (_unsaid)
        if not its_own or any(n in said or said in n for n in its_own):
            continue
        # With the ending that Korean and Japanese put on a name to say it of a thing.
        meant = [
            value
            for value, of in names.items()
            if any(re.fullmatch(rf"{re.escape(n)}[가-힣ぁ-ん]{{0,2}}", said) for n in of)
        ]
        told += [f"{c.words.strip()!r} is what the catalog calls {v}, not {c.value}" for v in meant]
    if not told:
        return []
    return [
        Fault(
            "code_of_another",
            f"words quoted in `codes` name another code of the column: {'; '.join(told)}. Keep "
            "rows by the code the words name, or quote the words that mean the one you keep",
        )
    ]


def _shortened(
    view: KnowledgeSnapshot, reading: Reading, named_codes: Set[Code], whole: str
) -> dict[Code, str]:
    """The codes no document names that are the short forms of the words quoted for them, each with
    those words: S, M and L of "small, medium, large". So where the column's codes say it by
    themselves: each word quoted is begun by one of its values alone, and every value no longer
    than those is one of them. A code alone is a guess (the A of a grade begins "active" too)."""
    words = _flat(whole)
    quoted: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for c in reading.record.codes:
        if (said := _flat(c.words)) and said in words:
            quoted[c.table, c.column][c.value] = " ".join(c.words.split())
    found: dict[Code, str] = {}
    for t in view.tables:
        for column in t.columns:
            said_of = quoted.get((t.id, column.name), {})
            if len(said_of) < 2 or any((t.id, column.name, v) in named_codes for v in said_of):
                continue
            longest = max(map(len, said_of))
            its_own = all(
                [v for v in column.values if _begins(v, w)] == [code] for code, w in said_of.items()
            )
            if its_own and {v for v in column.values if len(v) <= longest} == said_of.keys():
                found |= {(t.id, column.name, v): w for v, w in said_of.items()}
    return found


def _begins(code: str, words: str) -> bool:
    """Whether a code of letters alone is how `words`, longer than it, begin."""
    return code.isalpha() and len(code) < len(words) and _flat(words).startswith(_flat(code))


def _columns_said(view: KnowledgeSnapshot, reading: Reading) -> list[tuple[tuple[str, str], str]]:
    """What the documents say of each column a reading reads, by the column's own name."""
    return [
        (column, each["says"])
        for column in reading.columns()
        for each in documents_say(view, *column).get("document_says", [])
    ]


def _source_words(view: KnowledgeSnapshot, table: str, column: str) -> str:
    """What the source says of a column: of a field of a JSON column, what it says of that."""
    from core.knowledge.json_columns import field_of

    for t in view.tables:
        if t.id != table:
            continue
        if (found := field_of(t, column)) is not None:
            return found[0].source_description
        return next((c.source_description for c in t.columns if c.name == column), "")
    return ""


def _grounds(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    shortened: Mapping[Code, str],
    whole: str,
) -> list[str]:
    """What the reading took from the data and not from the words (`whole`), as it is kept for
    whoever reviews it: a column it reads for a name of the written formula that no column has,
    where the source gives the column that name, a column it reads that a document says of by
    its own name, a code read as the short form of its words, the words read as a day of the
    week, a month or a time, and a number added up over its days as the catalog alone tells of
    it."""
    names = {t.id: t.name for t in view.tables}
    read_ = reading.columns()
    held = {c.name.rpartition(".")[2].casefold() for t in view.tables for c in t.columns}
    words = "\n".join(_written(d, named, set())).replace("\\_", "_")
    told = [n for n in dict.fromkeys(_NAME.findall(words)) if n.casefold() not in held]
    said = [
        f"{names.get(table, table)}.{column}: {name}"
        for table, column in read_
        for name in told
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", _source_words(view, table, column))
    ]
    said += [
        f"{names.get(table, table)}.{column}: {words}"
        for (table, column), words in _columns_said(view, reading)
    ]
    said += [
        f"{names.get(table, table)}.{column} = {value}: {words}"
        for (table, column, value), words in shortened.items()
        if (table, column) in read_
    ]
    kept = {(k.of.table, k.of.column, k.value) for k in _kept_and_said(reading, whole)[0]}
    said += [
        f"{names[of]}.{column} = {value}: {' '.join(c.words.split())}"
        for c in reading.record.codes
        for of, column, value in document_dates.quoted_for(
            [(c.table, c.column, c.value)], reading.dates
        )
        if (of, column, value) in kept
    ]
    adds = (reading.record.days_added or "").strip()
    if adds and not _written_in(adds, _flat(whole)):
        said += [f"{names[table]}.{c}: {adds}" for table, c in _day_s_own(view, reading)]
    return list(dict.fromkeys(said))


def _each(value: str | list[str]) -> list[str]:
    return value if isinstance(value, list) else [value]


def _values(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    reading: Reading,
    whole: str,
    meant: Set[Code],
    quotes: Sequence[str],
) -> list[Fault]:
    """The values it reads as numbers or keeps rows by that no words (`whole`) write, nor
    mean (`meant`)."""
    for p in reading.parts():
        for _, m in _walk(p):
            if isinstance(m, Mapped):
                scores = {n.value: n.number for n in m.numbers}
                if swapped(m.column, scores, _scale_words(d, named, quotes, scores)):
                    return [
                        Fault(
                            "value_swapped",
                            "The scores are assigned to different categories than in the written "
                            "scale. Match each category to its own number, including every branch.",
                        )
                    ]
    if not (unsaid := _unsaid(view, reading, whole, meant)):
        return []
    return [
        Fault(
            "value_unsaid",
            f"values the words do not say: {', '.join(unsaid)}. {_QUOTE_IT}",
        )
    ]


def unsaid_values(
    view: KnowledgeSnapshot, values: Iterable[tuple[str, str, str]], words: str
) -> list[str]:
    """Of the values (table, column, value) rows are kept by, those that `words` neither write
    nor mean: by what the catalog or a document calls the code, or by the name of a yes or no
    column. A number's are not looked at: a limit is held to the numbers of the words."""
    said, days = _flat(words), _days(words)
    columns = {(t.id, c.name): c for t in view.tables for c in t.columns}
    unsaid = []
    for table, column, value in values:
        c = columns.get((table, column))
        if not value or _is_number(value) or (c is not None and yes_or_no(c)):
            continue
        label = c.value_labels.get(value) if c is not None else None
        called = [label.meaning, label.display] if label is not None else []
        held = Condition(table=table, column=column, op="=", value=value)
        if not (
            _value_written(value.strip(), words, said)
            or any(_flat(name) in said for name in called if _flat(name))
            or _a_day_said(held, value, days)
        ):
            unsaid.append(value)
    return unsaid


def _unsaid(
    view: KnowledgeSnapshot, reading: Reading, whole: str, meant: Set[Code]
) -> dict[str, None]:
    """The values of a reading that `whole` neither writes nor means (`meant`), in order. A yes
    or no column's are said by its name ("WristFlag ? 1 : 0")."""
    said, days = _flat(whole), _days(whole)
    flags = {(t.id, c.name) for t in view.tables for c in t.columns if yes_or_no(c)}
    unsaid: dict[str, None] = {}
    for p in reading.parts():
        for _, m in _walk(p):
            if isinstance(m, Mapped):
                values = [n.value for n in m.numbers]
            elif _of_a_date(reading, m):  # looked for as what it is (_dates_unsaid)
                continue
            elif isinstance(m, Condition) and (m.table, m.column) not in flags:
                values = [x for v in _each(m.value) if not _is_number(v) for x in _pieces(m, v)]
            elif isinstance(m, Moment) and m.day is not None and m.day not in days:
                unsaid[m.day.isoformat()] = None
                continue
            else:
                continue
            for v in values:
                if (
                    v
                    and not _value_written(v, whole, said)
                    and (m.table, m.column, v) not in meant
                    and not _a_day_said(m, v, days)
                ):
                    unsaid[v] = None
    return unsaid


def _of_another(
    view: KnowledgeSnapshot,
    defined: Sequence[DocumentDefinition],
    reading: Reading,
    rules: Sequence[Rule],
    use: Mapping[int, str],
    named_codes: Set[Code],
    answered: Set[str],
) -> list[Fault]:
    """What a calculation takes from a rule that defines another word (Rule.about, Rule.defines).
    Which column holds a thing such a rule may tell; a number, a value or a condition that it
    alone says is that word's: "clean it at a loss of 5%, or 30 days after the last time" is
    when a cleaning is due, and the loss to clean at is 5% (2026-12-25). A condition that
    writes neither (a yes or no, a missing value, two columns compared) does not show whose
    words it is by: with such a rule said to be carried out, it is asked.

    Not from one that was only placed on another word by who read its document. A memo that
    changes which nights are counted defines the takings made of them and not the nights, and its
    rules have no other word to be placed on. A reading is told where each was placed, and one that
    carries it out all the same takes from it what is so of its own word: of 46 readings of three
    businesses that were sent back for such a rule every one had, and 5 lost it; asked of it
    instead, 5 readings of 5 took it out (2026-12-29).

    How many of what a column holds are one of what is told is of the column, whichever word's
    definition says it: "the surcharge is told in pounds, and amounts are kept in pence". So is a
    number that does no more than turn what the calculation reads (_turning) asked of once, for a
    rate of the other word does so too ("the fee is twice the price"), and one written again is
    taken (2026-12-28)."""
    carried = {n: r for n, r in enumerate(rules, 1) if use[n] == "computed"}
    theirs = {n: r.about for n, r in carried.items() if r.about and r.defines}
    if not theirs:
        return []

    def lacking(words: str) -> tuple[set[Decimal], dict[str, None]]:
        shortened = _shortened(view, reading, named_codes, words)
        meant = _meant(reading, named_codes, words) | shortened.keys()
        numbers = _needed(reading, meant) - _says(reading, words)
        values = _unsaid(view, reading, words, meant)
        for k in document_dates.unsaid(*_kept_and_said(reading, words)):
            values[f"{k.of.said} {k.value}"] = None
        return numbers, values

    its_own = [own_words(o) for o in defined]
    its_own += [r.words() for n, r in carried.items() if n not in theirs]
    numbers, values = lacking("\n".join(its_own))
    of_none = lacking("\n".join([*its_own, *(carried[n].words() for n in theirs)]))
    alone = numbers - of_none[0]
    turning = alone & _turning(reading)
    taken = [f"{n:f}" for n in sorted(alone - turning)]
    taken += [v for v in values if v not in of_none[1]]
    taken += [f"the condition on {c}" for c in _wordless(view, reading)]
    row = reading.record.one_row
    if row is not None and _letters(row.quote) not in _letters("\n".join(its_own)):
        taken.append("the row in `one_row`")
    each = "; ".join(f"rule {n} is of {about!r}" for n, about in theirs.items())
    faults = []
    if taken:
        told = (
            f"{each}, not of this word, and is said to be computed. What it alone says is no part "
            f"of this calculation: {', '.join(taken)}. Write what the definition, `others` and "
            "the rules of this word say; that rule is then unchanged. Where it says how this "
            "word itself is computed, ask that in `missing`"
        )
        faults.append(Fault("rule_of_another", told))
    if turning and _OF_THE_COLUMN not in answered:
        told = (
            f"{each}, and it alone says {_listed(sorted(turning))}, by which the calculation "
            "multiplies or divides. Where the rule says in what unit a column this calculation "
            "reads is kept or told, that is of every word that reads the column, and the record "
            "is right as it stands: write the same again. Where it says how that other word is "
            "computed, take it out; the rule is then unchanged"
        )
        faults.append(Fault("unit_of_another", told, frozenset({_OF_THE_COLUMN})))
    return faults


# What is asked of a number that another word's rule alone says and that turns what is read.
_OF_THE_COLUMN = "rules: a number of another word's that turns a column"


def _turning(reading: Reading) -> set[Decimal]:
    """The numbers a calculation writes only to multiply what it reads by, or to divide it by, as
    how many of one unit another is: a whole number, or a part in ten of it ("pence" as 0.01).
    None of a limit, of what is added, or of what a row is given; nor a share, which takes a part
    of the thing."""
    every, turning = Counter[Decimal](), Counter[Decimal]()
    for p in reading.parts():
        for _, m in _walk(p):
            every.update(own_numbers(m))
            if not isinstance(m, Expression | FigureFormula) or m.op not in ("*", "/"):
                continue
            sides = [(m.right, m.left), *([(m.left, m.right)] if m.op == "*" else [])]
            for by, of in sides:
                if by is not None and by.number is not None and of is not None:
                    turning[exact(by.number)] += of.number is None
    return {
        n
        for n, times in turning.items()
        if n > 0 and times == every[n]
        if n == n.to_integral_value() or _power_of_ten(float(n))
    }


def _wordless(view: KnowledgeSnapshot, reading: Reading) -> dict[str, None]:
    """The columns a reading keeps rows by with no number and no value of the words: a yes or
    no, whether there is a value, one column against another. None that only keeps the rows a
    comparison passes over ("not K, or nothing says what it is": _for_the_unsaid)."""
    flags = {(t.id, c.name) for t in view.tables for c in t.columns if yes_or_no(c)}
    found: dict[str, None] = {}
    for p in reading.parts():
        each = [m for _, m in _walk(p)]
        beside = {id(c) for m in each if isinstance(m, ConditionTree) for c in _for_the_unsaid(m)}
        for m in each:
            if id(m) in beside:
                continue
            if isinstance(m, Condition) and (
                m.op in ("is null", "is not null") or (m.table, m.column) in flags
            ):
                found[reading.own((m.table, m.column))[1]] = None
            elif isinstance(m, ColumnsCompared):
                found[reading.own((m.column.table, m.column.column))[1]] = None
    return found


def _for_the_unsaid(rows: ConditionTree) -> Iterator[Condition]:
    """The conditions of a choice that a row has no value of a column, beside one of what the
    column is not: SQL passes over such a row there, and "all but K" means it too."""
    for x in rows.any_of:
        if isinstance(x, Condition) and x.op == "is null":
            others = (m for y in rows.any_of if y is not x for _, m in _walk(y))
            if any(
                isinstance(m, Condition)
                and m.op in ("!=", "not in", "not like")
                and (m.table, m.column) == (x.table, x.column)
                for m in others
            ):
                yield x


def _unheld(view: KnowledgeSnapshot, reading: Reading) -> list[Fault]:
    """The columns it keeps rows by values of, none of which the column holds, its source
    lists or a document names a code of: it would find nothing, and which of the column's
    values the words mean is asked. One of them held is enough: a state no row is in now is
    a state all the same. A number and a day are no names."""
    columns = {(t.id, c.name): c for t in view.tables for c in t.columns}
    kept: dict[Code, None] = {}
    found: set[tuple[str, str]] = set()
    for p in reading.parts():
        for _, m in _walk(p):
            if not isinstance(m, Condition) or m.op not in ("=", "in", "like"):
                continue
            column = columns.get(at := (m.table, m.column))
            if column is None or not column.values or yes_or_no(column):
                continue
            source = _flat(_source_words(view, *at))
            for v in _each(m.value):
                if not v or _is_number(v) or day_of(v) is not None:
                    found.add(at)
                    continue
                kept[(*at, v)] = None
                said = [x for x in _pieces(m, v) if x]
                if any(
                    _matches(m.op, v, held) for held in (*column.values, *column.value_labels)
                ) or all(_written_in(x, source) for x in said):
                    found.add(at)
    lacking = {(t, c): columns[t, c].values for t, c, _ in kept if (t, c) not in found}
    return [
        Fault(
            "value_unheld",
            f"{at[1]} holds none of the values its rows are kept by, and its source lists none: "
            f"{', '.join(v for *of, v in kept if tuple(of) == at)}. It holds "
            f"{', '.join(values[:12])}. Keep rows by one of these only where the words say "
            "it; else ask in missing which of them is meant.",
        )
        for at, values in lacking.items()
    ]


def _matches(op: str, value: str, held: str) -> bool:
    """Whether a condition's value is one a column holds; of a pattern, whether it finds it."""
    if op != "like":
        return value == held
    pattern = "".join({"%": ".*", "_": "."}.get(x, re.escape(x)) for x in value)
    return re.fullmatch(pattern, held, re.IGNORECASE | re.DOTALL) is not None


# The first year of each era that Japan counts its years by: the calendar's own, as the names
# of the months are ("令和13年" is the thirteenth of the last, 2031).
_ERAS = {"明治": 1868, "大正": 1912, "昭和": 1926, "平成": 1989, "令和": 2019}
# The figures of a date in letters, one by one ("二〇三一") or by their tens ("二十一"), and the
# word for the first year of an era.
_IN_LETTERS = str.maketrans("〇一二三四五六七八九元", "01234567891")
_NUMERAL = "[一二三四五六七八九]"
_PART = rf"(?:\d{{1,2}}|{_NUMERAL}?十{_NUMERAL}?|{_NUMERAL})"
_YEAR = rf"(?:(?<!\d)\d{{4}}|[〇一二三四五六七八九]{{4}}|(?:{'|'.join(_ERAS)})\s*(?:元|{_PART}))"
_MARK = r"(?:[-/.]|\s*[^\W\d_])\s*"
# A day in figures ("2026-04-01", "2026. 4. 1", a year, a month and a day each with its own
# mark after it), and one with its month in letters, before the day or after it.
_FIGURES = re.compile(rf"({_YEAR}){_MARK}({_PART}){_MARK}({_PART})(?!\d)")
_DAY_FIRST = r"(?<!\w)(\d{1,2})(?:st|nd|rd|th)?\s+([^\W\d_]{3,9})\.?"
_MONTH_FIRST = r"(?<!\w)([^\W\d_]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
_LETTERS = re.compile(rf"(?:{_DAY_FIRST}|{_MONTH_FIRST}),?\s+(\d{{4}})(?!\d)")
# A month with its year, in figures or by its name.
_MONTH_FIGURES = re.compile(rf"({_YEAR}){_MARK}({_PART})(?!\d)")
_MONTH_LETTERS = re.compile(r"(?<!\w)([^\W\d_]{3,9})\.?,?\s+(\d{4})(?!\d)")
# The same of a day of no year, each number of it in figures with its own mark after it.
_IN_A_YEAR = re.compile(r"(?<!\d)(\d{1,2})\s*[^\W\d_]\s*(\d{1,2})\s*[^\W\d_]")
_DAY_IN_A_YEAR, _MONTH_IN_A_YEAR = (
    re.compile(shape + r"(?!\w)") for shape in (_DAY_FIRST, _MONTH_FIRST)
)


def _days(words: str) -> set[date]:
    """The days the words write, whole: a day of no year is none."""
    return {day for _, day in _dated(words)}


def _days_said(words: str) -> set[date]:
    """The days the words write, and the first of each month they write with its year and no
    day ("from April 2031")."""
    return {day for _, day in day_places(words)}


def day_places(words: str) -> list[tuple[tuple[int, int], date]]:
    """Where the words write each of those days (_days_said)."""
    found = [(m.span(), day) for m, day in _dated_at(words)]
    alone = words
    for (start, end), _ in found:
        alone = alone[:start] + " " * (end - start) + alone[end:]
    months = [(m.span(), _year(m[1]), _figure(m[2])) for m in _MONTH_FIGURES.finditer(alone)]
    months += [(m.span(), int(m[2]), _month(m[1]) or 0) for m in _MONTH_LETTERS.finditer(alone)]
    firsts = [(at, date(y, month, 1)) for at, y, month in months if 1 <= month <= 12 and y]
    return [*found, *firsts]


def _dated(words: str) -> Iterator[tuple[str, date]]:
    """Each day the words write, as it is written."""
    return ((m[0], day) for m, day in _dated_at(words))


def _dated_at(words: str) -> Iterator[tuple[re.Match[str], date]]:
    found = [(m, _year(m[1]), _figure(m[2]), _figure(m[3])) for m in _FIGURES.finditer(words)]
    for m in _LETTERS.finditer(words):
        before, month, first, after, year = m.groups()
        if of := _month(month or first):
            found.append((m, int(year), of, int(before or after)))
    for whole, y, month_, d in found:
        try:
            yield whole, date(y, month_, d)
        except ValueError:
            continue


def _year(written: str) -> int:
    """The year a date writes: the calendar's own, or one of an era counted from its first."""
    era, nth = written[:2], written[2:].strip()
    return _ERAS[era] + _figure(nth) - 1 if era in _ERAS else _figure(written)


def _figure(written: str) -> int:
    """A number of a date, in digits or in letters."""
    tens, ten, ones = written.translate(_IN_LETTERS).partition("十")
    return int(f"{tens or 1}{ones or 0}") if ten else int(tens)


def _month(name: str) -> int | None:
    """Which month a word is the name of, whole or cut short."""
    for shape in ("%B", "%b"):
        try:
            return datetime.strptime(name, shape).month
        except ValueError:
            continue
    return None


def _dated_in_a_year(words: str) -> Iterator[tuple[str, tuple[int, int]]]:
    """Each day the words write without its year, as it is written: its month and its day."""
    for m in _IN_A_YEAR.finditer(words):
        yield m[0], (int(m[1]), int(m[2]))
    lettered = [(m[0], m[2], m[1]) for m in _DAY_IN_A_YEAR.finditer(words)]
    lettered += [(m[0], m[1], m[2]) for m in _MONTH_IN_A_YEAR.finditer(words)]
    for whole, month, day in lettered:
        if of := _month(month):
            yield whole, (of, int(day))


def _a_day_said(m: BaseModel, value: str, days: Set[date]) -> bool:
    """Whether a value is a day the words write, or the end of one ("until the 31st" is
    before the 1st: of a column of times, no other way writes it right)."""
    if (day := day_of(value)) is None:
        return False
    ends = isinstance(m, Condition) and m.op in (">=", "<")
    return day in days or (ends and any((day - d).days == 1 for d in days))


def _written_in(value: str, words: str) -> bool:
    """Whether `words` (flat) write a value. A short one stands in other words by chance (an R
    in "are"): it is written where it is a word of its own, a particle after it or not."""
    said = _flat(value)
    if len(said) > 3 or not said.isascii():
        return said in words
    return re.search(rf"(?<![a-z0-9_]){re.escape(said)}(?![a-z0-9_])", words) is not None


# A letter by itself that a sentence begins with, a word after it: how a word of one letter is
# written there, whatever its case is elsewhere ("A shift of that kind is ...").
_BEGINS_ONE = re.compile(r"(?:^|[.!?\u3002]\s+)([^\W\d_])(?=\s+[^\W\d_])", re.MULTILINE)


def _value_written(value: str, words: str, said: str) -> bool:
    """Whether `words` (`said`, flat) write the value rows are kept by. A code of one letter or
    two is as short as the small words of a sentence ("a shift", "in", "no"): it is written
    where its case is its own, and not by the letter a sentence begins with."""
    if not _written_in(value, said):
        return False
    code = value.strip()
    if len(code) > 2 or not (code.isascii() and code.isalpha()):
        return True
    first = {m.start(1) for m in _BEGINS_ONE.finditer(words)}
    places = re.finditer(rf"(?<![A-Za-z0-9_]){code}(?![A-Za-z0-9_])", words)
    return any(m.start() not in first for m in places)


def _flat(words: str) -> str:
    """Words as one passage is found in another: a mark before a sign, spaces and case aside."""
    return " ".join(words.replace("\\", "").split()).casefold()


def _is_number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True
