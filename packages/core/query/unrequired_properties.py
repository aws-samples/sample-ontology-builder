"""A column the SPARQL reads where nothing requires a value, read under OPTIONAL.

A triple `?row <column property> ?value` in the WHERE pattern is a condition too: a row
whose column is empty has no such triple, so the row is left out, and Ontop writes `NOT
col IS NULL` for every such column. Where nothing asks that, the SQL over the table
would keep the row: the value is only shown, or a FILTER reads it only beside another
way to pass (one side of ||, COALESCE, IF's branches, BOUND, an IN list). Measured: a
list of rows matching one condition OR another lost the row whose first condition's
column was empty and whose second held (97 rows of 98).

Rewritten by code rather than told to the writer: which rows a triple leaves out is
the algebra's, read the same way every time, and no turn is spent on it (a rule in the
prompt would be one more the writer may not hold). A triple moves to OPTIONAL only when
its value is read and nothing reads it in a way that requires it: not a GROUP BY key,
an ORDER BY's, an aggregate's, another triple's (a join), a NOT EXISTS's; not a FILTER
term that fails without it (moving it would change nothing); not the row's key (never
empty); only a column of a mapped table, on a row the pattern still reads by another
triple of that table. Only the plain shape is read: one triple block (FILTERs and BINDs
around it), no subquery, UNION, MINUS or OPTIONAL of the writer's. The text is
rewritten in place and kept only when its algebra is the written one with those triples
moved, and it asks the same of each dated table's days; anything else is left as
written: what is sent today."""

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from typing import Any

from rdflib import RDF, URIRef, Variable
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.term import Identifier

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.ontop_rows import mapped_joins, mapped_tables
from core.knowledge.rdf import column_property, join_property, table_class
from core.query.sparql import _nodes, _variables, asked_periods, parse

Triple = tuple[Variable, URIRef, Variable]

# What may sit above the triple block: the solution's modifiers, its FILTERs and BINDs,
# its grouping. Anything else (a join of two patterns, a UNION, a subquery) is not read.
_CHAIN = {
    "Slice",
    "Distinct",
    "Reduced",
    "Project",
    "OrderBy",
    "Filter",
    "Extend",
    "AggregateJoin",
    "Group",
}


def made_optional(snapshot: KnowledgeSnapshot, sparql: str) -> str:
    """The SPARQL with each column triple nothing requires read under OPTIONAL, or as
    written when there is none or the rewrite cannot be shown to be only that."""
    try:
        moved = unrequired(snapshot, sparql)
        if not moved:
            return sparql
        rewritten = _rewritten(sparql, moved)
        if rewritten is None or not _only_moved(sparql, rewritten, moved):
            return sparql
        # A dated table is read on the days the SPARQL asks of it: the rewrite asks the
        # same, or it is not sent (a pin read differently changes what is read).
        if asked_periods(snapshot, rewritten) != asked_periods(snapshot, sparql):
            return sparql
    except Exception:  # the parser raises several kinds; what cannot be read is kept
        return sparql
    return rewritten


def _chain(algebra: Any) -> tuple[list[CompValue], Any]:
    """The nodes above the WHERE pattern's base, top first, and that base."""
    chain: list[CompValue] = []
    node = algebra["p"]
    while isinstance(node, CompValue) and node.name in _CHAIN:
        chain.append(node)
        node = node["p"]
    return chain, node


def _triples(algebra: Any) -> Iterator[tuple[Any, Any, Any]]:
    """Every triple pattern of the query, a FILTER's EXISTS's too."""
    for node in _nodes(algebra):
        if node.name in ("BGP", "TriplesBlock"):
            for triple in node["triples"]:
                yield tuple(triple)


