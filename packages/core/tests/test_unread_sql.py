"""SQL that does not read, a text in it that never ends included, is one thing wherever it is
read (core.sqltree.UNREAD): sqlglot tells the second by an error of its own, before it parses.
A question whose first SQL held one quote too many ended with no answer (2026-12-31)."""

import re
from datetime import date
from pathlib import Path

import pytest
import sqlglot
from test_query import SNAPSHOT, FakeModel

from core.analysis.athena import QueryResult
from core.query.direct import answer_directly
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.firewall import Refused, guard_sql, source_columns
from core.query.outside_default import read_values
from core.query.truth_tests import truth_tests
from core.sqltree import UNREAD

BROKEN = ["SELECT a FROM t WHERE", "SELECT a FROM t WHERE b = 'O'Brien'"]


@pytest.mark.parametrize("sql", BROKEN)
def test_what_does_not_read_is_told_the_same_way(sql):
    with pytest.raises(UNREAD):
        sqlglot.parse_one(sql, dialect="trino")
    with pytest.raises(NotReadOnly):
        read_only_tables(sql)
    with pytest.raises(Refused):
        guard_sql(sql, source_columns(SNAPSHOT))
    assert truth_tests(sql) == sql
    assert read_values(sql) == set()


def test_sql_with_a_quote_too_many_goes_back_to_its_writer():
    written = [
        "SELECT sum(amt) AS amt FROM dw.sales WHERE country_cd = 'O'Brien'",
        "SELECT sum(amt) AS amt FROM dw.sales WHERE country_cd = 'O''Brien'",
    ]

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = {"answerable": True, "sql": written[len(self.calls)]}
            return super().converse(**request)

    model, ran = Model({}), []

    def run(*args):
        ran.append(str(args))
        return QueryResult(["amt"], [["10"]], 0)

    day = date(2026, 9, 24)
    got = answer_directly("매출", SNAPSHOT, client=model, model_id="m", run_sql=run, today=day)
    assert (got.status, got.rows) == ("answered", [["10"]])
    assert len(model.calls) == 2 and len(ran) == 1 and "O''Brien" in ran[0]
    said = model.calls[1]["messages"][-1]["content"][0]["text"]
    assert "Error tokenizing" in said and said.endswith("고쳐서 다시 답하세요.")


def test_nothing_that_ships_expects_the_one_error_and_not_the_other():
    packages = Path(__file__).parents[2]
    alone = re.compile(r"except\b[^:\n]*\bParseError\b")
    found = [
        str(path.relative_to(packages))
        for path in packages.rglob("*.py")
        if "tests" not in path.parts and "node_modules" not in path.parts
        if alone.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []
