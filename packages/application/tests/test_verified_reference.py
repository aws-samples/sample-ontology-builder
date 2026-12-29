from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from application.knowledge.evaluation_checks import check_answer
from application.knowledge.evaluation_models import CaseProgress, ReferenceCase
from application.knowledge.evaluation_runner import ReferenceCache
from application.knowledge.evaluation_validation import validate_reference
from application.questions.question_store import Question
from application.questions.verified_reference import expected_checks, reference_of, unpaired
from application.questions.verified_store import VerifiedQuery
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer
from core.query.explored import Explored, Held
from core.query.notes import Note

SQL = 'SELECT region, count(*) AS "n" FROM dw.sales GROUP BY region ORDER BY 2 DESC'
CHECK = "SELECT COUNT(DISTINCT region) < 5 AS ok FROM dw.sales"
SALES = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime(2026, 11, 1, tzinfo=UTC),
    tables=[
        TableKnowledge(
            id="dw.sales",
            source_id="s",
            database="dw",
            name="sales",
            columns=[ColumnKnowledge(name="region", type="varchar")],
        )
    ],
    joins=[],
    metrics=[],
    concepts=[],
    code_domains=[],
    analysis_runs=[],
)


def answer(columns, rows, notes=()):
    return Answer(
        question="q",
        knowledge_version=1,
        status="answered",
        message="",
        sql=SQL,
        columns=columns,
        rows=rows,
        notes=list(notes),
    )


def kinds(checks):
    return [(c.kind, c.column, c.minimum, c.maximum) for c in checks]


def test_each_figure_of_a_one_row_answer_is_expected_within_a_small_share_of_itself():
    checks = expected_checks(
        answer(["day", "standard", "business"], [["2026-07-29", "1200", "33.5"]])
    )
    assert kinds(checks) == [
        ("status", "", None, None),
        ("number", "standard", 1200, 1200),
        ("number", "business", 33.5, 33.5),
    ]
    assert [c.tolerance for c in checks[1:]] == [0.12, 0.00335]


def test_sql_that_does_not_show_what_it_was_counted_by_is_no_reference():
    """Counted by the project's default filter its asker may not read, the SQL shown is without
    it (core/query/withheld_defaults): its result is of other rows than the answer's."""
    apart = [Note(code="scope.default_withheld")]
    assert kinds(expected_checks(answer(["건수"], [["3"]], apart)))[1:] == [("number", "", 3, 3)]
    listed = answer(["region", "n"], [["N", "3"], ["S", "1"]], apart)
    assert kinds(expected_checks(listed))[1:] == [("row_count", "", 2, 2)]
    asked = Question(
        id="q",
        project_id="p",
        question="지역별 매출 건수",
        asked_by="u",
        asked_at=datetime(2026, 11, 1, tzinfo=UTC),
        status="answered",
        answer=listed,
    )
    assert reference_of(asked).observed_sql == ""
    cut = answer(["region", "n"], [["N", "3"]], [*apart, Note(code="answer.truncated")])
    with pytest.raises(ValueError):
        reference_of(asked.model_copy(update={"answer": cut}))


def test_a_lone_figure_needs_no_column_so_a_relabelled_column_still_reads():
    [_, number] = expected_checks(answer(["건수"], [["3"]]))
    assert (number.column, number.minimum) == ("", 3)
    renamed = answer(["Count"], [["3"]])
    assert check_answer(number, "q", renamed, 0, lambda _: None).verdict == "passed"
    assert (
        check_answer(number, "q", answer(["Count"], [["4"]]), 0, lambda _: None).verdict == "failed"
    )


def test_a_table_is_expected_by_its_row_count_and_its_sql_s_result():
    checks = expected_checks(answer(["region", "n"], [["kr", "3"], ["jp", "2"]]))
    assert [(c.kind, c.minimum, c.value) for c in checks] == [
        ("status", None, "answered"),
        ("row_count", 2, ""),
        ("sql_result", None, SQL),
    ]
    # ordered None: the SQL's ORDER BY and LIMIT decide whether order counts.
    assert checks[2].ordered is None


