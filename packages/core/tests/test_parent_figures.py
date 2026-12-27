"""An average of a parent table's columns read over its child's rows is refused unless each
group is one child row, or one parent row beside a breakdown of the child's own
(query/parent_figures.py): told to the model's retry, and read so again, handed to a later
path. BIRD-Interact s2 (2026-12-07): the conditions of each observatory averaged over its
signals' rows (observatories with no signal left out), the win rate of traders averaged over
their behaviour rows (a trader weighed by its rows): of 422 QuerySpec answers of 10 runs
replayed on their knowledge, the 14 read so were all wrong, none of the 200 right ones."""

import sys
from datetime import date
from itertools import product
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import JoinKnowledge, SameRows
from core.query.answer import answer
from core.query.parent_figures import CODE, parent_over_child
from core.query.plan import compile_plan
from core.query.plan.same_rows import reads
from core.query.refusals import to_person
from core.query.spec import QuerySpec, Repeats

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import TODAY, column, join, snapshot, table

OBSERVATORIES = table(
    "dw.observatories",
    [
        column("station", "string", "identifier"),
        column("region", "string", "attribute"),
        column("glare", "double", "measure"),
        column("haze", "double", "measure"),
    ],
    role="dimension",
    label="observatories",
    key_columns=["station"],
    key_verified=True,
)
SIGNALS = table(
    "dw.signals",
    [
        column("signal_id", "string", "identifier"),
        column("station", "string", "identifier"),
        column("band", "string", "attribute"),
        column("power", "double", "measure"),
    ],
    label="signals",
    key_columns=["signal_id"],
    key_verified=True,
)
TO_STATION = join("dw.signals", "dw.observatories", ["station", "station"])
KNOWN = snapshot([SIGNALS, OBSERVATORIES], [TO_STATION])
VIA = [TO_STATION.id]


def _of(table_id: str, name: str, via=()) -> dict:
    return {"column": {"table": table_id, "column": name, "via": list(via)}}


# The observatory's interference, its own columns only: glare * haze.
INTERFERENCE = {
    "op": "*",
    "left": _of(OBSERVATORIES.id, "glare", VIA),
    "right": _of(OBSERVATORIES.id, "haze", VIA),
}


def _by(table_id: str, name: str, via=()) -> dict:
    return {"table": table_id, "column": name, "via": list(via), "label": name}


def _spec(dimensions=(), aggregation="avg", expression=INTERFERENCE, **more) -> QuerySpec:
    figure = {
        "table": SIGNALS.id,
        "aggregation": aggregation,
        "expression": expression,
        "label": "interference",
    }
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [figure], "dimensions": list(dimensions), **more}
    )


def _refused(spec: QuerySpec, known=KNOWN):
    plan = compile_plan(known, spec, today_is=TODAY)
    assert plan.bound is not None
    return parent_over_child(plan.bound)


def test_an_average_of_the_parent_s_columns_over_the_child_s_rows_is_refused():
    station = _by(OBSERVATORIES.id, "station", VIA)
    # Each observatory a group: those with no signal left out.
    assert _refused(_spec([station])) == (
        CODE,
        {
            "measure": "interference",
            "parent": "observatories",
            "parent_id": "dw.observatories",
            "table": "signals",
            "table_id": "dw.signals",
        },
    )
    # Its key as the child writes it: the same groups.
    assert _refused(_spec([_by(SIGNALS.id, "station")])) is not None
    # Several observatories a group, or none named: each weighed by its signals.
    assert _refused(_spec([_by(OBSERVATORIES.id, "region", VIA)])) is not None
    assert _refused(_spec([_by(SIGNALS.id, "band")])) is not None
    assert _refused(_spec()) is not None


@pytest.mark.parametrize("figure", ["median", "var_pop", "var_samp", "stddev_pop", "stddev_samp"])
def test_a_middle_and_a_spread_of_the_parent_s_columns_are_refused_as_an_average_is(figure):
    station, band = _by(OBSERVATORIES.id, "station", VIA), _by(SIGNALS.id, "band")
    for asked in ([], [station], [_by(OBSERVATORIES.id, "region", VIA)], [band]):
        assert _refused(_spec(asked, aggregation=figure)) == _refused(_spec(asked)) is not None
    # One signal a group, one observatory beside the signals' own breakdown: its value.
    assert _refused(_spec([_by(SIGNALS.id, "signal_id")], aggregation=figure)) is None
    assert _refused(_spec([station, band], aggregation=figure)) is None
    # Of the signals' own number, and of theirs beside the observatory's.
    own = _of(SIGNALS.id, "power")
    times_power = {"op": "*", "left": _of(OBSERVATORIES.id, "glare", VIA), "right": own}
    assert _refused(_spec(aggregation=figure, expression=own)) is None
    assert _refused(_spec(aggregation=figure, expression=times_power)) is None


