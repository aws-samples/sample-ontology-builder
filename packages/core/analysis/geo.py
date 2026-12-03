"""A table's coordinates: its one pair of latitude and longitude columns, found from the
columns' names and the ranges of the values the profile sampled (docs/CONCEPT-DEFINITIONS-
ONTOLOGY.md §4, a relation realized as a distance).

A column is a latitude when its name (or label) says so (lat, latitude, 위도) and every
sampled value is a number from -90 to 90; a longitude when it says lng, lon, long,
longitude or 경도 and every value is from -180 to 180. Only a table with exactly one of
each has coordinates: two pairs (a trip's start and end) are no one place, and a guess
between them is not made. Columns of text are not read as numbers, nor are a table's
addresses geocoded: a table without such columns has no coordinates.
"""

import re

from core.analysis.profile import TableProfile
from core.knowledge.model import ColumnKnowledge, GeoColumns

_LATITUDE = frozenset({"lat", "latitude"})
_LONGITUDE = frozenset({"lng", "lon", "long", "longitude"})
_NUMBER_TYPES = ("double", "float", "real", "decimal")
_WORDS = re.compile(r"[a-z]+")


def _says(column: ColumnKnowledge, english: frozenset[str], korean: str) -> bool:
    """The column's name or label names the coordinate: an English word of its own
    (`store_lat`, `latitudeDeg`; never letters inside another word, "plate"), or the Korean
    word anywhere ("매장위도")."""
    for text in (column.name, column.label):
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()
        if english & set(_WORDS.findall(spaced)) or korean in text:
            return True
    return False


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


def geo_columns(columns: list[ColumnKnowledge], profile: TableProfile | None) -> GeoColumns | None:
    """The table's coordinates (module doc), or None when it holds no one pair of them."""
    numbers = [c for c in columns if c.type.lower().startswith(_NUMBER_TYPES)]
    lat = [c.name for c in numbers if _says(c, _LATITUDE, "위도") and _within(profile, c.name, 90)]
    lng = [
        c.name for c in numbers if _says(c, _LONGITUDE, "경도") and _within(profile, c.name, 180)
    ]
    if len(lat) != 1 or len(lng) != 1 or lat == lng:
        return None
    return GeoColumns(lat=lat[0], lng=lng[0])
