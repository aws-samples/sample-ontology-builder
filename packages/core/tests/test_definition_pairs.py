"""Two definitions of one figure (knowledge/definitions.py): which metric pairs are
candidates, from the structure alone, and how one query by day measures whether they are
one figure written twice or two figures, and which is the smaller count."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult, ScanStopped
from core.knowledge.definitions import (
    DAYS,
    TIME_SPENT,
    candidate_pairs,
    measure_definition_pairs,
)
from core.knowledge.model import Filter, MetricKnowledge

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

PLAYERS = table(
    "g.players",
    [column("player_id", "string", "identifier"), column("country", "string", "code")],
    role="dimension",
    key_columns=["player_id"],
)
EVENTS = table(
    "g.events",
    [
        column("player_id", "string", "identifier"),
        column("kind", "string", "code"),
        column("base_dt", "date", "time"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-03"},
    partition_bytes=1,
    key_columns=["player_id", "base_dt"],
    key_verified=True,
    rows=2,
)
DAILY = table(
    "g.daily",
    [
        column("player_id", "string", "identifier"),
        column("minutes", "double", "measure"),
        column("base_dt", "date", "time"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-03"},
    partition_bytes=1,
    key_columns=["player_id", "base_dt"],
    key_verified=True,
    rows=2,
)


def counting(table_id: str, name: str, target: str = "player_id", **extra) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        name=name,
        label=name,
        table=table_id,
        aggregation="count_distinct",
        target_column=target,
        time_column="base_dt",
        **extra,
    )


ACTIVE_BY_EVENT = counting("g.events", "active")
ACTIVE_BY_DAY = counting("g.daily", "active")


def knowing(*metrics: MetricKnowledge):
    return snapshot(
        [PLAYERS, EVENTS, DAILY],
        [
            join("g.events", "g.players", ("player_id", "player_id")),
            join("g.daily", "g.players", ("player_id", "player_id")),
            join(
                "g.daily", "g.events", ("player_id", "player_id"), ("base_dt", "base_dt")
            ).model_copy(update={"cardinality": "1:1", "coverage": 1.0, "parent_unique": True}),
        ],
        metrics=list(metrics),
    )


def ids(found) -> list[tuple[str, str]]:
    return [(a.id, b.id) for a, b in found]


def test_verified_equivalent_populations_on_two_tables_are_a_candidate():
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    assert ids(candidate_pairs(known)) == [("g.daily.active", "g.events.active")]


def test_equal_counts_and_shared_entities_alone_do_not_nominate_populations():
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    for change in (
        {"cardinality": "N:1"},
        {"coverage": None},
        {"coverage": 0.9},
        {"parent_unique": False},
        {"inner_safe": False},
    ):
        weaker = known.model_copy(
            update={"joins": [*known.joins[:-1], known.joins[-1].model_copy(update=change)]}
        )
        assert candidate_pairs(weaker) == [], change
    assert candidate_pairs(known.model_copy(update={"joins": known.joins[:-1]})) == []


def test_entity_master_and_participating_subset_are_not_definition_alternatives():
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    for change in (
        {"role": "dimension", "time_character": "current_state"},
        {"rows": 3},
        {"key_verified": False},
        {"key_columns": ["kind", "base_dt"]},
    ):
        changed = known.model_copy(
            update={
                "tables": [
                    t.model_copy(update=change) if t.id == "g.events" else t for t in known.tables
                ]
            }
        )
        assert candidate_pairs(changed) == [], change


def test_disjoint_families_and_different_time_meanings_are_not_alternatives():
    from core.knowledge.model import FamilyPartition

    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    split = known.model_copy(
        update={
            "partitioned_families": [
                FamilyPartition(members=["g.events", "g.daily"], key="player_id", shared=0)
            ]
        }
    )
    assert candidate_pairs(split) == []
    for metric in (
        ACTIVE_BY_DAY.model_copy(update={"time_semantics": "state"}),
        ACTIVE_BY_DAY.model_copy(update={"time_column": None}),
        ACTIVE_BY_DAY.model_copy(update={"time_column": "last_update"}),
    ):
        assert candidate_pairs(knowing(ACTIVE_BY_EVENT, metric)) == []
    disjoint = known.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "earliest_partition": {"base_dt": "2026-08-01"},
                        "latest_partition": {"base_dt": "2026-08-31"},
                    }
                )
                if t.id == "g.events"
                else t
                for t in known.tables
            ]
        }
    )
    assert candidate_pairs(disjoint) == []


def test_unproven_populations_can_still_be_compared_explicitly():
    from core.knowledge.definitions import pair_query

    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    known = known.model_copy(update={"joins": known.joins[:-1]})
    assert candidate_pairs(known) == []
    compiled = pair_query(known, (ACTIVE_BY_EVENT, ACTIVE_BY_DAY))
    assert compiled is not None
    sql, read = compiled
    db = loaded(
        known,
        {
            "g.events": [
                ("p1", "view", date(2026, 7, 3)),
                ("p2", "buy", date(2026, 7, 3)),
            ],
            "g.daily": [("p1", 3.0, date(2026, 7, 3))],
        },
    )
    days = read([list(row) for row in _ran(db, sql)])
    assert next(day.values for day in days if day.day == "2026-07-03") == (2.0, 1.0)


def test_a_filter_another_entity_another_aggregation_or_one_table_is_no_candidate():
    shopping = counting(
        "g.events", "shoppers", filters=[Filter(column="kind", op="=", value="buy")]
    )
    kinds = counting("g.events", "kinds", target="kind")
    summed = ACTIVE_BY_DAY.model_copy(
        update={"id": "g.daily.minutes", "aggregation": "sum", "target_column": "minutes"}
    )
    again = counting("g.daily", "players")
    for other in (shopping, kinds, summed):
        assert candidate_pairs(knowing(ACTIVE_BY_DAY, other)) == [], other.id
    # Two of one table are one table's figures, not two definitions across tables.
    assert candidate_pairs(knowing(ACTIVE_BY_DAY, again)) == []
    invalid = ACTIVE_BY_EVENT.model_copy(update={"status": "invalid"})
    assert candidate_pairs(knowing(ACTIVE_BY_DAY, invalid)) == []


def _measured(rows):
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    db = loaded(known, rows)
    asked = []

    def query_within(cap):
        def run(sql):
            asked.append(cap)
            found = [[_plain(v) for v in r] for r in _ran(db, sql)]
            return QueryResult([], found, 40)

        return run

    return measure_definition_pairs(known, query_within, 100, source_id="s"), asked


def test_a_pair_equal_on_every_day_is_one_figure_written_twice():
    rows = {
        "g.events": [("p1", "view", date(2026, 7, 2)), ("p2", "buy", date(2026, 7, 3))],
        "g.daily": [("p1", 3.0, date(2026, 7, 2)), ("p2", 1.0, date(2026, 7, 3))],
    }
    (known, reads), asked = _measured(rows)
    [pair] = known.definition_pairs
    assert (pair.agree, pair.smaller) == (True, None)
    assert [(d.day, d.values) for d in pair.days if d.values != (0.0, 0.0)] == [
        ("2026-07-02", (1.0, 1.0)),
        ("2026-07-03", (1.0, 1.0)),
    ]
    assert len(pair.days) == DAYS  # the newest days both hold, empty ones included
    assert [r.outcome for r in reads] == ["measured"] and asked == [100]
    assert reads[0].estimate is not None  # kept beside what it scanned (scan_floor's sample)


def test_a_pair_apart_on_some_day_is_two_figures_and_says_its_smaller_count_only():
    # p3 has an event on 7/03 and no session row: the daily count is smaller that day.
    rows = {
        "g.events": [("p1", "view", date(2026, 7, 3)), ("p3", "open", date(2026, 7, 3))],
        "g.daily": [("p1", 3.0, date(2026, 7, 3))],
    }
    (known, _), _ = _measured(rows)
    [pair] = known.definition_pairs
    assert pair.metrics == ("g.daily.active", "g.events.active")
    assert (pair.agree, pair.smaller) == (False, "g.daily.active")
    assert [d.values for d in pair.days if d.day == "2026-07-03"] == [(1.0, 2.0)]


def test_a_pair_past_the_budget_or_stopped_is_kept_unmeasured_and_said():
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    after, reads = measure_definition_pairs(known, lambda cap: None, 0, source_id="s")  # type: ignore[arg-type,return-value]
    assert [r.outcome for r in reads] == ["pair.over_budget"]
    [pair] = after.definition_pairs
    assert (pair.agree, pair.days) == (None, [])

    def stopped(cap):
        def run(sql):
            raise ScanStopped("past the cap", scanned_bytes=70)

        return run

    after, reads = measure_definition_pairs(known, stopped, 100, source_id="s")
    assert [(r.outcome, r.scanned_bytes) for r in reads] == [("pair.failed", 70)]
    assert after.definition_pairs[0].agree is None


def test_a_pair_measured_in_an_earlier_round_is_neither_compiled_nor_read_again(monkeypatch):
    # 2026-10-20: every resumed round compiled every pair measured before it again (seconds
    # each on a large project) and the publish never finished.
    import core.knowledge.definitions as definitions

    rows = {
        "g.events": [("p1", "view", date(2026, 7, 2))],
        "g.daily": [("p1", 3.0, date(2026, 7, 2))],
    }
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    db = loaded(known, rows)
    asked = []

    def query_within(cap):
        def run(sql):
            asked.append(sql)
            return QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 40)

        return run

    done: dict = {}
    first, reads = measure_definition_pairs(known, query_within, 100, source_id="s", done=done)
    assert len(asked) == 1 and len(done) == 1
    compiled = []
    original = definitions.pair_query
    monkeypatch.setattr(definitions, "pair_query", lambda *a: compiled.append(a) or original(*a))
    again, again_reads = measure_definition_pairs(
        known, query_within, 100, source_id="s", done=done
    )
    assert compiled == [] and len(asked) == 1
    assert again.definition_pairs == first.definition_pairs and again_reads == reads
    # A pair redefined in between (an edit) is another pair: measured again.
    edited = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY.model_copy(update={"description": "x"}))
    measure_definition_pairs(edited, query_within, 100, source_id="s", done=done)
    assert len(compiled) == 1 and len(asked) == 2


def test_a_pair_past_the_publish_s_time_is_skipped_and_said_not_compiled(monkeypatch):
    import core.knowledge.definitions as definitions

    monkeypatch.setattr(definitions, "pair_query", lambda *a: pytest.fail("compiled"))
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    after, reads = measure_definition_pairs(
        known,
        lambda cap: pytest.fail("read"),  # type: ignore[arg-type,return-value]
        100,
        source_id="s",
        time_left=lambda: 0.0,
    )
    assert [(r.outcome, r.reason) for r in reads] == [("pair.over_budget", TIME_SPENT)]
    [pair] = after.definition_pairs
    assert (pair.agree, pair.days) == (None, [])


def test_a_pair_whose_bound_is_past_what_is_left_or_not_known_runs_and_is_noted():
    """Its bound: the DAYS partitions of both tables, whole (28 bytes here), recorded and
    noted when past what was left or not known; the pair is measured as any other."""
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    caps: list[int] = []

    def within(cap):
        caps.append(cap)
        return lambda sql: QueryResult([], [], 5)

    _, reads = measure_definition_pairs(known, within, 27, source_id="s")
    assert [(r.outcome, r.bound_bytes, r.bound_note) for r in reads] == [
        ("measured", 2 * DAYS, "pair.over_bound")
    ]
    assert caps == [27]
    unsized = known.model_copy(
        update={"tables": [t.model_copy(update={"partition_bytes": None}) for t in known.tables]}
    )
    _, reads = measure_definition_pairs(unsized, within, 10**12, source_id="s")
    assert [(r.outcome, r.bound_bytes, r.bound_note) for r in reads] == [
        ("measured", None, "pair.unbounded")
    ]


def test_a_person_decides_which_definition_is_the_project_s_and_it_outlives_a_reanalysis():
    from core.knowledge.edit import (
        DefinitionDecide,
        DefinitionUndecide,
        EditError,
        apply_change,
        recorded,
        replay,
    )
    from core.knowledge.model import DefinitionPair

    ids = ("g.daily.active", "g.events.active")
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [DefinitionPair(metrics=ids, agree=False)]}
    )
    decided = recorded(known, [DefinitionDecide(metrics=ids, metric="g.events.active")])
    assert decided.definition_pairs[0].decided == "g.events.active"
    # A new analysis finds the pair again, undecided: the person's decision is replayed.
    again, skipped = replay(known.model_copy(update={"edits": decided.edits}))
    assert (again.definition_pairs[0].decided, skipped) == ("g.events.active", [])
    undecided = apply_change(again, DefinitionUndecide(metrics=ids))
    assert undecided.definition_pairs[0].decided is None
    with pytest.raises(EditError):
        apply_change(known, DefinitionDecide(metrics=ids, metric="g.players.count"))
    with pytest.raises(EditError):
        apply_change(known, DefinitionDecide(metrics=("a.x", "b.y"), metric="a.x"))


def test_a_pair_one_of_whose_metrics_a_person_may_not_see_is_no_pair_to_them():
    from core.knowledge.model import DefinitionPair
    from core.query.firewall import DataScope, visible

    ids = ("g.daily.active", "g.events.active")
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [DefinitionPair(metrics=ids, agree=False)]}
    )
    assert visible(
        known, DataScope(tables=frozenset({"g.daily", "g.events", "g.players"}))
    ).definition_pairs
    assert (
        visible(known, DataScope(tables=frozenset({"g.daily", "g.players"}))).definition_pairs == []
    )


def test_a_reanalysis_that_could_not_measure_keeps_what_was_measured():
    from core.knowledge.merge import replace_source
    from core.knowledge.model import DefinitionDay, DefinitionPair

    ids = ("g.daily.active", "g.events.active")
    measured = DefinitionPair(
        metrics=ids,
        days=[DefinitionDay(day="2026-07-03", values=(1.0, 2.0))],
        agree=False,
        smaller="g.daily.active",
    )
    active = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [measured]}
    )
    fresh = active.model_copy(update={"definition_pairs": [DefinitionPair(metrics=ids)]})
    [kept] = replace_source(active, fresh, "s").definition_pairs
    assert (kept.agree, kept.smaller, kept.days) == (False, "g.daily.active", measured.days)


def test_only_metrics_named_as_one_figure_are_a_candidate_never_two_figures_of_one_entity():
    # Both count the players of the day: the structure pairs them; their names do not.
    active = ACTIVE_BY_EVENT.model_copy(update={"label": "활동 플레이어 수"})
    paying = ACTIVE_BY_DAY.model_copy(update={"label": "결제 플레이어 수"})
    assert candidate_pairs(knowing(active, paying)) == []
    # Named as one figure (one's label is the alias the other's label ends with): a
    # candidate, to be measured.
    au = ACTIVE_BY_DAY.model_copy(update={"label": "활동 플레이어 수 (AU)"})
    short = ACTIVE_BY_EVENT.model_copy(update={"label": "AU"})
    assert ids(candidate_pairs(knowing(short, au))) == [("g.daily.active", "g.events.active")]
    # A synonym of one that is the other's name, too.
    said = paying.model_copy(update={"synonyms": ["활동 플레이어 수"]})
    assert ids(candidate_pairs(knowing(active, said))) == [("g.daily.active", "g.events.active")]


def test_a_pass_that_could_not_measure_keeps_what_was_measured_and_the_person_s_decision():
    from core.knowledge.model import DefinitionDay, DefinitionPair

    ids = ("g.daily.active", "g.events.active")
    measured = DefinitionPair(
        metrics=ids,
        days=[DefinitionDay(day="2026-07-03", values=(1.0, 2.0))],
        agree=False,
        smaller="g.daily.active",
        decided="g.events.active",
    )
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [measured]}
    )
    after, reads = measure_definition_pairs(known, lambda cap: None, 0, source_id="s")  # type: ignore[arg-type,return-value]
    assert [r.outcome for r in reads] == ["pair.over_budget"]
    assert after.definition_pairs == [measured]


def test_a_pair_is_nominated_on_the_knowledge_as_published_a_person_s_synonym_included():
    # The analysis named them apart; a person's synonym names them one figure.
    paying = ACTIVE_BY_DAY.model_copy(update={"label": "접속 플레이어 수"})
    active = ACTIVE_BY_EVENT.model_copy(update={"label": "활동 플레이어 수"})
    assert candidate_pairs(knowing(active, paying)) == []
    said = paying.model_copy(update={"synonyms": ["활동 플레이어 수"]})
    after, _ = measure_definition_pairs(knowing(active, said), lambda cap: None, 0, source_id="s")  # type: ignore[arg-type,return-value]
    assert [p.metrics for p in after.definition_pairs] == [("g.daily.active", "g.events.active")]


def test_another_source_s_pairs_stay_as_they_were():
    from core.knowledge.model import DefinitionPair

    theirs = DefinitionPair(metrics=("x.a.n", "x.b.n"), agree=True)
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [theirs]}
    )
    after, _ = measure_definition_pairs(known, lambda cap: None, 0, source_id="s")  # type: ignore[arg-type,return-value]
    assert after.definition_pairs[0] == theirs and len(after.definition_pairs) == 2


def test_tables_of_no_known_day_are_counted_whole_only_when_small():
    from core.knowledge.definitions import WHOLE_ROWS, pair_query

    undated = {"latest_partition": {}, "temporal_partition_keys": []}
    small = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={
            "tables": [
                t.model_copy(update={**undated, "rows": 1000}) if t.id != "g.players" else t
                for t in knowing().tables
            ]
        }
    )
    pair = (ACTIVE_BY_DAY, ACTIVE_BY_EVENT)
    sql, _ = pair_query(small, pair)  # type: ignore[misc]
    assert "2026" not in sql  # no period: every row, by day
    big = small.model_copy(
        update={
            "tables": [
                t.model_copy(update={"rows": WHOLE_ROWS + 1}) if t.id == "g.events" else t
                for t in small.tables
            ]
        }
    )
    assert pair_query(big, pair) is None
    unknown = small.model_copy(
        update={"tables": [t.model_copy(update={"rows": None}) for t in small.tables]}
    )
    assert pair_query(unknown, pair) is None


def test_a_pair_whose_rows_span_decades_is_measured_its_calendar_past_trino_s_sequence():
    # 2026-10-20: five pairs failed on Athena, "result of sequence function must not have
    # more than 10000 entries": a calendar from the rows' first day to their last, one
    # sequence() of more than 10,000 days. The executor holds Trino's bound (trino_duckdb).
    undated = {"latest_partition": {}, "temporal_partition_keys": [], "rows": 1000}
    known = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY)
    known = known.model_copy(
        update={
            "tables": [
                t.model_copy(update=undated) if t.id != "g.players" else t for t in known.tables
            ]
        }
    )
    rows = {
        "g.events": [("p1", "view", date(1990, 1, 1)), ("p2", "buy", date(2026, 7, 3))],
        "g.daily": [("p1", 3.0, date(1990, 1, 1)), ("p2", 1.0, date(2026, 7, 3))],
    }
    db = loaded(known, rows)

    def query_within(cap):
        return lambda sql: QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 40)

    after, reads = measure_definition_pairs(known, query_within, 100, source_id="s")
    assert [r.outcome for r in reads] == ["measured"], reads[0].reason
    [pair] = after.definition_pairs
    days = {d.day: d.values for d in pair.days}
    # Every day laid from the first row to the last, the newest shown (an answer's rows).
    assert len(days) == len(pair.days) > 1000
    assert days["2026-07-03"] == (1.0, 1.0) and days["2026-01-01"] == (0.0, 0.0)
    assert pair.agree is True
