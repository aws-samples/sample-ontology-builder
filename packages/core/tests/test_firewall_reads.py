"""firewall.reads, which guard_sql's table set moved onto: every query the tests and the
attack corpus send the firewall is read as it was before the move (firewall_before, the
oracle), and the joins an answer says it read are the ones its SQL matched rows on."""

import json
from pathlib import Path

import firewall_before
import pytest

from knoria_core.query.firewall import DataScope, Refused, guard_sql, reads

TABLES = {
    "dw.sales": {"guid", "amt", "country_cd", "base_dt"},
    "dw.users": {"guid", "email", "manager"},
    "meta.country": {"iso2_cd", "local_nm"},
}

# Every call guard_sql had over the Python suite and the phase 0 attack corpus (with its
# variants) before the move: the query, the source's tables and the person's scope.
# Plain text, one line each, that every scanner reads (a source's tables, then the calls).
CORPUS = Path(__file__).parent / "golden" / "firewall_corpus.jsonl"


def _corpus() -> tuple[dict[str, dict[str, list[str]]], list[dict]]:
    sources, calls = {}, []
    for line in CORPUS.read_text(encoding="utf-8").splitlines():
        recorded = json.loads(line)
        if "tables" in recorded:
            sources[recorded["source"]] = recorded["tables"]
        else:
            calls.append(recorded)
    return sources, calls


def _scope(recorded: dict) -> DataScope:
    return DataScope(
        tables=None if recorded["tables"] is None else frozenset(recorded["tables"]),
        denied_columns=frozenset(recorded["denied_columns"]),
        no_star=frozenset(recorded["no_star"]),
    )


def _outcome(guard, sql, tables, scope):
    try:
        return "read", sorted(guard(sql, tables, scope))
    except Refused as refused:
        return "refused", str(refused)


def test_every_recorded_query_reads_the_same_tables_as_before_the_move():
    sources, calls = _corpus()
    assert len(calls) > 1000
    differ, refused = [], 0
    for call in calls:
        tables, scope = sources[call["source"]], _scope(call["scope"])
        before = _outcome(firewall_before.guard_sql, call["sql"], tables, scope)
        after = _outcome(guard_sql, call["sql"], tables, scope)
        refused += before[0] == "refused"
        if before != after:
            differ.append((call["sql"], before, after))
    # The same tables read, or refused with the same words: neither more nor fewer.
    assert not differ, f"{len(differ)} read otherwise, the first: {differ[0]}"
    assert refused > len(calls) // 3  # what it refuses is checked as much as what it lets by


def test_the_corpus_holds_the_attacks_and_what_they_were_refused_for():
    _, calls = _corpus()
    attacks = [c for c in calls if c.get("from") == "attack"]
    assert len(attacks) >= 50
    assert sum(c.get("variant", "") != "" for c in attacks) >= 4 * 50


def _joins(sql, tables=TABLES):
    return reads(sql, tables).joins


def test_a_join_is_the_columns_its_on_equates():
    sql = (
        'SELECT t1."local_nm", sum(t0."amt") FROM "dw"."sales" t0 '
        'LEFT JOIN "meta"."country" t1 ON t0."country_cd" = t1."iso2_cd" GROUP BY 1'
    )
    assert _joins(sql) == (("dw.sales.country_cd", "meta.country.iso2_cd"),)
    assert reads(sql, TABLES).joins_complete


def test_a_join_is_read_through_ctes_and_subqueries_to_the_table_column():
    sql = (
        "WITH s AS (SELECT guid, amt FROM dw.sales), u AS (SELECT x.guid AS id FROM dw.users x)"
        " SELECT sum(s.amt) FROM s JOIN (SELECT id FROM u) v ON s.guid = v.id"
    )
    assert _joins(sql) == (("dw.sales.guid", "dw.users.guid"),)
    assert reads(sql, TABLES).joins_complete


