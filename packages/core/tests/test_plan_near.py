"""The counted rows near another table's (spec Near, plan/near.py): EXISTS a row of the other
table, as that table counts its rows (its rules, the conditions, its newest partition), within
the distance (straight-line, on the sphere), its box first; near none is NOT EXISTS; a row of
no place is neither, and said so. Compiled and run on DuckDB as Trino runs it (trino_duckdb:
Trino's great-circle distance). Synthetic places."""

import math
import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import GeoColumns
from core.query.plan import PlanBug, PlanRefusal, Unsupported, compile_plan
from core.query.plan.near import BOX_RADIUS_M, double, within
from core.query.spec import Condition, Dimension, InnerQuery, Measure, Near, QuerySpec
from core.sqltree import column as col

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table
from trino_duckdb import to_duckdb

T = date(2026, 7, 31)
GEO = GeoColumns(lat="lat", lng="lng")
HOMES = table(
    "re.homes",
    [
        column("home_id", "string", "identifier"),
        column("district", "string", "code"),
        column("lat", "double", "other"),
        column("lng", "double", "other"),
    ],
    role="dimension",
    geo=GEO,
)
STORES = table(
    "re.stores",
    [
        column("store_id", "string", "identifier"),
        column("brand", "string", "code", label="브랜드"),
        column("closed", "string", "code", excludes_rows_when="Y"),
        column("lat", "double", "other"),
        column("lng", "double", "other"),
    ],
    role="dimension",
    label="매장",
    geo=GEO,
)
# A snapshot of stations a day: read on its newest day.
STATIONS = table(
    "re.stations",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("station_id", "string", "identifier"),
        column("lat", "double", "other"),
        column("lng", "double", "other"),
    ],
    role="snapshot",
    geo=GEO,
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-30"},
)
SALES = table(
    "re.sales",
    [column("home_id", "string", "identifier"), column("amount", "double", "measure")],
)
KNOWN = snapshot(
    [HOMES, STORES, STATIONS, SALES], [join("re.sales", "re.homes", ("home_id", "home_id"))]
)
HOMES_COUNTED = Measure(table="re.homes", aggregation="count", label="집 수")


def degrees_north(metres: float) -> float:
    """The latitude a distance due north is on Trino's sphere."""
    return math.degrees(metres / 6_371_010.0)


def near(target: str = "re.stores", within_m: float = 500.0, **extra) -> Near:
    return Near(table="re.homes", target=target, within_m=within_m, **extra)


def brand(value: str) -> Condition:
    return Condition(table="re.stores", column="brand", op="=", value=value)


def counted(rows: dict, *nears: Near, known=KNOWN, **fields) -> list[tuple]:
    spec = QuerySpec(answerable=True, measures=[HOMES_COUNTED], near=list(nears), **fields)
    compiled = compile_plan(known, spec, today_is=T, question="집 수")
    return _ran(loaded(known, rows), compiled.sql)


def homes(*places: tuple[str, float | None, float | None]) -> list[tuple]:
    return [(h, "d1", lat, lng) for h, lat, lng in places]


def stores(*places: tuple[str, str, float | None, float | None], closed: str = "N") -> list:
    return [(s, b, closed, lat, lng) for s, b, lat, lng in places]


def engine_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    """The distance the harness computes, as Trino would, between (lat, lng) points."""
    lat1, lng1, lat2, lng2 = (double(x).sql("trino") for x in (*a, *b))
    sql = (
        f"SELECT ST_Distance(to_spherical_geography(ST_Point({lng1}, {lat1})), "
        f"to_spherical_geography(ST_Point({lng2}, {lat2})))"
    )
    return loaded(snapshot([]), {}).sql(to_duckdb(sql)).fetchone()[0]


