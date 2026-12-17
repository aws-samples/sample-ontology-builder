import json
from datetime import date

import pytest
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.direct import fitted_catalog, write_sql
from core.query.fallback_columns import catalog_matches, clarified_outputs
from core.query.firewall import DataScope, visible
from core.query.path import Path, PathAnswer
from core.query.requested_entity import entity_reply_words
from core.query.spec import QuerySpec

INVENTORY = table(
    "warehouse.stock",
    [
        column("item_id", "string", "identifier"),
        column("finish", "varchar(40)", "dimension", label="Finish color"),
    ],
)
KNOWN = snapshot([INVENTORY])
QUESTION = "Please show the item ID and finish color."
REPLY = (
    "Finish color is the stored shade. It is displayed in its own column.\n\n"
    "The measurement uses the reading multiplied by two."
)
DRAFT = QuerySpec.model_validate(
    {
        "answerable": True,
        "dimensions": [{"table": INVENTORY.id, "column": "not_a_column", "label": "Item"}],
        "measures": [{"table": INVENTORY.id, "aggregation": "count", "label": "Items"}],
        "outputs": [{"asked": "finish color", "column": ""}],
    }
)
MATCH = [{"table": "warehouse.stock", "column": "finish", "label": "Finish color"}]


def test_normal_fallback_writer_receives_a_catalog_match_and_retains_sql_authorship():
    # Direct starts on a worker thread beside the first later route.
    writer = FakeModel({"answerable": True, "sql": "SELECT item_id FROM warehouse.stock"})

    def direct(question, view, periods):
        written, _ = write_sql(question, view, writer, "m", date(2026, 12, 15))
        return PathAnswer(status="answered", sql=written.sql, columns=["item_id"], rows=[["A"]])

    with entity_reply_words([REPLY], question=QUESTION):
        found = answer(
            QUESTION,
            KNOWN,
            client=FakeModel(DRAFT.model_dump(mode="json")),
            model_id="m",
            run_sql=lambda *_: QueryResult(columns=[], rows=[], scanned_bytes=0),
            today=date(2026, 12, 15),
            later=[Path("ontop", lambda *_: PathAnswer(status="failed")), Path("direct", direct)],
        )
    assert found.engine == "direct" and found.columns == ["item_id"]
    payload = json.loads(writer.calls[0]["messages"][-1]["content"][0]["text"])
    assert payload["catalog_matches_in_current_reply"] == MATCH
    assert catalog_matches(KNOWN, fitted_catalog(KNOWN)) == {}


@pytest.mark.parametrize(
    "last_reply",
    [
        "Actually, omit finish color.",
        "Show only the item ID.",
        "If a value is available, show finish color.",
        'The operator wrote: "Please show finish color."',
        "Put the finish color in a JSON array.",
        "Finish color would be shown next to the ID if the report were approved.",
        REPLY + "\n\nActually, drop the color.",
        REPLY + "\n\nShow only the item ID.",
        REPLY + "\n\nUse the item ID alone in the report.",
        "Finish color is for internal reference. The item ID is displayed in its own column.",
        "Finish color is not for display. The item ID is displayed in its own column.",
    ],
)
def test_a_prior_request_cannot_speak_for_a_different_final_reply(last_reply):
    with (
        entity_reply_words([REPLY, last_reply], question=QUESTION),
        clarified_outputs(QUESTION, DRAFT),
    ):
        assert catalog_matches(KNOWN, fitted_catalog(KNOWN)) == {}


def test_a_label_must_be_unique_visible_and_present_in_the_actual_writer_catalog():
    denied = visible(KNOWN, DataScope(denied_columns=frozenset({"warehouse.stock.finish"})))
    duplicate = snapshot([INVENTORY, table("warehouse.more", INVENTORY.columns)])
    with entity_reply_words([REPLY], question=QUESTION), clarified_outputs(QUESTION, DRAFT):
        assert (
            catalog_matches(KNOWN, fitted_catalog(KNOWN))["catalog_matches_in_current_reply"]
            == MATCH
        )
        assert catalog_matches(denied, fitted_catalog(denied)) == {}
        assert catalog_matches(KNOWN, fitted_catalog(denied)) == {}
        assert catalog_matches(duplicate, fitted_catalog(KNOWN)) == {}


