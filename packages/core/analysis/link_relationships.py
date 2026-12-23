"""Relationships from the candidate columns' values (link, steps 3, 5 and 6): a child's
values contained in a parent's unique ones, a composite key only where the best single
column is not unique, each measured (matched rows, fan-out both ways) and judged a join or
a shared value domain; two dense sequences tied by nothing but their values are left
unconfirmed (part of link).
"""

import itertools
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from core.analysis.link_columns import Column, DefinedValues, Markers
from core.analysis.link_keys import (
    _dense,
    _heads,
    _named_after,
    _numeric,
    abbreviated_reference,
    counted_from_one,
    element_position,
    names_agree,
    names_in_short,
    names_key_and_role,
    names_key_in_short,
    names_table_key,
    row_numbers,
    same_word,
    spread_over,
)
from core.analysis.link_sketches import MIN_SHARED, Lookups, compare
from core.analysis.profile import Shape, ident
from core.query.join_contract import JoinVerification, key, null_key
from core.sources.json_files import ROW_ID

MIN_CONTAINMENT = 0.5
MAX_COMPOSITE = 3
INNER_SAFE = 0.95
# A reference table that covers only part of its child (a product master missing some
# products) still joins when many distinct keys match: coincidence does not reach that.
PARTIAL_CONTAINMENT = 0.3
PARTIAL_PARENT_KEYS = 50
CHILD_MEASURE_ROWS = 1_000_000


class Pair(BaseModel):
    child: str
    parent: str


class Evidence(BaseModel):
    child: str
    parent: str
    shared: int
    containment: float
    sketch_level: int


class Measurement(BaseModel):
    child_rows: int
    parent_rows: int
    child_matched_rows: int
    parent_matched_rows: int
    joined_rows: int
    max_parent_rows_per_child_key: int
    max_child_rows_per_parent_key: int
    child_null_key_rows: int
    # The most rows any key has in the whole parent (read whole), matched or not: a
    # parent is one row per key only if no key repeats anywhere in it. None: measured
    # before this was.
    max_rows_per_parent_key: int | None = None
    # How many keys have more than one row in the whole parent. None: not measured.
    parent_duplicate_keys: int | None = None

    @property
    def child_containment(self) -> float:
        return self.child_matched_rows / self.child_rows if self.child_rows else 0.0

    @property
    def named_containment(self) -> float:
        """The share of the child rows naming a key (not NULL) that find it."""
        named = self.child_rows - self.child_null_key_rows
        return self.child_matched_rows / named if named > 0 else 0.0


class Condition(BaseModel):
    column: str
    value: str
    data_type: str = "string"


class Relationship(BaseModel):
    child_table: str
    parent_table: str
    pairs: list[Pair]
    evidence: list[Evidence]
    # A dictionary table holding many code groups joins within one group only.
    parent_conditions: list[Condition] = []
    status: Literal["join", "shared_domain", "unmeasured", "failed"] = "unmeasured"
    cardinality: Literal["N:1", "1:1", "N:M", "unknown"] = "unknown"
    inner_safe: bool | None = None
    measurement: Measurement | None = None
    verification: JoinVerification | None = None
    # Both sides are daily (partitioned by date) and the parent holds one row per key a
    # day: a child row joins the parent row of its own day, not the newest one.
    aligned_on: Pair | None = None
    aligned_coverage: float | None = None
    error: str = ""
    # Failed because the engine turned its measuring away (QueryFailed.transient, after
    # the retries): no verdict, and the previous version's join holds for it
    # (verify.carry_unverified). A field beside the status, not a status of its own: a
    # release before it reads the relationship as it always did, failed.
    turned_away: bool = False
    # Why a pair holding the same values is not a join, when a measurement said so.
    why: str = ""
    # Proposed by the source's own material (a catalog's foreign-key comment, a declared
    # key, the source's structure): a reference someone wrote, not one the values
    # suggest. Additive: a reader before it reads none declared.
    declared: bool = False


Candidate = tuple[Column, Column, Evidence]


# A single pair of two dense sequences of keys tied by nothing but their values: two
# tables numbering their own rows hold the same values whether or not they are one
# subject's (a detail table and its entity), so it is neither a join nor an axis. Kept
# with why, unconfirmed (knowledge.unconfirmed_pairs), for the steward to confirm.
# DENSE_KEYS: both are their own table's row number (learned, or named after it);
# DENSE_KEYS_UNNAMED: their names say nothing either way.
DENSE_KEYS = "link.dense_keys"
DENSE_KEYS_UNNAMED = "link.dense_keys_unnamed"


# A join meeting a parent on a column that is itself a reference to another table's key,
# named as a role of it (a user's highest-level character, top_character_id -> a
# character master's character_id), from a child naming that other table's rows (a character):
# it meets the one parent row holding the child's row in that role, not the parent row
# the child is of (a character of a user who has several meets that user only if it is
# the highest), however much the values hold. Kept with why, unconfirmed.
ROLE_REFERENCE = "link.role_reference"


# A join inferred onto a parent of fewer than LOW_CARDINALITY keys from values alone: a
# column of two or three codes (Y/N, 0/1, A/B) holds a small parent's keys whatever it
# means, so holding them ties nothing. Kept with why, unconfirmed, unless something
# beside the values says it refers there: the importer declared it, it is one group of a
# dictionary's codes (parent conditions), or its name points at the parent key
# (link_keys.names_agree: game_id -> games.game_id; names_table_key: payer -> payers.id,
# performing_shop -> workshops.shop_id; names_key_in_short: vsl -> vessel.vsl_id;
# names_key_and_role, beside the key's own codes: yd_in -> yard.yd_cd).
LOW_CARDINALITY_PARENT = "link.low_cardinality_parent"
LOW_CARDINALITY = 20


# A join of numbers that only a short word names (link_keys.names_key_in_short), onto a key
# among whose numbers a count falls (link_keys.counted_from_one: clients 1 to 60): a count
# of clients (n_cln) is written as the client who sent something is (snd_cln). Kept with
# why, unconfirmed, unless the word stands alone, every number found its key and they lie
# over its keys as picks among them do (link_keys.spread_over).
COUNT_OR_REFERENCE = "link.count_or_reference"


# One column joined to several parents' keys on its values alone (an id space many
# tables share: vendor_id held by vendor, business_entity and person). A parent the
# source declares (a key note, a column comment) or the column's name points at is its
# parent; the others are kept with why, unconfirmed: PARENT_NAMED_ELSEWHERE. When
# nothing points at any of them, none is picked: PARENTS_ALIKE (a reference_order_id
# held by sales orders and work orders alike).
PARENT_NAMED_ELSEWHERE = "link.parent_named_elsewhere"
PARENTS_ALIKE = "link.parents_alike"


# A single-pair join on two columns the analysis read as no key (attributes: a billing
# postal code and a customer's postal code, a website, an author's name), between tables a
# join on the parent's identifier already ties (an invoice's customer_id): the values of
# one place's text meet by coincidence, beside the real reference (knowledge.assemble).
# Kept with why, unconfirmed, for a person to confirm.
BESIDE_KEY = "link.beside_key"