@pytest.mark.parametrize("figure", ["sum", "min", "max"])
def test_a_value_read_twice_is_kept_where_twice_is_asked_or_changes_nothing(figure):
    assert _refused(_spec(aggregation=figure)) is None


def test_one_child_row_or_one_parent_beside_the_child_s_own_breakdown_is_its_value():
    band = _by(SIGNALS.id, "band")
    assert _refused(_spec([_by(SIGNALS.id, "signal_id")])) is None
    assert _refused(_spec([_by(OBSERVATORIES.id, "station", VIA), band])) is None
    assert _refused(_spec([_by(SIGNALS.id, "station"), band])) is None


def test_a_sum_a_figure_of_the_child_s_own_and_a_one_to_one_parent_are_kept():
    region = _by(OBSERVATORIES.id, "region", VIA)
    assert _refused(_spec([region], aggregation="sum")) is None
    own = _of(SIGNALS.id, "power")
    assert _refused(_spec([region], expression=own)) is None
    # A figure reading the child's row beside its parent's: each signal its own.
    by_band = {
        "case": {
            "branches": [
                {
                    "when": {"table": SIGNALS.id, "column": "band", "op": "=", "value": "x"},
                    "then": _of(OBSERVATORIES.id, "glare", VIA),
                }
            ]
        }
    }
    assert _refused(_spec([region], expression=by_band)) is None
    times_power = {"op": "*", "left": _of(OBSERVATORIES.id, "glare", VIA), "right": own}
    assert _refused(_spec([region], expression=times_power)) is None
    one = JoinKnowledge.model_validate(TO_STATION.model_dump() | {"cardinality": "1:1"})
    assert _refused(_spec([region]), snapshot([SIGNALS, OBSERVATORIES], [one])) is None


def test_how_long_it_is_between_a_parent_s_own_moments_is_its_own():
    """How long each observatory took to build, averaged over its signals' rows, weighs one by
    its signals; the time from its opening to each signal's own is the signal's."""
    times = {name: column(name, "date", "time") for name in ("begun", "opened", "seen")}
    built = OBSERVATORIES.model_copy(
        update={"columns": [*OBSERVATORIES.columns, times["begun"], times["opened"]]}
    )
    seen = SIGNALS.model_copy(update={"columns": [*SIGNALS.columns, times["seen"]]})
    known = snapshot([seen, built], [TO_STATION])
    begun, opened = (_of(OBSERVATORIES.id, name, VIA) for name in ("begun", "opened"))
    latest = {"latest_of": [opened, _of(SIGNALS.id, "seen")]}
    region = _by(OBSERVATORIES.id, "region", VIA)
    for end, refused in ((opened, True), (_of(SIGNALS.id, "seen"), False), (latest, False)):
        took = {"elapsed": {"start": begun, "end": end, "unit": "day"}}
        for expression in (took, {"op": "/", "left": took, "right": {"number": 7}}):
            read = _refused(_spec([region], expression=expression), known)
            assert (read is not None) == refused, end


RELAY = join("dw.signals", "dw.observatories", ["relay", "station"]).model_copy(
    update={"id": "relay"}
)


def _relayed(*joins):
    """Each signal names the observatory it was relayed by too, so far the one it is of."""
    signals = SIGNALS.model_copy(
        update={"columns": [*SIGNALS.columns, column("relay", "string", "identifier")]}
    )
    known = snapshot([signals, OBSERVATORIES], joins)
    fact = SameRows(
        table=SIGNALS.id, other_table=OBSERVATORIES.id, paths=[[j.id] for j in joins],
        read=[reads([j]) for j in joins], rows=60, met=60,
    )  # fmt: skip
    return known.model_copy(update={"same_rows": [fact] if len(joins) > 1 else []})


@pytest.mark.parametrize("shown", [["station"], ["region"], ["station", "band"], ["band"]])
def test_relationships_that_are_one_are_one_parent_s_whichever_a_reference_names(shown):
    """The average is refused, or kept, as over the one relationship alone, whether the
    figure's columns and the breakdown name it or leave it unnamed."""
    told, alone = _relayed(TO_STATION, RELAY), _relayed(TO_STATION)
    for figure, beside in product(([], VIA), repeat=2):
        for one, other in ((figure, figure), (figure, beside)):
            times = {
                "op": "*",
                "left": _of(OBSERVATORIES.id, "glare", one),
                "right": _of(OBSERVATORIES.id, "haze", other),
            }
            dimensions = [
                _by(SIGNALS.id, name) if name == "band" else _by(OBSERVATORIES.id, name, beside)
                for name in shown
            ]
            spec = _spec(dimensions, expression=times)
            assert _refused(spec, told) == _refused(spec, alone), (shown, one, other, beside)


