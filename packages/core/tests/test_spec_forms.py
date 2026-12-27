"""A follow-up's edit is held to the spec before it by what each part is (spec_forms.py), however
its writer wrote it: a definition by its id or by what it says, one number computed two ways, an
inner question's rows by their places. And to every part that holds rows, those of one figure
alone and those an inner question counts among them (spec_edit.py). No model."""

from datetime import UTC, datetime

import pytest
from test_plan_held import SCORE, SWAPPED, avg_of, col, high, num, plus, times
from test_plan_held import score as risk_score
from test_query_semantics import snapshot
from test_spec_edit import (
    AGED,
    AUG,
    HIGH_OR_IDLE,
    JUL,
    LOST,
    METER,
    METERS,
    METRICS,
    NOWHERE,
    RATED,
    SITE,
    SITES,
    TWICE,
    USED,
    by,
    derived,
    lost_of,
    shown,
    spec,
    total,
    where,
)

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionStructure,
    TermKnowledge,
    TextForm,
)
from core.query.plan.held import placed
from core.query.spec import QuerySpec
from core.query.spec_edit import SpecChange, unkept

HIGH, LOW = where("load_band", "High"), where("load_band", "Low")
IDLE = where("kwh", "10", "<")
N = {"table": "over", "aggregation": "count", "label": "n"}
AVERAGE = {"table": "over", "aggregation": "avg", "column": "m0", "label": "average"}


def inner(**fields) -> dict:
    """Each meter's energy, as the rows another question is asked of."""
    return {"measures": [USED], "dimensions": [METER, SITE], **fields}


def over(value: str, column: str = "m0", op: str = ">") -> dict:
    return {"table": "over", "column": column, "op": op, "value": value}


# What holds the rows of one figure alone.


@pytest.mark.parametrize("label", ["고부하 사용량", "Heavy usage", "高負荷の使用量"])
def test_a_figure_s_own_condition_is_kept_while_the_figure_is(label):
    """The energy of the busy ones beside the loss of all: "only August" keeps both as they are."""
    heavy, bare = total("kwh", label, filters=[HIGH]), total("kwh", label)
    before = shown(measures=[LOST, heavy])
    told = [f"condition load_band = High of '{label}'"]
    assert lost_of(before, shown(measures=[LOST, bare], period=AUG)) == told
    assert lost_of(before, shown(measures=[LOST, heavy], period=AUG)) == []
    other = shown(measures=[LOST, bare | {"filters": [LOW]}])
    assert lost_of(before, other) == told
    # Listed, by the figure or by the condition, under either kind.
    for part, words in (("measures", label), ("subject", "Heavy use"), ("filters", "")):
        assert lost_of(before, other, (part, words)) == []
    assert lost_of(before, other, ("order", "")) == told
    # Held to by all its rows, it is still. Of a figure no longer asked for, nothing is said.
    assert lost_of(shown(measures=[heavy]), shown(measures=[bare], filters=[HIGH])) == []
    assert lost_of(before, shown(measures=[LOST])) == ["measure sum(kwh)"]
    # The rows of all were not its own to lose.
    assert lost_of(shown(measures=[LOST, bare]), before) == []


def test_what_one_figure_is_held_to_as_one_is_kept_too():
    share = total("kwh", "Share", filters=[HIGH_OR_IDLE], rows_in=[NOWHERE])
    before, after = shown(measures=[LOST, share]), shown(measures=[LOST, total("kwh", "Share")])
    assert lost_of(before, after) == [
        "condition any_of(load_band = High, kwh < 10) of 'Share'",
        "condition no rows in grid.sites (opened_on >= 2026-01-01) of 'Share'",
    ]
    assert lost_of(before, before) == []


@pytest.mark.parametrize("label", ["고부하 비중", "Busy share", "高負荷の割合"])
def test_a_ratio_is_told_of_by_the_part_that_lost_its_condition(label):
    """ "By site?" of the share of the busy ones: without their condition it is all of all."""
    busy, whole = total("kwh", label, filters=[HIGH]), total("kwh", "All of it")
    before = shown(measures=[busy, whole, derived(0, 1)], dimensions=[])
    after = [total("kwh", label), whole, derived(0, 1)]
    told = [f"condition load_band = High of '{label}'"]
    assert lost_of(before, shown(measures=after, dimensions=[SITE])) == told
    assert lost_of(before, shown(measures=[busy, whole, derived(0, 1)], dimensions=[SITE])) == []


