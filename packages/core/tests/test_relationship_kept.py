"""A reading whose roles are locked (a relationship chosen among two between the same
tables: answer._spec_path) is read again to mend another part of it, its relationships
kept (spec_attempt.AttemptState.mend, plan_only.relationship): a number told that the spec
has no place for, a label, an output, what its answer is doubted for. A reading again that
changes the relationship it chose (a path's role, its start or end, a membership, what its
figures count) is refused with why it was read again, never run nor passed on. One the
compiler refused is read again so too, and passed on where that does not mend it. A follow-up
is never sent back for the numbers of a definition told in a turn before it
(told_parts.spec_unheld).

The questions and the person's replies are BIRD-Interact s2u polar_2's own (four turns
refused with no reason: a told "Round the result to 2 decimals" sent back under a chosen
join, its repair never read); the data is made up, two cabins related to each unit."""

import importlib
import json
from datetime import UTC, date, datetime
from functools import partial

import pytest
from test_join_choices import world
from test_query_semantics import column, join, on_duck, snapshot, table

from core.analysis.athena import QueryFailed
from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.query.answer import RELATIONSHIP_UNKEPT, Answer, _held, answer
from core.query.engines import ReplayEngine
from core.query.path import Path, PathAnswer
from core.query.plan_only import (
    all_kept,
    choice_of,
    left_out_alone,
    relationship,
    to_its_table,
    with_paths_of,
)
from core.query.refusals import SAID
from core.query.restated_rows import RowsTold
from core.query.review import Review
from core.query.spec import (
    Clarification,
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
)
from core.query.spec_attempt import SENT_BACK, AttemptState
from core.query.spec_edit import unkept

answer_module = importlib.import_module("core.query.answer")
TODAY = date(2026, 12, 6)

EQUIPMENT = table(
    "polar.equipment",
    [
        column("equip_id", "string", "identifier", label="Equipment"),
        column("home_cabin", "string", "identifier", label="home cabin"),
        column("backup_cabin", "string", "identifier", label="backup cabin"),
        column("load_pct", "double", "measure", label="structural load percent"),
        column("snow_kg", "double", "measure", label="snow load"),
        column("wind_ms", "double", "measure", label="wind speed"),
    ],
    key_columns=["equip_id"],
    key_verified=True,
)
CABINS = table(
    "polar.cabins",
    [
        column("cabin_id", "string", "identifier"),
        column("heater", "string", "code", values=["Low", "Off", "On"]),
        column("insulation", "string", "code", values=["Good", "Poor"]),
        column("emergency_light", "string", "code", values=["Off", "On", "Testing"]),
    ],
    role="dimension",
    key_columns=["cabin_id"],
    key_verified=True,
)
# Two relationships between the same tables: a unit's home cabin and its backup cabin.
HOME = join(EQUIPMENT.id, CABINS.id, ("home_cabin", "cabin_id")).model_copy(
    update={"id": "home", "coverage": 1.0}
)
BACKUP = join(EQUIPMENT.id, CABINS.id, ("backup_cabin", "cabin_id")).model_copy(
    update={"id": "backup", "coverage": 1.0}
)
# E1 and E5 are ready by their home cabin and their backup cabin respectively, never both.
ROWS = {
    EQUIPMENT.id: [
        ("E1", "C1", "C2", 25.0, 40.0, 5.0),
        ("E2", "C2", "C3", 40.0, 60.0, 5.0),
        ("E3", "C3", "C1", 10.0, 120.0, 5.0),
        ("E4", "C1", "C3", None, None, None),
        ("E5", "C2", "C1", 5.0, 10.0, 12.0),
    ],
    CABINS.id: [
        ("C1", "On", "Good", "On"),
        ("C2", "Off", "Good", "Testing"),
        ("C3", "Low", "Poor", "On"),
    ],
}

FIRST = (
    "Could you identify all equipment that are fit for harsh weather in our polar database? "
    "Show me the equipment, heater status, insulation status, emergency light status, the "
    "structure margin, and their readiness label."
)
PARAPHRASE = (
    "Which equipment is ready for extreme weather? List each piece with its heater, "
    "insulation and emergency light status, its structure margin and its readiness label."
)
FOLLOW_UP = (
    "Among all units that have an SSF value, show each heater status together with the "
    "count of equipment in that status."
)
FOLLOW_UP_PARAPHRASE = (
    "Count the equipment with a structural safety factor by heater status: how many in each?"
)
READY = "fit for harsh weather"
MARGIN = "structural safety factor (structure margin)"
REPLIES = [
    {
        "term": READY,
        "asked": "meaning",
        "meaning": (
            'None of those options is quite what I mean. By "fit for harsh weather" I mean '
            "Extreme Weather Readiness. Equipment counts as Extreme Weather Ready when all of "
            "these are true:\n\n- The structural safety factor is above 0.7.\n- The heater "
            "status is not 'Off'.\n- The insulation status is not 'Poor'.\n- The emergency "
            "light status is 'On' or 'Testing'.\n\nSo the heater and insulation checks are "
            "part of it, but they aren't enough alone. It also needs the structural safety "
            "factor and the emergency lights. Equipment that doesn't meet all four is labeled "
            "'Not Ready'."
        ),
    },
    {
        "term": MARGIN,
        "asked": "formula",
        "meaning": (
            "It's the Structural Safety Factor. Take (100 minus structural load percent) "
            "divided by 100, then multiply by a weather adjustment based on snow load and wind "
            "speed:\n\n- 0.5 if snow load is over 100 kg/m² or wind speed is over 20 m/s\n- 0.8 "
            "if snow load is over 50 kg/m² or wind speed is over 10 m/s\n- 1.0 otherwise\n\n"
            "Round the result to 2 decimals. Structural load percent, snow load and wind speed "
            "all come from the weather and structure data recorded for each piece of "
            "equipment. I don't know which table that is, so please find it.\n\n\"Fit for harsh "
            'weather" means Extreme Weather Ready. That requires a Structural Safety Factor '
            "above 0.7, a heater status that is not 'Off', an insulation status that is not "
            "'Poor', and an emergency light status of 'On' or 'Testing'. Everything else is "
            "'Not Ready'.\n\nInclude all equipment that has structural safety data, even if "
            "its cabin, lighting or insulation info is missing."
        ),
    },
]
# The knowledge the question is read with: the person's replies added as its terms, as
# the question runner adds them.
KNOWN = snapshot(
    [EQUIPMENT, CABINS],
    [HOME, BACKUP],
    terms=[
        TermKnowledge(
            term=reply["term"],
            meaning=reply["meaning"],
            source="conversation:c1",
            added_by="person",
            added_at=datetime(2026, 12, 6, tzinfo=UTC),
        )
        for reply in REPLIES
    ],
)


