import json
import re
from datetime import UTC, date, datetime

import pytest
from test_query import FakeModel
from test_query_semantics import column, on_duck, snapshot, table

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import TermKnowledge
from core.query.answer import answer
from core.query.direct import answer_directly, fitted_catalog, write_sql
from core.query.fallback_columns import catalog_matches, clarified_outputs
from core.query.firewall import DataScope, visible
from core.query.path import Path, PathAnswer
from core.query.requested_entity import entity_reply_words
from core.query.spec import QuerySpec
from core.query.told_parts import told_with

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


GRADED = "Show each item's QC-7 score and its grade."
BANDS = "The QC-7 score runs from 0 to 30: 0-9 low, 10-19 fair, 20-30 good."
_READ = "JSON_EXTRACT_SCALAR(inspection, '$.audit.{}')"
_SCORE = f"TRY_CAST({_READ.format('qc7_score')} AS DOUBLE)"
RECORDED = (
    f'SELECT item_id AS "Item", {_SCORE} AS "Score", {_READ.format("qc7_grade")} AS "Grade" '
    "FROM warehouse.stock ORDER BY item_id"
)
COMPUTED = (
    f'SELECT item_id AS "Item", {_SCORE} AS "Score", CASE WHEN {_SCORE} <= 9 THEN \'low\' '
    f"WHEN {_SCORE} <= 19 THEN 'fair' ELSE 'good' END AS \"Grade\" "
    "FROM warehouse.stock ORDER BY item_id"
)


def _graded(meaning: str, classes: list[str], word: str = "QC-7 score"):
    """An inspection recorded as JSON, its score and grade side by side; what a document says."""
    fields = [
        JsonField(path=["audit", "qc7_score"], kind="number", seen=3),
        JsonField(path=["audit", "qc7_grade"], kind="text", seen=3, values=classes),
    ]
    source = table(
        "warehouse.stock",
        [
            column("item_id", "string", "identifier"),
            column("inspection", "string", "dimension").model_copy(update={"json_fields": fields}),
        ],
    )
    term = TermKnowledge(
        term=word,
        meaning=f"자료 기준(미승인), 문서 'guide'의 정의: {meaning}",
        refers=[],
        source="document:doc-1",
        added_by="document",
        added_at=datetime.now(UTC),
    )
    known = snapshot([source]).model_copy(update={"terms": [term]})
    known._document_definitions = [
        DocumentDefinition(word=word, meaning=meaning, document_id="doc-1")
    ]
    return known


SEEN = ["Low", "Fair", "Good"]
BOUNDS = {"0", "9", "10", "19", "20", "30"}
QUOTED = "The QC-7 score runs from 0 to 30: 0-9 'Low', 10-19 'Fair', 20-30 'Good'."


def _asked_of(known, sql: str, question: str = GRADED) -> set[str]:
    """What a direct answer's SQL is sent back for: the numbers and the quoted values."""
    writer = FakeModel({"answerable": True, "sql": sql})
    rows = [("A", '{"audit": {"qc7_score": 12, "qc7_grade": "Good"}}')]
    got = answer_directly(
        question,
        known,
        client=writer,
        model_id="m",
        run_sql=on_duck(known, {"warehouse.stock": rows}),
        today=date(2026, 12, 16),
    )
    assert got.status == "answered" and got.rows[0][:2] == ["A", "12.0"]
    said = writer.calls[-1]["messages"][-1]["content"][0]["text"] if len(writer.calls) > 1 else ""
    return {*re.findall(r"정의가 말한 (\d+):", said), *re.findall(r"말한 값 '(.+?)'", said)}


@pytest.mark.parametrize(
    "meaning, classes, sql, asked",
    [
        # What was recorded, read as its writer is told to: no bound is the SQL's to write.
        (BANDS, SEEN, RECORDED, set()),
        (QUOTED, SEEN, RECORDED, set()),
        # The class computed instead, one of its bounds another.
        (BANDS, SEEN, COMPUTED.replace("<= 19", "< 25"), BOUNDS - {"9"}),
        # A class recorded that the document does not name, and classes not seen: nothing says
        # that its bounds are of them.
        (BANDS, [*SEEN, "Void"], RECORDED, BOUNDS),
        (BANDS, [], RECORDED, BOUNDS),
        # What else the document says puts no score in a class.
        (f"{BANDS} It counts for items checked in the last 45 days.", SEEN, RECORDED, {"45"}),
        (f"{QUOTED} An item over 25 is 'Prime'.", SEEN, RECORDED, {"25", "Prime"}),
    ],
)
def test_the_bounds_of_a_recorded_class_are_not_asked_of_the_sql_that_reads_it(
    meaning, classes, sql, asked
):
    assert _asked_of(_graded(meaning, classes), sql) == asked


def test_the_bounds_of_another_figure_and_a_person_s_own_are_asked_as_before():
    other = _graded(BANDS.replace("QC-7 score", "wear index"), SEEN, "wear index")
    assert _asked_of(other, RECORDED) == BOUNDS
    # A person who says the bounds themselves is asking for the class they give.
    own = "A QC-7 grade is low at 0-9, fair at 10-19 and good at 20-28."
    with told_with([{"term": "grade", "meaning": own}]):
        assert _asked_of(_graded(BANDS, SEEN), RECORDED) == BOUNDS - {"30"} | {"28", "7"}
    # A question that asks for the score alone is told of no recorded class.
    assert _asked_of(_graded(BANDS, SEEN), RECORDED, "Show each item's QC-7 score.") == BOUNDS


def test_only_current_explicit_category_labels_are_highlighted_for_direct_sql():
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
