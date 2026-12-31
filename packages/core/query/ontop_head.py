"""The columns an Ontop answer shows: the SPARQL's projected variables, read from the head
of Ontop's reformulation (sparql.native_head), not the native SQL's columns by position.

The head says how each variable is made from the native SQL's columns:

    ans1(item_type, total_amount, share)
    CONSTRUCT [item_type, total_amount, share] [item_type/RDF(item_type1m98,xsd:string),
        total_amount/RDF(DOUBLE PRECISIONToVARCHAR(sum2),xsd:double),
        share/RDF(v3,IF_ELSE_NULL(AND4(IS_NOT_NULL(v2), ...),xsd:double))]
       NATIVE [item_type1m98, sum2, sum3, v0, v2, v3]

A variable is an RDF term of a value and a datatype: its value where the datatype is
not NULL, else unbound (a NULL). Here share's value is v3, kept only where its condition
holds. The native columns that only decide that, sum3, v0 and v2, are not the answer's.
Shown by position they came back as six columns, a sum twice, a grand total, a 0, the share.
About one stored answered run in nine had more native columns than projected variables.

projected() writes that as SQL over the native SQL, one column per variable, named as the
SPARQL names it:

    SELECT CASE WHEN <its datatype is not NULL> THEN <its value> END AS "share" ...

A cast of the term to text (BIGINTToVARCHAR) is how Ontop writes an RDF literal. It is
left out, so the value keeps the native column's type; another cast is kept. A text written
out beside it is one too ("0"^^VARCHAR where a sum is none: COALESCE(?total, 0)). It is a
number where the datatype says each value is one, and there every value is given as a number;
where it says another (a number on one row, a word on another) every value is given as a
text. A CASE or a COALESCE of a number and a text is refused before it runs.

A value is made of one native column or of several (a text joined of a name and a count,
the first of two that is there), as the head says. A variable whose value is a constant
(players_2plus/"0"^^xsd:integer: Ontop proved it) is not shown from the native SQL:
projected() raises Unread, as it does for a function not read here, and the path passes
the question on (PROJECTION_UNREAD). The native columns are not shown by position then. A
constant is rare in stored runs and matched no gold.
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import reduce
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.query.column_schema import ColumnRole, ColumnSchema, unknown_schema
from core.query.exact_numbers import DECIMAL, DOUBLE, NumberKinds, kind_of_type
from core.query.number_texts import digits, is_text, number
from core.query.truth_tests import one_value

# The code a path refusal is counted by: the head makes a variable this module does not
# show (a constant, several columns, a form not read).
PROJECTION_UNREAD = "ontop.projection_unread"

_ANSWER = re.compile(r"ans\d+\((.*)\)$")
# A cast between SQL types: DECIMAL(38, 18)ToVARCHAR, DOUBLE PRECISIONToBIGINT.
_CAST = re.compile(r"^([A-Z][A-Z0-9 ,()]*)To([A-Z][A-Z0-9 ,()]*)$")
_TYPED = re.compile(r"^RDF_TYPE\{(.*)\}$")  # RDF_TYPE{2=xsd:string}(v3): a type by a code
_CONSTANT = re.compile(r'^"(.*)"\^\^(.+)$', re.S)
_NUMBERS = ("BIGINT", "INTEGER", "INT", "DOUBLE", "DECIMAL", "REAL", "FLOAT", "NUMERIC")
# The datatypes whose every value is a number, and those whose every value is a whole one.
_WHOLE_TYPES = frozenset(
    f"xsd:{name}" for name in ("integer", "long", "int", "short", "byte", "nonNegativeInteger")
)
_NUMBER_TYPES = _WHOLE_TYPES | {"xsd:decimal", "xsd:double", "xsd:float"}
_SQL = "ontop"  # the native SQL's alias in the query over it


class Unread(ValueError):
    """A term of the head this module does not read."""


@dataclass(frozen=True)
class Term:
    """A function applied to its arguments, or a leaf: a column, a constant, a type."""

    name: str
    args: tuple[Term, ...] = ()
    leaf: bool = False


@dataclass(frozen=True)
class Head:
    variables: tuple[str, ...]
    terms: dict[str, Term]  # a variable's RDF term; none: the native column of its name
    native: tuple[str, ...]
    # The native columns known to be numbers in what runs, each by its kind (NumberKinds: a
    # text of Ontop's may be one there, knowledge/ontop_rows.py expand), and those known to be
    # texts.
    numbers: Mapping[str, str] = field(default_factory=dict)
    texts: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ProjectedResult:
    """The very projection that generated SQL, with its parallel output roles."""

    query: exp.Select
    columns: tuple[str, ...]
    schema: ColumnSchema
    invalid_reason: str = ""


def parse(head: str) -> Head:
    """The head's answer variables, their terms and the native columns (Unread if its
    form is not one this module reads)."""
    lines = [line.strip() for line in head.splitlines() if line.strip()]
    answer = _ANSWER.match(lines[0]) if lines else None
    constructs = [line for line in lines if line.startswith("CONSTRUCT ")]
    natives = [line for line in lines if line.startswith("NATIVE ")]
    if not answer or len(constructs) != 1 or len(natives) != 1:
        raise Unread("the head is not one CONSTRUCT over one NATIVE")
    variables = tuple(_split(answer.group(1)))
    if not variables:
        raise Unread("the head projects no variable")
    native = tuple(_split(_bracketed(natives[0].removeprefix("NATIVE ").strip())))
    body = constructs[0].removeprefix("CONSTRUCT ").strip()
    end = body.find("]")
    if not body.startswith("[") or end < 0:
        raise Unread("the CONSTRUCT names no [variables]")
    rest = body[end + 1 :].strip()
    terms = {}
    for item in _split(_bracketed(rest)) if rest else []:
        variable, _, term = item.partition("/")
        terms[variable.strip()] = _term(term.strip())
    return Head(variables=variables, terms=terms, native=native)


def projected(
    head: str, native_sql: str, columns: Mapping[str, Mapping[str, str]] | None = None
) -> exp.Select:
    """The SQL whose columns are the SPARQL's variables, over Ontop's native SQL (Unread
    when the head makes a variable or an explicit order it cannot preserve). `columns`: the
    tables' columns and their types (exact_numbers.column_types)."""
    return _project(parse(head), native_sql, columns or {})


