"""Pairs that only a short word or a list's codes suggest (part of link, step 2), beside
those the values and whole names find and never in their place. Two kinds of column hold a
key's values and are not seen to by link_relationships.find_candidates:

- numbers counted alike in every table (a vessel's 1 to 9), in a schema whose names are
  written short: vsl, of vessel.vsl_id, and snd_cln, of clnt.cln_no;
- the codes of a list many columns name (a port's), held so widely that comparing by value
  sets them aside (link_sketches.drop_widespread).

Each is compared on every value both hold and measured as any candidate is. One the
measurement bears out is a join where the child's name says it is this parent's
(link_relationships.points_at), and is else kept for a person to confirm (SHORT_NAME,
CODES_ALONE); one it does not is nothing, neither a join nor an axis. One that could not be
measured is kept as failed, as any pair is.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from itertools import combinations

from core.analysis.link_columns import Column
from core.analysis.link_keys import _counts_rows, _numeric, names_agree
from core.analysis.link_relationships import (
    CODES_ALONE,
    CODES_FOUND,
    PARENTS_ALIKE,
    SHORT_NAME,
    Candidate,
    Evidence,
    Relationship,
    _compare_all,
    _numbers_rows,
    holds_codes,
    listed,
    points_at,
)
from core.analysis.link_short_names import Said, ShortNames
from core.analysis.link_sketches import MIN_SHARED, Lookups, compare

# Pairs suggested a run, at most, those a name says first and the best contained of them:
# each is measured, a child's rows read. Of them, those nothing but codes suggests. How many
# were left out is logged (link's stage lines).
MAX_SUGGESTED = 500
MAX_CODE_PAIRS = 200

# (child column, parent table) and (child column, parent column), each written in full.
Pairs = Collection[tuple[str, str]]


def short_named(
    columns: list[Column], paired: Pairs, names: ShortNames
) -> list[tuple[Column, Column]]:
    """Columns of numbers named by the word another table's key is, a role perhaps before it
    (vsl, snd_cln), and not already paired with that table. Never a row's number within its
    document or its order (_numbers_rows, _counts_rows: an invoice's line is no production
    line), nor a word with more after it (link_relationships.points_at)."""
    numbers = [c for c in columns if _numeric(c) and not c.days]
    children = [c for c in numbers if not _numbers_rows(c)]
    by_letter: dict[str, list[Column]] = defaultdict(list)
    for parent in numbers:
        if parent.unique:
            for letter in names.begins(parent):
                by_letter[letter].append(parent)
    found = []
    for child in children:
        near = {
            str(parent): parent
            for letter in {word[:1] for word in child.name.lower().split("_")}
            for parent in by_letter[letter]
        }
        for _, parent in sorted(near.items()):
            if child.table_id == parent.table_id or (str(child), parent.table_id) in paired:
                continue
            said, follows = names.says(child, parent)
            if (
                said is not Said.NOTHING
                and not follows
                # A table of one word named in full is read by its name as ever: open_shops
                # says how many shops, as a shop's own name would.
                and (said is Said.WHOLE or names.in_short(parent))
                and not _counts_rows(child, parent)
            ):
                found.append((child, parent))
    return found


def _evidence(child: Column, parent: Column, shared: int, share: float) -> Evidence:
    return Evidence(
        child=str(child),
        parent=str(parent),
        shared=shared,
        containment=round(share, 4),
        sketch_level=max(child.shift, parent.shift),
    )


def _coded(
    columns: list[Column], paired: Pairs, names: ShortNames
) -> tuple[list[Candidate], list[Candidate]]:
    """The columns of text holding codes a table keys its rows by, of those no comparison by
    value sees, a code many columns hold saying nothing where no table keys its rows by it:
    those whose name says something of the table, and those whose name does not. A hub is a
    table's key by its name (ShortNames.keys_table), or its one column no row repeats: a
    city each service center happens to have alone keys no city."""
    held = [listed(c) if c.complete and not c.days and not _numeric(c) else set() for c in columns]
    alone = Counter(c.table_id for c in columns if c.unique)
    hubs = [
        j
        for j, c in enumerate(columns)
        if c.unique and held[j] - c.values and (names.keys_table(c) or alone[c.table_id] == 1)
    ]
    keys: set[str] = set().union(*(held[j] for j in hubs))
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
            if (
                child.table_id == parent.table_id
                or (str(child), parent.table_id) in paired
                or share < CODES_FOUND
                or shared < MIN_SHARED
            ):
                continue
            candidate = (child, parent, _evidence(child, parent, shared, share))
            if points_at(child, parent, names):
                named.append(candidate)
            elif holds_codes(child, parent):
                by_codes.append(candidate)
    return named, by_codes


def suggestions(
    columns: list[Column],
    paired: Pairs,
    names: ShortNames,
    numbers: Sequence[tuple[Column, Column]],
    looked_up: Lookups | None = None,
) -> tuple[list[Candidate], int]:
    """The pairs to measure (module docstring), MAX_SUGGESTED at most, and how many more there
    were. `paired`: each child column already compared with a table; `numbers`: short_named's,
    `looked_up` where their sketches were too thin."""
    named: list[Candidate] = []
    for child, parent in numbers:
        shared, share = (looked_up or {}).get((str(child), str(parent))) or max(
            compare(child, parent), _compare_all(child, parent), key=lambda c: (c[1], c[0])
        )
        if shared >= MIN_SHARED and share >= CODES_FOUND:
            named.append((child, parent, _evidence(child, parent, shared, share)))
    coded, by_codes = _coded(columns, paired, names)

    def best(candidates: list[Candidate]) -> list[Candidate]:
        return sorted(
            candidates, key=lambda c: (-c[2].containment, -c[2].shared, c[2].child, c[2].parent)
        )

    kept = [*best([*named, *coded]), *best(by_codes)[:MAX_CODE_PAIRS]][:MAX_SUGGESTED]
    return kept, len(named) + len(coded) + len(by_codes) - len(kept)


def settle(
    relationships: list[Relationship],
    suggested: Pairs,
    columns: list[Column],
    names: ShortNames,
    own: frozenset[str] = frozenset(),
    declared: Sequence[Relationship] = (),
) -> list[Relationship]:
    """The relationships once measured, what was only suggested told from what was found
    (module docstring): run before the other rules read what joins what, so that no pair
    left unconfirmed here speaks for or against another.
    - A word that names two tables of different words alike (a visit's cln: a client's, or a
      clinic's) says neither, whatever joins the two.
    - Two masters numbered alike hold one another's keys (contract.contract_cd, C0001 to
      C0080, of customer.customer_cd, C0001 to C0200), and joined would be read as one
      subject, each other's children theirs: however found, unconfirmed unless `declared` or
      their names agree (link_keys.names_agree, with `own`)."""
    by = {str(c): c for c in columns}
    said = {
        (f"{d.child_table}.{p.child}", f"{d.parent_table}.{p.parent}")
        for d in declared
        if len(d.pairs) == 1
        for p in d.pairs
    }
    kept = []
    told: dict[str, list[tuple[Relationship, Column]]] = defaultdict(list)
    for rel in relationships:
        ids = [
            (f"{rel.child_table}.{p.child}", f"{rel.parent_table}.{p.parent}") for p in rel.pairs
        ]
        if len(ids) != 1 or rel.parent_conditions or ids[0] not in suggested:
            kept.append(rel)
            if len(ids) == 1 and rel.status == "join" and not rel.parent_conditions:
                child, parent = by.get(ids[0][0]), by.get(ids[0][1])
                if child is None or parent is None or ids[0] in said:
                    continue
                if names.of_two_tables(child, parent) and not names_agree(child, parent, own):
                    rel.status = "shared_domain"
                    rel.why = SHORT_NAME if _numeric(child) else CODES_ALONE
                elif points_at(child, parent, names):
                    told[str(child)].append((rel, parent))
            continue
        m = rel.measurement
        if rel.status == "join" and m is not None:
            if m.named_containment < CODES_FOUND:
                continue
            child, parent = by[ids[0][0]], by[ids[0][1]]
            if points_at(child, parent, names):
                told[str(child)].append((rel, parent))
            else:
                rel.status = "shared_domain"
                rel.why = SHORT_NAME if _numeric(child) else CODES_ALONE
        elif rel.status == "shared_domain":
            continue  # measured, and not borne out
        kept.append(rel)
    for child_id, parents in told.items():
        if any(not names.of_one_word(a, b) for (_, a), (_, b) in combinations(parents, 2)):
            for rel, parent in parents:
                if (child_id, str(parent)) in suggested:
                    rel.status, rel.why = "shared_domain", PARENTS_ALIKE
    return kept
