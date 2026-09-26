import sqlglot

from knoria_core.analysis.athena import QueryResult
from knoria_core.analysis.link import (
    Measurement,
    Pair,
    Relationship,
    align,
    candidate_columns,
    discover,
    fanout_sql,
    hash64,
    judge,
    sketch_limit,
    sketch_sql,
)
from knoria_core.analysis.profile import ColumnProfile, PartitionPin, TableProfile, ValueCount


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
        return QueryResult([], [["0"] * 8], 0)

    rels = discover([dictionary, fact], {}, query).relationships
    [scoped] = [r for r in rels if r.parent_conditions]
    assert scoped.pairs == [Pair(child="user_type_cd", parent="code")]
    assert scoped.parent_conditions[0].column == "group_id"
    sql = fanout_sql(scoped, "", "")
    assert '"group_id" = \'G' in sql
    sqlglot.parse_one(sql, dialect="trino")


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
        repeats = "1" if "concat_ws" in sql else "2"
        return QueryResult([], [["100", "51", "100", "10", "100", repeats, "10", "0"]], 0)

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


def test_na_is_a_code_not_a_missing_value():
    from knoria_core.analysis.link import SENTINELS

    assert "NA" not in SENTINELS and "N/A" in SENTINELS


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
    assert "'2026-07-29', '2026-07-28', '2026-07-27'" in sql and "c.d = p.d" in sql
    sqlglot.parse_one(sql, dialect="trino")

    # A user that has two rows a day is not a parent to join a day to.
    rel = joined()
    align(rel, profiles, filters, answering("300", "288", "2", "3"))
    assert rel.aligned_on is None
    # Found on the newest day only, the parent is not joined day by day.
    rel = joined()
    align(rel, profiles, filters, answering("300", "100", "1", "3"))
    assert rel.aligned_on is None
    # A table without a daily partition is joined as it is.
    rel = joined()
    align(rel, {**profiles, "db.users": table("users", [])}, filters, answering("1", "1", "1", "3"))
    assert rel.aligned_on is None


