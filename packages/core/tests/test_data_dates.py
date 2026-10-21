"""What an answer says of the data's dates and of a period the data does not hold
(core/query/data_dates.py, answer.answer): the measured days, never the model's; a
period wholly after the data in words, never a blank figure or a 0; and the same
relative period counted to the data's newest day, labelled. Synthetic."""

from datetime import date

import pytest

import core.query.answer as answering
from core.query.answer import Answer
from core.query.data_dates import checked, claims
from core.query.notes import note

MEASURED = {"2025-09-21", "2011-04-16"}


def test_a_date_claimed_as_the_datas_end_must_be_measured():
    right = "최근 6개월은 오늘(2026-10-21) 기준이며, 구매 주문 데이터는 2025-09-21까지만 있습니다."
    assert checked(right, MEASURED) == right  # today's date is no claim of the data's end
    wrong = (
        "해당 기간에 주문이 없습니다. 데이터의 최신 구매 주문일은 2025-10-21이므로 최근 6개월 "
        "주문이 없습니다. 다른 기간을 보세요."
    )
    assert checked(wrong, MEASURED) == "해당 기간에 주문이 없습니다. 다른 기간을 보세요."
    assert claims("The latest order date is 2025.10.21.") == {"2025-10-21"}
    assert claims("데이터는 2011년 4월 16일부터 있습니다.") == {"2011-04-16"}
    assert checked("The newest data is 2025-09-21.", MEASURED) == "The newest data is 2025-09-21."


NO_DATA = note("period.no_data", newest="2025-09-21", start="2026-04-21", end="2026-10-20")
RELATIVE = note(
    "period.relative",
    asked=note("relative.last_n_months", n=6),
    start="2026-04-21",
    end="2026-10-20",
)


def given(rows, notes, engine="direct", message=""):
    return Answer(
        question="활성 공급사는 몇 곳?",
        status="answered",
        sql="SELECT 1",
        columns=["활성 공급사 수"],
        rows=rows,
        notes=notes,
        engine=engine,
        message=message,
        knowledge_version=1,
        model_id="m",
    )


@pytest.mark.parametrize("engine", ["queryspec", "ontop", "direct"])
@pytest.mark.parametrize("figure", [None, "0"])
def test_a_period_wholly_after_the_data_is_said_in_words_on_every_path(monkeypatch, engine, figure):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    told = "데이터의 최신 주문일은 2025-10-21입니다. 기간에 주문이 없습니다."
    monkeypatch.setattr(
        answering,
        "_answer",
        lambda *a, **k: given([[figure]], [NO_DATA, RELATIVE], engine, told),
    )
    found = answering.answer("활성 공급사는 몇 곳?", snapshot([]))
    assert found.rows == []  # no blank cell, no 0 it is not known to be
    assert found.message == (
        "요청 기간(2026-04-21~2026-10-20)에는 데이터가 없습니다. "
        "최신 데이터는 2025-09-21까지입니다."
    )


def test_a_period_within_the_data_keeps_its_zero(monkeypatch):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    monkeypatch.setattr(answering, "_answer", lambda *a, **k: given([["0"]], [RELATIVE]))
    assert answering.answer("활성 공급사는 몇 곳?", snapshot([])).rows == [["0"]]


def test_the_relative_period_is_counted_to_the_datas_newest_day_too(monkeypatch):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    asked: list[date] = []
    to_the_data = note(
        "period.relative",
        asked=note("relative.last_n_months", n=6),
        start="2025-03-21",
        end="2025-09-21",
    )

    def passes(question, data, **options):
        if "today" not in options:
            return given([[None]], [NO_DATA, RELATIVE], "queryspec")
        asked.append(options["today"])
        return given([["79"]], [to_the_data], "queryspec")

    monkeypatch.setattr(answering, "_answer", passes)
    found = answering.answer("활성 공급사는 몇 곳?", snapshot([]), count_to_the_data=True)
    assert asked == [date(2025, 9, 22)]
    assert found.rows == []
    assert "period.data_clock" in {n.code for n in found.notes}
    assert found.message.endswith(
        "데이터 최신일(2025-09-21) 기준으로 최근 6개월(2025-03-21~2025-09-21)을(를) 세면 "
        "활성 공급사 수 79입니다."
    )
    # Not asked for (a replay, a test): one pass only.
    asked.clear()
    answering.answer("활성 공급사는 몇 곳?", snapshot([]))
    assert asked == []
