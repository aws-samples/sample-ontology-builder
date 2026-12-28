"""Where a spec writes each number of a definition held in parts (query/held.py): the
structural check of what the model still writes where the whole definition could not be
held. Told "high risk when the overdue ratio is over 0.3", a spec writing 0.3 on the
utilization ratio, or `>=` for `>`, holds the number but not the definition.

Each part is a number with its role, read from the mint's typed output (never from the
words), and checked against what the writer wrote: the placed spec collapsed
(held.collapsed), each node the code placed from a held definition its reference again, so
a number on a definition binds to its reference and the code's own numbers are not said to be
elsewhere; and the spec as placed, so a number of this definition that another one referred
to applies where this one does is where it belongs:

- a weight n on X, a divisor n of X, an addend n to X: the number it makes of X (n `*` X,
  X `/` n, X `+` n, X `-` n), or any of the definition's that one is a piece of, computed
  somewhere in the spec, however it is written (`_computed_around`): a sum written the other
  way round, a distance as a CASE on the other side of 0 or as the root of its square;
- a threshold `op` n on X: a condition on X's column, or a number computed as X compared,
  by `op` exactly, with n as a value or as a number alone (held.compared_with) (`>` is not
  `>=`; a none_of of `x <= n` is not `x > n`, the rows of no value differ);
- a value v read as n: a mapping of X's column holding v -> n, written as `mapped` or as
  a CASE testing that column's values (held.case_mapping): the pair exactly, so told
  A=1 .. D=4, a mapping writing A=4 .. D=1 (or any pair moved) holds each number on
  another value, and is sent back.

X is that number however it is written (held.one_thing) and by whichever relationship its
columns are reached: a definition names none, its writer the one it takes. A limit on the
figure of a group (`compare`, a label's) is one on what the figure is made of ("the most hours
it has run is over 1000"), and one on X as shown to some decimal places is one on X
(query/shown_places.py).

A number the spec writes nowhere is told_parts.spec_unheld's (its presence); one written,
but not where it applies, is sent back once with the other repairs (`repair`), and said
on the answer when still so (`said`): never left out in silence. Written is anywhere in
the spec's models (_written; the question's own numbers it lists aside, Stated, as the
presence check reads them: no place a number is used): a field of a number, read off the
models' fields (held.own_numbers), so a number a model gains later is read too; a number
alone a model holds (an operation's side, a compared one, a branch's result, a figure);
a mapping's pairs. It is said as the spec writes it (_said), a definition it refers to by
its word, or by its place in the spec (`measures[1]`) where no node says it.
"""

from collections.abc import Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, cast

from pydantic import BaseModel

from core.query.held import HeldDefinition, HeldPart
from core.query.notes import Note, note
from core.query.plan.expression import exact
from core.query.plan.held import (
    _walk,
    canonical,
    case_mapping,
    collapsed,
    compared_with,
    decimal_of,
    field_values,
    literals,
    one_thing,
    own_numbers,
    parts_of,
    without_routes,
)
from core.query.shown_places import places_of
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    Expression,
    InnerQuery,
    Mapped,
    MeasureCompare,
    NumbersCompared,
    QuerySpec,
    Stated,
)

# The nodes said as the spec writes them (_said); any other holding a number, by its place.
_SAID = (Expression, Condition, NumbersCompared, Mapped, Case, CaseBranch)


@dataclass(frozen=True)
class Misbound:
    """A number of a definition held in parts that the spec writes, but not where it
    applies: `written`, how the spec writes it, `applies`, where the definition applies it
    (each a definition it refers to by its word)."""

    definition: str
    term: str
    part: HeldPart
    written: str
    applies: str

    def told(self) -> str:
        return self.applies


def _free(value: Any, at: str = "") -> Iterator[tuple[str, BaseModel]]:
    """Every model of `value` with its place, a holder before what it holds: the question's
    own numbers the writer lists aside (Stated, no place a number is used)."""
    if isinstance(value, Stated):
        return
    if isinstance(value, BaseModel):
        yield at, value
        for name in type(value).model_fields:
            yield from _free(getattr(value, name), f"{at}.{name}" if at else name)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _free(item, f"{at}[{i}]")


def _number(e: Expression | None) -> Decimal | None:
    return exact(e.number) if e is not None and e.number is not None else None