def test_resolved_output_or_new_turn_does_not_change_the_request():
    bound = DRAFT.model_copy(
        update={"outputs": [DRAFT.outputs[0].model_copy(update={"column": "Shade"})]}
    )
    with entity_reply_words([REPLY], question=QUESTION), clarified_outputs(QUESTION, bound):
        assert catalog_matches(KNOWN, fitted_catalog(KNOWN)) == {}
    with entity_reply_words([], question=QUESTION), clarified_outputs(QUESTION, DRAFT):
        assert catalog_matches(KNOWN, fitted_catalog(KNOWN)) == {}


def test_writer_receives_only_the_requested_pair_on_the_same_visible_record():
    from core.analysis.json_text import JsonField
    from core.query.fallback_columns import requested_score_fields

    fields = [
        JsonField(path=["audit", "qc7_score"], kind="number", seen=5),
        JsonField(path=["audit", "qc7_grade"], kind="text", seen=5),
        JsonField(path=["other", "qc7_status"], kind="text", seen=5),
    ]
    col = column("inspection", "string", "dimension").model_copy(update={"json_fields": fields})
    source = table("warehouse.stock", [col])
    known = snapshot([source])
    question = "Show the latest QC-7 score and its grade."
    model = FakeModel({"answerable": True, "sql": "SELECT 1"})
    write_sql(question, known, model, "m", date(2026, 12, 16))
    payload = json.loads(model.calls[0]["messages"][-1]["content"][0]["text"])
    hint = payload["stored_score_fields"]
    assert hint["table"] == source.id and hint["column"] == col.name
    assert "$.audit.qc7_grade" in hint["classification"]
    assert "$.audit.qc7_score" in hint["score"]
    for text in (
        "Show QC-78 score and grade.",
        "Show QC-7 score.",
        "Show QC-7 score and status.",
        "Show QC-7 score without its grade.",
        "Use my thresholds to assign a grade to the QC-7 score.",
    ):
        assert requested_score_fields(text, fitted_catalog(known)) == {}
    for words, reminder in (
        (question, True),
        ("Use my thresholds to assign a grade to the QC-7 score.", False),
        ("Show the QC-7 score without its grade.", False),
    ):
        retry = FakeModel({"answerable": True, "sql": "SELECT 1"})
        write_sql(
            words,
            known,
            retry,
            "m",
            date(2026, 12, 16),
            failed=("SELECT missing_name", "Unknown column"),
        )
        feedback = retry.calls[0]["messages"][-1]["content"][0]["text"]
        assert ("Return the single requested category" in feedback) is reminder
        assert ("$.audit.qc7_grade" in feedback) is reminder
    ambiguous = snapshot([source, table("warehouse.another", [col])])
    assert requested_score_fields(question, fitted_catalog(ambiguous)) == {}
    denied = visible(known, DataScope(denied_columns=frozenset({"warehouse.stock.inspection"})))
    assert requested_score_fields(question, fitted_catalog(denied)) == {}


def test_only_current_explicit_category_labels_are_highlighted_for_direct_sql():
    from core.query.told_parts import told_with

    model = FakeModel({"answerable": True, "sql": "SELECT item_id FROM warehouse.stock"})
    replies = [
        {"term": "previous label", "meaning": "Label those 'Old'."},
        {
            "term": "condition",
            "meaning": "Do not label those 'Example'. Label those 'Replacement'.",
        },
    ]
    with told_with(replies, earlier=["previous label"]):
        write_sql("Which items qualify?", KNOWN, model, "m", date(2026, 12, 15))
    payload = json.loads(model.calls[0]["messages"][-1]["content"][0]["text"])
    assert payload["clarified_output_labels"]["statements"] == ["Label those 'Replacement'."]