def unrequired(snapshot: KnowledgeSnapshot, sparql: str) -> list[Triple]:
    """The column triples of the SPARQL's pattern nothing in it requires (see the module),
    in the pattern's order; none when its shape is not the plain one."""
    algebra = parse(sparql).algebra
    if algebra.name != "SelectQuery":
        return []
    chain, base = _chain(algebra)
    if not (isinstance(base, CompValue) and base.name == "BGP"):
        return []
    binds = {n["var"]: n["expr"] for n in chain if n.name == "Extend"}
    filters = [n["expr"] for n in chain if n.name == "Filter"]
    fixed: set[Variable] = set()
    projected: set[Variable] = set()
    for node in chain:
        if node.name == "Project":
            projected |= set(node["PV"])
        elif node.name == "OrderBy":
            fixed |= _variables(node["expr"])
        elif node.name == "Group":
            fixed |= _variables(node.get("expr") or [])
        elif node.name == "AggregateJoin":
            fixed |= _variables(node["A"])
    fixed = _through(fixed, binds)
    required = set().union(*(_dropped_without(f, binds) for f in filters))
    read = projected | _variables(filters) | _variables(list(binds.values()))
    uses = Counter(term for triple in _triples(algebra) for term in triple)

    tables = mapped_tables(snapshot)
    owner = {
        URIRef(str(column_property(snapshot, t.id, c.name))): (t.id, c.name in t.key_columns)
        for t in tables
        for c in t.columns
    }
    classes = {URIRef(str(table_class(snapshot, t.id))): t.id for t in tables}
    joins = {
        URIRef(str(join_property(snapshot, j.id))): (j.child_table, j.parent_table)
        for j in mapped_joins(snapshot)
    }
    triples = [tuple(t) for t in base["triples"]]
    moved = [
        (s, p, o)
        for s, p, o in triples
        if isinstance(s, Variable)
        and isinstance(o, Variable)
        and s != o
        and p in owner
        and not owner[p][1]
        and uses[o] == 1
        and o in read
        and o not in fixed
        and o not in required
    ]

    def anchored(kept: list, triple: Triple) -> bool:
        """Whether the pattern still reads the triple's row by a triple of its table."""
        row, table = triple[0], owner[triple[1]][0]
        for s, p, o in kept:
            if s == row and p == RDF.type and classes.get(o) == table:
                return True
            if s == row and p in owner and owner[p][0] == table:
                return True
            if p in joins and (s, joins[p][0]) == (row, table):
                return True
            if p in joins and (o, joins[p][1]) == (row, table):
                return True
        return False

    while True:
        kept = [t for t in triples if t not in moved]
        loose = [t for t in moved if not anchored(kept, t)]
        if not loose:
            return moved
        moved = [t for t in moved if t not in loose]


def _through(found: set[Variable], binds: dict[Variable, Any]) -> set[Variable]:
    """`found` and every variable a BIND of one of them reads, on and on."""
    reached, todo = set(found), list(found)
    while todo:
        for w in _variables(binds.get(todo.pop())):
            if w not in reached:
                reached.add(w)
                todo.append(w)
    return reached


def _parts(expr: CompValue) -> list[Any]:
    return [expr["expr"], *(expr.get("other") or [])]


def _dropped_without(expr: Any, binds: dict[Variable, Any]) -> set[Variable]:
    """The variables a FILTER keeps no row without: the expression is false or an error
    when one is unbound, whatever the others are."""
    if isinstance(expr, CompValue):
        if expr.name == "ConditionalAndExpression":
            return set().union(*(_dropped_without(e, binds) for e in _parts(expr)))
        if expr.name == "ConditionalOrExpression":
            return set.intersection(*(_dropped_without(e, binds) for e in _parts(expr)))
        if expr.name == "UnaryNot":
            return _erring(expr["expr"], binds, frozenset())
    return _erring(expr, binds, frozenset())


def _erring(expr: Any, binds: dict[Variable, Any], seen: frozenset) -> set[Variable]:
    """The variables an expression is an error without, whatever the others are: every
    one it reads, except beyond what passes an unbound value (||, &&, COALESCE, IF's
    branches, BOUND, EXISTS, an IN list), where only those all its sides need count."""
    if isinstance(expr, Variable):
        if expr in binds and expr not in seen:
            return {expr} | _erring(binds[expr], binds, seen | {expr})
        return {expr}
    if isinstance(expr, list | tuple):
        return set().union(*(_erring(e, binds, seen) for e in expr))
    if not isinstance(expr, CompValue):
        return set()
    name = expr.name
    if name in ("ConditionalAndExpression", "ConditionalOrExpression"):
        return set.intersection(*(_erring(e, binds, seen) for e in _parts(expr)))
    if name == "Builtin_COALESCE":
        args = expr["arg"] if isinstance(expr["arg"], list) else [expr["arg"]]
        return set.intersection(*(_erring(e, binds, seen) for e in args))
    if name == "Builtin_IF":
        return _erring(expr["arg1"], binds, seen)
    if name in ("Builtin_BOUND", "Builtin_EXISTS", "Builtin_NOTEXISTS"):
        return set()
    if name == "RelationalExpression" and expr["op"] in ("IN", "NOT IN"):
        return _erring(expr["expr"], binds, seen)
    return set().union(
        *(_erring(v, binds, seen) for k, v in expr.items() if not k.startswith("_") and k != "res")
    )


