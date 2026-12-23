"""The other keys of a row are shown beside the id the question asks of it (query/row_keys.py):
its table's single-column keys and its columns joining one-to-one to another table's key, as
breakdowns of the same row, so the groups and the figures are as they were. BIRD-Interact s2
(2026-12-07): "the registry ID" of an area shown as the area's own registry where the answer
asked its disaster's too; added from the copies, 2 wrong answers of 92 right, none wrong."""

import logging
import sys
from datetime import date
from pathlib import Path

import sqlglot

from core.analysis.athena import QueryResult
from core.knowledge.model import JoinKnowledge, TextForm
from core.query.answer import answer
from core.query.row_keys import with_row_keys
from core.query.spec import Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, run, snapshot, table

AREAS = table(
    "dw.areas",
    [
        column("area_id", "string", "identifier", label="Registry ID"),
        column("disaster_ref", "string", "identifier", label="Disaster reference"),
        column("zone_code", "string", "identifier", label="Zone code"),
        column("hub_ref", "string", "identifier", label="Hub reference"),
        column("day", "date", "time", label="Day"),
        column("score", "double", "measure", label="Score"),
    ],
    label="areas",
    key_columns=["area_id"],
    key_verified=True,
    unique_sets=[["zone_code"]],
)
DISASTERS = table(
    "dw.disasters",
    [column("disaster_id", "string", "identifier"), column("kind", "string", "attribute")],
    role="dimension",
    key_columns=["disaster_id"],
    key_verified=True,
)
HUBS = table(
    "dw.hubs",
    [column("hub_id", "string", "identifier"), column("region", "string", "attribute")],
    role="dimension",
    key_columns=["hub_id"],
    key_verified=True,
)
TO_DISASTER = JoinKnowledge.model_validate(
    join("dw.areas", "dw.disasters", ("disaster_ref", "disaster_id")).model_dump()
    | {"cardinality": "1:1"}
)
TO_HUB = join("dw.areas", "dw.hubs", ("hub_ref", "hub_id"))
KNOWN = snapshot([AREAS, DISASTERS, HUBS], [TO_DISASTER, TO_HUB])
ROWS = {
    "dw.areas": [
        ("a1", "d1", "z1", "h1", date(2026, 1, 1), 0.5),
        ("a2", "d2", "z2", "h1", date(2026, 1, 2), 0.7),
    ],
    "dw.disasters": [("d1", "flood"), ("d2", "fire")],
    "dw.hubs": [("h1", "north")],
}


def _spec(dimensions=None, identifier=True, asked="Registry ID", **more) -> QuerySpec:
    by = [{"table": "dw.areas", "column": "area_id", "label": "Registry ID"}]
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "outputs": [
                {"asked": "registry ID", "identifier": identifier, "column": asked},
                {"asked": "score", "column": "score"},
            ],
            "measures": [
                {"table": "dw.areas", "aggregation": "max", "column": "score", "label": "score"}
            ],
            "dimensions": by if dimensions is None else dimensions,
            **more,
        }
    )


def _added(spec: QuerySpec, question: str = "Show each area's registry ID and score") -> list:
    keyed = with_row_keys(KNOWN, spec, question)
    if keyed is None:
        return []
    return [(d.column, d.label) for d in keyed.dimensions[len(spec.dimensions) :]]


def test_the_row_s_other_keys_are_shown_beside_the_asked_id_its_groups_as_they_were():
    spec = _spec()
    # Its one-to-one disaster's key and its unique zone code, in the table's order; never
    # the hub it shares with other areas (N:1), nor a column that is not a key.
    assert _added(spec) == [("disaster_ref", "Disaster reference"), ("zone_code", "Zone code")]
    keyed = with_row_keys(KNOWN, spec, "Show each area's registry ID and score")
    assert keyed is not None and keyed.dimensions[0] == spec.dimensions[0]
    # (the highest figure first, as no order was asked)
    assert run(KNOWN, spec, ROWS) == [("a2", 0.7), ("a1", 0.5)]
    assert run(KNOWN, keyed, ROWS) == [("a2", "d2", "z2", 0.7), ("a1", "d1", "z1", 0.5)]


def test_an_id_shown_already_is_not_shown_again():
    by = [
        {"table": "dw.areas", "column": "area_id", "label": "Registry ID"},
        {"table": "dw.areas", "column": "zone_code", "label": "Zone"},
    ]
    assert _added(_spec(by)) == [("disaster_ref", "Disaster reference")]


def test_an_asked_output_shown_by_an_identifier_column_is_an_asked_id():
    """The writer did not record "registry ID" as an id, but it is shown by a column the
    knowledge holds as an identifier: the same row's other keys are shown beside it."""
    assert _added(_spec(identifier=False)) == [
        ("disaster_ref", "Disaster reference"),
        ("zone_code", "Zone code"),
    ]
    by_day = [
        {"table": "dw.areas", "column": "area_id", "label": "Area"},
        {"table": "dw.areas", "column": "day", "label": "Registry ID"},
    ]
    # Shown by a column of no identifier, and not recorded as one: no id asked.
    assert _added(_spec(by_day, identifier=False)) == []


