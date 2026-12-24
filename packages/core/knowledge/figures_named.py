"""Definitions read as rows, held to the other definitions their words name.

One definition is read onto the catalog at a time (definition_structure.read_definition): its
reader sees the whole catalog and no other definition. A name its words are built on may be
another's that no column holds row by row: a score the documents make of several parts, an
average over a thing's records, a state the data does not have. Read alone, the name was put to
the column nearest it, and the rows counted are not those the documents say. Told here by code,
of what each was read to, and never by a model.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Sequence

from core.knowledge.definition_structure import (
    DefinedCondition,
    StructuredDefinition,
    _counts_rows,
    _letters,
    _names_a_value,
    catalog_names,
    says,
)
from core.knowledge.document_definitions import DocumentDefinition, canonical, said_at
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.semantics import _norm

# The parts of a definition that say nothing of which rows it means.
ASIDE = ("remark", "usual", "each_of")
# What is computed over many rows of a column.
_OVER_ROWS = ("avg", "sum", "min", "max")


def built_on(
    snapshot: KnowledgeSnapshot, found: Sequence[DocumentDefinition]
) -> dict[int, list[str]]:
    """The names each definition read whole says of others that no row of the data holds, by
    its place in `found`: one it is built on makes what it was read to another figure. A name
    the catalog calls a column its structure reads is held by that column, unless the other is
    computed of it; so is one said only inside that column's longer name. What the data calls
    the rows themselves is no such name, whatever its definition leaves out of them. A rule is
    held to what else is said of the class it puts its rows in too (_left_open)."""
    from core.query.definition_choice import definitions_said

    canon = canonical(snapshot)
    by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in found:
        if d.word:
            by_word[canon(d.word)].append(d)
    lacking, figures = {}, {}
    for held in by_word.values():
        if any(_figure(d) for d in held):
            figures[held[0].word] = held
        elif any(_not_held(d) for d in held) and not any(_held(d) for d in held):
            lacking[held[0].word] = held
    classes = _classes_in_part(found) if any(d.by_rule and d.structure for d in found) else []
    if not lacking and not figures and not classes:
        return {}
    said = definitions_said(snapshot, [*lacking, *figures], as_written=True)
    coded = {
        (c["table"], c["column"]) for d in found for c in (d.structure or {}).get("code_labels", [])
    }
    view: KnowledgeSnapshot | None = None
    built: dict[int, list[str]] = {}
    for i, d in enumerate(found):
        read = StructuredDefinition.model_validate(d.structure) if d.structure else None
        if read is None or not read.mapped or not _limits(read) or _is_its_value(d, read):
            continue
        names = _others_said(d, read, said, canon)
        of_its_name = _left_open(d, read, classes, canon) if d.by_rule else {}
        if not names and not of_its_name:
            continue
        view = view or with_field_columns(snapshot)
        # Of codes the documents name, only a number made of parts was put to a column for its
        # nearness: what else its words name is why such rows are called so.
        codes = not read.comparisons and {(c.table, c.column) for c in _each(read)} <= coded
        apart = [
            name
            for name in _outside_columns(view, d, read, said, names)
            if not _held_by_a_column(view, read, lacking.get(name) or figures[name])
            and (
                _over_rows(snapshot, read, figures[name])
                if name in figures
                else not (codes or _are_its_rows(view, read, lacking[name]))
                or any(_made_of_parts(d) for d in lacking[name])
            )
        ]
        apart += [
            name
            for name, open_ in of_its_name.items()
            if name not in apart and not codes and not _are_its_rows(view, read, open_)
        ]
        if apart:
            built[i] = apart
    return built


# A class of rows, by its name, and the statement that says it by more than its reading holds.
_InPart = tuple[str, StructuredDefinition, DocumentDefinition]


def _classes_in_part(found: Sequence[DocumentDefinition]) -> list[_InPart]:
    """The classes whose rows a statement tells by what no column says, whatever it was read
    to count: a word's, or the one a rule of no name puts rows in."""
    parts = []
    for d in found:
        made = StructuredDefinition.model_validate(d.partial or {"mapped": False})
        name = d.word or made.assigns
        if not d.structure and name and made.table and _counts(made) and _not_held(d):
            parts.append((name, made, d))
    return parts


