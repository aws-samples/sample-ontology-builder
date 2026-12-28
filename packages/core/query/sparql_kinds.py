"""The kind of value each expression of a SPARQL gives, as far as the columns it reads say,
and the expressions that are therefore an error on every row.

SPARQL gives an error, not false, to a comparison of two kinds (1 with "1", a day with a
moment), to arithmetic on anything but numbers (a moment plus thirty days) and to a
function of a value it does not take. Nothing fails: a FILTER drops every row an error
is on, and so does the FILTER of its negation; a SELECT shows no value; COALESCE and IF
hide it (COALESCE(error, 0) is 0 on every row, a SUM of IF(error, 1, 0) is 0 or empty);
|| leaves only its other side; two patterns meeting on values of two kinds meet nowhere.
Ontop proves such a pattern empty or writes NULL for it (each form below asked of it),
and the empty table or the column of one value that comes back reads like an answer.

Told by kinds alone: a column's from its type as the mapping gives it, a literal's from
its datatype, an expression's from what SPARQL 1.1 says its operator or function gives.
What is not known (a column of another type, an extension's function, a variable bound to
values of two kinds) is not an error here: it is asked as before.

Two are written as the column holds them instead, their meaning being one: true and false
written as text or as 1 and 0 beside a column of truths, and a text tagged with a
language beside untagged text (no column's text is tagged)."""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from rdflib import Literal, URIRef, Variable
from rdflib.namespace import XSD
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.term import Identifier

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.ontop_rows import mapped_tables, read_as
from core.knowledge.rdf import column_property
from core.query.sparql import _NUMERIC_TYPES, TRUTHS, _nodes, _triple_patterns, parse
from core.query.unrequired_properties import _tokens

NEVER_COMPUTED = "sparql.never_computed"

NUMBER, TEXT, TAGGED = "number", "text", "text tagged with a language"
DAY, TIME, TRUTH = "date", "dateTime", "boolean"
# A kind not known is None; a literal of any other datatype is of the kind its IRI names.
Kind = str | None

_COLUMNS = {
    **dict.fromkeys(_NUMERIC_TYPES, NUMBER),
    **dict.fromkeys(("string", "varchar", "char"), TEXT),
    "date": DAY,
    "timestamp": TIME,
    "boolean": TRUTH,
}
_LITERALS = {
    **dict.fromkeys(
        (
            XSD.integer,
            XSD.decimal,
            XSD.double,
            XSD.float,
            XSD.long,
            XSD.int,
            XSD.short,
            XSD.byte,
            XSD.nonNegativeInteger,
            XSD.positiveInteger,
            XSD.nonPositiveInteger,
            XSD.negativeInteger,
            XSD.unsignedLong,
            XSD.unsignedInt,
            XSD.unsignedShort,
            XSD.unsignedByte,
        ),
        NUMBER,
    ),
    XSD.string: TEXT,
    XSD.date: DAY,
    XSD.dateTime: TIME,
    XSD.dateTimeStamp: TIME,
    XSD.boolean: TRUTH,
}

# The kind a value is given while what it stands beside is read: its place in the text.
_AT = "urn:knoria:written:"

