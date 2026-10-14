"""Named sets of codes a dictionary lists, and the columns they are sets of (CodeSet).

A dictionary table (one small enough for the link stage to read whole) lists codes under
a key: the columns its code domains are conditions on (a group id, and the service a group
is of). The rows under one key are a set when a column names it alike on each of its rows
(the group's name: what a question calls it), and each code is a member on the
days between two of its date columns where the dictionary has such a pair (`valid`: on
every row the first is no later than the last, and most rows hold the analysis's day).

A set is of a column whose code domain is the set's (the same dictionary's code column,
the domain's conditions among the set's key): the link stage found the column's values in
that dictionary, and a profile's sample, missing a rare code, does not take the set off it
(2026-10-04: two of four tables of one template lost it so). It is of any other column
whose values (all of them, as profiled) hold at least OVERLAP of its codes, PRESENT of
them at least: the column speaks the set's vocabulary. A code no row happens to carry
says nothing against it, so the measure is of the set's codes, not the column's values.
Codes that are short numbers (a level, a count of days) are in any numeric column and tie
a set to nothing (link.short_numbers).

Measured over one warehouse's dictionary (68 keys): its country sets attach to every
country column (11 of 12 codes at least) and to no other; OVERLAP is a heuristic, a
person attaches or detaches a set (edit.CodeSetAttach / CodeSetDetach).

A table its family tells apart by a scope value (knowledge/discriminator.py: the game a
member's rows are of) reads the sets keyed by that value: a set keyed by another member's
value is that member's, and of the sets one name calls, the one keyed by its own value is
the one it means (by_scope).
"""

import re
from collections import Counter, defaultdict
from datetime import date

from core.analysis.link_columns import DATE_SHARE, dated_share
from core.analysis.link_dictionaries import short_numbers
from core.analysis.profile import TableProfile
from core.knowledge.identifiers import column_parts
from core.knowledge.model import CodeDomain, CodeSet, KnowledgeSnapshot

OVERLAP = 0.75
PRESENT = 3
# The share of a dictionary's rows a pair of date columns must hold the analysis's day
# between to be when its codes are members (not when a row was written and changed).
VALID_SHARE = 0.5
_HANGUL = re.compile(r"[가-힣]")

Row = list[str | None]


def code_sets(
    domains: list[CodeDomain],
    profiles: dict[str, TableProfile],
    rows: dict[str, list[Row]],
    day: date,
    coded: dict[tuple[str, str], str] | None = None,
) -> list[CodeSet]:
    """The sets each dictionary the code domains are of lists, each attached to the
    columns of the other profiled tables of its domain (`coded`: (table, column) -> the
    domain id), or holding its codes."""
    found: list[CodeSet] = []
    for table_id in sorted({d.table for d in domains}):
        dictionary, listed = profiles.get(table_id), rows.get(table_id)
        if dictionary is not None and listed:
            of = [d for d in domains if d.table == table_id]
            found += _sets_of(table_id, dictionary, listed, of, day)
    by_id = {d.id: d for d in domains}
    return [
        s.model_copy(update={"columns": _columns(s, profiles, by_id, coded or {})}) for s in found
    ]


def _sets_of(
    table_id: str, dictionary: TableProfile, rows: list[Row], domains: list[CodeDomain], day: date
) -> list[CodeSet]:
    at = {c.name: i for i, c in enumerate(dictionary.columns)}
    [(code_column, _)] = Counter(d.code_column for d in domains).most_common(1)
    keys = sorted({c for d in domains for c, _ in d.conditions} & set(at), key=at.__getitem__)
    if code_column not in at or not keys:
        return []
    groups: dict[tuple[str, ...], list[Row]] = defaultdict(list)
    for row in rows:
        key = tuple(row[at[c]] for c in keys)
        if row[at[code_column]] is not None and all(v is not None for v in key):
            groups[tuple(v for v in key if v is not None)].append(row)
    valid = _valid(dictionary, rows, at, day)
    named = _name_column(dictionary, groups, at, {code_column, *keys, *(valid or ())})
    if named is None:
        return []
    found = []
    for key, members in sorted(groups.items()):
        codes = sorted({c for r in members if (c := r[at[code_column]]) is not None})
        if len(codes) < 2 or short_numbers(codes):
            continue
        found.append(
            CodeSet(
                id=f"{table_id}#" + ",".join(f"{c}={v}" for c, v in zip(keys, key, strict=True)),
                name=members[0][at[named]] or "",
                table=table_id,
                code_column=code_column,
                key=list(zip(keys, key, strict=True)),
                valid=valid,
                codes=codes,
            )
        )
    return found


