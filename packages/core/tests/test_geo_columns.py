"""A table's coordinates found by the analysis (core.analysis.geo): one latitude and one
longitude column, as the model read the columns and as the ranges of the values sampled
bear out; none when there is not exactly one of each."""

from core.analysis.geo import geo_columns
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.model import ColumnKnowledge, GeoColumns


def col(name: str, type_: str = "double") -> ColumnKnowledge:
    return ColumnKnowledge(name=name, type=type_)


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
READ = {"lat": "latitude", "lng": "longitude"}


def test_one_pair_read_so_and_in_range_is_the_table_s_coordinates():
    assert geo_columns([col("id", "string"), col("lat"), col("lng")], profile(**SEOUL), READ) == (
        GeoColumns(lat="lat", lng="lng")
    )
    # Whatever the names: the model's reading of each column decides.
    named = [col("y_coord"), col("x_coord", "decimal(9,6)")]
    sampled = profile(y_coord=["37.5"], x_coord=["127.0"])
    read = {"y_coord": "latitude", "x_coord": "longitude"}
    assert geo_columns(named, sampled, read) == GeoColumns(lat="y_coord", lng="x_coord")
    # Named for a coordinate, not read as one: none.
    assert geo_columns([col("lat"), col("lng")], profile(**SEOUL), {}) is None


def test_no_pair_two_pairs_or_values_out_of_range_are_no_coordinates():
    pair = [col("lat"), col("lng")]
    assert geo_columns(pair, None, READ) is None  # no values sampled
    assert geo_columns(pair, profile(lat=[], lng=["127.0"]), READ) is None
    assert geo_columns(pair, profile(lat=["95.0"], lng=["127.0"]), READ) is None
    assert geo_columns(pair, profile(lat=["-90.5"], lng=["127.0"]), READ) is None
    assert geo_columns(pair, profile(lat=["37.5"], lng=["181"]), READ) is None
    assert geo_columns(pair, profile(lat=["37.5"], lng=["-180.5"]), READ) is None
    assert geo_columns(pair, profile(lat=["37.5", "n/a"], lng=["127"]), READ) is None
    assert geo_columns(pair, profile(lat=["90"], lng=["-180"]), READ) == GeoColumns(
        lat="lat", lng="lng"
    )
    # Text columns, or one of each only.
    text = [col("lat", "string"), col("lng", "string")]
    assert geo_columns(text, profile(**SEOUL), READ) is None
    assert geo_columns([col("lat")], profile(lat=["37.5"]), READ) is None
    trip = [col("start_lat"), col("start_lng"), col("end_lat"), col("end_lng")]
    each = ["37.5"]
    sampled = profile(start_lat=each, start_lng=each, end_lat=each, end_lng=each)
    both = {
        "start_lat": "latitude",
        "end_lat": "latitude",
        "start_lng": "longitude",
        "end_lng": "longitude",
    }
    assert geo_columns(trip, sampled, both) is None