_ANY: dict[str, frozenset[str]] = {}
_WORDS = frozenset({TEXT, TAGGED})
_DAYS = frozenset({DAY, TIME})
# What is read as true or false (17.2.2): a number, a text and a truth.
_TESTED = frozenset({TRUTH, NUMBER, TEXT, TAGGED})
_ONE = {"arg": _WORDS}
_TWO = {"arg1": _WORDS, "arg2": _WORDS}
_FIGURE = {"arg": frozenset({NUMBER})}
# What SPARQL 1.1 (17.4) says each function takes, by the parser's names of what it is
# given (one not here takes anything), and the kind it gives.
_FUNCTIONS: dict[str, tuple[dict[str, frozenset[str]], Kind]] = {
    "STR": (_ANY, TEXT),
    "LANG": (_ANY, TEXT),
    "STRUUID": (_ANY, TEXT),
    "RAND": (_ANY, NUMBER),
    "NOW": (_ANY, TIME),
    "BOUND": (_ANY, TRUTH),
    "EXISTS": (_ANY, TRUTH),
    "NOTEXISTS": (_ANY, TRUTH),
    "sameTerm": (_ANY, TRUTH),
    "isIRI": (_ANY, TRUTH),
    "isURI": (_ANY, TRUTH),
    "isBLANK": (_ANY, TRUTH),
    "isLITERAL": (_ANY, TRUTH),
    "isNUMERIC": (_ANY, TRUTH),
    "CONCAT": (_ONE, TEXT),
    "UCASE": (_ONE, TEXT),
    "LCASE": (_ONE, TEXT),
    "ENCODE_FOR_URI": (_ONE, TEXT),
    "STRLEN": (_ONE, NUMBER),
    "SUBSTR": (
        {**_ONE, "start": frozenset({NUMBER}), "length": frozenset({NUMBER})},
        TEXT,
    ),
    "REPLACE": ({**_ONE, "pattern": _WORDS, "replacement": _WORDS}, TEXT),
    "REGEX": ({"text": _WORDS, "pattern": _WORDS}, TRUTH),
    "IF": ({"arg1": _TESTED}, None),
    "STRBEFORE": (_TWO, TEXT),
    "STRAFTER": (_TWO, TEXT),
    "CONTAINS": (_TWO, TRUTH),
    "STRSTARTS": (_TWO, TRUTH),
    "STRENDS": (_TWO, TRUTH),
    "LANGMATCHES": (_TWO, TRUTH),
    "STRLANG": ({"arg1": _WORDS, "arg2": _WORDS}, TAGGED),
    "ABS": (_FIGURE, NUMBER),
    "CEIL": (_FIGURE, NUMBER),
    "FLOOR": (_FIGURE, NUMBER),
    "ROUND": (_FIGURE, NUMBER),
    # Of a day too, as Ontop reads them; not a day's hours, which it has none of.
    **dict.fromkeys(("YEAR", "MONTH", "DAY"), ({"arg": _DAYS}, NUMBER)),
    **dict.fromkeys(("HOURS", "MINUTES", "SECONDS"), ({"arg": frozenset({TIME})}, NUMBER)),
    "TZ": ({"arg": frozenset({TIME})}, TEXT),
}
# The functions of a text and another looked for in it (17.4.3.1.2: one tagged with a
# language is not looked for in one that is not), by the parser's names of the two.
_WITHIN = {
    **dict.fromkeys(
        ("CONTAINS", "STRSTARTS", "STRENDS", "STRBEFORE", "STRAFTER"), ("arg1", "arg2")
    ),
    "REGEX": ("text", "pattern"),
}
# A cast (17.1) of a kind the target is never read from.
_CASTS = {
    NUMBER: frozenset({NUMBER, TEXT, TRUTH}),
    TRUTH: frozenset({NUMBER, TEXT, TRUTH}),
    DAY: frozenset({DAY, TIME, TEXT}),
    TIME: frozenset({DAY, TIME, TEXT}),
}
_ARITHMETIC = {"AdditiveExpression", "MultiplicativeExpression", "UnaryMinus", "UnaryPlus"}
_LOGIC = {"ConditionalAndExpression", "ConditionalOrExpression", "UnaryNot"}
# The patterns that keep every value their inner one gives.
_KEEPING = {
    "Filter",
    "Extend",
    "LeftJoin",
    "Minus",
    "ToMultiSet",
    "Distinct",
    "Reduced",
    "Slice",
    "OrderBy",
}


@dataclass(frozen=True)
class _Apart:
    """An expression that is an error on every row: what it is, in the terms the SPARQL
    writes, and the kinds that do not go together in it."""

    said: str
    kinds: tuple[Kind, Kind]

    @property
    def written(self) -> bool:
        """Whether it is of a value that may be written otherwise (as_held)."""
        return any(kind and kind.startswith(_AT) for kind in self.kinds)