def _column(c: Condition) -> Hashable:
    return ("column", c.table, c.column, tuple(c.via))


def _value(c: Condition) -> Decimal | None:
    return None if isinstance(c.value, list) else decimal_of(c.value)


def _mapping(node: BaseModel) -> Mapped | None:
    """A column's values read as numbers that `node` is: a `mapped`, or a CASE that is one."""
    if isinstance(node, Mapped):
        return node
    if isinstance(node, Expression) and node.case is not None:
        return case_mapping(node.case)
    return None


def _as_calculated(e: Expression) -> Expression:
    """`e` without the decimal places it is shown to."""
    return e.rounded.of if e.rounded is not None and places_of(e) is not None else e


def _bound(node: BaseModel, part: HeldPart, n: Decimal, operand: Expression) -> bool:
    """Whether `node` is the threshold, or the value read as a number, that `part` is."""
    if part.role == "threshold":
        if isinstance(node, Condition):
            if _column(node) != canonical(operand):
                return False
            return (node.op == part.op and _value(node) == n) or _end(node, part.op) == n
        if isinstance(node, NumbersCompared):
            return (
                node.op == part.op
                and _number(compared_with(node)) == n
                and one_thing(_as_calculated(node.expression), _as_calculated(operand))
            )
    mapping = _mapping(node) if part.role == "mapped" else None
    if mapping is not None and part.operand.mapped is not None:
        told = part.operand.mapped
        pair = told.numbers[0]
        return (mapping.table, mapping.column, mapping.via) == (
            told.table,
            told.column,
            told.via,
        ) and any(m.value == pair.value and exact(m.number) == n for m in mapping.numbers)
    return False


def _end(c: Condition, op: str | None) -> Decimal | None:
    """The end of a range ("between a and b", both of them in it) that a limit by `op` is."""
    at = {">=": 0, "<=": 1}.get(op or "")
    if c.op != "between" or at is None or not isinstance(c.value, list) or len(c.value) != 2:
        return None
    return decimal_of(c.value[at])


def _group_limits(spec: BaseModel) -> list[NumbersCompared]:
    """The limits a spec puts on the figures of its groups (`compare`, a label's), each as one
    on the number its figure is made of. None of a figure with no number of its own: a count, a
    metric, one derived of others."""
    found = []
    for q in (spec, getattr(spec, "over", None)):
        if not isinstance(q, QuerySpec | InnerQuery):
            continue
        own = q.model_copy(update={"over": None}) if isinstance(q, QuerySpec) else q
        for _, c in _free(own):
            if not isinstance(c, MeasureCompare) or c.value is None:
                continue
            m = q.measures[c.measure] if 0 <= c.measure < len(q.measures) else None
            made = m.expression if m is not None else None
            if m is not None and made is None and m.table and m.column and m.aggregation:
                made = Expression(column=ColumnRef(table=m.table, column=m.column))
            if made is not None:
                found.append(NumbersCompared(expression=made, op=c.op, value=c.value))
    return found


def _computed_around(d: HeldDefinition, part: HeldPart, places: list[BaseModel]) -> bool:
    """Whether a spec computes, in one of its `places`, a number `d` is made of that holds
    `part`: it stands there as told, however that number is written (a distance by a CASE on
    the other side of 0, a figure of two cases by one of the distance). A condition is where
    it applies or it is not: the rows its complement keeps are more, those of no value."""
    whole = without_routes(d.figure if d.figure is not None else cast(BaseModel, d.condition))
    pieces = [m for _, m in _walk(whole) if isinstance(m, Expression) and part in parts_of(m)]
    figures = [node for node in places if isinstance(node, Expression)]
    return any(one_thing(node, piece) for piece in pieces for node in figures)


def _written(node: BaseModel) -> set[Decimal]:
    """The numbers `node` writes in its own place: its own fields' (held.own_numbers), each
    number alone it holds, and a mapping's (a `mapped`, or a CASE that is one; none of no
    mapping, literals(None))."""
    alone = (_number(v) for v in field_values(node) if isinstance(v, Expression))
    return {*own_numbers(node), *(n for n in alone if n is not None), *literals(_mapping(node))}