# A join onto a column that is a reference of its own table, not its key (a customer's
# address_id, unique only because each customer has an address of its own), where that
# table has a key of its own (customer_id):
# - SIBLING_REFERENCE: the child column joins the same key that column refers to (a
#   staff member's address_id and a customer's both name addresses): two tables naming
#   one parent's rows, neither the other's parent;
# - REVERSED_REFERENCE: the child column is its own table's key, and the reference joins
#   it the other way (an address's address_id read as naming customers): the parent
#   named by its child, the direction that is the reference kept.
# Kept with why, unconfirmed (Pagila: staff, store and address joined to customer on
# address_id).
SIBLING_REFERENCE = "link.sibling_reference"
REVERSED_REFERENCE = "link.reversed_reference"


UNCONFIRMED = frozenset(
    {
        BESIDE_KEY,
        SIBLING_REFERENCE,
        REVERSED_REFERENCE,
        DENSE_KEYS,
        DENSE_KEYS_UNNAMED,
        ROLE_REFERENCE,
        LOW_CARDINALITY_PARENT,
        COUNT_OR_REFERENCE,
        PARENT_NAMED_ELSEWHERE,
        PARENTS_ALIKE,
    }
)


def confirmed(rel: Relationship) -> bool:
    """Whether what the relationship says may be published (as a join, or an axis)."""
    return rel.why not in UNCONFIRMED


def unconfirm_dense_keys(
    relationships: list[Relationship], columns: list[Column], own: frozenset[str]
) -> None:
    """Every single pair whose two columns are each their own table's unique, dense,
    numeric key, one row to one as measured, is left unconfirmed (its measurement kept)
    unless something besides its values ties them: a detail named after its entity (keyed
    by its entity's key as the entity names it, or named after the entity itself), both
    joining one parent key, or one reference naming both (events naming a subject by its
    id), by references that name what they join."""
    by = {(c.table_id, c.name): c for c in columns}

    def dense_key(table_id: str, name: str) -> bool:
        column = by.get((table_id, name))
        return column is not None and column.unique and _numeric(column) and _dense(column)

    def table_of(table_id: str) -> str:
        return table_id.split(".", 1)[-1]

    def one_to_one(rel: Relationship) -> bool:
        # Measured over the whole tables, not the sample: a reference a sample saw once
        # per key (a player's holdings) repeats its keys in the data.
        m = rel.measurement
        return (
            m is not None
            and (m.max_child_rows_per_parent_key or 0) <= 1
            and (m.max_parent_rows_per_child_key or 0) <= 1
        )

    dense = [
        r
        for r in relationships
        if len(r.pairs) == 1
        and r.status in ("join", "shared_domain")
        and one_to_one(r)
        and dense_key(r.child_table, r.pairs[0].child)
        and dense_key(r.parent_table, r.pairs[0].parent)
    ]

    def reference(r: Relationship) -> bool:
        """A join whose child refers to its parent by more than values (which would hold
        any row numbers alike): its rows repeat the parent's keys, as measured, and it
        is named as the parent's column or after the parent table (orders.guid ->
        users.guid, members.guild_no -> guilds.guild_no)."""
        m, child, parent = r.measurement, r.pairs[0].child, r.pairs[0].parent
        repeats = m is not None and (m.max_child_rows_per_parent_key or 0) > 1
        return repeats and (
            child.lower() == parent.lower() or _named_after(child, table_of(r.parent_table))
        )

    # What else each column joins, by such references: the parent keys it refers to,
    # and the references naming it (events naming a subject by its id).
    parents: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    children: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for r in relationships:
        if r.status != "join" or len(r.pairs) != 1 or any(r is d for d in dense):
            continue
        if reference(r):
            mine, theirs = (r.child_table, r.pairs[0].child), (r.parent_table, r.pairs[0].parent)
            parents[mine].add(theirs)
            children[theirs].add(mine)
    for rel in dense:
        child, parent = rel.pairs[0].child, rel.pairs[0].parent
        a, b = (rel.child_table, child), (rel.parent_table, parent)
        # A detail named after its entity: its key (b.a_no of a), or itself
        # (customer_detail of customer); or a reference naming the parent in short
        # (cabincommref -> communication.commregistry, one cabin row to one, beside the
        # cabin's own cabinregistry).
        child_name, parent_name = table_of(rel.child_table), table_of(rel.parent_table)
        named = (
            _named_after(child, parent_name)
            or _named_after(parent, child_name)
            or extends(child_name, parent_name)
            or abbreviated_reference(child, child_name, parent, parent_name)
            or names_key_in_short(by[a], by[b])
        )
        if named or parents[a] & parents[b] or children[a] & children[b]:
            continue

        def own_number(table_id: str, name: str) -> bool:
            return name.lower() in own or _named_after(name, table_of(table_id))

        rel.status = "shared_domain"
        rel.why = (
            DENSE_KEYS
            if own_number(rel.child_table, child) and own_number(rel.parent_table, parent)
            else DENSE_KEYS_UNNAMED
        )


def unconfirm_low_cardinality_parents(
    relationships: list[Relationship],
    columns: list[Column],
    own: frozenset[str],
    declared: Sequence[Relationship] = (),
) -> None:
    """Every single-pair join onto a parent key of fewer than LOW_CARDINALITY values is
    left unconfirmed (LOW_CARDINALITY_PARENT), its measurement kept, unless declared,
    a dictionary group's, or named for the parent key."""
    by = {(c.table_id, c.name): c for c in columns}
    said = {
        (d.child_table, d.parent_table, tuple((p.child, p.parent) for p in d.pairs))
        for d in declared
    }
    for rel in relationships:
        m = rel.measurement
        if rel.status != "join" or len(rel.pairs) != 1 or rel.parent_conditions or m is None:
            continue
        [pair] = rel.pairs
        if (rel.child_table, rel.parent_table, ((pair.child, pair.parent),)) in said:
            continue
        keys = m.parent_rows - (m.parent_duplicate_keys or 0)
        if keys >= LOW_CARDINALITY:
            continue
        child, parent = (
            by.get((rel.child_table, pair.child)),
            by.get((rel.parent_table, pair.parent)),
        )
        if (
            child is not None
            and parent is not None
            and (
                names_agree(child, parent, own)
                or names_table_key(child.name, parent)
                or names_key_in_short(child, parent)
                or (names_key_and_role(child, parent) and holds_codes(child, parent))
            )
        ):
            continue
        rel.status, rel.why = "shared_domain", LOW_CARDINALITY_PARENT


def _named_in_full(child: Column, parent: Column, own: frozenset[str]) -> bool:
    """Whether the child's name points at the parent's key by more than a short word of it
    or a role after it (link_keys.names_key_in_short, names_key_and_role)."""
    return (
        names_agree(child, parent, own)
        or names_table_key(child.name, parent)
        or names_in_short(child, parent)
    )