def _day(value: str | None) -> str | None:
    digits = re.sub(r"\D", "", (value or "")[:10])
    return digits if len(digits) == 8 else None


def _valid(
    dictionary: TableProfile, rows: list[Row], at: dict[str, int], day: date
) -> tuple[str, str] | None:
    """The date columns each code is a member between: of the pairs no row orders the
    other way, the one holding `day` on most rows, VALID_SHARE of them at least. Never a
    partition key: a dictionary loaded each day holds that day on every row, which says
    when it was loaded, not since when a code belongs."""
    loaded = set(dictionary.partition.last) if dictionary.partition else set()
    dated = [
        c.name for c in dictionary.columns if dated_share(c) >= DATE_SHARE and c.name not in loaded
    ]
    today = day.strftime("%Y%m%d")
    best: tuple[float, tuple[str, str]] | None = None
    for first in dated:
        for last in dated:
            if first == last:
                continue
            spans = [(_day(r[at[first]]), _day(r[at[last]])) for r in rows]
            spans = [(a, b) for a, b in spans if a is not None and b is not None]
            if not spans or any(a > b for a, b in spans):
                continue
            share = sum(a <= today <= b for a, b in spans) / len(rows)
            if share >= VALID_SHARE and (best is None or share > best[0]):
                best = (share, (first, last))
    return best[1] if best else None


def _name_column(
    dictionary: TableProfile,
    groups: dict[tuple[str, ...], list[Row]],
    at: dict[str, int],
    taken: set[str],
) -> str | None:
    """The column naming each set: text alike on every row of a set, not alike across
    them, preferably Korean (as assemble.label_column names a code)."""
    best: tuple[tuple[float, int], str] | None = None
    for column in dictionary.columns:
        if column.name in taken:
            continue
        names = []
        for members in groups.values():
            held = {r[at[column.name]] for r in members}
            if len(held) != 1 or None in held:
                break
            names.append(held.pop() or "")
        else:
            if len(set(names)) < 2 or all(n.lstrip("-").replace(".", "").isdigit() for n in names):
                continue
            korean = sum(bool(_HANGUL.search(n)) for n in names) / len(names)
            rank = (korean, len(set(names)))
            if best is None or rank > best[0]:
                best = (rank, column.name)
    return best[1] if best else None


def _of_set(code_set: CodeSet, domain: CodeDomain | None) -> bool:
    """Whether a column of `domain` is of the set: the same dictionary's code column, each
    of the domain's conditions one of the set's key."""
    return (
        domain is not None
        and domain.table == code_set.table
        and domain.code_column == code_set.code_column
        and set(domain.conditions) <= set(code_set.key)
    )


def _columns(
    code_set: CodeSet,
    profiles: dict[str, TableProfile],
    domains: dict[str, CodeDomain],
    coded: dict[tuple[str, str], str],
) -> list[str]:
    members = set(code_set.codes)
    attached = []
    for table_id, profile in sorted(profiles.items()):
        if table_id == code_set.table:
            continue
        for column in profile.columns:
            domain = coded.get((table_id, column.name))
            if domain is not None and _of_set(code_set, domains.get(domain)):
                attached.append(f"{table_id}.{column.name}")
                continue
            if not column.values_complete:
                continue
            held = members & {v.value for v in column.listed()}
            if len(held) >= PRESENT and len(held) / len(members) >= OVERLAP:
                attached.append(f"{table_id}.{column.name}")
    return attached


def by_scope(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """Each set kept on the columns of a table with a scope value only where it is that
    table's: not keyed by another member's value, and of the sets one name calls, the
    one keyed by its own value where there is one."""
    own = {t.id: {v.value for v in t.scope_values} for t in snapshot.tables if t.scope_values}
    anyone = set().union(*own.values()) if own else set()

    def keyed(code_set: CodeSet) -> set[str]:
        return {v for _, v in code_set.key}

    def kept(code_set: CodeSet, column: str) -> bool:
        values = own.get(column_parts(column)[0])
        if not values:
            return True
        if keyed(code_set) & (anyone - values):
            return False  # another member's
        return bool(keyed(code_set) & values) or not any(
            other.name == code_set.name and keyed(other) & values and column in other.columns
            for other in snapshot.code_sets
        )

    sets = [
        s.model_copy(update={"columns": [c for c in s.columns if kept(s, c)]})
        for s in snapshot.code_sets
    ]
    return snapshot.model_copy(update={"code_sets": sets})