def projected_with_schema(
    head: str,
    native_sql: str,
    outputs: Sequence[tuple[str, Literal["dimension", "measure", "unknown"]]] | None,
    columns: Mapping[str, Mapping[str, str]] | None = None,
) -> ProjectedResult:
    """Bind the shared SPARQL roles while constructing the actual head projection.

    A failed role contract never changes the SQL. It yields unknown metadata and
    an invalid reason, not an excuse to exclude a supported query from coverage.
    """
    read = parse(head)
    query = _project(read, native_sql, columns or {})
    if outputs is None:
        return ProjectedResult(query, read.variables, unknown_schema(len(read.variables)))
    if (
        tuple(name for name, _ in outputs) != read.variables
        or len(set(read.variables)) != len(read.variables)
        or tuple(item.alias_or_name for item in query.expressions) != read.variables
    ):
        return ProjectedResult(
            query,
            read.variables,
            unknown_schema(len(read.variables)),
            "projection_roles_mismatch",
        )
    schema = ColumnSchema(columns=tuple(ColumnRole(role=role) for _, role in outputs))
    return ProjectedResult(query, read.variables, schema)


def _project(read: Head, native_sql: str, columns: Mapping[str, Mapping[str, str]]) -> exp.Select:
    inner = sqlglot.parse_one(native_sql, dialect="trino")
    read = _with_types(read, inner, columns)
    made = [exp.alias_(_variable(read, v), v, quoted=True) for v in read.variables]
    # Before the wrapper is made: a sort key the native query does not give is given.
    order = _order(read, inner)
    shown = exp.select(*made).from_(
        exp.Subquery(this=inner, alias=exp.TableAlias(this=exp.to_identifier(_SQL)))
    )
    # Trino need not preserve an inner ORDER BY when the display cap is added to
    # this wrapper. Repeat that order over the exposed native values; keep any
    # native LIMIT/OFFSET, DISTINCT and grouping exactly where they were.
    if order is not None:
        shown.set("order", order)
    return shown


