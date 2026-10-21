"""Link's work over a thousand candidate columns grows with what the columns share, not
with every pair of them: counted in calls, not timed (a CI runner's speed varies).

2026-10-11: a JSON source of 127 tables (953 candidate columns, 71 dictionaries) ran out
the link stage's fifteen minutes in CPU alone. Each column was read for numbers once for
every other column (four minutes), and every dictionary's groups were sorted again for
every child column.
"""

import pytest

from core.analysis import link_relationships
from core.analysis.link_columns import candidate_columns
from core.analysis.link_dictionaries import scoped_candidates
from core.analysis.link_keys import _numeric, names_agree, row_numbers
from core.analysis.link_relationships import _name_candidates
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount

TABLES = 100


def column(name, values, *, type_="string"):
    return ColumnProfile(
        name=name,
        type=type_,
        non_null=len(values),
        distinct=len(values),
        values_complete=True,
        values=[ValueCount(value=v, count=1) for v in values],
    )


def table(name, columns, rows=1000):
    return TableProfile(
        database="db",
        table=name,
        status="profiled",
        partition_rows=rows,
        sample_rows=rows,
        columns=columns,
    )


def wide() -> list[TableProfile]:
    """A hundred tables of ten candidate columns each: a row number of its own, a
    reference to the table before it (the first to the last), both numbers, and eight
    codes of one game (text)."""
    profiles = []
    for n in range(TABLES):
        own = [str(1000 * n + k) for k in range(1, 21)]
        m = (n - 1) % TABLES
        before = [str(1000 * m + k) for k in range(1, 21, 2)]
        codes = [column(f"code_{c}", [f"g{n}c{c}v{k}" for k in range(5)]) for c in range(8)]
        profiles.append(
            table(
                f"t{n:03}",
                [
                    column("id", own, type_="bigint"),
                    column(f"t{m:03}_id", before, type_="bigint"),
                    *codes,
                ],
            )
        )
    return profiles


@pytest.fixture(scope="module")
def columns():
    found = candidate_columns(wide())
    assert len(found) == 10 * TABLES
    return found


def test_each_column_is_read_for_numbers_once_and_only_numbers_are_paired(columns, monkeypatch):
    own = row_numbers(columns)
    numbers = [i for i, c in enumerate(columns) if _numeric(c)]
    parents = [j for j in numbers if columns[j].unique]
    calls = {"numeric": 0, "names": 0}

    def numeric(c):
        calls["numeric"] += 1
        return _numeric(c)

    def agree(child, parent, own_names=frozenset({"id"})):
        calls["names"] += 1
        return names_agree(child, parent, own_names)

    monkeypatch.setattr(link_relationships, "_numeric", numeric)
    monkeypatch.setattr(link_relationships, "names_agree", agree)
    found = _name_candidates(columns, set(), own)

    # Read once a column, not once a pair (a million reads, minutes of the stage).
    assert calls["numeric"] == len(columns)
    assert calls["names"] <= len(numbers) * len(parents) < len(columns) ** 2 // 20
    # Every reference to the table before it, child first, in the order of the columns.
    expected = [
        (i, j)
        for i in numbers
        for j in parents
        if columns[i].table_id != columns[j].table_id and names_agree(columns[i], columns[j], own)
    ]
    assert found == expected
    assert len(found) == TABLES
    assert all(
        (columns[i].name, columns[j].name) == (f"{columns[j].table}_id", "id") for i, j in found
    )


class Asked(dict):
    """The held values, counting each read of them: tie_break reads them once for each
    group it ranks for a child."""

    asked = 0

    def get(self, key, default=None):
        self.asked += 1
        return super().get(key, default)


def test_a_child_ranks_only_the_dictionary_groups_holding_its_values(columns):
    # A dictionary of 300 games' codes and their labels: 300 groups (a game's codes).
    games = 300
    # Each game lists "unset" too: a code repeated across the groups, as a dictionary's
    # are (a code column no value repeats in is the table's own key, no list of codes).
    rows = [
        [f"game{g}", f"g{g}c{c}v{k}", f"label {g} {c} {k}"]
        for g in range(games)
        for c in range(8)
        for k in range(5)
    ] + [[f"game{g}", "unset", f"label {g} unset"] for g in range(games)]
    dictionary = table(
        "codes",
        [
            column("game", [f"game{g}" for g in range(games)]),
            column("code", sorted({r[1] for r in rows})),
            column("label", sorted({r[2] for r in rows})),
        ],
        rows=len(rows),
    )
    held = Asked({"db.other": set()})  # not empty: none given is none held
    found = scoped_candidates(columns, dictionary, rows, set(), held=held)

    children = [c for c in columns if c.name.startswith("code_") and int(c.table[1:]) < games]
    # Each code column is one game's codes: joined within that game's group.
    assert len(found) == len(children) == 8 * TABLES
    assert all(
        r.parent_conditions[0].value == f"game{int(r.child_table.split('.t')[1])}"
        and r.pairs[0].parent == "code"
        for r in found
    )
    # One group ranked for each child (the one holding its values), not all 300 of them
    # for every child (240,000).
    assert held.asked == len(children)