def unconfirm_counts(
    relationships: list[Relationship], columns: list[Column], own: frozenset[str]
) -> None:
    """Every single-pair join of numbers a count may hold as well as a reference
    (COUNT_OR_REFERENCE) is left unconfirmed, its measurement kept, unless declared."""
    by = {(c.table_id, c.name): c for c in columns}
    for rel in relationships:
        m = rel.measurement
        if rel.status != "join" or len(rel.pairs) != 1 or rel.parent_conditions or m is None:
            continue
        [pair] = rel.pairs
        child = by.get((rel.child_table, pair.child))
        parent = by.get((rel.parent_table, pair.parent))
        if child is None or parent is None or not names_key_in_short(child, parent):
            continue
        alone = "_" not in child.name and m.named_containment == 1 and spread_over(child, parent)
        said = rel.declared or alone or _named_in_full(child, parent, own)
        if not said and counted_from_one(parent):
            rel.status, rel.why = "shared_domain", COUNT_OR_REFERENCE


def one_parent_per_column(
    relationships: list[Relationship],
    columns: list[Column],
    own: frozenset[str],
    directed: Sequence[Relationship] = (),
) -> None:
    """Of the plain single-column joins of one child column to several parents, those of
    one subject stand together: parents whose keys join one another (a device table and
    the snapshots naming its devices; a hub of devices and each service's devices; an
    array's parent and its other arrays, by _parent_id), the root and the tables under
    it alike, and tables joined one row to one by a confirmed join on any column (a
    service's devices and the hub, 1:1 on koid). Between parents of unrelated subjects
    (an order's id held by work orders too), the child's parent is the subject a
    directed declaration names (a column comment, a structural link: `directed`; a key
    note pairing peers is no direction), else the one whose key has the child's own name
    (purchase_order_id of the order header: "order" of work_order is the end of the name,
    not what it names), else the one the child is named after (vendor_id of vendor), else
    one whose key is its table's own row key (_record_id, id) where others' are not, else the
    one its name agrees with: the others are
    unconfirmed (PARENT_NAMED_ELSEWHERE). Nothing telling them apart, none is picked
    (PARENTS_ALIKE: an uploader id held by three user tables)."""
    by = {(c.table_id, c.name): c for c in columns}
    said = {
        (d.child_table, d.parent_table, tuple((p.child, p.parent) for p in d.pairs))
        for d in directed
    }
    joins = [r for r in relationships if r.status == "join" and len(r.pairs) == 1]
    # What each key refers to, before any is unconfirmed here: a subject's tables are
    # the keys referring up to one key (a snapshot's deviceid to the device table's id).
    # A join within one group of a dictionary (a status code and a region code, each the
    # codes of its group of one common-code table) ties no subjects: the groups are
    # different lists, whatever table holds them.
    up: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for r in joins:
        if not r.parent_conditions:
            up[(r.child_table, r.pairs[0].child)].add((r.parent_table, r.pairs[0].parent))

    # Tables joined one row to one by a confirmed join, on any column: one subject's.
    twins: dict[str, set[str]] = defaultdict(set)
    for r in joins:
        if r.cardinality == "1:1" and not r.parent_conditions and confirmed(r):
            twins[r.child_table].add(r.parent_table)
            twins[r.parent_table].add(r.child_table)

    def above(node: tuple[str, str]) -> set[tuple[str, str]]:
        reach, todo = {node}, [node]
        while todo:
            for nxt in up[todo.pop()]:
                if nxt not in reach:
                    reach.add(nxt)
                    todo.append(nxt)
        return reach

    plain: dict[tuple[str, str], list[Relationship]] = defaultdict(list)
    for rel in joins:
        if not rel.parent_conditions:
            plain[(rel.child_table, rel.pairs[0].child)].append(rel)

    def key(rel: Relationship) -> tuple[str, str]:
        return (rel.parent_table, rel.pairs[0].parent)

    def declared(rel: Relationship) -> bool:
        [pair] = rel.pairs
        return (rel.child_table, rel.parent_table, ((pair.child, pair.parent),)) in said

    def named_for(rel: Relationship) -> bool:
        [pair] = rel.pairs
        child, parent = by.get((rel.child_table, pair.child)), by.get(key(rel))
        table = rel.parent_table.split(".", 1)[-1]
        return (
            _named_after(pair.child, table)
            or (parent is not None and names_table_key(pair.child, parent))
            or (
                child is not None
                and parent is not None
                and (names_key_in_short(child, parent) or names_key_and_role(child, parent))
            )
            # Named in short by its table (reclink of recommendations), not only by a
            # column's name (a record's rectrace).
            or abbreviated_reference(
                pair.child,
                rel.child_table.split(".", 1)[-1],
                pair.parent,
                table,
                by_table=True,
            )
        )

    def row_key(rel: Relationship) -> bool:
        name = rel.pairs[0].parent
        parent = by.get(key(rel))
        return (
            name.lower() in own
            or name == ROW_ID
            or (
                parent is not None
                and parent.unique
                and _named_after(name, rel.parent_table.split(".", 1)[-1])
            )
        )

    def agrees(rel: Relationship) -> bool:
        child, parent = by.get((rel.child_table, rel.pairs[0].child)), by.get(key(rel))
        return child is not None and parent is not None and names_agree(child, parent, own)

    def same_name(rel: Relationship) -> bool:
        # The child's column is named as the parent's key, a name no table gives its own
        # row number (own: id, seq): a line's purchase_order_id of the order header's.
        [pair] = rel.pairs
        return pair.child.lower() == pair.parent.lower() and pair.parent.lower() not in own

    for rels in plain.values():
        if len({r.parent_table for r in rels}) < 2:
            continue
        # The parents in subjects: those referring up to a table in common, a table
        # standing with those it joins one row to one (a service's devices and the hub of
        # devices, 1:1 on koid: one device's rows, whichever key the child names).
        subjects: list[tuple[set[str], list[Relationship]]] = []
        for rel in rels:
            reach = {table for table, _ in above(key(rel))}
            reach |= {twin for table in reach for twin in twins[table]}
            meeting = [s for s in subjects if s[0] & reach]
            merged = (
                reach.union(*(m[0] for m in meeting)),
                [rel, *(r for m in meeting for r in m[1])],
            )
            subjects = [s for s in subjects if not any(s is m for m in meeting)] + [merged]
        groups = [members for _, members in subjects]
        if len(groups) < 2:
            continue
        alive = groups
        for test in (declared, same_name, named_for, row_key, agrees):
            kept = [s for s in alive if any(test(r) for r in s)]
            if kept and len(kept) < len(alive):
                alive = kept
        if len(alive) == len(groups):
            for rel in rels:
                rel.status, rel.why = "shared_domain", PARENTS_ALIKE
            continue
        for subject in groups:
            if not any(subject is s for s in alive):
                for rel in subject:
                    rel.status, rel.why = "shared_domain", PARENT_NAMED_ELSEWHERE


