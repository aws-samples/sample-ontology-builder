import re
from collections import Counter

import pytest
import sqlglot

from core.analysis.athena import QueryResult
from core.analysis.link import discover
from core.analysis.link_columns import candidate_columns
from core.analysis.link_dates import align
from core.analysis.link_relationships import (
    Measurement,
    Pair,
    Relationship,
    fanout_sql,
    judge,
)
from core.analysis.link_sketches import hash64, sketch_limit, sketch_sql
from core.analysis.profile import ColumnProfile, PartitionPin, TableProfile, ValueCount


def column(name, values, *, counts=None, type_="string", complete=True, non_null=None):
    counts = counts or [1] * len(values)
    return ColumnProfile(
        name=name,
        type=type_,
        non_null=non_null if non_null is not None else sum(counts),
        distinct=len(values),
        values_complete=complete,
        values=[ValueCount(value=v, count=c) for v, c in zip(values, counts, strict=True)],
    )


def table(name, columns, *, rows=None, partitioned=False, database="db"):
    return TableProfile(
        database=database,
        table=name,
        status="profiled",
        partition_rows=rows,
        sample_rows=rows or 100,
        partition=PartitionPin(values={"dt": "2026-09-01"}, partition_count=1, first={}, last={})
        if partitioned
        else None,
        columns=columns,
    )


COUNTRIES = ["KR", "JP", "US", "PH", "AU", "HK", "ID", "TW"]
COUNTRY = table(
    "country", [column("code", COUNTRIES), column("name", [f"n{c}" for c in COUNTRIES])], rows=8
)
SALES = table(
    "sales",
    [
        column("country_cd", ["KR", "JP", "US", "PH", "_"], counts=[40, 30, 20, 9, 1]),
        column("paid_dt", ["2026-09-01", "2026-09-02", "2026-09-03"], counts=[30, 30, 40]),
        column("flag", ["0", "1"], counts=[50, 50]),
    ],
    rows=100,
    partitioned=True,
)


def no_query(sql):
    raise AssertionError("no query expected offline")


def offline(profiles):
    return discover(profiles, {}, no_query, measure=False).relationships


def test_codes_join_their_unique_master_column():
    [rel] = [r for r in offline([COUNTRY, SALES]) if r.parent_table == "db.country"]

    assert (rel.child_table, rel.pairs) == ("db.sales", [Pair(child="country_cd", parent="code")])
    assert rel.evidence[0].containment == 1.0  # "_" means no value; it is not compared


def test_dates_and_non_key_values_are_not_join_candidates():
    names = {c.name for c in candidate_columns([SALES])}
    assert "paid_dt" not in names
    assert {"country_cd", "flag"} <= names


def test_widespread_values_are_ignored():
    many = [table(f"t{i}", [column("flag", ["0", "1", f"v{i}"])], rows=3) for i in range(8)]
    assert offline(many) == []


def test_structural_parent_candidate_with_one_key_is_still_measured():
    parent = table("parent", [column("_record_id", ["opaque"])], rows=1)
    child = table("child", [column("_parent_id", ["opaque"], counts=[3])], rows=3)
    candidate = Relationship(
        child_table="db.child",
        parent_table="db.parent",
        pairs=[Pair(child="_parent_id", parent="_record_id")],
        evidence=[],
    )
    called = []

    def query(sql):
        called.append(sql)
        return QueryResult([], [[3, 1, 3, 1, 3, 1, 3, 0, 1, 0]], 0)

    [rel] = discover([parent, child], {}, query, provided=[candidate]).relationships
    assert called and rel.status == "join" and rel.cardinality == "N:1"
    assert rel.verification is not None and rel.verification.all_child_rows_matched is True
    assert candidate.status == "unmeasured"
    [bad] = discover(
        [parent, child],
        {},
        lambda _: QueryResult([], [[3, 2, 3, 2, 6, 2, 3, 0, 2, 1]], 0),
        provided=[candidate],
    ).relationships
    assert bad.status != "join"


def test_a_parent_must_be_unique():
    # Both sides repeat their values: neither is a key of its table.
    left = table("a", [column("code", ["x1", "x2", "x3"], counts=[5, 5, 5])], rows=15)
    right = table("b", [column("code", ["x1", "x2", "x3"], counts=[2, 2, 2])], rows=6)
    assert offline([left, right]) == []


def test_codes_of_one_group_in_a_dictionary_table():
    dictionary = table(
        "codes",
        [
            column("group_id", ["G1", "G2"], counts=[3, 3]),
            column("code", ["A", "B", "C"], counts=[2, 2, 2]),
            column("label", ["a1", "b1", "c1", "a2", "b2", "c2"]),
        ],
        rows=6,
    )
    fact = table(
        "user",
        [column("user_type_cd", ["A", "B"], counts=[5, 5])],
        rows=10,
        partitioned=True,
    )
    rows = [
        ["G1", "A", "a1"],
        ["G1", "B", "b1"],
        ["G2", "A", "a2"],
        ["G2", "B", "b2"],
        ["G2", "C", "c2"],
        ["G1", "C", "c1"],
    ]

    def query(sql):
        if sql.startswith("SELECT CAST"):
            return QueryResult(["group_id", "code", "label"], rows, 0)
        return QueryResult([], [["0"] * 10], 0)

    rels = discover([dictionary, fact], {}, query).relationships
    [scoped] = [r for r in rels if r.parent_conditions]
    assert scoped.pairs == [Pair(child="user_type_cd", parent="code")]
    assert scoped.parent_conditions[0].column == "group_id"
    sql = fanout_sql(scoped, "", "")
    assert '"group_id" = \'G' in sql
    sqlglot.parse_one(sql, dialect="trino")


def _numbered(groups: dict[str, list[str]], held: list[str]):
    """A dictionary of numbered codes under group ids, and a column holding `held`."""
    rows = [[g, code, f"{g}-{code}"] for g, codes in groups.items() for code in codes]
    codes = Counter(r[1] for r in rows)  # a code repeats across groups: no plain key
    dictionary = table(
        "codes",
        [
            column("group_id", list(groups), counts=[len(c) for c in groups.values()]),
            column("code", sorted(codes), counts=[codes[c] for c in sorted(codes)]),
            column("label", [r[2] for r in rows]),
        ],
        rows=len(rows),
    )
    fact = table(
        "user", [column("market_cd", held, counts=[5] * len(held))], rows=50, partitioned=True
    )

    def query(sql):
        if sql.startswith("SELECT CAST"):
            return QueryResult(["group_id", "code", "label"], rows, 0)
        return QueryResult([], [["0"] * 10], 0)

    found = discover([dictionary, fact], {}, query)
    return [r for r in found.relationships if r.parent_conditions], found.ambiguous_domains


def test_numbers_two_groups_hold_alike_take_no_group_and_one_group_alone_s_take_it():
    """Numbers are codes of many groups (10001): a column of them takes the group only
    where the evidence picks it, never the first or the smallest; else no domain, said."""
    held = ["10001", "10002", "99999"]
    rels, said = _numbered(
        {"G1": [*held, "10003", "10004"], "G2": [*held, "10005"], "G3": ["20001", "20002"]},
        held,
    )
    assert rels == [] and said == ["link.domain_ambiguous db.user.market_cd"]
    # Two of three held by the other: 3 of 3 is not surely above it either.
    rels, said = _numbered({"G1": [*held, "10003"], "G2": ["10001", "10002", "10007"]}, held)
    assert rels == [] and said == ["link.domain_ambiguous db.user.market_cd"]
    # One group alone holds them.
    rels, said = _numbered({"G1": [*held, "10003"], "G2": ["10003", "20001", "20002"]}, held)
    assert [r.parent_conditions[0].value for r in rels] == ["G1"] and said == []
    # A code of digits held whole by one group and once by another (an OS-use type, 5 of
    # 5 against 1 of 5): picked.
    types = ["11000", "10100", "11010", "10010", "10110"]
    rels, said = _numbered({"G1": [*types, "10000"], "G2": ["11000", "30001", "30002"]}, types)
    assert [r.parent_conditions[0].value for r in rels] == ["G1"] and said == []


def _hierarchy(subs: list[str]):
    """A dictionary of two levels, a type over its sub-groups: type A's sub X lists the
    column's numbers (rows 0..2), sub Y two more; type B shares one code with A (no
    plain key) and none of the column's."""
    rows = [
        ["A", subs[0], "10001", "a1"],
        ["A", subs[0], "10002", "a2"],
        ["A", subs[0], "99999", "a9"],
        ["A", subs[1], "10003", "a3"],
        ["A", subs[1], "10004", "a4"],
        ["B", subs[2], "10003", "b3"],
        ["B", subs[2], "20001", "b1"],
    ]
    codes = Counter(r[2] for r in rows)
    dictionary = table(
        "codes",
        [
            column("type_id", ["A", "B"], counts=[5, 2]),
            column("sub", subs, counts=[3, 2, 2]),
            column("code", sorted(codes), counts=[codes[c] for c in sorted(codes)]),
            column("label", [r[3] for r in rows]),
        ],
        rows=len(rows),
    )
    held = ["10001", "10002", "99999"]
    fact = table("user", [column("market_cd", held, counts=[5] * 3)], rows=50, partitioned=True)

    def query(sql):
        if sql.startswith("SELECT CAST"):
            return QueryResult(["type_id", "sub", "code", "label"], rows, 0)
        return QueryResult([], [["0"] * 10], 0)

    found = discover([dictionary, fact], {}, query)
    rels = [r for r in found.relationships if r.parent_conditions]
    return [(c.column, c.value) for r in rels for c in r.parent_conditions], found.ambiguous_domains


