"""A follow-up's edit of the QuerySpec shown before it, typed (spec_edit.py): the writer's
record of what it removes or replaces, the spec held to the rest of it by structure, sent
back once and said; the previous spec shown with its held definitions as references.
Scripted engines, no model."""

import json
from dataclasses import dataclass, field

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
    edit_of,
    redefined,
    unkept,
    unkept_message,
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
        found, _, edit = written("and in August 2026?", _held_snapshot(d), model, "m", TODAY)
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
