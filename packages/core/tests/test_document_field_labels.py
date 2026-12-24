"""What a document says of a JSON column's field, from its definition to the catalogs a
question is read by: what the field's codes mean (knowledge/document_definitions.
with_document_labels), and the rows a definition tells by it (query/definition_choice.
document_terms). A field is a column of its own to the QuerySpec path (json_columns) and an
entry of its column to one writing SQL (direct.catalog). Synthetic tables and wording."""

import json
import sys
from pathlib import Path

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import TODAY, _ran, column, loaded, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.document_definitions import (
    DocumentDefinition,
    held_in_view,
    scoped,
    with_document_labels,
    within_view,
)
from core.knowledge.json_columns import with_field_columns
from core.query import direct, intent
from core.query.definition_choice import document_terms
from core.query.firewall import DataScope, visible
from core.query.plan import answer_rows, compile_plan
from core.query.prompt_knowledge import detail
from core.query.shown_values import column_labels, document_label_notes
from core.query.spec import Condition, Measure, QuerySpec
from core.query.untold_values import given

ROOMS = "stay.rooms"
VIEW = "extras.view"
FIELDS = [
    JsonField(path=["view"], kind="text", seen=2, values=["7", "8"], values_complete=True),
    JsonField(path=["bed", "count"], kind="number", seen=2),
]
KNOWN = snapshot(
    [
        table(
            ROOMS,
            [
                column("room_id", "string", "identifier"),
                column("floor", "string", "code", values=["L", "H"]),
                column("extras", "string", "dimension").model_copy(update={"json_fields": FIELDS}),
            ],
            grain_columns=["room_id"],
        )
    ]
)


def definition(word, *labels, document="guide", **structure):
    codes = [{"table": ROOMS, "column": c, "value": v, "label": label} for c, v, label in labels]
    return DocumentDefinition(
        word=word,
        meaning=f"{word}, as the document says",
        document_id=document,
        document_name=f"{document}.pdf",
        usable=True,
        structure={"mapped": True, "code_labels": codes, **structure},
    )


SEA = definition("Views", (VIEW, "7", "facing the sea"), (VIEW, "8", "facing the street"))


def read_with(*held, known=KNOWN):
    known = known.model_copy()
    known._document_definitions = list(held)
    return with_document_labels(known)


def test_a_fields_codes_are_named_on_its_own_column_and_on_no_other():
    named = read_with(SEA)
    view = with_field_columns(named)
    columns = {c.name: c for c in view.tables[0].columns}
    shown = {v: label.meaning for v, label in columns[VIEW].value_labels.items()}
    assert shown == {"7": "facing the sea", "8": "facing the street"}
    assert not columns["extras.bed.count"].value_labels and not columns["extras"].value_labels
    assert column_labels(view, ROOMS, VIEW) == shown
    # An answer showing them says whose they are.
    [said] = document_label_notes(view, [("View", ROOMS, VIEW)])
    assert said.code == "value.document_labels" and said.params["document"] == "guide.pdf"
    # The knowledge it was made of holds none: they are this question's.
    assert not KNOWN.tables[0].columns[2]._field_labels
    assert "facing the sea" not in named.model_dump_json()


def test_both_writers_are_shown_what_a_fields_codes_mean():
    named = read_with(SEA)
    spec = {c["name"]: c for c in intent.catalog(with_field_columns(named))["tables"][0]["columns"]}
    assert "facing the sea" in str(spec[VIEW]["value_labels"]["7"])
    assert spec[VIEW]["value_labels_from"] == "guide.pdf"
    [extras] = [c for c in direct.catalog(named)["tables"][0]["columns"] if c["name"] == "extras"]
    fields = {f["field"]: f for f in extras["json_fields"]}
    assert "facing the sea" in str(fields["view"]["value_labels"]["7"])
    assert fields["view"]["value_labels_from"] == "guide.pdf"
    assert "value_labels" not in fields["bed.count"]
    # A question saying the name says the code: a condition on it is no value made up.
    asked = given(named, "How many rooms are facing the sea?")
    held = {c.name: c for c in with_field_columns(named).tables[0].columns}[VIEW]
    assert asked.says(held, "7") and not asked.says(held, "8")


def test_two_documents_names_of_one_code_are_both_said():
    other = definition("Outlook", (VIEW, "7", "quiet side"), document="notes")
    view = with_field_columns(read_with(SEA, other))
    [found] = [c for c in view.tables[0].columns if c.name == VIEW]
    assert found.value_labels["7"].display == "facing the sea / quiet side"
    assert "(guide.pdf)" in found.value_labels["7"].meaning