def _with_types(read: Head, native: exp.Expr, columns: Mapping[str, Mapping[str, str]]) -> Head:
    """The head with its native columns told apart: those known to be numbers and to be texts."""
    query = native.unnest()
    if not isinstance(query, exp.Select):
        return read
    try:
        kinds = NumberKinds(native, columns)
        given = {item.alias_or_name: item.unalias() for item in query.selects}
        numbers = {n: kind for n, x in given.items() if (kind := kinds.kind(x)) is not None}
        texts = frozenset(n for n, x in given.items() if n not in numbers and is_text(x, kinds))
    except SqlglotError, KeyError, ValueError:
        return read
    return replace(read, numbers=numbers, texts=texts)


# These functions can be applied to an exposed value without changing which
# value the native query sorted. Unknown/volatile functions are not recomputed.
_ORDER_FUNCTIONS = frozenset(
    {
        "ABS",
        "CASE",
        "CAST",
        "CEIL",
        "COALESCE",
        "CONCAT",
        "DATE_TRUNC",
        "EXTRACT",
        "FLOOR",
        "IF",
        "LOWER",
        "NULLIF",
        "ROUND",
        "SUBSTRING",
        "TIMESTAMP_TRUNC",
        "TRIM",
        "TRY_CAST",
        "UPPER",
    }
)


def _order(read: Head, native: exp.Expr) -> exp.Order | None:
    query = native.unnest()
    order = query.args.get("order")
    if not isinstance(order, exp.Order):
        return None
    if not isinstance(query, exp.Query):
        raise Unread("ORDER BY is not on one native query")
    outputs = query.selects
    names = {name.lower(): name for name in read.native}
    if len(names) != len(read.native):
        raise Unread("ORDER BY has duplicate native column names")

    def exposed(name: str) -> exp.Column:
        if name.lower() not in names:
            raise Unread("ORDER BY reads a column the native query does not expose")
        return _column(names[name.lower()])

    def projected_name(item: exp.Expr) -> str:
        name = item.alias_or_name
        if not name or name == "*":
            raise Unread("ORDER BY position has no named native column")
        if sum(other.alias_or_name.lower() == name.lower() for other in outputs) != 1:
            raise Unread("ORDER BY refers to an ambiguous native output")
        return name

    def lift(node: exp.Expr) -> exp.Expr:
        if isinstance(node, exp.Query | exp.Window):
            raise Unread("ORDER BY contains an unexposed subquery or window")
        if (
            isinstance(node, exp.Func)
            and not isinstance(node, exp.AggFunc)
            and node.sql_name() not in _ORDER_FUNCTIONS
        ):
            raise Unread("ORDER BY uses a function that cannot be recomputed over native outputs")
        # ORDER BY resolves a bare output name before a source column of that name.
        if isinstance(node, exp.Column) and not node.table and node.name.lower() in names:
            return exposed(node.name)
        if isinstance(query, exp.Select) and not isinstance(node, exp.Literal):
            for item in outputs:
                value = item.this if isinstance(item, exp.Alias) else item
                if node == value:
                    return exposed(projected_name(item))
        if isinstance(node, exp.Column | exp.AggFunc | exp.Star):
            raise Unread("ORDER BY cannot be read from exposed native columns")
        return node

    def beside(value: exp.Expr, unread: Unread) -> exp.Column:
        """A sort key no native column gives (a sum beside another, a square root) as one
        more of them, which the wrapper sorts by and does not show: computed by the native
        query, once, over the rows it sorts. Not beside a DISTINCT, whose rows it would
        part, and not a value that is another each time it is computed."""
        if (
            not isinstance(query, exp.Select)
            or query.args.get("distinct")
            or value.find(exp.Query, exp.Window, exp.Rand, exp.Randn, exp.Uuid)
        ):
            raise unread

        def written(node: exp.Expr) -> exp.Expr:
            # A SELECT does not read its own names, which an ORDER BY does.
            if isinstance(node, exp.Column) and not node.table:
                for item in outputs:
                    if isinstance(item, exp.Alias) and item.alias.lower() == node.name.lower():
                        named: exp.Expr = item.this
                        return named.copy()
            return node

        name = f"knoria_order_{len(query.selects)}"
        query.append("expressions", exp.alias_(value.copy().transform(written), name, quoted=True))
        return _column(name)

    keys = []
    for key in order.expressions:
        if not isinstance(key, exp.Ordered):
            raise Unread("ORDER BY has no readable sort key")
        value = key.this
        if isinstance(value, exp.Literal) and value.is_int:
            position = int(value.this)
            if not 1 <= position <= len(outputs) or any(item.is_star for item in outputs):
                raise Unread("ORDER BY position is outside known native outputs")
            lifted = exposed(projected_name(outputs[position - 1]))
        else:
            try:
                lifted = value.transform(lift)
            except Unread as unread:
                lifted = beside(value, unread)
        kept = key.copy()
        kept.set("this", lifted)
        keys.append(kept)
    kept_order = order.copy()
    kept_order.set("expressions", keys)
    return kept_order


