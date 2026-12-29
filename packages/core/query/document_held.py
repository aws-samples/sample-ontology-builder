"""A document's formula held as an executable definition for a question saying its word:
the formula as its segment writes it (DocumentDefinition.formula), read by code with its
grouping kept (core.knowledge.written_formula), each name bound to a column of numbers of
one record, checked on small values against the formula as written, and minted into the
structure a conversation's definition is (core.query.held.HeldDefinition): a figure on each
row of that table, referenced by its id from the spec and expanded by the code (plan/
held.placed). Told "Volatility-Adjusted Spread = \\frac{Spread Percentage}{volmeter \\times
0.1}", the writer refers to it; the formula, its denominator's group among it, is the code's.

The document's, not the conversation's: its id is of the document and the word ("doc:"
and a hash, the prefix reserved for it), it is source-based and not approved (자료 기준,
미승인) as every document definition is until someone adopts it, and it is held only for
the question saying its word, never stored with the knowledge. A conversation's own
definition of the same word is the person's: theirs is held, this one not.

A name that is no column of the catalog but the word of another of its documents' definitions
("CQI = CUR \\times credscore", CUR a definition of its own) is that definition's formula,
read by code in its place (composed): the figure is one tree of columns, checked as any is,
and a part not minted itself is the whole's reason ("part_" and the part's). A name two
definitions say, or a definition read again inside itself, is none; so is a composition
reading more than MOST_PARTS parts (part_limit). What a composition read (`composed_of`:
each definition a name of it or of a part was looked up as, composed or not, to any depth)
is what an answer of it was computed with (core.query.definitions_read): read by this one
walk, the computing and the record of it never part.

A name that is a field of a JSON column ("levratio", or "risk.levratio" as its column and
path) is that field, as the QuerySpec path reads it (core.knowledge.json_columns): the
figure names the field's column, never its JSON, and a field only of numbers is one.

What is not minted, and why (Minted.why): no formula written; a formula the reader does
not read, or whose value differs from the formula as written; words after it saying a
number it does not (a rule it does not read: "each component is capped at 1.0"); a name
no column of the catalog is, or that two tables' columns are (which, nobody can tell); a
column not of numbers; tables with no verified shared record;
a figure of more nodes than one the code computes holds (spec.EXPRESSION_NODES:
figure_too_large, never an error); one its document counts so from a day on, which no formula
writes and the calculation read of it says (from_a_day); one its document works out in numbers
otherwise than it writes (example_apart). Each said with its reason, for the measurement of the
definitions (2026-12-08 audit §12).
"""

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field

from pydantic import BaseModel

from core.knowledge.concept_inference import numeric_columns
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.json_columns import field_columns
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
from core.knowledge.written_formula import Node, arithmetic_of, checked, evaluate, numbers_of
from core.query.held import DOCUMENT_PREFIX, HeldDefinition, definition_of
from core.query.spec import EXPRESSION_NODES, ColumnRef, Expression

Reason = str

# How many parts one formula's composition reads at most, each time it reads one (a part
# two of its names say is read twice, as the figure holds it twice): as many as a figure
# the code computes holds nodes, each part standing where its name stood. Past it, the
# formula is none (part_limit), and what it read is not all its figure would be computed
# with.
MOST_PARTS = EXPRESSION_NODES


@dataclass(frozen=True)
class Minted:
    """A document definition read for execution: the definition minted, or why not."""

    held: HeldDefinition | None
    why: Reason = ""


@dataclass
class _Walk:
    """One formula's composition as it is read (_tree): what a name may be in the catalog
    (`by_name`), the definitions a name may be (`others`), the parts composed (`used`, each
    once, as the figure's words list them), every definition a name was looked up as
    (`seen`, by identity: composed, or said beside another, or read again inside itself),
    and how many parts it read."""

    by_name: dict[str, list[tuple[str, str]]]
    others: Sequence[DocumentDefinition]
    used: list[DocumentDefinition] = dataclass_field(default_factory=list)
    seen: dict[int, DocumentDefinition] = dataclass_field(default_factory=dict)
    parts: int = 0


