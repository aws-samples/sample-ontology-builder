"""The dates a spec names as chosen among several of a row (definition table date.chosen): the view
of the knowledge that holds them, and the SQL of one.

One is a column of the view (core/knowledge/chosen_dates.py), so everything that reads a date reads
it: a period, a bucket, a condition, an order.
"""

from collections.abc import Callable, Iterator
from typing import Any

from pydantic import BaseModel
from sqlglot import exp

from core.knowledge.chosen_dates import Chosen, among_of, split, with_chosen
from core.knowledge.model import KnowledgeSnapshot
from core.query.asked_words import READER
from core.query.plan.bound import BoundColumn
from core.query.plan.lower_values import as_day
from core.query.plan.resolve_tables import bound_column


def _written(node: Any) -> Iterator[str]:
    """Every text a spec, or a piece of one, holds."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _written(getattr(node, name))
    elif isinstance(node, dict):
        for value in node.values():
            yield from _written(value)
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _written(value)


def with_chosen_of(snapshot: KnowledgeSnapshot, spec: BaseModel) -> KnowledgeSnapshot:
    """The knowledge with the choices among dates `spec` names as columns of their tables."""
    names = {x for x in _written(spec) if "(" in x and split(x) is not None}
    return with_chosen(snapshot, names, READER.get())


def chosen_expr(column: BoundColumn, ref: Callable[[str], exp.Expr]) -> exp.Expr | None:
    """A date chosen among others as SQL, each of them read by `ref`: as the times they are, or
    by their days where they are not all of one TIMESTAMP type. None of any other column."""
    table = column.table.knowledge
    found = among_of(table, column.name) if "(" in column.name else None
    if found is None:
        return None
    chosen, among = found
    by_day = column.type.lower().startswith("date")
    first, *rest = (
        as_day(bound_column(table, c.name), ref(c.name)) if by_day else ref(c.name) for c in among
    )
    if chosen.kind == "first_of":
        return exp.Coalesce(this=first, expressions=rest)
    # Trino's GREATEST and LEAST are NULL where one of theirs is, as the definition says.
    kind = exp.Greatest if chosen.kind == "latest_of" else exp.Least
    return kind(this=first, expressions=rest, ignore_nulls=False)


_CALLED = {"first_of": "COALESCE", "latest_of": "GREATEST", "earliest_of": "LEAST"}


def chosen_text(chosen: Chosen, table: str) -> str:
    """A date chosen among others of `table` as one who writes SQL is told it."""
    return f"{_CALLED[chosen.kind]}({', '.join(f'{table}.{name}' for name in chosen.among)})"
