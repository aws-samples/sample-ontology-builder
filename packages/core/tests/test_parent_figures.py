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
from types import SimpleNamespace

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import JoinKnowledge, SameRows
from core.query import parent_figures
from core.query.answer import answer
from core.query.parent_figures import CODE, parent_over_child
from core.query.plan import compile_plan
from core.query.plan.same_rows import reads
from core.query.refusals import to_person
from core.query.spec import QuerySpec, Repeats

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import TODAY, _ran, column, join, loaded, snapshot, table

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


HOW_OFTEN = ("metric", "weighed", "window", "gap", "between", "by", "divided_by")


@pytest.mark.parametrize("said", HOW_OFTEN)
def test_a_figure_that_says_how_often_a_row_counts_is_not_plainly_of_its_rows(said):
    nothing = dict.fromkeys(HOW_OFTEN)
    assert parent_figures._plainly(SimpleNamespace(**nothing))
    assert not parent_figures._plainly(SimpleNamespace(**nothing | {said: "so"}))


def test_an_inner_figure_that_says_how_often_a_row_counts_is_no_child_row_s_own(monkeypatch):
    assert _refused(_in_two([_each()])) is not None
    monkeypatch.setattr(parent_figures, "_plainly", lambda measure: measure.agg != "max")
    assert _refused(_in_two([_each()])) is None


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


TAGS = table(
    "dw.tags",
    [column("tag_id", "string", "identifier"), column("signal_id", "string", "identifier")],
    key_columns=["tag_id"],
    key_verified=True,
)
TAGGED = snapshot(
    [SIGNALS, OBSERVATORIES, TAGS],
    [TO_STATION, join("dw.tags", "dw.signals", ["signal_id", "signal_id"])],
)


def test_which_rows_count_and_of_which_group_asks_nothing_of_how_often_a_parent_does():
    """The observatories' interference over the signals with a tag, and over every signal beside
    each group's own, weigh an observatory by its signals as the plain average does."""
    with_a_tag = {"rows_in": [{"table": TAGS.id, "present": True}]}
    count = {"table": SIGNALS.id, "aggregation": "count", "label": "signals"}
    signal, station = _by(SIGNALS.id, "signal_id"), _by(OBSERVATORIES.id, "station", VIA)

    def said(*by: dict, **more) -> tuple | None:
        figure = {"table": SIGNALS.id, "aggregation": "avg", "expression": INTERFERENCE}
        measures = [count, {**figure, "label": "interference", **more}]
        asked = {"answerable": True, "measures": measures, "dimensions": [*by]}
        return _refused(QuerySpec.model_validate(asked), TAGGED)

    assert said(**with_a_tag) and said(_by(SIGNALS.id, "band"), **with_a_tag)
    assert said(signal, **with_a_tag) is None
    # Of the whole it is no group's own: beside each signal too, unless each signal is the whole.
    assert said(signal, overall={"within": []})
    assert said(signal, station, overall={"within": [1]})
    assert said(signal, station, overall={"within": [0]}) is None
    # Made of each signal first it is the same average, and an inner figure of the whole is none.
    assert _refused(_in_two([_each(**with_a_tag)]), TAGGED)
    assert _refused(_in_two([_each()], ("d0",))) is None
    assert _refused(_in_two([_each()], ("d0",), asked={"overall": {"within": []}}))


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
        log = {"applied": {"name": "ln", "of": of}}
        by = {"applied": {"name": "power", "of": {"number": 2}, "by": of}}
        for expression in (cut, log, by, {"op": "+", "left": cut, "right": {"number": 1}}):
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


def _in_two(inner, outer=(), *, by=("signal_id",), of="m0", figure="avg", **more) -> QuerySpec:
    """The figure `inner` of each group of `by`, and `figure` of those: `more` is the inner
    question's, but for `keep` and `asked`, the outer one's conditions and figure's own."""
    keep, asked = more.pop("keep", []), more.pop("asked", {})
    shown = [
        d if isinstance(d, dict) else _by(SIGNALS.id if d != "region" else OBSERVATORIES.id, d)
        for d in by
    ]
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {"measures": inner, "dimensions": shown, **more},
            "measures": [
                {"table": "over", "aggregation": figure, "label": "interference"}
                | ({"column": of} if isinstance(of, str) else {"expression": of})
                | asked
            ],
            "dimensions": [
                d if isinstance(d, dict) else {"table": "over", "column": d, "label": d}
                for d in outer
            ],
            "filters": keep,
        }
    )


def _each(expression=INTERFERENCE, aggregation="max", **more) -> dict:
    said = {"table": SIGNALS.id, "aggregation": aggregation, "label": "of each"}
    return said | {"expression": expression} | more


