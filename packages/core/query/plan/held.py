"""Held definitions in a spec (query/held.py): minted from a person's words and checked by
code, placed where the spec refers to them, taken out again, and held to what the model
wrote by hand in their place.

- `minted`: a draft the mint wrote (a figure or a condition on one table) checked in code:
  bound by the compiler's own binder (a missing column, one of no number, a mapped value
  its column does not hold), every number one the person wrote (or n/100 of an "n%"), and
  every number they wrote used but those of the word itself. All of it: held whole. Else
  the parts that bind on their own (a weight on a column, a threshold on one), which only
  the binding check reads (plan/binding.py).
- `placed`: a calculation over many rows (kind measures) written where a measure stands, its
  own number in that place and the figures it is computed of after the spec's measures, so
  no measure the spec names by its place moves (`_with_calculations`), each of them counted
  on the rows the reference says beside its id (`_ROWS`, what of them is the definition's
  own left out before: query/restated_rows.py); a field beside it that computes
  another number than the definition's is sent back (`altered`), never left out; the classes
  a definition names (kind classes) written where a breakdown stands, as its labels
  (`_with_classes`); a condition decided by the many rows of each thing written as rows
  elsewhere beside the conditions it stands among (`_with_rows`), where it is one of several
  that are enough, or what classes are told by, as one of those (ConditionTree.thing_rows), by
  the rows of the days the question says beside its id (`_days_told`), and a number made of each
  thing's own as the question over a query of each (`_of_each_thing`): each as a question
  writes the same by hand, and where a spec has no place for it so (one of several
  conditions that is enough, another figure beside it) not planned, never counted another
  way; then each `{"definition": id}` expanded into the definition as it is
  now, tagged `id@digest`; a node tagged before taken out and placed again first
  (`collapsed`), so a kept spec is held to the definition as it is now (a corrected one:
  `held.changed`). An id no definition holds is sent back; a tag whose definition is gone is
  refused (`held.gone`), unless the snapshot holds no definition at all: a replayed spec,
  compiled as it was stored. Expansion follows references from one definition to another,
  refusing a cycle, and is bounded by the spec's own sizes (EXPRESSION_NODES,
  CONDITION_NODES).
- `hand_written`: a figure or a condition the model wrote where a definition is held,
  compared by structure (`canonical`), then by what the two compute (`one_thing`): equal, it
  is that definition (placed, said), or it stays as written where it names a relationship the
  definition does not; different, it is sent back once, then applied over when the pairing is
  one definition and one node, else refused (`held.unapplied`). Never silent. One that may be
  another figure or condition than the definition's (`Unequal.more`) is its writer's: asked
  once which it is, what is written again stands. So is a figure that reads another set of
  columns than the definition, made of some of them or a part of one; any beside the
  definition itself; a condition by the definition's own number that the person wrote of
  something else ("under 700", where a big order is 700 or more), or that keeps just the rows
  the definition leaves out. Nothing is asked where the spec refers to that definition
  elsewhere of a node that reads other columns than it (a ratio of them and one more, the
  index the score is made of), nor there of those two kinds of condition; nor anywhere of a
  condition held to numbers of the person's alone ("tighten it to 0.95"), nor of a figure
  compared in another unit than the definition's, the limit in that unit too (0.1, of a
  percentage under 10). Which definitions a question is read by its caller says (`read_by`):
  one told of another question is no word of this one, and one the answer before alone was
  computed with (`carried`) is never applied over what is written now.

`canonical` is structure only: + and * chains flattened and sorted, numbers exact, columns
as (table, column, via), all_of and any_of as sets (one of a single condition, written once
or more, that condition), an in list as a set, - and / in order, a number compared with
written as a value or as a number alone alike (`compared_with`), a column's values read as
numbers as the set of its value -> number pairs, whether written as `mapped` or as a CASE
testing each value of one column (`case_mapping`): A=1 .. D=4 is not A=4 .. D=1, nor any
pair moved. No algebra beyond that: what two writings compute is told on rows made for them
(`one_thing`, core.query.same_figures), a distance written as a CASE and as the root of its
square, and only where both read the same columns. By which relationship a column is reached
is no part of either (`without_routes`): a definition names none, its writer the one it takes.

The numbers a structure writes are read off its models' fields (`own_numbers`), never a
list of them: a field of a number a model gains later is read too. A number of words (the
person's, the question's) is read as the double a spec holds it as (`_double`): one past
every double is none, and a part of one (a condition's value past every double) is never
held. A condition's value of an exponent past the doubles' is no number at all
(`decimal_of`, `_EXPONENTS`): never expanded into its digits, nor rounded to 0.
"""

import math
import re
import sys
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast, get_args

from pydantic import BaseModel, ValidationError

from core.knowledge.days import day_of
from core.knowledge.identifiers import canonical_tables
from core.knowledge.model import KnowledgeSnapshot
from core.query.held import (
    DOCUMENT_PREFIX,
    HeldDefinition,
    HeldPart,
    days_open,
    definition_of,
    held_id,
    names_classes,
    over_many_rows,
    split_tag,
    tag_of,
    word_key,
)
from core.query.key_days import days_read
from core.query.notes import Note, note
from core.query.plan.errors import PlanRefusal, Unsupported
from core.query.plan.expression import MOST_POWER, bound_condition, bound_expression, exact
from core.query.plan.resolve_tables import relationships
from core.query.plan.same_rows import standing_for
from core.query.spec import (
    COUNTED_BY_DATE,
    Applied,
    Case,
    CaseBranch,
    ColumnRef,
    CompareOp,
    Condition,
    ConditionTree,
    Dimension,
    During,
    Expression,
    InnerQuery,
    LabelBranch,
    Mapped,
    MappedNumber,
    Measure,
    Moment,
    Narrowed,
    NumbersCompared,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Window,
    column_leaves,
    condition_columns,
    on_day,
    with_columns,
)
from core.query.text_figures import numbers as figures_in

type Node = Expression | ConditionTree | Condition
# What a rewrite reads of each node it is given: its place, the node, and whether a
# condition tree may stand there (a list of Conditions alone, rows_in's, takes none).
type Rewrite = Callable[[str, Node, bool], Node | None]

# The fields a condition tree stands in (a question's, a figure's, a case's, a label's, a
# tree's own): a condition elsewhere (rows_in, a window's anchor) is a column's alone.
_TREE_FIELDS = frozenset(
    (cls, name)
    for cls in (QuerySpec, PlanSpec, Measure, InnerQuery, CaseBranch, LabelBranch, ConditionTree)
    for name, info in cls.model_fields.items()
    if "ConditionTree" in str(info.annotation)
)
# What names a column a number or a condition is read from.
_READS = (ColumnRef, Mapped, Condition)
# A number as a person writes it (told_parts' reading, but a letter of another script after
# it ends it: Korean and Japanese write a particle or a counter right after a number).
_WRITTEN = re.compile(
    r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])"
)
# A number written as a percent: its n/100 is the person's too.
# "%" and the full-width "\uff05" a Japanese text writes.
_PERCENT = re.compile("(\\d+(?:\\.\\d+)?)\\s*[%\uff05]")
_COMPARE_OPS = frozenset(get_args(CompareOp))
# The decimal exponents of the doubles, from the least above zero's (5e-324) to the
# largest's (1.8e308): every number a spec computes or compares with is a double
# (spec.FiniteFloat), a told one is read as one (_double), and no column stores a number
# past them (a DOUBLE is the widest; a DECIMAL's 38 digits are well inside). A value
# written past them is no number (decimal_of), never expanded into its digits.
_EXPONENTS = range(Decimal(math.ulp(0.0)).adjusted(), Decimal(sys.float_info.max).adjusted() + 1)


class HeldRefused(PlanRefusal):
    """A spec whose held definitions cannot be placed: one gone, one referring to itself,
    one past the sizes a spec holds."""


@dataclass(frozen=True)
class Altered:
    """A reference to a calculation over many rows written with fields that compute another
    number than the definition's: where it stands, and which."""

    definition: str
    at: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Placed:
    """A spec with its held definitions placed, the notes saying each, and what is sent
    back: ids no definition holds, ids written where the other kind stands (a figure's as a
    condition), those of classes written in one breakdown with another (`shared`, a month's),
    references written with another number's fields, and ids of those decided by the rows of
    each thing with nothing said of which days, where the question has a period, or told anew of
    each month, where it names none (`undated`)."""

    spec: QuerySpec
    notes: tuple[Note, ...] = ()
    unknown: tuple[str, ...] = ()
    misplaced: tuple[str, ...] = ()
    shared: tuple[str, ...] = ()
    altered: tuple[Altered, ...] = ()
    undated: tuple[str, ...] = ()

    def sent_back(self) -> tuple[str, ...]:
        """The ids it was not placed for where they stand, each told by `repair`."""
        return (*self.unknown, *self.misplaced, *self.shared)

    def repair(self, held: Mapping[str, HeldDefinition]) -> str:
        """What the writer is told of the references it wrote that are not placed."""
        return "\n".join(
            [
                *([self._unheld(held)] if self.sent_back() else []),
                *([_altered_said(self.altered)] if self.altered else []),
                *([_undated_said([held[i] for i in self.undated])] if self.undated else []),
            ]
        )

    def _unheld(self, held: Mapping[str, HeldDefinition]) -> str:
        """Of the ids no definition of that kind holds: the ids held, each with its word and
        kind."""
        listed = ", ".join(f"{d.id} ('{d.term}', {d.kind})" for d in held.values() if d.whole)
        in_words = {x for d in held.values() if not d.whole for x in (d.id, word_key(d.term))}
        said = [
            *(
                f'- {{"definition": "{i}"}}: '
                + (
                    "id로 가리킬 수 없는 정의입니다. answered의 그 말대로 식이나 조건을 직접 쓰세요"
                    if i in in_words or word_key(i) in in_words
                    else "이 id의 정의가 없습니다"
                )
                for i in self.unknown
            ),
            *(
                f'- {{"definition": "{i}"}}: 다른 종류(figure·condition)의 자리에 썼습니다'
                for i in self.misplaced
            ),
            *(
                f'- {{"definition": "{i}"}}: 다른 기준과 한 자리에 함께 썼습니다. 그 기준은 '
                "dimensions에 따로 쓰세요"
                for i in self.shared
            ),
        ]
        return (
            "[held.unknown] 스펙이 쓴 정의 id가 대화의 정의와 맞지 않습니다:\n"
            + "\n".join(said)
            + (
                f"\n이 대화의 정의: {listed}. figure는 식(expression)의 자리에, condition은 "
                "조건의 자리에 그 id를 그대로 쓰세요."
                if listed
                else ""
            )
            + (_MEASURES_STAND if over_many_rows(held.values()) else "")
            + (_CLASSES_STAND if names_classes(held.values()) else "")
        )


