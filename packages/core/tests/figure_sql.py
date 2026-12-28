"""A calculation's structures written as the SQL a reader of documents writes them in
(core.query.written_sql, the other way round): what a test or a recorded reading holds as a
spec's JSON, said as the model says it now."""

import json
from collections.abc import Mapping, Sequence, Set
from typing import Any

from pydantic import TypeAdapter

from core.knowledge.document_definitions import DocumentDefinition
from core.query import document_calculation as dc
from core.query.plan.expression import exact
from core.query.spec import (
    Condition,
    ConditionTree,
    Expression,
    Mapped,
    Measure,
)

_ROWS: TypeAdapter[Condition | ConditionTree] = TypeAdapter(Condition | ConditionTree)


def as_written(wrote: Mapping[str, Any], names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """A reading as a model writes it (`record_calculation`), from one that holds its figure,
    its condition, its classes or its measures in a spec's structures. A relation it names is
    told by no words."""
    sql = Written(names or {})
    held = ("table", "figure", "condition", "classes", "measures")
    said = {k: v for k, v in wrote.items() if k not in held}
    if wrote.get("figure") is not None:
        said["figure"] = sql.number(Expression.model_validate(wrote["figure"]))
    if wrote.get("condition") is not None:
        said["condition"] = sql.rows(_ROWS.validate_python(wrote["condition"]))
    if wrote.get("classes") is not None:
        said["classes"] = [
            {"name": name, "condition": of and sql.rows(_ROWS.validate_python(of))}
            | ({"rest": rest[0]} if rest else {})
            for name, of, *rest in wrote["classes"]
        ]
    if wrote.get("measures") is not None:
        each = [Measure.model_validate(m) for m in wrote["measures"]]
        said["measures"] = [{"label": m.label, "sql": sql.measure(m, each)} for m in each]
    return said | ({"through": sql.roles()} if sql.through else {})


# What a reading that holds a thing to a number of its rows is asked once, of which month they are:
# one that writes the same again has answered that they are of none alone.
OF_NO_MONTH = frozenset({"anew: of each"})


def held_to_words(
    view: Any,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    wrote: Any,
    rules: Sequence[Any] = (),
    headings: Mapping[str, str] | None = None,
    answered: Set[str] = OF_NO_MONTH,
) -> Any:
    """`dc.held_to_words` of a reading that quotes the definition's own first words as the clause
    that says how it is computed (`says_how`), where it names none itself."""
    said = _saying(wrote, d.word, dc.own_words(d))
    return dc.held_to_words(view, d, named, said, rules, headings, answered)


def answered(request: Mapping[str, Any], wrote: Mapping[str, Any]) -> dict[str, Any]:
    """What a fake model writes to a request: `wrote`, with such a clause of the definition it
    was given."""
    given = json.loads(request["messages"][0]["content"][0]["text"])
    said = given["definition"]
    return _saying(wrote, given["word"], said if isinstance(said, str) else said[0]["says"])


def _saying(wrote: Mapping[str, Any], word: str, words: str) -> dict[str, Any]:
    aside = [x["quote"] for x in wrote.get("left_out") or [] if isinstance(x, dict)]
    lines = [x for x in words.split("\n") if x.strip() and x.strip() != word]
    free = [x for x in lines if not any(x in quote for quote in aside)]
    return {"says_how": next(iter([*free, *lines]), ""), **wrote}


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class Written:
    """`names`: a table's name in the SQL by its id. A table read through relations of its
    own (`via`) is one of `through`, named there."""

    def __init__(self, names: Mapping[str, str]):
        self.names = names
        self.through: dict[tuple[str, tuple[str, ...]], str] = {}

    def table(self, table: str, via: Sequence[str] = ()) -> str:
        if not via:
            return quoted(self.names.get(table, table))
        named = self.through.setdefault((table, tuple(via)), f"role{len(self.through) + 1}")
        return quoted(named)

    def column(self, m: Any) -> str:
        return f"{self.table(m.table, getattr(m, 'via', ()))}.{quoted(m.column)}"

    def roles(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "table": table, "via": list(via), "said": ""}
            for (table, via), name in self.through.items()
        ]

    def number(self, e: Expression) -> str:
        if e.number is not None:
            return f"{exact(e.number):f}"
        if e.column is not None:
            return self.column(e.column)
        if e.mapped is not None:
            return self.mapped(e.mapped)
        if e.sqrt is not None:
            return f"SQRT({self.number(e.sqrt)})"
        if e.applied is not None:
            return f"{e.applied.name.upper()}({', '.join(map(self.number, e.applied_to()))})"
        if e.case is not None:
            whens = "".join(
                f" WHEN {self.rows(b.when)} THEN {self.number(b.then)}" for b in e.case.branches
            )
            last = "" if e.case.otherwise is None else f" ELSE {self.number(e.case.otherwise)}"
            return f"CASE{whens}{last} END"
        assert e.op is not None and e.left is not None and e.right is not None
        return f"({self.number(e.left)} {e.op} {self.number(e.right)})"

    def mapped(self, m: Mapped) -> str:
        whens = "".join(f" WHEN {text(n.value)} THEN {exact(n.number):f}" for n in m.numbers)
        last = "" if m.otherwise is None else f" ELSE {exact(m.otherwise):f}"
        return f"CASE {self.column(m)}{whens}{last} END"

    def rows(self, c: Condition | ConditionTree) -> str:
        if isinstance(c, Condition):
            return self.condition(c)
        if c.compared is not None:
            x = c.compared
            other = self.number(x.other) if x.other is not None else f"{exact(x.value or 0):f}"
            return f"{self.number(x.expression)} {x.op} {other}"
        if c.columns is not None:
            return f"{self.column(c.columns.column)} {c.columns.op} {self.column(c.columns.other)}"
        each = [self.rows(x) for x in c.items]
        if c.none_of:
            return "NOT (" + " OR ".join(each) + ")"
        return "(" + (" AND " if c.all_of else " OR ").join(each) + ")"

    def condition(self, c: Condition) -> str:
        of = self.column(c)
        if c.op in ("is null", "is not null"):
            return f"{of} {c.op.upper()}"
        if c.op == "between":
            low, high = c.value
            return f"{of} BETWEEN {text(low)} AND {text(high)}"
        if isinstance(c.value, list):
            return f"{of} {c.op.upper()} ({', '.join(text(v) for v in c.value)})"
        return f"{of} {c.op.upper()} {text(c.value)}"

    def measure(self, m: Measure, before: Sequence[Measure] = ()) -> str:
        if m.derive is not None:
            of, other = (quoted(before[i].label) for i in (m.derive.of, m.derive.other or 0))
            sign = {"ratio": "/", "sum": "+", "difference": "-"}[m.derive.op]
            return f"{of} {sign} {other}"
        assert m.table is not None and m.aggregation is not None
        own = f"{self.table(m.table)}.{quoted(m.column)}" if m.column else None
        if m.between is not None:
            start, end = (self.column(p) for p in (m.between.start, m.between.end))
            own = f"DATE_DIFF('{m.between.unit}', {start}, {end})"
        elif m.expression is not None:
            own = self.number(m.expression)
        kept = " AND ".join(self.rows(f) for f in m.filters)
        kept = f" FILTER (WHERE {kept})" if kept else ""
        if m.aggregation == "avg" and m.denominator_scope == "all_rows":
            rows = f"COUNT({self.table(m.table)}.*){kept}"
            return f"SUM({own}){kept} / {rows}"
        if m.aggregation in ("first", "last"):
            by = f"{self.table(m.table)}.{quoted(m.by or '')}"
            return f"{'MIN' if m.aggregation == 'first' else 'MAX'}_BY({own}, {by}){kept}"
        if m.aggregation == "count_distinct":
            return f"COUNT(DISTINCT {own}){kept}"
        if m.aggregation in ("p90", "p95", "p99"):
            return f"APPROX_PERCENTILE({own}, 0.{m.aggregation[1:]}){kept}"
        return f"{m.aggregation.upper()}({own or self.table(m.table) + '.*'}){kept}"