def _given(node: CompValue, key: str) -> list[Any]:
    """What a node holds under `key`, none when it is not there (as an attribute: a
    node's own `get` gives the key's name back)."""
    value = getattr(node, key)
    return [] if value is None else list(value) if isinstance(value, list | tuple) else [value]


def _every(node: Any) -> Iterator[CompValue]:
    """Every node under one, an EXISTS's pattern as translated too: as parsed, which is all
    _nodes reads of it, it has lost its FILTERs."""
    for each in _nodes(node):
        yield each
        if each.name in ("Builtin_EXISTS", "Builtin_NOTEXISTS"):
            yield from _every(each.graph)


def _of_datatype(datatype: Any) -> Kind:
    return TEXT if datatype is None else _LITERALS.get(URIRef(datatype), str(datatype))


class _Kinds:
    """The kinds of a parsed SPARQL's expressions."""

    def __init__(self, snapshot: KnowledgeSnapshot, algebra: Any) -> None:
        self._nodes = list(_every(algebra))
        self._triples = [
            t for n in self._nodes if n.name in ("BGP", "TriplesBlock") for t in _triple_patterns(n)
        ]
        asked = {p for _, p, _ in self._triples}
        mapped = {t.id for t in mapped_tables(snapshot)}
        self._columns: dict[Any, Kind] = {}
        for table in snapshot.tables:
            for c in table.columns:
                at = URIRef(str(column_property(snapshot, table.id, c.name)))
                if at not in asked:
                    continue
                # An identifier read as who each row is, is read as text.
                of_who = table.id in mapped and read_as(table, c.name) != c.name
                base = re.split(r"[^a-z]", c.type.strip().lower(), maxsplit=1)[0]
                self._columns[at] = TEXT if of_who else _COLUMNS.get(base)
        # What each variable is bound to: a kind, or the expression that gives it.
        self._bound: dict[Variable, list[Any]] = defaultdict(list)
        self._reading: set[Variable] = set()
        for terms in self._triples:
            for place, term in enumerate(terms):
                if isinstance(term, Variable):
                    self._bound[term].append(self._columns.get(terms[1]) if place == 2 else None)
        for node in self._nodes:
            for variable, source in self._bindings(node):
                self._bound[variable].append(source)

    @staticmethod
    def _bindings(node: CompValue) -> Iterator[tuple[Variable, Any]]:
        if node.name in ("Extend", "Bind"):
            yield node["var"], node["expr"]
        elif node.name.startswith("Aggregate_"):
            yield node["res"], node
        elif node.name == "values":
            for row in node["res"]:
                for variable, term in row.items():
                    yield variable, term if isinstance(term, Identifier) else None  # UNDEF
        elif node.name == "InlineData":  # an EXISTS's, as parsed
            for variable in _given(node, "var"):
                yield variable, None

    def of(self, term: Any) -> Kind:
        """The kind of the values a term or an expression gives, or None: not known, not
        the same in every case, or an error itself (said where it is)."""
        if isinstance(term, Literal):
            return TAGGED if term.language else _of_datatype(term.datatype)
        if isinstance(term, Variable):
            if term in self._reading:  # a key kept under its own name: nothing more
                return ""
            self._reading.add(term)
            kind = self._alike(self._bound.get(term, [None]))
            self._reading.discard(term)
            return kind
        if not isinstance(term, CompValue) or not all(a.written for a in self._apart(term)):
            return None
        name = term.name
        if name in _ARITHMETIC:
            return NUMBER
        if name in _LOGIC or name == "RelationalExpression":
            return TRUTH
        if name == "Function":
            return _of_datatype(term["iri"]) if term["iri"].startswith(XSD) else None
        if name in ("Aggregate_Min", "Aggregate_Max", "Aggregate_Sample"):
            return self.of(term["vars"])
        if name.startswith("Aggregate_"):
            return TEXT if name == "Aggregate_GroupConcat" else NUMBER
        if name == "Builtin_COALESCE":
            return self._alike(_given(term, "arg"))
        if name == "Builtin_IF":
            return self._alike([term["arg2"], term["arg3"]])
        return _FUNCTIONS.get(name.removeprefix("Builtin_"), (_ANY, None))[1]

    def _alike(self, sources: Iterable[Any]) -> Kind:
        """The one kind the sources give, "" when all of them are the name being read."""
        kinds = {s if s is None or type(s) is str else self.of(s) for s in sources} - {""}
        return "" if not kinds else kinds.pop() if len(kinds) == 1 else None

    def _apart(self, node: CompValue) -> Iterator[_Apart]:
        """Why an expression is an error on every row, by the kinds of what it is made of
        itself (of a list of values, each no value of the other side can be)."""
        name = node.name
        if name == "RelationalExpression":
            left = self.of(node["expr"])
            for other in _given(node, "other"):
                right = self.of(other)
                if left and right and left != right:
                    said = f"{self._said(node['expr'])} {node['op']} {self._said(other)}"
                    yield _Apart(said, (left, right))
        elif name in _ARITHMETIC:
            terms = [*_given(node, "expr"), *_given(node, "other")]
            yield from self._untaken(name, terms, frozenset({NUMBER}))
        elif name in _LOGIC or name == "Filter":
            terms = [*_given(node, "expr"), *_given(node, "other")]
            yield from self._untaken(name, terms, _TESTED)
        elif name in ("Aggregate_Sum", "Aggregate_Avg"):
            yield from self._untaken(name, _given(node, "vars"), frozenset({NUMBER}))
        elif name == "Function":
            if takes := _CASTS.get(_LITERALS.get(node["iri"], "")):
                yield from self._untaken(str(node["iri"]), _given(node, "expr"), takes)
        elif name.startswith("Builtin_"):
            function = name.removeprefix("Builtin_")
            what, _ = _FUNCTIONS.get(function, (_ANY, None))
            for key, takes in what.items():
                yield from self._untaken(name, _given(node, key), takes)
            if keys := _WITHIN.get(function):
                within, sought = (node[key] for key in keys)
                kinds = (self.of(within), self.of(sought))
                if kinds[0] == TEXT and (kinds[1] == TAGGED or (kinds[1] or "").startswith(_AT)):
                    said = f"{function}({self._said(within)}, {self._said(sought)})"
                    yield _Apart(said, kinds)

    def _untaken(self, name: str, given: list[Any], takes: frozenset[str]) -> Iterator[_Apart]:
        short = re.split(r"[_#/]", name.removesuffix("Expression"))[-1]
        for term in given:
            kind = self.of(term)
            if kind and kind not in takes:
                yield _Apart(f"{short}({self._said(term)})", (kind, None))

    def _said(self, term: Any) -> str:
        """A term as the SPARQL writes it, with its kind; an expression by its kind."""
        kind = re.split(r"[#/]", self.of(term) or "?")[-1]
        if isinstance(term, Variable):
            return f"?{term} [{kind}]"
        return term.n3() if isinstance(term, Literal) else f"[{kind}]"

    def everywhere(self) -> list[_Apart]:
        """Every expression of the SPARQL that is an error on every row, wherever it is,
        and every value it asks of a column no value of the column can be."""
        found = [a for node in self._nodes for a in self._apart(node)]
        for _, p, o in self._triples:
            held, kind = self._columns.get(p), self.of(o) if isinstance(o, Literal) else None
            if held and kind and held != kind:
                found.append(_Apart(f"[{held}] = {o.n3()}", (held, kind)))
        for node in self._nodes:
            if node.name == "BGP":
                met = [(v, k, k) for v, k in self._values(node).items()]
            elif node.name == "Join":
                one, other = self._values(node["p1"]), self._values(node["p2"])
                met = [(v, one[v], other[v]) for v in one if v in other]
            else:
                continue
            found += [
                _Apart(f"?{v} [{a}] = ?{v} [{b}]", (a, b))
                for v, left, right in met
                for a in left
                for b in right
                if a != b
            ]
        return found

    def _values(self, node: CompValue) -> dict[Variable, dict[str, None]]:
        """The variables every row of a pattern has a value of, with the kinds they are
        given by its columns and its VALUES, in order; one given a kind not known is left
        out, and so is one a row may be without."""
        found: dict[Variable, dict[str, None]] = {}
        if node.name == "BGP":
            for _, p, o in _triple_patterns(node):
                if isinstance(o, Variable) and (kind := self._columns.get(p)):
                    found.setdefault(o, {})[kind] = None
        elif node.name == "values":
            for variable in {v: None for row in node["res"] for v in row}:
                kinds = [self.of(row.get(variable)) for row in node["res"]]
                if all(kinds):
                    found[variable] = dict.fromkeys(k for k in kinds if k)
        elif node.name == "Join":
            for side in ("p1", "p2"):
                for variable, given in self._values(node[side]).items():
                    found.setdefault(variable, {}).update(given)
        elif node.name in _KEEPING or node.name == "Project":
            found = self._values(node["p1"] if node.name in ("LeftJoin", "Minus") else node["p"])
            if node.name == "Project":
                found = {v: given for v, given in found.items() if v in node["PV"]}
        return found


