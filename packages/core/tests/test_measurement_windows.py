"""A number in a measured, scoped column name is distinct from a user's numeric constraint."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge
from core.query.answer import answer
from core.query.firewall import DataScope, visible
from core.query.spec import Condition, ConditionTree, Dimension, Measure, QuerySpec, RelativePeriod
from core.query.told_parts import spec_unheld, told_with

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, on_duck, snapshot, table

SITE = "dw.sensor"
FIELD = column(
    "osc24h",
    "double",
    "measure",
    label="Temperature variation 24h",
    synonyms=["24h temperature variation"],
    description="Temperature variation over 24 hours.",
)
WORD = "24-hour temperature variation"
VIEW = snapshot(
    [
        table(
            SITE,
            [column("id", "string", "identifier"), FIELD, column("pressure", "double", "measure")],
        )
    ]
)


def spec(field="osc24h", site=SITE, **extra):
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=site, column=field, aggregation="avg", label="Reading")],
        **extra,
    )


def missing(words, written=None, knowledge=VIEW):
    with told_with([{"term": "readings", "meaning": words}]):
        return [m.missing for m in spec_unheld(knowledge, written or spec())]


def test_a_named_measurement_window_needs_both_the_read_column_and_its_catalog_evidence():
    assert missing("Use the 24-hour temperature variation.") == []
    assert missing("Use the 24h temperature variation.") == []
    assert missing("Use the 24-hour temperature variation.", spec("pressure")) == ["24"]
    assert missing("Use the 24-day temperature variation.") == ["24"]
    assert missing("Use a 24-hour signal count.") == ["24"]
    # A comment containing the physical SQL field does not count as a read.
    assert missing(
        "Use the 24-hour temperature variation.",
        spec("pressure", reason="SELECT osc24h FROM dw.sensor"),
    ) == ["24"]
    denied = visible(VIEW, DataScope(denied_columns=frozenset({f"{SITE}.osc24h"})))
    assert missing("Take the 24-hour temperature variation.", knowledge=denied) == ["24"]


def test_the_same_number_outside_the_complete_name_is_still_due():
    for words in (
        "Use 24-hour temperature variation above 24.",
        "Use the 24-hour temperature variation for the past 24 hours.",
        "Read the 24-hour temperature variation and use 24 as the minimum.",
        "For the last 24h, use the 24-hour temperature variation.",
    ):
        assert missing(words) == ["24"]
    assert missing("Use 24-hour temperature variation above 24.", spec(top={"n": 24})) == ["24"]
    assert missing(
        "Use 24-hour temperature variation for the last 24 hours.", spec(top={"n": 24})
    ) == ["24"]

    gate = Condition(table=SITE, column="osc24h", op=">", value="24")
    assert missing("Use 24-hour temperature variation above 24.", spec(filters=[gate])) == []
    assert missing(
        "Use 24-hour temperature variation above 24.",
        spec(filters=[gate.model_copy(update={"value": "25"})]),
    ) == ["24"]


MEAN = MetricKnowledge(
    id=f"{SITE}.variation",
    name="variation",
    label="Average variation",
    table=SITE,
    aggregation="avg",
    target_column=FIELD.name,
    time_column=None,
)


def test_a_published_average_reads_its_measured_column_on_the_first_writer_response():
    view = snapshot(VIEW.tables, metrics=[MEAN])
    named = QuerySpec(answerable=True, measures=[Measure(metric=MEAN.id, label=MEAN.label)])
    model = FakeModel(named.model_dump(mode="json", exclude_defaults=True))
    got = answer(
        "What is the average temperature variation?",
        view,
        client=model,
        model_id="test",
        today=date(2026, 12, 1),
        response_language="en",
        run_sql=on_duck(view, {SITE: [("A", 12, 3), ("B", 22, 7)]}),
        answered=[{"term": "variation", "meaning": f"Use the {WORD}."}],
    )
    assert (got.status, got.engine, got.rows) == ("answered", "queryspec", [["17.0"]])
    assert len(model.calls) == 1
    assert missing(f"Use the {WORD} above 24.", named, view) == ["24"]
    denied = visible(view, DataScope(denied_columns=frozenset({f"{SITE}.{FIELD.name}"})))
    assert missing(f"Use the {WORD}.", named, denied) == ["24"]


@pytest.mark.parametrize(
    "update",
    [
        {"target_column": "pressure"},
        {"table": "dw.other"},
        {"target_column": None},
        {"divide_by": "dw.sensor.other"},
        {"status": "invalid"},
        {"unverified": "interrupted"},
        {"aggregation": "count_distinct"},
        {"filters": [Filter(column="pressure", op=">", value="0")]},
    ],
)
def test_another_or_unverified_computation_cannot_vouch_for_a_measurement_name(update):
    named = QuerySpec(answerable=True, measures=[Measure(metric=MEAN.id, label=MEAN.label)])
    view = snapshot(VIEW.tables, metrics=[MEAN.model_copy(update=update)])
    assert missing(f"Use the {WORD}.", named, view) == ["24"]


def test_duration_after_a_measurement_name_must_bind_to_the_observed_column_threshold():
    reply = "Temperature variation over 24 hours is more than 3."
    gate = Condition(table=SITE, column=FIELD.name, op=">", value="3")
    assert missing(reply, spec(filters=[gate])) == []
    other_gate = Condition(table=SITE, column="pressure", op="<", value="8")
    assert missing(reply, spec(filters=[ConditionTree(any_of=[gate, other_gate])])) == []
    assert "24" in missing(reply, spec(filters=[ConditionTree(none_of=[gate])]))
    for change in ({"value": "2"}, {"column": "pressure"}, {"op": ">="}):
        assert "24" in missing(reply, spec(filters=[gate.model_copy(update=change)]))
    for other in (
        "Pressure over 24 hours is more than 3.",
        "Temperature variation over the past 24 hours is more than 3.",
        "Temperature variation over 24 hours is more than 3,000.",
        "Temperature variation over 24 hours is more than 3%.",
        "Temperature variation over 24 hours is more than 3/4.",
        reply + " Keep the last 24 hours.",
        reply + " Also require pressure below 24.",
    ):
        assert "24" in missing(other, spec(filters=[gate]))
    duplicate = snapshot([*VIEW.tables, table("dw.backup", [FIELD])])
    assert "24" in missing(reply, spec(filters=[gate]), duplicate)


@pytest.mark.parametrize(
    "evidence",
    [
        "",
        "Calibration version 24.",
        "Pressure over 24 hours.",
        "Temperature variation over 24 minutes.",
        "Temperature variation over 24 hours, not the current window.",
        "An example uses temperature variation over 24 hours.",
        "Temperature variation over 24 hours or 7 days.",
    ],
)
def test_a_suffix_or_uncertain_description_is_insufficient(evidence):
    col = FIELD.model_copy(update={"description": evidence})
    view = snapshot([table(SITE, [col])])
    assert missing("Use 24-hour temperature variation.", knowledge=view) == ["24"]


def test_physical_names_and_authoritative_descriptions_are_local_to_the_visible_table():
    text = "Use 24-hour temperature variation."
    third = table("dw.backup", [FIELD.model_copy()])
    assert missing(text, knowledge=snapshot([*VIEW.tables, third])) == ["24"]
    other = table(
        "dw.lab",
        [
            FIELD.model_copy(
                update={
                    "label": "Specimen heat",
                    "synonyms": [],
                    "description": "Specimen temperature.",
                }
            )
        ],
    )
    both = snapshot([*VIEW.tables, other])
    assert missing(text, spec(site=other.id), both) == ["24"]
    # A path cannot borrow its parent JSON column's metadata or a same-named leaf.
    virtual = FIELD.model_copy(update={"name": "json.osc24h"})
    json_view = snapshot([table("dw.packet", [virtual])])
    assert missing(text, spec("json.osc24h", "dw.packet"), json_view) == ["24"]
    reviewed = FIELD.model_copy(update={"source_description": "Different measure over 7 days."})
    assert missing(text, knowledge=snapshot([table(SITE, [reviewed])])) == ["24"]
    reviewed = FIELD.model_copy(
        update={"source_description": "A real value showing the 24-hour variation in temperature."}
    )
    assert missing(text, knowledge=snapshot([table(SITE, [reviewed])])) == []


def test_a_separate_domain_uses_its_actual_duration_unit_and_keeps_daily_thresholds():
    col = column(
        "week_use",
        "double",
        "measure",
        label="Weekly energy use",
        synonyms=["7-day energy use"],
        source_description="Energy use over 7 days.",
    )
    site = "plant.energy"
    view = snapshot([table(site, [col])])
    s = QuerySpec(
        answerable=True, dimensions=[Dimension(table=site, column=col.name, label="Consumption")]
    )
    assert missing("Use 7-day energy use.", s, view) == []
    ranged = s.model_copy(update={"period_relative": RelativePeriod(relative="last_n_days", n=7)})
    assert missing("Use 7-day energy use for the past 7 days.", ranged, view) == []
    assert missing("Use 7-hour energy use.", s, view) == ["7"]
    assert missing("Use 7-day energy use within the preceding 7 days.", s, view) == ["7"]


def test_unrelated_durations_negation_and_free_words_keep_the_former_numeric_check():
    from core.query.measurement_windows import held_windows

    for words, written in [
        ("Use the last 24 hours.", spec()),
        ("Do not use 24-hour temperature variation. Use pressure.", spec()),
        ("Use pressure instead of 24-hour temperature variation.", spec()),
        ("Use 24-hour temperature variation.", spec("pressure", reason=WORD)),
    ]:
        assert held_windows(VIEW, written, words) == (words, set())
    original = spec().measures[0]
    echo = original.model_copy(update={"label": WORD})
    echo_spec = spec().model_copy(update={"measures": [echo]})
    assert missing("Use 24-hour temperature variation above 24.", echo_spec) == ["24"]
