"""A figure a document defines by a formula, read as a stored column of a like name.

A question naming a figure a document defines as a formula over the catalog's columns
(DocumentDefinition.named: "TSS = ... of tempread, tempdev") is answered by computing
it, never by reading a stored column whose name only looks like it (BIRD-Interact full1:
"stability score" read as a stability index column, "temperature impact" as a
temperature coefficient, with no ask and no definition said). The question need not
say the figure's whole word: one saying its words in part ("stability score" of
"Temperature Stability Score") means it when the answer then reads a column named by
those same words. What is checked is structure, never a list of words:

- the definition is a document's formula whose columns are bound to the catalog, and
  the question says at least two of its word's tokens (all of a one-token form: its
  abbreviation), as linking tokenizes them;
- the answer reads a column whose name, label or synonyms say a token the question and
  the figure's word share: the like-named column read for it (never a key, the catalog's
  identifier: counted, joined or shown as the row's label, it reads no figure; nor a JSON
  column a SQL reads only the fields of: they are what it reads);
- it reads that column apart from the formula: none of the formula's columns anywhere
  (the column no term of it), or, the column a term of the formula itself ("TSS = (1 -
  TempDevCount/100) x ... x TempStabIdx"), at a place (an output, a condition) reading
  none of its other terms.

A column the person named when asked back (their reply in hand) is theirs to read. A
spec computing the figure from every column its formula is built on (one measure's
expression reading each) shows the document's figure: a column of it listed beside, as
the question asks, is that column's own value. A
column documented as that figure (its label, description or synonyms say the figure's
word or abbreviation whole, or its name/label carries every token of the word) holds it:
the stored figure is the document's, no misreading. A definition already in hand
(told_parts.in_hand: its word said whole) is checked there, by its columns.

Direct sends its SQL back once naming the definition (told_parts.repair), the SPARQL
writer likewise (application/questions/paths.py, told_parts.sparql_repair); the QuerySpec
path falls through (answer: definition.like_named_column) so a later path computes it.
"""

import re
from collections.abc import Callable, Sequence, Set
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.asked_outputs import AskedOutput
from core.query.spec import InnerQuery, QuerySpec
from core.query.told_parts import Told, Unheld, column_names_read, in_hand

# Tokens of the figure's word the question says, at least (all of a shorter form's).
_SHARED = 2


def _tokens(text: str) -> set[str]:
    from core.query.linking import tokens

    return set(tokens(text))


def _forms(d: DocumentDefinition) -> list[str]:
    from core.query.definition_choice import word_forms

    return word_forms(d.word)


def _said(question: set[str], d: DocumentDefinition) -> set[str]:
    """The tokens of the figure's word (any form) the question says, when it says enough
    of one form (_SHARED, or all of a shorter one); else none."""
    found: set[str] = set()
    for form in _forms(d):
        own = _tokens(form)
        shared = own & question
        if own and len(shared) >= min(_SHARED, len(own)):
            found |= shared
    return found


def _named_in_form(question: str, form: str) -> bool:
    """A whole abbreviation, or two ordered words of the figure asked together."""
    words = re.findall(r"[a-z0-9]+", form.casefold())
    if len(words) == 1:
        return bool(re.search(rf"(?<!\w){words[0]}(?!\w)", question, re.I))
    return any(
        re.search(rf"(?<![a-z0-9]){first}[\s_-]+{last}(?![a-z0-9])", question, re.I)
        for i, first in enumerate(words)
        for last in words[i + 1 :]
    )


def _documented(column: ColumnKnowledge, d: DocumentDefinition) -> bool:
    """Whether the column is documented as the figure: its own words say a form of the
    figure's word whole, or its name and label carry every token of the word."""
    said = " ".join(
        [column.name, column.label, column.description, column.source_description, *column.synonyms]
    ).casefold()
    for form in _forms(d):
        if re.search(rf"(?<!\w){re.escape(form.casefold())}(?!\w)", said):
            return True
    own = _tokens(f"{column.name} {column.label}")
    return any(_tokens(form) and _tokens(form) <= own for form in _forms(d))