def never_computed(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """The expressions of the SPARQL that are an error on every row, each once, in words;
    none when it cannot be read (the other checks say so)."""
    try:
        found = _Kinds(snapshot, parse(sparql).algebra).everywhere()
    except Exception:  # the parser raises several kinds
        return []
    return list(dict.fromkeys(a.said for a in found))


def as_held(snapshot: KnowledgeSnapshot, sparql: str) -> str:
    """The SPARQL with each true or false compared with a truth, written as text or as 1
    or 0, as `true` or `false`, and each text tagged with a language compared with
    untagged text without its tag. Read where each stands (what it is compared with), so
    the same text elsewhere is left; as written when there is none."""
    try:
        written = _marked(sparql)
        if not written:
            return sparql
        marked = sparql
        for at in reversed(written):
            start, end, _ = written[at]
            marked = f'{marked[:start]}"x"^^<{_AT}{at}>{marked[end:]}'
        held = sparql
        beside = {
            kind: next(k for k in apart.kinds if k != kind)
            for apart in _Kinds(snapshot, parse(marked).algebra).everywhere()
            for kind in apart.kinds
            if kind and kind.startswith(_AT)
        }
        for at in reversed(written):
            start, end, instead = written[at]
            if put := instead.get(beside.get(f"{_AT}{at}") or ""):
                held = held[:start] + put + held[end:]
        parse(held)
    except Exception:  # the parser raises several kinds; what cannot be read is kept
        return sparql
    return held


def _marked(sparql: str) -> dict[int, tuple[int, int, dict[str, str]]]:
    """The values that may be written otherwise, by their place among the text's terms:
    where each starts and ends, and what to write beside which kind."""
    tokens = _tokens(sparql) or []
    found: dict[int, tuple[int, int, dict[str, str]]] = {}
    for i, (kind, text, start, end) in enumerate(tokens):
        after = tokens[i + 1][1] if i + 1 < len(tokens) else ""
        before = tokens[i - 1][1].upper() if i else ""
        if kind == "string" and after == "@":
            found[i] = (start, tokens[i + 2][3], {TEXT: text})
            continue
        plain = kind == "string" and after != "^^"
        figure = kind == "number" and before not in ("LIMIT", "OFFSET")
        if (plain or figure) and (truth := TRUTHS.get(text.strip("\"'").lower())):
            found[i] = (start, end, {TRUTH: truth})
    return found