def _variable(read: Head, variable: str) -> exp.Expr:
    term = read.terms.get(variable)
    if term is None:
        if variable not in read.native:
            raise Unread(f"{variable}: neither a term nor a native column")
        return _column(variable)
    if term.leaf:
        # A constant bound to the variable (players_2plus/"0"^^xsd:integer): Ontop proved
        # its value from the mapping, not read from the rows.
        raise Unread(f"{variable}: a constant")
    if term.name != "RDF" or len(term.args) != 2:
        raise Unread(f"{variable}: not an RDF term")
    value, datatype = term.args
    if not _columns(value, read):
        raise Unread(f"{variable}: its value reads 0 native columns")
    types = _types(datatype)
    if types and types <= _NUMBER_TYPES:
        shown = _number(value, read, "BIGINT" if types <= _WHOLE_TYPES else "DOUBLE")
    else:
        shown = _value(value, read)
    present = _present(datatype, read)
    if present is None:
        return shown
    return exp.Case(ifs=[exp.If(this=present, true=shown)])


def _value(term: Term, read: Head) -> exp.Expr:
    """A term's value, its casts to text left out (the native column's type kept)."""
    if term.leaf:
        found = _CONSTANT.match(term.name)
        if found:
            return _constant(found.group(1), found.group(2))
        if term.name == "NULL":
            return exp.Null()
        if term.name in read.native:
            return _column(term.name)
        raise Unread(f"a leaf neither constant nor native: {term.name}")
    a = term.args
    cast = _CAST.match(term.name)
    if cast and len(a) == 1:
        # To text it is how Ontop writes an RDF literal: left out, the value keeps its
        # type. Any other is a cast of the value (a double to BIGINT drops its fraction).
        to = cast.group(2).strip()
        if to == "VARCHAR":
            return _value(a[0], read)
        # A text read as a number writes one, whichever of its values it is.
        text = cast.group(1).startswith("VARCHAR") and kind_of_type(to) is not None
        inner = _number(a[0], read, "") if text else _value(a[0], read)
        return exp.cast(inner, exp.DataType.build(to, dialect="trino"))
    if re.fullmatch(r"COALESCE\d+", term.name) and a:
        ones = _alike(a, read)
        return exp.Coalesce(this=ones[0], expressions=ones[1:])
    if re.fullmatch(r"\|\|\d+", term.name) and a:
        joined = reduce(
            lambda left, right: exp.DPipe(this=left, expression=right), (_text(x, read) for x in a)
        )
        return exp.Paren(this=joined)
    if term.name == "IF_THEN_ELSE" and len(a) == 3:
        yes, no = _alike(a[1:], read)
        return exp.Case(ifs=[exp.If(this=_condition(a[0], read), true=yes)], default=no)
    return _condition(term, read)