# What a reference to a calculation over many rows says of the rows it is counted on, beside
# its id: asked of every figure the definition counts, the numerator's and the denominator's
# alike ("the rework rate of tyre repairs": both are of tyre repairs).
_SAID_ROWS = ("filters", "rows_in", "used_terms", "excluded_terms", "window", "period_shift")
# What its period opens with is told beside the field, where there is a table to read it of.
_ROWS = (*_SAID_ROWS, "opening")
# How the definition's number is shown, what it is where a value is missing, and the places of
# the question's numbers in QuerySpec.stated: those pick a metric's reading, which a definition
# has none of, so each is looked for in the spec's conditions (condition_coverage.dropped).
_OWN = frozenset({"definition", "label", "decimals", "when_missing", "stated"})

# Where a calculation over many rows is written, told with the other two while one is held.
_MEASURES_STAND = (
    " measures는 측정값(measures)의 자리에 그 id와 label을 쓰고, 그 계산이 셀 행을 좁힐 때만 "
    f"{'·'.join(_SAID_ROWS)}를 함께 쓰세요."
)
# And where the classes a definition names are.
_CLASSES_STAND = (
    " classes는 기준(dimensions)의 자리에 그 id와 table·label만 쓰고, 등급 하나의 행은 그 "
    "등급의 id를 조건의 자리에 쓰세요."
)


def _altered_said(altered: Sequence[Altered]) -> str:
    said = [
        f'- {a.at}: {{"definition": "{a.definition}"}} 옆의 {", ".join(a.fields)}' for a in altered
    ]
    return (
        "[held.altered] 자료가 정한 계산을 id로 가리키면서, 그 수를 다른 수로 바꾸는 필드를 함께 "
        "썼습니다:\n"
        + "\n".join(said)
        + "\n그 정의의 수를 묻는 질문이면 그 필드를 빼세요. 다른 수를 묻는 질문이면 id로 가리키지 "
        f"말고 그 계산을 쓰세요. 셀 행을 좁히는 {'·'.join(_SAID_ROWS)}는 id와 함께 써도 됩니다."
    )


def _undated_said(definitions: Sequence[HeldDefinition]) -> str:
    def said(of: Iterable[HeldDefinition]) -> str:
        return "\n".join(f'- {{"definition": "{d.id}"}} (\'{d.term}\'): {d.words}' for d in of)

    once, anew = ([d for d in definitions if (d.anew is not None) is x] for x in (False, True))
    whole = (
        "[held.rows_undated] 대상마다 여러 행을 모아 정하는 조건입니다. 질문이 기간이나 날짜를 "
        "말하고 있어, 그 행이 어느 날의 것인지에 따라 대상이 달라집니다:\n"
        + said(once)
        + '\n질문이나 위의 말이 정하면 그 id 옆에 "within"을 쓰세요: 질문 기간 안의 행으로 정하면 '
        '"question", 기간과 상관없이 모든 행으로 정하면 "ever". 어느 쪽인지 말하지 않으면 고르지 '
        "말고 clarify로 물으세요."
    )
    each = (
        "[held.rows_undated] 날·주·달마다 새로 정해지는 말입니다. 같은 대상도 달마다 다를 수 "
        "있는데 질문의 스펙에 어느 날의 것인지가 없습니다:\n"
        + said(anew)
        + "\n질문이 어느 날이나 달인지 말하면 그것을 period로 쓰고, 달마다의 것을 물으면 그 달의 "
        "기준(time_grain)을 dimensions에 쓰세요. 말하지 않으면 고르지 말고 clarify로 물으세요."
    )
    return "\n".join([*([whole] if once else []), *([each] if anew else [])])


# Walking and rewriting a spec.


def _walk(value: Any, at: str = "") -> Iterator[tuple[str, BaseModel]]:
    """Every model in `value` with its place, a holder before what it holds."""
    if isinstance(value, BaseModel):
        yield at, value
        for name in type(value).model_fields:
            yield from _walk(getattr(value, name), f"{at}.{name}" if at else name)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _walk(item, f"{at}[{i}]")


def unique_expression(spec: QuerySpec, expression: Expression) -> bool:
    """A row expression occurs only once across the full spec, including filters and outputs."""
    return sum(isinstance(node, Expression) and node == expression for _, node in _walk(spec)) == 1


def _rewritten(value: Any, f: Rewrite, at: str = "", tree: bool = False) -> Any:
    """`value` with each node `f` rewrites (a holder first: what it returns is not walked
    into), the rest as it is; the same object where nothing changed."""
    if isinstance(value, Expression | ConditionTree | Condition):
        found = f(at, value, tree)
        if found is not None:
            return found
    if isinstance(value, BaseModel):
        update = {}
        for name in type(value).model_fields:
            old = getattr(value, name)
            new = _rewritten(
                old, f, f"{at}.{name}" if at else name, (type(value), name) in _TREE_FIELDS
            )
            if new is not old:
                update[name] = new
        return value.model_copy(update=update) if update else value
    if isinstance(value, list):
        items = [_rewritten(x, f, f"{at}[{i}]", tree) for i, x in enumerate(value)]
        return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
    return value


def _validated[T: BaseModel](model: T) -> T:
    """`model` read again whole, so a node grown by a definition is held to the sizes."""
    try:
        return type(model).model_validate(model.model_dump(mode="json"))
    except ValidationError as error:
        raise HeldRefused("held.size", detail=str(error.errors()[0]["msg"])) from error


def _reference(node: Node, definition: str) -> Expression | ConditionTree:
    if isinstance(node, Expression):
        return Expression(definition=definition)
    return ConditionTree(definition=definition, within=getattr(node, "within", None))


# Where a held definition stands in a spec, by its id, and what the code expands it into.
_Placed = Expression | ConditionTree | Measure | Dimension


def tagged(spec: BaseModel) -> list[str]:
    """The tags of the nodes the code expanded from held definitions, in order."""

    def tag_on(m: BaseModel) -> str | None:
        if isinstance(m, RowsIn):
            return m.narrowed.tag if m.narrowed is not None else None
        if isinstance(m, Measure):
            return tag_of(m)
        return m.held if isinstance(m, _Placed) else None

    found = (tag_on(m) for _, m in _walk(spec))
    return [tag for tag in found if tag is not None and _FIGURE_OF not in tag]


def referenced(spec: BaseModel) -> list[str]:
    """The held definitions a spec refers to, expanded or not, each once, in order."""
    found: list[str] = []
    for _, m in _walk(collapsed(spec)):
        if isinstance(m, _Placed) and m.definition is not None:
            found.append(m.definition)
    return list(dict.fromkeys(found))


def rows_kept(spec: BaseModel) -> list[str]:
    """The held definitions whose rows a spec keeps or counts by (each written where a
    condition stands, expanded or not); never one it computes or divides its rows by."""
    trees = (m for _, m in _walk(collapsed(spec)) if isinstance(m, ConditionTree))
    return list(dict.fromkeys(m.definition for m in trees if m.definition is not None))


def collapsed[T: BaseModel](spec: T) -> T:
    """`spec` with each node the code expanded from a held definition its reference again
    (`{"definition": id}`): what the writer wrote, and what a kept spec is placed from."""

    def f(at: str, node: Node, tree: bool) -> Node | None:
        if isinstance(node, Condition) or node.held is None:
            return None
        return _reference(node, split_tag(node.held)[0])

    spec = _without_figures(spec)
    return cast(T, _rewritten(_parts_rewritten(spec, "dimensions", _without_classes), f))


def _without_figures[T: BaseModel](spec: T) -> T:
    """`spec` with what the code wrote of many rows its references again: a calculation's
    figures, the query of each thing they are of, then the rows elsewhere that decide of one,
    those said beside a calculation among them."""
    spec = _parts_rewritten(spec, "measures", _without_calculations)
    return (
        cast(T, _without_rows(_without_each_thing(spec))) if isinstance(spec, QuerySpec) else spec
    )


def unplaced(spec: BaseModel) -> list[str]:
    """Where a spec refers to a held definition it was not placed with (the compiler's
    guard: definition.unplaced)."""
    return [at for at, m in _walk(spec) if isinstance(m, _Placed) and m.definition is not None]


# A calculation over many rows: a measure's reference and the measures it stands for.

# Between a tag and the place of a figure the definition's number is computed of.
_FIGURE_OF = "#"


def _parts_rewritten[T: BaseModel, P: BaseModel](
    spec: T, name: Literal["measures", "dimensions"], f: Callable[[list[P]], list[P]]
) -> T:
    """`spec` with `f` of its measures or of its breakdowns (`name`), and of its inner
    query's; the same object where neither changed."""
    update: dict[str, Any] = {}
    parts = getattr(spec, name, None)
    if parts and (new := f(parts)) is not parts:
        update[name] = new
    over = getattr(spec, "over", None)
    if isinstance(over, InnerQuery) and (inner := _parts_rewritten(over, name, f)) is not over:
        update["over"] = inner
    return spec.model_copy(update=update) if update else spec


def _without_calculations(measures: list[Measure]) -> list[Measure]:
    """`measures` with each number of a calculation over many rows its reference again, with
    what it said of its rows, and the figures it was computed of left out: those stand after
    every other (as they were added), so no place a spec names moves. Where one does not
    (another measure was added after them), all as they are."""
    if not any(tag_of(m) for m in measures):
        return measures
    own = [m for m in measures if _FIGURE_OF not in (tag_of(m) or "")]
    if measures[: len(own)] != own:
        return measures
    return [m if (tag := tag_of(m)) is None else _referring(m, tag) for m in own]


def _referring(m: Measure, tag: str) -> Measure:
    """The reference the definition's number `m` was expanded from."""
    reference = Measure(
        definition=split_tag(tag)[0],
        label=m.label,
        decimals=m.decimals,
        when_missing=m.when_missing,
    )
    if m.narrowed is None:
        return reference
    said = Measure.model_validate({**m.narrowed.said, "label": m.label})
    return reference.model_copy(update={name: getattr(said, name) for name in _ROWS})


def _computes(m: Measure) -> dict[str, Any]:
    """What a measure computes: all it says but how it is shown and where it is from."""
    return m.model_dump(exclude={"label", "decimals", "held", "narrowed", "stated"})


def _rows_said(m: Measure) -> dict[str, Any]:
    """What the reference `m` says of the rows its definition is counted on (_ROWS), by field:
    none for one naming the id alone."""
    return {name: value for name in _ROWS if (value := getattr(m, name))}