def test_a_small_dated_dimension_is_read_as_a_dictionary_of_its_newest_day():
    codes = ["2000001", "2000002", "2000003"]
    dimension = table(
        "svc_dim",
        [
            column("dim_type", ["ITEM", "GACHA"], counts=[3, 3]),
            column("dim_cd", codes, counts=[2, 2, 2]),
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
    rows = [["ITEM", c, f"item {c}"] for c in codes] + [["GACHA", c, f"gacha {c}"] for c in codes]
    asked = []

    def query(sql):
        asked.append(sql)
        if sql.startswith("SELECT CAST"):
            return QueryResult(["dim_type", "dim_cd", "dim_nm"], rows, 0)
        return QueryResult([], [["0"] * 8], 0)

    # A pinned partition's filter, as profile.partition_filter writes it.
    filters = {"db.svc_dim": " WHERE \"dt\" = '2026-09-01'"}
    rels = discover([dimension, goods], filters, query).relationships
    [scoped] = [r for r in rels if r.parent_conditions]
    # Seven-digit codes are identifiers, not small integers that fit anywhere.
    assert scoped.pairs == [Pair(child="goods_cd", parent="dim_cd")]
    assert any('FROM "db"."svc_dim" WHERE "dt" = \'2026-09-01\' LIMIT' in sql for sql in asked)
    for sql in asked:
        sqlglot.parse_one(sql, read="trino")


def test_a_small_log_of_one_day_is_not_a_dictionary_but_a_reloaded_dimension_is():
    from knoria_core.analysis.link import is_dictionary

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
    from knoria_core.knowledge.assemble import label_column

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

    from knoria_core.analysis.link import names_agree

    def col(name, table_name):
        return type("C", (), {"name": name, "table": table_name})()

    assert names_agree(col("buyer_player_id", "t"), col("player_id", "players"))
    assert names_agree(col("guild_member_id", "t"), col("id", "guild_members"))
    assert not names_agree(col("id", "guild_members"), col("id", "player_daily"))
    assert not names_agree(col("playtime_min", "t"), col("player_id", "players"))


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


def _users_and_payments(held: int):
    """30 million users sampled (a unique guid, compared on a coarse sketch), and a day's
    payments by 12 of them, `held` of whom the users table holds."""
    users = table("users", [column("guid", [f"u{i}" for i in range(5000)], complete=False)])
    users = users.model_copy(update={"partition_rows": 30_000_000, "sample_percent": 0.02})
    payers = [f"u{i}" for i in range(12)]
    payments = table(
        "payments",
        [column("guid", payers, counts=[8] * 12), column("paid", ["1", "2"], counts=[48, 48])],
        rows=96,
    )
    asked: list[str] = []

    def query(sql):
        asked.append(sql)
        if sql.startswith("WITH s AS"):  # the users' sketch at its level: no payer is in it
            return QueryResult([], [], 0)
        if sql.startswith("SELECT DISTINCT CAST"):
            sqlglot.parse_one(sql, dialect="trino")
            return QueryResult([], [[p] for p in payers[:held]], 0)
        if sql.startswith("WITH cs AS"):  # the join measured: the payers held match
            return QueryResult(
                [], [["96", "30000000", str(8 * held), str(held), "96", "1", "8", "0"]], 0
            )
        return QueryResult([], [], 0)

    return [users, payments], query, asked


def test_a_small_column_beside_a_large_key_is_looked_up_in_it_not_lost_on_its_sketch():
    profiles, query, asked = _users_and_payments(held=9)
    rels = discover(profiles, {}, query).relationships
    [join] = [r for r in rels if r.child_table == "db.payments"]
    assert (join.parent_table, join.pairs[0].child, join.status) == ("db.users", "guid", "join")
    [evidence] = join.evidence
    assert (evidence.looked_up, evidence.shared, evidence.containment) == (True, 9, 0.75)
    [lookup] = [sql for sql in asked if sql.startswith("SELECT DISTINCT CAST")]
    assert "'u11'" in lookup  # every payer is looked up, in one query for the key

    # Held by the key only in part, the payers are not a candidate.
    profiles, query, _ = _users_and_payments(held=4)
    assert not [
        r for r in discover(profiles, {}, query).relationships if r.parent_table == "db.users"
    ]


def test_columns_a_sketch_compares_well_are_not_looked_up():
    profiles, query, asked = _users_and_payments(held=9)
    users = profiles[0].model_copy(update={"partition_rows": 5000, "sample_percent": 100.0})
    # 2,000 payers keep about 60 values at the users' level (5,000 guids): enough to
    # compare on the sketches, so nothing is looked up.
    many = [f"u{i}" for i in range(2000)]
    payments = table("payments", [column("guid", many)], rows=2000)
    discover([users, payments], {}, query)
    assert not [sql for sql in asked if sql.startswith("SELECT DISTINCT CAST")]


def test_values_without_the_key_form_are_not_looked_up_in_it():
    # A free-text column of 8-digit numbers is unique and holds 1 to 60 somewhere; a
    # level of 1 to 60 is still no reference to it.
    numbers = table(
        "users", [column("info", [str(10_000_000 + i) for i in range(5000)], complete=False)]
    )
    numbers = numbers.model_copy(update={"partition_rows": 30_000_000, "sample_percent": 0.02})
    levels = table("players", [column("level", [str(i) for i in range(1, 61)])], rows=600)
    asked: list[str] = []
    discover([numbers, levels], {}, lambda sql: asked.append(sql) or QueryResult([], [], 0))
    assert not [sql for sql in asked if sql.startswith("SELECT DISTINCT CAST")]


def test_a_code_repeated_over_its_rows_is_not_looked_up_in_a_large_key():
    profiles, query, asked = _users_and_payments(held=9)
    [users, _] = profiles
    # 12 markets over 960 payments: a code, not a reference to 30 million users.
    markets = table(
        "payments", [column("market", [f"u{i}" for i in range(12)], counts=[80] * 12)], rows=960
    )
    discover([users, markets], {}, query)
    assert not [sql for sql in asked if sql.startswith("SELECT DISTINCT CAST")]