def test_a_level_over_or_under_the_picked_group_reading_the_same_rows_is_no_rival():
    """Type A and its sub X read the very same rows (labels) for the column's numbers:
    the one picked by rank is taken, the other no rival. Picked the smaller (X, both
    named alike), A over it reads the same rows; picked A (its id preferred over X's
    display name), X under it reads them too."""
    picked, said = _hierarchy(["X1", "Y1", "Z1"])
    assert picked == [("sub", "X1")] and said == []
    picked, said = _hierarchy(["하위가", "하위나", "하위다"])
    assert picked == [("type_id", "A")] and said == []


def test_a_composite_that_measured_no_join_does_not_keep_a_code_from_its_group():
    """A code column that also formed a composite candidate with another column (which
    measurement then finds no join) is looked for again among the groups the dictionary
    is partitioned by."""
    groups, codes = ["G1", "G2", "G3"], ["A", "B", "C", "D"]
    rows = [[g, c, f"{c.lower()}{g}"] for g in groups for c in codes]
    dictionary = table(
        "codes",
        [
            column("group_id", groups, counts=[4, 4, 4]),
            column("code", codes, counts=[3, 3, 3, 3]),
            column("label", [r[2] for r in rows]),
        ],
        rows=len(rows),
    )
    # The dictionary is split into its code groups: a partition per group.
    dictionary.partition = PartitionPin(
        values={}, partition_count=3, first={"group_id": "G1"}, last={"group_id": "G3"}
    )
    fact = table(
        "user",
        [
            column("user_type_cd", codes, counts=[5, 5, 5, 5]),
            column("region", groups, counts=[7, 7, 6]),
        ],
        rows=20,
        partitioned=True,
    )

    measured = []

    def query(sql):
        if sql.startswith("SELECT CAST"):
            return QueryResult(["group_id", "code", "label"], rows, 0)
        measured.append(sql)
        if " ELSE (" in sql:  # the composite: few rows find a parent
            return QueryResult([], [["20", "12", "2", "1", "2", "1", "2", "0", "1", "0"]], 0)
        return QueryResult([], [["20", "4", "20", "4", "20", "1", "5", "0", "1", "0"]], 0)

    rels = discover([dictionary, fact], {}, query).relationships
    assert any(" ELSE (" in sql for sql in measured)  # the case: a composite measured
    joins = [
        (r.pairs, [c.column for c in r.parent_conditions])
        for r in rels
        if r.status == "join" and r.child_table == "db.user"
    ]
    assert ([Pair(child="user_type_cd", parent="code")], ["group_id"]) in joins


def test_sketch_levels_nest_so_domains_compare_across_tables():
    values = [f"guid-{i}" for i in range(5000)]
    coarse = {v for v in values if hash64(v) <= sketch_limit(4)}
    fine = {v for v in values if hash64(v) <= sketch_limit(6)}
    assert fine <= coarse
    assert 150 < len(coarse) < 450  # about 5000 / 16
    sql = sketch_sql(
        "db",
        "users",
        " WHERE \"dt\" = '2026-09-01'",
        [
            c
            for c in candidate_columns(
                [table("users", [column("guid", values[:300], complete=False)], rows=10_000)]
            )
        ],
    )
    sqlglot.parse_one(sql, dialect="trino")
    assert "from_big_endian_64(substr(md5(to_utf8(v)), 1, 8))" in sql


def _sketched(data: dict[str, dict[str, list[str]]]):
    """A source answering the sketch and lookup queries over `data` (table -> column ->
    values), and every measurement as a full N:1 join."""

    def query(sql):
        table = re.search(r'FROM "db"\."(\w+)"', sql).group(1)
        of = data[table]
        if "from_big_endian_64" in sql:
            limits = {k: int(v) for k, v in re.findall(r"WHEN '(\w+)' THEN (-?\d+)", sql)}
            rows = [[k, v] for k, lim in limits.items() for v in set(of[k]) if hash64(v) <= lim]
            return QueryResult(["k", "v"], rows, 0)
        if " IN (" in sql:
            asked = set(re.findall(r"'([^']*)'", sql.split(" IN (", 1)[1]))
            names = re.findall(r"ARRAY\[([^\]]*)\]", sql)[0]
            keys = re.findall(r"'(\w+)'", names)
            return QueryResult(["k", "v"], [[k, v] for k in keys for v in set(of[k]) & asked], 0)
        return QueryResult([], [["100", "100", "100", "10", "100", "1", "10", "0", "1", "0"]], 0)

    return query


def test_a_small_domain_s_own_sketch_is_looked_up_in_a_large_key_it_is_too_thin_beside():
    """Compared at the level of a key of millions, a table of a few thousand players keeps
    two or three of its values: too few to tell. Its own sketch is looked up exactly."""
    users = [f"2{i:010d}" for i in range(2_000_000)]
    bought = users[::400]  # 5000 of them
    user_profile = table(
        "users", [column("guid", users[:5000], complete=False)], rows=2_000_000, partitioned=True
    )
    order_profile = table(
        "orders",
        [column("guid", bought[:2500], counts=[2] * 2500, complete=False)],
        rows=10_000,
        partitioned=True,
    )
    user_profile.sample_percent = 0.25  # 5000 of 2,000,000 rows
    order_profile.sample_percent = 50  # 5000 of 10,000
    [parent] = candidate_columns([user_profile])
    [child] = candidate_columns([order_profile])
    thin = sum(
        hash64(v) <= sketch_limit(parent.shift)
        for v in bought
        if hash64(v) <= sketch_limit(child.shift)
    )
    assert parent.shift - child.shift >= 5 and thin < 16  # the case: too thin to tell
    data = {"users": {"guid": users}, "orders": {"guid": bought * 2}}
    rels = discover([user_profile, order_profile], {}, _sketched(data)).relationships
    [rel] = [r for r in rels if r.child_table == "db.orders"]
    assert (rel.parent_table, rel.pairs, rel.status) == (
        "db.users",
        [Pair(child="guid", parent="guid")],
        "join",
    )
    assert rel.evidence[0].containment == 1.0 and rel.evidence[0].shared > 100

    # A column the name does not point at the key is not looked up: no scan, no join.
    order_profile.columns[0].name = "coupon_no"
    data["orders"] = {"coupon_no": bought * 2}
    asked = []

    def counted(sql):
        asked.append(sql)
        return _sketched(data)(sql)

    rels = discover([user_profile, order_profile], {}, counted).relationships
    assert not [r for r in rels if r.child_table == "db.orders"]
    assert not [sql for sql in asked if " IN (" in sql]


def test_a_sketch_that_comes_back_thin_is_read_again_finer():
    """A table of holdings (a row per player and item) samples no player twice, so its
    players are estimated as many as its rows and its sketch keeps two or three of them:
    read again at the level those few say, it compares, and a finer lookup decides."""
    players = [f"1{i:011d}" for i in range(400_000)]
    holders = players[::4]  # 100,000 players hold items
    holdings = table(
        "holdings",
        [column("client_ref", holders[:5000], complete=False)],
        rows=50_000_000,
        partitioned=True,
    )
    holdings.sample_percent = 0.01  # 5000 of 50M rows: no player seen twice
    characters = table(
        "characters",
        [column("client_ref", players[:5000], complete=False)],
        rows=400_000,
        partitioned=True,
    )
    characters.sample_percent = 1.25
    [child] = candidate_columns([holdings])
    [parent] = candidate_columns([characters])
    kept = sum(hash64(v) <= sketch_limit(child.shift) for v in holders)
    assert child.shift > parent.shift and kept < 16  # the case: estimated far too high
    data = {"holdings": {"client_ref": holders * 3}, "characters": {"client_ref": players}}
    rels = discover([holdings, characters], {}, _sketched(data)).relationships
    [rel] = [r for r in rels if r.child_table == "db.holdings"]
    assert (rel.parent_table, rel.pairs, rel.status) == (
        "db.characters",
        [Pair(child="client_ref", parent="client_ref")],
        "join",
    )
    assert rel.evidence[0].shared >= 16