def other_number(m: Measure, d: HeldDefinition) -> tuple[str, ...]:
    """The fields beside a reference to `d` that compute another number than its own: any but
    what says its rows and how it is shown (a field a measure gains later too), and but what
    `d` says already, written again: its number's own field, one every figure it counts has
    (each a count), a table it counts."""
    number, counted = d.measures[-1], [figure for figure in d.measures if figure.derive is None]
    tables = {d.table, *(figure.table for figure in counted)}

    def its_own(name: str) -> bool:
        value = getattr(m, name)
        return (
            value == getattr(number, name)
            or all(value == getattr(figure, name) for figure in counted)
            or (name == "table" and value in tables)
        )

    return tuple(
        name
        for name in m.model_dump(exclude_defaults=True)
        if name not in _OWN and name not in _ROWS and not its_own(name)
    )


def _counted_on(figure: Measure, said: Mapping[str, Any], at: str) -> Measure:
    """`figure` of a definition counted on the rows its reference (`at`) says, beside its own:
    never in place of them. Days of its own and other days said beside it are no one reading."""
    update = {}
    for name, value in said.items():
        own = getattr(figure, name)
        if isinstance(value, list):
            value = [*own, *(x for x in value if x not in own)]
        elif own not in (None, False, value):
            raise Unsupported("plan.unplanned", field=f"{at}.{name}")
        update[name] = value
    return figure.model_copy(update=update)


def _with_calculations(
    measures: list[Measure], held: Mapping[str, HeldDefinition], found: _Expanding, at: str
) -> list[Measure]:
    """`measures` (the spec's `at`) with each reference to a calculation over many rows
    expanded: the definition's own number in its place, shown as the reference says (its
    label, its decimals) and unknown where it says so (when_missing: one made of other figures
    is then not planned, resolve._unplanned), and the figures it is computed of after every
    measure, so a measure named by its place stays the same one. A figure the spec computes
    already is that one. Every figure counts the rows the reference says (_ROWS), and names it
    where it does: the same figure of other rows may stand beside it. One written with another
    number's fields is not expanded (found.altered)."""
    if not any(m.definition for m in measures):
        return measures
    out = list(measures)
    for i, m in enumerate(measures):
        if m.definition is None:
            continue
        d = held.get(m.definition)
        if d is None:
            found.unknown.append(m.definition)
            continue
        if d.kind != "measures":
            found.misplaced.append(m.definition)
            continue
        if fields := other_number(m, d):
            found.altered.append(Altered(d.id, f"{at}[{i}]", fields))
            continue
        found.used.append(d.id)
        said = _rows_said(m)
        written = m.model_dump(exclude_defaults=True, include=set(said))
        places: list[int] = []
        for k, figure in enumerate(d.measures):
            if figure.derive is not None:
                derive = figure.derive.moved(places.__getitem__)
                figure = figure.model_copy(update={"derive": derive})
            elif d.over is None:  # else they are said of the rows it is made of (_of_each_thing)
                figure = _counted_on(figure, said, f"{at}[{i}]")
            if k == len(d.measures) - 1:
                shown = {"label": m.label, "decimals": m.decimals}
                if m.when_missing is not None:
                    shown["when_missing"] = m.when_missing
                tag = (
                    {"narrowed": Narrowed(tag=d.tag(), said=written)} if said else {"held": d.tag()}
                )
                out[i] = figure.model_copy(update=shown | tag)
                continue
            computed = _computes(figure)
            same = next(
                (j for j, x in enumerate(out) if not x.definition and _computes(x) == computed),
                None,
            )
            if same is None:
                same = len(out)
                of = f"{d.tag()}{_FIGURE_OF}{k}"
                out.append(
                    figure.model_copy(
                        update={
                            "narrowed": Narrowed(tag=of),
                            "label": f"{figure.label} ({m.label})",
                        }
                        if said
                        else {"held": of}
                    )
                )
            places.append(same)
    return out


# A condition decided by the many rows of each thing: its reference, and the rows elsewhere it
# stands for.


def _holders_rewritten(
    spec: QuerySpec, f: Callable[[QuerySpec | Measure, str], QuerySpec | Measure]
) -> QuerySpec:
    """`spec` with `f` of each part a reference to a condition may stand in the `filters` of:
    itself, its measures and its inner query's."""

    def each(measures: list[Measure], at: str) -> list[Measure]:
        found = [cast(Measure, f(m, f"{at}[{i}].")) for i, m in enumerate(measures)]
        same = all(a is b for a, b in zip(found, measures, strict=True))
        return measures if same else found

    spec = cast(QuerySpec, f(spec, ""))
    if (measures := each(spec.measures, "measures")) is not spec.measures:
        spec = spec.model_copy(update={"measures": measures})
    if spec.over is not None:
        inside = each(spec.over.measures, "over.measures")
        if inside is not spec.over.measures:
            spec = spec.model_copy(
                update={"over": spec.over.model_copy(update={"measures": inside})}
            )
    return spec


def _days_said(spec: QuerySpec) -> tuple[bool, bool]:
    """Whether the question is of some days, or of each: a period, a date a condition names, a
    window of days, a later period's rows, a breakdown by time. And whether it says them by
    anything but its period and such a breakdown, which has every day: the rows elsewhere that
    tell a thing are read of a period's days, and of none said otherwise."""

    def named(c: Condition) -> bool:
        values = c.value if isinstance(c.value, list) else [c.value or ""]
        return any(day_of(v) is not None for v in values)

    each = any(isinstance(m, Dimension) and m.time_grain is not None for _, m in _walk(spec))
    some = any(
        isinstance(m, Period | RelativePeriod | Window | During)
        or (isinstance(m, Measure) and m.moved is not None)
        or (isinstance(m, RowsIn) and m.date is not None)
        or (isinstance(m, Condition) and named(m))
        for _, m in _walk(spec)
    )
    period = spec.period or spec.period_relative or (spec.over is not None and spec.over.period)
    return each or some, some and not period


def _days_told(
    d: HeldDefinition, within: Literal["question", "ever"] | None, at: str, found: _Expanding
) -> Literal["question", "ever"]:
    """Which of its rows each thing is told by, where `d` leaves it to the question: those the
    question says beside the id (`within`, at `at`), else all of them for one that names no day.
    One that names some says which, and one that names none says of which month what is told anew
    of each is asked: sent back where it does not (`found.undated`). Said beside the id of one that
    leaves nothing open, it asks another (`found.altered`). Those of the question's days are
    another path's where it says these otherwise than by its period (`found.otherwise`)."""
    if within is not None and not d.undated:
        found.altered.append(Altered(d.id, at, ("within",)))
    elif (d.undated and within is None and found.dated) or (d.anew and not found.dated):
        found.undated.append(d.id)
    if within == "question" and d.undated:
        (found.of_other_days if found.otherwise else found.of_its_days).append(at)
    return within or ("question" if found.dated else "ever")


def _told_by[T: BaseModel](part: T, days: Literal["question", "ever"]) -> T:
    """`part` of a definition, each thing it asks of told by its rows of `days`, where it leaves
    that to the question."""

    def f(at: str, node: Node, tree: bool) -> Node | None:
        if not isinstance(node, ConditionTree) or node.thing_rows is None:
            return None
        rows = node.thing_rows
        within = {"thing_rows": rows.model_copy(update={"within": days})}
        return node.model_copy(update=within) if days_open(rows) else node

    return cast(T, _rewritten(part, f))


def _with_rows(spec: QuerySpec, held: Mapping[str, HeldDefinition], found: _Expanding) -> QuerySpec:
    """`spec` with each condition decided by the rows of each thing (HeldDefinition.rows_in)
    written as those rows elsewhere, beside the conditions its reference stood among, and its
    own condition where it has one in the reference's place. Every condition of a list holds,
    as those of an `all_of` do, and what is left out by it alone (`none_of`) are the things
    whose rows do not come to it, those of no row among them. A reference anywhere else is
    left, and not planned (_expanded). Where the definition does not say of which days the
    rows are, they are all of them for a question that names none; one that does says which
    beside the id, else it is sent back (_days_told)."""

    def by_rows(c: Condition | ConditionTree) -> HeldDefinition | None:
        d = held.get(c.definition or "") if isinstance(c, ConditionTree) else None
        return d if d is not None and d.rows_in else None

    def required(
        d: HeldDefinition, c: ConditionTree, days: Literal["question", "ever"], none: bool
    ) -> list[RowsIn]:
        found.used.append(d.id)
        said = ({"within": c.within} if c.within else {}) | ({"none_of": True} if none else {})
        mark = Narrowed(tag=d.tag(), said=said)
        return [
            r.model_copy(
                update={
                    "narrowed": mark,
                    "present": r.present is not none,
                    "within": days if days_open(r) else r.within,
                }
            )
            for r in d.rows_in
        ]

    def left(
        c: Condition | ConditionTree, at: str, rows: list[RowsIn]
    ) -> Condition | ConditionTree | None:
        """`c` without what of it is rows elsewhere (put in `rows`); None: nothing is left."""
        if isinstance(c, Condition):
            return c
        if (d := by_rows(c)) is not None:
            days = _days_told(d, c.within, at, found)
            rows += required(d, c, days, none=False)
            own = None if d.condition is None else _expanded(d.condition, held, (d.id,))
            return None if own is None else _tagged_tree(_told_by(own, days), d.tag())
        if c.all_of:
            kept = [left(x, f"{at}.all_of[{i}]", rows) for i, x in enumerate(c.all_of)]
            if all(a is b for a, b in zip(kept, c.all_of, strict=True)):
                return c
            some = [x for x in kept if x is not None]
            return ConditionTree(all_of=some) if some else None
        inside = c.none_of[0] if len(c.none_of) == 1 else None
        d = by_rows(inside) if inside is not None else None
        if d is not None and d.condition is None and len(d.rows_in) == 1:
            one = cast(ConditionTree, inside)
            days = _days_told(d, one.within, f"{at}.none_of[0]", found)
            rows += required(d, one, days, none=True)
            return None
        return c

    def f(holder: QuerySpec | Measure, at: str) -> QuerySpec | Measure:
        rows: list[RowsIn] = []
        kept = [left(c, f"{at}filters[{i}]", rows) for i, c in enumerate(holder.filters)]
        if not rows:
            return holder
        return holder.model_copy(
            update={
                "filters": [c for c in kept if c is not None],
                "rows_in": [*holder.rows_in, *rows],
            }
        )

    return _holders_rewritten(spec, f)


def _rows_tags(spec: BaseModel) -> list[str]:
    """The tags of the rows elsewhere the code required for references."""
    rows = (m for _, m in _walk(spec) if isinstance(m, RowsIn))
    return [r.narrowed.tag for r in rows if r.narrowed is not None]