@dataclass(frozen=True)
class Composed:
    """What the compositions of some formulas read (composed_of): every definition a name
    of them or of their parts was looked up as, to any depth, each once; and whether each
    read all it would be computed with (`whole`: none stopped at MOST_PARTS)."""

    read: tuple[DocumentDefinition, ...]
    whole: bool


def document_ids(spec: BaseModel | None) -> set[str]:
    """The documents' definitions a spec computes by id, expanded or not; of the rows of one
    class, the definition naming it."""
    from core.query.plan.held import referenced

    if spec is None:
        return set()
    return {definition_of(i) for i in referenced(spec) if i.startswith(DOCUMENT_PREFIX)}


def document_id(document: str, word: str) -> str:
    """The id of a document's definition of `word`: the same for every question saying it,
    while the document defines it."""
    key = f"{document}|{word.strip().casefold()}"
    return DOCUMENT_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:8]


def _same_record(view: KnowledgeSnapshot, tables: set[str]) -> tuple[str, dict[str, str]] | None:
    """A record split across tables, linked by a single aligned concept.

    One child can supply its own values and its parent's. With multiple children
    the identity table must also reach every child by the reverse key, with a
    complete measurement in both directions. Never choose between roles.
    """
    from core.query.group_evidence import verified_reference

    by_id = {t.id: t for t in view.tables}
    if not tables <= by_id.keys():
        return None
    edges: dict[tuple[str, str], list[JoinKnowledge]] = {}
    for edge in view.joins:
        pair = (edge.child_table, edge.parent_table)
        if pair[0] in tables and pair[1] in tables:
            edges.setdefault(pair, []).append(edge)

    def route(source: str, target: str, ref: str, key: str) -> str | None:
        candidates = edges.get((source, target), [])
        if len(candidates) != 1:
            return None
        join = candidates[0]
        child, parent = by_id[source], by_id[target]
        if (
            join.cardinality != "1:1"
            or not join.inner_safe
            or join.coverage != 1
            or join.pairs != [(ref, key)]
            or not verified_reference(view, join, parent, child)
            or not child.key_verified
            or ([ref] != child.key_columns and [ref] not in child.unique_sets)
            or [ref] in child.counted_not_unique
            or [key] in parent.counted_not_unique
            or child.latest_partition
            or parent.latest_partition
        ):
            return None
        return join.id

    choices = set()
    for concept in view.concepts:
        bindings = [b for b in concept.bindings if b.table in tables and b.aligned]
        for owner in bindings:
            if not owner.identity or not owner.identity_scope or len(owner.columns) != 1:
                continue
            members = [b for b in bindings if b.identity_scope == owner.identity_scope]
            if len(members) != len(tables) or {m.table for m in members} != tables:
                continue
            key = owner.columns[0]
            paths = {}
            root = owner.table
            for b in members:
                if b is owner:
                    continue
                if b.identity or len(b.columns) != 1 or not b.join:
                    break
                ref = b.columns[0]
                if route(b.table, owner.table, ref, key) != b.join:
                    break
                if len(tables) == 2:
                    root = b.table
                    paths[owner.table] = b.join
                elif back := route(owner.table, b.table, key, ref):
                    paths[b.table] = back
                else:
                    break
            else:
                choices.add((root, tuple(sorted(paths.items()))))
    if len(choices) != 1:
        return None
    root, routes = choices.pop()
    return root, dict(routes)


