"""A table's coordinates: its one pair of latitude and longitude columns, as the analysis
read the columns (ColumnMeaning.coordinate) and as the ranges of the values the profile
sampled bear out (docs/CONCEPT-DEFINITIONS-ONTOLOGY.md §4, a relation realized as a
distance).

A column is a latitude when the model read it as one and every sampled value is a number
from -90 to 90; a longitude when read as one and every value is from -180 to 180. Only a
table with exactly one of each has coordinates: two pairs (a trip's start and end) are no
one place, and a guess between them is not made. Columns of text are not read as numbers,
nor are a table's addresses geocoded: a table without such columns has no coordinates.
"""

from collections.abc import Mapping

from core.analysis.profile import TableProfile
from core.knowledge.model import ColumnKnowledge, GeoColumns

_NUMBER_TYPES = ("double", "float", "real", "decimal")


def _within(profile: TableProfile | None, column: str, most: float) -> bool:
    """Every value the profile sampled of the column is a number from -most to most, and it
    sampled at least one."""
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    if found is None:
        return False
    values = found.listed()
    if not values:
        return False
    for v in values:
        try:
            number = float(v.value)
        except ValueError:
            return False
        if not -most <= number <= most:
            return False
    return True


def geo_columns(
    columns: list[ColumnKnowledge],
    profile: TableProfile | None,
    coordinates: Mapping[str, str | None],
) -> GeoColumns | None:
    """The table's coordinates (module doc), or None when it holds no one pair of them.
    `coordinates`: what the model read each column as (latitude, longitude), by name."""
    numbers = [c.name for c in columns if c.type.lower().startswith(_NUMBER_TYPES)]
    lat = [n for n in numbers if coordinates.get(n) == "latitude" and _within(profile, n, 90)]
    lng = [n for n in numbers if coordinates.get(n) == "longitude" and _within(profile, n, 180)]
    if len(lat) != 1 or len(lng) != 1 or lat == lng:
        return None
    return GeoColumns(lat=lat[0], lng=lng[0])
