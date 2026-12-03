"""Rows near another table's (spec Near, plan/near.py) answer as a plain loop counts them: drawn
worlds of homes and stores anywhere on the earth (mid-latitudes, across the antimeridian, a
pole's cap), distances from metres to hundreds of kilometres, one or two nears ANDed, near or
near none, at most or less than, of a brand or any, the stores' rule (closed ones left out),
rows and targets of no place, no targets at all, and a target exactly at the distance (its
distance the engine's own, as the harness computes it). The loop measures by the haversine on
Trino's sphere, a formula of its own; a pair it finds within a millionth of the distance is
too close to call and its world drawn again.

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=2000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_near_differential.py -m oracle -s
"""

import math
import os
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

from core.knowledge.model import GeoColumns
from core.query.plan import compile_plan
from core.query.plan.near import double
from core.query.spec import Condition, Dimension, Measure, Near, QuerySpec

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_query_semantics import _ran, column, loaded, snapshot, table
from trino_duckdb import to_duckdb

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]

RADIUS_M = 6_371_010.0  # Trino's sphere
GEO = GeoColumns(lat="lat", lng="lng")
HOMES = table(
    "o.homes",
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
    "o.stores",
    [
        column("store_id", "string", "identifier"),
        column("brand", "string", "code"),
        column("closed", "string", "code", excludes_rows_when="Y"),
        column("lat", "double", "other"),
        column("lng", "double", "other"),
    ],
    role="dimension",
    geo=GEO,
)
WORLD = snapshot([HOMES, STORES])

Place = tuple[float | None, float | None]


