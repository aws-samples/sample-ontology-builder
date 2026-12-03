"""A table's coordinates found by the analysis (core.analysis.geo): one latitude and one
longitude column, by their names and the ranges of the values sampled; none when there is
not exactly one of each."""

from core.analysis.geo import geo_columns
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.model import ColumnKnowledge, GeoColumns


def col(name: str, type_: str = "double", label: str = "") -> ColumnKnowledge:
    return ColumnKnowledge(name=name, type=type_, label=label)


def profile(**values: list[str]) -> TableProfile:
    return TableProfile(
        database="d",
        table="t",
        status="profiled",
        columns=[
            ColumnProfile(
                name=name,
                type="double",
                non_null=len(vs),
                distinct=len(vs),
                values_complete=True,
                values=[ValueCount(value=v, count=1) for v in vs],
            )
            for name, vs in values.items()
        ],
    )


SEOUL = {"lat": ["37.5", "37.56"], "lng": ["127.0", "126.97"]}


def test_one_pair_named_and_in_range_is_the_table_s_coordinates():
    assert geo_columns([col("id", "string"), col("lat"), col("lng")], profile(**SEOUL)) == (
        GeoColumns(lat="lat", lng="lng")
    )
    named = [col("store_latitude"), col("storeLongitude", "decimal(9,6)")]
    sampled = profile(store_latitude=["37.5"], storeLongitude=["127.0"])
    assert geo_columns(named, sampled) == GeoColumns(lat="store_latitude", lng="storeLongitude")
    korean = [col("y_coord", label="매장위도"), col("x_coord", label="경도")]
    found = geo_columns(korean, profile(y_coord=["37.5"], x_coord=["127.0"]))
    assert found == GeoColumns(lat="y_coord", lng="x_coord")
    assert geo_columns([col("위도"), col("long")], profile(위도=["-33.9"], long=["151.2"])) == (
        GeoColumns(lat="위도", lng="long")
    )


def test_no_pair_two_pairs_or_values_out_of_range_are_no_coordinates():
    pair = [col("lat"), col("lng")]
    assert geo_columns(pair, None) is None  # no values sampled
    assert geo_columns(pair, profile(lat=[], lng=["127.0"])) is None
    assert geo_columns(pair, profile(lat=["95.0"], lng=["127.0"])) is None
    assert geo_columns(pair, profile(lat=["-90.5"], lng=["127.0"])) is None
    assert geo_columns(pair, profile(lat=["37.5"], lng=["181"])) is None
    assert geo_columns(pair, profile(lat=["37.5"], lng=["-180.5"])) is None
    assert geo_columns(pair, profile(lat=["37.5", "n/a"], lng=["127"])) is None
    assert geo_columns(pair, profile(lat=["90"], lng=["-180"])) == GeoColumns(lat="lat", lng="lng")
    # Text columns, letters inside another word, or one of each only.
    assert geo_columns([col("lat", "string"), col("lng", "string")], profile(**SEOUL)) is None
    assert geo_columns([col("plate"), col("lng")], profile(plate=["1"], lng=["1"])) is None
    assert geo_columns([col("lat")], profile(lat=["37.5"])) is None
    trip = [col("start_lat"), col("start_lng"), col("end_lat"), col("end_lng")]
    each = ["37.5"]
    sampled = profile(start_lat=each, start_lng=each, end_lat=each, end_lng=each)
    assert geo_columns(trip, sampled) is None