def _on(column_: str, via: str = "home") -> dict:
    return {"table": CABINS.id, "column": column_, "via": [via]}


def _equipment(column_: str) -> dict:
    return {"column": {"table": EQUIPMENT.id, "column": column_}}


# The margin as the person told it, every number of it written: all but the rounding.
_FACTOR = {
    "op": "*",
    "left": {
        "op": "/",
        "left": {"op": "-", "left": {"number": 100}, "right": _equipment("load_pct")},
        "right": {"number": 100},
    },
    "right": {
        "case": {
            "branches": [
                {
                    "when": {
                        "any_of": [
                            {"table": EQUIPMENT.id, "column": "snow_kg", "op": ">", "value": "100"},
                            {"table": EQUIPMENT.id, "column": "wind_ms", "op": ">", "value": "20"},
                        ]
                    },
                    "then": {"number": 0.5},
                },
                {
                    "when": {
                        "any_of": [
                            {"table": EQUIPMENT.id, "column": "snow_kg", "op": ">", "value": "50"},
                            {"table": EQUIPMENT.id, "column": "wind_ms", "op": ">", "value": "10"},
                        ]
                    },
                    "then": {"number": 0.8},
                },
            ],
            "otherwise": {"number": 1.0},
        }
    },
}


def readiness(via: str = "home", margin_label: str = "Structure margin") -> QuerySpec:
    """The first turn's reading as its model wrote it (s2u's spec, on these tables): the
    cabin's statuses by the relationship `via`, the margin and the readiness label."""
    ready = {
        "all_of": [
            {"compared": {"expression": _FACTOR, "op": ">", "value": 0.7}},
            {"none_of": [_on("heater", via) | {"op": "=", "value": "Off"}]},
            {"none_of": [_on("insulation", via) | {"op": "=", "value": "Poor"}]},
            _on("emergency_light", via) | {"op": "in", "value": ["On", "Testing"]},
        ]
    }
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "restricting": [{"words": READY, "by": [READY]}],
            "used_terms": [READY, MARGIN],
            "measures": [
                {
                    "aggregation": "max",
                    "table": EQUIPMENT.id,
                    "expression": _FACTOR,
                    "label": margin_label,
                }
            ],
            "dimensions": [
                {"table": EQUIPMENT.id, "column": "equip_id", "label": "Equipment"},
                _on("heater", via) | {"label": "Heater status"},
                _on("insulation", via) | {"label": "Insulation status"},
                _on("emergency_light", via) | {"label": "Emergency light status"},
                {
                    "table": EQUIPMENT.id,
                    "label": "Readiness label",
                    "labels": {
                        "branches": [{"when": ready, "label": "Extreme Weather Ready"}],
                        "otherwise": "Not Ready",
                    },
                },
            ],
        }
    )


def counts(via: str = "home", counted: tuple[str, str] = (EQUIPMENT.id, "equip_id")) -> QuerySpec:
    """The follow-up's reading (s2u's): the equipment with a structural load counted by
    the heater status of the cabin `via` relates it to."""
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=counted[0],
                column=counted[1],
                aggregation="count_distinct",
                label="Equipment count",
            )
        ],
        dimensions=[Dimension(table=CABINS.id, column="heater", via=[via], label="Heater status")],
        filters=[Condition(table=EQUIPMENT.id, column="load_pct", op="is not null", value="")],
        used_terms=[MARGIN],
    )