# What an inner question holds its rows and its groups to.

WITHIN = {
    "a condition": ({"filters": [HIGH]}, "condition load_band = High", ("subject", "")),
    "one of several": (
        {"filters": [HIGH_OR_IDLE]},
        "condition any_of(load_band = High, kwh < 10)",
        ("subject", ""),
    ),
    "rows elsewhere": (
        {"rows_in": [NOWHERE]},
        "condition no rows in grid.sites (opened_on >= 2026-01-01)",
        ("subject", ""),
    ),
    "days from another": (
        {"windows": [AGED]},
        "condition installed_on 0..30 days from opened_on",
        ("subject", ""),
    ),
    "a figure of the group": (
        {"compare": [TWICE]},
        "condition sum(kwh) >= 20.0",
        ("subject", "Energy used of 20"),
    ),
    "the first of them": ({"top": {"n": 5}}, "top 5", ("limit", "")),
}


@pytest.mark.parametrize("name", list(WITHIN))
def test_what_the_inner_question_holds_is_kept(name):
    """The average of the meters that used 20 or more: "only August" is of those meters."""
    more, told, listed = WITHIN[name]
    before = spec(over=inner(**more), measures=[AVERAGE])
    after = spec(over=inner(period=AUG), measures=[AVERAGE])
    assert lost_of(before, after) == [told]
    assert lost_of(before, after, listed) == []
    assert lost_of(before, after, ("order", "")) == [told]
    assert lost_of(before, spec(over=inner(**more, period=AUG), measures=[AVERAGE])) == []


@pytest.mark.parametrize("label", ["사이트", "Place", "拠点"])
def test_what_the_inner_question_breaks_its_rows_down_by_is_kept(label):
    """What a meter uses at each site on average is not what it uses on average."""
    each = inner(dimensions=[METER, by("site_ref", label)])
    before = spec(over=each, measures=[AVERAGE])
    fewer = spec(over=inner(dimensions=[METER], period=AUG), measures=[AVERAGE])
    assert lost_of(before, fewer) == ["dimension site_ref"]
    assert lost_of(before, fewer, ("grain", label)) == []
    assert lost_of(before, spec(over=each | {"period": AUG}, measures=[AVERAGE])) == []
    # Asked of the rows themselves, they are broken down as they are shown.
    assert lost_of(before, shown(dimensions=[METER]), ("measures", "average")) == []


def test_an_inner_figure_is_held_to_a_number_by_either_question():
    """ "How many of them used more than 20?": those rows, or a condition on their figure."""
    having = [{"measure": 0, "op": ">", "value": 20}]
    before = shown(dimensions=[METER, SITE], compare=having)
    kept = spec(over=inner(compare=having), measures=[N])
    asked = spec(over=inner(), measures=[N], filters=[over("20")])
    read = {"expression": {"column": {"table": "over", "column": "m0"}}, "op": ">", "value": 20}
    compared = spec(over=inner(), measures=[N], filters=[{"compared": read}])
    moved = spec(over=inner(measures=[LOST, USED]), measures=[N], filters=[over("20.0", "m1")])
    ways = (kept, asked, compared, moved)
    for one in ways:
        assert lost_of(before, one) == []
        for other in ways:
            assert lost_of(one, other) == []
    for less in (
        spec(over=inner(), measures=[N]),
        spec(over=inner(), measures=[N], filters=[over("30")]),
        spec(over=inner(), measures=[N], filters=[over("20", op=">=")]),
        spec(over=inner(measures=[LOST, USED]), measures=[N], filters=[over("20")]),
    ):
        for one in ways:
            assert lost_of(one, less) == ["condition sum(kwh) > 20.0"]
    # A condition on what it is broken down by is one on that column.
    high = spec(over=inner(dimensions=[METER, by("load_band", "Load")]), measures=[N])
    outer = high.model_copy(update={"filters": spec(filters=[over("High", "d1", "=")]).filters})
    assert lost_of(shown(filters=[HIGH], dimensions=[METER]), outer) == []
    assert lost_of(outer, high) == ["condition load_band = High"]


