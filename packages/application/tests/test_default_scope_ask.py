"""Rows a person's default filter left out are counted and asked back, on every path
(core/query/outside_default.py; 2026-10-28: a serial hash the person typed belonged to
another customer, the answer held to the asker's customer came back empty and said only
that no path answered within the default).

Synthetic devices, by hand (customer-a the default):
    S-ALPHA-0001 customer-b (one device, outside the default)
    S-BRAVO-0002 customer-a
    S-TEST-00003 customer-b, a test device the row rule leaves out (test_yn Y)
"""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pytest

from application.questions.paths import sparql_path
from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_change
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer
from core.query.spec import Condition, Dimension, QuerySpec, RecordSource
from core.query.terms import term_from_option

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_default_filter import Writing
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

DAY = date(2026, 10, 28)
DEVICES = "dw.devices"
OURS = "우리 회사"
LOOKUP = "S-ALPHA-0001 단말의 모델을 알려줘"
FOUND = "S-BRAVO-0002 단말의 모델을 알려줘"
NOWHERE = "S-ZULU-9999 단말의 모델을 알려줘"
TESTED = "S-TEST-00003 단말의 모델을 알려줘"
LOOSE = "SELECT serial, model FROM dw.devices WHERE serial = '{serial}'"
HELD = LOOSE + " AND customer_id = 'customer-a'"


def known(*more: TermKnowledge):
    return snapshot(
        [
            table(
                DEVICES,
                [
                    column("serial", "string", "identifier", label="시리얼"),
                    column("customer_id", "string", "identifier", label="고객사"),
                    column("model", "string", "dimension", label="모델"),
                    column("test_yn", "string", "code", excludes_rows_when="Y"),
                ],
                role="dimension",
                key_columns=["serial"],
                key_verified=True,
            )
        ],
        terms=[
            TermKnowledge(
                term=OURS,
                meaning="현재 고객",
                refers=[TermRef(table=DEVICES, column="customer_id", values=["customer-a"])],
                default_filter=True,
                source="test",
                added_by="tester",
                added_at=datetime(2026, 1, 1, tzinfo=UTC),
            ),
            *more,
        ],
    )


@pytest.fixture
def database():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute(
            "CREATE TABLE dw.devices(serial VARCHAR, customer_id VARCHAR, model VARCHAR, "
            "test_yn VARCHAR)"
        )
        db.executemany(
            "INSERT INTO dw.devices VALUES (?, ?, ?, ?)",
            [
                ("S-ALPHA-0001", "customer-b", "M-100", "N"),
                ("S-BRAVO-0002", "customer-a", "M-200", "N"),
                ("S-TEST-00003", "customer-b", "M-300", "Y"),
            ],
        )
        yield db


def runner(database, ran):
    def run(_table, sql, *_checked, **_limits):
        ran.append(str(sql))
        result = database.execute(str(sql))
        return QueryResult(
            [c[0] for c in result.description],
            [[None if v is None else str(v) for v in row] for row in result.fetchall()],
            0,
        )

    return run


def direct(question, knowledge, database, ran, *sqls, response_language=None):
    model = Writing(*sqls)
    run_sql = runner(database, ran)

    def path(q, seen, periods):
        return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=DAY)

    return answer(
        question,
        knowledge,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=DAY,
        later=[AnswerPath("direct", path)],
        response_language=response_language,
    )


def picked(knowledge, asked, index):
    """The person's pick, as the conversation keeps it (question_terms)."""
    term = term_from_option(
        asked.clarification,
        asked.clarification.options[index],
        source="conversation:c1",
        added_by="alice",
    )
    return apply_change(knowledge, TermAdd(term=term))


def codes(result):
    return [n.code for n in result.notes]


def test_an_identifier_of_another_customer_is_asked_back_with_each_count(database):
    ran = []
    serial = "S-ALPHA-0001"
    asked = direct(LOOKUP, known(), database, ran, HELD.format(serial=serial))
    assert asked.status == "needs_clarification", (asked.message, asked.fallthrough)
    ours, every = asked.clarification.options
    assert ours.label == "우리 회사(customer-a) 기준" and ours.description.endswith("0건")
    assert every.label == "전체 고객사 기준" and every.description.endswith("1건")
    assert asked.clarification.term == serial
    assert "0건" in asked.message and "1건" in asked.message
    assert asked.rows == [] and not asked.sql
    # One count, of the same query without the default only, its row rule applied.
    counted = ran[-1]
    assert counted.startswith("SELECT COUNT(*)") and "customer-a" not in counted
    assert "test_yn" in counted and serial in counted


