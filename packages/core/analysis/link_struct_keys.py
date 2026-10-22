"""Composite keys an importer flattened from one key field, and the joins they propose.

A document store keys a record by a struct (`_id: {model, build, code, patch}`); the
importer writes it as one column a leaf (id_model, id_build, id_code, id_patch, the
convention sources/json_files.py writes, and a warehouse copy of a document store keeps),
beside its own row key `_record_id`. The struct is the record's business key, and another
table naming the same record holds the same attributes as columns of their own (model,
build, sales_code, patch). No one column of the struct is unique, so the link stage's
own candidates (a child's values contained in a parent's unique ones) never form it, and
a composite is formed from values only toward reference tables
(link_relationships.composites).

Here each such struct of a table holding the importer's row key (struct_keys: a column
group `<field>_<leaf>` whose field is a key word, KEY_FIELDS) proposes, toward it, every
table holding a column for each of its leaves (struct_candidates): one alike by name (the
leaf's name, or one ending in it: sales_code for code, as link_declared reads names),
else the one sharing the most profiled values with it. Every part must share a profiled
value with its leaf. Each is a candidate only: measured and judged as any (the fan-out
reads the parent whole, so the struct is counted unique over all its rows, and the child's
tuples found in it are counted). The table's key step counts the struct too
(verify.verify_keys) as its IRI keys read it (NULL as ''): unique so, it is the table's
composite key in the knowledge (unique_sets).
"""

from collections.abc import Sequence

from core.analysis.link_declared import _alike, _norm
from core.analysis.link_relationships import Evidence, Pair, Relationship
from core.analysis.profile import ColumnProfile, TableProfile
from core.query.join_contract import comparison_supported
from core.sources.json_files import ROW_ID, SYSTEM

# The fields whose struct is a record's key: `_id` (written id_*), key, pk and their kind.
KEY_FIELDS = frozenset({"id", "key", "pk", "uid", "oid", "guid", "uuid"})
# A struct of more leaves than this is a record, not a key.
MAX_STRUCT_KEY = 8
# A part found by its values alone shares at least this many with its leaf, and as many
# as this share of the fewer of the two (MIN_VALUE_SHARE): a name says more than values.
MIN_VALUE_SHARED = 8
MIN_VALUE_SHARE = 0.5
# Types a key's leaf is not: a list or a map is no value to meet another's.
_NOT_KEYS = ("array", "map", "struct", "row")


def _leafy(type_: str) -> bool:
    return bool(type_) and not type_.lower().startswith(_NOT_KEYS)


def struct_keys(columns: Sequence[tuple[str, str]]) -> list[list[str]]:
    """The groups of columns (name, type), in their order, that one key field's struct
    was flattened into, on a table holding the importer's row key: `<field>_<leaf>` of
    a field in KEY_FIELDS (a leading underscore dropped: _id is written id), two leaves
    at least, MAX_STRUCT_KEY at most, each a plain value."""
    names = {name for name, _ in columns}
    if ROW_ID not in names:
        return []
    groups: dict[str, list[str]] = {}
    for name, type_ in columns:
        if name in SYSTEM or "_" not in name.lstrip("_"):
            continue
        field, leaf = name.lstrip("_").split("_", 1)
        if field in KEY_FIELDS and leaf and _leafy(type_):
            groups.setdefault(field, []).append(name)
    return [g for g in groups.values() if 2 <= len(g) <= MAX_STRUCT_KEY]


def _leaf(column: str) -> str:
    return _norm(column.lstrip("_").split("_", 1)[1])


def _values(column: ColumnProfile, held: dict[int, set[str]]) -> set[str]:
    """Every value the profile knows of the column, read once a run (`held`)."""
    found = held.get(id(column))
    if found is None:
        found = held[id(column)] = {v.value for v in column.listed()}
    return found


def _part(
    leaf: ColumnProfile, child: TableProfile, taken: set[str], values: dict[int, set[str]]
) -> tuple[ColumnProfile, int, float] | None:
    """The child's column for one leaf (module docstring), with the profiled values the
    two share and that share of the fewer of them; None when no column, or two alike."""
    held = _values(leaf, values)
    comparable = [
        c
        for c in child.columns
        if c.name not in SYSTEM
        and c.name not in taken
        and _leafy(c.type)
        and comparison_supported(c.type, leaf.type)
        and comparison_supported(leaf.type, c.type)
    ]

    def shared(column: ColumnProfile) -> tuple[int, float]:
        theirs = _values(column, values)
        both = len(held & theirs)
        fewer = min(len(held), len(theirs))
        return both, both / fewer if fewer else 0.0

    name = _leaf(leaf.name)
    exact = [c for c in comparable if _norm(c.name) == name]
    alike = exact or [c for c in comparable if _alike(name, _norm(c.name))]
    if alike:
        ranked = sorted(((shared(c), c) for c in alike), key=lambda x: (-x[0][0], x[1].name))
        if len(ranked) > 1 and ranked[0][0][0] == ranked[1][0][0]:
            return None  # two alike, their values not telling them apart
        (count, share), column = ranked[0]
        return (column, count, share) if count else None
    ranked = sorted(((shared(c), c) for c in comparable), key=lambda x: (-x[0][0], x[1].name))
    if not ranked:
        return None
    (count, share), column = ranked[0]
    if count < MIN_VALUE_SHARED or share < MIN_VALUE_SHARE:
        return None
    if len(ranked) > 1 and ranked[1][0][0] == count:
        return None
    return column, count, share


def struct_candidates(profiles: Sequence[TableProfile]) -> list[Relationship]:
    """The joins each flattened key struct proposes toward its table (module docstring):
    one per other table holding a column for each of its leaves, the parts in the
    struct's order. Not directed: the measurement says whether the struct is a key."""
    found: list[Relationship] = []
    values: dict[int, set[str]] = {}
    for parent in profiles:
        by_name = {c.name: c for c in parent.columns}
        for key in struct_keys([(c.name, c.type) for c in parent.columns]):
            for child in profiles:
                if child is parent:
                    continue
                pairs: list[Pair] = []
                evidence: list[Evidence] = []
                taken: set[str] = set()
                for leaf in key:
                    part = _part(by_name[leaf], child, taken, values)
                    if part is None:
                        break
                    column, count, share = part
                    taken.add(column.name)
                    pairs.append(Pair(child=column.name, parent=leaf))
                    evidence.append(
                        Evidence(
                            child=column.name,
                            parent=leaf,
                            shared=count,
                            containment=round(share, 4),
                            sketch_level=0,
                        )
                    )
                if len(pairs) == len(key):
                    found.append(
                        Relationship(
                            child_table=f"{child.database}.{child.table}",
                            parent_table=f"{parent.database}.{parent.table}",
                            pairs=pairs,
                            evidence=evidence,
                        )
                    )
    return found
