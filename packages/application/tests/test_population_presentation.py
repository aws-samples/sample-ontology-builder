from datetime import UTC, datetime

import pytest

from application.questions.answer_scope import within_scope
from application.questions.population_presentation import with_population
from application.questions.question_store import AnsweredScope, Question, stored_json
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope
from core.query.read import answer_read
from core.tests.test_read_population import CHILD, CHILD_SQL, ROOT, known


def question(id="q", version=1, rows=None):
    snapshot = known(version)
    read = answer_read(snapshot, CHILD_SQL, []).model_copy(update={"population": None})
    return Question(
        id=id,
        project_id="p",
        conversation_id="c",
        question="Device records and upload status",
        asked_by="alice",
        asked_at=datetime(2026, 11, 1, tzinfo=UTC),
        status="answered",
        answered_within=AnsweredScope.of(EVERYTHING),
        answer=Answer(
            question="Device records and upload status",
            status="answered",
            knowledge_version=version,
            sql=CHILD_SQL,
            read=read,
            rows=rows if rows is not None else [["d1", "APPROVED"]],
        ),
    )


def test_each_historical_version_loads_once_and_only_served_copies_change():
    questions = [question(str(index), 1 if index % 2 else 2) for index in range(20)]
    original = [stored_json(q) for q in questions]
    loads = []

    def load(project, version):
        loads.append((project, version))
        return known(version)

    shown = with_population(questions, load)
    assert sorted(loads) == [("p", 1), ("p", 2)]
    assert [q.id for q in shown] == [q.id for q in questions]
    assert all(q.answer.read.population is not None for q in shown)
    assert [stored_json(q) for q in questions] == original
    with pytest.raises(ValueError, match="not written"):
        stored_json(shown[0])


@pytest.mark.parametrize("rows", [[], [["d1", "APPROVED"]]])
def test_empty_and_nonempty_results_keep_status_rows_and_sql(rows):
    original = question(rows=rows)
    [shown] = with_population([original], lambda _project, version: known(version))
    assert shown.status == original.status == "answered"
    assert shown.answer.rows == rows and shown.answer.sql == CHILD_SQL
    assert shown.answer.read.population.rows_from.id == CHILD


@pytest.mark.parametrize("fault", ["unavailable", "wrong-version", "hidden-parent"])
def test_missing_or_inapplicable_metadata_never_erases_a_valid_answer(fault):
    original = question()

    def load(_project, version):
        if fault == "unavailable":
            raise RuntimeError("metadata unavailable")
        snapshot = known(version + 1 if fault == "wrong-version" else version)
        if fault == "hidden-parent":
            snapshot.tables = [t for t in snapshot.tables if t.id != ROOT]
        return snapshot

    [shown] = with_population([original], load)
    assert shown is original and shown.answer.rows == [["d1", "APPROVED"]]


def test_existing_fact_withheld_cancelled_and_unread_answers_trigger_no_load():
    original = question()
    original.answer.read.population = answer_read(known(), CHILD_SQL, []).population
    withheld = within_scope(
        question("hidden"), DataScope(tables=frozenset({CHILD})), lambda table: table
    )
    cancelled = question("cancelled").model_copy(update={"cancel_requested": True})
    unknown = question("unknown").model_copy(update={"answer": None})
    questions = [original, withheld, cancelled, unknown]
    assert with_population(questions, lambda *_: pytest.fail("no metadata load")) == questions


def test_stored_currency_evidence_formats_the_visible_historical_amount_only():
    from core.documents.evidence import DocumentEvidence
    from core.knowledge.model import ColumnKnowledge

    data = known()
    data.table("dw.devices").columns.append(
        ColumnKnowledge(name="price", type="decimal(12,2)", role="measure")
    )
    before = question()
    before.answer.sql = "SELECT SUM(price) AS Revenue, COUNT(*) AS Sales FROM dw.devices"
    before.answer.read = None
    before.answer.columns = ["Revenue", "Sales"]
    before.answer.rows = [["1220.85", "42"]]
    rule = "Show all monetary amounts in US dollars to two decimal places."
    before.answer.evidence = [
        DocumentEvidence(
            document_id="doc",
            document="Reporting rules",
            kind="rule",
            text=rule,
            quote=rule,
            segment=1,
        )
    ]
    original = stored_json(before)
    [visible] = with_population([before], lambda *_: data)
    assert visible.answer.column_readings == ["usd", ""]
    assert visible.answer.rows == before.answer.rows and stored_json(before) == original
    before.answer.evidence = []
    [plain] = with_population([before], lambda *_: pytest.fail("no evidence to render"))
    assert not plain.answer.column_readings