def _number(term: Term, read: Head, to: str) -> exp.Expr:
    """The number a term writes, each value it may be a number's text: its casts to text left
    out, a text written out as the number it writes, and a native column known to be a text cast
    to `to` ("": left as it is)."""
    a = term.args
    if term.leaf:
        found = _CONSTANT.match(term.name)
        if found:
            written = number(found.group(1))
            if written is None:
                raise Unread(f"a number written otherwise: {term.name}")
            return written
        if term.name in read.texts and to:
            return exp.cast(_column(term.name), exp.DataType.build(to, dialect="trino"))
        return _value(term, read)
    if re.fullmatch(r"COALESCE\d+", term.name) and a:
        ones = [_number(x, read, to) for x in a]
        return exp.Coalesce(this=ones[0], expressions=ones[1:])
    if term.name == "IF_THEN_ELSE" and len(a) == 3:
        return exp.Case(
            ifs=[exp.If(this=_condition(a[0], read), true=_number(a[1], read, to))],
            default=_number(a[2], read, to),
        )
    return _value(term, read)


def _alike(terms: Sequence[Term], read: Head) -> list[exp.Expr]:
    """Values one of which is given, or which are compared, of one type: each its own, or each
    as a text where Ontop gives them as texts and, their casts left out, not all would be of
    one type (a number and a word)."""
    ones = [one for term in terms for one in _ones(term)]
    texts = any(_as_text(one) for one in ones)
    said = {_kind_without_cast(one, read) for one in ones} - {""} if texts else set()
    return [_text(t, read) if len(said) > 1 else _value(t, read) for t in terms]


def _ones(term: Term) -> list[Term]:
    """The values a term gives one of (a COALESCE, an IF), itself where it is no choice."""
    a = term.args
    if not term.leaf and re.fullmatch(r"COALESCE\d+", term.name):
        return [one for x in a for one in _ones(x)]
    if term.name == "IF_THEN_ELSE" and len(a) == 3:
        return [*_ones(a[1]), *_ones(a[2])]
    return [term]


def _as_text(term: Term) -> bool:
    """Whether Ontop says a value is a text: a cast to one, or one written out. (A column's own
    type it does not say.)"""
    if term.leaf:
        found = _CONSTANT.match(term.name)
        return found is not None and found.group(2).strip() == "VARCHAR"
    cast = _CAST.match(term.name)
    return cast is not None and cast.group(2).strip() == "VARCHAR"


def _kind_without_cast(term: Term, read: Head) -> str:
    """What a value given as a text is with its cast left out: "number", "text", "DATE" …; ""
    for NULL. A column beside such a text is one, unless it is known to be a number."""
    if term.leaf:
        found = _CONSTANT.match(term.name)
        if found is None:
            return "" if term.name == "NULL" else "number" if term.name in read.numbers else "text"
        kind = found.group(2).strip()
    else:
        cast = _CAST.match(term.name)
        kind = cast.group(1).strip() if cast and cast.group(2).strip() == "VARCHAR" else "VARCHAR"
    if any(kind.startswith(n) for n in _NUMBERS):
        return "number"
    return "text" if "CHAR" in kind else kind


# What a cast writes as SPARQL's STR does. A moment is not (the warehouse writes a space
# where SPARQL writes a T), nor is a truth, which the head names otherwise.
_WRITTEN_ALIKE = re.compile(
    r"^(BIGINT|INTEGER|SMALLINT|TINYINT|DOUBLE|DECIMAL|REAL|DATE|VARCHAR|CHAR)"
)