def _without_rows(spec: QuerySpec) -> QuerySpec:
    """`spec` with the rows elsewhere the code required for references their references
    again: where the definition's own condition was left, else after the other conditions."""

    def f(holder: QuerySpec | Measure, at: str) -> QuerySpec | Measure:
        marks = [r.narrowed for r in holder.rows_in if r.narrowed is not None]
        if not marks:
            return holder
        filters = holder.filters
        for i, mark in enumerate(marks):
            if mark in marks[:i]:
                continue  # the rows of another table by the same reference
            said = dict(mark.said)
            none = said.pop("none_of", False)
            one = ConditionTree(definition=split_tag(mark.tag)[0], **said)
            again = ConditionTree(none_of=[one]) if none else one
            filters = _referred(filters, mark.tag, again)
        rows = [r for r in holder.rows_in if r.narrowed is None]
        return holder.model_copy(update={"filters": filters, "rows_in": rows})

    return _holders_rewritten(spec, f)


def _referred(
    items: list[Condition | ConditionTree], tag: str, reference: ConditionTree
) -> list[Condition | ConditionTree]:
    """`items` with `reference` in the place of what of its definition is a condition of the
    thing's own row (tagged `tag`), beside them where it has none."""
    put = False

    def f(c: Condition | ConditionTree) -> Condition | ConditionTree:
        nonlocal put
        if put or isinstance(c, Condition) or (c.held is not None and c.held != tag):
            return c
        if c.held == tag:
            put = True
            return reference
        inside = [f(x) for x in c.all_of]
        return ConditionTree(all_of=inside) if put and inside else c

    found = [f(c) for c in items]
    return found if put else [*found, reference]


# A number made of each thing's own: its reference, and the question over a query of each.

# What a question says of the rows it counts and the groups it counts them in: of a number
# made of each thing's own, said of the query of each.
_OF_EACH = ("dimensions", "filters", "windows", "rows_in")


def _of_each_thing(spec: QuerySpec, held: Mapping[str, HeldDefinition]) -> QuerySpec:
    """`spec` asking a number made of each thing's own (HeldDefinition.over) as the question
    over the query of each: the rows and the groups it asks of are that query's (the average
    of the machines' totals by site: each machine's total at each site), its order, its first
    n and its comparisons its own, each naming a figure or a breakdown by the place it had.
    Not planned beside a figure of the rows themselves, over a query already, or with what
    such a query does not say."""
    layer = spec.over
    for i, m in enumerate(layer.measures if layer is not None else ()):
        if (d := held.get(m.definition or "")) is not None and d.over is not None:
            raise Unsupported("plan.unplanned", field=f"over.measures[{i}]")
    asked = [
        (i, d)
        for i, m in enumerate(spec.measures)
        if (d := held.get(m.definition or "")) is not None and d.over is not None
    ]
    if not asked:
        return spec
    at, d = asked[0]
    m, of = spec.measures[at], d.over
    assert of is not None
    if other_number(m, d):
        return spec  # sent back as any other calculation's (_with_calculations)
    own = ("when_missing", "period_shift", "opening")
    unsaid = [
        *(["over"] if spec.over is not None else []),
        *(f"measures[{i}]" for i, x in enumerate(spec.measures) if i != at and x.derive is None),
        *(f"measures[{at}].{name}" for name in own if getattr(m, name)),
        *(f"filters[{i}]" for i, c in enumerate(spec.filters) if not _alone_each(c)),
        *(f"dimensions[{i}]" for i, x in enumerate(spec.dimensions) if x.fill or x.definition),
    ]
    if unsaid:
        raise Unsupported("plan.unplanned", field=unsaid[0])
    # What is said beside the reference is of the rows it is made of, as what the question asks
    # of all is: the query's own, a thing of no such row no thing of it. But a tree, which such
    # a query has none of, is each figure's.
    said = _rows_said(m)
    beside = [(c, _alone_each(c)) for c in said.pop("filters", ())]
    rows_in = [*spec.rows_in, *(r for r in said.pop("rows_in", ()) if r not in spec.rows_in)]
    windows = [*spec.windows, *([w] if (w := said.pop("window", None)) is not None else [])]
    said["filters"] = [c for c, each in beside if each is None]
    filters = list(of.filters)
    for each in (*(_alone_each(c) for c in spec.filters), *(each for _, each in beside)):
        filters += [x for x in each or () if x not in filters]
    inside = list(of.dimensions)
    groups: list[Dimension] = []
    for x in spec.dimensions:
        same = [y.model_copy(update={"label": x.label}) == x for y in inside]
        place = same.index(True) if True in same else len(inside)
        if place == len(inside):
            inside.append(x)
        groups.append(
            Dimension(table="over", column=f"d{place}", label=x.label, time_grain=x.time_grain)
        )
    written = spec.model_dump(mode="json", exclude_defaults=True, include=set(_OF_EACH))
    query = of.model_copy(
        update={
            "measures": [
                x if x.derive is not None else _counted_on(x, said, f"measures[{at}]")
                for x in of.measures
            ],
            "dimensions": inside,
            "filters": filters,
            "windows": windows,
            "rows_in": rows_in,
            "narrowed": Narrowed(tag=d.tag(), said=written),
        }
    )
    return spec.model_copy(
        update={"over": query, "dimensions": groups, "filters": [], "windows": [], "rows_in": []}
    )


def _alone_each(c: Condition | ConditionTree) -> list[Condition] | None:
    """The conditions of a column alone that `c` is all of; None where it is anything else."""
    if isinstance(c, Condition):
        return [c]
    each = [_alone_each(x) for x in c.all_of]
    if not each or None in each:
        return None
    return [x for one in each for x in one or ()]


def _without_each_thing(spec: QuerySpec) -> QuerySpec:
    """`spec` with the query of each thing the code wrote for a reference taken out, its rows
    and its groups the question's again (its number the reference: _without_calculations)."""
    if spec.over is None or spec.over.narrowed is None:
        return spec
    said = QuerySpec.model_validate({"answerable": True} | spec.over.narrowed.said)
    return spec.model_copy(update={"over": None} | {name: getattr(said, name) for name in _OF_EACH})


# The classes a definition names: a breakdown's reference and the labels it stands for.


def _without_classes(dimensions: list[Dimension]) -> list[Dimension]:
    """`dimensions` with each breakdown by a definition's classes its reference again."""
    if not any(d.held for d in dimensions):
        return dimensions
    return [
        d
        if d.held is None
        else Dimension(
            table=d.table, label=d.label, definition=split_tag(d.held)[0], within=d.within
        )
        for d in dimensions
    ]


def _with_classes(
    dimensions: list[Dimension], held: Mapping[str, HeldDefinition], found: _Expanding, at: str
) -> list[Dimension]:
    """`dimensions` (the spec's `at`) with each reference to a definition's classes the labels it
    names, shown as the reference says. A column the classes are told by, written with it, says no
    more than they do; another breakdown written in the same place (a month's) is sent back,
    never left out."""
    if not any(d.definition for d in dimensions):
        return dimensions
    out = list(dimensions)
    for i, d in enumerate(dimensions):
        if d.definition is None:
            continue
        named = held.get(d.definition)
        if named is None:
            found.unknown.append(d.definition)
            continue
        if named.labels is None:
            found.misplaced.append(d.definition)
            continue
        told_by = {c for b in named.labels.branches for c in condition_columns(b.when)}
        own = {"column": "", "via": []} if (d.table, d.column) in told_by else {}
        alone = Dimension(table=d.table, label=d.label, definition=d.definition, within=d.within)
        if d.model_copy(update=own) != alone:
            found.shared.append(d.definition)
            continue
        found.used.append(named.id)
        labels = _told_by(named.labels, _days_told(named, d.within, f"{at}[{i}]", found))
        out[i] = alone.model_copy(
            update={"definition": None, "labels": labels, "held": named.tag()}
        )
    return out


# Expansion.


def _expansion(
    d: HeldDefinition, held: Mapping[str, HeldDefinition], seen: tuple[str, ...]
) -> Expression | ConditionTree:
    """`d` expanded (the definitions it refers to too), tagged with its own."""
    if d.id in seen:
        raise HeldRefused("held.cycle", term=d.term)
    inside = _expanded(d.figure if d.figure is not None else d.condition, held, (*seen, d.id))
    if isinstance(inside, Expression):
        return Expression.model_validate(inside.model_dump(mode="json") | {"held": d.tag()})
    return _tagged_tree(inside, d.tag())


def _tagged_tree(inside: Condition | ConditionTree, tag: str) -> ConditionTree:
    if isinstance(inside, Condition):
        return ConditionTree(all_of=[inside], held=tag)
    return ConditionTree.model_validate(inside.model_dump(mode="json") | {"held": tag})


@dataclass
class _Expanding:
    # Whether the question names some days, or tells them apart, and whether by anything but its
    # period (_days_said).
    dated: bool = False
    otherwise: bool = False
    unknown: list[str] = field(default_factory=list)
    misplaced: list[str] = field(default_factory=list)
    shared: list[str] = field(default_factory=list)
    altered: list[Altered] = field(default_factory=list)
    undated: list[str] = field(default_factory=list)
    of_other_days: list[str] = field(default_factory=list)
    of_its_days: list[str] = field(default_factory=list)
    used: list[str] = field(default_factory=list)


def _expanded(
    value: Any,
    held: Mapping[str, HeldDefinition],
    seen: tuple[str, ...],
    found: _Expanding | None = None,
) -> Any:
    def f(at: str, node: Node, tree: bool) -> Node | None:
        if isinstance(node, Condition) or node.definition is None:
            return None
        d = held.get(node.definition)
        if d is None or not d.whole:  # in parts, some of it is no one's: the words say it
            if found is None:
                raise HeldRefused("held.unknown", definition=node.definition)
            found.unknown.append(node.definition)
            return node
        if d.kind != ("figure" if isinstance(node, Expression) else "condition"):
            if found is None:
                raise HeldRefused("held.unknown", definition=node.definition)
            found.misplaced.append(node.definition)
            return node
        if d.rows_in or (found is None and d.undated):
            # Decided by many rows, it is no condition of one: of several one of which is
            # enough, or of a branch, a spec has no rows elsewhere (_with_rows). And what another
            # definition is told by says nothing of which days its rows are of.
            raise Unsupported("plan.unplanned", field=at)
        if found is not None:
            found.used.append(d.id)
            if isinstance(node, ConditionTree):
                days = _days_told(d, node.within, at, found)
                whole = _told_by(cast(ConditionTree, _expansion(d, held, seen)), days)
                return whole.model_copy(update={"within": node.within})
        return _expansion(d, held, seen)

    return _rewritten(value, f)


def expanded(d: HeldDefinition, held: Mapping[str, HeldDefinition]) -> Expression | ConditionTree:
    """`d` as a spec holds it once placed: the definitions it refers to expanded, tagged."""
    return _expansion(d, held, ())


