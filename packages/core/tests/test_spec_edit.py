"""A follow-up's edit of the QuerySpec shown before it, typed (spec_edit.py): the writer's
record of what it removes or replaces, the spec held to the rest of it by structure, sent
back once and said; the previous spec shown with its held definitions as references.
Scripted engines, no model."""

import json
from dataclasses import dataclass, field

import pytest
from test_held_answer import BY_CUSTOMER, NoModel, by_customer
from test_plan_held import RISK, ROWS, SCORE_WORDS, SOURCE, SWAPPED, avg_of, score, spec
from test_query_semantics import TODAY, column, on_duck, snapshot, table

from core.knowledge.model import Filter, MetricKnowledge, TermKnowledge, ValueLabel
from core.query.answer import answer
from core.query.engines import Authored, SpecRequest
from core.query.held import HeldDefinition
from core.query.intent import to_spec, written
from core.query.plan.held import placed
from core.query.previous_answer import PreviousAnswer, following, payload
from core.query.spec import QuerySpec
from core.query.spec_edit import (
    SpecChange,
    SpecEdit,
    dated_as_before,
    edit_of,
    redefined,
    unkept,
    unkept_message,
    unmoved,
)

AUG = {"start": "2026-08-01", "end": "2026-08-31", "quote": "2026년 8월"}
JUL = {"start": "2026-07-01", "end": "2026-07-31", "quote": "2026년 7월"}
SEGMENT_A = {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"}
COUNT = {"table": "bank.risk", "aggregation": "count", "label": "n"}


def held_spec(d: HeldDefinition, **fields) -> QuerySpec:
    """The spec shown before: its definition placed and tagged, as an answer stores it."""
    written_spec = spec(measures=[avg_of({"definition": d.id})], dimensions=BY_CUSTOMER, **fields)
    return placed(written_spec, {d.id: d}).spec


def change(part: str) -> SpecChange:
    return SpecChange(part=part)


# What an edit keeps.


def test_an_edit_adding_a_period_and_a_condition_keeps_everything():
    d = score()
    before = held_spec(d)
    after = held_spec(d, period=AUG, filters=[SEGMENT_A])
    assert unkept(before, after, []) == []
    # Written as the writer reads it (the reference, not the tagged node): the same.
    as_written = spec(measures=[avg_of({"definition": d.id})], dimensions=BY_CUSTOMER)
    assert unkept(before, as_written, []) == []


def test_the_definition_written_otherwise_is_lost_unless_listed():
    d = score()
    before = held_spec(d)
    by_hand = spec(measures=[avg_of(SWAPPED)], dimensions=BY_CUSTOMER)
    lost = unkept(before, by_hand, [], {d.id: d})
    assert "definition 'risk score'" in lost and any(p.startswith("measure") for p in lost)
    assert unkept(before, by_hand, [change("definition"), change("measures")]) == []


def test_a_period_changed_or_dropped_is_lost_its_quote_aside():
    d = score()
    before = held_spec(d, period=JUL)
    assert unkept(before, held_spec(d, period=JUL | {"quote": "7월 2026"}), []) == []
    [moved] = unkept(before, held_spec(d, period=AUG), [])
    assert moved.startswith("period") and "2026-07-01" in moved
    assert unkept(before, held_spec(d), []) != []
    assert unkept(before, held_spec(d, period=AUG), [change("period")]) == []


def test_a_condition_every_row_holds_dropped_or_changed_is_lost():
    d = score()
    before = held_spec(d, filters=[SEGMENT_A])
    other = SEGMENT_A | {"value": "B"}
    assert unkept(before, held_spec(d, filters=[other]), []) == ["condition segment = A"]
    assert unkept(before, held_spec(d), []) == ["condition segment = A"]
    assert unkept(before, held_spec(d, filters=[other]), [change("subject")]) == []


def test_a_dimension_dropped_is_lost_one_added_is_not():
    d = score()
    before = held_spec(d)
    month = {"table": "bank.risk", "column": "month", "time_grain": "month", "label": "m"}
    assert unkept(before, held_spec(d).model_copy(update={"dimensions": []}), []) == [
        "dimension customer_id"
    ]
    wider = spec(measures=[avg_of({"definition": d.id})], dimensions=[*BY_CUSTOMER, month])
    assert unkept(before, wider, []) == []


def test_the_order_and_the_top_kept_by_the_measure_they_rank_by():
    d = score()
    top = {"n": 2}
    before = held_spec(d, top=top)
    # A measure added before it: the top still ranks by the same measure, read by what it is.
    moved = spec(
        measures=[COUNT, avg_of({"definition": d.id})],
        dimensions=BY_CUSTOMER,
        top={"n": 2, "measure": 1},
    )
    assert unkept(before, moved, []) == []
    assert unkept(before, held_spec(d, top={"n": 2, "lowest": True}), []) == ["order"]
    assert unkept(before, held_spec(d, top={"n": 3}), []) == ["top 2"]
    assert unkept(before, held_spec(d, top={"n": 3}), [change("limit")]) == []
    # All of them stand in the order the first 2 were found by, the highest first.
    assert unkept(before, held_spec(d), []) == ["top 2"]
    lowest = held_spec(d, top={"n": 2, "lowest": True})
    assert unkept(lowest, held_spec(d), []) == ["order", "top 2"]


def _listing(separator: str) -> QuerySpec:
    listed = {
        "table": "bank.risk",
        "aggregation": "list",
        "column": "customer_id",
        "separator": separator,
        "label": "customers",
    }
    return spec(measures=[listed])


def test_a_list_measure_keeps_the_characters_it_joined_by_unless_listed():
    # The characters the person saw between the values, whether they fixed them or named
    # the mark alone (the 2026-12-10 decision after lf1/lf2): part of what it computes.
    for shown in (", ", ",", "\t", ""):
        assert unkept(_listing(shown), _listing(shown), []) == []
    before = _listing(", ")
    for other in (",", " , ", "; ", "\t", ""):
        assert unkept(before, _listing(other), []) == ["measure list(customer_id)"]
    assert unkept(_listing(","), before, []) == ["measure list(customer_id)"]
    assert unkept(before, _listing(","), [change("measures")]) == []


# What says a part was changed: its kind, or its name. The parts of a site's meters, no model.

LABELLED = {
    "High": ValueLabel(meaning="Heavy use"),
    "Low": ValueLabel(meaning="Light use", display="Quiet"),
}
METERS = table(
    "grid.meters",
    [
        column("meter_ref", "string", "identifier", label="Meter ID"),
        column("site_ref", "string", "identifier", label="Site ID"),
        column("spec.power.rated_w", "double", "measure", label="Rated power (W)"),
        column("load_band", "string", "code", label="Load band", value_labels=LABELLED),
        column("installed_on", "date", "time", label="Installed on"),
        column("kwh", "double", "measure", label="Energy used"),
        column("lost", "double", "measure", label="Energy lost"),
    ],
)


def _metric(name: str, column: str, **fields) -> MetricKnowledge:
    read = {"table": "grid.meters", "aggregation": "sum", "target_column": column}
    named = {"id": f"grid.meters.{name}", "name": name, "label": name.title(), "synonyms": []}
    return MetricKnowledge.model_validate({**named, **read, "time_column": None, **fields})


HIGH = Filter(column="load_band", op="=", value="High")
METRICS = (
    _metric("usage", "kwh"),
    _metric("heavy usage", "kwh", filters=[HIGH]),
    _metric("loss rate", "lost", divide_by="grid.meters.usage"),
)
GRID = snapshot([METERS], metrics=METRICS)


def by(name: str, label: str, **fields) -> dict:
    return {"table": "grid.meters", "column": name, "label": label, **fields}


def where(name: str, value, op: str = "=") -> dict:
    return {"table": "grid.meters", "column": name, "op": op, "value": value}


def total(name: str, label: str, **fields) -> dict:
    return {"table": "grid.meters", "aggregation": "sum", "column": name, "label": label, **fields}


METER, SITE = by("meter_ref", "Meter"), by("site_ref", "Site")
RATED = by("spec.power.rated_w", "Rated power (W)")
USED, LOST = total("kwh", "Energy used"), total("lost", "Energy lost")


def shown(**fields) -> QuerySpec:
    """Each meter's energy: what the edits below edit, unless `fields` says otherwise."""
    return spec(**{"measures": [USED], "dimensions": [METER, SITE, RATED], **fields})


def left(before: QuerySpec, after: QuerySpec, *changed: tuple[str, str]) -> list[str]:
    said = [SpecChange(part=part, previous=previous) for part, previous in changed]
    return unkept(before, after, said, snapshot=GRID)


def test_a_change_is_filed_under_the_field_of_the_spec_too():
    lowest = {"measure": 0, "lowest": True}
    before = shown(filters=[where("load_band", "High")], sort=lowest, top={"n": 5})
    after = spec(measures=[USED])
    lost = left(before, after)
    assert [part.split()[0] for part in lost] == ["condition", *["dimension"] * 3, "order", "top"]
    said = [(part, "") for part in ("filters", "dimensions", "sort", "top")]
    assert left(before, after, *said) == []


def test_a_change_naming_a_part_is_one_of_it_whatever_kind_it_is_filed_under():
    # A writer files the columns of the rows it leaves out under what it calls them.
    before, after = shown(), shown(dimensions=[METER])
    assert left(before, after) == ["dimension site_ref", "dimension spec.power.rated_w"]
    for named in (
        "Meter, Site ID",
        "site_ref",
        "Site",
        "Rated power",
        "rated_w",
        "Rated power (W)",
    ):
        assert left(before, after, ("definition", named)) == []
    # A name of none of them, or of one still there, lists nothing.
    assert len(left(before, after, ("definition", "Meter ID"), ("definition", "Voltage"))) == 2
    # What the rows were put in order by, or cut at, may still be shown.
    for part in ("order", "limit", "sort", "top"):
        assert len(left(before, after, (part, "by Site, then Rated power"))) == 2
    # What the answer called it, what its column is called, what its column is.
    before, after = shown(dimensions=[METER, by("site_ref", "Place")]), shown(dimensions=[METER])
    for named in ("place", "Site ID", "site_ref"):
        assert left(before, after, ("measures", named)) == []
    before, after = shown(measures=[USED, total("lost", "Shrinkage")]), shown()
    for named in ("Shrinkage", "Energy lost", "lost"):
        assert left(before, after, ("subject", named)) == []
    assert left(before, after, ("subject", "Leakage")) == ["measure sum(lost)"]


def test_a_condition_is_named_by_its_column_or_by_what_it_holds_the_rows_to():
    before = shown(filters=[where("load_band", "High"), where("kwh", "250", "<")])
    for named in (("load band is High", "energy used under 250"), ("Heavy use", "less than 250")):
        for one, told in ((0, "load_band = High"), (1, "kwh < 250")):
            after = shown(filters=[before.filters[1 - one]])
            assert left(before, after) == [f"condition {told}"]
            assert left(before, after, ("definition", named[one])) == []
            assert left(before, after, ("definition", named[1 - one])) == [f"condition {told}"]
    assert left(before, shown(filters=[before.filters[1]]), ("definition", "the load band")) == []
    before = shown(filters=[where("load_band", ["Low", "Medium"], "in")])
    for named in ("Quiet meters", "light use alone", "Medium"):
        assert left(before, shown(), ("grain", named)) == []
    assert len(left(before, shown(), ("grain", "High"))) == 1


def test_the_days_of_a_column_are_the_period_s():
    held = [where("installed_on", ["2026-01-01", "2026-06-30"], "between")]
    before, after = shown(filters=[*held, where("load_band", "High")]), shown()
    assert left(before, after, ("period", "first half of 2026")) == ["condition load_band = High"]
    assert len(left(before, after)) == 2


# The rows a condition keeps are no other's: what a change names lists it, and nothing beside it.


@pytest.mark.parametrize("kind", ["subject", "filters", "grain", "measures"])
@pytest.mark.parametrize("label", ["부하 구간", "Load band", "負荷区分"])
def test_a_change_that_names_a_condition_lists_no_other(kind, label):
    columns = [c.model_copy(update={"label": label}) for c in METERS.columns if c.name != "kwh"]
    kwh = next(c for c in METERS.columns if c.name == "kwh")
    known = snapshot([METERS.model_copy(update={"columns": [*columns, kwh]})])
    high, low = where("load_band", "High"), where("load_band", "Low")
    before = shown(filters=[high, where("kwh", "250", "<")])
    after = shown(filters=[low])

    def lost(*named: str, after: QuerySpec = after) -> list[str]:
        said = [SpecChange(part=kind, previous=name) for name in named]
        return unkept(before, after, said, snapshot=known)

    for named in ("High", "load_band = High", f"{label} High", f"'{label}' = 'High'"):
        assert lost(named) == ["condition kwh < 250"]
        assert lost(named, after=shown(filters=[low, before.filters[1]])) == []
        assert lost(named, "energy used < 250") == lost(named, "kwh") == []
    # With other words beside it, it may tell of the rest in its writer's own.
    assert lost(f"{label} High, and the idle ones") == []
    assert lost("High", "the idle ones") == ([] if kind in ("subject", "filters") else lost("High"))


def test_conditions_listed_by_their_kind_alone_are_all_listed():
    before = shown(filters=[where("load_band", "High"), where("kwh", "250", "<")])
    for named in ("", "조건들", "the conditions", "条件"):
        assert left(before, shown(), ("subject", named)) == []
        assert len(left(before, shown(), ("grain", named))) == 2


def test_a_condition_the_edit_holds_by_another_value_is_changed_whatever_figure_it_is_said_of():
    """ "And the quiet ones?": the figure is another in its writer's words, the condition in the
    spec. What else the edit left out is told of still."""
    high, few = where("load_band", "High"), where("kwh", "250", "<")
    before, quiet = shown(filters=[high, few]), where("load_band", "Low")
    of_the_figure = ("measures", "Energy of the busy meters")
    assert left(before, shown(filters=[quiet, few]), of_the_figure) == []
    assert left(before, shown(filters=[quiet]), of_the_figure) == ["condition kwh < 250"]
    # Said by nothing it lists, or held by no other value, it is told of.
    assert left(before, shown(filters=[quiet, few]), ("order", "")) == [
        "condition load_band = High"
    ]
    assert left(before, shown(filters=[few]), of_the_figure) == ["condition load_band = High"]
    # Another condition the answer before held on the same column is no other value of this one.
    both = shown(filters=[few, where("kwh", "10", ">")])
    assert left(both, shown(filters=[few]), of_the_figure) == ["condition kwh > 10"]


def test_what_a_figure_was_broken_down_by_goes_with_it_where_the_edit_lists_things():
    """ "Just the names of the busy ones": the count of each band is asked no more."""
    counted = spec(measures=[USED], dimensions=[by("load_band", "Load band")])
    listed = spec(dimensions=[METER], records_from={"table": "grid.meters"})
    assert left(counted, listed, ("measures", "Energy used"), ("order", "by band")) == []
    # Its figure still asked for, or not said to be left out, the breakdown is told of.
    figure = spec(measures=[USED], dimensions=[METER])
    assert left(counted, figure, ("measures", "Energy used")) == ["dimension load_band"]
    assert left(counted, listed, ("order", "by band"))[0] == "dimension load_band"


SITES = table(
    "grid.sites",
    [
        column("site_ref", "string", "identifier", label="Site ID"),
        column("region", "string", "code", label="Region"),
        column("opened_on", "date", "time", label="Opened on"),
    ],
    label="Places",
)
PLACES = snapshot([METERS, SITES], metrics=METRICS)
OPENED = {"table": "grid.sites", "column": "opened_on", "op": ">=", "value": "2026-01-01"}


def lost_of(before: QuerySpec, after: QuerySpec, *changed: tuple[str, str]) -> list[str]:
    said = [SpecChange(part=part, previous=previous) for part, previous in changed]
    return unkept(before, after, said, snapshot=PLACES)


@pytest.mark.parametrize("month", ["8월", "August", "8月"])
def test_the_days_of_another_table_are_no_period_of_what_is_counted(month):
    """The energy of the sites opened in 2026, in August: "and in July?" is of those sites."""
    before = shown(filters=[OPENED], period=AUG)
    after = shown(period=JUL)
    assert lost_of(before, after, ("period", month)) == ["condition opened_on >= 2026-01-01"]
    assert lost_of(before, shown(filters=[OPENED], period=JUL), ("period", month)) == []
    # Of what is counted, or held to other days, it is the period changed.
    later = shown(filters=[OPENED | {"value": "2026-07-01"}])
    assert lost_of(shown(filters=[OPENED]), later, ("period", month)) == []
    sites = {"table": "grid.sites", "aggregation": "count", "label": "Sites"}
    counted = spec(measures=[sites], filters=[OPENED])
    assert lost_of(counted, spec(measures=[sites]), ("period", month)) == []
    # (One of conditions of its own: no column of it is read in its place.)
    of_metric = spec(measures=[{"metric": "grid.meters.heavy usage", "label": "Usage"}])
    since = where("installed_on", "2026-01-01", ">=")
    dated = of_metric.model_copy(update={"filters": shown(filters=[since]).filters})
    assert lost_of(dated, of_metric, ("period", month)) == []


HIGH_OR_IDLE = {"any_of": [where("load_band", "High"), where("kwh", "10", "<")]}
NEITHER = {"none_of": [where("load_band", "High"), where("kwh", "10", "<")]}
NOWHERE = {"table": "grid.sites", "present": False, "filters": [OPENED]}
AGED = {
    "column": {"table": "grid.meters", "column": "installed_on"},
    "anchor": {"table": "grid.sites", "column": "opened_on"},
    "end_days": 30,
}
TWICE = {"measure": 0, "op": ">=", "value": 20}
EACH = {"dimension": 1, "n": 2}
# What keeps rows by no condition each has to hold: how it is written, told of and called.
KEPT = {
    "one of several": (
        {"filters": [HIGH_OR_IDLE]},
        "condition any_of(load_band = High, kwh < 10)",
        ("subject", "Heavy use"),
    ),
    "none of several": (
        {"filters": [NEITHER]},
        "condition none_of(load_band = High, kwh < 10)",
        ("grain", "Load band"),
    ),
    "rows elsewhere": (
        {"rows_in": [NOWHERE]},
        "condition no rows in grid.sites (opened_on >= 2026-01-01)",
        ("measures", "without Places"),
    ),
    "days from another": (
        {"windows": [AGED]},
        "condition installed_on 0..30 days from opened_on",
        ("grain", "30 days from Opened on"),
    ),
    "a figure of the group": (
        {"compare": [TWICE]},
        "condition sum(kwh) >= 20.0",
        ("grain", "energy used of 20 or more"),
    ),
    "the first of each": ({"top_per_group": EACH}, "top 2 of each site_ref", ("limit", "")),
}


@pytest.mark.parametrize("name", list(KEPT))
def test_what_keeps_rows_by_no_condition_of_each_is_lost_unless_listed(name):
    more, told, listed = KEPT[name]
    before = shown(**more)
    assert lost_of(before, shown()) == [told]
    assert lost_of(before, shown(**more, period=AUG)) == []
    assert lost_of(before, shown(), listed) == []
    assert lost_of(before, shown(), ("order", "")) == [told]
    # Asked over again by an inner question, it is kept there.
    if name != "the first of each":
        asked = {"measures": [USED], "dimensions": [METER, SITE, RATED], **more}
        whole = {"aggregation": "avg", "column": "m0", "label": "Average"}
        assert lost_of(before, spec(measures=[whole], over=asked)) == []


CHANGED = {
    "one of several": {
        "filters": [{"any_of": [where("load_band", "Low"), where("kwh", "20", "<")]}]
    },
    "none of several": {
        "filters": [{"none_of": [where("load_band", "Low"), where("kwh", "20", "<")]}]
    },
    "rows elsewhere": {"rows_in": [NOWHERE | {"present": True}]},
    "days from another": {"windows": [AGED | {"end_days": 60}]},
    "a figure of the group": {"compare": [TWICE | {"value": 30}]},
}


@pytest.mark.parametrize("name", list(CHANGED))
@pytest.mark.parametrize("words", ["부하가 큰 것", "the busy ones", "負荷が大きいもの"])
def test_what_is_still_there_by_other_values_is_changed_as_its_writer_says(name, words):
    """A load greater than 50 made 100: listed in words that name no column of it."""
    before, after = shown(**KEPT[name][0]), shown(**CHANGED[name])
    assert lost_of(before, after, ("definition", words)) == []
    assert lost_of(before, after) == [KEPT[name][1]]
    # Gone, and in words that do not name it, it is lost.
    assert lost_of(before, shown(), ("definition", words)) == [KEPT[name][1]]


@pytest.mark.parametrize("label", ["손실률", "Loss rate", "損失率"])
def test_a_number_compared_is_called_what_the_figure_computed_so_is(label):
    def column_of(name: str) -> dict:
        return {"column": {"table": "grid.meters", "column": name}}

    share = {"op": "/", "left": column_of("lost"), "right": column_of("kwh")}
    over = {"compared": {"expression": share, "op": ">", "value": 0.5}}
    rate = {"table": "grid.meters", "aggregation": "avg", "expression": share, "label": label}
    before, after = shown(measures=[rate], filters=[over]), shown(measures=[rate])
    assert lost_of(before, after) == ["condition compared(lost, kwh)"]
    assert lost_of(before, after, ("definition", f"{label} 0.5")) == []
    assert len(lost_of(before, after, ("definition", "Peak"))) == 1


@pytest.mark.parametrize("word", ["대형 주문", "big order", "大口注文"])
def test_a_definition_within_a_condition_is_called_by_its_word(word):
    """Those that are not big orders, then "the share of big orders": it is listed by its word."""
    d = score().model_copy(update={"id": "d1", "term": word})
    big = {"definition": "d1"}
    before = shown(filters=[{"none_of": [big]}])
    share = shown(measures=[USED | {"filters": [big]}, LOST])

    def lost(*named: str) -> list[str]:
        said = [SpecChange(part="filter", previous=name) for name in named]
        return unkept(before, share, said, {"d1": d}, snapshot=PLACES)

    # (Another figure in place of the one before it is another matter.)
    assert f"condition none_of(definition '{word}')" in lost()
    assert not [part for part in lost(word) if part.startswith("condition")]
    assert not [part for part in lost("d1") if part.startswith("condition")]


def test_alternatives_are_compared_by_what_they_are_not_how_they_are_written():
    turned = {"any_of": list(reversed(HIGH_OR_IDLE["any_of"]))}
    before = shown(filters=[HIGH_OR_IDLE])
    assert lost_of(before, shown(filters=[turned])) == []
    assert lost_of(before, shown(filters=[{"all_of": [turned]}])) == []
    other = {"any_of": [where("load_band", "Low"), where("kwh", "10", "<")]}
    assert len(lost_of(before, shown(filters=[other]))) == 1
    assert len(lost_of(before, shown(filters=HIGH_OR_IDLE["any_of"]))) == 1
    # What the code placed is the code's to place again.
    placed_so = {"any_of": [b | {"defined": "busy"} for b in HIGH_OR_IDLE["any_of"]]}
    assert lost_of(shown(filters=[placed_so]), shown()) == []
    assert lost_of(shown(rows_in=[NOWHERE | {"defined": "busy"}]), shown()) == []


@pytest.mark.parametrize("month", ["8월", "August", "8月"])
def test_the_days_rows_elsewhere_are_of_are_the_period_s(month):
    def rows(when: dict, **more) -> QuerySpec:
        kept = {"table": "grid.sites", "filters": [], "period": when, **more}
        return shown(rows_in=[kept])

    assert lost_of(rows(AUG), rows(JUL), ("period", month)) == []
    assert lost_of(rows(AUG), rows(JUL)) == ["condition rows in grid.sites"]
    assert lost_of(rows(AUG), rows(AUG | {"quote": "8/2026"})) == []
    # The rows themselves, or whether there are any, are no day of theirs.
    assert len(lost_of(rows(AUG), shown(), ("period", month))) == 1
    assert len(lost_of(rows(AUG), rows(JUL, present=False), ("period", month))) == 1
    aged = shown(windows=[AGED])
    assert lost_of(aged, shown(windows=[AGED | {"end_days": 60}]), ("period", month)) == []


def test_what_an_edit_only_adds_to_is_kept_and_not_listed():
    """Sites of no meter, then only those opened in 2026: the same rows, held to more."""
    nowhere = {"table": "grid.sites", "present": False}
    before = shown(rows_in=[nowhere])
    assert lost_of(before, shown(rows_in=[nowhere | {"filters": [OPENED]}])) == []
    # Held to less, or there are some: another.
    narrower = shown(rows_in=[nowhere | {"filters": [OPENED]}])
    assert lost_of(narrower, before) == [KEPT["rows elsewhere"][1]]
    some = nowhere | {"present": True, "filters": [OPENED]}
    assert len(lost_of(before, shown(rows_in=[some]))) == 1
    more = where("load_band", "Low")
    for kind, tree in (("any_of", HIGH_OR_IDLE), ("none_of", NEITHER)):
        wider = shown(filters=[{kind: [*tree[kind], more]}])
        assert lost_of(shown(filters=[tree]), wider) == []
        assert len(lost_of(wider, shown(filters=[tree]))) == 1
    # One of several is no none of them, whatever they are.
    assert len(lost_of(shown(filters=[HIGH_OR_IDLE]), shown(filters=[NEITHER]))) == 1


def test_what_a_group_is_held_to_goes_with_the_figure_or_the_group_it_is_of():
    lost_20 = {"measure": 1, "op": ">=", "value": 20}
    before = shown(measures=[USED, LOST], compare=[lost_20])
    assert lost_of(before, shown(), ("measures", "Energy lost")) == []
    assert lost_of(before, shown()) == ["measure sum(lost)"]
    assert lost_of(before, shown(measures=[LOST, USED], compare=[lost_20 | {"measure": 0}])) == []
    changed = shown(measures=[USED, LOST], compare=[lost_20 | {"measure": 0}])
    assert lost_of(before, changed) == ["condition sum(lost) >= 20.0"]
    beside = {"measure": 1, "op": ">", "other": 0}
    before = shown(measures=[USED, LOST], compare=[beside])
    assert lost_of(before, shown(measures=[USED, LOST])) == ["condition sum(lost) beside another >"]
    first = shown(top_per_group=EACH)
    assert lost_of(first, shown(dimensions=[METER, RATED])) == ["dimension site_ref"]
    assert lost_of(first, shown(dimensions=[METER, RATED]), ("grain", "Site")) == []
    assert lost_of(first, shown(top={"n": 2})) == []
    assert lost_of(first, shown(top_per_group=EACH | {"n": 3})) == ["top 2 of each site_ref"]


def test_the_question_before_asked_over_again_is_kept_in_the_inner_one():
    before = shown(filters=[where("load_band", "High")], top={"n": 5})
    again = {
        "measures": [USED],
        "dimensions": [METER, SITE, RATED],
        "filters": [where("load_band", "High")],
        "top": {"n": 5},
    }
    of_them = [{"table": "over", "aggregation": "avg", "column": "m0", "label": "average"}]
    assert left(before, spec(over=again, measures=of_them)) == []
    # What the inner one does not hold is lost as before.
    less = spec(over=again | {"dimensions": [METER], "filters": []}, measures=of_them)
    lost = ["condition load_band = High", "dimension site_ref", "dimension spec.power.rated_w"]
    assert left(before, less) == lost


def test_a_period_is_kept_by_the_rows_counted_within():
    """ "And on average over all of them?" of an answer of August holds its days in the inner
    question: right, and read again for the period it no longer had of its own (2026-12-27)."""
    of_them = [{"table": "over", "aggregation": "avg", "column": "m0", "label": "average"}]
    again = {"measures": [USED], "dimensions": [METER, SITE, RATED]}
    plain, within = shown(period=AUG), spec(over=again | {"period": AUG}, measures=of_them)
    assert left(plain, within) == [] and left(within, within) == []
    for before in (plain, within):
        for after in (shown(), spec(over=again, measures=of_them)):
            told = [part for part in left(before, after) if part.startswith("period")]
            assert len(told) == 1 and "2026-08-01" in told[0]
        # Other days than those are not the ones it had.
        july = spec(over=again | {"period": JUL}, measures=of_them)
        assert [p.split()[0] for p in left(before, july)] == ["period"]
        assert left(before, july, ("period", "")) == []
    # One said relative to now is held as it is written.
    recent = shown(period_relative={"relative": "last_month"})
    assert left(recent, recent) == []
    assert [p.split()[0] for p in left(recent, plain)] == ["period"]
    # Of two it had, the one it left out is said.
    two = spec(over=again | {"period": AUG}, measures=of_them, period=JUL)
    [lost] = left(two, within)
    assert lost.startswith("period") and "2026-07-01" in lost


# A period its writer says it changed, and wrote as it was.


def stays(before: QuerySpec, after: QuerySpec, *parts: str) -> bool:
    return unmoved(before, after, [change(part) for part in parts], GRID)


def test_a_period_said_to_be_changed_and_written_as_it_was_is_unmoved():
    august = shown(period=AUG)
    # Whatever words quote it, and whatever else of the answer before changed.
    again = shown(period=AUG | {"quote": "7월"}, dimensions=[SITE])
    assert stays(august, again, "subject", "period")
    assert not stays(august, again) and not stays(august, again, "subject", "grain")
    # Other days, days dropped, and days where there were none.
    last_month = shown(period_relative={"relative": "last_month"})
    for after in (shown(period=JUL), last_month, shown()):
        assert not stays(august, after, "period")
    assert not stays(shown(), august, "period") and not stays(shown(), last_month, "period")
    # None before and none now: no period was changed either.
    assert stays(shown(), shown(), "period")
    # The days held by a condition, as before.
    since = shown(filters=[where("installed_on", "2026-08-01", ">=")])
    assert stays(since, since, "period") and not stays(since, shown(), "period")


LATE = where("installed_on", "2026-08-15", ">=")
SINCE = {"table": "grid.meters", "column": "installed_on"}
AGE = {"start": {"column": SINCE}, "end": {"day": "2026-08-15"}, "unit": "day"}
OTHER_DAYS = {
    "by another date": {"period": AUG | {"column": SINCE}},
    "relative to now": {"period": None, "period_relative": {"relative": "last_month"}},
    "a condition's": {"filters": [LATE]},
    "one figure's": {"measures": [USED, total("kwh", "Late use", filters=[LATE])]},
    "of rows elsewhere": {"rows_in": [{"table": "grid.sites", "period": JUL}]},
    "of rows elsewhere a month later": {
        "rows_in": [{"table": "grid.sites", "date": "opened_on", "of": SINCE}]
    },
    "from another date": {"windows": [AGED]},
    "while a row elsewhere lasts": {
        "during": {"column": SINCE, "table": "grid.sites", "start": "opened_on", "end": "opened_on"}
    },
    "to a day": {
        "measures": [USED, avg_of({"elapsed": AGE}, "Age") | {"table": "grid.meters"}],
    },
    "the period before": {"measures": [USED | {"period_shift": "previous"}]},
    "the day it opens with": {"measures": [USED | {"opening": True}]},
}


@pytest.mark.parametrize("name", OTHER_DAYS)
def test_other_days_beside_the_period_are_a_period_changed(name):
    """ "And from the 15th?", "and the month before it?": the month asked stays, with days of the
    question's beside it."""
    more = shown(**({"period": AUG} | OTHER_DAYS[name]))
    assert not stays(shown(period=AUG), more, "period")
    assert not stays(more, shown(period=AUG), "period")
    assert stays(more, more, "period")


@pytest.mark.parametrize(
    ("said", "more", "changed", "taken"),
    [
        ({"period": AUG}, {}, (), True),
        ({"period_relative": {"relative": "named", "month": 8}}, {}, (), True),
        # Other days, a date of its own, one it says it changed, or rows of another table.
        ({"period": JUL}, {}, (), False),
        ({"period": AUG | {"column": {"table": "grid.meters", "column": "kwh"}}}, {}, (), False),
        ({"period": AUG}, {}, ("period",), False),
        (
            {"period": AUG},
            {"measures": [{"table": "grid.sites", "aggregation": "count", "label": "n"}]},
            (),
            False,
        ),
    ],
)
def test_the_days_of_the_answer_before_are_by_the_date_it_counted_them_by(
    said, more, changed, taken
):
    """ "And only the busy ones in August?": the edit names no date for the days it keeps."""
    before = shown(period=AUG | {"column": SINCE})
    edit = shown(**said, **more, filters=[where("load_band", "High")])
    in_days = shown(period=said.get("period", AUG), **more, filters=edit.filters)
    listed = [SpecChange(part=part) for part in ("subject", *changed)]
    found = dated_as_before(before, edit, in_days, listed, PLACES)
    if not taken:
        assert found == edit
        return
    [kept] = [p for p in (found.period, found.period_relative) if p is not None]
    assert kept.column == before.period.column
    assert found.filters == edit.filters and left(before, found, ("subject", "all meters")) in (
        [],
        left(before, edit, ("subject", "all meters")),
    )


def test_a_period_moved_to_the_rows_counted_within_is_changed():
    """ "And on average a day in that month?": the question's days are those of its rows now."""
    asked = {"measures": [{"table": "over", "aggregation": "avg", "column": "m0", "label": "Mean"}]}
    by_day = {"measures": [USED], "dimensions": [METER]}
    within = spec(**asked, over=by_day | {"period": AUG})
    assert not stays(shown(period=AUG), within, "period")
    assert not stays(spec(**asked, over=by_day, period=AUG), within, "period")
    assert stays(within, spec(**asked, over=by_day | {"period": AUG}), "period")


def test_rows_asked_of_as_a_whole_are_not_shown_one_by_one():
    before = shown(filters=[where("load_band", "High")])
    inner = {"measures": [USED], "dimensions": [METER], "filters": [where("load_band", "High")]}
    of_them = [{"table": "over", "aggregation": "avg", "column": "m0", "label": "average"}]
    after = spec(over=inner, measures=of_them)
    lost = ["dimension site_ref", "dimension spec.power.rated_w"]
    for part in ("measures", "subject", "grain"):
        assert left(before, after, (part, "one row a meter")) == []
    for part in ("order", "period", "definition"):
        assert left(before, after, (part, "one row a meter")) == lost
    # What they showed, too, by a change of what they were.
    both = shown(measures=[USED, LOST], filters=before.filters)
    assert left(both, after, ("grain", "one row a meter")) == []
    assert left(both, after, ("order", "")) == [*lost, "measure sum(lost)"]
    # A question of one level shows its rows: what it no longer shows is said.
    assert left(before, shown(dimensions=[METER], filters=before.filters), ("measures", "")) == lost
    # And the rows asked of are still the ones shown.
    wider = spec(over=inner | {"filters": []}, measures=of_them)
    assert left(before, wider, ("measures", "")) == ["condition load_band = High"]


def _graded(limit: float, label: str = "Load") -> dict:
    over = {"compared": {"expression": {"column": by_column("kwh")}, "op": ">", "value": limit}}
    return by("", label, labels={"branches": [{"when": over, "label": "Heavy"}]})


def by_column(name: str) -> dict:
    return {"table": "grid.meters", "column": name}


def test_a_changed_definition_is_the_labels_it_gives():
    before, after = shown(dimensions=[METER, _graded(8)]), shown(dimensions=[METER, _graded(9)])
    assert left(before, after) == ["dimension Load"]
    assert left(before, after, ("definition", "Heavy: over 8")) == []
    kept = shown(dimensions=[METER, by("load_band", "Load")])
    assert left(before, kept, ("definition", "Heavy: over 8")) == []
    # Under another name it is another thing.
    for other in ([METER, _graded(9, "Grade")], [METER]):
        moved = shown(dimensions=other)
        assert left(before, moved, ("definition", "Heavy: over 8")) == ["dimension Load"]
    assert left(before, after, ("order", "Heavy: over 8")) == ["dimension Load"]


def test_a_metric_is_the_figure_it_computes():
    named = {"metric": "grid.meters.usage", "label": "Usage"}
    before, by_hand = shown(measures=[named], sort={"measure": 0}), shown(sort={"measure": 0})
    assert left(before, by_hand) == [] == left(by_hand, before)
    for one, other in ((named, USED), (USED, named)):
        again = {"measures": [other], "dimensions": [METER, SITE, RATED]}
        assert left(shown(measures=[one]), spec(over=again, measures=[LOST])) == []
    # One of some rows, or of another over it, is more than its figure.
    heavy = {"metric": "grid.meters.heavy usage", "label": "Heavy usage"}
    share = named | {"divide_by": "grid.meters.heavy usage"}
    for more in (heavy, share):
        assert len(left(shown(measures=[more]), shown())) == 1
    rate = {"metric": "grid.meters.loss rate", "label": "Loss rate"}
    assert len(left(shown(measures=[rate]), shown(measures=[LOST]))) == 1
    assert left(shown(measures=[named]), shown(measures=[total("lost", "Usage")])) != []
    # Told by its name, whatever the answer called it.
    named = heavy | {"label": "Peak"}
    for said in ("the Heavy Usage metric", "Peak"):
        assert left(shown(measures=[named]), shown(), ("definition", said)) == []
    assert len(left(shown(measures=[named]), shown(), ("definition", "Loss rate"))) == 1


def test_a_figure_a_definition_computes_is_told_by_its_word():
    d = score()
    rated = [avg_of({"definition": d.id}, "Rating"), COUNT]
    before = placed(spec(measures=rated, dimensions=BY_CUSTOMER), {d.id: d}).spec
    after = spec(measures=[COUNT], dimensions=BY_CUSTOMER)
    said = [SpecChange(part="definition"), SpecChange(part="subject", previous="risk score")]
    assert unkept(before, after, said, {d.id: d}) == []
    assert unkept(before, after, said[:1], {d.id: d}) == [f"measure avg({d.id})"]


def test_the_digits_a_figure_is_shown_with_are_not_what_it_computes():
    before, after = shown(), shown(measures=[USED | {"decimals": 2}])
    assert left(before, after) == [] == left(after, before)


def derived(of: int, other: int | None = None, op: str = "ratio", **fields) -> dict:
    made = {"op": op, "of": of, "other": other, **fields}
    return {"label": "made", "derive": {k: v for k, v in made.items() if v is not None}}


def test_a_figure_made_of_others_is_what_those_are_wherever_they_stand():
    rate = shown(measures=[LOST, USED, derived(0, 1)])
    assert left(rate, shown(measures=[USED, LOST, derived(1, 0)])) == []
    assert left(rate, shown(measures=[total("kwh", "x"), COUNT, LOST, derived(2, 0)])) == []
    # The same places, of other figures; the same figures, the other way round.
    counted = shown(measures=[LOST, COUNT, USED, derived(0, 1)])
    turned = shown(measures=[LOST, USED, derived(1, 0)])
    for other in (counted, turned):
        assert left(rate, other) == ["measure 'made'"]
    # One made of one made of others, too.
    twice = shown(measures=[LOST, USED, derived(0, 1), derived(2, op="rank", lowest=True)])
    moved = [USED, LOST, derived(1, 0), derived(2, op="rank", lowest=True)]
    assert left(twice, shown(measures=moved)) == []
    moved[2] = derived(0, 1)
    assert left(twice, shown(measures=moved)) == ["measure 'made'", "measure 'made'"]


def test_a_figure_s_groups_are_what_they_are_wherever_they_stand():
    place = derived(0, op="rank", lowest=False, within=1)
    before = shown(measures=[USED, place])
    assert left(before, shown(measures=[USED, place], dimensions=[RATED, SITE, METER])) == []
    others = [SITE, METER, RATED]
    assert left(before, shown(measures=[USED, place], dimensions=others)) == ["measure 'made'"]
    whole = [USED, total("kwh", "of the site", overall={"within": [1]})]
    before = shown(measures=whole)
    moved = [USED, total("kwh", "of the site", overall={"within": [0]})]
    assert left(before, shown(measures=moved, dimensions=others)) == []
    assert left(before, shown(measures=moved)) == ["measure sum(kwh)"]


def _status(place: int, other: int | None = None) -> dict:
    against = {"value": 10} if other is None else {"other": other}
    held = {"figure": {"measure": place, "op": ">", **against}}
    return {"label": "Status", "labels": {"branches": [{"when": held, "label": "Bad"}]}}


def test_a_label_of_the_groups_figures_is_of_what_those_are():
    before = shown(measures=[USED, LOST, _status(1)])
    assert left(before, shown(measures=[LOST, USED, _status(0)])) == []
    assert left(before, shown(measures=[LOST, USED, _status(1)])) == ["measure 'Status'"]
    before = shown(measures=[USED, LOST, _status(1, 0)])
    assert left(before, shown(measures=[LOST, USED, _status(0, 1)])) == []
    assert left(before, shown(measures=[LOST, USED, _status(1, 0)])) == ["measure 'Status'"]


def test_figures_made_of_each_other_are_compared_and_no_more():
    # Refused when it is compiled (derive.cycle), after the edit is.
    before = shown(measures=[derived(1, op="rank"), derived(0, op="rank")])
    assert left(before, before) == []
    assert left(before, shown()) == ["measure 'made'", "measure 'made'"]
    many = [derived(i + 1, i + 2) for i in range(40)]
    assert left(shown(measures=many), shown(measures=many)) == []


def test_an_order_by_what_is_no_longer_shown_is_not_said_beside_it():
    before = shown(measures=[USED, LOST], sort={"measure": 1})
    assert left(before, shown(), ("measures", "Energy lost")) == []
    assert left(before, shown()) == ["measure sum(lost)"]
    # Still shown, it is, unless the rows stand in it.
    assert left(before, shown(measures=[USED, LOST])) == ["order"]
    assert left(before, shown(measures=[LOST, USED])) == []
    before = shown(dimension_order={"dimension": 1})
    assert left(before, shown(dimensions=[METER, RATED]), ("grain", "")) == []
    assert left(before, shown()) == ["order"]


def test_an_order_given_to_rows_that_had_none_is_added():
    """A count, then the three with the most: every such follow-up was written twice, and one
    whose second writing had another part to mend was refused for it (2026-12-27)."""
    one, ranked = shown(dimensions=[]), ({"top": {"n": 3}}, {"sort": {"measure": 0}})
    for order in (*ranked, {"dimension_order": {"dimension": 0}}):
        assert left(one, shown(**order)) == left(shown(), shown(**order)) == []
    # Another order than the one it was in, or none now, is a change of it.
    before = shown(**ranked[1])
    for order in ({"sort": {"measure": 0, "lowest": True}}, {"dimension_order": {"dimension": 0}}):
        assert left(before, shown(**order)) == ["order"]
        assert left(before, shown(**order), ("order", "")) == []


def test_rows_of_no_order_asked_are_read_by_the_one_they_stand_in():
    """The plan puts them the highest first, by their periods or by their ranges: an edit that
    left out words for the order they are in anyway was read again for it (2026-12-27)."""
    month = by("installed_on", "When", time_grain="month")
    bands = by("kwh", "Use", bins=[10, 100])
    first, top = {"sort": {"measure": 0}}, {"top": {"n": 5}}
    both = [USED, LOST]
    for asked in (first, top):
        before = shown(**asked)
        assert left(before, shown(), ("limit", "")) == []
        # The best of each site, by the figure they were ranked by and by another.
        for measure, moved in ((0, []), (1, ["order"])):
            of_each = {"dimension": 1, "n": 2, "measure": measure}
            after = shown(measures=both, top_per_group=of_each)
            assert left(before, after, ("limit", "")) == moved
            # The best of each range too: by the figure, whatever the ranges' order.
            after = shown(measures=both, dimensions=[METER, bands], top_per_group=of_each)
            assert left(before, after, ("grain", ""), ("limit", "")) == moved
        # Newly by month or by ranges, in the order of those; by another figure, not.
        for days in (month, bands):
            for broken in ([days], [METER, days]):
                assert left(before, shown(dimensions=broken), ("grain", ""), ("limit", "")) == []
        assert left(before, shown(measures=[LOST, USED]), ("limit", "")) == ["order"]
    # The lowest first are not in that order, nor are the rows of one month in the months'.
    for lowest in ({"sort": {"measure": 0, "lowest": True}}, {"top": {"n": 5, "lowest": True}}):
        assert left(shown(**lowest), shown(), ("limit", "")) == ["order"]
    by_month = shown(dimensions=[month], **first)
    assert left(by_month, shown(dimensions=[month])) == ["order"]
    # The first months by a figure were shown by the month: so are all of them.
    assert left(shown(dimensions=[month], **top), shown(dimensions=[month]), ("limit", "")) == []
    # The ranges asked in their own order are in it; those asked by a figure were not.
    asked_so = shown(dimensions=[bands], dimension_order={"dimension": 0})
    assert left(asked_so, shown(dimensions=[bands])) == []
    assert left(shown(dimensions=[bands], **first), shown(dimensions=[bands])) == ["order"]
    assert left(shown(dimensions=[bands], **top), shown(dimensions=[bands]), ("limit", "")) == [
        "order"
    ]


def test_rows_of_no_order_asked_are_first_by_what_is_made_of_the_others():
    ratio = derived(0, 1)
    before = shown(measures=[USED, LOST, ratio], top={"n": 5, "measure": 2})
    assert left(before, shown(measures=[USED, LOST, ratio]), ("limit", "")) == []
    # A figure one of those is made of in its turn is not the last of them.
    last = shown(measures=[USED, LOST, ratio, derived(2, 0, op="difference")])
    assert left(before, last, ("limit", "")) == ["order"]
    # A share, or a figure along time, is of one figure: the first ranks.
    for alone in (derived(1, op="share"), derived(1, op="rank", lowest=False)):
        before = shown(measures=[USED, LOST, alone], top={"n": 5, "measure": 2})
        assert left(before, shown(measures=[USED, LOST, alone]), ("limit", "")) == ["order"]


def test_the_order_of_the_periods_is_kept_while_there_are_periods():
    month, week = (by("installed_on", "When", time_grain=grain) for grain in ("month", "week"))
    newest = shown(dimensions=[month], newest_period_first=True)
    assert left(newest, newest) == []
    assert left(newest, shown(dimensions=[month])) == ["order"]
    assert left(newest, shown(dimensions=[week]), ("grain", "")) == ["order"]
    # No longer by any period, its rows have no such order to keep.
    assert left(newest, shown(dimensions=[METER]), ("grain", "")) == []
    assert left(shown(dimensions=[month]), newest) == []


def test_a_record_is_read_leniently():
    assert edit_of(None) is None
    found = edit_of(
        {"edits_previous": True, "changed": [{"part": "period"}, "x", {"part": 3}, {"part": "?"}]}
    )
    assert found == SpecEdit(edits_previous=True, changed=[change("period"), change("?")])
    # A part named otherwise lists nothing the check reads.
    d = score()
    assert unkept(held_spec(d, period=JUL), held_spec(d), [change("?")]) != []
    assert "[edit.unkept]" in unkept_message(["top 2"])


# What the writer is shown and asked.


class Model:
    def __init__(self, *inputs):
        self.inputs = iter(inputs)
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": next(self.inputs)}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _held_snapshot(d: HeldDefinition):
    term = TermKnowledge(
        term="risk score",
        meaning=SCORE_WORDS,
        source=SOURCE,
        added_by="u",
        added_at=TODAY,
        held=d.model_dump(mode="json"),
    )
    return snapshot([RISK]).model_copy(update={"terms": [term]})


def test_the_previous_spec_is_shown_with_its_definition_as_the_reference():
    d = score()
    before = held_spec(d)
    assert before.measures[0].expression.held == d.tag()
    with following(PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)):
        shown = payload("spec")["previous_answer"]["spec"]
    assert shown["measures"][0]["expression"] == {"definition": d.id}
    assert "held" not in json.dumps(shown) and "0.6" not in json.dumps(shown)