def misbound(spec: BaseModel, held: Iterable[HeldDefinition]) -> list[Misbound]:
    """Each part of the definitions held in parts that `spec` writes elsewhere than where
    it applies (module doc)."""
    definitions = list(held)
    if all(d.whole for d in definitions):
        return []
    terms = {d.id: d.term for d in definitions}
    bare = without_routes(spec)
    referring = collapsed(bare)
    nodes = list(_free(referring))
    # Where a number may belong: in what the writer wrote, in what the code put in its place,
    # and in what the limits of a group are on.
    places = [node for x in (referring, bare) for _, node in _free(x)]
    places += [limit for x in (referring, bare) for limit in _group_limits(x)]
    found: list[Misbound] = []
    for d in definitions:
        if d.whole:
            continue
        for part in d.parts:
            n = Decimal(part.number)
            # A column's condition and a column compared read one operand alike.
            operand = without_routes(part.operand)
            if any(_bound(node, part, n, operand) for node in places):
                continue
            if _computed_around(d, part.model_copy(update={"operand": operand}), places):
                continue
            where = _holder_of(nodes, n, terms)
            if where is not None:
                found.append(Misbound(d.id, d.term, part, where, _part_said(part, terms)))
    return found


def _holder_of(
    nodes: list[tuple[str, BaseModel]], n: Decimal, terms: Mapping[str, str]
) -> str | None:
    """How the spec writes `n` where it first writes it (_written): the node holding it,
    said, or its place where no node says it (a figure of a number alone, bins, ...)."""
    for at, node in nodes:
        if n in _written(node):
            return _said(node, terms) if isinstance(node, _SAID) else at
    return None


def _said(node: Any, terms: Mapping[str, str]) -> str:
    """`node` as the spec writes it, a definition it refers to by its word (`terms`; one
    held by none, by its id)."""
    if isinstance(node, Expression):
        if node.column is not None:
            return node.column.column
        if node.number is not None:
            return f"{exact(node.number)}"
        if node.mapped is not None:
            return f"mapped({node.mapped.column})"
        if node.definition is not None:
            return f"'{terms.get(node.definition, node.definition)}'"
        if node.case is not None:
            mapping = case_mapping(node.case)
            return "case" if mapping is None else f"case({mapping.column})"
        if node.sqrt is not None:
            return f"sqrt({_said(node.sqrt, terms)})"
        if node.applied is not None:
            return f"{node.applied.name}({', '.join(_said(x, terms) for x in node.applied_to())})"
        if (r := node.rounded) is not None:
            return f"round_{r.way}({_said(r.of, terms)}, {exact(r.unit)})"
        if node.elapsed is not None:
            return f"{node.elapsed.unit}s({', '.join(c for _, c in node.columns())})"
        return f"({_said(node.left, terms)} {node.op} {_said(node.right, terms)})"
    if isinstance(node, Condition):
        return f"{node.column} {node.op} {node.value}"
    if isinstance(node, NumbersCompared):
        return f"{_said(node.expression, terms)} {node.op} {_said(compared_with(node), terms)}"
    if isinstance(node, Mapped):
        return f"mapped({node.column})"
    # A CASE's branch or its otherwise.
    return "case"


def _part_said(part: HeldPart, terms: Mapping[str, str]) -> str:
    operand = _said(part.operand, terms)
    if part.role == "mapped" and part.operand.mapped is not None:
        pair = part.operand.mapped.numbers[0]
        return f"{part.operand.mapped.column}의 {pair.value} → {part.number}"
    return f"{operand} {part.op} {part.number}"


def repair(found: Iterable[Misbound]) -> str:
    """What the writer is told: each number, where the definition applies it, and where
    the spec wrote it."""
    said = [
        f"- '{m.term}'의 {m.part.number}: 정의는 `{m.told()}`, 스펙은 `{m.written}`" for m in found
    ]
    return (
        "[told.misbound] 사람이 준 정의의 숫자를 정의와 다른 자리에 썼습니다:\n"
        + "\n".join(said)
        + "\n각 숫자를 정의가 쓰는 컬럼과 연산(비교) 그대로 쓰세요."
    )


def said(found: Iterable[Misbound]) -> list[Note]:
    """What an answer says of each number still written elsewhere than it applies."""
    return [
        note("told.misbound", term=m.term, number=m.part.number, told=m.told(), written=m.written)
        for m in found
    ]