def test_a_sketch_that_comes_back_full_is_coarsened_and_never_cut_short():
    """A column whose values the sample underestimates (device ids seen twice each)
    returns thousands at its level: each column's sketch is capped in the query, one it
    fills is read at the coarser level its lowest values cover, and the other columns of
    the table keep all of theirs, however many columns there are."""
    from core.analysis.link_sketches import SKETCH_CAP, fill_sketches

    devices = [f"d{i:08d}" for i in range(400_000)]
    users = [f"2{i:010d}" for i in range(40_000)]
    many = [
        column(f"extra_{i}", [f"e{i}-{j}" for j in range(50)], complete=False) for i in range(14)
    ]
    wide = table(
        "users",
        [
            column("device_id", devices[:2500], counts=[2] * 2500, complete=False),
            column("guid", users[:5000], complete=False),
            *many,
        ],
        rows=40_000,
        partitioned=True,
    )
    wide.sample_percent = 12.5
    columns = candidate_columns([wide])
    data = {
        "device_id": devices,
        "guid": users,
        **{c.name: [v.value for v in c.values] for c in many},
    }
    asked = []

    def query(sql):
        asked.append(sql)
        assert "row_number() OVER (PARTITION BY k ORDER BY h)" in sql
        cap = int(re.search(r"WHERE n <= (\d+)", sql).group(1))
        limits = {k: int(v) for k, v in re.findall(r"WHEN '(\w+)' THEN (-?\d+)", sql)}
        rows = []
        for k, lim in limits.items():
            kept = sorted((hash64(v), v) for v in set(data[k]) if hash64(v) <= lim)[:cap]
            rows += [[k, v] for _, v in kept]
        assert len(rows) < 50_000  # the rows a source query returns at most
        return QueryResult(["k", "v"], rows, 0)

    before = {c.name: c.shift for c in columns}
    assert fill_sketches(columns, {}, query) == []
    device = next(c for c in columns if c.name == "device_id")
    guid = next(c for c in columns if c.name == "guid")
    assert device.shift > before["device_id"] and len(device.values) <= SKETCH_CAP
    assert device.values == {v for v in devices if hash64(v) <= sketch_limit(device.shift)}
    assert guid.values == {v for v in users if hash64(v) <= sketch_limit(guid.shift)}
    assert len(asked) >= 2  # sixteen columns: more than one query holds


def test_measurements_decide_between_joins_and_shared_domains():
    rel = Relationship(
        child_table="db.sales",
        parent_table="db.country",
        pairs=[Pair(child="c", parent="p")],
        evidence=[],
    )
    judge(
        rel,
        Measurement(
            child_rows=100,
            parent_rows=8,
            child_matched_rows=99,
            parent_matched_rows=4,
            joined_rows=99,
            max_parent_rows_per_child_key=1,
            max_child_rows_per_parent_key=40,
            child_null_key_rows=0,
        ),
    )
    assert (rel.status, rel.cardinality, rel.inner_safe) == ("join", "N:1", True)

    judge(rel, rel.measurement.model_copy(update={"max_parent_rows_per_child_key": 3}))
    assert (rel.status, rel.cardinality) == ("shared_domain", "N:M")


def test_a_key_that_repeats_across_games_joins_together_with_the_game():
    ids = [f"p{i}" for i in range(50)]
    products = table(
        "product",
        [
            # p0 belongs to both games: product_id alone looks unique but is not a key.
            column("product_id", ids, counts=[2] + [1] * 49),
            column("game_id", ["G1", "G2", "G3"], counts=[17, 17, 17]),
        ],
        rows=51,
    )
    sales = table(
        "sales",
        [
            column("product_id", ids[:10], counts=[10] * 10),
            column("game_id", ["G1", "G2", "G3"], counts=[60, 30, 10]),
        ],
        rows=100,
        partitioned=True,
    )

    def query(sql):
        if sql.startswith("SELECT CAST"):
            return QueryResult([], [], 0)
        repeats = "1" if " ELSE (" in sql else "2"
        duplicated = "1" if repeats == "2" else "0"
        return QueryResult(
            [], [["100", "51", "100", "10", "100", repeats, "10", "0", repeats, duplicated]], 0
        )

    rels = [r for r in discover([products, sales], {}, query).relationships]
    joins = [r for r in rels if r.status == "join" and r.child_table == "db.sales"]
    assert [[(p.child, p.parent) for p in r.pairs] for r in joins] == [
        [("product_id", "product_id"), ("game_id", "game_id")]
    ]


def test_a_reference_covering_part_of_its_child_joins_when_many_keys_match():
    rel = Relationship(
        child_table="db.sales",
        parent_table="db.product",
        pairs=[Pair(child="c", parent="p")],
        evidence=[],
    )
    partial = Measurement(
        child_rows=100,
        parent_rows=3000,
        child_matched_rows=39,
        parent_matched_rows=245,
        joined_rows=39,
        max_parent_rows_per_child_key=1,
        max_child_rows_per_parent_key=5,
        child_null_key_rows=0,
    )
    judge(rel, partial)
    assert (rel.status, rel.inner_safe) == ("join", False)
    # The same coverage from a handful of keys is coincidence.
    judge(rel, partial.model_copy(update={"parent_matched_rows": 6}))
    assert rel.status == "shared_domain"


def test_a_word_is_a_value_unless_the_column_is_known_to_write_it_for_none():
    # "NA" is a code (a region); a word is never taken for "no value" by what it is.
    codes = ["KR", "JP", "NA", "EU"]
    parent = table("region", [column("code", codes)], rows=4)
    child = table("orders", [column("region_cd", codes, counts=[40, 30, 20, 10])], rows=100)
    [rel] = offline([parent, child])
    assert rel.evidence[0].shared == 4
    # A column known (confirmed or proposed) to write one for none does not compare it.
    markers = {"db.orders": {"region_cd": frozenset({"NA"})}}
    [known] = discover([parent, child], {}, no_query, measure=False, markers=markers).relationships
    assert known.evidence[0].shared == 3


def test_a_value_that_names_nothing_is_never_compared_however_often_it_is_seen():
    from core.analysis.link_columns import no_value

    for blank in ["_", "-", "--", "?", "*", " ", "·", ""]:
        assert no_value(blank)
    for value in ["NA", "N", "0", "가", "----", "N/A"]:
        assert not no_value(value)
    # Seen once, or beside another symbol: still no value of the key.
    once = table(
        "sales",
        [column("country_cd", ["KR", "JP", "US", "_", "-"], counts=[40, 30, 20, 1, 1])],
        rows=92,
    )
    [rel] = [r for r in offline([COUNTRY, once]) if r.parent_table == "db.country"]
    assert rel.evidence[0].containment == 1.0


def daily(name, rows=1000):
    pin = PartitionPin(
        values={"base_dt": "2026-07-29"},
        partition_count=90,
        first={"base_dt": "2026-05-01"},
        last={"base_dt": "2026-07-29"},
        temporal_keys=["base_dt"],
    )
    return TableProfile(
        database="db", table=name, status="profiled", partition_rows=rows, partition=pin
    )


def test_a_join_between_daily_tables_pairs_the_days_when_each_day_has_one_parent():
    def joined():
        rel = Relationship(
            child_table="db.sales",
            parent_table="db.users",
            pairs=[Pair(child="guid", parent="guid")],
            evidence=[],
            status="join",
        )
        rel.measurement = Measurement(
            child_rows=100,
            parent_rows=90,
            child_matched_rows=97,
            parent_matched_rows=60,
            joined_rows=97,
            max_parent_rows_per_child_key=1,
            max_child_rows_per_parent_key=3,
            child_null_key_rows=0,
        )
        return rel

    profiles = {"db.sales": daily("sales"), "db.users": daily("users")}
    filters = {"db.sales": " WHERE \"base_dt\" = '2026-07-29'"}
    sent = []

    def answering(*row):
        def query(sql):
            sent.append(sql)
            return QueryResult(["rows", "matched", "most", "days"], [list(row)], 0)

        return query

    # Three days, each child row finds its own day's user, one row per user a day.
    rel = joined()
    align(rel, profiles, filters, answering("300", "288", "1", "3"))
    assert (rel.aligned_on, rel.aligned_coverage) == (Pair(child="base_dt", parent="base_dt"), 0.96)
    sql = sent[-1]
    # The newest three days, and the oldest and middle day both tables hold: the days a
    # question is read within (verified_days) reach back over their history.
    assert "'2026-07-29', '2026-07-28', '2026-07-27', '2026-05-01', '2026-06-14'" in sql
    assert "c.d = p.d" in sql
    assert rel.verification is None or rel.verification.aligned_days[-2:] == [
        "2026-05-01",
        "2026-06-14",
    ]
    sqlglot.parse_one(sql, dialect="trino")
    # One table starting later than the other: its first day is the oldest checked.
    later = daily("users").model_copy(
        update={
            "partition": daily("users").partition.model_copy(
                update={"first": {"base_dt": "2026-07-01"}}
            )
        }
    )
    align(joined(), {**profiles, "db.users": later}, filters, answering("300", "288", "1", "3"))
    assert "'2026-07-27', '2026-07-01', '2026-07-15'" in sent[-1]
    # Tables no older than the newest days: those days alone.
    young = daily("users").model_copy(
        update={
            "partition": daily("users").partition.model_copy(
                update={"first": {"base_dt": "2026-07-28"}}
            )
        }
    )
    align(joined(), {"db.sales": young, "db.users": young}, filters, answering("1", "1", "1", "2"))
    assert "'2026-07-29', '2026-07-28', '2026-07-27')" in sent[-1]

    # A user that has two rows a day is not a parent to join a day to.
    rel = joined()
    align(rel, profiles, filters, answering("300", "288", "2", "3"))
    assert rel.aligned_on is None
    # Found on the newest day only, the parent is not joined day by day.
    rel = joined()
    align(rel, profiles, filters, answering("300", "100", "1", "3"))
    assert rel.aligned_on is None
    assert rel.days_read
    # A table without a daily partition is joined as it is: known, and not asked.
    rel, asked = joined(), len(sent)
    align(rel, {**profiles, "db.users": table("users", [])}, filters, answering("1", "1", "1", "3"))
    assert (rel.aligned_on, rel.days_read, len(sent)) == (None, True, asked)
    # Of a table this analysis holds no profile of, nothing is known.
    rel = joined()
    align(rel, {"db.sales": daily("sales")}, filters, answering("1", "1", "1", "3"))
    assert (rel.aligned_on, rel.days_read, len(sent)) == (None, False, asked)