def _named_in(column: ColumnKnowledge, text: str) -> bool:
    """Whether `text` (casefolded) names the column: its name or label, whole."""
    return any(
        re.search(rf"(?<!\w){re.escape(n.casefold())}(?!\w)", text)
        for n in (column.name, column.label)
        if n.strip()
    )


def _formulas(snapshot: KnowledgeSnapshot, held: list[Told]) -> list[DocumentDefinition]:
    """The documents' formulas bound to the catalog, none already in hand by its word."""
    definitions: list[DocumentDefinition] = getattr(snapshot, "_document_definitions", None) or []
    in_hand = {t.term.casefold() for t in held}
    return [
        d for d in definitions if d.named and d.word.strip() and d.word.casefold() not in in_hand
    ]


def _requested_attributes(question: str, outputs: Sequence[AskedOutput]) -> set[str]:
    """The English possessive noun phrases, bound to a separately declared value."""
    words = question.casefold().replace("\u2019", "'")
    claimed = [out.column.casefold() for out in outputs if out.column]
    result = set()
    for out in outputs:
        label = out.column.casefold()
        if (
            not re.fullmatch(r"[a-z]+(?: [a-z]+)*", label)
            or out.form != "value"
            or out.needs
            or claimed.count(label) != 1
        ):
            continue
        matcher = rf"(?<![a-z])([a-z]+(?:'s|s')\s+{re.escape(label)})(?![a-z])"
        phrase = re.search(matcher, words)
        if phrase and phrase[1] in out.asked.casefold().replace("\u2019", "'"):
            result.add(label)
    return result


def _direct_attributes(
    sql: str, snapshot: KnowledgeSnapshot, labels: set[str]
) -> set[tuple[str, str]]:
    """Pair an explicitly requested attribute with its bare physical projection."""
    if not labels:
        return set()
    try:
        root = sqlglot.parse_one(sql, read="trino")
    except sqlglot.errors.ParseError:
        return set()
    scope = build_scope(root)
    if not isinstance(root, exp.Select) or scope is None:
        return set()
    physical = [(f"{t.database}.{t.name}".casefold(), t.id) for t in snapshot.tables]
    reads = [c.name.casefold() for c in root.find_all(exp.Column)]
    output_names = [item.alias_or_name.casefold() for item in root.expressions]
    found = set()
    for item, name in zip(root.expressions, output_names, strict=True):
        column = item.this if isinstance(item, exp.Alias) else item
        if (
            name not in labels
            or output_names.count(name) != 1
            or not isinstance(column, exp.Column)
        ):
            continue
        table = scope.sources.get(column.table)
        if (
            not isinstance(table, exp.Table)
            or not table.db
            or reads.count(column.name.casefold()) != 1
        ):
            continue
        ids = [owner for key, owner in physical if key == f"{table.db}.{table.name}".casefold()]
        if len(ids) == 1:
            found.add((f"{ids[0]}.{column.name.casefold()}", name))
    return found


def _input_extreme(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    d: DocumentDefinition,
    shared: set[str],
) -> bool:
    """An extreme of the named input itself need not compute its grouped mean.

    Require the exact measure binding and an independently recorded input definition.
    A partial title match alone never authorizes reading a similar stored field.
    """
    if (
        len(spec.measures) != 1
        or spec.dimensions
        or spec.over
        or spec.combined
        or not d.calculation
        or not d.calculation.written_with
    ):
        return False
    measure = spec.measures[0]
    if measure.aggregation not in ("min", "max") or not measure.column:
        return False
    from core.query.calculation_review import grouping
    from core.query.definition_choice import definition_said_at, said_by_name
    from core.query.document_calculation import as_read
    from core.query.spec import Measure

    if said_by_name(snapshot, d, question) is not None:
        return False
    option = grouping(snapshot, d)
    if not option or not option[0]:
        return False
    route = option[0]
    if set(d.named) != {(route.table, route.group_key)}:
        return False
    docs = snapshot._document_definitions
    h = as_read(snapshot, d, docs)
    if not h or measure != Measure(
        table=h.table,
        column=h.measures[0].column,
        aggregation=measure.aggregation,
        label=measure.label,
        decimals=measure.decimals,
    ):
        return False
    parts = [o for o in docs if o.word in d.calculation.written_with]
    return len(parts) == 1 and any(
        shared <= _tokens(form) and definition_said_at(snapshot, form, question) is not None
        for form in _forms(parts[0])
    )