def unconfirm_references_as_parents(
    relationships: list[Relationship], columns: list[Column], own: frozenset[str]
) -> None:
    """Every single-pair join whose parent column is a reference of its own table rather
    than its key is left unconfirmed, its measurement kept (SIBLING_REFERENCE,
    REVERSED_REFERENCE): its table has a key of its own (unique, and its row number or
    named after the table), the parent column is not it, and the parent column joins
    another table's own key that the child joins too, or that the child is. Two columns
    joining the same parent key are siblings: the pair between them is no join, whichever
    is unique. A twin the parent column is joined to one row to one on a key neither
    table owns (a hub and a service's devices on koid) is no such parent."""
    by_table: dict[str, list[Column]] = defaultdict(list)
    for c in columns:
        by_table[c.table_id].append(c)

    def own_key(table: str, name: str) -> bool:
        lowered = name.lower()
        return name == ROW_ID or lowered in own or _named_after(name, table.split(".", 1)[-1])

    def keyed(table: str) -> bool:
        return any(c.unique and own_key(table, c.name) for c in by_table.get(table, []))

    joins = [
        r
        for r in relationships
        if r.status == "join" and len(r.pairs) == 1 and not r.parent_conditions
    ]
    refers: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for r in joins:
        refers[(r.child_table, r.pairs[0].child)].add((r.parent_table, r.pairs[0].parent))
    for r in joins:
        [pair] = r.pairs
        child, parent = (r.child_table, pair.child), (r.parent_table, pair.parent)
        if own_key(*parent) or not keyed(parent[0]):
            continue  # the parent column is its table's key, or the table has none other
        # The keys the parent column refers to that are their own table's key: a
        # reference's target, not a twin it is joined to one row to one (a service's
        # devices and the hub of devices on a koid both hold).
        above = {k for k in refers[parent] if own_key(*k) and k[0] != parent[0]}
        if child in above:
            r.status, r.why = "shared_domain", REVERSED_REFERENCE
        elif above & refers[child]:
            r.status, r.why = "shared_domain", SIBLING_REFERENCE


def _role_of(child: str, parent: str) -> bool:
    """Whether a column named `child` names a role of a key named `parent` (a role before
    its name: top_character_id of character_id, buyer_player_id of player_id)."""
    c, p = child.lower(), parent.lower()
    return c != p and c.endswith(f"_{p}")


def unconfirm_role_references(relationships: list[Relationship]) -> None:
    """Every single-pair join whose parent column is a role reference (ROLE_REFERENCE)
    is left unconfirmed, its measurement kept: the parent column joins another table's
    key as a reference named for it (a join itself, measured), and the child is that
    key's own column or joins it too. Both then name the other table's rows; the parent
    column says which of them a parent row holds in its role, and the child reaches its
    own parent through the other table."""
    joins = [r for r in relationships if r.status == "join" and len(r.pairs) == 1]
    # Each column's references (child -> its parent key), as joins measured them.
    refers: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for r in joins:
        refers[(r.child_table, r.pairs[0].child)].add((r.parent_table, r.pairs[0].parent))
    for r in joins:
        child, parent = (r.child_table, r.pairs[0].child), (r.parent_table, r.pairs[0].parent)
        roles = {key for key in refers[parent] if _role_of(parent[1], key[1])}
        if any(key == child or key in refers[child] for key in roles):
            r.status, r.why = "shared_domain", ROLE_REFERENCE


def _counted(columns: list[Column], pairs: set[tuple[int, int]]) -> set[int]:
    """The numeric columns holding keys counted from 1: filling their range, or held
    within a unique one that does (the players in a guild, a part of every player's
    number). Small integers of any other column fall in either."""
    dense = {i for i, c in enumerate(columns) if _numeric(c) and _dense(c)}
    within = {
        i
        for i, j in pairs
        if i not in dense
        and j in dense
        and columns[j].unique
        and _numeric(columns[i])
        and compare(columns[i], columns[j])[1] >= MIN_CONTAINMENT
    }
    return dense | within


def _by_value_alone(child: Column, parent: Column, own: frozenset[str], counted: bool) -> bool:
    """Whether holding the child's values is evidence of a reference to the parent: not
    between numbers when the parent's are keys counted from 1 (`counted`), unless the
    names agree or the child names the parent in short (link_keys.names_in_short,
    names_key_in_short, names_key_and_role), and the measurement then decides."""
    if _numeric(child) and _numeric(parent) and counted:
        return (
            _named_in_full(child, parent, own)
            or names_key_in_short(child, parent)
            or names_key_and_role(child, parent)
        )
    return True


def asked_of_values(
    child: Column, parent: Column, own: frozenset[str], counted: bool
) -> tuple[int, float]:
    """How many values the two must share, and what share of the child's must be the
    parent's, for the pair to be measured: more where a short word (CODES_FOUND) or a role
    after it (CODES_SHARED too) is all that names one of the keys counted alike
    (_by_value_alone)."""
    if not (counted and _numeric(child)) or _named_in_full(child, parent, own):
        return MIN_SHARED, MIN_CONTAINMENT
    return (MIN_SHARED if names_key_in_short(child, parent) else CODES_SHARED), CODES_FOUND


def _name_candidates(
    columns: list[Column], known: set[tuple[int, int]], own: frozenset[str]
) -> list[tuple[int, int]]:
    """Integer keys whose names point at a parent key, compared on every value they
    hold: a small key (a game id of 1 to 4) holds values found everywhere, which the
    comparison by value set aside as widespread.

    Each column is read for numbers once, and only numbers are paired: read for every
    pair, 953 columns (127 tables of one JSON source) took four minutes of the link
    stage's fifteen, for 274 numbers and 25 parents among them."""
    numbers = [i for i, column in enumerate(columns) if _numeric(column)]
    parents = [j for j in numbers if columns[j].unique]
    found = [
        (i, j)
        for i in numbers
        for j in parents
        if (i, j) not in known
        and columns[i].table_id != columns[j].table_id
        and names_agree(columns[i], columns[j], own)
    ]
    # A name in short (link_keys.names_in_short) only for a column no name agrees with:
    # read by its table, it would pair with every number of the table it names.
    agreed = {i for i, _ in found}
    # Named by the word the parent's key is, where more is asked of the values for it (vsl
    # of vessel.vsl_id, hnd_a of handler.hnd_id: asked_of_values, unconfirm_counts): that
    # column of its table alone, as an agreeing name points at one.
    found += [
        (i, j)
        for i in numbers
        for j in parents
        if (i, j) not in known
        and columns[i].table_id != columns[j].table_id
        and (
            names_key_in_short(columns[i], columns[j]) or names_key_and_role(columns[i], columns[j])
        )
    ]
    return found + [
        (i, j)
        for i in numbers
        if i not in agreed
        for j in parents
        if (i, j) not in known
        and columns[i].table_id != columns[j].table_id
        and names_in_short(columns[i], columns[j])
    ]