# The text, read only as far as the rewrite needs: the terms, the brackets, the keywords
# that end a triple block. An IRI is read before `<` as an operator; a FILTER's text is
# skipped by its brackets, so a misread there is caught by the algebra's comparison.
_TOKEN = re.compile(
    "|".join(
        (
            r"(?P<space>\s+|#[^\n]*)",
            r'(?P<string>"""(?:[^"\\]|\\.|"(?!""))*"""|'
            r"'''(?:[^'\\]|\\.|'(?!''))*'''|"
            r'"(?:[^"\\\n]|\\.)*"|'
            r"'(?:[^'\\\n]|\\.)*')",
            r"(?P<iri><[^<>\"{}|^`\\\x00-\x20]*>)",
            r"(?P<var>[?$]\w+)",
            r"(?P<number>[+-]?(?:\d+\.\d+|\.\d+|\d+)(?:[eE][+-]?\d+)?)",
            r"(?P<word>[A-Za-z_][\w-]*(?::(?:[\w-]|\.(?=[\w-]))*)?|:(?:[\w-]|\.(?=[\w-]))+)",
            r"(?P<other>\^\^|&&|\|\||[<>!]=|.)",
        )
    ),
    re.DOTALL,
)
_ENDS = {"FILTER", "BIND", "OPTIONAL", "MINUS", "VALUES", "SERVICE", "GRAPH", "UNION"}


def _tokens(sparql: str) -> list[tuple[str, str, int, int]] | None:
    found = []
    at = 0
    while at < len(sparql):
        m = _TOKEN.match(sparql, at)
        if m is None or m.end() == at:
            return None
        kind = m.lastgroup or "other"
        if kind != "space":
            found.append((kind, m.group(), m.start(), m.end()))
        at = m.end()
    return found


def _term(tokens: list, i: int) -> int | None:
    """The index past the term at `i` (a literal with its language or type), or None."""
    kind, text = tokens[i][0], tokens[i][1]
    if kind in ("var", "iri", "number") or (kind == "word" and text.upper() != "A"):
        return i + 1
    if kind == "string":
        if i + 1 < len(tokens) and tokens[i + 1][1] == "@" and tokens[i + 2][0] == "word":
            return i + 3
        if i + 1 < len(tokens) and tokens[i + 1][1] == "^^":
            return i + 3 if tokens[i + 2][0] in ("iri", "word") else None
        return i + 1
    return None


def _block(tokens: list, i: int) -> tuple[list[tuple[str, str, str]], int] | None:
    """The triples of the block starting at `i` as written (subject, predicate, object
    texts), and the index past it; None for what is not read (a blank node, a list)."""
    triples = []
    while True:
        end = _term(tokens, i)
        if end is None:
            return None
        subject = " ".join(t[1] for t in tokens[i:end])
        i = end
        while True:
            kind, text = tokens[i][0], tokens[i][1]
            if kind in ("var", "iri") or (kind == "word" and text == "a"):
                predicate, i = text, i + 1
            else:
                return None
            while True:
                end = _term(tokens, i)
                if end is None:
                    return None
                triples.append((subject, predicate, " ".join(t[1] for t in tokens[i:end])))
                i = end
                if tokens[i][1] != ",":
                    break
                i += 1
            if tokens[i][1] != ";":
                break
            while tokens[i][1] == ";":
                i += 1
            if tokens[i][1] in (".", "}") or tokens[i][1].upper() in _ENDS:
                break
        if tokens[i][1] == ".":
            i += 1
        if tokens[i][1] == "}" or tokens[i][1] == "{" or tokens[i][1].upper() in _ENDS:
            return triples, i
        if tokens[i][0] not in ("var", "iri", "string", "number", "word"):
            return None


def _bracketed(tokens: list, i: int) -> int | None:
    """The index past the bracketed group the element starting at `i` (FILTER, BIND)
    ends with: its words up to its first bracket, then that bracket closed."""
    i += 1
    while i < len(tokens) and tokens[i][1] not in ("(", "{"):
        if tokens[i][0] != "word":
            return None
        i += 1
    depth = 0
    while i < len(tokens):
        text = tokens[i][1]
        depth += text in ("(", "{")
        depth -= text in (")", "}")
        i += 1
        if depth == 0:
            return i
    return None


def _term_of(text: str) -> Any:
    if text[:1] in "?$":
        return Variable(text[1:])
    if text.startswith("<") and text.endswith(">"):
        return URIRef(text[1:-1])
    if text == "a":
        return RDF.type
    return None