class Model:
    """The spec writer: each reading in turn (a dict: one of no spec's shape), the request it
    was sent kept."""

    def __init__(self, *readings: QuerySpec | dict):
        self.readings = list(readings)
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        reading = self.readings[min(len(self.calls), len(self.readings)) - 1]
        written = reading if isinstance(reading, dict) else reading.model_dump(mode="json")
        return {
            "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _without_paths(spec: QuerySpec, *kept: str) -> QuerySpec:
    """`spec` as a writer mending another part of it may write it again: no path named, but
    for the columns `kept`."""

    def bare(value):
        if isinstance(value, dict):
            named = value.get("column") in kept
            return {k: [] if k == "via" and not named else bare(v) for k, v in value.items()}
        return [bare(v) for v in value] if isinstance(value, list) else value

    return QuerySpec.model_validate(bare(spec.model_dump(mode="json")))


def forbidden(*_args, **_kwargs):
    pytest.fail("A chosen relationship is never read by a later path")


def ask(
    question: str,
    model: Model,
    *,
    run=None,
    ran: list[str] | None = None,
    check: bool = False,
    **options,
) -> Answer:
    run = run or on_duck(KNOWN, ROWS)

    def run_sql(table_: str, sql: str, *checked: str):
        if ran is not None:
            ran.append(sql)
        return run(table_, sql, *checked)

    return answer(
        question,
        KNOWN,
        client=model,
        model_id="scripted",
        today=TODAY,
        run_sql=run_sql,
        check=check,
        answered=REPLIES,
        later=[Path("ontop", forbidden), Path("direct", forbidden)],
        **options,
    )


def sent(request: dict) -> str:
    return json.dumps(request["messages"], ensure_ascii=False)


def by_label(found: Answer, label: str) -> list[str | None]:
    at = found.columns.index(label)
    return [row[at] for row in found.rows]


@pytest.mark.parametrize("question", [FIRST, PARAPHRASE])
def test_a_told_number_the_spec_has_no_place_for_is_read_again_its_chosen_relationship_kept(
    question,
):
    # The rounding of the margin is no condition a spec writes: told it holds 2 nowhere,
    # the writer leaves it and keeps the rest, the relationship it chose among them.
    model = Model(readiness(), readiness())
    found = ask(question, model)
    assert found.status == "answered", found.message
    assert len(model.calls) == 2
    told_back = sent(model.calls[1])
    assert "의 정의가 말한 2: 'Round the result to 2 decimals.'" in told_back
    assert "의 정의가 말한 0.7" not in told_back
    assert [d.via for d in found.spec.dimensions[1:4]] == [["home"]] * 3
    ready = dict(zip(by_label(found, "Equipment"), by_label(found, "Readiness label"), strict=True))
    assert ready == {
        "E1": "Extreme Weather Ready",
        "E2": "Not Ready",
        "E3": "Not Ready",
        "E4": "Not Ready",
        "E5": "Not Ready",
    }
    assert "answer.retried_sent_back" in [n.code for n in found.notes]
    # What it did not apply is said, never answered in silence: the SQL's own numbers (its
    # GROUP BY 2, a DECIMAL(2, 1)) hold no number told.
    [unheld] = [n for n in found.notes if n.code == "told.number_unheld"]
    assert (unheld.params["term"], unheld.params["number"]) == (MARGIN, "2")


@pytest.mark.parametrize("question", [FIRST, PARAPHRASE])
def test_a_reading_again_that_mends_a_label_and_a_condition_keeps_the_relationship_and_runs(
    question,
):
    mended = readiness(margin_label="Structural safety factor").model_copy(
        update={
            "filters": [
                Condition(table=EQUIPMENT.id, column="load_pct", op="is not null", value="")
            ]
        }
    )
    assert relationship(mended, KNOWN) == relationship(readiness(), KNOWN)
    model = Model(readiness(), mended)
    found = ask(question, model)
    assert found.status == "answered" and len(model.calls) == 2
    assert "Structural safety factor" in found.columns
    assert by_label(found, "Equipment") == ["E1", "E2", "E3", "E5"]


@pytest.mark.parametrize("kept", [(), ("heater",)], ids=["none written", "one written"])
@pytest.mark.parametrize("via", ["home", "backup"])
def test_a_reading_again_that_leaves_out_the_path_it_was_not_told_of_keeps_it(via, kept):
    """What was sent back was a number: a path not written again is no other relationship."""
    again = _without_paths(readiness(via=via), *kept)
    model = Model(readiness(via=via), again)
    found = ask(FIRST, model)
    assert found.status == "answered", found.message
    assert len(model.calls) == 2
    assert [d.via for d in found.spec.dimensions[1:4]] == [[via]] * 3
    assert found.rows == ask(FIRST, Model(readiness(via=via), readiness(via=via))).rows
    [said] = [n for n in found.notes if n.code == "join.selected"]
    assert ("backup cabin" in said.params["relationship"]) is (via == "backup")


def test_a_reading_again_reads_a_column_by_the_one_path_the_reading_before_it_did():
    def reading(**fields) -> QuerySpec:
        counted = {"table": EQUIPMENT.id, "aggregation": "count", "label": "Equipment"}
        return QuerySpec.model_validate({"answerable": True, "measures": [counted], **fields})

    heater, light = _on("heater"), _on("emergency_light")
    bare = {k: v for k, v in heater.items() if k != "via"}
    off = {"op": "=", "value": "Off"}
    before = reading(dimensions=[{**heater, "label": "Heater"}])

    def again(*dimensions: dict, before: QuerySpec = before, **fields) -> list[list[str]]:
        written = reading(dimensions=[{"label": "x", **d} for d in dimensions], **fields)
        read = with_paths_of(before, written, KNOWN)
        reads = [*read.dimensions, *read.filters]
        assert read.model_dump(exclude={"dimensions", "filters"}) == written.model_dump(
            exclude={"dimensions", "filters"}
        )
        return [r.via for r in reads]

    # The same column, wherever it is read again.
    assert again(bare) == [["home"]]
    assert again(filters=[{**bare, **off}]) == [["home"]]
    # A path written is its own; a column not read before is as it was written.
    assert again(_on("heater", "backup")) == [["backup"]]
    # (The end of the one before too: the equipment's own cabin, no longer another's.)
    lent = reading(dimensions=[{**heater, "via": ["lent to", "home"], "label": "a"}])
    assert again(heater, before=lent) == [["home"]]
    assert again({**light, "via": []}, bare) == [[], ["home"]]
    assert again({"table": EQUIPMENT.id, "column": "equip_id"}) == [[]]
    # Read before by two paths, or once by none: which it is, is not known.
    two = reading(dimensions=[{**heater, "label": "a"}, {**_on("heater", "backup"), "label": "b"}])
    assert again(bare, before=two) == [[]]
    once_bare = reading(dimensions=[{**heater, "label": "a"}], filters=[{**bare, **off}])
    assert again(bare, before=once_bare) == [[]]
    # Nothing left out: the reading itself.
    whole = reading(dimensions=[{**heater, "label": "x"}])
    assert with_paths_of(before, whole, KNOWN) is whole


def test_a_column_read_as_numbers_is_read_again_by_its_path_and_a_table_by_its_other_name():
    numbers = [{"value": "Low", "number": 1}, {"value": "On", "number": 2}]
    mapped = {"table": CABINS.id, "column": "heater", "via": ["home"], "numbers": numbers}

    def reading(mapped: dict) -> QuerySpec:
        figure = {"table": EQUIPMENT.id, "aggregation": "sum", "label": "Heat"}
        return QuerySpec.model_validate(
            {"answerable": True, "measures": [{**figure, "expression": {"mapped": mapped}}]}
        )

    before, left_out = reading(mapped), reading({**mapped, "via": []})
    assert with_paths_of(before, left_out, KNOWN) == before
    named = KNOWN.model_copy(update={"table_aliases": {"cabins": CABINS.id}})
    assert with_paths_of(before, reading({**mapped, "table": "cabins", "via": []}), named) == before
    assert left_out.measures[0].expression.mapped.via == []  # the reading given is untouched


def test_a_class_or_a_ratio_of_the_figures_beside_it_selects_no_relationship():
    """BIRD-Interact m1 disaster_1: a class no one asked for, written once and taken out when
    the reading was mended, was refused as another relationship."""
    kept = readiness()
    high = {"when": {"figure": {"measure": 0, "op": ">", "value": 0.7}}, "label": "High"}
    classed = Measure.model_validate(
        {"label": "Margin class", "labels": {"branches": [high], "otherwise": "Low"}}
    )
    share = Measure.model_validate(
        {"label": "Of itself", "derive": {"op": "ratio", "of": 0, "other": 0}}
    )
    for beside in ([classed], [share], [classed, share]):
        wider = kept.model_copy(update={"measures": [*kept.measures, *beside]})
        assert relationship(wider, KNOWN) == relationship(kept, KNOWN)
    # A document's calculation is a figure of its own: it is one of what the reading counts.
    defined = Measure.model_validate({"label": "Defined", "definition": "doc:0a1b2c3d"})
    wider = kept.model_copy(update={"measures": [*kept.measures, defined]})
    assert relationship(wider, KNOWN) != relationship(kept, KNOWN)
    model = Model(
        kept.model_copy(update={"measures": [*kept.measures, classed]}),
        kept,
    )
    found = ask(FIRST, model)
    assert found.status == "answered", found.message
    assert "Margin class" not in found.columns


@pytest.mark.parametrize(
    "again",
    [
        pytest.param(readiness(via="backup"), id="the other role"),
        pytest.param(
            readiness().model_copy(
                update={
                    "measures": [readiness().measures[0].model_copy(update={"table": CABINS.id})]
                }
            ),
            id="another table counted",
        ),
        pytest.param(
            QuerySpec(answerable=False, reason="The rounding cannot be written."),
            id="a refusal",
        ),
    ],
)
@pytest.mark.parametrize("question", [FIRST, PARAPHRASE])
def test_a_reading_again_that_changes_the_chosen_relationship_is_refused_with_why(again, question):
    model = Model(readiness(), again)
    ran: list[str] = []
    found = ask(question, model, ran=ran)
    assert len(model.calls) == 2 and ran == []
    assert found.status == "not_answerable"
    assert found.refusal is not None and found.refusal.code == RELATIONSHIP_UNKEPT
    assert found.message == SAID["en"][RELATIONSHIP_UNKEPT]
    # The reading it mended stays the answer's: the relationship it chose, held.
    assert found.spec is not None and found.spec.dimensions[1].via == ["home"]
    [fell] = found.fallthrough
    assert (fell.kind, fell.code, fell.held_by) == (
        "plan_refused",
        "told.number_unheld",
        "join.via",
    )
    assert "Round the result to 2 decimals." in fell.reason


@pytest.mark.parametrize(
    ("column", "by", "answered"),
    [
        ("home_cabin", ["home"], True),  # the unit's own code of the cabin already read
        ("backup_cabin", ["home"], False),  # another key than the one the path leads on by
        ("home_cabin", ["backup"], False),
    ],
)
def test_a_row_s_own_key_read_by_the_relationship_it_leads_on_by_chooses_nothing(
    column, by, answered
):
    """Mended, the cabins' code became the units' own code of the cabin, still under the
    relationship to the cabins: read as a choice the reading before had not made, the figures
    asked for were refused (2026-12-31)."""
    first = counts().model_copy(
        update={
            "dimensions": [
                Dimension(table=CABINS.id, column="cabin_id", via=["home"], label="Cabin"),
                *counts().dimensions,
            ]
        }
    )
    own = Dimension(table=EQUIPMENT.id, column=column, via=by, label="Cabin")
    again = first.model_copy(update={"dimensions": [own, *counts().dimensions]})
    model = Model(first, again)
    found = ask(FOLLOW_UP, model)
    assert len(model.calls) == 2
    if not answered:
        assert found.status == "not_answerable" and found.refusal.code == RELATIONSHIP_UNKEPT
        return
    assert found.status == "answered", found.message
    assert sorted(found.rows) == [["C1", "On", "1"], ["C2", "Off", "2"], ["C3", "Low", "1"]]
    assert found.spec.dimensions[0].via == []


def test_a_path_ends_at_the_table_its_column_is_of():
    crews = table("polar.crews", [column("crew_id", "string", "identifier")], role="dimension")
    cabins = CABINS.model_copy(
        update={"columns": [*CABINS.columns, column("crew", "string", "identifier")]}
    )
    crew = join(CABINS.id, crews.id, ("crew", "crew_id")).model_copy(update={"id": "crew"})
    nested = join(EQUIPMENT.id, EQUIPMENT.id, ("backup_cabin", "equip_id"))
    nested = nested.model_copy(update={"id": "spare"})
    known = snapshot([EQUIPMENT, cabins, crews], [HOME, BACKUP, crew, nested])

    def ends(table_, column_, *via):
        read = Condition(table=table_, column=column_, via=list(via), op="=", value="x")
        return to_its_table(read, known).via

    # A key of a table on the way: the path to it ends there.
    assert ends(CABINS.id, "crew", "home", "crew") == ["home"]
    assert ends(EQUIPMENT.id, "home_cabin", "home", "crew") == []
    # A column of the table it leads to, by whichever way, and another row of its own table.
    for read in (
        (CABINS.id, "heater", "home"),
        (crews.id, "crew_id", "home", "crew"),
        (EQUIPMENT.id, "backup_cabin", "spare"),
    ):
        assert ends(*read) == list(read[2:])
    # None that never comes by the column, and one of no such relationship, are left as named.
    for read in (
        (EQUIPMENT.id, "load_pct", "home"),
        (CABINS.id, "heater", "home", "crew"),
        (EQUIPMENT.id, "home_cabin", "home", "unknown"),
        ("polar.stores", "crew", "home", "crew"),
    ):
        assert ends(*read) == list(read[2:])
    written = counts()
    assert to_its_table(written, known) is written


@pytest.mark.parametrize("question", [FOLLOW_UP, FOLLOW_UP_PARAPHRASE])
def test_a_follow_up_is_not_sent_back_for_the_numbers_of_a_definition_told_before_it(question):
    # Told in the turn before it, the readiness and the margin are in hand to read with;
    # the follow-up counts the equipment that has a margin, none of their thresholds.
    model = Model(counts(), counts().model_copy(update={"filters": []}))
    found = ask(question, model, told_earlier=[READY, MARGIN])
    assert found.status == "answered", found.message
    assert len(model.calls) == 1
    assert dict(found.rows) == {"Low": "1", "Off": "2", "On": "1"}
    assert "answer.retried_sent_back" not in [n.code for n in found.notes]
    # Told in reply to it, the same definitions are its own: their numbers are held to it.
    own = Model(counts(), counts())
    held = ask(question, own)
    assert held.status == "answered" and len(own.calls) == 2
    assert "0.7" in sent(own.calls[1])


@pytest.mark.parametrize("question", [FOLLOW_UP, FOLLOW_UP_PARAPHRASE])
def test_a_follow_up_read_again_into_another_population_is_refused(question):
    model = Model(counts(), counts(counted=(CABINS.id, "cabin_id")))
    found = ask(question, model)
    assert found.status == "not_answerable" and found.refusal.code == RELATIONSHIP_UNKEPT
    [fell] = found.fallthrough
    assert (fell.kind, fell.held_by) == ("plan_refused", "join.via") and fell.reason


ROWS_TOO = Measure(table=EQUIPMENT.id, aggregation="count", label="Rows")


@pytest.mark.parametrize("question", [FOLLOW_UP, FOLLOW_UP_PARAPHRASE])
def test_a_reading_again_may_show_a_figure_more_over_what_it_chose_and_none_less(question):
    more = counts().model_copy(update={"measures": [*counts().measures, ROWS_TOO]})
    model = Model(counts(), more)
    found = ask(question, model)
    assert found.status == "answered" and len(model.calls) == 2
    assert sorted(found.rows) == [["Low", "1", "1"], ["Off", "2", "2"], ["On", "1", "1"]]
    # The one it counted left out, or another in its place: another question.
    for again in (counts(), more.model_copy(update={"measures": [ROWS_TOO]})):
        found = ask(question, Model(more, again))
        assert found.status == "not_answerable" and found.refusal.code == RELATIONSHIP_UNKEPT


def test_what_a_reading_again_keeps_is_every_path_and_membership_and_each_figure():
    a, b, members = ["d.airports", "a"], ["d.airports", "b"], '{"concept": "x"}'
    flights, planes, legs = ["", "d.flights", ""], ["", "d.flights", "plane"], ["", "d.legs", ""]

    def of(paths, counted, memberships=(), said=()):
        return json.dumps([sorted(paths), sorted(memberships), sorted(counted), sorted(said)])

    kept = of([a], [flights, planes], [members])
    assert all_kept(kept, kept) and all_kept(of([a], [flights, planes, legs], [members]), kept)
    for again in (
        of([a], [flights], [members]),
        of([a], [flights, legs], [members]),
        of([a, b], [flights, planes], [members]),
        of([b], [flights, planes], [members]),
        of([], [flights, planes], [members]),
        of([a], [flights, planes]),
        of([a], [flights, planes], [members, '{"concept": "y"}']),
    ):
        assert not all_kept(again, kept)
    # Told of a table it named no path to for some column of it, it names one there, no more.
    told, elsewhere = partial(all_kept, kept=kept, unsaid={"d.airports"}), ["d.cities", "a"]
    assert told(kept) and told(of([a, b], [flights, planes], [members]))
    for again in (
        of([b], [flights, planes], [members]),
        of([a, b, elsewhere], [flights, planes], [members]),
        of([a, b], [flights], [members]),
        of([a, b], [flights, planes]),
    ):
        assert not told(again)
    # One said by its key is no longer named, or named now; nothing else is.
    by_key = of([], [flights, planes], [members], [a])
    assert all_kept(by_key, kept) and all_kept(kept, by_key)
    assert not all_kept(of([], [flights, planes], [members], [b]), kept)
    assert not all_kept(of([a, b], [flights, planes], [members]), by_key)
    # The other path of the table in its place or beside it, the keys of both read: a change.
    one, other, both = (of(p, [flights, planes], [members], [a, b]) for p in ([a], [b], [a, b]))
    assert not all_kept(other, one) and not all_kept(both, one) and not all_kept(one, both)
    told = partial(all_kept, unsaid={"d.airports"})
    assert told(both, one) and not told(other, one) and not told(one, both)
    # Of two tables, one named by its path and one by its key, each now by the other.
    theirs = of([elsewhere], [flights, planes], [members], [a, elsewhere])
    assert all_kept(theirs, of([a], [flights, planes], [members], [a, elsewhere]))


DOUBT = "Units with no load recorded are left out."
# The follow-up's reading with every unit counted.
OF_ALL = counts().model_copy(update={"filters": []})
UNKNOWN = Condition(table=EQUIPMENT.id, column="tolls", op="=", value="1")


def doubted(monkeypatch, *again: QuerySpec | dict, then: bool = True, before=(), **options):
    """The follow-up answered by a reading the review doubts, then by `again`, of which it
    says `then`: the writer, and what comes of it. `before`: what it wrote before them."""
    found = iter([False, then])

    def review(*_args, **_kwargs):
        if next(found):
            return Review(answers=True), {}
        return Review(answers=False, kind="condition_extra", problem=DOUBT), {}

    monkeypatch.setattr(answer_module, "review", review)
    model = Model(*before, counts(), *again)
    return model, ask(FOLLOW_UP, model, check=True, told_earlier=[READY, MARGIN], **options)


def test_an_answer_doubted_is_mended_once_its_chosen_relationship_kept(monkeypatch):
    model, found = doubted(monkeypatch, OF_ALL)
    assert (found.status, found.engine, len(model.calls)) == ("answered", "queryspec", 2)
    assert dict(found.rows) == {"Low": "1", "Off": "2", "On": "2"}
    assert "answer.retried_doubted" in [n.code for n in found.notes]
    # Told what is doubted, and what is not to be written again.
    told = sent(model.calls[1])
    assert DOUBT in told and "고른 관계(via)" in told
    # One not in shape says nothing: before the answer or after it, it is mended all the same.
    unread = {"answerable": True, "measures": 3}
    for readings, before in (((unread, OF_ALL), ()), ((OF_ALL,), (unread,))):
        model, found = doubted(monkeypatch, *readings, before=before)
        assert (found.status, len(model.calls)) == ("answered", 3)
        assert dict(found.rows) == {"Low": "1", "Off": "2", "On": "2"}


@pytest.mark.parametrize(
    "again",
    [
        pytest.param(counts(), id="doubted again"),
        pytest.param(counts(via="backup"), id="the other role"),
        pytest.param(counts(counted=(CABINS.id, "cabin_id")), id="another table counted"),
        pytest.param(counts().model_copy(update={"filters": [UNKNOWN]}), id="not compiled"),
        pytest.param(QuerySpec(answerable=False, reason="No load is recorded."), id="a refusal"),
        pytest.param({"answerable": True, "measures": 3}, id="never in shape"),
    ],
)
def test_one_that_cannot_be_mended_so_is_refused_for_the_doubt(again, monkeypatch):
    model, found = doubted(monkeypatch, again, then=False)
    assert len(model.calls) == (3 if isinstance(again, dict) else 2)
    assert (found.status, found.rows, found.columns) == ("not_answerable", [], [])
    assert found.refusal.code == "review.relationship_unconfirmed"
    [fell] = found.fallthrough
    assert (fell.kind, fell.held_by) == ("plan_refused", "join.via") and DOUBT in fell.reason


def test_a_doubted_one_whose_mended_reading_does_not_run_is_refused_for_the_doubt(monkeypatch):
    run, private = on_duck(KNOWN, ROWS), "PRIVATE_SOURCE_VALUE_937"
    ran: list[str] = []

    def once(table_: str, sql: str, *checked: str):
        ran.append(sql)
        if len(ran) > 1:
            raise QueryFailed(private)
        return run(table_, sql, *checked)

    model, found = doubted(monkeypatch, OF_ALL, run=once)
    assert len(model.calls) == len(ran) == 2
    assert found.refusal.code == "review.relationship_unconfirmed" and not found.rows
    assert private not in found.model_dump_json()


# The follow-up's reading, and one of a column no table has: the compiler builds nothing of it.
NOT_BUILT = counts().model_copy(update={"filters": [UNKNOWN]})


def not_built(*readings: QuerySpec | dict, **options):
    """The follow-up read so, a later path there to answer it: the writer, what comes of it,
    and whether that path was asked."""
    model, asked = Model(*readings), []

    def later(*_args):
        asked.append("direct")
        return PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])

    found = answer(
        FOLLOW_UP,
        KNOWN,
        client=model,
        model_id="scripted",
        today=TODAY,
        run_sql=on_duck(KNOWN, ROWS),
        answered=REPLIES,
        told_earlier=[READY, MARGIN],
        later=[Path("direct", later)],
        **options,
    )
    return model, found, asked