def _formula_with_key(snapshot: KnowledgeSnapshot, spec: QuerySpec, d: DocumentDefinition) -> bool:
    """A named identifier can describe whose result to show, outside the arithmetic.

    Require a current tagged calculation matching this very document, plus
    an unmodified grouping column for every additional identifier it names.
    """
    if not d.formula or not any(m.expression and m.expression.held for m in spec.measures):
        return False
    from core.query.document_held import minted
    from core.query.spec import Dimension

    h = minted(snapshot, d, snapshot._document_definitions).held
    if not h or not h.figure:
        return False
    inputs = set(h.figure.columns())
    named = set(d.named)
    if not inputs < named or not all(t == h.table for t, _ in named):
        return False
    keys = {
        c.name
        for t in snapshot.tables
        if t.id == h.table
        for c in t.columns
        if c.role == "identifier"
    }
    displayed = {
        (dim.table, dim.column)
        for dim in spec.dimensions
        if dim.column in keys
        and dim == Dimension(table=h.table, column=dim.column, label=dim.label)
    }
    return named - inputs <= displayed and any(
        m.table == h.table and m.expression == h.figure.model_copy(update={"held": h.tag()})
        for m in spec.measures
    )


def _computed_over(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, d: DocumentDefinition, like: list[ColumnKnowledge]
) -> bool:
    """A document's exact row formula, written over the inputs of a grouped result.

    Resolve only plain group keys and values selected by first/last. Requiring the
    same keys outside preserves the inner grain. A count, sum or label of a column
    is not that column, even when the positional alias has the right name.
    """
    inner = spec.over
    if inner is None or not inner.dimensions or spec.combined:
        return False
    from core.query.document_held import document_id
    from core.query.held import shown
    from core.query.spec import ColumnRef, Dimension, Expression, Measure

    h = shown(snapshot).get(d.word.strip().casefold())
    if h is None or h.id != document_id(d.document_id, d.word) or h.figure is None:
        return False
    inputs = set(h.figure.columns())
    if inputs != set(d.named):
        return False
    available = {id(c) for t in snapshot.tables for c in t.columns if (t.id, c.name) in inputs}
    if any(id(c) not in available for c in like):
        return False
    sources: dict[str, ColumnRef] = {}
    for i, dim in enumerate(inner.dimensions):
        if (
            not dim.table
            or not dim.column
            or dim != Dimension(table=dim.table, column=dim.column, label=dim.label)
        ):
            return False
        sources[f"d{i}"] = ColumnRef(table=dim.table, column=dim.column)
    if {dim.column for dim in spec.dimensions} != set(sources) or any(
        dim != Dimension(table="over", column=dim.column, label=dim.label)
        for dim in spec.dimensions
    ):
        return False
    for i, measure in enumerate(inner.measures):
        if (
            measure.table
            and measure.column
            and measure.by
            and measure.aggregation in ("first", "last")
            and measure
            == Measure(
                table=measure.table,
                column=measure.column,
                label=measure.label,
                aggregation=measure.aggregation,
                by=measure.by,
            )
        ):
            sources[f"m{i}"] = ColumnRef(table=measure.table, column=measure.column)

    def original(e: Expression) -> Expression:
        if (col := e.column) and col.table == "over" and not col.via and col.column in sources:
            return e.model_copy(update={"column": sources[col.column]})
        made: dict[str, Any] = {
            field: original(child)
            for field in ("left", "right", "sqrt")
            if (child := getattr(e, field)) is not None
        }
        if e.rounded is not None:
            made["rounded"] = e.rounded.model_copy(update={"of": original(e.rounded.of)})
        if e.applied is not None:
            made["applied"] = e.applied.of_each(original)
        return e.model_copy(update=made)

    return any(
        m.table == "over"
        and m.aggregation in ("min", "max")
        and m.expression is not None
        and all(t == "over" and c in sources for t, c in m.expression.columns())
        and original(m.expression) == h.figure
        for m in spec.measures
    )