@pytest.mark.parametrize(
    ("language", "opening", "all_label"),
    [
        ("en", "Within the default filter", "All 고객사"),
        ("ja", "既定のフィルター", "すべての고객사"),
    ],
)
def test_scope_question_and_options_use_selected_language_but_keep_their_meaning(
    database, language, opening, all_label
):
    sql = HELD.format(serial="S-ALPHA-0001")
    original = direct(LOOKUP, known(), database, [], sql)
    localized = direct(LOOKUP, known(), database, [], sql, response_language=language)
    assert localized.clarification.question.startswith(opening)
    assert localized.clarification.options[1].label == all_label
    assert [o.meaning for o in localized.clarification.options] == [
        o.meaning for o in original.clarification.options
    ]


def test_a_prefix_typed_with_an_ellipsis_is_an_identifier_lookup(database):
    ran = []
    sql = (
        "SELECT serial, model FROM dw.devices "
        "WHERE serial LIKE 'S-ALPHA%' AND customer_id = 'customer-a'"
    )
    asked = direct("S-ALPHA… 단말 모델", known(), database, ran, sql)
    assert asked.status == "needs_clarification", asked.message
    assert asked.clarification.term == "S-ALPHA"


def test_the_person_picking_all_is_answered_without_the_default_only(database):
    serial = "S-ALPHA-0001"
    asked = direct(LOOKUP, known(), database, [], HELD.format(serial=serial))
    every = picked(known(), asked, 1)
    ran = []
    # Without the default the model writes no customer condition: not refused now.
    given = direct(LOOKUP, every, database, ran, LOOSE.format(serial=serial))
    assert given.status == "answered", (given.message, given.fallthrough)
    assert given.rows == [[serial, "M-100"]]
    assert "scope.default_filter_chosen_all" in codes(given)
    # The row rule still holds on the answer read without the default.
    assert "test_yn" in ran[0]


def test_the_person_picking_ours_is_answered_empty_and_not_asked_again(database):
    serial = "S-ALPHA-0001"
    asked = direct(LOOKUP, known(), database, [], HELD.format(serial=serial))
    ours = picked(known(), asked, 0)
    ran = []
    given = direct(LOOKUP, ours, database, ran, HELD.format(serial=serial))
    assert given.status == "answered" and given.rows == []
    assert "scope.default_filter" in codes(given)
    assert len(ran) == 1  # nothing counted outside it


def test_empty_inside_and_outside_is_answered_empty(database):
    ran = []
    given = direct(NOWHERE, known(), database, ran, HELD.format(serial="S-ZULU-9999"))
    assert given.status == "answered" and given.rows == [], given.message
    assert "scope.default_filter" in codes(given) and given.clarification is None
    assert len(ran) == 2 and ran[-1].startswith("SELECT COUNT(*)")


def test_a_row_the_rules_leave_out_is_no_row_outside(database):
    ran = []
    given = direct(TESTED, known(), database, ran, HELD.format(serial="S-TEST-00003"))
    assert given.status == "answered" and given.rows == [], given.message
    assert given.clarification is None


def test_an_identifier_found_within_the_default_is_answered(database):
    ran = []
    given = direct(FOUND, known(), database, ran, HELD.format(serial="S-BRAVO-0002"))
    assert given.status == "answered" and given.rows == [["S-BRAVO-0002", "M-200"]]
    assert given.clarification is None


def test_a_question_naming_the_default_is_not_asked(database):
    ran = []
    question = "우리 회사의 S-ALPHA-0001 단말 모델"
    given = direct(question, known(), database, ran, HELD.format(serial="S-ALPHA-0001"))
    assert given.status == "answered" and given.rows == []
    assert len(ran) == 1


def test_the_queryspec_path_asks_back_too(database):
    from test_query_semantics import loaded

    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table=DEVICES),
        dimensions=[
            Dimension(table=DEVICES, column="serial", label="시리얼"),
            Dimension(table=DEVICES, column="model", label="모델"),
        ],
        filters=[Condition(table=DEVICES, column="serial", op="=", value="S-ALPHA-0001")],
    )
    knowledge = known()
    db = loaded(
        knowledge,
        {
            DEVICES: [
                ("S-ALPHA-0001", "customer-b", "M-100", "N"),
                ("S-BRAVO-0002", "customer-a", "M-200", "N"),
            ]
        },
    )
    from test_query_semantics import _ran

    ran = []

    def run_sql(_table, sql, *_checked, **_limits):
        ran.append(str(sql))
        rows = [[None if v is None else str(v) for v in r] for r in _ran(db, str(sql))]
        width = len(rows[0]) if rows else 2
        return QueryResult([f"c{i}" for i in range(width)], rows, 0)

    model = FakeModel(spec.model_dump(mode="json"))
    asked = answer(LOOKUP, knowledge, client=model, model_id="m", run_sql=run_sql, today=DAY)
    assert asked.status == "needs_clarification", (asked.message, asked.fallthrough)
    assert asked.engine == "queryspec"
    ours, every = asked.clarification.options
    assert ours.description.endswith("0건") and every.description.endswith("1건")
    every_picked = picked(knowledge, asked, 1)
    given = answer(LOOKUP, every_picked, client=model, model_id="m", run_sql=run_sql, today=DAY)
    assert given.status == "answered", (given.message, given.fallthrough)
    assert given.rows == [["S-ALPHA-0001", "M-100"]]
    assert "scope.default_filter_chosen_all" in codes(given)


