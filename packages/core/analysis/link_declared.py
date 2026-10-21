"""Joins proposed from keys a source's material declares (source_context: a field whose
key note marks it a join key), measured like any other.

A declared key is evidence beside the values: the link stage's own candidates come from
values one column holds of another, and a key of two or three columns toward a large
table (a device's model, buyer code and patch level in a vulnerability mapping) is
formed only toward reference tables (link_relationships.composites), so a declared one was
never a candidate. Here the declared key columns of two tables are matched by field name
(the same name, or one ending in the other: buyer_code and code), and each match, and
all of them together as one key, are proposed in both directions. Each is measured on
its values (fan-out, any parent size) and judged as every candidate is (judge: the
parent must be unique on the key and hold most child keys): the declaration replaces
the reference-table gate, never the measurement. A part whose two types compare by no
rule (a time written as text beside a timestamp) is left out, rather than fail the
whole key. Of a pair measured both ways, one is kept (one_direction), and a composite
whose part joins alone is dropped as any is.

A catalog's column comment saying the column refers to another's ("Foreign key to
vendor.vendor_id", "FK to vendor.vendor_id", "references vendor(vendor_id)",
"vendor.vendor_id 참조") proposes that join the same way (commented_candidates): one
direction, the commented column the child, measured and judged as any candidate.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from itertools import combinations

from core.analysis.link_relationships import Pair, Relationship
from core.analysis.profile import ColumnProfile, TableProfile
from core.query.join_contract import comparison_supported
from core.sources.catalog import Table
from core.sources.json_files import PARENT_ID, ROW_ID

# At most this many columns in one declared key.
MAX_DECLARED = 4
# A name ending in another shorter than this is no match (id, no, cd).
MIN_SUFFIX = 4


def _norm(name: str) -> str:
    """lmsLicenseId, lms_license_id, _id.lms-license-id -> lmslicenseid."""
    return re.sub(r"[^0-9a-z]", "", name.rsplit(".", 1)[-1].lower())


def _alike(a: str, b: str) -> bool:
    if a == b:
        return bool(a)
    short, long_ = sorted((a, b), key=len)
    return len(short) >= MIN_SUFFIX and long_.endswith(short)


def declared_candidates(
    keys: Iterable[tuple[str, str, str]], profiles: Sequence[TableProfile]
) -> list[Relationship]:
    """The candidates the declared keys (table, column, field name) propose between the
    analysed tables' profiled columns (module docstring), each direction, by table pair."""
    available = {f"{p.database}.{p.table}": {c.name for c in p.columns} for p in profiles}
    types = {(f"{p.database}.{p.table}", c.name): c.type for p in profiles for c in p.columns}
    by_table: dict[str, dict[str, str]] = defaultdict(dict)
    for table, column, field in keys:
        if column in available.get(table, set()):
            by_table[table].setdefault(column, _norm(field) or _norm(column))
    found: list[Relationship] = []
    for a, b in combinations(sorted(by_table), 2):
        matched: list[tuple[str, str]] = []
        used_a: set[str] = set()
        used_b: set[str] = set()
        for ca, na in sorted(by_table[a].items()):
            for cb, nb in sorted(by_table[b].items()):
                if (
                    ca not in used_a
                    and cb not in used_b
                    and _alike(na, nb)
                    and comparison_supported(types[a, ca], types[b, cb])
                    and comparison_supported(types[b, cb], types[a, ca])
                ):
                    matched.append((ca, cb))
                    used_a.add(ca)
                    used_b.add(cb)
        if not matched:
            continue
        keys_ab = [[m] for m in matched]
        if 1 < len(matched) <= MAX_DECLARED:
            keys_ab.append(matched)
        for key in keys_ab:
            for child, parent, pairs in (
                (a, b, [Pair(child=x, parent=y) for x, y in key]),
                (b, a, [Pair(child=y, parent=x) for x, y in key]),
            ):
                found.append(
                    Relationship(child_table=child, parent_table=parent, pairs=pairs, evidence=[])
                )
    return found


_NAME = r"[A-Za-z_$][A-Za-z0-9_$]*"
# The column referred to: table.column or database.table.column, or table(column).
_REFERENCE = (
    rf"(?P<table>{_NAME}(?:\.{_NAME})?)\s*\(\s*(?P<column>{_NAME})\s*\)"
    rf"|(?P<dotted>{_NAME}(?:\.{_NAME}){{1,2}})"
)
_SAYS_REFERS = [
    # A table alone ("Foreign key to StateProvince table", "FK to Purchasing.Vendor
    # table"): read first, or its schema would be read as the table and the table as
    # the column.
    re.compile(
        rf"\b(?:foreign\s*key|fk)\b\s*(?:to|->|→|:|=)?\s*(?:the\s+)?"
        rf"(?P<only>{_NAME}(?:\.{_NAME})?)\s+table\b",
        re.I,
    ),
    re.compile(rf"\b(?:foreign\s*key|fk)\b\s*(?:to|->|→|:|=)?\s*(?:{_REFERENCE})", re.I),
    re.compile(rf"\breferences?\b\s*:?\s*(?:{_REFERENCE})", re.I),
    re.compile(rf"(?:{_REFERENCE})\s*(?:을|를|의)?\s*참조"),
]