def _row_source(m: Measure, held: Mapping[str, HeldDefinition]) -> Measure:
    """A lone figure reference has a declared grain, unlike a compound expression."""
    if m.table is not None or not m.expression or not m.expression.definition:
        return m
    d = held.get(m.expression.definition)
    if not d or not d.whole or d.kind != "figure" or not m.aggregation:
        return m
    if m != Measure(
        label=m.label,
        decimals=m.decimals,
        stated=m.stated,
        expression=m.expression,
        aggregation=m.aggregation,
    ):
        return m
    return m.model_copy(update={"table": d.table})


def _by_no_way[T](node: T) -> T:
    """`node` with no column's way named: what it computes, whichever rows it is read from."""
    return with_columns(node, lambda table, column, via: (table, column, []))


def _from_its_own(
    spec: QuerySpec, held: Mapping[str, HeldDefinition], snapshot: KnowledgeSnapshot
) -> QuerySpec:
    """`spec` with the way each definition reads another table's column by from its own, where
    another table's rows are counted (definition table held.own_table). Told of customers, "of a
    branch of 20 or more" is a customer's branch, whichever branch the counted order has of its
    own; an order comes to the customer first (resolve_tables._join_path)."""
    of_metric = {m.id: m.table for m in snapshot.metrics}
    from_table = {j.id: j.child_table for j in snapshot.joins}

    def way(start: str, goal: str) -> list[str]:
        groups = relationships(snapshot, start, goal)
        if len(groups) != 1:
            # Its own things no longer have the one relationship it was told by: the counted rows'
            # own way to that table would be another's.
            raise Unsupported("plan.unplanned", field="definition")
        return [j.id for j in standing_for(snapshot, groups[0])]

    def as_read[T](node: T, tag: str, counted: set[str | None]) -> T:
        """What a definition placed, as it is read on its own table's rows."""
        d = held.get(split_tag(tag)[0])
        if d is None or not (others := {t for t in counted if t and t != d.table}):
            return node

        def there(table: str, column: str, via: list[str]) -> tuple[str, str, list[str]]:
            start = from_table.get(via[0], d.table) if via else table
            if via and start in others:
                return table, column, via  # as a person chose it (placed)
            named = [*way(d.table, start), *via]
            if named and not all(relationships(snapshot, t, d.table) for t in others):
                # A customer "of a large branch" says nothing of the branches themselves.
                raise Unsupported("plan.unplanned", field="definition")
            return table, column, named

        return with_columns(node, there)

    def of_each[T](value: T, counted: set[str | None]) -> T:
        def f(at: str, node: Node, tree: bool) -> Node | None:
            if isinstance(node, Condition) or node.held is None:
                return None
            return as_read(node, node.held, counted)

        return cast(T, _rewritten(value, f))

    def level[Q: (QuerySpec, InnerQuery)](q: Q) -> Q:
        rows = [of_metric.get(m.metric) if m.metric else m.table for m in q.measures]
        counted = {t for t, m in zip(rows, q.measures, strict=True) if m.derive is None}
        return q.model_copy(
            update={
                "measures": [of_each(m, {t}) for t, m in zip(rows, q.measures, strict=True)],
                "filters": of_each(q.filters, counted),
                "dimensions": [
                    d.model_copy(update={"labels": as_read(d.labels, d.held, counted)})
                    if d.held and d.labels is not None
                    else of_each(d, counted)
                    for d in q.dimensions
                ],
            }
        )

    found = level(spec)
    return found.model_copy(update={"over": level(spec.over)}) if spec.over is not None else found


def placed(
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    beside: Callable[[QuerySpec], QuerySpec] | None = None,
    *,
    snapshot: KnowledgeSnapshot | None = None,
) -> Placed:
    """`spec` with its held definitions placed (module doc). `beside` reads what is said of the
    rows beside each reference to a calculation over many rows, once every node to be placed
    is its reference (query/restated_rows.py); none: each figure is counted on them as written.
    `snapshot`: the knowledge whose relationships a definition is read from its own table by,
    where another's rows are counted (_from_its_own), and whose dates tell the days a question's
    conditions say as a period does (days_read); none: as they are written.
    Raises HeldRefused for a tag whose definition is gone while the conversation holds
    others, a cycle, or a spec past its sizes; Unsupported for days a definition counts and
    others said beside it, and for rows told by the question's days where no period says them."""
    changed: list[str] = []
    gone: list[str] = []
    used: list[str] = []
    found = _Expanding()
    # The tags of the rows elsewhere left as they were placed, and with them the definition's own
    # condition of the thing's row.
    by_rows: set[str] = set()

    def taken_out(at: str, node: Node, tree: bool) -> Node | None:
        if isinstance(node, Condition) or node.held is None:
            return None
        if node.held in by_rows:
            return node
        found, digest = split_tag(node.held)
        d = held.get(found)
        if d is None:
            if held:
                gone.append(found)
            return node  # a replayed spec's (no session holds it): as it was stored
        if digest != d.digest():
            changed.append(found)
        elif chosen(node, d):
            used.append(found)
            return node
        return _reference(node, found)

    def chosen(node: Expression | ConditionTree, d: HeldDefinition) -> bool:
        """Whether a person chose the way to the definition's things from the rows counted
        (join_choice.apply): it is theirs, no part of the definition, and stays. But where the
        rows of each thing tell it, which of them it was told by is read again (_days_told)."""
        starts = {via[0] for _, _, via in _routes_in(node)}
        joins = snapshot.joins if snapshot is not None else ()
        by_theirs = any(j.id in starts and j.child_table != d.table for j in joins)
        if not by_theirs or d.of_things():
            return False
        return _by_no_way(node) == _by_no_way(expanded(d, held))

    def told(tags: Iterable[str | None]) -> tuple[list[str], bool]:
        """The definitions the parts so tagged were expanded from, and whether one of them is
        another since."""
        named = [split_tag(t) for t in tags if t and _FIGURE_OF not in t]
        if held:
            gone.extend(i for i, _ in named if i not in held)
        since = [i for i, digest in named if i in held and digest != held[i].digest()]
        changed.extend(since)
        return [i for i, _ in named], bool(since)

    def calculations_out(measures: list[Measure]) -> list[Measure]:
        named, since = told(tag_of(m) for m in measures)
        if held and not since and any(m.narrowed for m in measures):
            # The definitions as they were placed: a relationship the person picked for a
            # condition said beside one is each figure's own, and stays (join_choice.apply).
            found.used.extend(named)
            return measures
        return _without_calculations(measures) if held else measures

    def classes_out(dimensions: list[Dimension]) -> list[Dimension]:
        told(d.held for d in dimensions)
        return _without_classes(dimensions) if held else dimensions

    # By the definitions as they were placed, the rows of each thing and the query of each stay:
    # what the person picked for them since is their own (as calculations_out). By another
    # since, they are their references again.
    of_each = spec.over.narrowed if spec.over is not None else None
    tags = _rows_tags(spec)
    named, since = told([*([of_each.tag] if of_each is not None else []), *tags])
    if held and (since or gone):
        told(tag_of(m) for _, m in _walk(spec) if isinstance(m, Measure))
        spec = _without_figures(spec)
    elif of_each is not None:
        return Placed(spec)
    else:
        found.used.extend(named)
        by_rows.update(tags)
    spec = _parts_rewritten(spec, "measures", calculations_out)
    spec = _parts_rewritten(spec, "dimensions", classes_out)
    spec = cast(QuerySpec, _rewritten(spec, taken_out))
    if gone:
        raise HeldRefused("held.gone", definition=gone[0])
    if beside is not None:
        spec = beside(spec)
    # Days that conditions say as a period does are the question's, as the plan reads them.
    read = spec if snapshot is None else days_read(snapshot, spec)
    found.dated, found.otherwise = _days_said(read)
    out = _of_each_thing(_with_rows(spec, held, found), held)
    # An outer aggregation can only read the inner result, never a source table.
    rows = out.over or out

    def bind(measures: list[Measure]) -> list[Measure]:
        at = "over.measures" if out.over and measures is out.over.measures else "measures"
        if measures is rows.measures:
            anchored = [_row_source(m, held) for m in measures]
            if anchored != measures:
                measures = anchored
        return _with_calculations(measures, held, found, at)

    def divided(dimensions: list[Dimension]) -> list[Dimension]:
        inner = out.over is not None and dimensions is out.over.dimensions
        return _with_classes(dimensions, held, found, "over.dimensions" if inner else "dimensions")

    out = _parts_rewritten(_parts_rewritten(out, "measures", bind), "dimensions", divided)
    out = cast(QuerySpec, _expanded(out, held, (), found))
    found.used.extend(used)
    if found.unknown or found.misplaced or found.shared or found.altered or found.undated:
        return Placed(
            spec,
            unknown=tuple(dict.fromkeys(found.unknown)),
            misplaced=tuple(dict.fromkeys(found.misplaced)),
            shared=tuple(dict.fromkeys(found.shared)),
            altered=tuple(found.altered),
            undated=tuple(dict.fromkeys(found.undated)),
        )
    if found.of_other_days:
        raise Unsupported("plan.unplanned", field=found.of_other_days[0])
    if out is spec and not found.used:
        return Placed(spec)
    said = [
        *(note("held.changed", term=held[i].term) for i in dict.fromkeys(changed)),
        # A document's formula is said as the document's (figure.document_definition_used),
        # never as one this conversation defined.
        *(
            note("held.applied", term=held[i].term, words=held[i].words)
            for i in dict.fromkeys(found.used)
            if not i.startswith(DOCUMENT_PREFIX)
        ),
    ]
    if snapshot is not None:
        out = _from_its_own(out, held, snapshot)
        if (
            found.of_its_days
            and read is not spec
            and _days(days_read(snapshot, out)) != _days(read)
        ):
            # Another definition beside keeps them conditions: its days would be every day.
            raise Unsupported("plan.unplanned", field=found.of_its_days[0])
    return Placed(_validated(out), tuple(said))


def _days(spec: QuerySpec) -> tuple[Period | None, Period | None]:
    """The period a question asks, and that of the rows it is over."""
    return spec.period, spec.over.period if spec.over is not None else None


# Canonical structure.


