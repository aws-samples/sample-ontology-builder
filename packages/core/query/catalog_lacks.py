"""Whether what a refusal says the catalog lacks is absent from it, looked up by the code.

A path that refuses for want of data names what it found missing (QuerySpec.lacks), as
the catalog would name it: `table.column`, or a field inside a JSON text column as
`table.column.field path`. The refusal is final only when the code finds none of those
names in the catalog: a later path reads the same knowledge, so it would write SQL for
what the knowledge does not hold. A refusal naming nothing is unverified, and one naming
something the catalog holds was mistaken about it (BIRD-Interact s2d: fields inside a JSON
column said "not exposed as a column", which the SQL writer read): both go on to a later
path.

A name is held when any dotted tail of it is a column of a table (any table: a later path
picks its own tables), a path into one (a JSON column's field, counted held when the column
exists, whatever its profile listed), a field a JSON column's profile lists (by its path or
its last key), a column's label, or a metric's or a term's name. Letters' case aside.
"""

from collections.abc import Iterable, Iterator

from core.knowledge.model import KnowledgeSnapshot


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


def lacks_all(snapshot: KnowledgeSnapshot, names: Iterable[str]) -> bool:
    """Whether the refusal names something missing and the catalog holds none of it."""
    wanted = [_folded(n) for n in names if _folded(n)]
    if not wanted:
        return False
    exact, columns = _names(snapshot)
    return not any(_held(n, exact, columns) for n in wanted)