def _left_open(
    d: DocumentDefinition,
    read: StructuredDefinition,
    classes: Sequence[_InPart],
    canon: Callable[[str], str],
) -> dict[str, list[DocumentDefinition]]:
    """The classes of the same rows that the one a rule puts its rows in is called by, and
    that are read in part, with what says each. "One of over 100 points counts as a guest of a
    long stay" is of a class its page tells by more ("a stay is long by its season"): it says
    which rows are counted in as well, or which of them it is about, never what all of them
    are. One of a shorter name said in the class's own, or of that very name where another
    rule puts rows in it."""
    from core.query.definition_choice import word_forms

    found: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for name, made, other in classes:
        if made.table != read.table:
            continue
        if canon(name) == canon(d.word):
            if other.by_rule:
                found[name].append(other)
        elif any(says(d.word, form) for form in word_forms(name)):
            found[name].append(other)
    return found


def _limits(read: StructuredDefinition) -> bool:
    return bool(read.conditions or read.comparisons or read.related_rows)


def _is_its_value(d: DocumentDefinition, read: StructuredDefinition) -> bool:
    """Whether the definition is of a value a column holds ("Sky: Clear"): its rows are the
    value's, whatever else its words say those are like."""
    each = read.conditions
    return (
        bool(each)
        and not read.comparisons
        and not read.related_rows
        and len({(c.table, c.column) for c in each}) == 1
        and all(_names_a_value(d.word, read.model_copy(update={"conditions": [c]})) for c in each)
    )


def _others_said(
    d: DocumentDefinition,
    read: StructuredDefinition,
    said: Callable[[str], list[str]],
    canon: Callable[[str], str],
) -> list[str]:
    """The names a definition says of others, by its words without the parts said beside
    them: never its own, by any form a text says it by (its initials), nor one said only as a
    part of its own ("Late order" of "Late order rate")."""
    from core.query.definition_choice import word_forms

    text = _told_by(d, read)
    own = word_forms(d.word)
    of_own = {canon(form) for form in own}
    names = [n for n in said(text) if of_own.isdisjoint(canon(f) for f in word_forms(n))]
    inside = [n for n in names if any(canon(n) in form for form in of_own)]
    if inside:
        for form in own:
            text = re.sub(re.escape(form), " ", text, flags=re.IGNORECASE)
        again = said(text)
        names = [n for n in names if n not in inside or n in again]
    return names


def _told_by(d: DocumentDefinition, read: StructuredDefinition) -> str:
    """What a definition says, without the parts said beside it."""
    text = f"{d.meaning}\n{d.formula}"
    for beside in [p.words for p in read.left_out if p.what in ASIDE]:
        text = text.replace(beside, " ")
    return text


def _outside_columns(
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    read: StructuredDefinition,
    said: Callable[[str], list[str]],
    names: Sequence[str],
) -> list[str]:
    """Of the `names` a definition says, those it says elsewhere than inside the longer name
    of a column its structure reads: "annual sales of 100,000 or more", read on a column the
    catalog calls Annual sales, says nothing of what another document computes "sales" of."""
    from core.query.definition_choice import word_forms

    forms = {name: word_forms(name) for name in names}
    longer = {
        called
        for _, column in _columns_read(view, read)
        for called in catalog_names(column)
        for name in names
        if any(says(called, form) for form in forms[name])
        and _letters(called) not in {_letters(form) for form in forms[name]}
    }
    if not longer:
        return list(names)
    text = _norm(_told_by(d, read))
    for called in sorted(longer, key=len, reverse=True):
        while (at := said_at(view, called, text, exact=True, names={})) is not None:
            text = f"{text[: at[0]]} | {text[at[1] :]}"
    still = said(text)
    return [name for name in names if name in still]


def _are_its_rows(
    view: KnowledgeSnapshot, read: StructuredDefinition, named: Sequence[DocumentDefinition]
) -> bool:
    """Whether a word no column holds (`named`, what is said of it) is what the data calls the
    rows `read` is of: read to count every one of them, what its reading leaves out says what
    those are like ("Booking: a place reserved, by phone or online"), and a class of them is
    said by it. A class no column says is read to count every row too ("Late: after the
    promised hour"), and is no name of theirs in the catalog: what is built on that one is
    another's (2026-12-24: 3 of the 48 so read in 24 projects were their rows' name)."""
    from core.query.definition_choice import word_forms

    tables = {read.table, *(c.table for c in _each(read)), *(c.table for c in read.comparisons)}
    for d in named:
        if not _not_held(d):
            continue
        made = StructuredDefinition.model_validate(d.structure or d.partial or {"mapped": False})
        narrowed = _limits(made) or made.joined == "any" or _made_of_parts(d)
        if made.table not in tables or not _counts(made) or narrowed:
            return False
        if not any(
            says(called, form) or said_at(view, form, called, names={}) is not None
            for called in _rows_called(view, made)
            for form in word_forms(d.word)
        ):
            return False
    return True


def _counts(made: StructuredDefinition) -> bool:
    """Whether a structure is of rows, counted or only told, and of no figure over them."""
    if made.aggregation is None:
        return made.column is None
    return made.aggregation in ("count", "count_distinct")