def _misread(
    snapshot: KnowledgeSnapshot,
    question: str,
    read: list[ColumnKnowledge],
    held: list[Told],
    apart: Callable[[str, set[str]], bool],
    attributes: set[tuple[str, str]],
    spec: QuerySpec | None = None,
) -> list[Unheld]:
    """`apart(column, own)`: whether the answer reads the like-named `column` apart from
    the formula's `own` columns (casefolded names), not as a term of it."""
    asked = _tokens(question)
    # What the person answered when asked back: a column they name is theirs to read.
    replied = " ".join(t.words for t in in_hand(snapshot, documents=False)).casefold()
    # A unique physical field directly displayed under the requested attribute
    # name can satisfy that output. Ambiguous physical labels cannot certify it.
    attributes_by_id = dict(attributes)
    labeled = (
        {
            id(c): label
            for t in snapshot.tables
            for c in t.columns
            if c.role in {"attribute", "dimension", "code"}
            and c.type.casefold().startswith(("string", "varchar", "char"))
            and (label := attributes_by_id.get(f"{t.id}.{c.name.casefold()}"))
            and (
                label in {name.casefold() for name in (c.name, c.label, *c.synonyms)}
                or label in c.label.casefold().split()
            )
        }
        if attributes
        else {}
    )
    found: list[Unheld] = []
    for d in _formulas(snapshot, held):
        said = _said(asked, d)
        if not said:
            continue
        own = {column.casefold() for _, column in d.named}
        like = [
            c
            for c in read
            if _tokens(" ".join([c.name, c.label, *c.synonyms])) & said
            and not (
                d.word.isascii()
                and id(c) in labeled
                and _tokens(labeled[id(c)]) <= said
                and not any(_named_in_form(question, f) for f in _forms(d))
            )
            and not _documented(c, d)
            and not _named_in(c, replied)
            and apart(c.name.casefold(), own)
        ]
        if (
            like
            and spec is not None
            and (
                _input_extreme(snapshot, question, spec, d, said)
                or _formula_with_key(snapshot, spec, d)
                or _computed_over(snapshot, spec, d, like)
            )
        ):
            continue
        if like:
            columns = ", ".join(dict.fromkeys(column for _, column in d.named))
            words = " ".join(d.meaning.split())
            found.append(Unheld("formula", d.word, words, missing=like[0].name, why=columns))
    return found


# What a column is read within, as one figure or condition: an output, a condition of a
# WHERE/HAVING/JOIN (each side of an AND/OR its own), a grouping or an ordering key.
_UNITS = (exp.Select, exp.Where, exp.Having, exp.Join, exp.Group, exp.Order, exp.Connector)


def _units(sql: str, column: str) -> list[set[str]]:
    """The columns each place `sql` reads `column` at reads with it (_UNITS): one place
    reading it alone ({column}) shows the stored value, no term of a formula."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return []
    found = []
    for node in tree.find_all(exp.Column):
        if node.name.casefold() != column:
            continue
        unit: exp.Expr = node
        while unit.parent is not None and not isinstance(unit.parent, _UNITS):
            unit = unit.parent
        found.append({c.name.casefold() for c in unit.find_all(exp.Column) if c.name})
    return found


def _containers(sql: str) -> set[str]:
    """The columns `sql` reads only the fields of (each time under a JSON path), their
    names casefolded: what holds the values it reads, no value itself."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return set()
    whole: set[str] = set()
    fields: set[str] = set()
    for column in tree.find_all(exp.Column):
        held = isinstance(column.parent, (exp.JSONExtract, exp.JSONExtractScalar))
        (fields if held and column.arg_key == "this" else whole).add(column.name.casefold())
    return fields - whole


def _columns(
    snapshot: KnowledgeSnapshot, names: Set[str], tables: Set[str] | None
) -> list[ColumnKnowledge]:
    """The catalog's columns of these names, of these tables (their names or ids) when
    given."""
    return [
        c
        for t in snapshot.tables
        if tables is None or t.name.casefold() in tables or t.id.casefold() in tables
        for c in t.columns
        if c.name.casefold() in names
    ]