def test_a_later_path_holding_the_default_is_the_answer_not_a_scope_refusal(database):
    """Ontop leaving the default out, the model's SQL holding it with nothing outside:
    that empty answer, said scoped (95813469f refused it as default_scope_failed)."""
    ran = []
    run_sql = runner(database, ran)
    loose = LOOSE.format(serial="S-ZULU-9999")
    held = HELD.format(serial="S-ZULU-9999")
    paths = [
        AnswerPath(
            "ontop",
            lambda *_: PathAnswer(
                status="not_answerable",
                sql=loose,
                message="missing",
                failure_code="scope.default_filter_unapplied",
            ),
        ),
        AnswerPath(
            "direct",
            lambda *_: PathAnswer(
                status="answered", sql=held, columns=["serial", "model"], rows=[]
            ),
        ),
    ]
    given = answer(
        NOWHERE, known(), client=Writing(), model_id="m", today=DAY, run_sql=run_sql, later=paths
    )
    assert given.status == "answered" and given.engine == "direct", given.message
    assert given.refusal is None and given.rows == []
    assert "scope.default_filter" in codes(given)
    assert [f.engine for f in given.fallthrough] == ["queryspec", "ontop"]


def ontop(knowledge, database, ran, *sqls):
    """Ontop's path, the model writing one SPARQL each time, the translator giving each
    SQL in turn."""

    class Model:
        def __init__(self):
            self.calls = []

        def converse(self, **request):
            self.calls.append(request)
            return {
                "output": {
                    "message": {
                        "content": [
                            {
                                "toolUse": {
                                    "input": {
                                        "answerable": True,
                                        "sparql": "SELECT ?s WHERE { ?r <urn:test:serial> ?s }",
                                    }
                                }
                            }
                        ]
                    }
                },
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    model, translated = Model(), list(sqls)
    path = sparql_path(
        project_id="p",
        client=model,
        model_id="test",
        today=DAY,
        translate=lambda *_: {"sql": translated.pop(0)},
        run_sql=lambda _: runner(database, ran),
    )
    return path, model


def test_ontop_writes_again_once_when_its_sql_misses_the_default(database):
    ran = []
    serial = "S-BRAVO-0002"
    path, model = ontop(
        known(), database, ran, LOOSE.format(serial=serial), HELD.format(serial=serial)
    )
    result = path(FOUND, known())
    assert result.status == "answered", result.message
    assert result.rows == [[serial, "M-200"]]
    assert len(model.calls) == 2 and len(ran) == 1
    told = model.calls[1]["messages"][-1]["content"][0]["text"]
    assert "customer_id" in told and "customer-a" in told


def test_ontop_missing_the_default_twice_never_runs(database):
    ran = []
    loose = LOOSE.format(serial="S-BRAVO-0002")
    path, model = ontop(known(), database, ran, loose, loose)
    result = path(FOUND, known())
    assert result.status == "not_answerable"
    assert result.failure_code == "scope.default_filter_unapplied"
    assert ran == [] and len(model.calls) == 2


def test_the_sparql_vocabulary_marks_the_default_as_required():
    from core.query.sparql import system_all, vocabulary

    terms = {t["term"]: t for t in vocabulary(known())["terms"]}
    assert terms[OURS]["default_filter"] is True
    assert "default_filter" in system_all()


def test_a_figure_of_nothing_is_asked_back_with_the_figure_outside(database):
    ran = []
    sql = (
        "SELECT COUNT(*) AS n FROM dw.devices "
        "WHERE serial = 'S-ALPHA-0001' AND customer_id = 'customer-a'"
    )
    asked = direct("S-ALPHA-0001 단말 수", known(), database, ran, sql)
    assert asked.status == "needs_clarification", asked.message
    ours, every = asked.clarification.options
    assert ours.description.endswith(": 0") and every.description.endswith(": 1")
    # The query of one row run as it is without the default, not counted as rows.
    assert not ran[-1].startswith("SELECT COUNT(*) AS row_count") and "customer-a" not in ran[-1]


def test_an_identifier_found_within_the_default_is_answered_though_rows_lie_outside(database):
    """Found as the person may read it: the answer, never asked of the other customer's
    row of the same value (2026-10-29)."""
    database.execute("INSERT INTO dw.devices VALUES ('S-BRAVO-0002', 'customer-b', 'M-900', 'N')")
    ran = []
    given = direct(FOUND, known(), database, ran, HELD.format(serial="S-BRAVO-0002"))
    assert given.status == "answered" and given.rows == [["S-BRAVO-0002", "M-200"]]
    assert given.clarification is None and len(ran) == 1  # nothing counted outside