def test_the_writer_records_its_edit_beside_the_spec_it_writes():
    d = score()
    before = held_spec(d)
    edited = by_customer({"definition": d.id}) | {
        "period": AUG,
        "edits_previous": True,
        "changed": [{"part": "period", "previous": "", "now": "2026-08"}],
    }
    model = Model(edited)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
    with following(previous):
        found, _, edit, _ = written("and in August 2026?", _held_snapshot(d), model, "m", TODAY)
    assert found.period is not None and found.measures[0].expression.definition == d.id
    assert edit == SpecEdit(edits_previous=True, changed=[SpecChange(part="period", now="2026-08")])
    tool = model.calls[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"edits_previous", "changed"} <= set(tool["properties"])
    # SQL another path wrote: edits_previous alone, as before; none before: neither.
    sql = PreviousAnswer(question="q", engine="direct", sql="SELECT 1")
    for given in (sql, None):
        model = Model(by_customer({"definition": d.id}))
        with following(given):
            to_spec("average risk score", _held_snapshot(d), model, "m", TODAY)
        tool = model.calls[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
        assert "changed" not in tool["properties"]
        assert ("edits_previous" in tool["properties"]) == (given is not None)


# On the answer path.


@dataclass
class Edits:
    """An engine writing the specs given in turn (the last again), each a follow-up's edit
    with its record."""

    specs: list[tuple[dict, list[SpecChange]]]
    name: str = "scripted"
    asked: list[SpecRequest] = field(default_factory=list)

    def author(self, request: SpecRequest) -> Authored:
        self.asked.append(request)
        given, changed = self.specs[min(len(self.asked), len(self.specs)) - 1]
        edit = SpecEdit(edits_previous=True, changed=changed)
        return Authored(QuerySpec.model_validate(given), {}, edit=edit)


def _followed(engine: Edits, d: HeldDefinition, before: QuerySpec, question: str):
    snap = _held_snapshot(d)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
    with following(previous):
        return answer(
            question,
            snap,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(snap, ROWS),
            today=TODAY,
            answered=[{"term": "risk score", "meaning": SCORE_WORDS, "asked": "formula"}],
            later=(),
            check=False,
        )


def test_an_edit_dropping_the_definition_is_sent_back_once_and_said():
    d = score()
    before = held_spec(d)
    dropped = {"answerable": True, "measures": [COUNT], "dimensions": BY_CUSTOMER}
    kept = {
        "answerable": True,
        "measures": [avg_of({"definition": d.id}), COUNT],
        "dimensions": BY_CUSTOMER,
    }
    engine = Edits([(dropped, []), (kept, [])])
    found = _followed(engine, d, before, "and how many rows each?")
    assert found.status == "answered" and len(engine.asked) == 2
    sent = str(engine.asked[1].failed[1])
    assert "[edit.unkept]" in sent and "risk score" in sent
    assert "sent_back.unkept" in [n.code for n in found.notes]
    assert found.spec.measures[0].expression.held == d.tag()


@pytest.mark.parametrize(
    ("year", "readings"),
    [
        (2026, 1),  # the days a month said without its year is: nothing was dropped
        (2025, 2),  # the same month of another year: told of, as any other days are
    ],
)
def test_a_follow_up_that_says_the_month_again_keeps_the_days_it_was_of(year, readings):
    """The answer before is kept with its days, and a question that says "in July" again is
    written of July: told that it had dropped 1 to 31 July, it was written once more, 12 s, the
    same (2026-12-31: 4 of the 17 follow-ups of the business questions told of a part)."""
    d = score()
    days = {"start": f"{year}-07-01", "end": f"{year}-07-31"}
    july = {
        "answerable": True,
        "measures": [avg_of({"definition": d.id}), COUNT],
        "dimensions": BY_CUSTOMER,
        "period_relative": {"relative": "named", "month": 7},
    }
    engine = Edits([(july, [])])
    found = _followed(engine, d, held_spec(d, period=days), "and how many rows each in July?")
    assert found.status == "answered" and len(engine.asked) == readings
    if readings > 1:
        assert "period {" in str(engine.asked[1].failed[1])
    assert ("sent_back.unkept" in [n.code for n in found.notes]) == (readings > 1)


def test_a_follow_up_asking_back_is_asked_on_its_first_reading_never_held_as_an_edit():
    # A question back keeps no part of the spec before it: it asks. Read as an edit
    # dropping every part, it was sent back to keep them and never asked (BIRD-Interact
    # 2026-12-06/07: 15 follow-ups over five full runs ended "records.source_required").
    d = score()
    asking = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "term": "CSR",
            "question": "How is CSR calculated?",
            "reads_as": "computed",
        },
    }
    engine = Edits([(asking, [])])
    found = _followed(engine, d, held_spec(d), "and their CSR?")
    assert found.status == "needs_clarification" and len(engine.asked) == 1
    assert found.clarification is not None and found.clarification.term == "CSR"
    assert "sent_back.unkept" not in [n.code for n in found.notes]