def test_an_implicit_join_and_a_correlated_subquery_are_joins_too():
    implicit = "SELECT count(*) FROM dw.sales s, dw.users u WHERE s.guid = u.guid AND s.amt > 0"
    assert _joins(implicit) == (("dw.sales.guid", "dw.users.guid"),)
    exists = (
        "SELECT count(*) FROM dw.sales s WHERE EXISTS "
        "(SELECT 1 FROM dw.users u WHERE u.guid = s.guid AND u.email LIKE '%x')"
    )
    assert _joins(exists) == (("dw.sales.guid", "dw.users.guid"),)


def test_a_self_join_is_a_join_and_one_table_s_own_columns_are_not():
    self_join = "SELECT count(*) FROM dw.users a JOIN dw.users b ON a.manager = b.guid"
    assert _joins(self_join) == (("dw.users.guid", "dw.users.manager"),)
    own = "SELECT count(*) FROM dw.users a WHERE a.manager = a.guid"
    assert _joins(own) == ()


def test_a_join_on_what_a_query_computes_is_not_guessed():
    sql = (
        "SELECT count(*) FROM dw.sales s JOIN "
        "(SELECT upper(guid) AS g FROM dw.users) u ON s.guid = u.g"
    )
    got = reads(sql, TABLES)
    assert got.joins == () and not got.joins_complete
    assert got.tables == {"dw.sales", "dw.users"}


def test_a_name_in_a_literal_or_a_comment_is_no_table_read():
    sql = "SELECT count(*) /* dw.users */ FROM dw.sales WHERE country_cd <> 'dw.users'"
    assert reads(sql, TABLES).tables == {"dw.sales"}


def test_what_the_firewall_refuses_reads_nothing():
    scope = DataScope(denied_columns=frozenset({"dw.users.email"}))
    with pytest.raises(Refused):
        reads("SELECT email FROM dw.users", TABLES, scope)


def _ranges(sql, *columns):
    return dict(reads(sql, TABLES, ranged=columns).ranges)


def test_a_column_s_range_is_what_its_comparisons_keep():
    key = "dw.sales.base_dt"
    between = "SELECT sum(amt) FROM dw.sales WHERE base_dt BETWEEN '2026-07-01' AND '2026-07-31'"
    assert _ranges(between, key) == {key: ("2026-07-01", "2026-07-31")}
    both = (
        "SELECT sum(amt) FROM dw.sales s WHERE '2026-07-01' <= s.base_dt "
        "AND s.base_dt < DATE '2026-08-01' AND s.amt > 0"
    )
    assert _ranges(both, key) == {key: ("2026-07-01", "2026-08-01")}
    listed = "SELECT sum(amt) FROM dw.sales WHERE base_dt IN ('2026-07-03', '2026-07-01')"
    assert _ranges(listed, key) == {key: ("2026-07-01", "2026-07-03")}
    assert _ranges("SELECT sum(amt) FROM dw.sales WHERE base_dt = '2026-07-29'", key) == {
        key: ("2026-07-29", "2026-07-29")
    }


def test_a_range_kept_outside_a_cte_keeps_what_it_reads_and_a_reading_unkept_is_whole():
    key = "dw.sales.base_dt"
    outer = (
        "WITH s AS (SELECT base_dt, amt FROM dw.sales) "
        "SELECT sum(amt) FROM s WHERE base_dt >= '2026-07-01'"
    )
    assert _ranges(outer, key) == {key: ("2026-07-01", None)}
    twice = (
        "SELECT (SELECT sum(amt) FROM dw.sales WHERE base_dt = '2026-07-01'), "
        "(SELECT sum(amt) FROM dw.sales)"
    )
    assert _ranges(twice, key) == {key: (None, None)}
    widened = (
        "SELECT a.amt - b.amt FROM (SELECT sum(amt) AS amt FROM dw.sales "
        "WHERE base_dt = '2026-07-02') a CROSS JOIN (SELECT sum(amt) AS amt FROM dw.sales "
        "WHERE base_dt = '2026-06-02') b"
    )
    assert _ranges(widened, key) == {key: ("2026-06-02", "2026-07-02")}


def test_a_range_is_said_only_of_a_table_the_query_reads():
    assert _ranges("SELECT count(*) FROM dw.users", "dw.sales.base_dt") == {}