@pytest.mark.parametrize("again", [counts(), _without_paths(counts())], ids=["whole", "no path"])
def test_one_the_compiler_refuses_is_mended_once_its_chosen_relationship_kept(again):
    """A relationship chosen in it kept every mistake of it from being written again: any other
    reading is, once (2026-12-27: a period in words the question does not say)."""
    model, found, asked = not_built(NOT_BUILT, again)
    assert (found.status, found.engine, len(model.calls)) == ("answered", "queryspec", 2)
    assert dict(found.rows) == {"Low": "1", "Off": "2", "On": "1"} and not asked
    assert "answer.retried_compile" in [n.code for n in found.notes]
    # Told the compiler's words, and what is not to be written again.
    told = sent(model.calls[1])
    assert "[column.unknown]" in told and "고른 관계(via)" in told
    # One with no relationship chosen is told the first alone.
    alone = counts().model_copy(update={"dimensions": []})
    model, _, _ = not_built(alone.model_copy(update={"filters": [UNKNOWN]}), alone)
    told = sent(model.calls[1])
    assert "[column.unknown]" in told and "고른 관계(via)" not in told


@pytest.mark.parametrize(
    "again",
    [
        pytest.param(NOT_BUILT, id="not built again"),
        pytest.param(counts(via="backup"), id="the other role"),
        pytest.param(counts(counted=(CABINS.id, "cabin_id")), id="another table counted"),
        pytest.param(QuerySpec(answerable=False, reason="No load is recorded."), id="a refusal"),
    ],
)
def test_one_that_cannot_be_mended_so_is_a_later_path_s(again):
    """The compiler built nothing of the first: the later paths read the words its relationship
    was read from, as they do where it is not written again (2026-12-05 ruling, extended)."""
    model, found, asked = not_built(NOT_BUILT, again)
    assert len(model.calls) == 2 and asked == ["direct"]
    assert (found.status, found.engine) == ("answered", "direct")
    [fell] = found.fallthrough
    assert (fell.kind, fell.code) == ("compile", "column.unknown") and "tolls" in fell.reason
    assert "고른 관계(via)" not in fell.reason and not fell.held_by