def sql_misread(
    snapshot: KnowledgeSnapshot,
    question: str,
    sql: str,
    held: list[Told],
    outputs: Sequence[AskedOutput] = (),
) -> list[Unheld]:
    """The documents' formulas the question names that `sql` reads as a like-named column
    (module docstring). `held`: the definitions in hand, checked by told_parts."""
    if not question.strip() or not sql.strip():
        return []
    names, tables = column_names_read(sql)
    if not names:
        return []

    def apart(column: str, own: set[str]) -> bool:
        others = own - {column}
        if column not in own:
            # A column of no term of the formula: read apart when none of its terms is.
            return not others & names
        # A term of the formula itself (TSS of tempstabidx and two more): read apart where
        # it is read with none of the others.
        return bool(others) and any(not others & unit for unit in _units(sql, column))

    # A key reads no figure, as in a spec's (spec_misread); nor does a JSON column its
    # fields are read of. Each stays among `names`, the columns `apart` finds read.
    containers = _containers(sql)
    figures = [
        c
        for c in _columns(snapshot, names, tables or None)
        if c.role != "identifier" and c.name.casefold() not in containers
    ]
    return _misread(
        snapshot,
        question,
        figures,
        held,
        apart,
        _direct_attributes(sql, snapshot, _requested_attributes(question, outputs)),
    )


def spec_misread(snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec) -> list[Unheld]:
    """The documents' formulas the question names that the spec's figures read as a
    like-named column: its measures' columns, its metrics' and its dimensions' (a figure
    shown per row), its own and inner, a key among them none (module docstring)."""
    if not spec.answerable or not question.strip():
        return []
    queries: list[QuerySpec | InnerQuery] = [spec, *([spec.over] if spec.over else [])]
    measures = [m for q in queries for m in q.measures]
    metrics = {m.id: m for m in snapshot.metrics}
    pairs = {(m.table, m.column) for m in measures if m.table and m.column}
    pairs |= {(d.table, d.column) for q in queries for d in q.dimensions if d.column}
    for m in measures:
        if m.metric and (k := metrics.get(m.metric)) is not None and k.target_column:
            pairs.add((k.table, k.target_column))
    by_id = {t.id: t for t in snapshot.tables}
    read = [
        c
        for table, column in pairs
        if (t := by_id.get(table)) is not None
        for c in t.columns
        if c.name == column
    ]
    if not read:
        return []
    names = {c.name.casefold() for c in read}
    # A figure the spec computes from every column a formula is built on (one measure's
    # expression reading each) is the document's: a column of it shown beside, as the
    # question asks it shown, is that column's own value (BIRD-Interact gaming_5: BER
    # computed by its formula, each device's battery hours and power draw listed with it).
    computed = [
        {column.casefold() for _, column in m.expression.columns()}
        for m in measures
        if m.expression is not None
    ]

    def apart(column: str, own: set[str]) -> bool:
        if any(own <= read_in for read_in in computed):
            return False
        # A spec's figure reads one column: a term of the formula alone is no formula.
        others = own - {column}
        return bool(others) if column in own else not others & names

    # A key (the catalog's identifier) reads no figure: counted, it counts the records;
    # shown, it labels the row. Its name or label may say the figure's words (BIRD-Interact
    # cross_db_2: a count of vendortrace, "Vendor trace ID", for "vendor risk level") with
    # no stored figure read in place of the formula, so it is no like-named column; it stays
    # among `names`, the columns `apart` finds read.
    figures = [c for c in read if c.role != "identifier"]
    labels = _requested_attributes(question, spec.outputs)
    attributes = {
        (f"{dim.table}.{dim.column.casefold()}", dim.label.casefold())
        for dim in spec.dimensions
        if dim.label.casefold() in labels
        and dim.table in by_id
        and dim.column
        and not dim.model_dump(exclude_defaults=True, exclude={"table", "column", "label"})
    }
    found = _misread(snapshot, question, figures, [], apart, attributes, spec)
    if not found:
        return []
    from core.query.definition_choice import asked_about

    # Which of a metric and its document's definition is meant is asked, not refused.
    asked = asked_about(snapshot, spec, question)
    return [x for x in found if not asked(x.term)]