def test_nothing_is_added_unless_an_id_is_asked_and_each_group_is_one_row():
    assert _added(_spec(asked="score")) == []  # the id asked is not this breakdown
    assert _added(_spec().model_copy(update={"outputs": []})) == []
    hubs = [{"table": "dw.areas", "column": "hub_ref", "label": "Registry ID"}]
    assert _added(_spec(hubs)) == []  # several areas a group: none of their keys is one


def test_a_query_whose_rows_are_not_the_table_s_own_is_left_as_written():
    filled = [
        {"table": "dw.areas", "column": "area_id", "label": "Registry ID"},
        {
            "table": "dw.areas",
            "column": "day",
            "label": "Month",
            "time_grain": "month",
            "fill": True,
        },
    ]
    assert _added(_spec(filled)) == []


def _over(inner_dimensions: list, outer_dimensions: list) -> QuerySpec:
    """Each area's best score among its hub's (the inner rows: an area's id and its hub),
    shown by what the outer query takes of them."""
    return _spec(outer_dimensions).model_copy(
        update={
            "over": QuerySpec.model_validate(
                {
                    "answerable": True,
                    "over": {
                        "measures": [
                            {
                                "table": "dw.areas",
                                "aggregation": "max",
                                "column": "score",
                                "label": "best",
                            }
                        ],
                        "dimensions": inner_dimensions,
                    },
                }
            ).over,
            "measures": [
                Measure(table="over", column="m0", aggregation="max", label="score"),
            ],
        }
    )


AREA_ID = {"table": "dw.areas", "column": "area_id", "label": "Registry ID"}
HUB = {"table": "dw.areas", "column": "hub_ref", "label": "Hub"}


def test_over_an_inner_query_the_inner_row_s_keys_are_added_to_both_queries():
    spec = _over([AREA_ID, HUB], [{"table": "over", "column": "d0", "label": "Registry ID"}])
    keyed = with_row_keys(KNOWN, spec, "Show each area's registry ID and score")
    assert keyed is not None and keyed.over is not None and spec.over is not None
    added = keyed.over.dimensions[len(spec.over.dimensions) :]
    assert [(d.column, d.label) for d in added] == [
        ("disaster_ref", "Disaster reference"),
        ("zone_code", "Zone code"),
    ]
    # Taken by the outer query as they are, after its own breakdowns.
    assert [(d.table, d.column, d.label) for d in keyed.dimensions] == [
        ("over", "d0", "Registry ID"),
        ("over", "d2", "Disaster reference"),
        ("over", "d3", "Zone code"),
    ]
    assert run(KNOWN, spec, ROWS) == [("a2", 0.7), ("a1", 0.5)]
    assert run(KNOWN, keyed, ROWS) == [("a2", "d2", "z2", 0.7), ("a1", "d1", "z1", 0.5)]


def test_over_an_inner_query_no_key_is_added_where_an_outer_group_is_many_rows():
    # The outer query takes only the hub: several areas a group.
    by_hub = [{"table": "over", "column": "d1", "label": "Registry ID"}]
    assert with_row_keys(KNOWN, _over([AREA_ID, HUB], by_hub), "each hub's ID") is None
    # The inner query reads rows elsewhere: not the table's own.
    spec = _over([AREA_ID], [{"table": "over", "column": "d0", "label": "Registry ID"}])
    assert spec.over is not None
    laid = Dimension.model_validate({**AREA_ID, "fill": True})
    within = spec.over.model_copy(update={"dimensions": [laid]})
    filled = spec.model_copy(update={"over": within})
    assert with_row_keys(KNOWN, filled, "Show each area's registry ID and score") is None


def test_a_label_another_output_holds_is_told_apart_by_its_column_name():
    by = [
        {"table": "dw.areas", "column": "area_id", "label": "Registry ID"},
        {"table": "dw.areas", "column": "hub_ref", "label": "Disaster reference"},
    ]
    assert _added(_spec(by)) == [
        ("disaster_ref", "Disaster reference (disaster_ref)"),
        ("zone_code", "Zone code"),
    ]


ENGLISH = TextForm(label="Disaster ref", origin="generated", basis="b")


def test_a_question_in_another_of_the_knowledge_s_languages_reads_its_label_there():
    worded = AREAS.model_copy(
        update={
            "columns": [
                c.model_copy(update={"label": "재난 참조", "i18n": {"en": ENGLISH}})
                if c.name == "disaster_ref"
                else c
                for c in AREAS.columns
            ]
        }
    )
    known = snapshot([worded, DISASTERS, HUBS], [TO_DISASTER, TO_HUB])
    labels = {
        q: [d.label for d in keyed.dimensions[1:]]
        for q in ("Show each area's registry ID", "지역마다 등록 ID를 보여 줘")
        if (keyed := with_row_keys(known, _spec(), q)) is not None
    }
    assert labels == {
        "Show each area's registry ID": ["Disaster ref", "Zone code"],
        "지역마다 등록 ID를 보여 줘": ["재난 참조", "Zone code"],
    }