def test_a_small_dated_dimension_is_read_as_a_dictionary_of_its_newest_day():
    codes = ["2000001", "2000002", "2000003"]
    # A code of one group is in the other too (2000003: no plain key), the goods' codes
    # in ITEM alone (numbers two groups hold alike take neither:
    # link_dictionaries.DOMAIN_AMBIGUOUS).
    gacha = ["2000003", "2000004", "2000005"]
    dimension = table(
        "svc_dim",
        [
            column("dim_type", ["ITEM", "GACHA"], counts=[3, 3]),
            column("dim_cd", [*codes, *gacha[1:]], counts=[1, 1, 2, 1, 1]),
            column("dim_nm", ["a", "b", "c", "d", "e", "f"]),
        ],
        rows=6,
        partitioned=True,
    )
    goods = table(
        "goods_txn",
        [column("goods_cd", codes[:2], counts=[500, 500])],
        rows=50_000,
        partitioned=True,
    )
    rows = [["ITEM", c, f"item {c}"] for c in codes] + [["GACHA", c, f"gacha {c}"] for c in gacha]
    asked = []

    def query(sql):
        asked.append(sql)
        if sql.startswith("SELECT CAST"):
            return QueryResult(["dim_type", "dim_cd", "dim_nm"], rows, 0)
        return QueryResult([], [["0"] * 10], 0)

    # A pinned partition's filter, as profile.partition_filter writes it.
    filters = {"db.svc_dim": " WHERE \"dt\" = '2026-09-01'"}
    rels = discover([dimension, goods], filters, query).relationships
    [scoped] = [r for r in rels if r.parent_conditions]
    # Seven-digit codes are identifiers, not small integers that fit anywhere.
    assert scoped.pairs == [Pair(child="goods_cd", parent="dim_cd")]
    assert scoped.parent_conditions[0].value == "ITEM"
    assert any('FROM "db"."svc_dim" WHERE "dt" = \'2026-09-01\' LIMIT' in sql for sql in asked)
    for sql in asked:
        sqlglot.parse_one(sql, read="trino")


def test_a_small_log_of_one_day_is_not_a_dictionary_but_a_reloaded_dimension_is():
    from core.analysis.link_dictionaries import is_dictionary

    stamps = [f"2026-07-29 {h:02}:15:00" for h in range(0, 24, 4)]
    log = daily("refunds", rows=32).model_copy(
        update={
            "columns": [
                column("base_dt", ["2026-07-29"], counts=[32]),
                column("refund_dtm", stamps),
                column("market_cd", ["GOOGLE", "APPLE"], counts=[20, 12]),
            ]
        }
    )
    dimension = daily("svc_dim", rows=3000).model_copy(
        update={
            "columns": [
                column("base_dt", ["2026-07-29"], counts=[3000]),
                column("dim_cd", ["A1", "A2", "A3"]),
                column("reg_dt", ["2024-01-03", "2025-06-01", "2026-02-11"]),
                # When the day's copy was loaded: many stamps, minutes apart.
                column("work_dtm", [f"2026-07-30 04:17:{s:02}" for s in range(25)]),
            ]
        }
    )
    assert not is_dictionary(log)
    assert is_dictionary(dimension)


def test_a_time_does_not_name_codes():
    from core.knowledge.assemble import label_column

    dictionary = table(
        "codes",
        [
            column("code", ["A", "B", "C"]),
            column("name", ["가", "나"], counts=[2, 1]),
            column("paid_dtm", ["2026-07-29 01:00:00", "2026-07-29 02:00:00", "2026-07-29 03:00"]),
        ],
        rows=3,
    )
    assert label_column(dictionary, "code", set()) == "name"