ONCE_A_SIGNAL = {
    "measure": "interference",
    "parent": "observatories",
    "parent_id": "dw.observatories",
    "table": "signals",
    "table_id": "dw.signals",
}


def test_the_parent_s_value_of_each_child_row_averaged_outside_is_the_same_average():
    """Refused as an average over the rows, a writer took the largest of each row's one value and
    averaged those (2026-12-27): the same figure, a trader weighed by its rows once more."""
    assert _refused(_in_two([_each()])) == (CODE, ONCE_A_SIGNAL)
    # Whatever the inner figure makes of a group of one row, and whatever is asked outside of
    # every value.
    for one in ("sum", "avg", "min", "median"):
        assert _refused(_in_two([_each(aggregation=one)])) is not None, one
    for every in ("median", "stddev_pop", "var_samp"):
        assert _refused(_in_two([_each()], figure=every)) is not None, every
    # Broken down outside by what the rows are, by labels of them, or by their parents alone.
    for by in ("band", "station", "region", _labelled(_is(SIGNALS.id, "band", "x"))):
        assert _refused(_in_two([_each()], ["d1"], by=("signal_id", by))) is not None, by
    # The value may be the breakdown's beside the key, or a figure of two of the parent's.
    glare = _by(OBSERVATORIES.id, "glare", VIA)
    assert _refused(_in_two([_each()], by=("signal_id", glare), of="d1")) is not None
    two = [_each(_of(OBSERVATORIES.id, name, VIA)) for name in ("glare", "haze")]
    ratio = {"op": "/", "left": _of("over", "m0"), "right": _of("over", "m1")}
    assert _refused(_in_two(two, of=ratio)) is not None
    made = {"label": "ratio", "derive": {"op": "ratio", "of": 0, "other": 1}}
    assert _refused(_in_two([*two, made], of="m2")) is not None


def _labelled(*when, table_id=SIGNALS.id, label="kind") -> dict:
    """A breakdown by whether a row meets every one of `when`."""
    [first, *more] = when
    met = {"all_of": list(when)} if more else first
    branches = [{"when": met, "label": "x"}]
    labels = {"branches": branches, "otherwise": "other"}
    return {"table": table_id, "column": "", "label": label, "labels": labels}


def _is(table_id: str, name: str, value: str, via=()) -> dict:
    return {"table": table_id, "column": name, "op": "=", "value": value, "via": list(via)}


def test_a_row_of_the_child_is_told_by_its_key_as_it_is():
    # Whether it is signal a is no signal, outside or inside.
    is_a = _labelled(_is("over", "d0", "a"), table_id="over")
    assert _refused(_in_two([_each()], [is_a])) is not None
    assert _refused(_in_two([_each()], by=(_labelled(_is(SIGNALS.id, "signal_id", "a")),))) is None
    # Nor is the parent's own column of that name (the signal an observatory opened with).
    opened = OBSERVATORIES.model_copy(
        update={"columns": [*OBSERVATORIES.columns, column("signal_id", "string", "attribute")]}
    )
    by = (_by(OBSERVATORIES.id, "signal_id", VIA),)
    assert _refused(_in_two([_each()], by=by), snapshot([SIGNALS, opened], [TO_STATION])) is None


def test_what_says_something_of_the_child_row_beside_the_parent_s_value_is_its_own():
    # A label its band has a say in, read by the case that makes the outer number.
    north = _is(OBSERVATORIES.id, "region", "n", VIA)
    kind = _labelled(north, _is(SIGNALS.id, "band", "x"))
    case = {"when": _is("over", "d1", "x"), "then": _of("over", "m0")}
    only_x = {"case": {"branches": [case]}}
    assert _refused(_in_two([_each()], by=("signal_id", kind), of=only_x)) is None
    region = _by(OBSERVATORIES.id, "region", VIA)
    only_n = {"case": {"branches": [case | {"when": _is("over", "d1", "n")}]}}
    assert _refused(_in_two([_each()], by=("signal_id", region), of=only_n)) is not None
    # How many of its rows a condition keeps, beside the value; the value itself so kept is the
    # observatory's.
    of_x = {"filters": [_is(SIGNALS.id, "band", "x")]}
    counted = {"table": SIGNALS.id, "aggregation": "count", "label": "of band x"} | of_x
    times = {"op": "*", "left": _of("over", "m0"), "right": _of("over", "m1")}
    assert _refused(_in_two([_each(), counted], of=times)) is None
    assert _refused(_in_two([_each(**of_x)])) is not None
    # So is how often it was read, of another table.
    readings = table(
        "dw.readings",
        [column("reading_id", "string", "identifier"), column("signal_id", "string", "identifier")],
        label="readings",
        key_columns=["reading_id"],
        key_verified=True,
    )
    to_signal = join("dw.readings", "dw.signals", ["signal_id", "signal_id"])
    known = snapshot([SIGNALS, OBSERVATORIES, readings], [TO_STATION, to_signal])
    often = {"table": "dw.readings", "aggregation": "count", "label": "readings"}
    assert _refused(_in_two([_each(), often], of=times), known) is None
    assert _refused(_in_two([_each(), often]), known) is not None
    # Whether it was says which signals count, and nothing of how often an observatory does.
    was_read = {"rows_in": [{"table": "dw.readings", "within": "ever"}]}
    assert _refused(_in_two([_each(**was_read)]), known) is not None


