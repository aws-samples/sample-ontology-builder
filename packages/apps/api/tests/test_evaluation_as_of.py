"""A case asked on a day (EvalCase.as_of) reads the data as it stood on that day: relative
dates count from each table's newest data, so a load after it would move its 어제. The
pins hold no newest partition or date later than the day; an earlier one stays."""

from datetime import UTC, date, datetime

import pytest

from application.questions.newest_data import _as_of, _on
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

DAILY = TableKnowledge(
    id="dw.users", source_id="s", database="dw", name="users", role="snapshot",
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="uid", type="string", role="identifier"),
    ],
    temporal_partition_keys=["base_dt"], latest_partition={"base_dt": "2026-09-30"},
    newest_date="20260930",
)  # fmt: skip


def knowing(table: TableKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[table], joins=[], code_domains=[], concepts=[], metrics=[],
    )  # fmt: skip


def test_the_newest_data_is_held_to_the_day_asked_in_each_table_s_own_form():
    [held] = _as_of(knowing(DAILY), date(2026, 8, 13)).tables
    assert held.latest_partition == {"base_dt": "2026-08-13"}
    assert held.newest_date == "20260813"  # its own form, without separators
    # A day after the newest data moves nothing; nor does a form not read as a date.
    [kept] = _as_of(knowing(DAILY), date(2026, 10, 9)).tables
    assert (kept.latest_partition, kept.newest_date) == (DAILY.latest_partition, "20260930")
    weekly = DAILY.model_copy(update={"latest_partition": {"base_dt": "2026-W39"}})
    [odd] = _as_of(knowing(weekly), date(2026, 8, 13)).tables
    assert odd.latest_partition == {"base_dt": "2026-W39"}


def test_an_evaluation_s_case_pins_what_it_reads_to_its_day(app, monkeypatch):
    runner = app.state.question_runner
    measured = {"dw.users": {"partition": {"base_dt": "2026-10-01"}, "date": "2026-10-01"}}
    monkeypatch.setattr(type(runner), "_newest", lambda self, p, s: measured)
    asked = runner.pin("p", knowing(DAILY), date(2026, 8, 13))
    now = runner.pin("p", knowing(DAILY))
    assert asked.today == date(2026, 8, 13)
    assert asked.tables["dw.users"].latest_partition == {"base_dt": "2026-08-13"}
    assert asked.tables["dw.users"].newest_date == "2026-08-13"
    assert now.tables["dw.users"].latest_partition == {"base_dt": "2026-10-01"}


@pytest.mark.parametrize("value", ["2026-09-30", "20260930", "2026.9.30"])
def test_each_written_form_of_a_day_is_held_alike(value):
    assert _on(value, date(2026, 8, 3)) == {
        "2026-09-30": "2026-08-03", "20260930": "20260803", "2026.9.30": "2026.8.3",
    }[value]  # fmt: skip
