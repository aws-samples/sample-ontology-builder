from knoria_core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from knoria_core.knowledge.assemble import name_column


def column(name, values, distinct=None):
    return ColumnProfile(
        name=name,
        type="string",
        non_null=len(values),
        distinct=distinct if distinct is not None else len(set(values)),
        values_complete=True,
        values=[ValueCount(value=v, count=1) for v in values],
    )


COUNTRY = TableProfile(
    database="meta",
    table="country",
    status="profiled",
    columns=[
        column("cd", ["KR", "JP", "US", "TW"]),
        column("continent_nm", ["아시아", "아시아", "북미", "아시아"], distinct=2),
        column("country_title", ["대한민국", "일본", "미국", "대만"]),
        column("memo", [f"자유롭게 쓴 설명 {i}" for i in range(9)]),
    ],
)


def test_a_keys_name_is_the_text_as_varied_as_the_keys_whatever_it_is_called():
    # Not the grouping (continents: fewer), not free text (more varied than the codes).
    assert name_column(COUNTRY, "cd", set()) == "country_title"
    only_groups = COUNTRY.model_copy(update={"columns": COUNTRY.columns[:2]})
    assert name_column(only_groups, "cd", set()) is None
