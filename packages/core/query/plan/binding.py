"""Where a spec writes each number of a definition held in parts (query/held.py): the
structural check of what the model still writes where the whole definition could not be
held. Told "high risk when the overdue ratio is over 0.3", a spec writing 0.3 on the
utilization ratio, or `>=` for `>`, holds the number but not the definition.

Each part is a number with its role, read from the mint's typed output (never from the
words), and checked against the placed spec, the nodes the code placed from a held
definition left out (the code wrote them):

- a weight n on X: a `*` of n and X, in either order;
- a divisor n of X: a `/` of X by n;
- an addend n to X: a `+` of n and X, in either order, or X `-` n;
- a threshold `op` n on X: a condition on X's column, or a number computed as X compared,
  by `op` exactly and n (`>` is not `>=`; a none_of of `x <= n` is not `x > n`, the rows of
  no value differ);
- a value v read as n: a mapping of X's column holding v -> n, written as `mapped` or as
  a CASE testing that column's values (held.case_mapping): the pair exactly, so told
  A=1 .. D=4, a mapping writing A=4 .. D=1 (or any pair moved) holds each number on
  another value, and is sent back.

A number the spec writes nowhere is told_parts.spec_unheld's (its presence); one written,
but not where it applies, is sent back once with the other repairs (`repair`), and said
on the answer when still so (`said`): never left out in silence.
"""

from collections.abc import Hashable, Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from core.query.held import HeldDefinition, HeldPart
from core.query.notes import Note, note
from core.query.plan.expression import exact
from core.query.plan.held import canonical, case_mapping, decimal_of, literals
from core.query.spec import Condition, ConditionTree, Expression, Mapped, NumbersCompared


@dataclass(frozen=True)
class Misbound:
    """A number of a definition held in parts that the spec writes, but not where it
    applies: `written`, how the spec writes it."""

    definition: str
    term: str
    part: HeldPart
    written: str

    def told(self) -> str:
        return _part_said(self.part)


def _free(value: Any) -> Iterator[BaseModel]:
    """Every model of `value` but those the code placed from a held definition."""
    if isinstance(value, Expression | ConditionTree) and value.held is not None:
        return
    if isinstance(value, BaseModel):
        yield value
        for name in type(value).model_fields:
            yield from _free(getattr(value, name))
    elif isinstance(value, list):
        for item in value:
            yield from _free(item)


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


def _bound(node: BaseModel, part: HeldPart, n: Decimal, operand: Hashable) -> bool:
    if isinstance(node, Expression) and node.op is not None and node.left and node.right:
        left, right = node.left, node.right
        if (part.role == "weight" and node.op == "*") or (part.role == "addend" and node.op == "+"):
            return (_number(left) == n and canonical(right) == operand) or (
                _number(right) == n and canonical(left) == operand
            )
        if (part.role == "divisor" and node.op == "/") or (
            part.role == "addend" and node.op == "-"
        ):
            return _number(right) == n and canonical(left) == operand
        return False
    if part.role == "threshold":
        if isinstance(node, Condition):
            return _column(node) == operand and node.op == part.op and _value(node) == n
        if isinstance(node, NumbersCompared) and node.value is not None:
            return (
                canonical(node.expression) == operand
                and node.op == part.op
                and exact(node.value) == n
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


def _writes(node: BaseModel, n: Decimal) -> bool:
    if (mapping := _mapping(node)) is not None:
        return any(exact(m.number) == n for m in mapping.numbers)
    if isinstance(node, Expression):
        return _number(node) == n
    if isinstance(node, Condition):
        return n in literals(node)
    if isinstance(node, NumbersCompared):
        return node.value is not None and exact(node.value) == n
    return False


def misbound(spec: BaseModel, held: Iterable[HeldDefinition]) -> list[Misbound]:
    """Each part of the definitions held in parts that `spec` writes elsewhere than where
    it applies (module doc)."""
    nodes = list(_free(spec))
    found: list[Misbound] = []
    for d in held:
        if d.whole:
            continue
        for part in d.parts:
            n = Decimal(part.number)
            # A column's condition and a column compared read one operand alike.
            operand = canonical(part.operand)
            if any(_bound(node, part, n, operand) for node in nodes):
                continue
            where = _holder_of(nodes, n)
            if where is not None:
                found.append(Misbound(d.id, d.term, part, where))
    return found


def _holder_of(nodes: list[BaseModel], n: Decimal) -> str | None:
    """How the spec writes `n` where it writes it: the node holding it, said."""
    for node in nodes:
        if isinstance(node, Expression) and node.op is not None and node.left and node.right:
            if _writes(node.left, n) or _writes(node.right, n):
                return _said(node)
        elif (isinstance(node, Condition) or _mapping(node) is not None) and _writes(node, n):
            return _said(node)
        elif (
            isinstance(node, ConditionTree)
            and node.compared is not None
            and _writes(node.compared, n)
        ):
            return _said(node.compared)
    return None


def _said(node: Any) -> str:
    if isinstance(node, Expression):
        if node.column is not None:
            return node.column.column
        if node.number is not None:
            return f"{exact(node.number)}"
        if node.mapped is not None:
            return f"mapped({node.mapped.column})"
        if node.definition is not None:
            return node.definition
        if node.held is not None:
            return node.held.partition("@")[0]
        if node.case is not None:
            mapping = case_mapping(node.case)
            return "case" if mapping is None else f"case({mapping.column})"
        return f"({_said(node.left)} {node.op} {_said(node.right)})"
    if isinstance(node, Condition):
        return f"{node.column} {node.op} {node.value}"
    if isinstance(node, NumbersCompared):
        other = node.value if node.value is not None else _said(node.other)
        return f"{_said(node.expression)} {node.op} {other}"
    if isinstance(node, Mapped):
        return f"mapped({node.column})"
    return type(node).__name__


def _part_said(part: HeldPart) -> str:
    operand = _said(part.operand)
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