def minted(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    others: Sequence[DocumentDefinition] = (),
) -> Minted:
    """`d`'s formula as an executable definition on `snapshot` (module doc), or the reason
    it is none. `others`: the documents' definitions a name of it may be (composed)."""
    by_name, numbers = _places(snapshot)
    walk = _Walk(by_name, others)
    node, why = _tree(walk, d, ())
    if node is None:
        return Minted(None, why)
    if any(o.calculation and (o.calculation.held or {}).get("since") for o in (d, *walk.used)):
        return Minted(None, "from_a_day")
    bound: dict[str, tuple[str, str]] = {}
    for name in node.names():
        places = by_name.get(name.casefold(), [])
        if not places:
            return Minted(None, "name_unbound")
        if len(places) > 1:
            return Minted(None, "name_ambiguous")
        if places[0] not in numbers:
            return Minted(None, "not_number")
        bound[name] = places[0]
    tables = {table for table, _ in bound.values()}
    if not tables:
        return Minted(None, "no_column")
    root = next(iter(tables))
    routes: dict[str, str] = {}
    if len(tables) > 1:
        # A rule in the following clause can reuse a constant of the formula
        # ("1 - a / b, each component capped at 1"). Check the clause itself.
        sides = arithmetic_of(d.formula)
        if len(sides) != 1 or numbers_of(d.formula.partition("=")[2].partition(sides[0])[2]):
            return Minted(None, "clause_number")
        if (
            d.calculation
            or walk.used
            or d.negated
            or d.pending
            or d.equivalent
            or d.metrics
            or d.terms
            or set(d.named) != set(bound.values())
        ):
            return Minted(None, "tables_apart")
        same = _same_record(snapshot, tables)
        if same is None:
            return Minted(None, "tables_apart")
        root, routes = same
    if node.size() > EXPRESSION_NODES:
        return Minted(None, "figure_too_large")
    figure = _expression(node, bound, routes)
    if not _same_values(node, figure, bound):
        return Minted(None, "value_differs")
    return Minted(
        HeldDefinition(
            id=document_id(d.document_id, d.word),
            term=d.word,
            kind="figure",
            table=root,
            figure=figure,
            # Composed: each part's formula as written after the whole's.
            words="; ".join([d.formula, *(u.formula for u in walk.used)]),
            whole=True,
        )
    )


def composed_of(
    snapshot: KnowledgeSnapshot,
    formulas: Sequence[DocumentDefinition],
    others: Sequence[DocumentDefinition],
) -> Composed:
    """What the composition of each of `formulas` reads on `snapshot` among `others`, as
    `minted` reads it (the same walk: _tree), whether it is minted or not."""
    by_name, _ = _places(snapshot)
    read: dict[int, DocumentDefinition] = {}
    whole = True
    for d in formulas:
        walk = _Walk(by_name, others)
        _, why = _tree(walk, d, ())
        whole = whole and why != "part_limit"
        read.update(walk.seen)
    return Composed(tuple(read.values()), whole)


def _places(
    snapshot: KnowledgeSnapshot,
) -> tuple[dict[str, list[tuple[str, str]]], frozenset[tuple[str, str]]]:
    """What a formula's name may be, by name (casefolded): each column of the catalog, and
    each field of a JSON column as the column the QuerySpec path reads it as
    (json_columns.field_columns: "<column>.<field>"), by that name and by its last key
    where no column and no other field is named so; and those holding numbers."""
    by_name: dict[str, list[tuple[str, str]]] = {}
    for t in snapshot.tables:
        for c in t.columns:
            by_name.setdefault(c.name.casefold(), []).append((t.id, c.name))
    columns = set(by_name)
    numbers = set(numeric_columns(snapshot))
    leaves: dict[str, list[tuple[str, str]]] = {}
    for t in snapshot.tables:
        for name, (_, field) in field_columns(t).items():
            by_name.setdefault(name.casefold(), []).append((t.id, name))
            if field.keys:
                leaves.setdefault(field.keys[-1].casefold(), []).append((t.id, name))
            if field.reads_number:
                numbers.add((t.id, name))
    for leaf, places in leaves.items():
        if leaf not in columns and len(places) == 1:
            by_name.setdefault(leaf, []).extend(places)
    return by_name, frozenset(numbers)