def find_candidates(
    columns: list[Column], looked_up: Lookups | None = None
) -> tuple[list[Candidate], list[Candidate]]:
    """Child -> parent pairs across tables whose child values are contained in the parent.
    `looked_up`: pairs compared by the child's own sketch looked up in the parent (sketches
    too thin at a common level), in place of the sketches.

    Returns (keyed, partial): keyed pairs have a unique parent column; partial ones do
    not, and can only join as part of a composite key.
    """
    looked_up = looked_up or {}
    by_value: dict[str, list[int]] = defaultdict(list)
    for index, column in enumerate(columns):
        for value in column.values:
            by_value[value].append(index)
    pairs: set[tuple[int, int]] = set()
    for holders in by_value.values():
        for i in holders:
            for j in holders:
                if i != j and columns[i].table_id != columns[j].table_id:
                    pairs.add((i, j))
    keyed: list[Candidate] = []
    partial: list[Candidate] = []
    position = {str(c): i for i, c in enumerate(columns)}
    pairs |= {(position[c], position[p]) for c, p in looked_up if c in position and p in position}
    own = row_numbers(columns)
    # Every pair of numbers whose names point at the parent key, held values or not: a
    # small key's values are mostly too widespread to compare (a genre's 1 to 25), and
    # the one it shares by chance is no comparison (_compare_all compares them all).
    named = set(_name_candidates(columns, set(), own))
    counted = _counted(columns, pairs)
    for i, j in sorted(pairs | named):
        child, parent = columns[i], columns[j]
        # Keys counted from 1 contain one another by value alone (player 1..4000 within
        # event 1..40000), whether written as integers or as text: in a dense domain only
        # a name pointing at the key is evidence, and the measurement then decides.
        if not _by_value_alone(child, parent, own, j in counted):
            continue
        if (child.days or parent.days) and not (
            child.days and parent.days and names_agree(child, parent, own)
        ):
            # Days held alike say only that rows fell on the same days: a calendar's key
            # is named by each role referring to it (placed_day_key, sent_day_key of
            # day_key), and a reference so named is measured as any.
            continue
        if (str(child), str(parent)) in looked_up:
            shared, share = looked_up[(str(child), str(parent))]
        elif (i, j) in named and (i, j) in pairs:
            # Compared both ways, the better kept: a sketch tells a large key, every value
            # a small one most of whose values are too widespread to compare.
            shared, share = max(
                compare(child, parent), _compare_all(child, parent), key=lambda c: (c[1], c[0])
            )
        elif (i, j) in named:
            shared, share = _compare_all(child, parent)
        else:
            shared, share = compare(child, parent)
        least, most_of = asked_of_values(child, parent, own, j in counted)
        if share < most_of or shared < least:
            continue
        evidence = Evidence(
            child=str(child),
            parent=str(parent),
            shared=shared,
            containment=round(share, 4),
            sketch_level=child.shift
            if (str(child), str(parent)) in looked_up
            else max(child.shift, parent.shift),
        )
        (keyed if parent.unique else partial).append((child, parent, evidence))
    return keyed, partial


# Values that are a key's own past coincidence: this many of them or more, and at least this
# share of the values the child holds.
CODES_SHARED = 5
CODES_FOUND = 0.9
# Pairs that nothing but such codes suggests, at most a run: each is measured.
MAX_CODE_PAIRS = 200


def _values(column: Column) -> set[str]:
    """Every value the column's profile holds that is one of its own."""
    return {v.value for v in column.profile.values if column.keeps(v.value)}


def holds_codes(child: Column, parent: Column) -> bool:
    """Whether the child holds a small key's values past coincidence (CODES_SHARED,
    CODES_FOUND), both columns read whole: values of two characters or more, as A, B and C
    are in every list (and numbers only beside a name that asks for ones no measure holds:
    link_keys.names_key_and_role)."""
    if not (child.complete and parent.complete) or _numeric(child) != _numeric(parent):
        return False
    mine = _values(child)
    codes = sum(len(value.strip()) > 1 for value in mine & _values(parent))
    return codes >= CODES_SHARED and codes >= CODES_FOUND * len(mine)


def hub_candidates(
    columns: list[Column], known: Sequence[Candidate], own: frozenset[str] = frozenset()
) -> list[Candidate]:
    """The columns of text holding a small key's codes that comparison by value set aside as
    widespread (link_sketches.drop_widespread): a port's code in both ends of a route, both
    ports of a sailing and a haulier's base. A code many columns hold says nothing only
    while no table keys its rows by it; where one does, it is a hub's key every table names,
    as an identifier is. Compared on every value both hold: a column named for the key as
    any candidate is, one whose name does not say so only where it holds the key's codes
    past coincidence (holds_codes; MAX_CODE_PAIRS, the best contained first). The
    measurement then decides, and a parent of few keys that no name points at is left
    unconfirmed (LOW_CARDINALITY_PARENT). `known`: the candidates already found."""
    seen = {(str(child), str(parent)) for child, parent, _ in known}
    held = [_values(c) if c.complete and not c.days and not _numeric(c) else set() for c in columns]
    hubs = [j for j, c in enumerate(columns) if c.unique and held[j] - c.values]
    keys = set().union(*(held[j] for j in hubs))
    holders: dict[str, list[int]] = defaultdict(list)
    for i, values in enumerate(held):
        for value in values & keys:
            holders[value].append(i)
    named: list[Candidate] = []
    by_codes: list[Candidate] = []
    for j in hubs:
        parent = columns[j]
        met = Counter(i for value in held[j] for i in holders[value])
        for i, shared in sorted(met.items()):
            child, share = columns[i], shared / len(held[i])
            if child.table_id == parent.table_id or (str(child), str(parent)) in seen:
                continue
            if share < MIN_CONTAINMENT or shared < MIN_SHARED:
                continue
            candidate = (
                child,
                parent,
                Evidence(
                    child=str(child),
                    parent=str(parent),
                    shared=shared,
                    containment=round(share, 4),
                    sketch_level=0,
                ),
            )
            if names_agree(child, parent, own) or names_table_key(child.name, parent):
                named.append(candidate)
            elif holds_codes(child, parent):
                by_codes.append(candidate)
    by_codes.sort(key=lambda c: (-c[2].containment, -c[2].shared, c[2].child, c[2].parent))
    return [*named, *by_codes[:MAX_CODE_PAIRS]]


def composites(
    partial: list[Candidate],
    keyed: list[Candidate],
    reference: set[str],
    *,
    with_keys: bool = False,
    own: frozenset[str] = frozenset(),
) -> list[Relationship]:
    """Two or more columns of one reference table matched by distinct child columns of
    one child table.

    Without `with_keys`: non-unique columns, between tables no single column joins.
    With it: between tables a single column seemed to key, that column included. A
    column can look unique in the parent and still repeat (a product id reused across
    games); only measuring tells, and a composite whose column joins alone is dropped.

    Only reference tables qualify: between two large tables, shared code columns
    (status, OS, country) overlap without identifying a row.
    """
    keyed_tables = {(c.table_id, p.table_id) for c, p, _ in keyed}
    groups: dict[tuple[str, str], list[Candidate]] = defaultdict(list)
    for child, parent, evidence in [*partial, *keyed] if with_keys else partial:
        # A candidate here passed find_candidates (a part of counted keys included).
        if not _by_value_alone(child, parent, own, _dense(parent)):
            continue  # counts and sequence numbers overlap without identifying anything
        tables = (child.table_id, parent.table_id)
        if parent.table_id in reference and (tables in keyed_tables) == with_keys:
            groups[tables].append((child, parent, evidence))
    relationships = []
    for (child_table, parent_table), items in groups.items():
        items.sort(key=lambda x: (-x[2].containment, -x[2].shared))
        chosen: list[Candidate] = []
        for item in items:
            if all(item[0].name != c.name and item[1].name != p.name for c, p, _ in chosen):
                chosen.append(item)
            if len(chosen) == MAX_COMPOSITE:
                break
        if len(chosen) >= 2:
            relationships.append(
                Relationship(
                    child_table=child_table,
                    parent_table=parent_table,
                    pairs=[Pair(child=c.name, parent=p.name) for c, p, _ in chosen],
                    evidence=[e for _, _, e in chosen],
                )
            )
    return relationships