def _rows_called(view: KnowledgeSnapshot, made: StructuredDefinition) -> list[str]:
    """What the catalog calls the rows a structure counts: their table, its key, the column
    counted, the concept that key is of, and a metric that counts them all."""
    found: list[str] = []
    for table in view.tables:
        if table.id == made.table:
            keys = {*table.key_columns, *table.grain_columns, made.column}
            found += catalog_names(table)
            found += [name for c in table.columns if c.name in keys for name in catalog_names(c)]
    for concept in view.concepts:
        if any(b.identity and b.table == made.table for b in concept.bindings):
            found += catalog_names(concept)
    for metric in view.metrics:
        counts = (metric.table, metric.aggregation, metric.target_column)
        if counts == (made.table, made.aggregation, made.column) and not metric.filters:
            found += catalog_names(metric)
    return found


def _held(d: DocumentDefinition) -> bool:
    """Whether the data gives what a word means: rows it counts, codes, figures it lists."""
    return bool(d.members or d.equivalent or (d.structure or {}).get("mapped"))


def _figure(d: DocumentDefinition) -> bool:
    """Whether a word was read to a figure over many rows of a column."""
    made = d.structure or {}
    return bool(made.get("mapped") and made.get("aggregation") in _OVER_ROWS and made.get("column"))


def _not_held(d: DocumentDefinition) -> bool:
    """Whether a definition was read and found to say what no column does: how a number is
    made, a condition with none to say it, one of several that is enough. Of one not read, or
    of one that only tells several classes apart, that is not known."""
    if d.formula:
        return True
    read = StructuredDefinition.model_validate(d.structure or d.partial or {"mapped": False})
    whats = {p.what for p in read.left_out}
    return (
        read.joined == "any"
        or bool(whats & {"condition", "computation"})
        or bool(read.unmapped and not whats)
    )


def _made_of_parts(d: DocumentDefinition) -> bool:
    """Whether a definition says how a number is made: by its formula, or by what its reading
    left out as a computation."""
    read = StructuredDefinition.model_validate(d.structure or d.partial or {"mapped": False})
    return bool(d.formula) or any(p.what == "computation" for p in read.left_out)


def _over_rows(
    snapshot: KnowledgeSnapshot, read: StructuredDefinition, named: Sequence[DocumentDefinition]
) -> bool:
    """Whether the structure limits row by row what its words limit over many: the column a
    figure they name is computed of (an average over 50 is no row over 50). The largest is
    over a line where one row is, the smallest under it; a sum is its row's own where the rows
    summed are those counted (an order's sales)."""
    for d in named:
        made = StructuredDefinition.model_validate(d.structure or {"mapped": False})
        if not _figure(d) or not made.table:
            continue
        ops = {c.op for c in _each(read) if (c.table, c.column) == (made.table, made.column)}
        if not ops:
            continue
        if made.aggregation == "max" and ops <= {">", ">="}:
            continue
        if made.aggregation == "min" and ops <= {"<", "<="}:
            continue
        counts = read.aggregation is None or _counts_rows(
            snapshot, made.table, read.aggregation, read.column
        )
        if made.aggregation == "sum" and read.table == made.table and counts:
            continue
        return True
    return False


def _each(read: StructuredDefinition) -> list[DefinedCondition]:
    return [*read.conditions, *(c for r in read.related_rows for c in r.conditions)]


def _held_by_a_column(
    view: KnowledgeSnapshot, read: StructuredDefinition, named: Sequence[DocumentDefinition]
) -> bool:
    """Whether a column the structure reads is what the name says: called so in the catalog,
    and none the name's own formula makes its figure of."""
    from core.query.definition_choice import word_forms

    forms = {_letters(form) for d in named for form in word_forms(d.word)}
    formulas = " ".join(_letters(d.formula) for d in named)
    for field, c in _columns_read(view, read):
        called = {_letters(x) for x in (c.name, field, c.label)} - {""}
        if called & forms and _letters(field) not in formulas:
            return True
    return False


def _columns_read(
    view: KnowledgeSnapshot, read: StructuredDefinition
) -> list[tuple[str, ColumnKnowledge]]:
    """The columns a structure reads, each with its own name (a JSON field's, its last key)."""
    reads = {(c.table, c.column) for c in _each(read)}
    reads |= {(c.table, name) for c in read.comparisons for name in (c.column, c.other)}
    if read.table and read.column:
        reads.add((read.table, read.column))
    return [
        (c.name.rpartition(".")[2], c)
        for table in view.tables
        for c in table.columns
        if (table.id, c.name) in reads
    ]
