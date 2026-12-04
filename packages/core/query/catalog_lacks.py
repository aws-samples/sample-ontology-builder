"""Whether what a refusal says the catalog lacks is absent from it, looked up by the code.

A path that refuses for want of data names what it found missing (QuerySpec.lacks), as
the catalog would name it: `table.column`, or a field inside a JSON text column as
`table.column.field path`. The refusal is final only when the code proves every one of
those names absent: a later path reads the same knowledge, so it would write SQL for what
the knowledge does not hold. A refusal naming nothing is unverified, and one naming
something the catalog holds was mistaken about it (BIRD-Interact s2d: fields inside a JSON
column said "not exposed as a column", which the SQL writer read): both go on to a later
path.

A name is proven absent only as `table.column` (or `database.table.column`) of a table the
catalog holds, none of whose columns a field could hide in (a JSON text column, an array,
a map, a struct), and that is no column of it. A bare phrase ("POA irradiance") names
nothing the code can look up, and a table with such a column may hold it as a field the
profile never listed (BIRD-Interact s2g: the fourth element of a JSON array, refused as
"no column holds it"): neither is proven, so the refusal goes on.

A name is held when any dotted tail of it is a column of a table (any table: a later path
picks its own tables), a path into one (a JSON column's field, counted held when the column
exists, whatever its profile listed), a field a JSON column's profile lists (by its path or
its last key), a column's label, or a metric's or a term's name. Letters' case aside.
"""

from collections.abc import Iterable, Iterator

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

# Types whose values hold more than one value: a field may hide in one of them.
_NESTED = ("array", "map", "struct", "row", "json")


def _folded(name: str) -> str:
    return name.strip().strip("`\"'[]").casefold()


def _tails(name: str) -> Iterator[str]:
    """`name` and each dotted tail of it: a.b.c, b.c, c."""
    parts = [p.strip("`\"'[] ") for p in name.split(".")]
    for i in range(len(parts)):
        tail = ".".join(parts[i:])
        if tail:
            yield tail


def _names(snapshot: KnowledgeSnapshot) -> tuple[set[str], set[str]]:
    """What a tail may equal (columns, labels, JSON fields by path and by last key, metrics,
    terms), and what it may begin with (a column, followed by a path into it)."""
    exact: set[str] = set()
    columns: set[str] = set()
    for table in snapshot.tables:
        for column in table.columns:
            name = column.name.casefold()
            columns.add(name)
            exact.add(name)
            if column.label.strip():
                exact.add(column.label.strip().casefold())
            for field in column.json_fields:
                exact.add(field.name.casefold())
                exact.add(f"{name}.{field.name}".casefold())
                if field.path:
                    exact.add(field.path[-1].casefold())
    for metric in snapshot.metrics:
        exact |= {metric.id.casefold(), metric.name.casefold()}
    for term in snapshot.terms:
        exact |= {term.term.casefold(), *(s.casefold() for s in term.synonyms)}
    return exact - {""}, columns - {""}


def held(snapshot: KnowledgeSnapshot, name: str) -> bool:
    """Whether the catalog holds what `name` names (module doc)."""
    exact, columns = _names(snapshot)
    return _held(_folded(name), exact, columns)


def _held(name: str, exact: set[str], columns: set[str]) -> bool:
    for tail in _tails(name):
        if tail in exact:
            return True
        head = tail.split(".", 1)[0]
        if "." in tail and head in columns:
            return True  # a path into a column it holds (a JSON column's field)
    return False


def _nests(column: ColumnKnowledge) -> bool:
    """Whether a field may hide in the column: JSON text, or a nested type."""
    return bool(column.json_fields) or column.type.strip().lower().startswith(_NESTED)


def _absent(tables: list[TableKnowledge], name: str) -> bool:
    """Whether `name` is table.column of a table no field hides in, and no column of it."""
    parts = [p.strip("`\"'[] ").casefold() for p in name.split(".")]
    if len(parts) < 2 or not all(parts):
        return False
    owner, column = ".".join(parts[:-1]), parts[-1]
    # By its id, or its name alone (each table of that name, in any database).
    named = [t for t in tables if owner in {t.id.casefold(), t.name.casefold()}]
    return bool(named) and all(
        not any(_nests(c) for c in t.columns)
        and column not in {c.name.casefold() for c in t.columns}
        for t in named
    )


def lacks_all(snapshot: KnowledgeSnapshot, names: Iterable[str]) -> bool:
    """Whether the refusal names something missing and the code proves every name absent
    (module doc): none held, each a table.column its table, holding no nested column, lacks."""
    wanted = [_folded(n) for n in names if _folded(n)]
    if not wanted:
        return False
    exact, columns = _names(snapshot)
    return all(not _held(n, exact, columns) and _absent(snapshot.tables, n) for n in wanted)