def test_a_figure_and_a_breakdown_that_name_two_roles_are_of_two_parents():
    told = _relayed(TO_STATION, RELAY)
    beside = _by(OBSERVATORIES.id, "station", ["relay"])
    # One observatory a group and another's own column: it is no breakdown of the first.
    assert _refused(_spec([beside]), told) is not None
    both = _spec([_by(OBSERVATORIES.id, "station", VIA), beside])
    assert _refused(both, told) is None
    # Named by neither, it is of the one the other names: each observatory a group.
    alike = _spec([_by(OBSERVATORIES.id, "station", VIA), _by(OBSERVATORIES.id, "region")])
    assert _refused(alike, told) is not None


def test_a_parent_s_number_brought_to_a_unit_is_still_the_parent_s():
    region = _by(OBSERVATORIES.id, "region", VIA)
    glare = _of(OBSERVATORIES.id, "glare", VIA)
    for of, refused in (
        (INTERFERENCE, True),
        ({"op": "*", "left": glare, "right": _of(SIGNALS.id, "power")}, False),
    ):
        cut = {"rounded": {"of": of, "way": "down"}}
        for expression in (cut, {"op": "+", "left": cut, "right": {"number": 1}}):
            assert (_refused(_spec([region], expression=expression)) is not None) == refused


def test_an_average_a_person_said_how_to_weigh_is_kept_as_they_said():
    """Each signal counts its observatory once more, as decided (measure.repeats): it is no
    slip of the reading, which the refusal would have it read again."""
    region = _by(OBSERVATORIES.id, "region", VIA)
    spec = _spec([region])
    spec.measures[0].repeats = Repeats(subject="observatory", count="each")
    assert _refused(spec) is None
    spec.measures[0].repeats = None
    assert _refused(spec) is not None


# The parent's own rows averaged, the child's counted beside them on the breakdown.
AVERAGED_OWN = {
    "answerable": True,
    "measures": [
        {
            "table": OBSERVATORIES.id,
            "aggregation": "avg",
            "expression": {
                "op": "*",
                "left": _of(OBSERVATORIES.id, "glare"),
                "right": _of(OBSERVATORIES.id, "haze"),
            },
            "label": "interference",
        },
        {"table": SIGNALS.id, "aggregation": "count", "label": "signals"},
    ],
    "dimensions": [_by(OBSERVATORIES.id, "station")],
}


def test_the_parent_s_own_rows_averaged_beside_a_count_of_the_child_s_are_kept():
    assert _refused(QuerySpec.model_validate(AVERAGED_OWN)) is None


class _Readings(FakeModel):
    """Each call answers the next spec (the last again after that)."""

    def __init__(self, *specs):
        super().__init__(specs[0])
        self.specs = list(specs)

    def converse(self, **request):
        self.spec = self.specs.pop(0) if len(self.specs) > 1 else self.specs[0]
        return super().converse(**request)


def _asked(model):
    return answer(
        "Average interference of each observatory?", KNOWN, client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["d0", "m0", "m1"], [["s1", "0.5", "3"]], 0),
        today=date(2026, 12, 7),
    )  # fmt: skip


OVER_SIGNALS = _spec([_by(OBSERVATORIES.id, "station", VIA)]).model_dump(mode="json")


def test_the_reading_is_told_why_and_a_reading_of_the_parent_s_own_rows_answers():
    model = _Readings(OVER_SIGNALS, AVERAGED_OWN)
    found = _asked(model)
    assert found.status == "answered"
    assert len(model.calls) == 2
    told = str(model.calls[1]["messages"])
    assert CODE in told and "dw.observatories" in told


def test_read_so_again_the_question_goes_to_a_later_path_coded_by_the_refusal():
    model = _Readings(OVER_SIGNALS)
    found = _asked(model)
    assert len(model.calls) == 2
    assert found.status != "answered" and found.sql == ""
    assert found.refusal is not None and found.refusal.code == CODE
    [fell] = found.fallthrough
    assert fell.code == CODE
    said = to_person(CODE, found.refusal.params, "en")
    assert said is not None and said.startswith("interference: calculating with observatories'")