def test_a_row_is_near_when_a_target_is_within_the_distance_the_bound_itself_in():
    north = degrees_north(500.0)
    rows = {
        "re.homes": homes(("h1", 37.5, 127.0), ("h2", 37.5, 128.0), ("h3", 10.0, 10.0)),
        "re.stores": stores(("s1", "E", 37.5 + north, 127.0), ("s2", "E", 10.0, 10.0049)),
    }
    exact = engine_distance((37.5, 127.0), (37.5 + north, 127.0))
    # s1 exactly `exact` metres north of h1: within at most it, not within less than it.
    assert counted(rows, near(within_m=exact)) == [(1,)]
    assert counted(rows, near(within_m=exact, inclusive=False)) == [(0,)]
    assert counted(rows, near(within_m=exact - 0.01)) == [(0,)]
    # h3's store is 537 m east: near within 600, not within the exact 500.
    assert counted(rows, near(within_m=600.0)) == [(2,)]
    assert counted(rows, near(within_m=600.0, present=False)) == [(1,)]


def test_near_none_is_not_exists_and_a_row_of_no_place_is_neither():
    rows = {
        "re.homes": homes(
            ("h1", 37.5, 127.0),
            ("h2", 37.5, 128.0),
            ("h3", None, 127.0),
            ("h4", 37.5, None),
            ("h5", 95.0, 127.0),
            ("h6", 37.5, 181.0),
        ),
        "re.stores": stores(("s1", "E", 37.501, 127.0)),
    }
    assert counted(rows, near()) == [(1,)]
    # Near none: h2 alone; the rows of no coordinates, or of none a place has, are left out
    # of both, never counted as near none.
    assert counted(rows, near(present=False)) == [(1,)]


def test_with_no_target_none_is_near_and_every_row_of_a_place_is_near_none():
    rows = {
        "re.homes": homes(("h1", 37.5, 127.0), ("h2", None, None)),
        "re.stores": [],
    }
    assert counted(rows, near()) == [(0,)]
    assert counted(rows, near(present=False)) == [(1,)]


def test_the_target_s_conditions_rules_and_places_keep_its_rows():
    rows = {
        "re.homes": homes(("h1", 37.5, 127.0), ("h2", 36.0, 127.0), ("h3", 35.0, 127.0)),
        "re.stores": [
            *stores(("s1", "E", 37.501, 127.0), ("s2", "S", 36.001, 127.0)),
            *stores(("s3", "E", 35.001, 127.0), closed="Y"),
            *stores(("s4", "E", None, 127.0), ("s5", "E", 36.0, None)),
        ],
    }
    # h3's 이마트 is closed (the stores' rule), h2's are of no place: h1 alone.
    assert counted(rows, near(filters=[brand("E")])) == [(1,)]
    # Together with 이마트 and with 스타벅스: no home has both near.
    assert counted(rows, near(filters=[brand("E")]), near(filters=[brand("S")])) == [(0,)]
    assert counted(rows, near(filters=[brand("S")])) == [(1,)]


def test_the_box_keeps_rows_across_the_antimeridian_and_around_a_pole():
    rows = {
        "re.homes": homes(("h1", 10.0, 179.999), ("h2", 89.6, 0.0), ("h3", -60.0, -179.9)),
        "re.stores": stores(
            ("s1", "E", 10.0, -179.999),  # 219 m away, across the antimeridian
            ("s2", "E", 89.6, 180.0),  # 89 km away, across the pole
            ("s3", "E", -60.0, 179.95),  # 8.4 km away, across the antimeridian
        ),
    }
    assert counted(rows, near(within_m=300.0)) == [(1,)]
    assert counted(rows, near(within_m=10_000.0)) == [(2,)]
    assert counted(rows, near(within_m=100_000.0)) == [(3,)]


def test_the_box_is_never_narrower_than_the_distance_anywhere_on_the_earth():
    # A target due east at the distance, at latitudes up to the box's polar cut: inside the
    # box, so near at that distance (the box drawn on a smaller sphere than any distance's).
    for lat in (0.0, 30.0, 60.0, 80.0, 88.0, 88.999):
        for metres in (50.0, 500.0, 5_000.0, 50_000.0):
            step = math.degrees(metres / (6_371_010.0 * math.cos(math.radians(lat))))
            east = lat, 127.0 + step
            exact = engine_distance((lat, 127.0), east)
            rows = {
                "re.homes": homes(("h", lat, 127.0)),
                "re.stores": stores(("s", "E", *east)),
            }
            assert counted(rows, near(within_m=exact)) == [(1,)], (lat, metres)