def test_a_child_row_s_own_value_and_one_of_each_parent_are_averaged_in_two_steps():
    own = _of(SIGNALS.id, "power")
    # Each group one observatory, or one of each band of it: no row of a signal.
    assert _refused(_in_two([_each()], by=("station",))) is None
    assert _refused(_in_two([_each()], ["d1"], by=("station", "band"))) is None
    # One signal a group outside as well, or one observatory beside the signals' own breakdown.
    assert _refused(_in_two([_each()], ["d0"])) is None
    assert _refused(_in_two([_each()], ["d1", "d2"], by=("signal_id", "station", "band"))) is None
    # The signal's own number, alone or beside its observatory's.
    assert _refused(_in_two([_each(own)])) is None
    product = {"op": "*", "left": _of(OBSERVATORIES.id, "glare", VIA), "right": own}
    assert _refused(_in_two([_each(product)])) is None
    times = {"op": "*", "left": _of("over", "m0"), "right": _of("over", "m1")}
    assert _refused(_in_two([_each(), _each(own)], of=times)) is None
    # A total outside, and the largest, as over the rows themselves.
    for figure in ("sum", "min", "max"):
        assert _refused(_in_two([_each()], figure=figure)) is None, figure


def test_the_rows_an_inner_question_keeps_by_their_place_may_leave_one_of_each_parent():
    power = _each(_of(SIGNALS.id, "power"))
    place = {"label": "place", "derive": {"op": "rank", "of": 1, "within": 1, "lowest": False}}
    inner, by = [_each(), power, place], ("signal_id", "station")
    first = {"table": "over", "column": "m2", "op": "=", "value": "1"}
    assert _refused(_in_two(inner, by=by, keep=[first])) is None
    assert _refused(_in_two(inner, by=by, asked={"filters": [first]})) is None
    assert _refused(_in_two(inner, by=by, compare=[{"measure": 2, "op": "=", "value": 1}])) is None
    assert _refused(_in_two(inner, by=by, top={"n": 5})) is None
    # Kept by none of them, the place asks nothing of the average.
    assert _refused(_in_two(inner, by=by)) is not None
    dear = {"table": "over", "column": "m1", "op": ">", "value": "3"}
    assert _refused(_in_two(inner, by=by, keep=[dear])) is not None


def test_the_parents_with_such_a_child_row_and_the_others_are_the_parent_s_own_rows():
    """How the refusal says to write it: each observatory once, its own value beside how many of
    its signals are such, and the groups by that number."""
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "measures": [
                    AVERAGED_OWN["measures"][0] | {"aggregation": "max"},
                    {
                        "table": SIGNALS.id,
                        "aggregation": "count",
                        "label": "strong",
                        "filters": [
                            {"table": SIGNALS.id, "column": "power", "op": ">", "value": "5"}
                        ],
                    },
                ],
                "dimensions": [_by(OBSERVATORIES.id, "station")],
            },
            "measures": [
                {"table": "over", "column": "m0", "aggregation": "avg", "label": "interference"}
            ],
            "dimensions": [
                {
                    "table": "over",
                    "column": "",
                    "label": "strong",
                    "labels": {
                        "branches": [
                            {
                                "when": {"table": "over", "column": "m1", "op": ">", "value": "0"},
                                "label": "yes",
                            }
                        ],
                        "otherwise": "no",
                    },
                }
            ],
        }
    )
    assert _refused(spec) is None
    rows = {
        OBSERVATORIES.id: [("s1", "n", 1, 10), ("s2", "n", 2, 10), ("s3", "s", 6, 10)],
        SIGNALS.id: [("a", "s1", "x", 9), ("b", "s1", "x", 8), ("c", "s1", "y", 1),
                     ("d", "s2", "x", 2), ("e", "s2", "y", 3)],
    }  # fmt: skip
    # s1 alone has a strong signal; s2 has none of them, and s3 no signal at all.
    answered = _ran(loaded(KNOWN, rows), compile_plan(KNOWN, spec, today_is=TODAY).sql)
    assert sorted(answered) == [("no", 40.0), ("yes", 10.0)]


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