def test_a_definition_reading_a_field_is_theirs_who_may_read_its_column():
    counted = {"table": ROOMS, "aggregation": "count"}
    where = [{"table": ROOMS, "column": VIEW, "op": "=", "value": "7"}]
    sea_side = definition("Sea side room", **counted, conditions=where)
    nothing = definition(
        "Pool side room", **counted, conditions=[where[0] | {"column": "extras.p"}]
    )
    assert within_view(KNOWN, sea_side) and within_view(KNOWN, SEA)
    assert not within_view(KNOWN, nothing)
    # Of the JSON column, or of that field alone.
    for hidden in (f"{ROOMS}.extras", f"{ROOMS}.{VIEW}"):
        seen = visible(KNOWN, DataScope(denied_columns=frozenset({hidden})))
        assert not within_view(seen, sea_side) and not within_view(seen, SEA)
        assert scoped(seen, [SEA, sea_side], lambda _: True)[1] == []
    # Kept from another column, the labels are theirs, the document not named: they may not
    # be let into it.
    seen = visible(KNOWN, DataScope(denied_columns=frozenset({f"{ROOMS}.floor"})))
    view, held = scoped(seen, [SEA], lambda _: True)
    named = read_with(*held, known=view)
    [extras] = [c for c in direct.catalog(named)["tables"][0]["columns"] if c["name"] == "extras"]
    [field] = [f for f in extras["json_fields"] if f["field"] == "view"]
    assert field["value_labels_from"] == "a document"


SEA_SIDE = definition(
    "Sea side room",
    table=ROOMS,
    aggregation="count",
    conditions=[{"table": ROOMS, "column": VIEW, "op": "=", "value": "7"}],
)
QUESTION = "How many sea side rooms are there?"


def everything(item) -> str:
    """All an object holds in words, what a dump leaves out of it (private) with the rest."""
    if isinstance(item, BaseModel):
        return everything([*item.__dict__.values(), *(item.__pydantic_private__ or {}).values()])
    if isinstance(item, dict):
        return everything([*item.keys(), *item.values()])
    if isinstance(item, list | tuple | set | frozenset):
        return "\n".join(map(everything, item))
    return str(item)


def test_nothing_a_document_says_reaches_one_who_may_not_read_it():
    """A field's names are kept on its column in no field of the catalog (_field_labels), and
    what a reading leaves out beside the definition (partial): one kept from the document is
    given neither, whatever is read next, and one who may read it is not given the second,
    its owner's to see."""
    march = {"words": "the wing closing in March", "what": "condition"}
    quiet = definition("Quiet room", document="board").model_copy(
        update={
            "usable": False,
            "structure": None,
            "read_as_words": True,
            "partial": {"mapped": False, "table": ROOMS, "left_out": [march]},
        }
    )
    board = [
        definition("Outlook", (VIEW, "7", "the closing wing"), document="board"),
        definition("Floors", ("floor", "H", "closing after the sale"), document="board"),
        quiet,
    ]
    seen = visible(KNOWN, DataScope(tables=frozenset({ROOMS})))

    def given_to(*documents, whole=False):
        view, held = held_in_view(
            seen, [SEA, *board], whole=whole, reads=set(documents).__contains__
        )
        assert all(d.partial is None for d in held)
        labelled = read_with(*held, known=view)
        terms = document_terms(labelled, "How many quiet rooms of each outlook and floor?")
        return everything([labelled, held, terms]), json.dumps(direct.catalog(labelled))

    for text in given_to("guide"):
        assert "facing the sea" in text and "clos" not in text and "board" not in text
    for text in given_to():
        assert "facing the sea" not in text and "clos" not in text
    for text in (*given_to("guide", "board"), *given_to(whole=True)):
        assert "facing the sea" in text and "the closing wing" in text and "March" not in text
    # Nor is it put on a column that the next person is shown.
    assert "clos" not in everything(seen) and "facing" not in everything(seen)


def test_the_rows_a_definition_tells_by_a_field_are_said_to_both_writers():
    known = read_with(SEA_SIDE)
    [term] = document_terms(known, QUESTION)
    assert [(r.table, r.column) for r in term.refers] == [(ROOMS, VIEW)]
    assert f"{VIEW} = 7" in term.meaning
    asked = known.model_copy(update={"terms": [term]})
    # On the spec path the name is a column's; the condition written of it is compiled.
    shown = intent.catalog(with_field_columns(asked))
    assert [t["refers"] for t in shown["terms"]] == [[{"table": ROOMS, "column": VIEW}]]
    assert VIEW in {c["name"] for c in shown["tables"][0]["columns"]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=ROOMS, aggregation="count", label="rooms")],
        filters=[Condition(table=ROOMS, column=term.refers[0].column, op="=", value="7")],
    )
    data = {ROOMS: [("a", "L", '{"view": "7"}'), ("b", "L", '{"view": "8"}'), ("c", "H", None)]}
    plan = compile_plan(with_field_columns(asked), spec, today_is=TODAY)
    ran = [list(row) for row in _ran(loaded(KNOWN, data), plan.sql)]
    assert answer_rows(plan, ran)[0] == [[1]]


def test_a_compact_catalog_keeps_the_column_a_field_asked_for_is_read_from():
    def columns(known, **more):
        lean = detail(known, [ROOMS], "How many are there?", compact=True, **more)
        return {c.name for c in lean.tables[0].columns}

    [term] = document_terms(read_with(SEA_SIDE), QUESTION)
    term = term.model_copy(update={"added_by": "document"})
    asked = KNOWN.model_copy(update={"terms": [term]})
    assert "extras" in columns(asked) and "extras" in columns(read_with(SEA))
    assert "extras" not in columns(KNOWN) and "extras" not in columns(read_with(SEA_SIDE))
    # Where the fields are columns, the field's own is kept.
    assert VIEW in columns(with_field_columns(asked))
    assert "extras" not in columns(with_field_columns(asked))
