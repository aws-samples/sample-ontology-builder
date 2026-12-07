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
from core.query.spec import Dimension, QuerySpec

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


def test_nothing_is_added_unless_an_id_is_asked_and_each_group_is_one_row():
    assert _added(_spec(identifier=False)) == []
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
    over = {
        "measures": [
            {"table": "dw.areas", "aggregation": "max", "column": "score", "label": "score"}
        ],
        "dimensions": [{"table": "dw.areas", "column": "area_id", "label": "Registry ID"}],
    }
    outer = [{"table": "over", "column": "d0", "label": "Registry ID"}]
    assert _added(_spec(outer, over=over)) == []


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