def decimal_of(text: str) -> Decimal | None:
    """A value written, as the number it is exactly (30.0 is 30, 0.50 is 0.5, an integer
    its digits): none for one that is no number, not finite, or of an exponent past the
    doubles' (_EXPONENTS: never expanded into its digits, nor rounded to 0)."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation, ValueError:
        return None
    if not value.is_finite() or value.adjusted() not in _EXPONENTS:
        return None
    return Decimal(int(value)) if value == value.to_integral_value() else value.normalize()


def _value(text: str) -> Hashable:
    number = decimal_of(text)
    return ("number", number) if number is not None else ("text", text)


def _chain(e: Expression, op: str) -> Iterator[Expression]:
    if e.op == op and e.left is not None and e.right is not None:
        yield from _chain(e.left, op)
        yield from _chain(e.right, op)
    else:
        yield e


def _sorted(items: Iterable[Hashable]) -> tuple[Hashable, ...]:
    return tuple(sorted(items, key=repr))


def canonical(x: Node | Sequence[Node]) -> Hashable:
    """`x`'s structure, two writings of one thing one value (module doc); a list of
    conditions as the all_of of them, a group of one its condition."""
    if isinstance(x, Sequence):
        return _group("all_of", [canonical(c) for c in x])
    if isinstance(x, Condition):
        value: Hashable = (
            frozenset(_value(v) for v in x.value)
            if isinstance(x.value, list) and x.op in ("in", "not in")
            else tuple(_value(v) for v in x.value)
            if isinstance(x.value, list)
            else _value(x.value)
        )
        return ("condition", x.table, x.column, tuple(x.via), x.op, value, x.code_set, x.reading)
    if isinstance(x, ConditionTree):
        if x.definition is not None:
            return ("definition", x.definition, *([x.within] if x.within else []))
        if x.compared is not None:
            c = x.compared
            other = canonical(compared_with(c))
            return ("compared", canonical(c.expression), c.op, other)
        if x.columns is not None:
            a, b = x.columns.column, x.columns.other
            return (
                "columns",
                ("column", a.table, a.column, tuple(a.via)),
                x.columns.op,
                ("column", b.table, b.column, tuple(b.via)),
            )
        for name in ("figure", "one_row", "thing_rows"):
            if (leaf := getattr(x, name)) is not None:
                return (name, leaf.model_dump_json())
        kind = "all_of" if x.all_of else "any_of" if x.any_of else "none_of"
        return _group(kind, [canonical(c) for c in x.items])
    if x.definition is not None:
        return ("definition", x.definition)
    if x.column is not None:
        return ("column", x.column.table, x.column.column, tuple(x.column.via))
    if x.sqrt is not None:
        return ("sqrt", canonical(x.sqrt))
    if x.applied is not None:
        return _canonical_function(x.applied)
    if x.rounded is not None:
        return ("rounded", canonical(x.rounded.of), x.rounded.way, exact(x.rounded.unit))
    if x.number is not None:
        return ("number", exact(x.number))
    if x.elapsed is not None:
        e = x.elapsed
        ends = (_canonical_moment(e.start), _canonical_moment(e.end))
        return ("elapsed", *ends, e.unit, e.whole or e.unit in COUNTED_BY_DATE)
    if x.mapped is not None:
        m = x.mapped
        return (
            "mapped",
            m.table,
            m.column,
            tuple(m.via),
            frozenset((n.value, exact(n.number)) for n in m.numbers),
            None if m.otherwise is None else exact(m.otherwise),
        )
    if x.case is not None:
        if (as_mapped := case_mapping(x.case)) is not None:
            return canonical(Expression(mapped=as_mapped))
        return (
            "case",
            tuple((canonical(b.when), canonical(b.then)) for b in x.case.branches),
            None if x.case.otherwise is None else canonical(x.case.otherwise),
        )
    assert x.op is not None and x.left is not None and x.right is not None
    if x.op in ("+", "*"):
        return (x.op, _sorted(canonical(e) for e in _chain(x, x.op)))
    return (x.op, canonical(x.left), canonical(x.right))


def _canonical_function(a: Applied) -> Hashable:
    """A function's structure: a power written by a number is the root, the product or the
    quotient it is (a formula's x^2 is x * x where another writes it out)."""
    power = exact(a.by.number) if a.by is not None and a.by.number is not None else None
    if power == Decimal("0.5"):
        return ("sqrt", canonical(a.of))
    if power == -1:
        return ("/", ("number", Decimal(1)), canonical(a.of))
    if power == 1:
        return canonical(a.of)
    if power is not None and power == power.to_integral_value() and 1 < power <= MOST_POWER:
        return ("*", _sorted([canonical(e) for e in _chain(a.of, "*")] * int(power)))
    return ("applied", a.name, *(canonical(x) for x in a.numbers()))


def _canonical_moment(m: Moment) -> Hashable:
    """A moment's structure: which of several comes first is of `first_of` alone."""
    if m.column is not None:
        return ("column", m.column.table, m.column.column, tuple(m.column.via))
    if not m.among:
        counted = (m.first_of_its, m.months) if m.first_of_its or m.months else None
        return ("day", counted if m.today else str(m.day))
    each = [_canonical_moment(x) for x in m.among]
    if m.first_of:
        return ("first_of", tuple(each))
    return ("latest_of" if m.latest_of else "earliest_of", _sorted(set(each)))


def case_mapping(case: Case) -> Mapped | None:
    """A CASE that reads one column's values as numbers, as the `mapped` it is: each branch
    a column's `=` one value (or `in` several, a set) of one same column, alone or as a group
    of it alone (_alone), its `then` a number, its `otherwise` a number or none, no value
    tested in two branches (a later branch of a value tested before never holds). None for
    any other CASE (a band of a number, a mix of columns)."""
    pairs: list[MappedNumber] = []
    column: tuple[str, str, tuple[str, ...]] | None = None
    for branch in case.branches:
        when = _alone(branch.when)
        if (
            when is None
            or when.code_set is not None
            or when.reading is not None
            or branch.then.number is None
        ):
            return None
        if when.op == "=" and isinstance(when.value, str):
            values = [when.value]
        elif when.op == "in" and isinstance(when.value, list):
            values = list(dict.fromkeys(when.value))
        else:
            return None
        at = (when.table, when.column, tuple(when.via))
        if column is not None and at != column:
            return None
        column = at
        pairs += [MappedNumber(value=v, number=branch.then.number) for v in values]
    otherwise = case.otherwise
    if otherwise is not None and otherwise.number is None:
        return None
    if column is None or len({p.value for p in pairs}) != len(pairs):
        return None
    try:
        return Mapped(
            table=column[0],
            column=column[1],
            via=list(column[2]),
            numbers=pairs,
            otherwise=None if otherwise is None else otherwise.number,
        )
    except ValidationError:
        return None


def _alone(c: Condition | ConditionTree) -> Condition | None:
    """The condition on a column `c` is: itself, or the one an all_of or an any_of of it
    alone holds (written once or more: canonical's group of one). None for any other."""
    shape = canonical(c)
    return next((x for x in column_leaves([c]) if canonical(x) == shape), None)


def compared_with(c: NumbersCompared) -> Expression:
    """What `c` compares its number with, as an expression: the other one, or its value as a
    number alone (one comparison, written either way, as the compiler reads it)."""
    return c.other if c.other is not None else Expression(number=_some(c.value))


def _some[T](x: T | None) -> T:
    assert x is not None
    return x


def _group(kind: str, items: list[Hashable]) -> Hashable:
    """A group of conditions, each once: an all_of or an any_of of one condition (written
    once or more) is that one; an all_of in an all_of (an any_of in an any_of) its items."""
    if kind in ("all_of", "any_of"):
        flat: list[Hashable] = []
        for item in items:
            if isinstance(item, tuple) and item and item[0] == kind:
                flat += list(cast(tuple[Hashable, ...], item[1]))
            else:
                flat.append(item)
        each = _sorted(set(flat))
        return each[0] if len(each) == 1 else (kind, each)
    return (kind, _sorted(set(items)))


# The numbers of a structure.


def field_values(m: BaseModel) -> Iterator[Any]:
    """Each value `m`'s own fields hold, a list's items each."""
    for name in type(m).model_fields:
        value = getattr(m, name)
        yield from value if isinstance(value, list) else [value]


def own_numbers(m: BaseModel) -> Iterator[Decimal]:
    """The numbers `m` writes in its own fields, in order: each field of a number (a spec
    types every number it computes or compares with as one, a finite float; an int is a
    place or a count of its own), and a condition's values read as numbers."""
    for value in field_values(m):
        if type(value) is float:
            yield exact(value)
    if isinstance(m, Condition):
        for v in m.value if isinstance(m.value, list) else [m.value]:
            if (number := decimal_of(v)) is not None:
                yield number


def literals(x: Any) -> list[Decimal]:
    """The numbers a structure writes, in order: each of its models' own (own_numbers; a
    held definition referred to: none of its)."""
    return [n for _, m in _walk(x) for n in own_numbers(m)]


def _double(written: str | Decimal) -> Decimal | None:
    """A number written, as the double a spec holds it as (exact): none for one past every
    double, no number a spec holds (spec.FiniteFloat)."""
    number = float(written)
    return exact(number) if math.isfinite(number) else None


def written_numbers(words: str) -> set[Decimal]:
    """The numbers words write: digits, a decimal part, thousands grouped by commas, never
    part of a Latin name (t0, x2, q3_sales); a letter of another script after it is a word
    beside it ("0.3을", "5点"), not of it. One past every double is none (_double)."""
    found = set()
    for m in _WRITTEN.finditer(words):
        whole, part = m.group(1).replace(",", ""), m.group(2)
        if (n := _double(f"{whole}.{part}" if part else whole)) is not None:
            found.add(n)
    return found


def said_numbers(words: str) -> set[Decimal]:
    """The numbers a person's words write, and n/100 of each written "n%"."""
    found = written_numbers(words)
    for m in _PERCENT.finditer(words):
        if (share := _double(Decimal(m.group(1)) / 100)) is not None:
            found.add(share)
    return found


def asked_numbers(words: str) -> set[Decimal]:
    """The numbers a question's words write (said_numbers), one of a scale as what it comes to
    ("50 million") too."""
    return said_numbers(words) | {exact(n.value) for n in figures_in(words)}


def _percent_of(words: str) -> dict[Decimal, Decimal]:
    return {
        n: exact(float(Decimal(m.group(1)) / 100))
        for m in _PERCENT.finditer(words)
        if (n := _double(m.group(1))) is not None
    }


def _with_percent(words: str) -> set[Decimal]:
    """What is left of a whole less each percentage words write, and what it comes to with it
    ("at a 10% discount": 0.9; "with 10% tax": 1.1)."""
    shares = _percent_of(words).values()
    return {exact(float(1 + by * share)) for share in shares for by in (-1, 1)}


# Minting.


def minted(
    snapshot: KnowledgeSnapshot,
    *,
    term: str,
    source: str,
    words: str,
    table: str | None,
    figure: Expression | None,
    condition: Condition | ConditionTree | None,
    others: Mapping[str, HeldDefinition],
) -> HeldDefinition | None:
    """The mint's draft held by code (module doc): whole, in parts, or none (no structure,
    no table the knowledge has, no part that binds)."""
    if (figure is None) == (condition is None) or not table:
        return None
    try:
        table = snapshot.table(table).id
    except StopIteration:
        return None
    structure = canonical_tables(
        cast(BaseModel, figure if figure is not None else condition), snapshot.table_aliases
    )
    allowed = said_numbers(words)
    own = literals(structure)
    term_numbers = written_numbers(term)
    percents = _percent_of(words)
    used = set(own)
    whole = (
        _binds(snapshot, table, structure, term, others)
        and all(n in allowed for n in own)
        and all(
            n in used or percents.get(n) in used
            for n in written_numbers(words)
            if n not in term_numbers
        )
    )
    kind: Literal["figure", "condition"] = "figure" if figure is not None else "condition"
    held = HeldDefinition(
        id=held_id(source, term),
        term=term,
        kind=kind,
        table=table,
        figure=cast(Expression, structure) if kind == "figure" else None,
        condition=cast(Condition | ConditionTree, structure) if kind == "condition" else None,
        words=words,
        whole=whole,
    )
    if whole:
        return held
    parts = [
        p
        for p in parts_of(structure)
        if _double(p.number) in allowed and _binds(snapshot, table, p.operand, term, others)
    ]
    return held.model_copy(update={"parts": parts}) if parts else None


def _binds(
    snapshot: KnowledgeSnapshot,
    table: str,
    structure: BaseModel,
    term: str,
    others: Mapping[str, HeldDefinition],
) -> bool:
    try:
        # (Any day binds alike: the one a question is asked of is not known yet.)
        inside = on_day(_expanded(structure, others, ()), date.max)
        if isinstance(inside, Expression):
            bound_expression(snapshot, table, inside, term, "held")
        else:
            bound_condition(snapshot, table, cast(Condition | ConditionTree, inside), term, "held")
    except PlanRefusal, StopIteration, KeyError:
        return False
    return True


def _mapping_of(m: BaseModel) -> Mapped | None:
    """A column's values read as numbers: a `mapped`, or a CASE that is one (case_mapping)."""
    if isinstance(m, Mapped):
        return m
    if isinstance(m, Expression) and m.case is not None:
        return case_mapping(m.case)
    return None


def parts_of(structure: BaseModel) -> list[HeldPart]:
    """Each number of a structure with where it applies (HeldPart's roles), read from its
    shape alone: a number beside a column under * (a weight), under / on the right (a
    divisor), under + or - (an addend), a column's or a computed number's threshold (one
    compared with a value or a number alone: compared_with), a value read as a number."""
    found: list[HeldPart] = []
    for _, m in _walk(structure):
        if isinstance(m, Expression) and m.op is not None and m.left and m.right:
            sides = (
                [(m.left, m.right), (m.right, m.left)]
                if m.op in ("*", "+")
                else [(m.right, m.left)]
            )
            for number, operand in sides:
                if number.number is not None and operand.number is None:
                    role = {"*": "weight", "/": "divisor", "+": "addend", "-": "addend"}[m.op]
                    found.append(
                        HeldPart(
                            number=str(exact(number.number)),
                            role=cast(Any, role),
                            operand=operand,
                            op=m.op,
                        )
                    )
        elif isinstance(m, Condition) and m.op in _COMPARE_OPS and isinstance(m.value, str):
            if (n := decimal_of(m.value)) is not None:
                found.append(
                    HeldPart(
                        number=str(n),
                        role="threshold",
                        operand=Expression(
                            column=ColumnRef(table=m.table, column=m.column, via=m.via)
                        ),
                        op=cast(Any, m.op),
                    )
                )
        elif isinstance(m, NumbersCompared) and (value := compared_with(m).number) is not None:
            found.append(
                HeldPart(
                    number=str(exact(value)),
                    role="threshold",
                    operand=m.expression,
                    op=m.op,
                )
            )
        elif (mapping := _mapping_of(m)) is not None:
            for pair in mapping.numbers:
                one = mapping.model_copy(update={"numbers": [pair], "otherwise": None})
                found.append(
                    HeldPart(
                        number=str(exact(pair.number)),
                        role="mapped",
                        operand=Expression(mapped=one),
                    )
                )
    return found


# The hand-written check.


def without_routes[T: BaseModel](x: T) -> T:
    """`x` with no relationship named on any column it reads (every `via` empty)."""

    def f(value: Any) -> Any:
        if isinstance(value, BaseModel):
            update = {}
            for name in type(value).model_fields:
                old = getattr(value, name)
                new = [] if name == "via" else f(old)
                if new is not old and (new or old):
                    update[name] = new
            return value.model_copy(update=update) if update else value
        if isinstance(value, list):
            items = [f(v) for v in value]
            return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
        return value

    return cast(T, f(x))


def one_thing(a: Node, b: Node) -> bool:
    """Whether two numbers of a row are one number, or two conditions keep the same rows,
    however each is written: alike in structure, or reading the same columns and coming to the
    same on rows made for them (core.query.same_figures). Never of a column or a number alone,
    nor of a part those rows do not compute: there, alike in structure only."""
    if canonical(a) == canonical(b):
        return True
    if isinstance(a, Expression) != isinstance(b, Expression) or _columns_in(a) != _columns_in(b):
        return False
    from core.query.same_figures import conditions_alike, figures_alike

    if isinstance(a, Expression) and isinstance(b, Expression):
        return figures_alike(a, b)
    return conditions_alike(cast(Condition | ConditionTree, a), cast(Condition | ConditionTree, b))


@dataclass(frozen=True)
class Unequal:
    """A node the model wrote where a held definition is, other than it. `more`: it may be
    another figure or condition than the definition's (`hand_written`), so its writer is asked
    which, and what it writes again is its own."""

    definition: str
    term: str
    at: str
    more: bool = False


@dataclass(frozen=True)
class HandWritten:
    """A spec with each hand-written node equal to a held definition referring to it, and
    the nodes that attempt one but are other than it."""

    spec: QuerySpec
    unequal: tuple[Unequal, ...] = ()

    def repair(self, held: Mapping[str, HeldDefinition]) -> str:
        """What the writer is told: each node, and the definition to refer to instead, or to
        leave as it is where it may be another (`more`)."""

        def instead(u: Unequal) -> str:
            refer = f'그 자리에 {{"definition": "{u.definition}"}}를 쓰'
            if not u.more:
                return f"{refer}세요"
            if held[u.definition].kind == "condition":
                return (
                    f"'{u.term}'인 것을 고른 조건이면 {refer}고, '{u.term}'이(가) 아닌 것이나 "
                    "질문이 따로 말한 조건이면 그대로 두세요"
                )
            return f"'{u.term}'을(를) 계산한 것이면 {refer}고, 다른 수치의 식이면 그대로 두세요"

        said = [
            f"- {u.at}: '{u.term}'의 정의와 다르게 직접 썼습니다. {instead(u)}"
            for u in self.unequal
        ]
        return (
            "[held.hand_written] 대화에서 정한 정의는 코드가 적용합니다. 그 식·조건의 컬럼과 "
            "숫자를 직접 쓰지 말고 id로 가리키세요:\n" + "\n".join(said)
        )


def _numbers_in(x: Any) -> set[Decimal]:
    return set(literals(x))


def _columns_in(x: Any) -> set[tuple[str, str]]:
    """The columns `x` reads, by whichever relationship."""
    return {(m.table, m.column) for _, m in _walk(x) if isinstance(m, _READS)}


def _routes_in(x: Any) -> set[tuple[str, str, tuple[str, ...]]]:
    """The columns `x` reads by a relationship it names, with it."""
    return {
        (m.table, m.column, tuple(m.via)) for _, m in _walk(x) if isinstance(m, _READS) and m.via
    }


def _by_its_routes(named: set[tuple[str, str, tuple[str, ...]]], h: _Held) -> bool:
    """Whether what is written by the relationships `named` may be `h`: a column `h` names one
    for is reached by that alone, any other by whichever its writer names. Counted from the rows
    of another table (the orders of a customer `h` is about), the way to its own comes first."""
    own = {(table, column) for table, column, _ in h.routes}

    def by_its_own(table: str, column: str, via: tuple[str, ...]) -> bool:
        return any((t, c) == (table, column) and via[-len(v) :] == v for t, c, v in h.routes)

    return all(by_its_own(*r) for r in named if r[:2] in own)


def _operand(leaf: Condition | ConditionTree) -> Hashable:
    if isinstance(leaf, Condition):
        return ("column", leaf.table, leaf.column, ())
    assert leaf.compared is not None
    return canonical(without_routes(leaf.compared.expression))


def _limit(leaf: Condition | ConditionTree) -> set[Decimal]:
    """The numbers a condition holds its operand to, none of those the operand is made with."""
    if isinstance(leaf, Condition):
        return _numbers_in(leaf)
    assert leaf.compared is not None
    return _numbers_in(compared_with(leaf.compared))


def _leaves(c: Any) -> list[Condition | ConditionTree]:
    """The leaves a condition's numbers are compared in: columns' conditions and numbers
    computed on the row compared."""
    return [
        m
        for _, m in _walk(c)
        if isinstance(m, Condition) or (isinstance(m, ConditionTree) and m.compared is not None)
    ]


@dataclass(frozen=True)
class _Held:
    d: HeldDefinition
    # As it is computed, no relationship named (without_routes), and those it names itself.
    whole: Expression | ConditionTree
    routes: frozenset[tuple[str, str, tuple[str, ...]]]
    shape: Hashable
    columns: frozenset[tuple[str, str]]
    numbers: frozenset[Decimal]
    operands: frozenset[Hashable]
    # An all_of of several conditions: its items, matched among a list's.
    items: frozenset[Hashable]


def _held_shapes(held: Mapping[str, HeldDefinition]) -> list[_Held]:
    found = []
    for d in held.values():
        # A calculation over many rows, a condition decided by them, and classes with the rows
        # of each, are no figure or condition of a row a question writes for them: it may well
        # divide its own way.
        many = d.kind in ("measures", "classes") or d.of_things()
        if not d.whole or many or d.id != definition_of(d.id):
            continue
        try:
            routed = expanded(d, held)
        except HeldRefused:
            continue
        whole = without_routes(routed)
        shape = canonical(whole)
        items = (
            frozenset(cast(tuple[Hashable, ...], shape[1]))
            if isinstance(shape, tuple) and shape[0] == "all_of"
            else frozenset()
        )
        found.append(
            _Held(
                d,
                whole,
                frozenset(_routes_in(routed)),
                shape,
                frozenset(_columns_in(whole)),
                frozenset(_numbers_in(whole)),
                frozenset(_operand(leaf) for leaf in _leaves(whole))
                if d.kind == "condition"
                else frozenset(),
                items,
            )
        )
    return found


def hand_written(
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str,
    *,
    before: QuerySpec | None = None,
    told: Iterable[tuple[str, str]] = (),
    read_by: Collection[str] | None = None,
    carried: Collection[str] = (),
) -> HandWritten:
    """`spec`'s hand-written figures and conditions held to the definitions held whole
    (module doc). A figure attempts a definition when it reads every column the definition
    reads, or shares a column and a number with it, but, where the spec refers to the
    definition itself, one that reads other columns than it; a condition's leaf when it
    writes a number of the definition that the person did not write, or shares the
    definition's operand and one of its numbers, but one held to numbers of the person's
    alone, or, beside a reference to the definition, one on another operand, held to numbers
    of theirs, keeping the rows it leaves out, or one of the conditions it is made of, which the
    rest of the rows are held to as well. The person's numbers are the question's, and
    those of their replies on another word than the definition's (`told`: the word, their
    words); a condition the answer before was counted by (`before`) is as good as said. None
    attempts a definition the question is not read by (`read_by`; None: any), but, maybe, one
    the answer before was computed with (`carried`). The code's own nodes (tagged) and the
    references are not read."""
    shapes = _held_shapes(held)
    if not shapes:
        return HandWritten(spec)
    figures = [h for h in shapes if h.d.kind == "figure"]
    conditions = [h for h in shapes if h.d.kind == "condition"]
    asked, whole = asked_numbers(question), _with_percent(question)
    replies = [(word_key(term), asked_numbers(words)) for term, words in told]
    kept = {canonical(without_routes(x)) for x in _leaves(collapsed(before))} if before else set()
    referred = set(referenced(spec))
    unequal: list[Unequal] = []
    # The outermost figure being read, by its place, and the columns it reads.
    figure: tuple[str, set[tuple[str, str]]] = ("", set())
    # What each figure compared is held to, by its place.
    limits: dict[str, float | None] = {}

    def attempted(among: list[_Held]) -> Iterator[_Held]:
        return (h for h in among if read_by is None or h.d.id in {*read_by, *carried})

    def beside(h: _Held) -> bool:
        """Whether what is written may as well be another than `h`: the spec refers to `h`
        elsewhere, or nothing but the answer before says it."""
        return h.d.id in referred or (read_by is not None and h.d.id not in read_by)

    def theirs(h: _Held) -> set[Decimal]:
        """The numbers the person wrote, but those they told this very word by."""
        word = word_key(h.d.term)
        return asked.union(*(numbers for term, numbers in replies if term != word))

    def equal(node: Node, among: list[_Held]) -> _Held | None:
        bare, named = without_routes(node), _routes_in(node)
        return next(
            (h for h in among if _by_its_routes(named, h) and one_thing(bare, h.whole)), None
        )

    def holds_equal(x: Any, among: list[_Held]) -> bool:
        for _, m in _walk(x):
            if isinstance(m, Expression | ConditionTree) and m.held is not None:
                continue
            if isinstance(m, Expression | ConditionTree | Condition) and equal(m, among):
                return True
        return False

    def as_defined(node: Node, h: _Held, reference: Expression | ConditionTree) -> Node:
        """`node`, equal to `h`, as its reference; as written where it names a relationship
        the definition leaves to its writer."""
        return reference if _routes_in(node) <= h.routes else node

    def f(at: str, node: Node, tree: bool) -> Node | None:
        nonlocal figure
        if not isinstance(node, Condition) and (node.held is not None or node.definition):
            return node  # the code's, or a reference: not walked into
        if isinstance(node, Expression):
            if not at.startswith(f"{figure[0]}."):
                figure = (at, _columns_in(node))
            if (h := equal(node, figures)) is not None:
                return as_defined(node, h, Expression(definition=h.d.id))
            if holds_equal(node, figures):
                return None
            columns, written = _columns_in(node), _numbers_in(node)
            for h in attempted(figures):
                if h.d.id in referred and columns != h.columns:
                    # A ratio of the columns a definition reads and one more, beside that
                    # definition (BIRD-Interact m1 disaster_1: a utilization ratio over the
                    # storage whose share is defined), or a figure of some of them (r1t
                    # disaster_7: the index its score is made of): no writing of it.
                    continue
                if not (h.columns <= columns or (columns & h.columns and written & h.numbers)):
                    continue
                changed = written - h.numbers
                # The definition by a number of the person's own ("with a margin of 25%?").
                more = bool(changed) and changed <= theirs(h) | whole
                more = more or figure[1] != h.columns or beside(h)
                if at in limits and (times := _in_another_unit(h.whole, node)) is not None:
                    # Its limit is in its own unit: the definition in its place would keep
                    # other rows, whoever wrote them.
                    to = limits[at]
                    if to is not None and exact(to) * times in theirs(h):
                        return node
                    more = True
                unequal.append(Unequal(h.d.id, h.d.term, at, more))
                return node
            return None
        if not tree:
            return None
        if canonical(node) in as_written:
            return node
        if (h := equal(node, conditions)) is not None:
            return as_defined(node, h, ConditionTree(definition=h.d.id))
        if holds_equal(node, conditions):
            return None
        if isinstance(node, ConditionTree) and node.compared is not None:
            limits[f"{at}.compared.expression"] = node.compared.value
        if isinstance(node, Condition) or node.compared is not None:
            written, operand, limit = _numbers_in(node), _operand(node), _limit(node)
            bare = without_routes(node)
            for h in attempted(conditions):
                numbers = theirs(h)
                shared = written & h.numbers
                if limit and limit <= numbers and not limit & h.numbers:
                    # A limit of the person's own (r1t vaccine_5: "tighten it to 0.95").
                    continue
                if not (shared - numbers or (operand in h.operands and shared)):
                    continue
                other = bool(limit) and (limit <= numbers or canonical(bare) in kept)
                other = other or one_thing(_none_of(h), bare)
                part = canonical(bare) in h.items
                if h.d.id in referred and (operand not in h.operands or other or part):
                    # Beside that definition, a limit on something else (r1t archeology_4: a
                    # level of confidence, on a ratio of the columns a threshold is on), or
                    # one the person set or the rest of the rows ("big orders, and others"),
                    # or a part of it asked of them all: the trips of the season and of the
                    # rest, each of those that were made, as its document has them (2026-12-31:
                    # told so, its writer lost the season, and showed one average twice).
                    continue
                unequal.append(Unequal(h.d.id, h.d.term, at, other or beside(h)))
                return node
        return None

    matched, as_written = _lists_matched(spec, conditions)
    out = cast(QuerySpec, _rewritten(matched, f))
    if set(referenced(out)) != referred:
        # Read again beside the definitions that were written out by hand elsewhere in it.
        referred, figure = set(referenced(out)), ("", set())
        unequal.clear()
        out = cast(QuerySpec, _rewritten(out, f))
    return HandWritten(out, tuple(unequal))


def _none_of(h: _Held) -> ConditionTree:
    """The rows a condition held leaves out."""
    return ConditionTree(none_of=[cast(ConditionTree, h.whole)])


def _in_another_unit(a: Node, b: Node) -> Decimal | None:
    """How many times `b` the number `a` is, where that is one power of ten on every row: a
    percentage, of the share it is of."""
    from core.query.same_figures import times_of

    if not isinstance(a, Expression) or not isinstance(b, Expression):
        return None
    if _columns_in(a) != _columns_in(b):
        return None
    return times_of(a, without_routes(b))


def _lists_matched(spec: QuerySpec, conditions: list[_Held]) -> tuple[QuerySpec, set[Hashable]]:
    """`spec` with the conditions of a list that together are a held all_of of several
    taken out, its reference written once in their place; and those that are it and stay as
    written, naming a relationship it does not."""
    several = [h for h in conditions if len(h.items) > 1]
    stay: set[Hashable] = set()
    if not several:
        return spec, stay

    def matched(value: Any, tree: bool) -> Any:
        if isinstance(value, BaseModel):
            update = {}
            for name in type(value).model_fields:
                old = getattr(value, name)
                new = matched(old, (type(value), name) in _TREE_FIELDS)
                if new is not old:
                    update[name] = new
            return value.model_copy(update=update) if update else value
        if not isinstance(value, list):
            return value
        items = [matched(x, tree) for x in value]
        if tree and items and all(isinstance(x, Condition | ConditionTree) for x in items):
            shapes = [canonical(without_routes(x)) for x in items]
            for h in several:
                if not h.items <= set(shapes):
                    continue
                its = [x for x, s in zip(items, shapes, strict=True) if s in h.items]
                named = {r for x in its for r in _routes_in(x)}
                if not named <= h.routes:
                    stay.update(canonical(x) for x in its if _by_its_routes(named, h))
                    continue
                first = next(i for i, s in enumerate(shapes) if s in h.items)
                kept = [x for x, s in zip(items, shapes, strict=True) if s not in h.items]
                kept.insert(first, ConditionTree(definition=h.d.id))
                items, shapes = kept, [canonical(without_routes(x)) for x in kept]
        return (
            items
            if any(a is not b for a, b in zip(items, value, strict=False))
            or len(items) != len(value)
            else value
        )

    return cast(QuerySpec, matched(spec, False)), stay


def applied_over(spec: QuerySpec, unequal: Sequence[Unequal]) -> QuerySpec:
    """`spec` with each node of `unequal` its definition's reference in its place."""
    at = {u.at: u.definition for u in unequal}

    def f(place: str, node: Node, tree: bool) -> Node | None:
        if place not in at:
            return None
        if isinstance(node, Expression):
            return Expression(definition=at[place])
        return ConditionTree(definition=at[place])

    return cast(QuerySpec, _rewritten(spec, f))


def named_by_word[T: BaseModel](spec: T, held: Mapping[str, HeldDefinition]) -> T:
    """`spec` with each reference that writes a definition's word where its id goes, by its id:
    the word of one definition held whole, and of no other."""
    ids: dict[str, list[str]] = {}
    for d in held.values():
        if d.whole:
            ids.setdefault(word_key(d.term), []).append(d.id)
    alone = {word: found[0] for word, found in ids.items() if len(found) == 1}

    def f(value: Any) -> Any:
        if isinstance(value, BaseModel):
            update = {}
            for name in type(value).model_fields:
                old = getattr(value, name)
                new = f(old)
                if name == "definition" and isinstance(old, str) and old not in held:
                    new = alone.get(word_key(old), old)
                if new is not old:
                    update[name] = new
            return value.model_copy(update=update) if update else value
        if isinstance(value, list):
            items = [f(v) for v in value]
            return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
        return value

    return cast(T, f(spec))


def one_pairing(unequal: Sequence[Unequal]) -> bool:
    """Whether what was written apart is one definition in one place: then it is applied
    over the writing, said so; any other is refused."""
    return len({u.definition for u in unequal}) == 1 and len({u.at for u in unequal}) == 1
