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
    _names_a_value,
)
from core.knowledge.document_definitions import DocumentDefinition, canonical
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot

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
    computed of it."""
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
    if not lacking and not figures:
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
        if not names:
            continue
        view = view or with_field_columns(snapshot)
        # Of codes the documents name, only a number made of parts was put to a column for its
        # nearness: what else its words name is why such rows are called so.
        codes = not read.comparisons and {(c.table, c.column) for c in _each(read)} <= coded
        apart = [
            name
            for name in names
            if not _held_by_a_column(view, read, lacking.get(name) or figures[name])
            and (
                _over_rows(snapshot, read, figures[name])
                if name in figures
                else not codes or any(_made_of_parts(d) for d in lacking[name])
            )
        ]
        if apart:
            built[i] = apart
    return built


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

    text = f"{d.meaning}\n{d.formula}"
    for beside in [p.words for p in read.left_out if p.what in ASIDE]:
        text = text.replace(beside, " ")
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

    reads = {(c.table, c.column) for c in _each(read)}
    reads |= {(c.table, name) for c in read.comparisons for name in (c.column, c.other)}
    if read.table and read.column:
        reads.add((read.table, read.column))
    forms = {_letters(form) for d in named for form in word_forms(d.word)}
    formulas = " ".join(_letters(d.formula) for d in named)
    for table in view.tables:
        for c in table.columns:
            if (table.id, c.name) not in reads:
                continue
            field = c.name.rpartition(".")[2]
            called = {_letters(x) for x in (c.name, field, c.label)} - {""}
            if called & forms and _letters(field) not in formulas:
                return True
    return False


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())