def _asked(model, question="Show each area's registry ID and score"):
    def ran(_table, sql, *_):
        shown = [e.alias_or_name for e in sqlglot.parse_one(sql, read="trino").selects]
        return QueryResult(shown, [["a1", *["x"] * (len(shown) - 2), "0.5"]], 0)

    return answer(question, KNOWN, client=model, model_id="m", run_sql=ran, today=date(2026, 12, 7))


def test_the_answer_shows_the_keys_its_spec_holding_them():
    model = FakeModel(_spec().model_dump(mode="json"))
    found = _asked(model)
    assert found.status == "answered" and len(model.calls) == 1
    assert found.columns == ["Registry ID", "Disaster reference", "Zone code", "score"]
    assert found.spec is not None
    assert [d.column for d in found.spec.dimensions] == ["area_id", "disaster_ref", "zone_code"]


def test_keys_the_plan_does_not_compile_leave_the_spec_as_written(monkeypatch, caplog):
    import core.query.answer as answering

    unknown = Dimension(table="dw.areas", column="nowhere", label="Nowhere")

    def broken(snapshot, spec, question):
        return spec.model_copy(update={"dimensions": [*spec.dimensions, unknown]})

    monkeypatch.setattr(answering, "with_row_keys", broken)
    model = FakeModel(_spec().model_dump(mode="json"))
    with caplog.at_level(logging.INFO, logger=answering.log.name):
        found = _asked(model)
    assert found.status == "answered" and len(model.calls) == 1
    assert found.columns == ["Registry ID", "score"]
    assert found.spec is not None and len(found.spec.dimensions) == 1
    assert any("row_keys.uncompiled" in r.message for r in caplog.records)
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


def _named_area():
    from core.knowledge.model import Concept, ConceptBinding

    known = KNOWN.model_copy(deep=True)
    known.tables[0].columns[0].synonyms = ["Area ID"]
    known.concepts = [
        Concept(
            name="area",
            label="Area",
            bindings=[
                ConceptBinding(
                    table=AREAS.id, columns=["area_id"], identity=True, identity_scope="districts"
                )
            ],
        )
    ]
    return known


def _specific(spec, words="area ID"):
    outputs = [spec.outputs[0].model_copy(update={"asked": words}), *spec.outputs[1:]]
    return spec.model_copy(update={"outputs": outputs})


def test_a_named_entity_and_its_exact_identifier_do_not_request_its_other_keys():
    known = _named_area()
    q = "Return each area ID and score"
    spec = _specific(_spec())
    assert with_row_keys(known, spec, q) is None
    nested = _specific(
        _over([AREA_ID], [{"table": "over", "column": "d0", "label": "Registry ID"}])
    )
    assert with_row_keys(known, nested, q) is None
    # Other dimensions deliberately selected by the writer stay put.
    both = spec.model_copy(
        update={
            "dimensions": [
                *spec.dimensions,
                Dimension(table=AREAS.id, column="zone_code", label="Zone code"),
            ]
        }
    )
    # The undeclared column makes this an incomplete list of requested outputs.
    retained = with_row_keys(known, both, q)
    assert retained and retained.dimensions[:2] == both.dimensions
    assert [d.column for d in both.dimensions] == ["area_id", "zone_code"]


def test_a_generic_or_ambiguous_id_is_still_disambiguated_as_before():
    known = _named_area()
    q = "Return each area ID and score"
    spec = _specific(_spec())
    assert with_row_keys(known, spec, "Show the ID and score")
    assert with_row_keys(known, spec, "Now also show the area ID")
    assert with_row_keys(known, spec.model_copy(update={"outputs": spec.outputs[:1]}), q)
    assert with_row_keys(known, spec, q + " and the zone code")
    assert with_row_keys(known, _specific(_spec(identifier=False)), q)
    assert with_row_keys(known, _spec(), "Show the registry ID and score")
    for change in (
        {"identity_scope": ""},
        {"aligned": False},
        {"identity": False},
        {"columns": ["zone_code"]},
    ):
        other = known.model_copy(deep=True)
        binding = other.concepts[0].bindings[0]
        other.concepts[0].bindings[0] = binding.model_copy(update=change)
        assert with_row_keys(other, spec, q)
    known.tables[0].columns[2].synonyms = ["Area ID"]
    assert with_row_keys(known, spec, q)
    known.tables[0].columns[2].synonyms = ["External area ID"]
    assert with_row_keys(known, spec, "Show the external area ID")


def test_a_translation_pending_review_does_not_settle_a_choice_of_keys():
    known = _named_area()
    known.concepts[0].i18n = {"ko": TextForm(label="구역", origin="edited", basis="1")}
    key = known.tables[0].columns[0]
    key.i18n = {"ko": TextForm(label="구역 ID", origin="edited", basis="2")}
    spec = _specific(_spec(), "구역 ID")
    spec.outputs[1] = spec.outputs[1].model_copy(update={"asked": "점수"})
    assert with_row_keys(known, spec, "구역 ID와 점수") is None
    key.i18n["ko"].needs_review = True
    assert with_row_keys(known, spec, "구역 ID와 점수")
