"""The counted rows near another table's (spec Near, plan node Nearby): a relation a person
defined a concept by, realized by the data as a distance (docs/CONCEPT-DEFINITIONS-ONTOLOGY.md
§4, §7; knowledge RelationRealization).

A counted row is near when a row of the other table, as that table counts its rows (its
rules, the conditions on it, its newest partition), lies within the distance of it: the
straight-line distance on the sphere between the two rows' coordinates (each table's
TableKnowledge.geo), in metres. One near none is its complement ("without"): NOT EXISTS of
the same rows. A row whose coordinates are no place's (none, a latitude past ±90, a
longitude past ±180) is neither: it is left out both ways, and said so.

The SQL is Athena's (Trino): ST_Distance of two to_spherical_geography(ST_Point(lng, lat)),
in metres on Trino's sphere. Before the distance, a box around the counted row keeps only
the other rows that may be within it, computed on a sphere smaller than any a distance is
computed on, so that no row within the distance is outside the box: its latitudes the
distance's angle either side, its longitudes the widest a circle of that angle reaches at
the row's latitude (asin(sin d / cos lat), across the antimeridian), all of them where the
circle would hold a pole.
"""

import math
from collections.abc import Callable

from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.bound import BoundNear, BoundRowsIn, BoundSpec, SpecPath
from core.query.plan.errors import ResolveError
from core.query.plan.lower_rows import _Query
from core.query.plan.nodes import NEAR_MOST_M, Nearby, Plan
from core.query.plan.resolve_tables import (
    _condition,
    _table,
    bound_column,
    bound_table,
    table_rules,
)
from core.query.spec import Near
from core.sqltree import all_of, fragment, number

# The sphere a box is drawn on (metres): smaller than any a distance is computed on (Trino's
# is 6,371.01 km; the earth's polar radius 6,356.75 km), so its angle for a distance is the
# wider and the box holds every row within the distance.
BOX_RADIUS_M = 6_350_000.0
# Past this latitude (degrees) a box's circle may hold a pole: every longitude is kept.
POLAR_DEGREES = 89.0


def bound_near(snapshot: KnowledgeSnapshot, counted: str, n: Near, source: SpecPath) -> BoundNear:
    """`n` read on the knowledge: the counted table's coordinates and the other's, the other's
    conditions (on its own columns) and rules; refused when either table has none, when the
    rows are not the counted table's, or the two are not read by one query."""
    if n.table != counted:
        raise ResolveError("near.table", table=n.table, counted=counted)
    rows = _table(snapshot, counted)
    other = _table(snapshot, n.target)
    for table in (rows, other):
        if table.geo is None:
            raise ResolveError("near.no_coordinates", table=table.id)
    if rows.source_id != other.source_id:
        raise ResolveError("across.sources", tables=f"{rows.id}, {other.id}")
    for c in n.filters:
        if c.table != other.id or c.via:
            raise ResolveError("near.filter_table", table=c.table, other=other.id)
    if not 0 < n.within_m < NEAR_MOST_M:
        raise ResolveError("near.distance", distance=f"{n.within_m:g}")
    assert rows.geo is not None and other.geo is not None
    return BoundNear(
        source=source,
        other=bound_table(other),
        mine=(bound_column(rows, rows.geo.lat), bound_column(rows, rows.geo.lng)),
        theirs=(bound_column(other, other.geo.lat), bound_column(other, other.geo.lng)),
        filters=tuple(_condition(snapshot, other.id, c) for c in n.filters),
        rules=table_rules(snapshot, other),
        within_m=n.within_m,
        inclusive=n.inclusive,
        present=n.present,
    )