@pytest.mark.parametrize(
    ("found", "verdict"), [("true", "passed"), ("false", "unverified"), (None, "unverified")]
)
def test_a_confirmed_sql_is_a_reference_only_while_the_data_keeps_what_it_rests_on(found, verdict):
    """SQL written for what the data was (no group larger than it handles) says nothing of
    a new answer once the data is otherwise: missing evidence, never a wrong answer."""
    rows = [["kr", "3"], ["jp", "2"]]
    confirmed = answer(["region", "n"], rows)
    confirmed.explored = Explored(
        knowledge_version=1,
        rests_on=[Held(said="regions are few", check=CHECK, holds=True)],
    )
    ran = []

    def run(_base, sql, **_):
        ran.append(sql)
        if "ok" in sql:
            return QueryResult(["ok"], [[found]], 0, types=("boolean",))
        return QueryResult(["region", "n"], rows, 0, types=("varchar", "bigint"))

    def reference(origin):
        return ReferenceCache(
            SimpleNamespace(sql_runner=lambda *_a, **_k: run),
            SALES,
            case("c1", "q1"),
            CaseProgress(),
            SimpleNamespace(
                check=lambda *_: None,
                stop=None,
                run=SimpleNamespace(project_id="p"),
                store=SimpleNamespace(save_checkpoint=lambda *_: None),
            ),
            origin,
        ).read

    check = expected_checks(confirmed)[-1]
    result = check_answer(check, "q", confirmed, 0, reference(confirmed))
    assert result.verdict == verdict
    if verdict == "unverified":
        assert "regions are few" in result.reason and SQL not in ran
    # A case written apart, or whose question is gone, is read as it always was.
    ran.clear()
    assert check_answer(check, "q", confirmed, 0, reference(None)).verdict == "passed"
    assert not any("ok" in sql for sql in ran)


def test_a_one_row_answer_of_words_alone_is_a_table():
    assert [c.kind for c in expected_checks(answer(["name"], [["kr"]]))] == [
        "status",
        "row_count",
        "sql_result",
    ]


def test_a_result_cut_short_gives_no_figure_or_count():
    cut = answer(["n"], [["1"]], [Note(code="answer.truncated")])
    assert [c.kind for c in expected_checks(cut)] == ["status", "sql_result"]


def question(**over):
    return Question(
        id="q1",
        project_id="p",
        question="  지역별  건수 ",
        asked_by="u",
        asked_at=datetime(2026, 11, 19, 16, 30, tzinfo=UTC),
        status="answered",
        answer=answer(["region", "n"], [["kr", "3"]]),
        **over,
    )


def test_the_case_is_read_on_the_day_it_was_asked_where_the_users_are_and_is_valid():
    body = validate_reference(reference_of(question()))
    assert (body.title, body.as_of, body.tables) == (
        "지역별 건수",
        date(2026, 11, 20),
        ["dw.sales"],
    )
    assert (body.reference_source, body.observed_outcome, body.origin_question) == (
        "existing_answer",
        "correct",
        "q1",
    )
    assert reference_of(question(reference_day=date(2026, 11, 18))).as_of == date(2026, 11, 18)


def case(id, origin, *, archived=False, source="existing_answer", outcome="correct"):
    body = reference_of(question()).model_copy(
        update={
            "origin_question": origin,
            "archived": archived,
            "reference_source": source,
            "observed_outcome": outcome,
        }
    )
    return ReferenceCase(
        **body.model_dump(), id=id, project_id="p", created_by="u", updated_at=datetime.now(UTC)
    )


def example(id, question_id):
    return VerifiedQuery(
        id=id, project_id="p", question="q", sql=SQL, tables=["dw.sales"], engine="direct",
        question_id=question_id, confirmed_by="u", confirmed_at=datetime.now(UTC),
        knowledge_version=1,
    )  # fmt: skip


def test_each_half_of_a_pair_whose_other_half_is_gone_is_named():
    cases = [
        case("c1", "q1"),
        case("c2", "q2"),  # its example taken away
        case("c3", "q3", archived=True),  # archived: as taken away
        case("c4", "q4", source="business", outcome="unknown"),  # written apart: no pair
    ]
    examples = [example("v1", "q1"), example("v3", "q3"), example("v5", "q5")]
    assert unpaired(cases, examples) == (["c2"], ["v3", "v5"])
