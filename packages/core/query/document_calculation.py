"""A calculation a document defines, read onto the catalog once, at the document's analysis,
into the structures a QuerySpec computes with, and held to the document's words by code.

Beside core.query.document_held, which reads a formula written in names, numbers and
+ - * / on one table with no model: of the 124 formulas a public benchmark's glossaries
write it holds 22 (2026-12-23). The others write a limit ("capped at 1.0"), values read as
numbers ("Low = 1"), an absolute value, a choice by conditions, a maximum or an average
over rows, columns of two tables: each of which a QuerySpec computes already. What was
missing is the words written in its fields before a question asks, so that the question's
writer refers to the calculation by id and never writes it out.

What a document's analysis read is kept with the definition (DocumentDefinition.
calculation) and given to a question only as it still stands (`as_read`): the knowledge a
question reads binds it, and every other definition whose calculation stands in it says
what it said then. Else the question is given the document's words, as before.
"""

import hashlib
from collections.abc import Sequence

from pydantic import ValidationError

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_held import document_id
from core.query.held import HeldDefinition
from core.query.spec import Measure, QuerySpec


def says(d: DocumentDefinition) -> str:
    """The digest of what a definition says of its word: its meaning and its formula."""
    said = " ".join(f"{d.meaning}\n{d.formula}".split())
    return hashlib.sha256(said.encode()).hexdigest()[:16]


def as_read(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, others: Sequence[DocumentDefinition]
) -> HeldDefinition | None:
    """`d`'s calculation as its analysis read it, where it stands on `snapshot` (module doc);
    None where it was not read, or no longer stands."""
    if d.calculation is None:
        return None
    try:
        held = HeldDefinition.model_validate(d.calculation.held)
    except ValidationError:
        return None
    if held.id != document_id(d.document_id, d.word) or not held.whole:
        return None
    now: dict[str, set[str]] = {}
    for o in others:
        now.setdefault(o.word, set()).add(says(o))
    if any(now.get(word) != {said} for word, said in d.calculation.written_with.items()):
        return None
    return held if unbound(snapshot, held) is None else None


def unbound(snapshot: KnowledgeSnapshot, held: HeldDefinition) -> str | None:
    """Why the compiler does not compute `held` on `snapshot` (its code), or None: every
    column there and of its kind, every mapped value one its column holds, every table
    reached as the figure reads it."""
    from core.query.plan import PlanRefusal, compile_plan

    view = with_field_columns(snapshot)
    try:
        compile_plan(view, alone(held))
    except PlanRefusal as refused:
        return refused.code
    except (StopIteration, KeyError) as missing:
        return f"missing.{type(missing).__name__}"
    return None


def alone(held: HeldDefinition) -> QuerySpec:
    """A spec of `held` and nothing else: its measures, or a figure averaged and a
    condition's rows counted on its table."""
    if held.kind == "measures":
        measures = held.measures
    elif held.kind == "figure":
        measures = [
            Measure(aggregation="avg", table=held.table, expression=held.figure, label=held.term)
        ]
    else:
        assert held.condition is not None
        measures = [
            Measure(
                aggregation="count", table=held.table, filters=[held.condition], label=held.term
            )
        ]
    return QuerySpec(answerable=True, measures=measures)