def test_the_rows_after_the_first_are_kept():
    before = shown(top={"n": 10}, offset=10)
    assert lost_of(before, shown(top={"n": 10}, period=AUG)) == ["rows after the first 10"]
    assert lost_of(before, shown(top={"n": 10}), ("limit", "")) == []
    # The ten after those are others, not those left out.
    assert lost_of(before, shown(top={"n": 10}, offset=20)) == []


def test_the_days_a_row_elsewhere_lasts_are_kept():
    open_then = {
        "column": {"table": "grid.meters", "column": "installed_on"},
        "table": "grid.sites",
        "start": "opened_on",
        "end": "closed_on",
    }
    before = shown(during=open_then)
    told = ["condition installed_on from opened_on to closed_on of grid.sites"]
    assert lost_of(before, shown()) == told
    assert lost_of(before, shown(during=open_then, filters=[HIGH])) == []
    assert lost_of(before, shown(), ("subject", "")) == []
    assert lost_of(before, shown(), ("period", "")) == []


# The concepts people defined, which the code places by the word a spec lists.


@pytest.mark.parametrize(
    ("word", "also"),
    [("과부하", "과부하 계량기"), ("overloaded", "overloaded meter"), ("過負荷", "過負荷メーター")],
)
def test_a_concept_people_defined_is_kept_by_its_word(word, also):
    busy = TermKnowledge(
        term=word,
        meaning="load band High",
        synonyms=[also],
        source="user",
        added_by="u",
        added_at=datetime(2026, 1, 1, tzinfo=UTC),
        i18n={"en": TextForm(label="busy meter", origin="edited", basis="")},
        structure=DefinitionStructure(
            table="grid.meters",
            conditions=[DefinitionCondition.model_validate(HIGH)],
        ),
    )
    known = snapshot([METERS, SITES], metrics=METRICS, terms=[busy])

    def lost(before: QuerySpec, after: QuerySpec, *changed: tuple[str, str]) -> list[str]:
        said = [SpecChange(part=part, previous=previous) for part, previous in changed]
        return unkept(before, after, said, snapshot=known)

    # As the answer before was counted: the word listed, its conditions placed.
    before = shown(used_terms=[word], filters=[HIGH | {"defined": word}])
    after = shown(period=AUG)
    told = [f"definition '{word}'"]
    assert lost(before, after) == told
    for listed in (("definition", ""), ("subject", also), ("subject", "the busy meter")):
        assert lost(before, after, listed) == []
    # By any of its names, of one figure alone, or by what it says.
    of_one = shown(measures=[USED | {"used_terms": [word]}, LOST])
    for kept in (shown(used_terms=[also]), of_one, shown(filters=[HIGH])):
        assert lost(before, kept) == []
    # Outside of it is not within it.
    assert lost(before, shown(excluded_terms=[word])) == told
    apart = shown(excluded_terms=[word])
    assert lost(apart, shown()) == told and lost(apart, apart) == []
    # A word no one defined is what its writer read by it, and no part of a spec.
    assert lost(shown(used_terms=["peak"]), shown()) == []


# One thing written two ways.


def test_a_definition_is_kept_by_its_id_or_by_what_it_says():
    """A follow-up that no word of reaches a definition writes out what the one before it was."""
    d, limit = risk_score(), high()
    known = {d.id: d, limit.id: limit}
    by_id = placed(
        spec(measures=[avg_of({"definition": d.id})], filters=[{"definition": limit.id}]), known
    ).spec
    out = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.3"}
    by_hand = spec(measures=[avg_of(SCORE)], filters=[out])
    turned = plus(times(col("relation"), num(0.4)), times(col("behaviour"), num(0.6)))
    otherwise = spec(measures=[avg_of(turned)], filters=[out])
    ways = (by_id, by_hand, otherwise)
    for one in ways:
        for other in ways:
            assert unkept(one, other, [], known) == []
    # What it says otherwise is another definition.
    assert unkept(by_id, spec(measures=[avg_of(SWAPPED)], filters=[out]), [], known) != []
    looser = spec(measures=[avg_of(SCORE)], filters=[out | {"value": "0.2"}])
    assert unkept(by_id, looser, [], known) == [f"definition '{limit.term}'"]
    assert unkept(by_hand, looser, [], known) == ["condition overdue_ratio > 0.3"]


