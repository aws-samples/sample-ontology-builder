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
its last key), a column's label, a metric's id, name, label or synonym, a term's name or
synonym, or a word whose definition the person gave in this conversation. Letters' case and
width aside (NFKC).

A name held is found at what holds it (found): the column as the catalog names it
(`table.column`; a JSON field as its field column, json_columns.field_name), the metric,
the term, the definition given. A refusal for want of data naming something found is read
once more, told where each is (answer._spec_path); one finding none stands.
"""

import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from core.knowledge.json_columns import field_name
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

# Types whose values hold more than one value: a field may hide in one of them.
_NESTED = ("array", "map", "struct", "row", "json")


@dataclass(frozen=True)
class Found:
    """A name a refusal said is missing, and what holds it, as the catalog names each."""

    name: str
    where: tuple[str, ...]


def _key(text: str) -> str:
    """A name as names are compared: one Unicode form and width (NFKC), case aside."""
    return unicodedata.normalize("NFKC", text).strip().casefold()


def _folded(name: str) -> str:
    return _key(name).strip("`\"'[]")


def _tails(name: str) -> Iterator[str]:
    """`name` and each dotted tail of it: a.b.c, b.c, c."""
    parts = [p.strip("`\"'[] ") for p in name.split(".")]
    for i in range(len(parts)):
        tail = ".".join(parts[i:])
        if tail:
            yield tail


@dataclass(frozen=True)
class _Index:
    # What a tail may equal (columns, by themselves and under their table, labels, JSON
    # fields by name and by last key, metrics, terms, definitions given), and what it may
    # begin with (a column, followed by a path into it): each to what holds it, by where
    # it is (a column's table.column, a field's field column) and as it is said.
    exact: dict[str, dict[str, str]]
    columns: dict[str, dict[str, str]]


def _index(snapshot: KnowledgeSnapshot, told: Sequence[Mapping[str, str]] = ()) -> _Index:
    exact: dict[str, dict[str, str]] = {}
    columns: dict[str, dict[str, str]] = {}

    def add(into: dict[str, dict[str, str]], name: str, at: str, shown: str = "") -> None:
        if key := _key(name):
            into.setdefault(key, {}).setdefault(at, shown or at)

    for table in snapshot.tables:
        for column in table.columns:
            at = f"{table.id}.{column.name}"
            label = column.label.strip()
            shown = f"{at} ({label})" if label and _key(label) != _key(column.name) else at
            add(columns, column.name, at)
            for name in (column.name, f"{table.id}.{column.name}", f"{table.name}.{column.name}"):
                add(exact, name, at, shown)
            if label:
                add(exact, label, at, shown)
            for field in column.json_fields:
                inside = f"{table.id}.{field_name(column, field)}"
                for name in (field.name, f"{column.name}.{field.name}", *field.keys[-1:]):
                    add(exact, name, inside)
    for metric in snapshot.metrics:
        for name in (metric.id, metric.name, metric.label, *metric.synonyms):
            add(exact, name, f"지표 {metric.id}")
    for term in snapshot.terms:
        given = " (이 대화에서 정의함)" if term.source.startswith("conversation:") else ""
        for name in (term.term, *term.synonyms):
            add(exact, name, f"용어 '{term.term}'{given}")
    for answer in told:
        word = str(answer.get("term", "")).strip()
        if word:
            add(exact, word, f"'{word}' (이 대화에서 사람이 정의함)")
    return _Index(exact, columns)


def _where(name: str, index: _Index) -> tuple[str, ...]:
    """What holds `name` (folded): what its longest tail equals, else a column its
    longest tail opens a path into (a JSON column's field); none when nothing does."""
    tails = list(_tails(name))
    for tail in tails:
        if tail in index.exact:
            return tuple(index.exact[tail].values())
    for tail in tails:
        head, dot, rest = tail.partition(".")
        if dot and head in index.columns:
            return tuple(f"{at} 안의 경로 {rest}" for at in index.columns[head])
    return ()


def held(snapshot: KnowledgeSnapshot, name: str) -> bool:
    """Whether the catalog holds what `name` names (module doc)."""
    return bool(_where(_folded(name), _index(snapshot)))


def found(
    snapshot: KnowledgeSnapshot,
    names: Iterable[str],
    told: Sequence[Mapping[str, str]] = (),
) -> list[Found]:
    """Each of `names` the catalog, or a definition the person gave (`told`: {term,
    meaning}), holds, with what holds it (module doc); in their order, each once."""
    index = _index(snapshot, told)
    kept: list[Found] = []
    for name in dict.fromkeys(n.strip() for n in names):
        if name and (where := _where(_folded(name), index)):
            kept.append(Found(name, where))
    return kept


def _nests(column: ColumnKnowledge) -> bool:
    """Whether a field may hide in the column: JSON text, or a nested type."""
    return bool(column.json_fields) or column.type.strip().lower().startswith(_NESTED)


def _absent(tables: list[TableKnowledge], name: str) -> bool:
    """Whether `name` is table.column of a table no field hides in, and no column of it."""
    parts = [_key(p).strip("`\"'[] ") for p in name.split(".")]
    if len(parts) < 2 or not all(parts):
        return False
    owner, column = ".".join(parts[:-1]), parts[-1]
    # By its id, or its name alone (each table of that name, in any database).
    named = [t for t in tables if owner in {_key(t.id), _key(t.name)}]
    return bool(named) and all(
        not any(_nests(c) for c in t.columns) and column not in {_key(c.name) for c in t.columns}
        for t in named
    )


def lacks_all(snapshot: KnowledgeSnapshot, names: Iterable[str]) -> bool:
    """Whether the refusal names something missing and the code proves every name absent
    (module doc): none held, each a table.column its table, holding no nested column, lacks."""
    wanted = [_folded(n) for n in names if _folded(n)]
    if not wanted:
        return False
    index = _index(snapshot)
    return all(not _where(n, index) and _absent(snapshot.tables, n) for n in wanted)


# A name more tables hold than this says a kind of column, not one (seeds.SPECIFIC).
_SPECIFIC = 3


def holding(snapshot: KnowledgeSnapshot, names: Iterable[str]) -> frozenset[str]:
    """The tables of the whole knowledge that hold what a path says it was not shown: each
    name read as a table (its id, name or label), a column, alone or under its table, a
    metric's table or those a term is on. A path into a column finds the column, and a
    column named under the wrong table that table and the one that has it. A name many
    tables hold tells none."""
    held_by: dict[str, set[str]] = {}

    def add(table: str, *said: str) -> None:
        for name in said:
            if folded := _key(name):
                held_by.setdefault(folded, set()).add(table)

    known = {t.id for t in snapshot.tables}
    for table in snapshot.tables:
        called = (table.id, table.name, table.label)
        add(table.id, *called)
        for column in table.columns:
            add(table.id, column.name, column.label, *(f"{t}.{column.name}" for t in called if t))
    for metric in snapshot.metrics:
        if metric.table in known:
            add(metric.table, metric.id, metric.name, metric.label, *metric.synonyms)
    for term in snapshot.terms:
        for ref in term.refers:
            if ref.table in known:
                add(ref.table, term.term, *term.synonyms)
    found: set[str] = set()
    for name in names:
        for tail in _tails(_folded(name)):
            parts = tail.split(".")
            heads = (".".join(parts[:end]) for end in range(len(parts), 0, -1))
            at = next((held_by[head] for head in heads if head in held_by), set())
            if len(at) <= _SPECIFIC:
                found |= at
    return frozenset(found)