def nearby(spec: BoundSpec, n: BoundNear, read: Callable[[BoundSpec, BoundRowsIn], Plan]) -> Nearby:
    """The node of `n`: the other rows read as `read` (single.elsewhere_rows) reads another
    table's rows of no days of their own (its newest partition, whatever the question's
    period: the places as they are now), by its rules and the conditions."""
    rows = BoundRowsIn(
        source=n.source,
        other=n.other,
        subject=n.other,
        mine=(),
        theirs=(),
        filters=n.filters,
        rules=n.rules,
        present=True,
        within="question",
    )
    return Nearby(
        other=read(spec, rows),
        table=n.other,
        mine=n.mine,
        theirs=n.theirs,
        within_m=n.within_m,
        inclusive=n.inclusive,
        present=n.present,
        source=frozenset({n.source}),
    )


def double(value: float) -> exp.Expr:
    """A number as a DOUBLE literal (an exponent always: Trino reads a plain decimal as a
    DECIMAL), exactly the float it is."""
    text = repr(float(value)).upper()
    return number(text if "E" in text else f"{text}E0")


def placed(lat: exp.Expr, lng: exp.Expr) -> exp.Expr:
    """Coordinates that are a place's: a latitude from -90 to 90 and a longitude from -180
    to 180 (NULL is none)."""
    return fragment(":a BETWEEN -90 AND 90 AND :o BETWEEN -180 AND 180", a=lat, o=lng)


def _point(lat: exp.Expr, lng: exp.Expr) -> exp.Expr:
    """A place on the sphere, or NULL where the coordinates are none: a CASE, so the engine
    never builds a point of coordinates no place has (which fails the whole query)."""
    return fragment(
        "CASE WHEN :p THEN to_spherical_geography(ST_Point(:o, :a)) END",
        p=placed(lat, lng),
        a=lat,
        o=lng,
    )


def within(
    mine: tuple[exp.Expr, exp.Expr],
    theirs: tuple[exp.Expr, exp.Expr],
    metres: float,
    inclusive: bool,
) -> list[exp.Expr]:
    """That the other row is within `metres` of the counted row (module doc): its box, then
    the distance, at most it (`inclusive`) or less."""
    (lat, lng), (their_lat, their_lng) = mine, theirs
    angle = metres / BOX_RADIUS_M
    degrees = math.degrees(angle)
    band = fragment(":t BETWEEN :m - :d AND :m + :d", t=their_lat, m=lat, d=double(degrees))
    widest = fragment(
        "CASE WHEN abs(:m) + :d < :p THEN degrees(asin(sin(:r) / cos(radians(:m)))) ELSE 180 END",
        m=lat,
        d=double(degrees),
        p=double(POLAR_DEGREES),
        r=double(angle),
    )
    across = fragment("abs((:t - :m + 540) % 360 - 180) <= :w", t=their_lng, m=lng, w=widest)
    distance = fragment("ST_Distance(:a, :b)", a=_point(lat, lng), b=_point(their_lat, their_lng))
    bound = exp.LTE if inclusive else exp.LT
    return [band, across, bound(this=distance, expression=double(metres))]


def lowered(q: _Query, p: Nearby, read_rows: Callable[[_Query, Plan], exp.Expr]) -> exp.Expr:
    """The rows near (present) or near none of the other rows: of coordinates of a place,
    and EXISTS (NOT EXISTS) an other row within the distance (module doc)."""
    inner = _Query(q.names, drop_hidden=q.drop_hidden)
    source = read_rows(inner, p.other)
    q.reads |= inner.reads
    rows = exp.select("1").from_(source)
    for join in inner.joins:
        rows = rows.join(join)
    mine = (q.ref(p.mine[0]), q.ref(p.mine[1]))
    theirs = (inner.ref(p.theirs[0]), inner.ref(p.theirs[1]))
    kept = all_of([*inner.where, *within(mine, theirs, p.within_m, p.inclusive)])
    assert kept is not None
    found: exp.Expr = exp.Exists(this=rows.where(kept))
    if not p.present:
        found = exp.not_(found)
    kept_rows = all_of([placed(*mine), found])
    assert kept_rows is not None
    return exp.paren(kept_rows)