Reading = tuple[str | None, str, str | None]


def readings(comment: str) -> list[Reading]:
    """Each (qualifier, table, column) a column's comment may say it refers to, the
    likelier first. The qualifier is a database or a schema (None: not said); the
    column None where the comment names the table alone. Two dotted names read both
    ways: table.column, then schema.table (Purchasing.Vendor) named alone."""
    for pattern in _SAYS_REFERS:
        found = pattern.search(comment)
        if found is None:
            continue
        groups = found.groupdict()
        if groups.get("only"):
            where = groups["only"].split(".")
            return [((where[0] if len(where) == 2 else None), where[-1], None)]
        if groups.get("dotted"):
            *where, column = groups["dotted"].split(".")
            first: Reading = ((where[0] if len(where) == 2 else None), where[-1], column)
            return [first, (where[0], column, None)] if len(where) == 1 else [first]
        where = groups["table"].split(".")
        return [((where[0] if len(where) == 2 else None), where[-1], groups["column"])]
    return []


def referred(comment: str) -> Reading | None:
    """The likelier of `readings`, or None."""
    found = readings(comment)
    return found[0] if found else None


def _snake(name: str) -> str:
    """BusinessEntityID, businessEntityId -> business_entity_id."""
    name = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _named(
    qualifier: str | None,
    name: str,
    profiles: Sequence[TableProfile],
    home: str,
    *,
    exact: bool = False,
) -> TableProfile | None:
    """The one profiled table a comment's (qualifier, table) names, however the warehouse
    writes it. A qualifier said is matched first, whole: a database of that name
    holding the table, or the schema's name before the table's (Purchasing.Vendor:
    purchasing_vendor, over a vendor table beside it). Then the table's name alone,
    CamelCase or snake_case (Vendor, vendor); failing that, the only table ending in it
    (purchasing_vendor for Vendor), where no qualifier is said and not `exact`. `home`,
    the commented table's database, comes first within each. None: no table, or two
    alike."""
    wanted = _norm(name)
    said = _norm(qualifier) if qualifier else ""
    tiers = [
        [
            p
            for p in profiles
            if said
            and (
                (_norm(p.database) == said and _norm(p.table) == wanted)
                or _norm(p.table) == said + wanted
            )
        ],
        [p for p in profiles if _norm(p.table) == wanted],
        # A table ending in the name (purchasing_vendor for Vendor), only where no
        # schema was said: one said is not another's (Sales.Vendor, not purchasing_).
        [
            p
            for p in profiles
            if not said and not exact and p.table.lower().endswith(f"_{_snake(name)}")
        ],
    ]
    for tier in tiers:
        tier = [p for p in tier if p.database == home] or tier
        if tier:
            return tier[0] if len(tier) == 1 else None
    return None


def _resolved(
    reading: Reading, child: str, profiles: Sequence[TableProfile], home: str
) -> tuple[TableProfile, ColumnProfile] | None:
    """The table and column a reading names among the profiles: the column named (as
    _norm compares names: BusinessEntityID is business_entity_id; Shift.ID, shift_id),
    or for a table named alone its column of the child's name or the table's id. A
    column named that the table lacks is no declaration: never guessed (2026-10-22, a
    child's own name found in a table a schema's name ended: store_sales.vendor_id)."""
    qualifier, name, parent_column = reading
    parent = _named(qualifier, name, profiles, home)
    if parent is None:
        return None
    by_norm = {_norm(c.name): c for c in parent.columns}
    asked = [parent_column, name + parent_column] if parent_column else [child, name + "id"]
    match = next((by_norm[_norm(a)] for a in asked if _norm(a) in by_norm), None)
    return (parent, match) if match is not None else None


def commented_candidates(
    tables: Iterable[Table], profiles: Sequence[TableProfile]
) -> list[Relationship]:
    """The candidates the catalog's column comments propose (module docstring): toward the
    profiled table the comment names (_named), on its column of the name (as _norm
    compares names: _resolved), the first of the comment's readings that names one, of a
    comparable type."""
    profiled = {f"{p.database}.{p.table}": p for p in profiles}
    found: list[Relationship] = []
    for table in tables:
        child_id = f"{table.database}.{table.name}"
        child = profiled.get(child_id)
        if child is None:
            continue
        child_types = {c.name: c.type for c in child.columns}
        for column in [*table.columns, *table.partition_keys]:
            if not column.description or column.name not in child_types:
                continue
            resolved = next(
                (
                    hit
                    for reading in readings(column.description)
                    if (hit := _resolved(reading, column.name, profiles, table.database))
                ),
                None,
            )
            if resolved is None:
                continue
            parent, match = resolved
            parent_id = f"{parent.database}.{parent.table}"
            if (parent_id, match.name) == (child_id, column.name):
                continue
            if not comparison_supported(child_types[column.name], match.type):
                continue
            found.append(
                Relationship(
                    child_table=child_id,
                    parent_table=parent_id,
                    pairs=[Pair(child=column.name, parent=match.name)],
                    evidence=[],
                )
            )
    return found