def haversine(a: tuple[float, float], b: tuple[float, float]) -> float:
    (lat1, lng1), (lat2, lng2) = (tuple(map(math.radians, p)) for p in (a, b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    return 2 * RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def destination(lat: float, lng: float, bearing: float, metres: float) -> tuple[float, float]:
    """The place `metres` from (lat, lng) along `bearing` (radians) on the sphere."""
    phi, lam, d = math.radians(lat), math.radians(lng), metres / RADIUS_M
    phi2 = math.asin(math.sin(phi) * math.cos(d) + math.cos(phi) * math.sin(d) * math.cos(bearing))
    lam2 = lam + math.atan2(
        math.sin(bearing) * math.sin(d) * math.cos(phi),
        math.cos(d) - math.sin(phi) * math.sin(phi2),
    )
    lng2 = (math.degrees(lam2) + 540) % 360 - 180
    return math.degrees(phi2), lng2


def placed(p: Place) -> bool:
    lat, lng = p
    return lat is not None and lng is not None and -90 <= lat <= 90 and -180 <= lng <= 180


def engine_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = (double(x).sql("trino") for x in (*a, *b))
    sql = (
        f"SELECT ST_Distance(to_spherical_geography(ST_Point({lng1}, {lat1})), "
        f"to_spherical_geography(ST_Point({lng2}, {lat2})))"
    )
    return loaded(snapshot([]), {}).sql(to_duckdb(sql)).fetchone()[0]


class TooClose(Exception):
    """A pair within a millionth of the distance: the two formulas may differ on it."""


def draw(rng: random.Random):
    regime = rng.choice(["mid", "antimeridian", "pole"])
    if regime == "mid":
        centre = rng.uniform(-60, 60), rng.uniform(-179, 179)
    elif regime == "antimeridian":
        centre = rng.uniform(-70, 70), rng.choice([-1, 1]) * rng.uniform(179.5, 180)
    else:
        centre = rng.choice([-1, 1]) * rng.uniform(84, 89.999), rng.uniform(-180, 180)
    metres = 10 ** rng.uniform(1.3, 5.3)  # 20 m to 200 km

    def around(lat: float, lng: float, most: float) -> Place:
        roll = rng.random()
        if roll < 0.08:
            return None, rng.choice([lng, None])
        if roll < 0.12:
            return rng.choice([(91.0, lng), (lat, 181.0), (-95.0, lng), (lat, -200.0)])
        return destination(lat, lng, rng.uniform(0, 2 * math.pi), rng.uniform(0, most))

    homes = [
        (f"h{i}", rng.choice(["d1", "d2"]), *around(*centre, 3 * metres))
        for i in range(rng.randint(1, 6))
    ]
    stores = []
    for i in range(rng.choice([0, 1, 2, 3, 4, 6])):
        home = rng.choice(homes)
        at = (home[2], home[3]) if placed((home[2], home[3])) else centre
        stores.append(
            (
                f"s{i}",
                rng.choice(["E", "S"]),
                "Y" if rng.random() < 0.15 else "N",
                *around(*at, 2.5 * metres),  # type: ignore[arg-type]
            )
        )
    nears = []
    for _ in range(rng.choice([1, 1, 2])):
        brand = rng.choice([None, "E", "S"])
        nears.append(
            Near(
                table="o.homes",
                target="o.stores",
                filters=[Condition(table="o.stores", column="brand", op="=", value=brand)]
                if brand
                else [],
                within_m=metres * rng.choice([1.0, 1.0, 0.5, 2.0]),
                inclusive=rng.random() < 0.7,
                present=rng.random() < 0.7,
            )
        )
    exact: dict[tuple[str, str], float] = {}
    pairs = [
        (h, s)
        for h in homes
        if placed((h[2], h[3]))
        for s in stores
        if placed((s[3], s[4])) and s[2] == "N"
    ]
    if pairs and rng.random() < 0.25:
        # A store exactly at the first near's distance from a home, by the engine's own measure.
        h, s = rng.choice(pairs)
        d = engine_distance((h[2], h[3]), (s[3], s[4]))
        if d > 0:
            nears[0] = nears[0].model_copy(update={"within_m": d})
            exact[(h[0], s[0])] = d
    by_district = rng.random() < 0.4
    return homes, stores, nears, exact, by_district


def expected(homes, stores, nears, exact) -> Counter:
    counted: Counter = Counter()
    for h in homes:
        if not placed((h[2], h[3])):
            continue
        kept = True
        for n in nears:
            brand = n.filters[0].value if n.filters else None
            found = False
            for s in stores:
                if s[2] == "Y" or not placed((s[3], s[4])) or (brand and s[1] != brand):
                    continue
                if (h[0], s[0]) in exact and exact[(h[0], s[0])] == n.within_m:
                    d = n.within_m
                else:
                    d = haversine((h[2], h[3]), (s[3], s[4]))
                    if abs(d - n.within_m) <= 1e-6 * n.within_m:
                        raise TooClose
                if d <= n.within_m if n.inclusive else d < n.within_m:
                    found = True
            kept = kept and found == n.present
        if kept:
            counted[h[1]] += 1
    return counted


def test_rows_near_others_answer_as_the_loop_counts_them():
    rng = random.Random(SEED)
    mismatches, skipped, shapes = [], 0, Counter()
    for i in range(N):
        homes, stores, nears, exact, by_district = draw(rng)
        try:
            want = expected(homes, stores, nears, exact)
        except TooClose:
            skipped += 1
            continue
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table="o.homes", aggregation="count", label="집 수")],
            dimensions=[Dimension(table="o.homes", column="district", label="구")]
            if by_district
            else [],
            near=nears,
        )
        compiled = compile_plan(WORLD, spec, today_is=None, question="집 수")
        got_rows = _ran(loaded(WORLD, {"o.homes": homes, "o.stores": stores}), compiled.sql)
        if by_district:
            got = Counter({d: c for d, c in got_rows if c})
        else:
            got = Counter({"*": got_rows[0][0]}) if got_rows and got_rows[0][0] else Counter()
            want = Counter({"*": sum(want.values())}) if want else Counter()
        shapes[(len(nears), bool(exact), any(not n.present for n in nears))] += 1
        if got != want:
            mismatches.append((i, homes, stores, nears, got, want))
    print(f"near oracle: {N} drawn, {skipped} too close to call, shapes {dict(shapes)}")
    assert not mismatches, mismatches[:3]
    assert skipped < N * 0.02