def test_the_box_s_angles_are_those_of_its_smaller_sphere():
    mine, theirs = (col("h", "lat"), col("h", "lng")), (col("s", "lat"), col("s", "lng"))
    band, across, distance = (e.sql("trino") for e in within(mine, theirs, 1000.0, True))
    d = math.degrees(1000.0 / BOX_RADIUS_M)
    assert band == f's."lat" BETWEEN h."lat" - {d!r}E0 AND h."lat" + {d!r}E0'
    assert f"SIN({1000.0 / BOX_RADIUS_M!r}E0)" in across
    assert distance.endswith("<= 1000.0E0")
    assert double(4.5e-05).sql("trino") == "4.5E-05"


def test_the_targets_of_a_snapshot_are_read_on_its_newest_day_and_said():
    rows = {
        "re.homes": homes(("h1", 37.5, 127.0), ("h2", 36.0, 127.0)),
        "re.stations": [
            ("2026-07-30", "st1", 37.501, 127.0),
            ("2026-07-29", "st2", 36.001, 127.0),  # closed since: not read
        ],
    }
    assert counted(rows, near("re.stations")) == [(1,)]
    spec = QuerySpec(answerable=True, measures=[HOMES_COUNTED], near=[near("re.stations")])
    compiled = compile_plan(KNOWN, spec, today_is=T, question="역 근처 집 수")
    said = [n.text for n in compiled.notes if n.code.startswith(("near.", "rows_in."))]
    assert said == [
        "stations이(가) 직선 거리 500m 이내에 있는 행만 셌습니다.",
        "stations의 행은 기간을 지정하지 않아 최신 데이터(base_dt=2026-07-30)만 봤습니다.",
        "homes의 좌표(homes.lat, homes.lng)가 비었거나 위도·경도의 범위를 벗어난 행은 가까운지 "
        "알 수 없어 뺐습니다.",
    ]
    assert "Nearby near re.stations rows, distance <= 500 m" in compiled.explain
    # Of a table cut by two dated keys, both are said; the homes by their label.
    hourly = STATIONS.model_copy(
        update={
            "columns": [*STATIONS.columns, column("hh", "string", "time", partition_key=True)],
            "temporal_partition_keys": ["base_dt", "hh"],
            "latest_partition": {"base_dt": "2026-07-30", "hh": "23"},
        }
    )
    labelled = HOMES.model_copy(update={"label": "아파트"})
    two = KNOWN.model_copy(
        update={
            "tables": [
                hourly if t.id == "re.stations" else labelled if t.id == "re.homes" else t
                for t in KNOWN.tables
            ]
        }
    )
    told = [n.text for n in compile_plan(two, spec, today_is=T).notes]
    assert (
        "stations의 행은 기간을 지정하지 않아 최신 데이터(base_dt=2026-07-30, hh=23)만 봤습니다."
        in told
    )
    assert any(t.startswith("아파트의 좌표(아파트.lat, 아파트.lng)") for t in told)


def test_near_none_and_less_than_are_said_and_explained_with_the_conditions():
    spec = QuerySpec(
        answerable=True,
        measures=[HOMES_COUNTED],
        near=[near(filters=[brand("E")], present=False, inclusive=False, within_m=1000.0)],
    )
    compiled = compile_plan(KNOWN, spec, today_is=T, question="이마트에서 1km 이상 떨어진 집 수")
    [said] = [n for n in compiled.notes if n.code == "near.lacks"]
    assert (
        said.text == "매장(매장.브랜드 = E)이(가) 직선 거리 1000m 미만에 하나도 없는 행만 셌습니다."
    )
    assert "Nearby near none of re.stores rows, distance < 1000 m; re.stores.brand = E" in (
        compiled.explain
    )
    two = Condition(table="re.stores", column="store_id", op="!=", value="s9")
    spec = QuerySpec(
        answerable=True, measures=[HOMES_COUNTED], near=[near(filters=[brand("E"), two])]
    )
    [said] = [n for n in compile_plan(KNOWN, spec, today_is=T).notes if n.code == "near.has"]
    assert said.text == (
        "매장(매장.브랜드 = E, 매장.store_id != s9)이(가) 직선 거리 500m 이내에 있는 행만 셌습니다."
    )