# A row's number within a document: its last number held by at most this share of the
# rows its first is (every document has a line 1, fewer a line 7).
LAST_NUMBER_SHARE = 0.75


def _numbers_rows(column: Column) -> bool:
    """Whether the column numbers rows within something else, as its values show:
    integers counted from 0 or 1, filling their range, repeated, and each number held by
    no more rows than the one before it (within a sample's spread, two standard
    deviations), the last by fewer than the first (LAST_NUMBER_SHARE): every invoice has
    a line 1, fewer a line 2. A level, a size or a code numbered alike (0 to 100, each
    as often) holds its numbers about evenly."""
    if column.unique or not _numeric(column) or not _dense(column):
        return False
    counts: dict[int, int] = {}
    for v in column.profile.values:
        if v.value.lstrip("-").isdigit():
            counts[int(v.value)] = v.count
    if len(counts) < 2 or min(counts) not in (0, 1):
        return False
    held = [counts[n] for n in sorted(counts)]
    falls = all(b <= a + 2 * a**0.5 + 1 for a, b in itertools.pairwise(held))
    return falls and held[-1] <= LAST_NUMBER_SHARE * held[0]


def _one_per_number(identifier: Column, number: Column) -> bool:
    """Whether the identifier's values repeat, row for row, no more often than a
    document's rows are numbered: its sampled rows per value at most the number's
    largest (an invoice of seven lines at most has no more than seven rows; a model's
    code held by a hundred rows each is no document)."""
    numbers = [int(v.value) for v in number.profile.values if v.value.lstrip("-").isdigit()]
    seen = identifier.profile
    return bool(numbers) and seen.non_null <= (max(numbers) + 1) * max(seen.distinct, 1)


def line_keys(
    partial: list[Candidate],
    keyed: list[Candidate],
    columns: list[Column],
    reference: set[str],
    own: frozenset[str] = frozenset(),
) -> list[Relationship]:
    """A child naming a parent's rows by the two columns that key them: an identifier
    repeated within the parent (an invoice's number, held by each of its lines) and the
    number of the row within it (the line's), both named alike in the child. Between
    large tables too, which composites leaves alone: the identifier holds many values
    (PARTIAL_PARENT_KEYS) whose names agree, not a code shared by chance, and the
    measurement decides whether the two key the parent. Both are what their values show:
    the number numbers rows (_numbers_rows), and the identifier repeats no more often
    than the number counts (_one_per_number). A reference table's composites
    are composites'. Neither parent column is a reference itself (`keyed`: a child of
    another table's key, an item or a store each line names): references alike in
    two tables name the same rows elsewhere, not each other's. One per pair of tables,
    the identifier best contained."""
    refers = {str(c) for c, _, _ in keyed}
    by_table: dict[str, list[Column]] = defaultdict(list)
    for column in columns:
        by_table[column.table_id].append(column)
    best: dict[tuple[str, str], tuple[Candidate, Column, Column, int, float]] = {}
    for child, parent, evidence in partial:
        if (
            parent.table_id in reference
            or child.days
            or parent.distinct < PARTIAL_PARENT_KEYS
            or str(parent) in refers
            or not names_agree(child, parent, own)
        ):
            continue
        for number in by_table[parent.table_id]:
            if (
                number is parent
                or str(number) in refers
                or number.distinct >= parent.distinct
                or not _numbers_rows(number)
                or not _one_per_number(parent, number)
            ):
                continue
            mine = next(
                (
                    c
                    for c in by_table[child.table_id]
                    if c is not child and names_agree(c, number, own)
                ),
                None,
            )
            if mine is None:
                continue
            shared, share = _compare_all(mine, number)
            if share < MIN_CONTAINMENT or shared < 1:
                continue
            tables = (child.table_id, parent.table_id)
            rank = (evidence.containment, evidence.shared, share)
            current = best.get(tables)
            if current is None or rank > (
                current[0][2].containment,
                current[0][2].shared,
                current[4],
            ):
                best[tables] = ((child, parent, evidence), mine, number, shared, share)
    return [
        Relationship(
            child_table=child.table_id,
            parent_table=parent.table_id,
            pairs=[
                Pair(child=child.name, parent=parent.name),
                Pair(child=mine.name, parent=number.name),
            ],
            evidence=[
                evidence,
                Evidence(
                    child=str(mine),
                    parent=str(number),
                    shared=shared,
                    containment=round(share, 4),
                    sketch_level=0,
                ),
            ],
        )
        for (child, parent, evidence), mine, number, shared, share in best.values()
    ]


def _compare_all(child: Column, parent: Column) -> tuple[int, float]:
    """compare() over every value the profiles hold, widespread ones included."""
    a = {v.value for v in child.profile.values if child.keeps(v.value)}
    b = {v.value for v in parent.profile.values if parent.keeps(v.value)}
    if not a:
        return 0, 0.0
    shared = len(a & b)
    return shared, shared / len(a)


def _without_redundant_composites(relationships: list[Relationship]) -> list[Relationship]:
    """A composite is kept only if none of its child columns joins the parent alone."""
    alone = {
        (r.child_table, r.parent_table, r.pairs[0].child)
        for r in relationships
        if len(r.pairs) == 1 and r.status == "join"
    }
    return [
        r
        for r in relationships
        if len(r.pairs) == 1
        or not any((r.child_table, r.parent_table, p.child) in alone for p in r.pairs)
    ]


def best_per_child(
    candidates: list[Candidate], arrays: frozenset[str] = frozenset()
) -> list[Relationship]:
    """One relationship per (child column, parent table): the best-contained parent column.
    Never one element position to another (element_position, `arrays` the tables of an
    array's elements: 46 arrays' _index joined to that of an array of one parent's 3
    elements); as a part of a composite key it may still be."""
    best: dict[tuple[str, str], Candidate] = {}
    for child, parent, evidence in candidates:
        if element_position(child, arrays) and element_position(parent, arrays):
            continue
        key = (str(child), parent.table_id)
        current = best.get(key)
        rank = (evidence.containment, evidence.shared)
        if current is None or rank > (current[2].containment, current[2].shared):
            best[key] = (child, parent, evidence)
    return [
        Relationship(
            child_table=child.table_id,
            parent_table=parent.table_id,
            pairs=[Pair(child=child.name, parent=parent.name)],
            evidence=[evidence],
        )
        for child, parent, evidence in best.values()
    ]


def key_sql(columns: list[str]) -> str:
    return key(columns).sql(dialect="trino")


def _and(where: str, conditions: list[Condition]) -> str:
    from core.knowledge.sql import typed

    clauses = [
        f"{ident(c.column)} = {typed(c.data_type, c.value).sql(dialect='trino')}"
        for c in conditions
    ]
    if not clauses:
        return where
    joined = " AND ".join(clauses)
    return f"{where} AND {joined}" if where else f" WHERE {joined}"