def test_a_number_computed_two_ways_is_one():
    loss = {"column": {"table": "grid.meters", "column": "lost"}}
    used = {"column": {"table": "grid.meters", "column": "kwh"}}
    hundred, one = {"number": 100}, {"number": 1}
    divided = {"op": "/", "left": {"op": "*", "left": loss, "right": hundred}, "right": used}
    inverse = {"op": "*", "left": {"op": "/", "left": one, "right": used}, "right": hundred}
    turned = {"op": "*", "left": loss, "right": inverse}
    whole = {"op": "/", "left": loss, "right": used}

    def rated(figure: dict, more: float = 50) -> QuerySpec:
        rate = {"table": "grid.meters", "aggregation": "avg", "expression": figure, "label": "Rate"}
        kept = {"compared": {"expression": figure, "op": ">", "value": more}}
        return shown(measures=[rate], filters=[kept])

    assert lost_of(rated(divided), rated(turned)) == [] == lost_of(rated(turned), rated(divided))
    # Not a hundredth of it, nor held to another number.
    assert lost_of(rated(divided), rated(whole)) == [
        "condition compared(lost, kwh)",
        "measure 'Rate'",
    ]
    assert lost_of(rated(divided), rated(turned, 60)) == ["condition compared(lost, kwh)"]


def test_what_is_read_of_the_inner_question_is_what_stands_at_its_place():
    """A breakdown and a figure added before those the outer question reads move their places."""
    before = spec(
        over=inner(),
        measures=[AVERAGE, {**N, "aggregation": "count_distinct", "column": "d0"}],
        dimensions=[{"table": "over", "column": "d1", "label": "Site"}],
        filters=[over("5")],
    )

    def moved(average: str, meter: str, site: str) -> QuerySpec:
        return spec(
            over=inner(measures=[LOST, USED], dimensions=[RATED, METER, SITE]),
            measures=[
                AVERAGE | {"column": average},
                {**N, "aggregation": "count_distinct", "column": meter},
            ],
            dimensions=[{"table": "over", "column": site, "label": "Site"}],
            filters=[over("5", average)],
        )

    assert lost_of(before, moved("m1", "d1", "d2")) == []
    # At the places they had stand others.
    assert lost_of(before, moved("m0", "d0", "d1")) == [
        "condition sum(kwh) > 5.0",
        "dimension site_ref",
        "measure avg(Energy used)",
        "measure count_distinct(meter_ref)",
    ]


def test_what_is_asked_of_an_inner_figure_is_kept_where_that_is_changed():
    """ "And of what they lost?": still the average of each one's figure, the one now there."""
    before = spec(over=inner(), measures=[AVERAGE])
    assert lost_of(before, spec(over=inner(measures=[LOST]), measures=[AVERAGE])) == []
    # Where the one before is there beside it, it is read as another.
    beside = inner(measures=[LOST, USED])
    assert lost_of(before, spec(over=beside, measures=[AVERAGE])) == ["measure avg(Energy used)"]
    of_all = inner(measures=[total("kwh", "Busy", filters=[HIGH]), total("kwh", "All")])
    busy, whole = (spec(over=of_all, measures=[AVERAGE | {"column": at}]) for at in ("m0", "m1"))
    assert lost_of(busy, whole) == ["measure avg(Busy)"]
    assert lost_of(busy, busy) == []


@pytest.mark.parametrize("label", ["사이트", "Place", "拠点"])
def test_a_breakdown_of_the_answer_is_no_breakdown_of_the_rows_it_counts(label):
    """ "The average by site", then "only August": the rows are still those of each site."""
    by_site = {"table": "over", "column": "d1", "label": label}
    before = spec(over=inner(), measures=[AVERAGE], dimensions=[by_site])
    whole = spec(over=inner(period=AUG), measures=[AVERAGE])
    assert lost_of(before, whole) == ["dimension site_ref"]
    assert lost_of(before, whole, ("grain", label)) == []
    # The answer asked over again is broken down in the rows of it that are counted.
    each = shown(measures=[USED], dimensions=[SITE])
    again = spec(over=inner(dimensions=[SITE]), measures=[AVERAGE])
    assert lost_of(each, again) == []