def test_one_not_built_may_ask_what_it_could_not_read():
    asking = Clarification(question="Which load is meant?", term="load", options=[])
    model, found, asked = not_built(NOT_BUILT, QuerySpec(answerable=False, clarify=asking))
    assert (found.status, len(model.calls), asked) == ("needs_clarification", 2, [])
    assert found.clarification.question == asking.question


def test_the_plan_s_own_mistake_and_a_person_s_pick_are_not_written_again(monkeypatch):
    # The route a person picked is resumed as it was: the same reading again.
    picked = ReplayEngine(NOT_BUILT)
    model, found, asked = not_built(NOT_BUILT, engine=picked)
    assert not model.calls and not asked and found.status == "not_answerable"
    assert found.fallthrough[0].held_by == "join.via"

    def crash(*_args, **_kwargs):
        raise RuntimeError("the plan's own")

    monkeypatch.setattr(answer_module.plan_compiler, "compile_plan", crash)
    model, found, asked = not_built(counts())
    assert len(model.calls) == 1 and asked == ["direct"]
    assert found.fallthrough[0].code == "plan.crash"


def test_a_reading_sent_back_and_not_read_again_ends_with_its_cause_never_none():
    spec = readiness()
    told = "사람이 되물음에 답한 정의의 다음 숫자가 스펙 어디에도 없습니다: 2"
    result = Answer(question=FIRST, status="failed", knowledge_version=1, spec=spec)
    state = AttemptState(
        KNOWN, failed=(spec, told), why=SENT_BACK, sent="told.number_unheld", written=spec
    )
    ended, fell = answer_module._not_answered(result, state)
    assert (fell.kind, fell.code, fell.reason) == (SENT_BACK, "told.number_unheld", told)
    # What the writer was told is not the reader's words.
    assert ended.message == ""
    # Its roles the model's own, written unasked: it goes on with its cause, the later
    # paths reading the words the roles were read from (2026-12-05 ruling, extended).
    first, passed = _held(ended, fell, KNOWN, FIRST)
    assert passed == fell and first == ended
    # The same reading resumed from the route a person picked is held, its cause kept.
    picked = ended.model_copy(update={"spec_engine": "replay"})
    first, held = _held(picked, fell, KNOWN, FIRST)
    assert held is not None
    assert (held.kind, held.code, held.reason, held.held_by) == (
        "plan_refused",
        "told.number_unheld",
        told,
        "join.via",
    )
    assert first.status == "not_answerable" and first.message
    # A compile failure the compiler said nothing of keeps what the writer was told too.
    compiled = AttemptState(KNOWN, failed=(spec, "told"), why="compile")
    _, failed = answer_module._not_answered(result, compiled)
    assert (failed.kind, failed.reason) == ("compile", "told")