def _no_key(
    columns: list[str],
    marked: list[frozenset[str]],
    shapes: list[Shape | None],
    defined: list[frozenset[str]] | None = None,
) -> str:
    """Only SQL NULL prevents raw equality from matching.

    Marker, shape and source-meaning guesses are discovery inputs, never exclusions
    in the final cardinality proof. Even an approved missing meaning does not itself
    authorize excluding that value from a join.
    """
    return null_key(columns).sql(dialect="trino")


def _fanout_parts(
    rel: Relationship,
    where_child: str,
    where_parent: str,
    markers: Markers | None = None,
    shapes: dict[str, Shape | None] | None = None,
    rows: str = "cs",
    *,
    defined_values: DefinedValues | None = None,
) -> tuple[str, str, str]:
    """A pair's measurement in its parts: the child's rows read, their keys counted
    (from the rows read, named `rows`), and the parent's keys counted."""
    where_parent = _and(where_parent, rel.parent_conditions)
    child_db, child_table = rel.child_table.split(".", 1)
    parent_db, parent_table = rel.parent_table.split(".", 1)
    child_cols = [p.child for p in rel.pairs]
    parent_cols = [p.parent for p in rel.pairs]
    known = markers or {}
    marked = [
        known.get(rel.child_table, {}).get(p.child, frozenset())
        | known.get(rel.parent_table, {}).get(p.parent, frozenset())
        for p in rel.pairs
    ]
    defined = defined_values or {}
    codes = [
        defined.get(rel.child_table, {}).get(p.child, frozenset())
        | defined.get(rel.parent_table, {}).get(p.parent, frozenset())
        for p in rel.pairs
    ]
    shaped = shapes or {}
    child_shapes = [shaped.get(f"{rel.child_table}.{c}") for c in child_cols]
    parent_shapes = [shaped.get(f"{rel.parent_table}.{c}") for c in parent_cols]
    nulls = _no_key(child_cols, marked, child_shapes, codes)
    selected = ", ".join(ident(c) for c in child_cols)
    # SQL NULL cannot match. Every other raw value participates, including symbols.
    keyed = f"NOT ({_no_key(parent_cols, marked, parent_shapes, codes)})"
    where_parent = f"{where_parent} AND {keyed}" if where_parent else f" WHERE {keyed}"
    # The child side only estimates how much of it matches, so a bounded read will do;
    # the parent side is read whole, because a key must be unique across all of it.
    return (
        f"SELECT {selected} FROM {ident(child_db)}.{ident(child_table)}"
        f"{where_child} LIMIT {CHILD_MEASURE_ROWS}",
        f"SELECT CASE WHEN {nulls} THEN NULL ELSE {key_sql(child_cols)} END AS k, "
        f"count(*) AS f, count_if({nulls}) AS nulls FROM {rows} GROUP BY 1",
        f"SELECT {key_sql(parent_cols)} AS k, count(*) AS f "
        f"FROM {ident(parent_db)}.{ident(parent_table)}{where_parent} GROUP BY 1",
    )


def fanout_sql(
    rel: Relationship,
    where_child: str,
    where_parent: str,
    markers: Markers | None = None,
    shapes: dict[str, Shape | None] | None = None,
    *,
    defined_values: DefinedValues | None = None,
) -> str:
    """`shapes`: each column's shape ("table.column"), where it has one."""
    child, keys, parent = _fanout_parts(
        rel, where_child, where_parent, markers, shapes, defined_values=defined_values
    )
    return (
        f"WITH cs AS ({child}), c AS ({keys}), p AS ({parent}) "
        "SELECT coalesce(sum(c.f), 0), coalesce(sum(p.f), 0), "
        "coalesce(sum(CASE WHEN p.k IS NOT NULL THEN c.f END), 0), "
        "coalesce(sum(CASE WHEN c.k IS NOT NULL THEN p.f END), 0), "
        "coalesce(sum(c.f * p.f), 0), "
        "coalesce(max(CASE WHEN c.k IS NOT NULL THEN p.f END), 0), "
        "coalesce(max(CASE WHEN p.k IS NOT NULL THEN c.f END), 0), "
        "coalesce(sum(c.nulls), 0), "
        "coalesce(max(p.f), 0), "
        "coalesce(count_if(p.f > 1), 0) "
        "FROM c FULL OUTER JOIN p ON c.k = p.k"
    )


def batch_fanout_sql(
    rels: list[Relationship],
    filters: dict[str, str],
    markers: Markers | None = None,
    shapes: dict[str, Shape | None] | None = None,
    *,
    defined_values: DefinedValues | None = None,
) -> str:
    """The measurements of relationships to one parent key (fanout_sql's each), the
    parent read once: Trino plans a CTE where it is referenced, so every relation here
    is referenced once. A row per relationship (`n`, from 0) with its own figures, and
    one (`whole` = 1) with the parent's (batch_measurements reads them)."""
    reads, stacked, parent = [], [], ""
    for n, rel in enumerate(rels):
        child, keys, parent_read = _fanout_parts(
            rel,
            filters.get(rel.child_table, ""),
            filters.get(rel.parent_table, ""),
            markers,
            shapes,
            rows=f"cs{n}",
            defined_values=defined_values,
        )
        if parent and parent != parent_read:
            raise ValueError("A fan-out batch must use the same parent key and value policy.")
        parent = parent_read
        reads.append(f"cs{n} AS ({child}), c{n} AS ({keys})")
        stacked.append(f"SELECT {n} AS n, k, f, nulls FROM c{n}")
    return (
        f"WITH p AS ({parent}), "
        "pg AS (SELECT k, f, sum(f) OVER () AS total, max(f) OVER () AS widest, "
        "count_if(f > 1) OVER () AS repeated FROM p), "
        f"{', '.join(reads)}, c_all AS ({' UNION ALL '.join(stacked)}), "
        "j AS (SELECT c_all.n, c_all.k AS ck, c_all.f AS cf, c_all.nulls, pg.k AS pk, "
        "pg.f AS pf, pg.total, pg.widest, pg.repeated "
        "FROM c_all FULL OUTER JOIN pg ON c_all.k = pg.k) "
        "SELECT grouping(n), n, coalesce(sum(cf), 0), "
        "coalesce(sum(CASE WHEN pk IS NOT NULL THEN cf END), 0), "
        "coalesce(sum(CASE WHEN ck IS NOT NULL THEN pf END), 0), "
        "coalesce(sum(cf * pf), 0), "
        "coalesce(max(CASE WHEN ck IS NOT NULL THEN pf END), 0), "
        "coalesce(max(CASE WHEN pk IS NOT NULL THEN cf END), 0), "
        "coalesce(sum(nulls), 0), "
        "coalesce(max(total), 0), coalesce(max(widest), 0), coalesce(max(repeated), 0) "
        "FROM j GROUP BY GROUPING SETS ((n), ())"
    )


def batch_measurements(rows: list[list[str | None]], count: int) -> list[list[int]]:
    """batch_fanout_sql's rows as fanout_sql's row, one per relationship in its order."""
    whole = [1, 0] + [0] * 10
    by_n: dict[int, list[int]] = {}
    for row in rows:
        values = [int(v or 0) for v in row]
        if values[0] == 1:
            whole = values
        elif row[1] is not None:  # the parent's keys no child names: none of theirs
            by_n[values[1]] = values
    total, widest, repeated = whole[9:12]
    measured = []
    for n in range(count):
        child, matched, parent_matched, joined, most_parent, most_child, nulls = by_n.get(
            n, [0, n] + [0] * 10
        )[2:9]
        measured.append(
            [
                *(child, total, matched, parent_matched, joined),
                *(most_parent, most_child, nulls, widest, repeated),
            ]
        )
    return measured


