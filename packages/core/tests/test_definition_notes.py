"""What an answer says of a figure with two definitions (query/definition_notes.py), on
every path: the other definition named while undecided, the project's named on the other
side once decided, nothing for a pair equal on every measured day, and nothing when what
the SQL counts cannot be told (never a guessed note)."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.model import DefinitionPair
from knoria_core.query.answer import answer
from knoria_core.query.path import Path, PathAnswer
from knoria_core.query.read import answer_read
from knoria_core.query.spec import Measure, Period, QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_definition_pairs import ACTIVE_BY_DAY, ACTIVE_BY_EVENT, knowing
from test_query import FakeModel

IDS = ("g.daily.active", "g.events.active")
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 3), quote="2026년 7월 1일~3일")


def paired(agree: bool = False, decided: str | None = None):
    pair = DefinitionPair(metrics=IDS, agree=agree, decided=decided)
    return knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(update={"definition_pairs": [pair]})


def by_spec(known, metric: str):
    spec = QuerySpec(answerable=True, measures=[Measure(metric=metric, label="활동")], period=JULY)
    return answer(
        f"{JULY.quote} 활동 플레이어 수", known, client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["7"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip


def by_sql(known, engine: str, sql: str):
    cannot = {"answerable": False, "unsupported": "재집계", "reason": "표현 못 함"}
    got = PathAnswer(
        status="answered", sql=sql, columns=["n"], rows=[["7"]], read=answer_read(known, sql, None)
    )
    return answer(
        "7월 활동 플레이어 수", known, client=FakeModel(cannot), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["7"]], 0), today=date(2026, 7, 30),
        later=[Path(engine=engine, run=lambda q, s, p: got)],
    )  # fmt: skip


def said(found) -> list[tuple[str, dict]]:
    return [(n.code, n.params) for n in found.notes if n.code.startswith("figure.")]


EVENTS_SQL = (
    'SELECT COUNT(DISTINCT t."player_id") AS "n" FROM "g"."events" AS t '
    "WHERE t.\"base_dt\" BETWEEN DATE '2026-07-01' AND DATE '2026-07-03'"
)


def test_the_queryspec_s_figure_names_its_other_definition_while_undecided():
    found = by_spec(paired(), "g.events.active")
    assert found.status == "answered"
    assert said(found) == [
        (
            "figure.other_definition",
            {"metric": "active", "table": "events", "other": "active", "other_table": "daily"},
        )
    ]


@pytest.mark.parametrize("engine", ["ontop", "direct"])
def test_sql_another_path_wrote_counting_a_pair_metric_names_its_other_definition(engine):
    found = by_sql(paired(), engine, EVENTS_SQL)
    assert [code for code, _ in said(found)] == ["figure.other_definition"]


def test_a_pair_equal_on_every_measured_day_or_unmeasured_says_nothing():
    assert said(by_spec(paired(agree=True), "g.events.active")) == []
    unmeasured = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [DefinitionPair(metrics=IDS)]}
    )
    assert said(by_spec(unmeasured, "g.events.active")) == []


def test_once_decided_the_chosen_side_says_nothing_and_the_other_names_the_project_s():
    known = paired(decided="g.events.active")
    assert said(by_spec(known, "g.events.active")) == []
    assert said(by_spec(known, "g.daily.active")) == [
        (
            "figure.project_definition",
            {"project": "active", "project_table": "events", "metric": "active", "table": "daily"},
        )
    ]
    assert [c for c, _ in said(by_sql(known, "direct", EVENTS_SQL))] == []


@pytest.mark.parametrize(
    "sql",
    [
        # Its own condition: the players who bought, not the figure either metric defines.
        EVENTS_SQL + " AND t.\"kind\" = 'buy'",
        # A count of an expression: what it counts is not one metric's column.
        'SELECT COUNT(DISTINCT t."player_id" || t."kind") AS "n" FROM "g"."events" AS t',
        # Not SQL this reads.
        "SELECT FROM WHERE",
    ],
)
def test_sql_whose_count_cannot_be_told_to_be_a_pair_metric_says_nothing(sql):
    assert said(by_sql(paired(), "direct", sql)) == []


def test_every_catalog_marks_a_pair_measured_apart_and_which_is_the_project_s(monkeypatch):
    from knoria_core.query import direct, intent, sparql

    # Ontop's graph offered every table (keyless tables are not mapped otherwise).
    monkeypatch.setattr(sparql, "mapped_tables", lambda known: list(known.tables))

    def marks(known):
        by_id = {m["id"]: m for m in intent.catalog(known)["metrics"]}
        found = {
            "intent": {
                i: {k: v for k, v in m.items() if "definition" in k} for i, m in by_id.items()
            },
            "direct": [
                {k: v for k, v in m.items() if "definition" in k}
                for m in direct.catalog(known)["metrics"]
            ],
            "sparql": [
                {k: v for k, v in m.items() if "definition" in k}
                for m in sparql.vocabulary(known)["metrics"]
            ],
        }
        return found

    # Undecided: no mark (the answer names the other definition instead).
    undecided = marks(paired())
    assert all(not m for m in undecided["intent"].values())
    assert all(not m for m in [*undecided["direct"], *undecided["sparql"]])
    decided = marks(paired(decided="g.events.active"))
    assert decided["intent"] == {
        "g.events.active": {"project_definition": True},
        "g.daily.active": {"project_definition_is": "g.events.active"},
    }
    assert {"project_definition_is": "active (events)"} in decided["direct"]
    assert {"project_definition_is": "active (g.events)"} in decided["sparql"]
    # Equal on every measured day: no mark anywhere.
    alike = marks(paired(agree=True))
    assert all(not m for m in alike["intent"].values())
    assert all(not m for m in [*alike["direct"], *alike["sparql"]])