def as_one(one, other, known) -> bool:
    """Each of two readings keeps what the other selects."""
    said = [relationship(spec, known) for spec in (one, other)]
    assert all_kept(*said) == all_kept(*reversed(said))
    return all_kept(*said)


def test_a_relationship_is_the_paths_chosen_the_memberships_and_what_is_counted():
    known, spec, _ = world()
    origin = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": ["origin"]})]}
    )
    destination = origin.model_copy(
        update={"dimensions": [origin.dimensions[0].model_copy(update={"via": ["destination"]})]}
    )
    assert not as_one(origin, destination, known)
    # A label, a condition, an output: no relationship.
    relabelled = origin.model_copy(
        update={
            "dimensions": [origin.dimensions[0].model_copy(update={"label": "State"})],
            "filters": [Condition(table="d.flights", column="id", op="!=", value="9")],
        }
    )
    assert relationship(relabelled, known) == relationship(origin, known)
    # What is counted: the rows, or each distinct value of a column.
    distinct = origin.model_copy(
        update={
            "measures": [
                origin.measures[0].model_copy(
                    update={"aggregation": "count_distinct", "column": "origin"}
                )
            ]
        }
    )
    assert not as_one(distinct, origin, known)
    # A path that is the one shortest between its ends is the join taken unasked: named or
    # not, the same relationship.
    one = known.model_copy(update={"joins": [j for j in known.joins if j.id == "origin"]})
    assert as_one(origin, spec, one) and as_one(origin, origin, known)


# What each unit carried, a line of a log for each time: a line has the one unit, whose cabin
# is its home or its backup.
LOG = table(
    "polar.load_log",
    [
        column("line_no", "string", "identifier"),
        column("equip_id", "string", "identifier", label="Equipment"),
        column("load_kg", "double", "measure", label="load"),
    ],
    key_columns=["line_no"],
    key_verified=True,
)
OF = join(LOG.id, EQUIPMENT.id, ("equip_id", "equip_id")).model_copy(
    update={"id": "of", "coverage": 1.0}
)
LOADS = MetricKnowledge(
    id="loads", name="loads", label="Load carried", table=LOG.id, aggregation="sum",
    target_column="load_kg", time_column=None,
)  # fmt: skip
LOGGED = snapshot([EQUIPMENT, CABINS, LOG], [HOME, BACKUP, OF], [LOADS])
LINES = ROWS | {
    LOG.id: [("1", "E1", 5.0), ("2", "E1", 7.0), ("3", "E2", 11.0), ("4", "E3", 13.0)],
}
CARRIED = Measure(table=LOG.id, column="load_kg", aggregation="sum", label="Load")