def test_integer_keys_counted_from_one_join_only_where_their_names_point():
    n = 60
    players = table("players", [column("player_id", [str(i) for i in range(1, n + 1)])], rows=n)
    games = table(
        "games", [column("game_id", ["1", "2", "3", "4"]), column("name", list("abcd"))], rows=4
    )
    events = table(
        "events",
        [
            column("event_id", [str(i) for i in range(1, 3 * n + 1)]),
            column("player_id", [str(i % n + 1) for i in range(40)], counts=[3] * 40),
            column("game_id", ["1", "2", "3", "4"], counts=[45, 45, 45, 45]),
            column("playtime_min", [str(i) for i in range(1, 41)], counts=[4] * 40),
        ],
        rows=3 * n,
    )
    for profile in (players, games, events):
        for c in profile.columns:
            c.type = "bigint"
    found = {
        (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in discover([players, games, events], {}, no_query, measure=False).relationships
    }
    # The references their names make, and nothing that overlaps by count alone.
    assert found == {
        ("db.events", "player_id", "db.players", "player_id"),
        ("db.events", "game_id", "db.games", "game_id"),
    }

    from core.analysis.link_keys import names_agree

    def col(name, table_name, unique=False):
        return type("C", (), {"name": name, "table": table_name, "unique": unique})()

    assert names_agree(col("buyer_player_id", "t"), col("player_id", "players"))
    # Where the schema's tables key their rows by `id` (row_numbers learns it so).
    own = frozenset({"id"})
    assert names_agree(col("guild_member_id", "t"), col("id", "guild_members"), own)
    # Two tables' own keys: each its own table's row number.
    assert not names_agree(col("id", "guild_members", unique=True), col("id", "player_daily"), own)
    assert not names_agree(col("playtime_min", "t"), col("player_id", "players"))


def test_keys_counted_from_one_held_by_a_part_of_their_table_join_only_where_names_point():
    """A table of some players (those in a guild) holds a sparse part of the player
    numbers: small integers of any column still fall in it, so they are no evidence."""
    n = 60
    players = table("players", [column("player_id", [str(i) for i in range(1, n + 1)])], rows=n)
    in_guilds = [str(i) for i in range(3, n + 1, 3)]
    members = table(
        "guild_members",
        [column("player_id", in_guilds), column("role", ["a", "b"], counts=[10, 10])],
        rows=len(in_guilds),
    )
    daily = table(
        "player_daily",
        [
            column("player_id", [str(i) for i in range(1, 41)], counts=[2] * 40),
            column("playtime_min", [str(i) for i in range(3, 46, 3)], counts=[5] * 15),
        ],
        rows=80,
    )
    for profile in (players, members, daily):
        for c in profile.columns:
            if c.name != "role":
                c.type = "bigint"
    found = {
        (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in discover([players, members, daily], {}, no_query, measure=False).relationships
    }
    assert ("db.player_daily", "playtime_min", "db.guild_members", "player_id") not in found
    assert ("db.guild_members", "player_id", "db.players", "player_id") in found
    assert ("db.player_daily", "player_id", "db.players", "player_id") in found


def test_a_sparse_part_of_a_counted_key_is_joined_where_a_name_points_at_it():
    """The other side of the rule above: a reference named for the sparse key (a guild's
    log of its members) still joins it; only the values alone are no evidence."""
    n = 60
    players = table("players", [column("player_id", [str(i) for i in range(1, n + 1)])], rows=n)
    in_guilds = [str(i) for i in range(3, n + 1, 3)]
    members = table("guild_members", [column("member_id", in_guilds)], rows=len(in_guilds))
    logs = table(
        "guild_logs",
        [
            column("member_id", in_guilds[:12], counts=[3] * 12),
            column("playtime_min", [str(i) for i in range(3, 46, 3)], counts=[2] * 15),
        ],
        rows=36,
    )
    for profile in (players, members, logs):
        for c in profile.columns:
            c.type = "bigint"
    found = {
        (r.child_table, r.pairs[0].child, r.parent_table, r.pairs[0].parent)
        for r in discover([players, members, logs], {}, no_query, measure=False).relationships
    }
    assert ("db.guild_logs", "member_id", "db.guild_members", "member_id") in found
    assert ("db.guild_logs", "playtime_min", "db.guild_members", "member_id") not in found


def test_columns_of_two_tables_holding_the_same_values_are_one_breakdown():
    channels = ["google_ads", "meta_ads", "influencer", "organic"]
    campaigns = table(
        "ad_campaigns",
        [
            column("campaign_id", [f"c{i}" for i in range(20)]),
            column("channel", channels[:3], counts=[8, 6, 6]),
            column("status", ["on", "off"], counts=[10, 10]),
        ],
        rows=20,
    )
    players = table(
        "players",
        [
            column("player_id", [f"p{i}" for i in range(50)]),
            column("acquisition_channel", channels, counts=[20, 10, 10, 10]),
            column("platform", ["pc", "ios"], counts=[25, 25]),
        ],
        rows=50,
    )
    axes = discover([campaigns, players], {}, no_query, measure=False).shared_axes
    # The same values under a shared word; the same few values under unrelated names are not.
    assert [(a.column, a.other_column, a.shared) for a in axes] == [
        ("channel", "acquisition_channel", 3)
    ]


def test_a_word_many_tables_name_columns_with_is_a_kind_and_makes_no_axis():
    # Every table has a *_type column of the same few codes: the word says what kind of
    # column each is, measured from the schema's names, and binds none of them.
    codes = ["A", "B", "C"]
    tables = [
        table(
            name,
            [
                column(f"{name}_id", [f"{name[0]}{i}" for i in range(30)]),
                column(f"{word}_type", codes, counts=[10, 10, 10]),
            ],
            rows=30,
        )
        for name, word in (("orders", "pay"), ("items", "unit"), ("users", "member"))
    ]
    assert discover(tables, {}, no_query, measure=False).shared_axes == []


def _measured(db, rel, markers=None):
    """The relationship as fanout_sql measures it, run on DuckDB (read as Athena's SQL),
    and judged."""
    [sql] = sqlglot.transpile(fanout_sql(rel, "", "", markers), read="trino", write="duckdb")
    values = [int(v or 0) for v in db.execute(sql).fetchone()]
    fields = list(Measurement.model_fields)[: len(values)]
    judge(rel, Measurement(**dict(zip(fields, values, strict=True))))
    return rel


def test_a_parent_whose_key_repeats_anywhere_is_not_one_row_per_reference():
    import duckdb

    db = duckdb.connect()
    db.execute("CREATE SCHEMA d")
    # P9 was reissued: two rows, and no order names it.
    db.execute(
        "CREATE TABLE d.products AS SELECT * FROM (VALUES ('P1', 'a'), ('P2', 'b'), "
        "('P3', 'c'), ('P9', 'old'), ('P9', 'new')) t(code, name)"
    )
    db.execute(
        "CREATE TABLE d.orders AS SELECT * FROM (VALUES ('P1'), ('P2'), ('P2'), ('P3')) t(code)"
    )
    rel = Relationship(
        child_table="d.orders",
        parent_table="d.products",
        pairs=[Pair(child="code", parent="code")],
        evidence=[],
    )
    judged = _measured(db, rel)
    assert judged.status != "join"
    # It says why: the keys that repeat in the parent, counted.
    assert judged.measurement.parent_duplicate_keys == 1
    assert "1" in judged.why and "products" in judged.why


def test_an_optional_reference_is_judged_on_the_rows_that_name_one():
    import duckdb

    db = duckdb.connect()
    db.execute("CREATE SCHEMA g")
    db.execute("CREATE TABLE g.guilds AS SELECT i AS guild_id FROM range(1, 41) t(i)")
    # Three players in four are in no guild; every guild named is one.
    db.execute(
        "CREATE TABLE g.players AS SELECT i AS player_id, "
        "CASE WHEN i % 4 = 0 THEN (i % 40) + 1 END AS guild_id FROM range(1, 1001) t(i)"
    )
    rel = Relationship(
        child_table="g.players",
        parent_table="g.guilds",
        pairs=[Pair(child="guild_id", parent="guild_id")],
        evidence=[],
    )
    judged = _measured(db, rel)
    assert (judged.status, judged.cardinality) == ("join", "N:1")
    # Joined inner, the players in no guild would be lost: it is not safe.
    assert judged.inner_safe is False


def _sampled(draws, partition_rows, sample_rows=5000):
    """A column's profile as profile_sql reads it: a sample's distinct count and the
    counts of its values of lowest md5."""
    import hashlib

    from core.analysis.profile import VALUES_PER_COLUMN, sample_percent

    counts: dict[str, int] = {}
    for v in draws:
        counts[v] = counts.get(v, 0) + 1
    kept = sorted(counts, key=lambda v: hashlib.md5(v.encode()).digest())[:VALUES_PER_COLUMN]
    profile = ColumnProfile(
        name="code",
        type="string",
        non_null=len(draws),
        distinct=len(counts),
        values_complete=len(counts) <= VALUES_PER_COLUMN,
        values=[ValueCount(value=v, count=counts[v]) for v in kept],
    )
    table = TableProfile(
        database="d",
        table="t",
        status="profiled",
        partition_rows=partition_rows,
        sample_percent=sample_percent(partition_rows, sample_rows),
        sample_rows=len(draws),
        columns=[profile],
    )
    return profile, table


def test_a_column_repeating_a_hundred_thousand_values_is_not_counted_as_tens_of_millions():
    import random

    from core.analysis.link_columns import estimated_distinct

    rng = random.Random(3)
    products = [f"P{i:07d}" for i in range(100_000)]
    # 50 million orders naming the products: 5,000 sampled.
    orders = _sampled([rng.choice(products) for _ in range(5000)], 50_000_000)
    assert 50_000 <= estimated_distinct(*orders) <= 200_000
    # A key naming each of 36 million rows once is still counted as such.
    users = _sampled([f"u{i}" for i in rng.sample(range(36_000_000), 5000)], 36_000_000)
    assert estimated_distinct(*users) >= 20_000_000


def test_orders_find_the_products_they_name_among_a_hundred_thousand():
    import random

    rng = random.Random(5)
    products = [f"P{i:07d}" for i in range(100_000)]
    _, parent_table = _sampled(rng.sample(products, 5000), 100_000)
    _, child_table = _sampled([rng.choice(products) for _ in range(5000)], 20_000_000)
    parent_table = parent_table.model_copy(update={"table": "products"})
    child_table = child_table.model_copy(update={"table": "orders"})
    columns = candidate_columns([parent_table, child_table])

    def sketch(sql):
        # Every product is named by some order: both sketches read the product codes.
        limits = [int(v) for v in re.findall(r"THEN (-?\d+)", sql)]
        return QueryResult([], [["code", v] for v in products if hash64(v) <= limits[0]], 0)

    from core.analysis.link_relationships import find_candidates
    from core.analysis.link_sketches import fill_sketches

    fill_sketches(columns, {}, sketch)
    keyed, _ = find_candidates(columns)
    assert [(str(c), str(p)) for c, p, _ in keyed] == [("d.orders.code", "d.products.code")]


def test_a_name_every_table_gives_its_own_row_number_is_learned_not_assumed():
    from core.analysis.link_keys import names_agree, row_numbers

    def keyed(name, key, rows, others=()):
        return table(name, [column(key, [str(i) for i in range(1, rows + 1)]), *others])

    customers = keyed("customer", "seq", 300)
    # Numbered from a seed: a row number all the same.
    parts = table("part", [column("seq", [str(100_000 + i) for i in range(400)])])
    # A subject's id two tables issue and keep 1:1 may read as one; a column repeating it
    # (each event of a user) is still a reference, a line's number is not. A name naming
    # a table (member_id of members and of member_profiles) is a reference's.
    guids = [str(20_025_000_000 + i) for i in range(300)]
    users = table("users", [column("guid", guids)])
    profiles = table("profiles", [column("guid", guids)])
    members = keyed("members", "member_id", 300)
    member_profiles = keyed("member_profiles", "member_id", 300)
    events = table(
        "events",
        [
            column("guid", guids[::7], counts=[5] * len(guids[::7])),
            column("seq", [str(i) for i in range(1, 8)], counts=[20] * 7),
        ],
    )
    columns = candidate_columns(
        [customers, parts, users, profiles, members, member_profiles, events]
    )
    own = row_numbers(columns)
    # Learned from what the tables hold: no table here keys its rows by `id`.
    assert "seq" in own and "id" not in own and "member_id" not in own
    by = {str(c): c for c in columns}
    seq = by["db.customer.seq"]
    assert names_agree(by["db.events.guid"], by["db.users.guid"], own)
    # Two unique keys of the name are left to the measurement (two_own_keys).
    assert names_agree(by["db.profiles.guid"], by["db.users.guid"], own)
    assert not names_agree(by["db.events.seq"], seq, own)

    def named(name, table_name="orders"):
        return candidate_columns([table(table_name, [column(name, ["1", "2", "3"])])])[0]

    assert not names_agree(by["db.part.seq"], seq, own)
    assert names_agree(named("customer_seq"), seq, own)
    assert names_agree(named("buyer_customer_seq"), seq, own)
    assert not names_agree(named("part_seq"), seq, own)
    assert not names_agree(named("supplier_customer_seq_x"), seq, own)


def test_one_table_s_row_number_is_learned_where_others_name_it_by_the_table():
    from core.analysis.link_keys import row_numbers

    users = table("users", [column("id", [str(i) for i in range(1, 301)])])
    events = table("events", [column("user_id", [str(i) for i in range(1, 40)])])
    stray = table("logs", [column("level_id", ["1", "2", "3"])])

    assert "id" in row_numbers(candidate_columns([users, events]))
    # Nothing names it as the users' own: no convention to learn.
    assert "id" not in row_numbers(candidate_columns([users, stray]))


def test_unknown_markers_participate_in_raw_join_measurement():
    import duckdb

    db = duckdb.connect()
    db.execute("CREATE SCHEMA u")
    # Repeated symbols remain equality values unless a comparison explicitly excludes them.
    db.execute(
        "CREATE TABLE u.users AS SELECT * FROM (VALUES ('c1'), ('c2'), ('c3'), ('_'), ('_'), "
        "(''), (NULL)) t(best_character)"
    )
    db.execute(
        "CREATE TABLE u.characters AS SELECT * FROM (VALUES ('c1'), ('c2'), ('c3'), ('_')) "
        "t(character_id)"
    )
    rel = Relationship(
        child_table="u.characters",
        parent_table="u.users",
        pairs=[Pair(child="character_id", parent="best_character")],
        evidence=[],
    )
    judged = _measured(db, rel)
    assert (judged.status, judged.cardinality) == ("shared_domain", "N:M")
    assert judged.measurement.parent_duplicate_keys == 1
    # The child's "_" matches both parent rows, preventing an N:1 certification.
    assert judged.measurement.child_null_key_rows == 0
    # A missing meaning does not itself authorize excluding a word from equality.
    db.execute("INSERT INTO u.users VALUES ('none'), ('none')")
    db.execute("INSERT INTO u.characters VALUES ('none')")
    unknown = _measured(db, rel.model_copy(deep=True))
    assert unknown.measurement.parent_duplicate_keys == 2
    markers = {"u.users": {"best_character": frozenset({"none"})}}
    known = _measured(db, rel.model_copy(deep=True), markers)
    assert known.measurement.parent_duplicate_keys == 2
    assert known.measurement.child_null_key_rows == 0


def test_shape_guesses_do_not_hide_duplicate_parent_values():
    import duckdb

    from core.analysis.profile import Shape

    # Numbers written as text; a word written for none, never seen as one.
    ids = [str(n) for n in range(1, 9)]
    child = table(
        "orders",
        [column("buyer_id", [*ids, "N/A"], counts=[10] * 8 + [6])],
        rows=86,
    )
    parent = table("buyers", [column("buyer_id", ids)], rows=8)
    [rel] = [r for r in offline([parent, child]) if r.parent_table == "db.buyers"]
    assert rel.evidence[0].containment == 1.0
    # Final measurement includes the words that discovery down-ranked by shape.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA db")
    db.execute(
        "CREATE TABLE db.buyers AS SELECT * FROM (VALUES "
        + ", ".join(f"('{i}')" for i in [*ids, "null", "null"])
        + ") t(buyer_id)"
    )
    db.execute("CREATE TABLE db.orders AS SELECT * FROM (VALUES ('1'), ('2'), ('N/A')) t(buyer_id)")
    shapes = {
        "db.buyers.buyer_id": Shape(frozenset({"9"})),
        "db.orders.buyer_id": Shape(frozenset({"9"})),
    }
    shaped = rel.model_copy(deep=True)
    values = [
        int(v or 0)
        for v in db.execute(
            sqlglot.transpile(
                fanout_sql(shaped, "", "", None, shapes), read="trino", write="duckdb"
            )[0]
        ).fetchone()
    ]
    fields = list(Measurement.model_fields)[: len(values)]
    judge(shaped, Measurement(**dict(zip(fields, values, strict=True))))
    assert shaped.measurement.parent_duplicate_keys == 1
    assert shaped.measurement.child_null_key_rows == 0
    assert shaped.status == "shared_domain"


def test_two_tables_own_keys_of_one_name_join_only_when_each_holds_the_others():
    from core.analysis.link_relationships import two_own_keys

    def measured(
        child_rows, parent_rows, matched_child, matched_parent, tables=("region", "nation")
    ):
        rel = Relationship(
            child_table=f"db.{tables[0]}",
            parent_table=f"db.{tables[1]}",
            pairs=[Pair(child="seq", parent="seq")],
            evidence=[],
        )
        judge(
            rel,
            Measurement(
                child_rows=child_rows,
                parent_rows=parent_rows,
                child_matched_rows=matched_child,
                parent_matched_rows=matched_parent,
                joined_rows=matched_child,
                max_parent_rows_per_child_key=1,
                max_child_rows_per_parent_key=1,
                child_null_key_rows=0,
            ),
        )
        two_own_keys(rel, frozenset({"id", "seq"}))
        return rel

    # Five regions numbered as five of twenty-five nations are: no reference.
    alike = measured(5, 25, 5, 5)
    assert (alike.status, alike.cardinality) == ("shared_domain", "1:1") and "seq" in alike.why
    # A user and its 1:1 extension hold each other's keys: one subject's rows.
    extension = measured(1000, 1000, 1000, 998, ("user_detail", "users"))
    assert extension.status == "join"
    # Two lists numbered 1 to 5 hold each other's keys too: no name says one extends
    # the other, so a person decides.
    lists = measured(5, 5, 5, 5, ("status", "grade"))
    assert lists.status == "shared_domain" and "사람이 정해" in lists.why


def test_a_key_into_a_dictionary_repeated_across_its_groups_joins_within_its_own_group():
    import sys
    from pathlib import Path

    import duckdb

    sys.path.insert(0, str(Path(__file__).parent))
    import linkbench

    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    # Codes of several groups: markets per game (one group), and country codes per
    # game (two groups share some): (name, game) repeats across the country groups.
    markets = ["PC_MARKET", "GOOGLE_PLAY", "APPLE_APP_STORE", "PLAYPARK"]
    games = ["G1", "G2", "G3"]
    rows = [("MKT", m, g) for m in markets for g in games]
    rows += [(grp, c, g) for grp in ("CTRY_A", "CTRY_B") for c in ("PH", "JP", "TH") for g in games]
    rows += [("OTHER", f"x{i}", "_") for i in range(40)]
    db.execute("CREATE TABLE tpch.codes (group_id VARCHAR, en_nm VARCHAR, svc VARCHAR)")
    db.executemany("INSERT INTO tpch.codes VALUES (?, ?, ?)", rows)
    db.execute(
        "CREATE TABLE tpch.sales AS SELECT i AS sale_no, "
        f"(ARRAY{markets})[CAST(1 + hash(i, 'm') % {len(markets)} AS BIGINT)] AS market, "
        f"(ARRAY{games})[CAST(1 + hash(i, 'g') % {len(games)} AS BIGINT)] AS game, "
        "hash(i, 'a') % 100 AS amount FROM range(3000) t(i)"
    )
    result = discover(linkbench.profiles(db), {}, linkbench.querier(db))
    [rel] = [
        r
        for r in result.relationships
        if r.child_table == "tpch.sales" and r.parent_table == "tpch.codes" and len(r.pairs) == 2
    ]
    assert rel.status == "join", rel.why
    assert [(c.column, c.value) for c in rel.parent_conditions] == [("group_id", "MKT")]


def test_a_key_repeated_within_every_group_or_held_by_two_groups_alike_is_not_grouped():
    import sys
    from pathlib import Path

    import duckdb

    from core.analysis.link_columns import candidate_columns
    from core.analysis.link_dictionaries import group_of

    sys.path.insert(0, str(Path(__file__).parent))
    import linkbench

    def grouped(rows):
        db = duckdb.connect()
        db.execute("CREATE SCHEMA tpch")
        db.execute("CREATE TABLE tpch.codes (group_id VARCHAR, group_nm VARCHAR, code VARCHAR)")
        db.executemany("INSERT INTO tpch.codes VALUES (?, ?, ?)", rows)
        db.execute(
            "CREATE TABLE tpch.sales AS SELECT i AS n, "
            "(ARRAY['a', 'b', 'c'])[CAST(1 + hash(i) % 3 AS BIGINT)] AS code FROM range(900) t(i)"
        )
        profiles = linkbench.profiles(db)
        codes = next(p for p in profiles if p.table == "codes")
        table_rows = [list(r) for r in db.execute("SELECT * FROM tpch.codes").fetchall()]
        rel = Relationship(
            child_table="tpch.sales",
            parent_table="tpch.codes",
            pairs=[Pair(child="code", parent="code")],
            evidence=[],
        )
        return group_of(rel, codes, table_rows, candidate_columns(profiles))

    # One group holds the codes: that group (its id, not its name, both one group).
    one = [("G1", "one", c) for c in "abc"] + [("G2", "two", c) for c in "ab"] * 2
    assert (grouped(one).column, grouped(one).value) in {("group_id", "G1"), ("group_nm", "one")}
    # Two groups hold every code once each: which one is not guessed.
    two = [("G1", "one", c) for c in "abc"] + [("G2", "two", c) for c in "abc"]
    assert grouped(two) is None
    # A code repeated within its only group: no group makes it a key.
    within = [("G1", "one", c) for c in "abcab"]
    assert grouped(within) is None


def _group_read(rows, codes, fixed=None):
    """The group the codes of a sales table are read as belonging to, in a list of (group,
    code) rows."""
    import sys
    from pathlib import Path

    import duckdb

    from core.analysis.link_columns import candidate_columns
    from core.analysis.link_dictionaries import group_of

    sys.path.insert(0, str(Path(__file__).parent))
    import linkbench

    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute("CREATE TABLE tpch.codes (group_id VARCHAR, code VARCHAR)")
    db.executemany("INSERT INTO tpch.codes VALUES (?, ?)", rows)
    db.execute("CREATE TABLE tpch.sales (n BIGINT, code VARCHAR)")
    db.executemany("INSERT INTO tpch.sales VALUES (?, ?)", list(enumerate(codes)))
    profiles = linkbench.profiles(db)
    listed = next(p for p in profiles if p.table == "codes")
    rel = Relationship(
        child_table="tpch.sales",
        parent_table="tpch.codes",
        pairs=[Pair(child="code", parent="code")],
        evidence=[],
    )
    found = group_of(
        rel, listed, [list(r) for r in rows], candidate_columns(profiles),
        fixed={"tpch.sales": fixed} if fixed else None,
    )  # fmt: skip
    return found and (found.column, found.value)


def test_a_group_holding_a_part_of_the_keys_a_table_of_records_names_is_no_code_group():
    """A trader's orders, a few of the traders having two: each kind of order names a trader
    once, so the trader's number was joined to the orders of the commonest kind as to a code
    list, and the traders of the other kinds were left out of what was asked of orders."""
    traders = [f"TR{i:03d}" for i in range(90)]
    orders = [("market" if i < 40 else "limit" if i < 70 else "mixed", t)
              for i, t in enumerate(traders)]  # fmt: skip
    orders += [("limit", traders[0]), ("mixed", traders[1])]
    assert _group_read(orders, traders) is None
    # The codes one group lists and no other: that group, though it lists fewer than the
    # table uses (a code retired from the list).
    codes = [("G1", c) for c in "abc"] + [("G2", c) for c in "abxyz"]
    codes += [("G3", c) for c in "xyz"]
    assert _group_read(codes, "abcd") == ("group_id", "G1")


@pytest.mark.parametrize(("held", "expected"), [(9, ("group_id", "G1")), (8, None)])
def test_a_code_group_holds_nine_in_ten_of_the_codes_the_whole_list_holds(held, expected):
    codes = [f"c{i}" for i in range(10)]
    rows = [("G1", c) for c in codes[:held]] + [("G2", c) for c in codes[held - 1 :]]
    assert _group_read(rows, codes) == expected


def test_the_group_a_table_names_itself_holds_its_codes_however_many_another_group_lists():
    # A game's purchases, whose own column says the game: the items of that game, those it no
    # longer lists found in no other game's list though the numbers are there.
    codes = [f"item-{i}" for i in range(10)]
    rows = [("G1", c) for c in codes[:6]] + [("G2", c) for c in codes]
    rows += [("G2", c) for c in codes[:1]]
    assert _group_read(rows, codes, {"group_id": "G1"}) == ("group_id", "G1")
    assert _group_read(rows, codes) is None


def test_a_link_query_cut_at_its_row_limit_fails_the_table_loudly_not_partly(caplog):
    """A sketch cut short at the rows a query returns would compare half a domain: the
    link stage reads every query whole, and a cut one is an error naming what and where."""
    from core.analysis.athena import every_row

    users = [f"2{i:010d}" for i in range(40_000)]
    profile = table("users", [column("guid", users[:5000], complete=False)], rows=40_000)
    profile.sample_percent = 12.5

    def cut(sql):
        return QueryResult(["k", "v"], [["guid", u] for u in users[:10]], 0, truncated=True)

    result = discover([profile], {}, every_row(cut))
    assert [e.split(":", 1)[0] for e in result.errors] == ["sketch db.users"]
    assert "잘려" in result.errors[0]
    assert "db.users" in caplog.text


def test_a_link_stage_says_what_each_kind_of_its_queries_scanned():
    users = [f"2{i:010d}" for i in range(40_000)]
    profile = table("users", [column("guid", users[:5000], complete=False)], rows=40_000)
    profile.sample_percent = 12.5

    def query(sql):
        return QueryResult(["k", "v"], [], 700)

    assert discover([profile], {}, query).scanned == {"sketch": 1400}  # read, then thin again


def test_a_reference_crowding_the_newest_end_of_its_parents_sampled_range_still_names_it():
    """A user master's ids are known from a sample: its end stops short of the newest id
    by a few spacings of the sample. A child of the newest users' events (an eighth of its
    ids past the sampled end, 4.3 spacings at most) is
    still a reference to it, in every run's sample."""
    from core.analysis.link_keys import names_agree, row_numbers

    start, spacing = 20_025_000_000, 100_000
    sampled = [str(start + i * spacing) for i in range(500)]
    # Its sample of 500 of 30,000,000 rows: as many ids as rows, half the range's numbers
    # (a dense key, its name every such table's own: row_numbers).
    sample = {"sample_rows": 500, "sample_percent": 0.0017}
    users = table("users", [column("guid", sampled, complete=False)], rows=30_000_000)
    users = users.model_copy(update=sample)
    other = users.model_copy(update={"table": "profiles"})
    high = start + 499 * spacing
    older = [str(start + 13 + i * 2 * spacing) for i in range(220)]
    newest = [str(high + 3 * spacing + i * 40_000) for i in range(30)]  # 3 to 4.2 spacings
    events = table(
        "events", [column("guid", older + newest, counts=[2] * 250, complete=False)], rows=10**6
    )
    columns = candidate_columns([users, other, events])
    own = row_numbers(columns)
    by = {str(c): c for c in columns}
    assert "guid" in own
    assert names_agree(by["db.events.guid"], by["db.users.guid"], own)
    # Counts of a row's own, far from the range, are still no reference.
    lines = table("lines", [column("guid", [str(i) for i in range(1, 8)], counts=[9] * 7)])
    [line] = candidate_columns([lines])
    assert not names_agree(line, by["db.users.guid"], own)


def _markets(order: list[str], fact_columns):
    """A shared code table of one code group per service: services S1 and S2 list the
    same three market codes (and their names alike), S3 others; its rows read back in
    `order` of services, as a read without ORDER BY returns them."""
    lists = {"S1": ["APP", "WEB", "PC"], "S2": ["APP", "WEB", "PC"], "S3": ["APP", "TV", "BOX"]}
    rows = [[s, code, f"name-{code}"] for s in order for code in lists[s]]
    codes = Counter(r[1] for r in rows)
    dictionary = table(
        "codes",
        [
            column("svc", sorted(lists), counts=[3, 3, 3]),
            column("code", sorted(codes), counts=[codes[c] for c in sorted(codes)]),
            column("name", sorted({r[2] for r in rows})),
        ],
        rows=len(rows),
    )
    fact = table("users", fact_columns, rows=50, partitioned=True)

    def query(sql):
        if sql.startswith("SELECT CAST"):
            return QueryResult(["svc", "code", "name"], rows, 0)
        return QueryResult([], [["0"] * 10], 0)

    found = discover([dictionary, fact], {}, query)
    return [
        (r.pairs[0].child, [(c.column, c.value) for c in r.parent_conditions])
        for r in found.relationships
        if r.parent_conditions
    ]


def test_groups_holding_a_childs_codes_alike_are_chosen_between_the_same_way_every_run():
    """A game's market codes (named, not numbered) are
    listed alike under four services' groups, and the group the join took followed the
    order the code table's rows came back in, another game's in one run. The group a
    child's table names (its service id beside the codes) is taken; with none named, the
    same one whatever the order."""
    market = column("market_cd", ["APP", "WEB", "PC"], counts=[5, 5, 5])
    for order in (["S1", "S2", "S3"], ["S2", "S3", "S1"], ["S3", "S2", "S1"]):
        assert _markets(order, [market]) == [("market_cd", [("svc", "S1")])]
        named = [market, column("svc_id", ["S2"], counts=[15])]
        assert ("market_cd", [("svc", "S2")]) in _markets(order, named)


def _low_cardinality_case(child_name, parent_name, parent_keys):
    from core.analysis.link_keys import row_numbers

    keys = [str(i) for i in range(parent_keys)]
    parent = table("tiers", [column(parent_name, keys), column("title", keys)], rows=parent_keys)
    child = table("orders", [column(child_name, keys[:2], counts=[50, 50])], rows=100)
    columns = candidate_columns([parent, child])
    rel = Relationship(
        child_table="db.orders",
        parent_table="db.tiers",
        pairs=[Pair(child=child_name, parent=parent_name)],
        evidence=[],
    )
    values = [100, parent_keys, 100, 2, 100, 1, 50, 0, 1, 0]
    judge(rel, Measurement(**dict(zip(MEASURED, values, strict=True))))
    assert rel.status == "join"
    return rel, columns, row_numbers(columns)


MEASURED = [
    "child_rows",
    "parent_rows",
    "child_matched_rows",
    "parent_matched_rows",
    "joined_rows",
    "max_parent_rows_per_child_key",
    "max_child_rows_per_parent_key",
    "child_null_key_rows",
    "max_rows_per_parent_key",
    "parent_duplicate_keys",
]


def test_a_join_inferred_onto_a_parent_of_few_keys_is_left_unconfirmed():
    from core.analysis.link_relationships import (
        LOW_CARDINALITY_PARENT,
        confirmed,
        unconfirm_low_cardinality_parents,
    )

    # A two-valued flag holds a three-row table's keys: values alone tie nothing.
    rel, columns, own = _low_cardinality_case("is_gift", "tier_no", 3)
    unconfirm_low_cardinality_parents([rel], columns, own)
    assert (rel.status, rel.why) == ("shared_domain", LOW_CARDINALITY_PARENT)
    assert not confirmed(rel) and rel.measurement is not None


def test_a_join_onto_few_keys_stands_when_named_declared_or_the_parent_is_large():
    from core.analysis.link_relationships import LOW_CARDINALITY, unconfirm_low_cardinality_parents

    # Its name points at the parent key.
    rel, columns, own = _low_cardinality_case("tier_no", "tier_no", 3)
    unconfirm_low_cardinality_parents([rel], columns, own)
    assert rel.status == "join"
    # Declared by the importer.
    rel, columns, own = _low_cardinality_case("is_gift", "tier_no", 3)
    unconfirm_low_cardinality_parents([rel], columns, own, [rel.model_copy()])
    assert rel.status == "join"
    # A dictionary's group of codes.
    rel, columns, own = _low_cardinality_case("is_gift", "tier_no", 3)
    from core.analysis.link_relationships import Condition

    rel.parent_conditions = [Condition(column="title", value="0")]
    unconfirm_low_cardinality_parents([rel], columns, own)
    assert rel.status == "join"
    # A parent of as many keys as LOW_CARDINALITY: not a few codes.
    rel, columns, own = _low_cardinality_case("is_gift", "tier_no", LOW_CARDINALITY)
    unconfirm_low_cardinality_parents([rel], columns, own)
    assert rel.status == "join"


def _few_keys(child_name: str, parent_table: str, parent_name: str, keys: list[str]):
    """A child of a few of a small parent's keys, joined by them: the join, judged."""
    from core.analysis.link_keys import row_numbers
    from core.analysis.link_relationships import unconfirm_low_cardinality_parents

    parent = table(parent_table, [column(parent_name, keys), column("title", keys)], rows=len(keys))
    child = table("work", [column(child_name, keys[:3], counts=[40, 30, 30])], rows=100)
    columns = candidate_columns([parent, child])
    rel = Relationship(
        child_table="db.work",
        parent_table=f"db.{parent_table}",
        pairs=[Pair(child=child_name, parent=parent_name)],
        evidence=[],
    )
    values = [100, len(keys), 100, 3, 100, 1, 40, 0, 1, 0]
    judge(rel, Measurement(**dict(zip(MEASURED, values, strict=True))))
    unconfirm_low_cardinality_parents([rel], columns, row_numbers(columns))
    return rel.status


def test_a_join_onto_few_keys_stands_where_the_child_is_named_what_the_key_names():
    # A repair's performing_shop holds the shop_id of a table called workshops: the key says
    # what it names (shop), and the role before it is the child's own. Left unconfirmed,
    # "every shop" was read as the shops some repair names.
    shops = ["W1", "W2", "W3", "W4"]
    assert _few_keys("performing_shop", "workshops", "shop_id", shops) == "join"
    # A table called something else holds the codes of whatever it is of (a payment's status
    # beside order_state_codes.status_code): the key's name alone says no table.
    assert _few_keys("shop", "sites", "shop_code", shops) == "shared_domain"
    # Another thing's name, a key of no such ending, or a word the key only holds in part.
    assert _few_keys("performing_team", "workshops", "shop_id", shops) == "shared_domain"
    assert _few_keys("performing_shop", "sites", "shop_title", shops) == "shared_domain"
    assert _few_keys("shop", "sites", "main_shop_id", shops) == "shared_domain"
    assert _few_keys("workshop", "sites", "shop_id", shops) == "shared_domain"


def test_numbers_named_what_a_key_names_join_it_only_in_a_table_of_that_name():
    # A player's level of 1 to 3 lies in any table keyed by level_id: a stage's level is no
    # player's. A repair's shop 1 to 3 in workshops is, as the table's name says so too.
    numbers = [str(n) for n in range(1, 7)]
    assert _few_keys("player_level", "stage_info", "level_id", numbers) == "shared_domain"
    assert _few_keys("performing_shop", "workshops", "shop_id", numbers) == "join"
    assert _few_keys("performing_shop", "workshopsites", "shop_id", numbers) == "shared_domain"


def test_a_key_unique_only_in_a_few_small_groups_of_a_master_is_not_grouped():
    """Synthea: providers' gender was unique only among the two providers with
    125 encounters, so patients' gender was joined to it as a code list, and 'F' named by
    one provider. A column of groups keys the codes in its groups, not in a few."""
    import sys
    from pathlib import Path

    import duckdb

    from core.analysis.link_columns import candidate_columns
    from core.analysis.link_dictionaries import group_of

    sys.path.insert(0, str(Path(__file__).parent))
    import linkbench

    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute("CREATE TABLE tpch.providers (id VARCHAR, name VARCHAR, gender VARCHAR, n VARCHAR)")
    rows = [(f"p{i}", f"Name{i}", "F" if i % 3 else "M", str(100 + i // 4)) for i in range(40)]
    rows += [("p-a", "Margrett284 Davis923", "F", "125"), ("p-b", "Otha286 Roberts511", "M", "125")]
    db.executemany("INSERT INTO tpch.providers VALUES (?, ?, ?, ?)", rows)
    db.execute(
        "CREATE TABLE tpch.patients AS SELECT 'x' || i AS id, "
        "(ARRAY['F', 'M'])[CAST(1 + hash(i) % 2 AS BIGINT)] AS gender FROM range(300) t(i)"
    )
    profiles = linkbench.profiles(db)
    providers = next(p for p in profiles if p.table == "providers")
    table_rows = [list(r) for r in db.execute("SELECT * FROM tpch.providers").fetchall()]
    rel = Relationship(
        child_table="tpch.patients", parent_table="tpch.providers",
        pairs=[Pair(child="gender", parent="gender")], evidence=[],
    )  # fmt: skip
    assert group_of(rel, providers, table_rows, candidate_columns(profiles)) is None


@pytest.mark.parametrize(
    ("profiled_rows", "measured_rows", "matched", "expected"),
    [
        (25_001, 25_001, 25_001, True),
        (25_001, 25_001, 25_000, False),
        (25_002, 25_001, 25_001, None),
    ],
)
def test_complete_child_witness_uses_integer_counts(
    profiled_rows, measured_rows, matched, expected
):
    parent = table("parent", [column("_record_id", ["opaque"])], rows=1)
    child = table(
        "child", [column("_parent_id", ["opaque"], counts=[profiled_rows])], rows=profiled_rows
    )
    candidate = Relationship(
        child_table="db.child",
        parent_table="db.parent",
        pairs=[Pair(child="_parent_id", parent="_record_id")],
        evidence=[],
    )
    result = QueryResult([], [[measured_rows, 1, matched, 1, matched, 1, matched, 0, 1, 0]], 0)
    [link] = discover([parent, child], {}, lambda _: result, provided=[candidate]).relationships
    assert link.verification is not None
    assert link.verification.all_child_rows_matched is expected
    assert ("all_child_rows_matched" in link.verification.model_dump()) is (expected is not None)
