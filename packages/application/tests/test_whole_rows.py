"""A stored answer's every row, by the one function for it (evaluation_results.whole_rows): an
evaluation reads them over its own copy of the data, or, by runs_again, as the project's queries
run, the rows its knowledge leaves out of every count left out."""

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_direct_result_window import KNOWN, TABLE
from trino_duckdb import to_duckdb

from application.knowledge.evaluation_results import runs_again, whole_rows
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.firewall import EVERYTHING, DataScope, Refused, visible
from core.query.notes import note
from core.query.spec import AskedOutput, Dimension, Measure, QuerySpec, Top

DAY = date(2026, 1, 1)
MANY = 1100
RULE_HIDDEN = DataScope(denied_columns=frozenset({"dw.sales.excluded"}))


def spec(**more):
    return QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE.id, column="category", label="Category")],
        measures=[
            Measure(table=TABLE.id, column="amount", aggregation="sum", label="Amount"),
            Measure(table=TABLE.id, column="amount", aggregation="max", label="Most"),
        ],
        **more,
    )


class Data:
    def __init__(self, db):
        self.db, self.ran = db, []
        db.execute("CREATE SCHEMA dw")
        db.execute(
            "CREATE TABLE dw.sales AS SELECT DATE '2025-01-01' AS day, 'c' || range AS category,"
            f" CAST(range AS BIGINT) AS amount, 'N' AS excluded FROM range({MANY})"
        )
        # Larger than any, and never counted.
        db.execute("INSERT INTO dw.sales VALUES (DATE '2025-01-01', 'left out', 999999, 'Y')")

    def read(self, sql):
        self.ran.append(sql)
        found = self.db.execute(to_duckdb(sql))
        rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
        return QueryResult([c[0] for c in found.description], rows, 0)

    def runner(self, known, scope=EVERYTHING):
        """The project's queries over `known`, as QuestionRunner checks and runs them."""
        runner = QuestionRunner(
            questions=None,
            knowledge=None,
            artifacts=None,
            sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id=TABLE.source_id)),
            model_id="m",
            model_client=lambda: None,
            query_factory=lambda *_a, **_k: self.read,
        )
        return runner.sql_runner("p", known, scope)

    def answered(self, asked, known=KNOWN, scope=EVERYTHING):
        made = answer(
            "Amount by category",
            known,
            engine=ReplayEngine(asked),
            client=None,
            model_id="m",
            run_sql=self.runner(known, scope),
            today=DAY,
            check=False,
        )
        assert made.status == "answered", made.message
        self.ran.clear()
        return made


@pytest.fixture
def data():
    with duckdb.connect(config={"threads": 1}) as db:
        yield Data(db)


def test_every_row_of_a_cut_answer_and_nothing_of_one_that_chose_or_showed_them_all(data):
    made = data.answered(spec())
    assert len(made.rows) == 1000 and made.total_rows == MANY
    whole = whole_rows(made, data.read)
    assert len(whole.rows) == MANY and whole.columns == ["d0", "m0", "m1"]
    assert whole.rows[:1000] == made.rows
    [ran] = data.ran
    assert "LIMIT" not in ran

    few = data.answered(spec(top=Top(n=3)))
    chosen = made.model_copy(update={"spec": spec(top=Top(n=1000))})
    uncut = made.model_copy(update={"notes": []})
    for other in (few, chosen, uncut):
        assert whole_rows(other, lambda _sql: pytest.fail("run")) is None


@pytest.mark.parametrize("listed", [False, True], ids=["as planned", "as the question lists them"])
def test_rows_the_knowledge_leaves_out_stay_out_when_it_is_run_again(data, listed):
    order = ["Most", "Category", "Amount"]
    outputs = [AskedOutput(asked=title.lower(), column=title) for title in order]
    made = data.answered(spec(outputs=outputs if listed else []))
    assert made.columns == (order if listed else ["Category", "Amount", "Most"])
    # The text as it is kept is no word that it leaves them out: the compiler's own is.
    with pytest.raises(Refused):
        whole_rows(made, lambda sql: data.runner(KNOWN)(TABLE.id, sql))
    whole = whole_rows(made, runs_again(made, KNOWN, data.runner(KNOWN), DAY))
    assert len(whole.rows) == MANY and whole.rows[:1000] == made.rows
    assert "left out" not in {value for row in whole.rows for value in row}


def test_what_its_person_was_not_shown_runs_with_it_or_not_at_all(data):
    seen = visible(KNOWN, RULE_HIDDEN)
    made = data.answered(spec(), seen, RULE_HIDDEN)
    assert "excluded" not in made.sql and "rows.hidden_rule" in {n.code for n in made.notes}
    run_sql = data.runner(seen, RULE_HIDDEN)
    whole = whole_rows(made, runs_again(made, seen, run_sql, DAY))
    assert len(whole.rows) == MANY and whole.rows[:1000] == made.rows
    # An answer that says rows were left out, by a path whose SQL says nothing of them.
    direct = made.model_copy(update={"engine": "direct", "spec": None})
    data.ran.clear()
    with pytest.raises(Refused):
        whole_rows(direct, runs_again(direct, seen, run_sql, DAY))
    # And of a default of the project's: the rule is seen here, and the default is not.
    told = data.answered(spec())
    told = told.model_copy(update={"notes": [*told.notes, note("scope.default_withheld")]})
    with pytest.raises(Refused):
        whole_rows(told, runs_again(told, KNOWN, data.runner(KNOWN), DAY))
    assert data.ran == []


def test_another_rule_or_no_such_table_since_is_not_run(data):
    made = data.answered(spec())
    changed = KNOWN.model_copy(deep=True)
    changed.tables[0].columns[3].excludes_rows_when = "N"
    without = KNOWN.model_copy(update={"tables": []})
    for known in (changed, without):
        with pytest.raises(Refused):
            whole_rows(made, runs_again(made, known, data.runner(known), DAY))
    assert data.ran == []