def in_cabin(*via: str) -> Condition:
    """A cabin's own code, by the relationship named."""
    return Condition(table=CABINS.id, column="cabin_id", op="=", value="C1", via=list(via))


def by_code(column_: str, *via: str) -> Condition:
    """The same, by the code the unit's own row writes."""
    return Condition(table=EQUIPMENT.id, column=column_, op="=", value="C1", via=list(via))


def carried(*filters: Condition, via=(), figure: Measure = CARRIED, **more) -> QuerySpec:
    by_heater = [Dimension(table=CABINS.id, column="heater", via=list(via), label="Heater")]
    return QuerySpec(
        answerable=True,
        measures=[figure],
        dimensions=by_heater if via else [],
        filters=list(filters),
        **more,
    )


def test_one_relationship_is_named_from_whichever_rows_or_by_its_key():
    from_line, from_unit = carried(via=["of", "home"]), carried(via=["home"])
    assert as_one(from_line, from_unit, LOGGED)
    for backup in (carried(via=["of", "backup"]), carried(via=["backup"])):
        assert not as_one(from_line, backup, LOGGED) and not as_one(from_unit, backup, LOGGED)
    # A condition of the cabin's code, or of the code the unit's row writes.
    for named in (in_cabin("of", "home"), in_cabin("home")):
        for code in (by_code("home_cabin"), by_code("home_cabin", "of")):
            assert as_one(carried(named), carried(code), LOGGED)
        for other in (by_code("backup_cabin"), by_code("equip_id")):
            assert not as_one(carried(named), carried(other), LOGGED)
    # The other cabin's status, the home's code beside it: another relationship.
    beside = carried(by_code("home_cabin"), via=["backup"])
    assert not as_one(beside, carried(by_code("backup_cabin"), via=["home"]), LOGGED)
    # A metric that is one figure of the rows, or what it computes; one of fewer rows is another.
    metric = Measure(metric="loads", label="Load")
    assert as_one(from_line, carried(via=["home"], figure=metric), LOGGED)
    heavy = LOADS.model_copy(update={"filters": [Filter(column="load_kg", op=">", value="6")]})
    fewer = LOGGED.model_copy(update={"metrics": [heavy]})
    assert not as_one(from_line, carried(via=["home"], figure=metric), fewer)
    # So where its figures are of an inner question's.
    each = Measure(table="over", column="m0", aggregation="avg", label="Each")
    inner, of_metric = (
        QuerySpec(
            answerable=True,
            measures=[each],
            over=InnerQuery(measures=[figure], dimensions=from_line.dimensions),
        )
        for figure in (CARRIED, metric)
    )
    assert as_one(inner, of_metric, LOGGED) and not as_one(inner, of_metric, fewer)


def test_a_key_of_two_columns_is_not_said_by_one_of_them():
    pairs = [("backup_cabin", "cabin_id"), ("snow_kg", "heater")]
    both = BACKUP.model_copy(update={"pairs": pairs})
    known = snapshot([EQUIPMENT, CABINS, LOG], [HOME, both, OF])
    assert not as_one(carried(in_cabin("backup")), carried(by_code("backup_cabin")), known)
    assert as_one(carried(in_cabin("home")), carried(by_code("home_cabin")), known)


def test_a_path_begun_by_more_than_the_one_way_there_is_its_own():
    """The unit a line is of, or the one it was lent to: the choice is of both."""
    lent = column("lent_to", "string", "identifier")
    log = LOG.model_copy(update={"columns": [*LOG.columns, lent]})
    to = join(LOG.id, EQUIPMENT.id, ("lent_to", "equip_id")).model_copy(update={"id": "lent"})
    known = snapshot([EQUIPMENT, CABINS, log], [HOME, BACKUP, OF, to])
    of_its, of_lent = carried(via=["of", "home"]), carried(via=["lent", "home"])
    assert not as_one(of_its, of_lent, known) and as_one(of_its, of_its, known)
    for named in (of_its, of_lent):
        assert not as_one(named, carried(via=["home"]), known)
    code = carried(by_code("home_cabin", "lent"))
    assert as_one(carried(in_cabin("lent", "home")), code, known)
    assert not as_one(carried(in_cabin("of", "home")), code, known)
    # A path of a join the knowledge does not hold says none.
    gone = carried(in_cabin("gone"))
    assert as_one(gone, gone, known) and not as_one(gone, carried(in_cabin("home")), known)
    # Read on from a line's own line, whichever way there: the choice begins at the line.
    items = table(
        "polar.items",
        [column("item", "string", "identifier"), column("line_no", "string", "identifier")],
    )
    on = join(items.id, LOG.id, ("line_no", "line_no")).model_copy(update={"id": "on"})
    known = snapshot([EQUIPMENT, CABINS, log, items], [HOME, BACKUP, OF, to, on])
    assert choice_of(known, ["on", "of", "home"]) == ("of", "home")
    known = snapshot([EQUIPMENT, CABINS, log, items], [HOME, BACKUP, OF, on])
    assert choice_of(known, ["on", "of", "home"]) == ("home",)
    assert choice_of(known, ["on"]) == ("on",) and choice_of(known, []) == ()
    # The long way to a unit an item names itself is no join taken unasked.
    named = column("equip_id", "string", "identifier")
    items = items.model_copy(update={"columns": [*items.columns, named]})
    by_item = join(items.id, EQUIPMENT.id, ("equip_id", "equip_id")).model_copy(update={"id": "by"})
    known = snapshot([EQUIPMENT, CABINS, log, items], [HOME, BACKUP, OF, on, by_item])
    assert choice_of(known, ["on", "of", "home"]) == ("of", "home")
    assert choice_of(known, ["by", "home"]) == ("home",)
    # A path of a join the knowledge does not hold is as it is written.
    assert choice_of(known, ["gone", "of", "home"]) == ("gone", "of", "home")


@pytest.mark.parametrize(
    ("again", "status"),
    [
        (carried(via=["home"]), "answered"),
        (carried(by_code("home_cabin"), via=["home"]), "answered"),
        (carried(via=["of", "backup"]), "not_answerable"),
        (carried(via=["backup"]), "not_answerable"),
        (carried(by_code("home_cabin"), via=["backup"]), "not_answerable"),
    ],
    ids=["from the unit", "its code besides", "the other", "the other from the unit", "in part"],
)
def test_a_reading_again_may_name_its_relationship_from_other_rows(again, status):
    """Read again for a number told that a spec has no place for, it names from the unit the
    cabin it had named from the line: it was refused as another relationship."""
    first = carried(via=["of", "home"], used_terms=["load"])
    model = Model(first, again.model_copy(update={"used_terms": ["load"]}))
    meaning = "All it carried, added up. Round the result to 2 decimals."
    term = TermKnowledge(
        term="load", meaning=meaning, source="conversation:c1", added_by="person",
        added_at=datetime(2026, 12, 6, tzinfo=UTC),
    )  # fmt: skip
    known = LOGGED.model_copy(update={"terms": [term]})
    found = answer(
        "How much load was carried, by the heater status of the home cabin?",
        known,
        client=model,
        model_id="scripted",
        today=TODAY,
        run_sql=on_duck(known, LINES),
        check=False,
        answered=[{"term": "load", "asked": "formula", "meaning": meaning}],
        later=[Path("ontop", forbidden), Path("direct", forbidden)],
    )
    assert len(model.calls) == 2 and found.status == status, found.message
    if status == "answered":
        loads = {"On": "12.0", "Off": "11.0", "Low": "13.0"}
        assert dict(found.rows) == {
            k: v for k, v in loads.items() if not again.filters or k == "On"
        }
    else:
        assert found.refusal.code == RELATIONSHIP_UNKEPT


def test_a_follow_up_keeps_a_relationship_it_names_from_other_rows():
    before = carried(in_cabin("home"), via=["home"])
    named = carried(in_cabin("of", "home"), via=["of", "home"])
    assert unkept(before, named, [], snapshot=LOGGED) == []
    assert unkept(named, before, [], snapshot=LOGGED) == []
    [lost, *_] = unkept(before, carried(in_cabin("backup"), via=["home"]), [], snapshot=LOGGED)
    assert "cabin_id" in lost
    # Nor is one of the conditions the code read as a definition's own another by its rows.
    bare = carried(via=["home"])
    assert unkept(before, bare, [], said=[in_cabin("of", "home")], snapshot=LOGGED) == []
    assert unkept(before, bare, [], said=[in_cabin("of", "backup")], snapshot=LOGGED)
    # Neither spec given is written over.
    assert named.dimensions[0].via == ["of", "home"] and before.filters[0].via == ["home"]
    # Read without the knowledge, a path is as it is written.
    assert unkept(before, named, [])


def test_a_reading_told_it_may_leave_out_a_condition_leaves_out_its_relationship_alone():
    a, b, c = ["d.airports", "a"], ["d.airports", "b"], ["d.airports", "c"]
    flights, definition, members = ["", "d.flights", ""], ["", "", ""], '{"concept": "x"}'

    def of(paths, counted, memberships=(), said=()):
        return json.dumps([sorted(paths), sorted(memberships), sorted(counted), sorted(said)])

    kept, least = of([a, b], [flights, definition]), of([a], [flights, definition])
    may = partial(left_out_alone, kept=kept, least=least)
    assert may(kept) and may(least)
    # In the definition's place, a number of its own: what it counts is new.
    assert may(of([a], [flights, ["", "d.legs", ""]]))
    # Another figure's relationship or one named nowhere, another population, a membership.
    assert not may(of([b], [flights, definition]))
    assert not may(of([], [flights, definition]))
    assert not may(of([a, c], [flights, definition]))
    assert not may(of([a], [definition]))
    assert not may(of([a], [flights, definition], [members]))
    # One it must keep may be said by its key; the other in its place is a change.
    assert may(of([], [flights, definition], said=[a]))
    assert not may(of([b], [flights, definition], said=[a]))
    # Told of a table it named no path to too, it names one there; each named elsewhere stays.
    told, elsewhere = partial(may, unsaid={"d.airports"}), ["d.cities", "a"]
    assert told(of([a, c], [flights, definition])) and told(least)
    assert not told(of([c], [flights, definition]))
    assert not told(of([a, elsewhere], [flights, definition]))
    # Each path the others name is kept, and each figure: not one of them alone.
    legs, two = ["", "d.legs", ""], partial(left_out_alone, least=of([a, c], [flights]))
    assert two(of([a, c], [flights, legs]), of([a, b, c], [flights, legs]))
    assert not two(of([a], [flights, legs]), of([a, b, c], [flights, legs]))
    assert not two(of([a, c], [flights]), of([a, b, c], [flights, legs]))


@pytest.mark.parametrize("of_rows", [True, False], ids=["a definition's rows", "a condition"])
def test_a_relationship_may_be_left_out_on_the_reading_right_after_it_was_told_so(of_rows):
    """One read again after that for another mistake keeps what the reading before it selected."""
    known, spec, _ = world()
    one, other = (
        spec.model_copy(update={"dimensions": [spec.dimensions[0].model_copy(update={"via": [j]})]})
        for j in ("origin", "destination")
    )
    without = spec.model_copy(update={"dimensions": []})
    told = RowsTold(frozenset({"doc:1"}), without) if of_rows else None
    may_leave = None if of_rows else without
    state = AttemptState(known, written=one, roles_locked=True)
    right_after = state.mend(0, one, "", SENT_BACK, rows_told=told, may_leave=may_leave)
    assert right_after.keeps(one) and right_after.keeps(without) and not right_after.keeps(other)
    later = right_after.mend(1, one, "", SENT_BACK)
    assert later.rows_told == told
    assert later.keeps(one) and not later.keeps(without)


def test_a_relationship_is_named_on_the_reading_right_after_it_was_told_it_named_none():
    """With what it may leave out, or alone; another table's stays as it is."""
    known, spec, _ = world()
    [by_state] = spec.dimensions
    airport = Condition(table=by_state.table, column="id", op="=", value="A")
    by_origin = [by_state.model_copy(update={"via": ["origin"]})]
    named = spec.model_copy(update={"dimensions": by_origin, "filters": [airport]})
    to_it = airport.model_copy(update={"via": ["destination"]})
    both = named.model_copy(update={"filters": [to_it]})
    state = AttemptState(known, written=named, roles_locked=True)
    told = state.mend(0, named, "", SENT_BACK, unsaid=[by_state.table])
    assert told.keeps(named) and told.keeps(both)
    assert not told.mend(1, named, "", SENT_BACK).keeps(both)
    assert not state.mend(0, named, "", SENT_BACK, unsaid=["d.flights"]).keeps(both)
    may_leave = spec.model_copy(update={"dimensions": []})
    told = state.mend(0, named, "", SENT_BACK, may_leave=may_leave, unsaid=[by_state.table])
    assert told.keeps(both) and told.keeps(may_leave)