def _text(term: Term, read: Head) -> exp.Expr:
    """A value where a text is meant (a part of a joined one, one beside a text): its casts to
    text are written there, a number being no text (`_value` leaves them out, for the value
    itself), and a number is written in digits (number_texts.digits)."""
    a = term.args
    if term.leaf:
        found = _CONSTANT.match(term.name)
        if found:
            return exp.Literal.string(found.group(1))
        shown, kind = _value(term, read), read.numbers.get(term.name)
        return shown if kind is None else digits(shown, kind)
    cast = _CAST.match(term.name)
    if cast and len(a) == 1 and cast.group(2).strip() == "VARCHAR":
        if not _WRITTEN_ALIKE.match(cast.group(1)):
            raise Unread(f"a value written as text otherwise than SPARQL does: {term.name}")
        kind = kind_of_type(cast.group(1))
        if kind == DECIMAL and DOUBLE in {read.numbers.get(one.name) for one in _ones(a[0])}:
            kind = DOUBLE  # Ontop's decimal, a DOUBLE in what runs
        return digits(_value(a[0], read), kind)
    if not term.leaf and re.fullmatch(r"COALESCE\d+", term.name) and a:
        return exp.Coalesce(this=_text(a[0], read), expressions=[_text(x, read) for x in a[1:]])
    if term.name == "IF_THEN_ELSE" and len(a) == 3:
        return exp.Case(
            ifs=[exp.If(this=_condition(a[0], read), true=_text(a[1], read))],
            default=_text(a[2], read),
        )
    return _value(term, read)


# Two values compared as numbers, as texts, and as values of one type it does not say.
_COMPARED: dict[str, type[exp.Expression]] = {
    "NUM_GT": exp.GT,
    "NUM_GTE": exp.GTE,
    "NUM_LT": exp.LT,
    "NUM_LTE": exp.LTE,
    "NUM_NON_STRICT_EQ": exp.EQ,
    "STR_NON_STRICT_EQ": exp.EQ,
    "STRICT_EQ2": exp.EQ,
}


def _condition(term: Term, read: Head) -> exp.Expr:
    """A boolean term as SQL."""
    a, name = term.args, term.name
    if term.leaf:
        found = _CONSTANT.match(name)
        if found and found.group(2).strip().upper() == "BOOLEAN":
            return exp.true() if found.group(1).lower() == "true" else exp.false()
        return _value(term, read)
    if name == "IS_NOT_NULL" and len(a) == 1:
        return exp.Not(this=exp.Is(this=one_value(_value(a[0], read)), expression=exp.Null()))
    if name == "IS_TRUE" and len(a) == 1:
        # A true/false column read as a condition: Ontop writes the column as it is, unknown
        # where it has no value (not SQL's IS TRUE, which is false there).
        return _condition(a[0], read)
    if name == "NOT" and len(a) == 1:
        return exp.Not(this=exp.Paren(this=_condition(a[0], read)))
    if re.fullmatch(r"AND\d+", name) and a:
        return exp.Paren(this=exp.and_(*(_condition(x, read) for x in a)))
    if re.fullmatch(r"OR\d+", name) and a:
        return exp.Paren(this=exp.or_(*(_condition(x, read) for x in a)))
    if name in _COMPARED and len(a) == 2:
        # Two texts are compared as texts, and two values of a type not said as theirs are.
        sides = [_text(x, read) for x in a] if name == "STR_NON_STRICT_EQ" else _alike(a, read)
        left, right = (one_value(x) for x in sides)
        return _COMPARED[name](this=left, expression=right)
    if re.fullmatch(r"BOOL_CASE\d+_UNORDERED", name) and len(a) % 2 == 1:
        return _case(a, read, _condition)
    raise Unread(f"a function not read here: {name}")


def _present(datatype: Term, read: Head) -> exp.Expr | None:
    """Where the term's datatype is not NULL, so the variable is bound; None: always."""
    a, name = datatype.args, datatype.name
    if datatype.leaf:
        if name == "NULL":
            return exp.false()
        return None  # a type (xsd:double): always bound
    if name == "IF_ELSE_NULL" and len(a) == 2:
        inner = _present(a[1], read)
        cond = _condition(a[0], read)
        return cond if inner is None else exp.Paren(this=exp.and_(cond, inner))
    if name == "IF_THEN_ELSE" and len(a) == 3:
        yes, no = _present(a[1], read), _present(a[2], read)
        if yes is None and no is None:
            return None
        return exp.Case(
            ifs=[exp.If(this=_condition(a[0], read), true=yes or exp.true())],
            default=no or exp.true(),
        )
    if re.fullmatch(r"CASE\d+_UNORDERED", name) and len(a) % 2 == 1:
        return _case(a, read, lambda t, r: _present(t, r) or exp.true())
    if re.fullmatch(r"COALESCE\d+", name) and a:
        # The first of them that is a type: bound where any is.
        bound = [_present(x, read) for x in a]
        known = [b for b in bound if b is not None]
        return None if len(known) < len(bound) else exp.Paren(this=exp.or_(*known))
    typed = _TYPED.match(name)
    if typed and len(a) == 1:
        # The type is the one a code names: bound where the code is one of those named.
        codes = [item.partition("=")[0].strip() for item in _split(typed.group(1))]
        return exp.In(this=_value(a[0], read), expressions=[exp.Literal.number(c) for c in codes])
    raise Unread(f"a datatype not read here: {name}")