def test_an_edit_keeping_the_definition_is_answered_on_the_first_reading():
    d = score()
    kept = {
        "answerable": True,
        "measures": [avg_of({"definition": d.id}), COUNT],
        "dimensions": BY_CUSTOMER,
    }
    engine = Edits([(kept, [])])
    found = _followed(engine, d, held_spec(d), "and how many rows each?")
    assert found.status == "answered" and len(engine.asked) == 1
    assert "sent_back.unkept" not in [n.code for n in found.notes]


# A definition redefined since the answer before.

REDEFINED = "risk score = 0.4 x behaviour + 0.6 x relation"


def test_a_definition_redefined_since_the_answer_before_is_named():
    old, new = score(), score(REDEFINED, SWAPPED)
    assert old.id == new.id and old.digest() != new.digest()
    before, now = held_spec(old), held_spec(new)
    assert redefined(before, now, {new.id: new}) == ["risk score"]
    assert redefined(before, held_spec(old), {old.id: old}) == []
    # Not referred to any more: nothing it applies is redefined.
    assert redefined(before, spec(measures=[COUNT]), {new.id: new}) == []
    assert unkept(before, now, []) == []


def test_a_follow_up_applying_a_redefined_definition_says_so():
    old, new = score(), score(REDEFINED, SWAPPED)
    kept = {
        "answerable": True,
        "measures": [avg_of({"definition": new.id})],
        "dimensions": BY_CUSTOMER,
    }
    snap = _held_snapshot(new)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=held_spec(old))
    with following(previous):
        found = answer(
            "and again, as I just defined it",
            snap,
            client=NoModel(),
            model_id="m",
            engine=Edits([(kept, [])]),
            run_sql=on_duck(snap, ROWS),
            today=TODAY,
            answered=[{"term": "risk score", "meaning": REDEFINED, "asked": "formula"}],
            later=(),
            check=False,
        )
    assert found.status == "answered"
    assert [n.params for n in found.notes if n.code == "held.changed"] == [{"term": "risk score"}]
    assert found.spec.measures[0].expression.held == new.tag()
