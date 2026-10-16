"""The newest data laid over the knowledge as the runner reads it (newest_data._with_newest),
a code dictionary's oldest day measured as a placeholder no calendar has: a question of a
day's state by a code not in a set still compiles (2026-10-16: it was plan.crash, "year
must be in 1..9999, not 0"). Synthetic names only."""

from datetime import UTC, date, datetime

import pytest

from application.questions.newest_data import _with_newest
from core.knowledge.model import CodeSet, ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.plan import compile_plan
from core.query.settle import by_sense
from core.query.spec import Condition, Dimension, Measure, Period, QuerySpec


def _table(id_: str, columns: list[ColumnKnowledge], role: str, **extra) -> TableKnowledge:
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_, source_id="s", database=database, name=name, role=role, columns=columns, **extra
    )


USERS = _table(
    "dw.users",
    [
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="account_ref", type="string", role="identifier"),
        ColumnKnowledge(name="country_cd", type="string", role="code"),
    ],
    "snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-06-18"},
)
CODES = _table(
    "meta.code_any",
    [
        ColumnKnowledge(name="set_id", type="string", role="code"),
        ColumnKnowledge(name="cd", type="string", role="code"),
        ColumnKnowledge(name="valid_from", type="string", role="time"),
        ColumnKnowledge(name="valid_to", type="string", role="time"),
    ],
    "dimension",
)
SET = CodeSet(
    id="meta.code_any#set_id=G1",
    name="상위 지역",
    table=CODES.id,
    code_column="cd",
    key=[("set_id", "G1")],
    valid=("valid_from", "valid_to"),
    codes=["JP", "KR"],
    columns=["dw.users.country_cd"],
)
STORED = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[USERS, CODES],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
    code_sets=[SET],
)
ASKED = QuerySpec(
    answerable=True,
    measures=[
        Measure(table="dw.users", column="account_ref", aggregation="count_distinct", label="n")
    ],
    dimensions=[Dimension(table="dw.users", column="country_cd", label="country")],
    filters=[Condition(table="dw.users", column="country_cd", op="not in", code_set=SET.id)],
    time_sense="day_state",
    period=Period(start="2026-06-18", end="2026-06-18"),
)


@pytest.mark.parametrize("earliest", ["0000-01-01", "00000000", "2026-02-30", "2026-01-01"])
def test_a_dictionary_s_oldest_day_measured_as_no_day_compiles_with_the_newest_laid_over(
    earliest,
):
    measured = {CODES.id: {"date": "2026-03-31", "earliest_date": earliest}}
    seen = _with_newest(STORED, measured)
    assert seen.table(CODES.id).earliest_date == earliest  # laid over, as the runner reads it
    reading = by_sense(seen, ASKED)
    compiled = compile_plan(seen, reading.spec, today_is=date(2026, 6, 19), sense_read=reading.read)
    assert '"code_any"' in compiled.sql and "NOT EXISTS" in compiled.sql