def test_days_held_to_by_conditions_are_a_period():
    days = where("installed_on", ["2026-08-01", "2026-08-31"], "between")
    since, until = (
        where("installed_on", day, op) for day, op in (("2026-08-01", ">="), ("2026-09-01", "<"))
    )
    as_period = shown(period=AUG)
    named = shown(period=AUG | {"column": {"table": "grid.meters", "column": "installed_on"}})
    ways = (as_period, named, shown(filters=[days]), shown(filters=[since, until]))
    for one in ways[1:]:
        for other in ways[1:]:
            assert lost_of(one, other) == []
    assert lost_of(as_period, shown(filters=[days])) == []
    for less in (shown(), shown(filters=[since]), shown(period=JUL)):
        told = lost_of(as_period, less)
        assert [part.split()[0] for part in told] == ["period"]
    # Days of another column are not those.
    opened = {"table": "grid.sites", "column": "opened_on", "op": "between"}
    elsewhere = shown(filters=[opened | {"value": ["2026-08-01", "2026-08-31"]}])
    assert [part.split()[0] for part in lost_of(as_period, elsewhere)] == ["period"]


@pytest.mark.parametrize("label", ["손실률", "Loss rate", "損失率"])
def test_a_group_s_figure_is_the_same_by_what_it_is_called(label):
    """One a document computes over many rows, by its id now and written by hand before."""
    by_hand = {"table": "grid.meters", "aggregation": "max", "column": "kwh", "label": label}
    by_id = {"definition": "doc:4cb9c906", "label": f"{label} (kWh)"}

    def those(figure: dict, value: float) -> QuerySpec:
        having = [{"measure": 0, "op": ">", "value": value}]
        return spec(over=inner(measures=[figure], compare=having), measures=[N])

    assert lost_of(those(by_hand, 5), those(by_id, 5)) == []
    assert lost_of(those(by_hand, 5), those(by_id, 6)) == ["condition max(kwh) > 5.0"]
    # The other way about, it is called what it was called.
    told = ["definition 'doc:4cb9c906'", f"condition '{label} (kWh)' > 5.0"]
    assert lost_of(those(by_id, 5), those(by_hand, 6)) == told


# The relationship a column is read by.


def test_a_relationship_named_on_one_side_alone_is_no_part_left_out():
    """The one its rows are read by, named by one writer and not by another. (Of one left out
    where there are two, paths_apart tells.)"""

    def read(*via: str, other: tuple[str, ...] | None = None) -> QuerySpec:
        way = {"via": list(via)}
        region = {"table": "grid.sites", "column": "region", "label": "Region", **way}
        opened = {"table": "grid.sites", "column": "opened_on", **way}
        second = way if other is None else {"via": list(other)}
        area = {"column": {"table": "grid.sites", "column": "area", **second}}
        used = {"column": {"table": "grid.meters", "column": "kwh"}}
        dense = {"op": "/", "left": used, "right": area}
        return shown(
            measures=[
                {
                    "table": "grid.meters",
                    "aggregation": "avg",
                    "expression": dense,
                    "label": "Dense",
                }
            ],
            dimensions=[METER, region],
            filters=[
                {"table": "grid.sites", "column": "region", "op": "=", "value": "North", **way},
                {"compared": {"expression": dense, "op": ">", "value": 5}},
            ],
            period=AUG | {"column": opened},
        )

    assert lost_of(read(), read("installed_at")) == [] == lost_of(read("installed_at"), read())
    # By another it is of other rows.
    told = lost_of(read("installed_at"), read("billed_to"))
    assert [part.split()[0] for part in told] == [
        "period",
        "condition",
        "condition",
        "dimension",
        "measure",
    ]
    # Read two ways by one spec, the two are not one.
    both = shown(
        dimensions=[
            {"table": "grid.sites", "column": "region", "label": "Region", "via": ["billed_to"]},
            {"table": "grid.sites", "column": "region", "label": "Installed in"},
        ]
    )
    one = shown(dimensions=both.model_dump()["dimensions"][:1])
    assert lost_of(both, one) == ["dimension region"]


def test_conditions_grouped_another_way_are_the_same():
    several = [HIGH, where("site_ref", "S1"), IDLE]
    grouped = {"all_of": [several[0], {"all_of": several[1:]}]}
    flat, turned = {"all_of": several}, {"all_of": several[::-1]}
    for one in (grouped, flat, turned):
        for other in (grouped, flat, turned):
            assert lost_of(shown(filters=[one]), shown(filters=[other])) == []
        assert lost_of(shown(filters=[one]), shown(filters=several)) == []
        lost = lost_of(shown(filters=[one]), shown(filters=several[:2]))
        assert lost == ["condition kwh < 10"]