# Two unique keys of one name are one subject's rows (a user and its 1:1 extension) when
# each holds nearly every key of the other.
MUTUAL = 0.9


def extends(child: str, parent: str) -> bool:
    """Whether one table's name extends the other's: user_detail, user_profile or
    user_ext of user (users), either way round."""

    for a, b in ((child.lower(), parent.lower()), (parent.lower(), child.lower())):
        if any(same_word(head, b) for head in _heads(a)):
            return True
    return False


def witnesses(relationships: list[Relationship]) -> set[frozenset[str]]:
    """Pairs of tables a third names by one column holding the same subject in both: a
    column of the name measured to repeat its keys (each event of a user: N:1) joined
    to both (the user master and its extension). Two lists numbered alike have none."""
    parents: dict[str, set[str]] = defaultdict(set)
    for r in relationships:
        if r.status != "join" or r.cardinality != "N:1" or len(r.pairs) != 1:
            continue
        if r.parent_conditions:
            continue
        [pair] = r.pairs
        if pair.child.lower() != pair.parent.lower():
            continue
        parents[f"{r.child_table}.{pair.child}"].add(r.parent_table)
    return {frozenset((a, b)) for held in parents.values() for a in held for b in held if a != b}


def two_own_keys(
    rel: Relationship,
    own: frozenset[str],
    rows: dict[str, int] | None = None,
    witnessed: set[frozenset[str]] | None = None,
) -> None:
    """A measured 1:1 between two columns of a name tables give their own row number
    (seq, id): a join only if each holds nearly every key of the other (the child's keys
    found in the parent, as many rows on both sides: `rows`, the tables' own counts, as
    the measurement reads a bounded part of the child) and something beside the values
    says they are one subject's rows: one table's name extends the other's (user_detail
    of user), or a third table names both by the column (`witnessed`: a user's events
    joined to the user master and to its extension). Values alone cannot tell such an
    extension from two lists numbered alike (status and grade, both 1 to 5): without
    either it stays a shared domain, for a person to decide."""
    m = rel.measurement
    if rel.status != "join" or rel.cardinality != "1:1" or m is None or len(rel.pairs) != 1:
        return
    [pair] = rel.pairs
    name = pair.child.lower()
    if name != pair.parent.lower() or name not in own:
        return
    child_size, parent_size = ((rows or {}).get(t) for t in (rel.child_table, rel.parent_table))
    if child_size and parent_size:
        alike = min(child_size, parent_size) / max(child_size, parent_size)
    else:
        alike = m.parent_matched_rows / m.parent_rows if m.parent_rows else 0.0
    mutual = m.named_containment >= MUTUAL and alike >= MUTUAL
    child_name, parent_name = rel.child_table.split(".")[-1], rel.parent_table.split(".")[-1]
    said = extends(child_name, parent_name) or (
        frozenset((rel.child_table, rel.parent_table)) in (witnessed or set())
    )
    if mutual and said:
        return
    rel.status = "shared_domain"
    rel.why = (
        f"두 테이블이 각자 행 번호를 같은 이름({pair.child})으로 매깁니다. 한 테이블이 다른 "
        "테이블의 확장(같은 대상의 행)인지 이름으로도 알 수 없어 잇지 않았습니다. 확장이라면 "
        "사람이 정해 주세요."
        if mutual
        else f"두 테이블이 각자 행 번호를 같은 이름({pair.child})으로 매기고, 키가 서로를 거의 "
        "다 덮지 않아 한쪽이 다른 쪽을 가리키지 않습니다."
    )


# A parent key all but unique (an hourly reading with the hour the clocks fall back read
# twice): a join, said so, where its repeats are few enough that a count through it
# multiplies almost nothing, and the rest is a clean reference. At most this share of the
# parent's distinct keys repeat (1 in 1,000: a child row naming one is counted twice, one
# in a thousand of the keys it may name), each at most NEAR_UNIQUE_REPEAT rows (one row
# more, never a fan-out), and at least NEAR_UNIQUE_FOUND of the child rows naming a key
# find it (the mutual-cover bar of two_own_keys, above MIN_CONTAINMENT: a near key needs
# the stronger evidence). The join carries how many keys repeat (JoinKnowledge.
# parent_repeats), and a question read through it says so (join.parent_repeats).
NEAR_UNIQUE_SHARE = 0.001
NEAR_UNIQUE_REPEAT = 2
NEAR_UNIQUE_FOUND = 0.9


def near_unique(m: Measurement) -> bool:
    """Whether the parent's key repeats, within NEAR_UNIQUE_SHARE of its keys and
    NEAR_UNIQUE_REPEAT rows a key, under a reference covering NEAR_UNIQUE_FOUND."""
    repeated = m.parent_duplicate_keys or 0
    most = m.max_rows_per_parent_key or 0
    if not repeated or most > NEAR_UNIQUE_REPEAT:
        return False
    keys = m.parent_rows - repeated * (NEAR_UNIQUE_REPEAT - 1)
    return (
        keys > 0
        and repeated <= NEAR_UNIQUE_SHARE * keys
        and (m.named_containment >= NEAR_UNIQUE_FOUND)
    )


def judge(rel: Relationship, m: Measurement) -> None:
    rel.measurement = m
    if m.child_matched_rows == 0:
        rel.status, rel.cardinality = "shared_domain", "unknown"
        return
    # One parent row per reference only if no key repeats in the whole parent: a key
    # the sampled child did not name may be named by the rest of it.
    one_parent = m.max_parent_rows_per_child_key <= 1 and (m.max_rows_per_parent_key or 0) <= 1
    one_child = m.max_child_rows_per_parent_key <= 1
    rel.cardinality = "1:1" if one_parent and one_child else "N:1" if one_parent else "N:M"
    # A join must find a parent for most child rows naming one (a row naming none is
    # optional, not missing); a few coincidental hits are not one.
    found = m.named_containment
    covered = found >= MIN_CONTAINMENT or (
        found >= PARTIAL_CONTAINMENT and m.parent_matched_rows >= PARTIAL_PARENT_KEYS
    )
    rel.status = "join" if one_parent and covered else "shared_domain"
    rel.inner_safe = m.child_containment >= INNER_SAFE
    repeated = m.parent_duplicate_keys or 0
    if not one_parent and near_unique(m):
        rel.status, rel.cardinality, rel.why = "join", "N:1", ""
        return
    if covered and not one_parent and repeated:
        rel.why = (
            f"{rel.parent_table}의 키 {repeated}개가 두 행 이상이라 한 행에 하나의 부모로 "
            f"잇지 않습니다 (한 키에 최대 {m.max_rows_per_parent_key}행)."
        )
    elif covered and not one_parent:
        rel.why = "자식 행의 키 하나에 부모 행이 여럿이라 한 행에 하나의 부모로 잇지 않습니다."