def test_a_breakdown_counts_each_group_s_rows_near():
    rows = {
        "re.homes": [
            ("h1", "d1", 37.5, 127.0),
            ("h2", "d2", 37.5, 127.0),
            ("h3", "d2", 30.0, 127.0),
        ],
        "re.stores": stores(("s1", "E", 37.501, 127.0)),
    }
    found = counted(
        rows, near(), dimensions=[Dimension(table="re.homes", column="district", label="구")]
    )
    assert sorted(found) == [("d1", 1), ("d2", 1)]


def near_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    bare = KNOWN.model_copy(
        update={"tables": [t.model_copy(update={"geo": None}) if t.id == "re.stores" else t
                           for t in KNOWN.tables]}
    )  # fmt: skip

    def spec(*nears: Near, measure: Measure = HOMES_COUNTED) -> QuerySpec:
        return QuerySpec(answerable=True, measures=[measure], near=list(nears))

    sales = Measure(table="re.sales", aggregation="sum", column="amount", label="매출")
    return [
        (spec(near(), measure=sales), KNOWN),  # near.table: not the counted rows
        (spec(near()), bare),  # near.no_coordinates
        (
            spec(
                near(filters=[Condition(table="re.homes", column="district", op="=", value="d1")])
            ),
            KNOWN,
        ),  # near.filter_table
        (spec(near(within_m=0.0)), KNOWN),  # near.distance
    ]


def test_each_near_refusal_is_said_by_its_code():
    codes = []
    for spec, known in near_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, spec, today_is=T)
        codes.append(refused.value.code)
    assert codes == ["near.table", "near.no_coordinates", "near.filter_table", "near.distance"]
    far = QuerySpec(answerable=True, measures=[HOMES_COUNTED], near=[near(within_m=2e7)])
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, far, today_is=T)
    assert refused.value.code == "near.distance"
    other = KNOWN.model_copy(
        update={"tables": [t.model_copy(update={"source_id": "s2"}) if t.id == "re.stores" else t
                           for t in KNOWN.tables]}
    )  # fmt: skip
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(other, QuerySpec(answerable=True, measures=[HOMES_COUNTED], near=[near()]),
                     today_is=T)  # fmt: skip
    assert refused.value.code == "across.sources"


def test_near_over_an_inner_query_or_across_parts_is_not_yet_planned():
    inner = InnerQuery(
        measures=[HOMES_COUNTED],
        dimensions=[Dimension(table="re.homes", column="district", label="구")],
    )
    over = QuerySpec(
        answerable=True,
        over=inner,
        measures=[Measure(table="over", column="m0", aggregation="avg", label="평균")],
        near=[near()],
    )
    with pytest.raises(Unsupported) as unplanned:
        compile_plan(KNOWN, over, today_is=T)
    assert unplanned.value.params["field"] == "near"
    two = QuerySpec(
        answerable=True,
        measures=[HOMES_COUNTED, Measure(table="re.sales", aggregation="count", label="매출 수")],
        near=[near()],
    )
    with pytest.raises(Unsupported) as unplanned:
        compile_plan(KNOWN, two, today_is=T)
    assert unplanned.value.params["field"] == "near"


def test_the_node_refuses_a_distance_or_rows_it_cannot_read():
    from dataclasses import replace

    spec = QuerySpec(answerable=True, measures=[HOMES_COUNTED], near=[near()])
    compiled = compile_plan(KNOWN, spec, today_is=T)
    from core.query.plan.nodes import Filter, Nearby, Scan, walk

    [made] = [n for n in walk(compiled.plan) if isinstance(n, Nearby)]
    [homes_scan] = [
        n for n in walk(compiled.plan) if isinstance(n, Scan) and n.table.id == "re.homes"
    ]
    assert isinstance(made.other, Filter)
    for broken in (
        {"within_m": 0.0},
        {"within_m": 1e7},
        {"mine": (replace(made.mine[0], via=("j",)), made.mine[1])},
        {"mine": (made.mine[0], replace(made.mine[1], via=("j",)))},
        {"theirs": (made.mine[0], made.theirs[1])},
        {"theirs": (made.theirs[0], made.mine[1])},
        {"table": made.mine[0].table},
        {"other": compiled.plan},
        {"other": homes_scan},
    ):
        with pytest.raises(PlanBug) as bug:
            replace(made, **broken)
        assert bug.value.code == "bug.node"