def commented_peers(
    tables: Iterable[Table], profiles: Sequence[TableProfile]
) -> list[Relationship]:
    """Where a comment names a table the profiles hold but a column it lacks (a key the
    copy renamed: SalesTerritoryID as territory_id), the child's column against that
    table's column of the child's name, else its row key (id, _record_id, the table's
    name and id): a peer candidate, measured and judged on its values as any, never a
    declared parent (commented_candidates proposes none for it)."""
    profiled = {f"{p.database}.{p.table}": p for p in profiles}
    found: list[Relationship] = []
    for table in tables:
        child_id = f"{table.database}.{table.name}"
        child = profiled.get(child_id)
        if child is None:
            continue
        child_types = {c.name: c.type for c in child.columns}
        for column in [*table.columns, *table.partition_keys]:
            if not column.description or column.name not in child_types:
                continue
            said = readings(column.description)
            if any(_resolved(r, column.name, profiles, table.database) for r in said):
                continue  # declared: commented_candidates proposes it
            for qualifier, name, parent_column in said:
                # The table as named, not one its name ends (store_sales for Sales).
                parent = _named(qualifier, name, profiles, table.database, exact=True)
                if parent is None or parent_column is None:
                    continue
                by_norm = {_norm(c.name): c for c in parent.columns}
                asked = [column.name, "id", ROW_ID, name + "id"]
                match = next((by_norm[_norm(a)] for a in asked if _norm(a) in by_norm), None)
                parent_id = f"{parent.database}.{parent.table}"
                if (
                    match is None
                    or (parent_id, match.name) == (child_id, column.name)
                    or not comparison_supported(child_types[column.name], match.type)
                ):
                    continue
                found.append(
                    Relationship(
                        child_table=child_id,
                        parent_table=parent_id,
                        pairs=[Pair(child=column.name, parent=match.name)],
                        evidence=[],
                    )
                )
                break
    return found


def _mirror(rel: Relationship) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    return (
        rel.parent_table,
        rel.child_table,
        tuple(sorted((p.parent, p.child) for p in rel.pairs)),
    )


def _signature(rel: Relationship) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    pairs = tuple(sorted((p.child, p.parent) for p in rel.pairs))
    return (rel.child_table, rel.parent_table, pairs)


def one_direction(relationships: list[Relationship], declared: Sequence[Relationship]) -> None:
    """Of a declared key measured to join both ways (two tables of one key each), the
    direction kept: N:1 over 1:1, then the child of more rows, then by name; the other
    is no join (a shared domain), its measurement kept."""
    asked = {_signature(d) for d in declared}
    joined = {
        _signature(r): r for r in relationships if r.status == "join" and _signature(r) in asked
    }
    for signature in sorted(joined):
        rel = joined[signature]
        other = joined.get(_mirror(rel))
        if other is None or other.status != "join" or rel.status != "join":
            continue

        def rank(r: Relationship) -> tuple[bool, int, str]:
            rows = r.measurement.child_rows if r.measurement else 0
            return (r.cardinality == "N:1", rows, r.parent_table)

        dropped = min(rel, other, key=rank)
        dropped.status = "shared_domain"
        dropped.why = "선언된 키가 두 방향 모두 이어져 한 방향만 남겼습니다."


def flattened_candidates(profiles: Sequence[TableProfile]) -> list[Relationship]:
    """An array flattened into a table of its own, from any source: `<parent>_<field>`
    holding _parent_id beside a table `<parent>` holding _record_id (the convention
    sources/json_files.py writes, and a warehouse copy of it keeps). Each array's
    parent is the longest table its name begins with: proposed as a directed link,
    measured and judged as any."""
    keyed = {(p.database, p.table): p for p in profiles if any(c.name == ROW_ID for c in p.columns)}
    found: list[Relationship] = []
    for child in profiles:
        if not any(c.name == PARENT_ID for c in child.columns):
            continue
        parts = child.table.split("_")
        for cut in range(len(parts) - 1, 0, -1):
            parent = keyed.get((child.database, "_".join(parts[:cut])))
            if parent is not None:
                found.append(
                    Relationship(
                        child_table=f"{child.database}.{child.table}",
                        parent_table=f"{parent.database}.{parent.table}",
                        pairs=[Pair(child=PARENT_ID, parent=ROW_ID)],
                        evidence=[],
                    )
                )
                break
    return found
