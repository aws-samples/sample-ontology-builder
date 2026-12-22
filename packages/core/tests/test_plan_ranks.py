"""Each group's place among the groups by one of its figures (definition table derive.rank,
D43): its rank (ties share a place, the next skips), dense rank (none skips), percent rank
((rank - 1) / (n - 1)), cumulative share (the groups up to its figure, ties in) or ntile
bucket (the first buckets one more when they do not divide evenly, ties split by the
groups' keys), the lowest first or the highest as written, among every group the
question's rows make or those alike in one dimension; a group of no figure has no place
and is counted by none. Counted before the groups are labelled, kept or cut by any figure;
a place among fewer groups, or among all of them kept after by a dimension, is a query
over another. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import sys
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.knowledge.model import RowIdentity
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import Derive, DerivedFigure, Keep, walk
from core.query.plan.render import describe
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

T = date(2026, 7, 31)
DEALS = table(
    "crm.deals",
    [
        column("deal_id", "string", "identifier"),
        column("rep_id", "string", "identifier"),
        column("team", "string", "code", values=["A", "B"]),
        column("stage", "string", "code", values=["won", "open"]),
        column("amount", "double", "measure"),
        column("closed_on", "date", "time"),
    ],
    key_columns=["deal_id"],
    key_verified=True,
)
KNOWN = snapshot([DEALS])
# Each rep's total: R1 100, R2 95, R3 90, R4 85, R5 70, R6 70, R7 50; R8 none (its one deal
# has no amount). Team A: R1, R2, R4, R6; team B: R3, R5, R7, R8.
ROWS = {
    "crm.deals": [
        ("d1", "R1", "A", "won", 60.0, date(2026, 7, 1)),
        ("d2", "R1", "A", "won", 40.0, date(2026, 7, 9)),
        ("d3", "R2", "A", "won", 95.0, date(2026, 7, 3)),
        ("d4", "R3", "B", "open", 90.0, date(2026, 7, 4)),
        ("d5", "R4", "A", "won", 85.0, date(2026, 7, 5)),
        ("d6", "R5", "B", "won", 70.0, date(2026, 7, 6)),
        ("d7", "R6", "A", "open", 70.0, date(2026, 7, 2)),
        ("d8", "R7", "B", "won", 50.0, date(2026, 7, 8)),
        ("d9", "R8", "B", "open", None, date(2026, 7, 7)),
    ]
}
REP = {"table": "crm.deals", "column": "rep_id", "label": "rep"}
TEAM = {"table": "crm.deals", "column": "team", "label": "team"}


def total(label: str = "total", **extra) -> dict:
    return {
        "table": "crm.deals",
        "column": "amount",
        "aggregation": "sum",
        "label": label,
        **extra,
    }


def place(op: str, of: int = 0, *, lowest: bool = False, label: str = "", **extra) -> dict:
    return {"label": label or op, "derive": {"op": op, "of": of, "lowest": lowest, **extra}}


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate(
        {"answerable": True, "measures": list(measures), "dimensions": [REP], **extra}
    )


def answered(s: QuerySpec, known=KNOWN, rows=ROWS):
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    return planned, sorted((tuple(r) for r in got), key=repr)


def test_rank_and_dense_rank_differ_exactly_on_ties():
    _, got = answered(spec(total(), place("rank"), place("dense_rank")))
    assert got == [
        ("R1", 100.0, 1, 1),
        ("R2", 95.0, 2, 2),
        ("R3", 90.0, 3, 3),
        ("R4", 85.0, 4, 4),
        ("R5", 70.0, 5, 5),
        ("R6", 70.0, 5, 5),
        # After the tie: rank skips the place the tie took, dense rank does not.
        ("R7", 50.0, 7, 6),
        # No figure, no place: never last, never counted.
        ("R8", None, None, None),
    ]


def test_percent_rank_and_cume_dist_count_only_the_groups_with_a_figure():
    _, got = answered(
        spec(total(), place("percent_rank", lowest=True), place("cume_dist", lowest=True))
    )
    # Seven groups placed (R8 has none), the lowest first: (rank - 1) / 6 and the share up
    # to the figure, the tie at 70 counted whole by both.
    assert got == [
        ("R1", 100.0, 1.0, 1.0),
        ("R2", 95.0, 5 / 6, 6 / 7),
        ("R3", 90.0, 4 / 6, 5 / 7),
        ("R4", 85.0, 3 / 6, 4 / 7),
        ("R5", 70.0, 1 / 6, 3 / 7),
        ("R6", 70.0, 1 / 6, 3 / 7),
        ("R7", 50.0, 0.0, 1 / 7),
        ("R8", None, None, None),
    ]


def test_a_place_within_a_dimension_is_among_the_groups_alike_in_it():
    asked = spec(
        total(),
        place("percent_rank", lowest=True, label="in the team", within=1),
        place("percent_rank", lowest=True, label="of all"),
        dimensions=[REP, TEAM],
    )
    _, got = answered(asked)
    assert got == [
        ("R1", "A", 100.0, 1.0, 1.0),
        ("R2", "A", 95.0, 2 / 3, 5 / 6),
        ("R3", "B", 90.0, 1.0, 4 / 6),
        ("R4", "A", 85.0, 1 / 3, 3 / 6),
        ("R5", "B", 70.0, 0.5, 1 / 6),
        ("R6", "A", 70.0, 0.0, 1 / 6),
        ("R7", "B", 50.0, 0.0, 0.0),
        ("R8", "B", None, None, None),
    ]


def test_ntile_gives_the_first_buckets_one_more_and_splits_ties_by_the_groups_keys():
    _, got = answered(spec(total(), place("ntile", buckets=4), place("ntile", buckets=3)))
    # Seven groups in 4 buckets hold 2, 2, 2, 1; in 3 they hold 3, 2, 2, and R5 and R6
    # (tied at 70) fall in two buckets, R5 first by its key.
    assert got == [
        ("R1", 100.0, 1, 1),
        ("R2", 95.0, 1, 1),
        ("R3", 90.0, 2, 1),
        ("R4", 85.0, 2, 2),
        ("R5", 70.0, 3, 2),
        ("R6", 70.0, 3, 3),
        ("R7", 50.0, 4, 3),
        ("R8", None, None, None),
    ]


# Three reps tied at 70, one of no key (its deal names none), inserted against their keys'
# order: R1 100, R5 70, R9 70, (none) 70, R7 50.
TIED = [
    ("e1", None, "B", "won", 70.0, date(2026, 7, 1)),
    ("e2", "R9", "B", "won", 70.0, date(2026, 7, 2)),
    ("e3", "R5", "A", "won", 70.0, date(2026, 7, 3)),
    ("e4", "R1", "A", "won", 100.0, date(2026, 7, 4)),
    ("e5", "R7", "B", "won", 50.0, date(2026, 7, 5)),
]


@pytest.mark.parametrize("inserted", ["against the keys", "along them"])
def test_ntile_splits_a_tie_by_the_groups_keys_ascending_a_group_of_no_key_last(inserted):
    rows = TIED if inserted == "against the keys" else TIED[::-1]
    _, got = answered(spec(total(), place("ntile", buckets=5)), rows={"crm.deals": rows})
    # Five groups in five buckets: the tie at 70 fills buckets 2 to 4 by the rep's key,
    # whatever order the rows came in, and the rep of no key after the others.
    expected = [
        ("R1", 100.0, 1),
        ("R5", 70.0, 2),
        ("R9", 70.0, 3),
        (None, 70.0, 4),
        ("R7", 50.0, 5),
    ]
    assert got == sorted(expected, key=repr)


def test_a_place_counts_every_group_of_the_question_s_rows_then_keeps_by_it():
    top_quartile = [{"measure": 1, "op": "=", "value": 1}]
    planned, every = answered(spec(total(), place("ntile", buckets=4), compare=top_quartile))
    assert every == [("R1", 100.0, 1), ("R2", 95.0, 1)]
    # The groups are placed first, then kept: Derive under Keep (D11).
    keep = next(n for n in walk(planned.plan) if isinstance(n, Keep))
    assert any(isinstance(n, Derive) for n in walk(keep.input))
    # A row condition narrows the groups placed: team A's four reps hold a bucket each.
    team_a = [{"table": "crm.deals", "column": "team", "op": "=", "value": "A"}]
    _, among_a = answered(
        spec(total(), place("ntile", buckets=4), compare=top_quartile, filters=team_a)
    )
    assert among_a == [("R1", 100.0, 1)]


def placed_inside() -> QuerySpec:
    """Each rep's quartile among all seven, taken inside; team A's top quartile kept outside."""
    inner = {
        "measures": [total(), place("ntile", buckets=4)],
        "dimensions": [REP, TEAM],
    }
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "over": inner,
            "measures": [
                {"table": "over", "column": "m0", "aggregation": "max", "label": "total"},
                {"table": "over", "column": "m1", "aggregation": "max", "label": "quartile"},
            ],
            "dimensions": [{"table": "over", "column": "d0", "label": "rep"}],
            "filters": [
                {"table": "over", "column": "d1", "op": "=", "value": "A"},
                {"table": "over", "column": "m1", "op": "=", "value": "1"},
            ],
        }
    )


def placed_outside() -> QuerySpec:
    """The reps whose totals pass 85, kept inside, each placed outside among those alone."""
    inner = {
        "measures": [total()],
        "dimensions": [REP],
        "compare": [{"measure": 0, "op": ">=", "value": 85}],
    }
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "over": inner,
            "measures": [
                {"table": "over", "column": "m0", "aggregation": "max", "label": "total"},
                place("percent_rank", lowest=True),
            ],
            "dimensions": [{"table": "over", "column": "d0", "label": "rep"}],
        }
    )


def test_a_place_among_all_kept_after_by_a_dimension_is_placed_inside_and_kept_outside():
    _, got = answered(placed_inside())
    # The top quartile of all seven (R1, R2), then team A's of them: both are.
    assert got == [("R1", 100.0, 1), ("R2", 95.0, 1)]


def test_a_place_among_the_groups_whose_figures_pass_a_line_is_placed_outside():
    _, got = answered(placed_outside())
    # Four reps pass 85 and are placed among themselves alone.
    assert got == [("R1", 100.0, 1.0), ("R2", 95.0, 2 / 3), ("R3", 90.0, 1 / 3), ("R4", 85.0, 0.0)]


def test_the_first_n_and_the_order_shown_read_the_figures_beside_the_place():
    asked = spec(total(), place("rank", lowest=True), top={"n": 3, "measure": 0})
    planned = compile_plan(KNOWN, asked, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    # The three highest totals, each with its place from the lowest among all seven.
    assert [tuple(r) for r in got] == [("R1", 100.0, 7), ("R2", 95.0, 6), ("R3", 90.0, 5)]
    by_place = spec(total(), place("dense_rank"), sort={"measure": 1, "lowest": True})
    planned = compile_plan(KNOWN, by_place, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert [r[2] for r in got] == [1, 2, 3, 4, 5, 5, 6, None]


def test_rows_asked_by_a_place_within_a_breakdown_come_group_by_group():
    """Definition table order.asked: a sort asked by a place counted within a breakdown
    shows each of its groups' rows together, in the breakdown's order, by the place within
    each; by the place alone the teams' rows interleave (BIRD-Interact s2: areas ranked
    within their category, shown 1, 1, 1, 2, 2, ... across the categories)."""
    asked = spec(
        total(),
        place("rank", label="in the team", within=1),
        dimensions=[REP, TEAM],
        sort={"measure": 1, "lowest": True},
    )
    planned = compile_plan(KNOWN, asked, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert [tuple(r) for r in got] == [
        ("R1", "A", 100.0, 1),
        ("R2", "A", 95.0, 2),
        ("R4", "A", 85.0, 3),
        ("R6", "A", 70.0, 4),
        ("R3", "B", 90.0, 1),
        ("R5", "B", 70.0, 2),
        ("R7", "B", 50.0, 3),
        ("R8", "B", None, None),
    ]
    # Labelled teams in the labels' order, as a breakdown of labels is shown.
    labelled = {
        "table": "crm.deals",
        "label": "half",
        "labels": {
            "branches": [
                {
                    "when": {"table": "crm.deals", "column": "team", "op": "=", "value": "B"},
                    "label": "first",
                }
            ],
            "otherwise": "second",
        },
    }
    by_label = spec(
        total(),
        place("rank", label="in the half", within=1),
        dimensions=[REP, labelled],
        sort={"measure": 1, "lowest": True},
    )
    planned = compile_plan(KNOWN, by_label, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert [(r[1], r[3]) for r in got] == [
        ("first", 1), ("first", 2), ("first", 3), ("first", None),
        ("second", 1), ("second", 2), ("second", 3), ("second", 4),
    ]  # fmt: skip
    # A place among every group is shown by its place alone, as before.
    among_all = spec(
        total(), place("rank"), dimensions=[REP, TEAM], sort={"measure": 1, "lowest": True}
    )
    planned = compile_plan(KNOWN, among_all, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert [r[3] for r in got] == [1, 2, 3, 4, 5, 5, 7, None]


def test_each_group_labelled_by_its_place():
    asked = spec(
        total(),
        place("percent_rank", lowest=True),
        {
            "label": "tier",
            "labels": {
                "branches": [
                    {"when": {"figure": {"measure": 1, "op": ">=", "value": 0.75}}, "label": "top"}
                ],
                "otherwise": "rest",
            },
        },
    )
    _, got = answered(asked)
    assert [(r[0], r[3]) for r in got] == [
        ("R1", "top"),
        ("R2", "top"),
        ("R3", "rest"),
        ("R4", "rest"),
        ("R5", "rest"),
        ("R6", "rest"),
        ("R7", "rest"),
        ("R8", "rest"),
    ]


def test_a_place_by_a_figure_made_of_others_and_by_a_date():
    won = {"table": "crm.deals", "column": "stage", "op": "=", "value": "won"}
    asked = spec(
        total(),
        total("won", filters=[won]),
        {"label": "won share", "derive": {"op": "ratio", "of": 1, "other": 0}},
        place("rank", of=2, label="by won share"),
        {"table": "crm.deals", "column": "closed_on", "aggregation": "max", "label": "latest"},
        place("rank", of=4, label="by latest"),
    )
    _, got = answered(asked)
    # Won shares: R1, R2, R4, R5, R7 all 1.0, R3 and R6 0; R8 none. Latest deals: R1 07-09
    # first, R7 07-08, R8 07-07 (a date with no amount still has its place), R5 07-06 …
    assert [(r[0], r[4], r[6]) for r in got] == [
        ("R1", 1, 1),
        ("R2", 1, 7),
        ("R3", 6, 6),
        ("R4", 1, 5),
        ("R5", 1, 4),
        ("R6", 6, 8),
        ("R7", 1, 2),
        ("R8", None, 3),
    ]


def test_each_place_is_said_with_what_it_is_among_its_direction_and_its_ties():
    asked = spec(
        total(),
        place("rank"),
        place("ntile", lowest=True, buckets=4, within=1),
        dimensions=[REP, TEAM],
    )
    planned = compile_plan(KNOWN, asked, today_is=T)
    said = {n.code: n for n in planned.notes if n.code.startswith("rank.")}
    assert set(said) == {"rank.rank", "rank.ntile"}
    rank = said["rank.rank"].params
    assert rank["measure"] == "rank" and rank["of"] == "total"
    assert rank["among"].code == "rank.all" and rank["order"].code == "rank.highest"
    ntile = said["rank.ntile"].params
    assert ntile["among"].code == "rank.each" and ntile["among"].params["dimension"] == "team"
    assert ntile["order"].code == "rank.lowest"
    assert ntile["buckets"] == 4 and ntile["ties"] == "rep, team"
    assert "1, 1, 3" in said["rank.rank"].text
    derive = next(describe(n) for n in walk(planned.plan) if isinstance(n, Derive))
    assert derive["figures"] == [
        "m1=rank(m0 desc)",
        "m2=ntile(m0 asc within d1, 4 buckets, ties d0, d1)",
    ]


def test_a_place_is_said_by_the_figures_and_dimensions_of_the_query_it_is_taken_in():
    def said(asked: QuerySpec) -> list[tuple[str, dict]]:
        planned = compile_plan(KNOWN, asked, today_is=T)
        return [
            (n.code, {k: getattr(v, "code", v) for k, v in n.params.items()})
            for n in planned.notes
            if n.code.startswith("rank.")
        ]

    # Inside an inner query its own figure and both its dimensions name the place and its
    # ties; outside, beside an inner query, the outer query's own figure does.
    assert said(placed_inside()) == [
        (
            "rank.ntile",
            {
                "measure": "ntile",
                "of": "total",
                "among": "rank.all",
                "order": "rank.highest",
                "buckets": 4,
                "ties": "rep, team",
            },
        )
    ]
    assert said(placed_outside()) == [
        (
            "rank.percent_rank",
            {"measure": "percent_rank", "of": "total", "among": "rank.all", "order": "rank.lowest"},
        )
    ]


def test_ties_split_by_an_identifier_and_its_kind_are_said_by_the_identifier_s_label():
    # Definition table id.per_group: a rep another identifier says who on some rows groups
    # by the value and the kind of identifier it is; the note names the rep alone, once.
    marked = DEALS.model_copy(
        update={"row_identities": [RowIdentity(column="rep_id", marker="R8", instead="deal_id")]}
    )
    planned = compile_plan(snapshot([marked]), spec(total(), place("ntile", buckets=2)), today_is=T)
    ties = [n.params["ties"] for n in planned.notes if n.code == "rank.ntile"]
    assert ties == ["rep"]


def test_a_place_is_a_whole_number_or_a_fraction():
    planned = compile_plan(
        KNOWN, spec(total(), place("dense_rank"), place("cume_dist", lowest=True)), today_is=T
    )
    assert "DENSE_RANK() OVER" in planned.sql and "CUME_DIST() OVER" in planned.sql
    # A row of no figure is a partition of its own and gets none (CASE WHEN … IS NULL).
    assert planned.sql.count("IS NULL THEN NULL ELSE") == 2


def test_a_figure_of_a_place_reads_one_figure_and_a_direction():
    with pytest.raises(PlanBug):
        DerivedFigure(name="m1", op="rank", of="m0")
    with pytest.raises(PlanBug):
        DerivedFigure(name="m1", op="rank", of="m0", other="m2", lowest=True)
    with pytest.raises(PlanBug):
        DerivedFigure(name="m1", op="ntile", of="m0", lowest=True)
    with pytest.raises(PlanBug):
        DerivedFigure(name="m1", op="rank", of="m0", lowest=True, ties=("d0",))
    with pytest.raises(PlanBug):
        DerivedFigure(name="m1", op="ratio", of="m0", other="m2", lowest=True)
    assert DerivedFigure(name="m1", op="ntile", of="m0", lowest=False, buckets=2).places


def test_buckets_are_two_or_more():
    with pytest.raises(ValidationError):
        spec(total(), place("ntile", buckets=1))


def ranks_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    latest_team = {"table": "crm.deals", "column": "team", "aggregation": "max", "label": "t"}
    before = {"label": "before", "derive": {"op": "previous", "of": 0}}
    day = {"table": "crm.deals", "column": "closed_on", "label": "day", "grain": "day"}
    return [
        (spec(total(), place("rank"), place("rank", of=1, label="again")), KNOWN),
        (spec(latest_team, place("rank")), KNOWN),
        (spec(total(), {"label": "rank", "derive": {"op": "rank", "of": 0}}), KNOWN),
        (spec(total(), place("ntile")), KNOWN),
        (spec(total(), place("rank", buckets=4)), KNOWN),
        (spec(total(), place("rank", within=2), dimensions=[REP, TEAM]), KNOWN),
        (spec(total(), place("rank", within=0)), KNOWN),
        (spec(total(), total("all", overall={}), place("rank", of=1)), KNOWN),
        (spec(total(), place("rank", of=2)), KNOWN),
        # The bucket before a text's is a text too: no place among others.
        (spec(latest_team, before, place("rank", of=1), dimensions=[day]), KNOWN),
    ]


def test_each_rank_refusal_is_said_by_its_code_and_what_it_names():
    said = []
    for s, known in ranks_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        said.append((refused.value.code, refused.value.params))
    assert said == [
        ("derive.rank_of_rank", {"measure": "again", "of": "rank"}),
        ("derive.rank_kind", {"measure": "rank", "of": "t", "kind": "string"}),
        ("derive.rank_order", {"measure": "rank"}),
        ("derive.rank_buckets", {"measure": "ntile", "op": "ntile"}),
        ("derive.rank_buckets", {"measure": "rank", "op": "rank"}),
        ("derive.within", {"measure": "rank", "within": 2}),
        ("derive.rank_within_whole", {"measure": "rank"}),
        ("overall.along", {"measure": "rank"}),
        ("derive.of", {"measure": "rank", "ref": 2}),
        ("derive.rank_kind", {"measure": "rank", "of": "before", "kind": "string"}),
    ]


def test_a_detail_beside_a_ranked_figure_reached_two_ways_is_asked_never_chosen():
    """The table a figure is ranked and compared on does not say how another table's
    detail reaches the groups. Two relationships do, each with its own numbers (owner 1's
    greatest action is 9 by its score, 100 by its review): the person is asked which one,
    though both are complete, equally short and one goes through the ranked table."""
    from test_query_semantics import join

    from core.query.answer import answer
    from core.query.engines import ReplayEngine
    from core.query.path import Path as LaterPath

    def node(name, *fields):
        return table(
            f"crm.{name}",
            [column(f, "bigint", "measure" if f == "amount" else "identifier") for f in fields],
            key_verified=True,
            key_columns=["id"],
        )

    owners, scores = node("owners", "id"), node("scores", "id", "owner", "amount")
    reviews = node("reviews", "id", "owner")
    actions = node("actions", "id", "score", "review", "amount")
    edges = [
        join(actions.id, scores.id, ("score", "id")),
        join(scores.id, owners.id, ("owner", "id")),
        join(actions.id, reviews.id, ("review", "id")),
        join(reviews.id, owners.id, ("owner", "id")),
    ]
    for edge in edges:
        edge.coverage, edge.parent_unique = 1, True
    edges[1].cardinality = "1:1"
    known = snapshot([owners, scores, reviews, actions], edges)
    ranked = QuerySpec.model_validate(
        {
            "answerable": True,
            "dimensions": [{"table": owners.id, "column": "id", "label": "owner"}],
            "measures": [
                {
                    "table": scores.id,
                    "aggregation": "max",
                    "label": "score",
                    # A figure a held definition gives, the surest a ranked one can be.
                    "expression": {
                        "column": {"table": scores.id, "column": "amount"},
                        "held": "score:bound",
                    },
                },
                place("rank", lowest=True),
                {"table": actions.id, "column": "amount", "aggregation": "max", "label": "action"},
            ],
            "compare": [{"measure": 0, "op": ">", "value": 4}],
            "sort": {"measure": 0},
            "top": {"n": 2},
        }
    )

    def never(*_):
        pytest.fail("a relationship the person has not picked is never read")

    got = answer(
        "owners scoring over 4 by rank, with their greatest action", known, client=None,
        model_id="m", engine=ReplayEngine(ranked), run_sql=never, today=T, check=False,
        later=[LaterPath("ontop", never), LaterPath("direct", never)],
    )  # fmt: skip
    assert got.status == "needs_clarification" and got.rows == [] and not got.fallthrough
    routes = {tuple(option.join_path.via) for option in got.clarification.options}
    assert routes == {tuple(e.id for e in edges[:2]), tuple(e.id for e in edges[2:])}