def _tree(
    walk: _Walk, d: DocumentDefinition, within: tuple[str, ...]
) -> tuple[Node | None, Reason]:
    """`d`'s formula read by code, each name no column is but another definition's word
    replaced by that definition's own tree (composed), or why none; each definition a name
    is looked up as kept in `walk` (seen) before it decides anything."""
    if not d.formula:
        return None, "no_formula"
    if d.example_apart is not None:
        return None, "example_apart"
    node, why = checked(d.formula)
    if node is None:
        return None, why
    if numbers_of(d.formula) - numbers_of(" ".join(arithmetic_of(d.formula))):
        # The words after the arithmetic say a number it does not ("each component is
        # capped at 1.0"): a rule of the computation the reader does not read.
        return None, "clause_number"
    parts: dict[str, Node] = {}
    for name in node.names():
        if name.casefold() in walk.by_name:
            continue
        said = [o for o in walk.others if o.word != d.word and not o.of_another and _says(o, name)]
        walk.seen.update((id(o), o) for o in said)
        if not said:
            continue
        if len(said) > 1:
            return None, "name_ambiguous"
        if said[0].word in within:
            return None, "part_cycle"
        walk.parts += 1
        if walk.parts > MOST_PARTS:
            return None, "part_limit"
        part, why = _tree(walk, said[0], (*within, d.word))
        if part is None:
            return None, why if why.startswith("part_") else f"part_{why}"
        parts[name] = part
        if said[0] not in walk.used:
            walk.used.append(said[0])
    return (_composed(node, parts) if parts else node), ""


def _says(d: DocumentDefinition, name: str) -> bool:
    """`name` is one of the forms `d`'s word is said by (definition_choice.word_forms)."""
    from core.query.definition_choice import word_forms

    return name.strip().casefold() in {f.casefold() for f in word_forms(d.word)}


def _composed(node: Node, parts: dict[str, Node]) -> Node:
    if node.name is not None:
        return parts.get(node.name, node)
    return replace(
        node,
        sqrt=_composed(node.sqrt, parts) if node.sqrt is not None else None,
        left=_composed(node.left, parts) if node.left is not None else None,
        right=_composed(node.right, parts) if node.right is not None else None,
    )


def _expression(
    node: Node, bound: dict[str, tuple[str, str]], routes: dict[str, str]
) -> Expression:
    if node.sqrt is not None:
        return Expression(sqrt=_expression(node.sqrt, bound, routes))
    if node.number is not None:
        return Expression(number=node.number)
    if node.name is not None:
        table, column = bound[node.name]
        return Expression(
            column=ColumnRef(
                table=table, column=column, via=[routes[table]] if table in routes else []
            )
        )
    assert node.left is not None and node.right is not None and node.op is not None
    return Expression(
        op=node.op,
        left=_expression(node.left, bound, routes),
        right=_expression(node.right, bound, routes),
    )


def _value(e: Expression, values: dict[tuple[str, str], float]) -> float | None:
    if e.sqrt is not None:
        x = _value(e.sqrt, values)
        return math.sqrt(x) if x is not None and x >= 0 else None
    if e.number is not None:
        return e.number
    if e.column is not None:
        return values[(e.column.table, e.column.column)]
    assert e.left is not None and e.right is not None
    a, b = _value(e.left, values), _value(e.right, values)
    if a is None or b is None:
        return None
    if e.op == "+":
        return a + b
    if e.op == "-":
        return a - b
    if e.op == "*":
        return a * b
    return None if b == 0 else a / b


def _same_values(node: Node, figure: Expression, bound: dict[str, tuple[str, str]]) -> bool:
    """The figure minted computes the tree's value for each of a few sets of values."""
    names = node.names()
    for k in range(5):
        values = {n: 1.5 + ((i * 5 + k * 7) % 13) * 0.5 for i, n in enumerate(names)}
        by_column = {bound[n]: v for n, v in values.items()}
        if evaluate(node, values) != _value(figure, by_column):
            return False
    return True
