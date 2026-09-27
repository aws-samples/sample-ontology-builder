"""The check every compiled query goes through (conftest.py): two relations one scope
sees never share a name. The golden corpora and every test that compiles are held to it
there; these say what it finds."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from aliases import shared_aliases


def test_a_rule_read_inside_a_subquery_under_the_subquery_s_own_name_is_found():
    sql = (
        "SELECT count(*) FROM g.logins AS t0 LEFT JOIN (SELECT DISTINCT x0.player_id AS k "
        "FROM g.purchases AS x0 WHERE NOT EXISTS (SELECT 1 FROM g.players AS x0 "
        "WHERE x0.player_id = x0.player_id AND x0.is_test = 'Y')) AS h0 ON h0.k = t0.player_id"
    )
    assert shared_aliases(sql) == {"x0"}


def test_two_joins_under_one_name_are_found():
    sql = "SELECT 1 FROM a AS t0 JOIN b AS t1 ON t0.k = t1.k JOIN c AS t1 ON t0.k = t1.k"
    assert shared_aliases(sql) == {"t1"}


def test_a_derived_table_named_like_the_table_it_reads_is_found():
    sql = "SELECT b.d FROM (SELECT b.d FROM (SELECT 1 AS d) AS b) AS b"
    assert shared_aliases(sql) == {"b"}


def test_queries_side_by_side_may_use_the_same_names():
    sql = (
        "SELECT s0.m, s1.m FROM (SELECT count(*) AS m FROM a AS t0) AS s0 "
        "CROSS JOIN (SELECT count(*) AS m FROM a AS t0) AS s1"
    )
    assert shared_aliases(sql) == set()