def _rewritten(sparql: str, moved: list[Triple]) -> str | None:
    """The text with the moved triples taken out of their block and written after the
    last block, each in an OPTIONAL of its own; None when the text is not read so."""
    tokens = _tokens(sparql)
    if not tokens:
        return None
    start = next((i for i, t in enumerate(tokens) if t[1] == "{"), None)
    if start is None:
        return None
    i = start + 1
    blocks: list[tuple[int, int, list[tuple[str, str, str]]]] = []
    while i < len(tokens) and tokens[i][1] != "}":
        word = tokens[i][1].upper()
        if word in ("FILTER", "BIND"):
            end = _bracketed(tokens, i)
            if end is None:
                return None
            i = end
        elif tokens[i][1] == ".":
            i += 1
        elif word in _ENDS or tokens[i][1] == "{":
            return None
        else:
            read = _block(tokens, i)
            if read is None:
                return None
            triples, end = read
            blocks.append((tokens[i][2], tokens[end - 1][3], triples))
            i = end
    if i >= len(tokens) or not blocks:
        return None
    wanted = {(str(s), str(p), str(o)) for s, p, o in moved}

    def key(triple: tuple[str, str, str]) -> tuple[str, str, str] | None:
        terms = [_term_of(t) for t in triple]
        return None if None in terms else tuple(str(t) for t in terms)  # type: ignore[return-value]

    written = [key(t) for _, _, ts in blocks for t in ts]
    if any(written.count(w) != 1 for w in wanted):
        return None
    optional = " ".join(
        f"OPTIONAL {{ {s} {p} {o} }}"
        for _, _, ts in blocks
        for s, p, o in ts
        if key((s, p, o)) in wanted
    )
    out, at = [], 0
    for number, (begin, end, triples) in enumerate(blocks):
        out.append(sparql[at:begin])
        if any(key(t) in wanted for t in triples):
            out.append(
                " ".join(f"{s} {p} {o} ." for s, p, o in triples if key((s, p, o)) not in wanted)
            )
        else:
            out.append(sparql[begin:end])
        if number == len(blocks) - 1:
            out.append(" " + optional)
        at = end
    out.append(sparql[at:])
    return "".join(out)


def _frozen(value: Any) -> Any:
    """A node as compared: its name and its items, not the parser's own (`_vars`)."""
    if isinstance(value, CompValue):
        return (
            value.name,
            tuple((k, _frozen(v)) for k, v in value.items() if not k.startswith("_")),
        )
    if isinstance(value, Identifier):
        return (type(value).__name__, value.n3())
    if isinstance(value, dict):
        return tuple((k, _frozen(v)) for k, v in value.items())
    if isinstance(value, list | tuple):
        return tuple(_frozen(v) for v in value)
    if isinstance(value, set | frozenset):
        return tuple(sorted((_frozen(v) for v in value), key=repr))
    return value


def _without_pattern(node: CompValue) -> Any:
    return (
        node.name,
        tuple((k, _frozen(v)) for k, v in node.items() if not k.startswith("_") and k != "p"),
    )


def _only_moved(sparql: str, rewritten: str, moved: Iterable[Triple]) -> bool:
    """Whether the rewrite's algebra is the written one with the moved triples each read
    under its own OPTIONAL over the rest, and nothing else changed."""
    before, after = parse(sparql).algebra, parse(rewritten).algebra
    if _without_pattern(before) != _without_pattern(after):
        return False
    chain, base = _chain(before)
    chain_after, node = _chain(after)
    if [_without_pattern(n) for n in chain] != [_without_pattern(n) for n in chain_after]:
        return False
    optional = []
    while isinstance(node, CompValue) and node.name == "LeftJoin":
        side, condition = node["p2"], node.get("expr")
        if not (isinstance(side, CompValue) and side.name == "BGP" and len(side["triples"]) == 1):
            return False
        if not (isinstance(condition, CompValue) and condition.name == "TrueFilter"):
            return False
        optional.append(tuple(side["triples"][0]))
        node = node["p1"]
    if not (isinstance(node, CompValue) and node.name == "BGP"):
        return False
    moved = [tuple(t) for t in moved]
    kept = [tuple(t) for t in node["triples"]]
    written = [tuple(t) for t in base["triples"]]
    return sorted(optional, key=repr) == sorted(moved, key=repr) and sorted(
        kept, key=repr
    ) == sorted((t for t in written if t not in moved), key=repr)