def _types(datatype: Term) -> set[str]:
    """The types a term's datatype is one of where it is bound."""
    a, name = datatype.args, datatype.name
    if datatype.leaf:
        return set() if name == "NULL" else {name}
    typed = _TYPED.match(name)
    if typed:
        return {item.partition("=")[2].strip() for item in _split(typed.group(1))}
    given: Iterable[Term] = (datatype,)
    if (name == "IF_ELSE_NULL" and len(a) == 2) or (name == "IF_THEN_ELSE" and len(a) == 3):
        given = a[1:]
    elif re.fullmatch(r"CASE\d+_UNORDERED", name) and len(a) % 2 == 1:
        given = (*a[1:-1:2], a[-1])
    elif re.fullmatch(r"COALESCE\d+", name) and a:
        given = a
    else:
        return {name}  # not read here: _present says so
    return set().union(*(_types(one) for one in given))


def _columns(term: Term, read: Head) -> set[str]:
    """The native columns a term reads."""
    if term.leaf:
        return {term.name} & set(read.native)
    return set().union(*(_columns(a, read) for a in term.args))


def _case(
    args: tuple[Term, ...], read: Head, branch: Callable[[Term, Head], exp.Expr]
) -> exp.Expression:
    """CASEn: condition, branch pairs and the default last."""
    pairs = list(zip(args[:-1:2], args[1:-1:2], strict=True))
    return exp.Case(
        ifs=[exp.If(this=_condition(c, read), true=branch(t, read)) for c, t in pairs],
        default=branch(args[-1], read),
    )


def _column(name: str) -> exp.Column:
    return exp.column(name, table=_SQL, quoted=True)


def _constant(text: str, kind: str) -> exp.Expression:
    kind = kind.strip().removeprefix("xsd:").upper()
    if kind == "BOOLEAN":
        return exp.true() if text.lower() == "true" else exp.false()
    if any(kind.startswith(n) for n in _NUMBERS):
        return exp.Literal.number(text)
    return exp.Literal.string(text)


def _split(text: str) -> list[str]:
    """Items separated by commas at the top level: not inside (), [] or "a quote"."""
    items, depth, quoted, current = [], 0, False, ""
    for ch in text:
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch in "([{":
            depth += 1
        elif not quoted and ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0 and not quoted:
            items.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        items.append(current.strip())
    return items


def _bracketed(text: str) -> str:
    if not (text.startswith("[") and text.endswith("]")):
        raise Unread(f"not a [list]: {text[:40]}")
    return text[1:-1]


def _term(text: str) -> Term:
    """One term: NAME(args), a constant ("0"^^BIGINT), a column or a type."""
    text = text.strip()
    if text.startswith('"'):
        return Term(name=text, leaf=True)
    if not text.endswith(")"):
        return Term(name=text, leaf=True)
    # The arguments are the last parenthesis: a name may have its own (DECIMAL(38, 18)ToVARCHAR).
    depth, opened = 0, -1
    for i in range(len(text) - 1, -1, -1):
        if text[i] == ")":
            depth += 1
        elif text[i] == "(":
            depth -= 1
            if depth == 0:
                opened = i
                break
    if opened <= 0:
        raise Unread(f"an unbalanced term: {text[:40]}")
    return Term(
        name=text[:opened].strip(),
        args=tuple(_term(x) for x in _split(text[opened + 1 : -1])),
    )
