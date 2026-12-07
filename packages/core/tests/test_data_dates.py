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
    assert claims("The data's latest order date is 2025.10.21.") == {"2025-10-21"}
    assert claims("데이터는 2011년 4월 16일부터 있습니다.") == {"2011-04-16"}
    assert checked("The data's newest day is 2025-09-21.", MEASURED) == (
        "The data's newest day is 2025-09-21."
    )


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
    # Not answerable, in the note's words, whichever path.
    assert found.status == "not_answerable"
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
    kept = answering.answer("활성 공급사는 몇 곳?", snapshot([]))
    assert kept.rows == [["0"]] and kept.status == "answered"


def test_a_period_partly_within_the_data_stays_answered(monkeypatch):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    covered = note("period.covered_until", start="2025-04-21", newest="2025-09-21")
    monkeypatch.setattr(
        answering, "_answer", lambda *a, **k: given([["12"]], [covered, RELATIVE], "queryspec")
    )
    found = answering.answer("활성 공급사는 몇 곳?", snapshot([]))
    assert found.status == "answered" and found.rows == [["12"]]


@pytest.mark.parametrize("sense", ["unstated", "period"])
def test_the_relative_period_is_counted_to_the_datas_newest_day_too(sense):
    """The same spec, its last six months found back from the data's newest day: compiled
    and run again, no model call; said apart, labelled."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query import FakeModel
    from test_query_semantics import column, snapshot, table

    from core.analysis.athena import QueryResult
    from core.query.spec import Measure, QuerySpec, RelativePeriod

    orders = table(
        "shop.orders",
        [column("order_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2025-09-21",
        earliest_date="2011-04-16",
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="shop.orders", column="order_id", aggregation="count_distinct",
                    label="주문 수")
        ],
        period_relative=RelativePeriod(relative="last_n_months", n=6),
        # A spec its time sense read (recompiled bare, the plan would refuse it as a field
        # it did not consume, and no figure would come).
        time_sense=sense,
    )  # fmt: skip
    model = FakeModel(spec.model_dump(mode="json"))
    ran: list[str] = []

    def run(_table, sql, *checked):
        ran.append(sql)
        return QueryResult(["m0"], [["79"] if "2025-" in sql else [None]], 0)

    data = snapshot([orders])
    found = answering.answer(
        "최근 6개월 주문 수", data, client=model, model_id="m", run_sql=run,
        today=date(2026, 10, 22), check=False, count_to_the_data=True,
    )  # fmt: skip
    # Counted again to the data's newest day: that figure is the answer, said as such
    # (79 vendors over the six months to 2025-09-21).
    assert found.rows == [["79"]] and len(model.calls) == 1 and len(ran) == 2
    assert found.status == "answered"
    [clock] = [n for n in found.notes if n.code == "period.data_clock"]
    assert clock.params["newest"] == "2025-09-21" and clock.params["end"] == "2025-09-21"
    # The recount is the answer: its basis said first, the asked days' none after.
    assert found.message.startswith(
        "데이터의 최신 order_date 2025-09-21 기준 최근 6개월(2025-03-22~2025-09-21)로 셌습니다. "
        "주문 수 79입니다."
    )
    assert found.message.endswith("요청 기간(2026-04-22~2026-10-21)에는 데이터가 없습니다. "
                                  "최신 데이터는 2025-09-21까지입니다.")  # fmt: skip
    # Invariant: its stored SQL is the recount's, and run gives its rows; the first
    # reading is a fall-through.
    assert "2025-03-22" in found.sql and "2026-04-22" not in found.sql
    assert run("shop.orders", found.sql).rows == found.rows
    assert "2025-03-22" in found.sql_pretty and found.read is not None
    assert [f.kind for f in found.fallthrough][-1] == "period.data_clock"
    assert "2026-04-22" in found.fallthrough[-1].sql
    assert {"period.relative", "empty.after_newest"}.isdisjoint(n.code for n in found.notes)
    # Not asked for (a replay, a test): one pass only.
    ran.clear()
    again = answering.answer(
        "최근 6개월 주문 수", data, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run, today=date(2026, 10, 22), check=False,
    )  # fmt: skip
    assert len(ran) == 1 and "period.data_clock" not in {n.code for n in again.notes}


def test_a_later_paths_date_range_past_the_data_is_said_as_no_data(monkeypatch):
    """SQL a model wrote holds the orders' date to the last six months, past the data's
    newest day: said as no data (the compiler's rule), not its 0."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import column, snapshot, table

    from core.query.read import Read, ReadFilter, ReadTable

    orders = table(
        "shop.orders",
        [column("vendor_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2025-09-21",
        earliest_date="2011-04-16",
    )

    def read_as(low, high):
        return Read(
            knowledge_version=1,
            tables=[ReadTable(id="shop.orders", label="orders")],
            filters=[
                ReadFilter(table="shop.orders", column="order_date", column_label="주문일",
                           op=">=", values=[low]),
                ReadFilter(table="shop.orders", column="order_date", column_label="주문일",
                           op="<", values=[high]),
            ],
        )  # fmt: skip

    def direct(read):
        return given([["0"]], [], "direct").model_copy(update={"read": read})

    past = read_as("2026-04-22 00:00:00", "2026-10-23 00:00:00")
    monkeypatch.setattr(answering, "_answer", lambda *a, **k: direct(past))
    found = answering.answer("활성 공급사는 몇 곳?", snapshot([orders]))
    assert found.rows == [] and found.message == (
        "요청 기간(2026-04-22~2026-10-22)에는 데이터가 없습니다. "
        "최신 데이터는 2025-09-21까지입니다."
    )
    within = read_as("2025-03-22 00:00:00", "2025-09-22 00:00:00")
    monkeypatch.setattr(answering, "_answer", lambda *a, **k: direct(within))
    assert answering.answer("활성 공급사는 몇 곳?", snapshot([orders])).rows == [["0"]]


def test_the_reviewer_reads_the_terms_the_spec_used():
    import sys
    from datetime import UTC, datetime
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    from core.knowledge.model import TermKnowledge
    from core.query.review import read_of
    from core.query.spec import QuerySpec

    term = TermKnowledge(
        term="활성 공급사",
        meaning="문서의 정의: 사용 상태이고 최근 6개월 발주가 있는 공급사",
        source="conversation:c",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    data = snapshot([]).model_copy(update={"terms": [term]})
    spec = QuerySpec(answerable=True, used_terms=["활성 공급사"])
    assert read_of(spec, data)["terms"] == [{"term": "활성 공급사", "meaning": term.meaning}]
    assert "terms" not in read_of(QuerySpec(answerable=True), data)


def test_a_later_paths_sql_is_counted_to_the_datas_newest_day_too(monkeypatch):
    """The model-written SQL's range on the orders' date moved to end at the data's
    newest day, its literals alone rewritten, run again: said apart, labelled."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import column, snapshot, table

    from core.analysis.athena import QueryResult
    from core.query.read import Read, ReadFilter, ReadTable

    orders = table(
        "shop.orders",
        [column("vendor_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2025-09-21",
        earliest_date="2011-04-16",
    )
    sql = (
        "SELECT COUNT(DISTINCT vendor_id) FROM shop.orders WHERE order_date >= "
        "CAST('2026-04-22 00:00:00' AS TIMESTAMP) AND order_date < "
        "CAST('2026-10-23 00:00:00' AS TIMESTAMP)"
    )
    read = Read(
        knowledge_version=1,
        tables=[ReadTable(id="shop.orders", label="orders")],
        filters=[
            ReadFilter(table="shop.orders", column="order_date", column_label="주문일",
                       op=">=", values=["2026-04-22 00:00:00"]),
            ReadFilter(table="shop.orders", column="order_date", column_label="주문일",
                       op="<", values=["2026-10-23 00:00:00"]),
        ],
    )  # fmt: skip
    first = given([["0"]], [], "direct").model_copy(update={"read": read, "sql": sql})
    monkeypatch.setattr(answering, "_answer", lambda *a, **k: first)
    ran: list[str] = []

    def run(table_id, again):
        ran.append(again)
        return QueryResult(["n"], [["79"]], 0)

    found = answering.answer(
        "활성 공급사는 몇 곳?", snapshot([orders]), run_sql=run, count_to_the_data=True
    )
    [again] = ran
    assert "'2025-03-22 00:00:00'" in again and "'2025-09-22 00:00:00'" in again
    assert found.status == "answered" and found.rows == [["79"]]
    assert found.message.startswith(
        "데이터의 최신 주문일 2025-09-21 기준 같은 길이의 기간(2025-03-22~2025-09-21)로 "
        "셌습니다. 활성 공급사 수 79입니다."
    )
    # Invariant: the stored SQL is the one that gave its rows, its read the recount's.
    assert found.sql == again and run("shop.orders", found.sql).rows == found.rows
    assert {(f.op, tuple(f.values)) for f in found.read.filters} >= {
        (">=", ("2025-03-22 00:00:00",)), ("<", ("2025-09-22 00:00:00",)),
    }  # fmt: skip
    assert found.fallthrough[-1].sql == sql


def test_the_data_s_end_is_measured_on_the_tables_the_answer_read(monkeypatch):
    """The answer read the orders' header (newest order 2025-09-21); a sentence saying
    the data runs to the detail's newest due date (2025-10-21, '데이터가 2025-10-21까지만
    있어') is not of its data."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import column, snapshot, table

    from core.query.read import Read, ReadTable
    from core.query.spec import Measure, QuerySpec

    header = table(
        "shop.header",
        [column("vendor_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2025-09-21",
        earliest_date="2011-04-16",
    )
    detail = table(
        "shop.detail",
        [column("order_id", "string", "identifier"), column("due_date", "date", "time")],
        newest_date="2025-10-21",
        earliest_date="2011-04-30",
    )
    from core.query.said import Said

    wrong = "활성 공급사를 셌습니다. 데이터가 2025-10-21까지만 있어 0일 수 있습니다."
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="shop.header", aggregation="count", label="n")],
        reason=wrong,
        # As the model says its words claim it (said.py): the code reads no phrase for it.
        said=[Said(kind="data_end", value="2025-10-21", quote="데이터가 2025-10-21까지만 있어")],
    )
    read = Read(knowledge_version=1, tables=[ReadTable(id="shop.header", label="header")])
    first = given([["3"]], [note("text", text=wrong)], "queryspec").model_copy(
        update={"read": read, "spec": spec}
    )
    monkeypatch.setattr(answering, "_answer", lambda *a, **k: first)
    found = answering.answer("활성 공급사는 몇 곳?", snapshot([header, detail]))
    [text] = [n.text for n in found.notes if n.code == "text"]
    assert "2025-10-21" not in text and "2025-10-21" not in found.spec.reason
    assert text.startswith("활성 공급사를 셌습니다.")


@pytest.mark.parametrize(
    ("question", "written", "n"),
    [
        # No length: the one reading, whatever n the writer wrote without the question's
        # words for it (2026-12-03, hardcoding audit A26: the writer says the length's
        # words, no list of them is matched).
        ("최근 주문한 공급사는 몇 곳?", ("last_n_days", None, None), 30),
        ("최근에 들어온 주문 수", ("last_n_days", 7, "7일"), 30),
        ("recent orders by vendor", ("last_n_months", None, None), 30),
        ("최근 7일 주문 수", ("last_n_days", 7, "7일"), 7),  # a length said is its own
        ("최근 일주일 주문 수", ("last_n_days", 7, "일주일"), 7),
        ("최근 3개월 주문 수", ("last_n_months", 3, "3개월"), None),
        ("최근 2주 주문 수", ("last_n_days", 14, None), None),  # stored before its words
    ],
)
def test_a_bare_recent_is_read_as_one_length_said(question, written, n):
    from core.query.relative_days import RECENT_DAYS, bare_recent
    from core.query.spec import Measure, QuerySpec, RelativePeriod

    kind, length_n, length = written
    asked = RelativePeriod(relative=kind, n=length_n, length=length)
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="shop.orders", aggregation="count", label="n")],
        period_relative=asked,
    )
    read, said = bare_recent(spec, question)
    if n == RECENT_DAYS:
        assert read.period_relative.n == RECENT_DAYS
        assert read.period_relative.relative == "last_n_days"
        assert [s.code for s in said] == ["period.recent_default"]
        assert "30일" in said[0].text
    else:
        assert read == spec and said == []


def _licences(engine: str, measures: bool):
    """Licences whose expiry dates lie after the table's newest day as measured on its
    clock (its registration time): a range on the expiry is no period of its data."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import column, snapshot, table

    from core.knowledge.model import MetricKnowledge
    from core.query.read import Read, ReadFilter, ReadTable
    from core.query.spec import Condition, Measure, QuerySpec

    licences = table(
        "kc.licences",
        [
            column("licence_id", "string", "identifier"),
            column("created_at", "date", "time"),
            column("expires_on", "date", "time"),
        ],
        newest_date="2026-09-15",
        earliest_date="2020-01-01",
    )
    known = snapshot([licences]).model_copy(
        update={
            "metrics": [
                MetricKnowledge(
                    id="kc.licences.n",
                    table="kc.licences",
                    name="n",
                    label="라이선스 수",
                    aggregation="count",
                    target_column=None,
                    time_column="created_at",
                    status="valid",
                )
            ]
        }
    )
    sql = (
        "SELECT licence_id, expires_on FROM kc.licences WHERE expires_on >= "
        "'2026-10-14' AND expires_on <= '2028-10-14' ORDER BY expires_on"
    )
    read = Read(
        knowledge_version=1,
        tables=[ReadTable(id="kc.licences", label="licences")],
        filters=[
            ReadFilter(table="kc.licences", column="expires_on", column_label="만료일",
                       op=">=", values=["2026-10-14"]),
            ReadFilter(table="kc.licences", column="expires_on", column_label="만료일",
                       op="<=", values=["2028-10-14"]),
        ],
    )  # fmt: skip
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="kc.licences.n", label="라이선스 수")] if measures else [],
        filters=[
            Condition(table="kc.licences", column="expires_on", op="between",
                      value=["2026-10-14", "2028-10-14"])
        ],
    )  # fmt: skip
    rows = [["0002", "2027-05-20"], ["0001", "2028-03-05"]]
    first = given(rows, [], engine).model_copy(update={"read": read, "sql": sql, "spec": spec})
    return known, first


@pytest.mark.parametrize("engine", ["queryspec", "direct"])
def test_a_range_on_another_date_than_the_data_clock_is_no_period_of_the_data(monkeypatch, engine):
    """An expiry range after the clock's newest day (2026-09-15) is not said as no data:
    the licences are kept."""
    known, first = _licences(engine, measures=False)
    monkeypatch.setattr(answering, "_answer", lambda *a, **k: first)
    found = answering.answer("만료가 2년 안에 오는 라이선스", known)
    assert found.status == "answered" and found.rows == first.rows
    assert not {n.code for n in found.notes} & {"period.no_data", "period.no_data_before"}


def test_rows_of_no_measure_are_known_whatever_their_period(monkeypatch):
    """An answer listing rows (no measure) has its rows: never thrown away as the blank
    figures of a period the data does not hold."""
    known, first = _licences("queryspec", measures=False)
    told = note("period.no_data", newest="2026-09-15", start="2026-10-14", end="2028-10-14")
    monkeypatch.setattr(
        answering, "_answer", lambda *a, **k: first.model_copy(update={"notes": [told]})
    )
    found = answering.answer("만료가 2년 안에 오는 라이선스", known)
    assert found.rows == first.rows and found.status == "answered"


def test_a_metric_counting_by_another_date_makes_it_no_axis_of_the_data_s_cover(monkeypatch):
    """A metric counting licences by their expiry beside the one by creation makes the
    expiry no second axis of the cover measured on creation: the licences expiring in the
    range are never said as no data."""
    known, first = _licences("direct", measures=False)
    clock = known.metrics[0]
    expiry = clock.model_copy(
        update={"id": "kc.licences.expiring", "name": "expiring", "time_column": "expires_on"}
    )
    known = known.model_copy(update={"metrics": [expiry, *known.metrics]})
    monkeypatch.setattr(answering, "_answer", lambda *a, **k: first)
    found = answering.answer("만료가 2년 안에 오는 라이선스", known)
    assert found.status == "answered" and found.rows == first.rows


def test_the_cover_s_axis_is_the_column_its_newest_day_is_measured_on():
    from core.knowledge.days import clock_column

    known, _ = _licences("direct", measures=False)
    [licences] = known.tables
    clock = known.metrics[0]
    expiry = clock.model_copy(update={"id": "e", "time_column": "expires_on"})
    assert clock_column([expiry, clock], licences) == "created_at"
    assert clock_column([], licences) == "created_at"  # its first time column


def test_audit_timestamps_never_supply_the_implicit_data_clock():
    from core.knowledge.days import clock_column
    from core.knowledge.model import ColumnKnowledge

    known, _ = _licences("direct", measures=False)
    [licences] = known.tables
    audit = ColumnKnowledge(
        name="last_update", type="timestamp", role="time", time_sense="record_keeping"
    )
    only_audit = licences.model_copy(update={"columns": [audit]})
    metric = known.metrics[0].model_copy(update={"time_column": "last_update"})
    assert clock_column([metric], only_audit) is None
    alongside = licences.model_copy(update={"columns": [audit, *licences.columns]})
    assert clock_column([metric], alongside) == "created_at"


def test_a_recounts_reason_shown_drops_the_first_readings_outcome():
    """The recount answers 79 over the six months to 2025-09-21, its message right; the
    reason shown must not keep the first reading's "오늘 기준 … 0일 수 있습니다". Every shown text
    is held to the recount."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query import FakeModel
    from test_query_semantics import column, snapshot, table

    from core.analysis.athena import QueryResult
    from core.query.spec import AssumedTerm, Measure, QuerySpec, RelativePeriod

    orders = table(
        "shop.orders",
        [column("vendor_id", "string", "identifier"), column("order_date", "date", "time")],
        newest_date="2025-09-21",
        earliest_date="2011-04-16",
    )
    from core.query.said import Said

    first = (
        "'활성 공급사' 정의에 따라 활성 여부=true인 공급업체를 셉니다. "
        "오늘 기준 최근 6개월에는 데이터가 없어 결과가 0일 수 있습니다."
    )
    # What the model says of its first reading's outcome (said.py), quoted.
    outcome = [
        Said(
            kind="first_reading",
            quote="오늘 기준 최근 6개월에는 데이터가 없어 결과가 0일 수 있습니다",
        ),
        Said(kind="first_reading", quote="오늘 기준 최근 6개월 주문이 있는 공급사"),
    ]
    spec = QuerySpec(
        answerable=True, reason=first, said=outcome,
        measures=[Measure(table="shop.orders", column="vendor_id", aggregation="count_distinct",
                          label="활성 공급사 수")],
        period_relative=RelativePeriod(relative="last_n_months", n=6),
        assumed_terms=[AssumedTerm(term="활성", meaning="오늘 기준 최근 6개월 주문이 있는 공급사")],
    )  # fmt: skip

    def run(_table, sql, *checked):
        return QueryResult(["m0"], [["79"] if "2025-" in sql else [None]], 0)

    # The word the reading assumed, answered by the person (else it is asked back first:
    # assumed_words).
    found = answering.answer(
        "활성 공급사는 몇 곳?", snapshot([orders]),
        client=FakeModel(spec.model_dump(mode="json")), model_id="m", run_sql=run,
        today=date(2026, 10, 22), check=False, count_to_the_data=True,
        answered=[{"term": "활성", "meaning": "주문이 있는 공급사"}],
    )  # fmt: skip
    assert found.status == "answered" and found.rows == [["79"]]
    assert "2025-09-21 기준" in found.message
    assert found.reason_shown == "'활성 공급사' 정의에 따라 활성 여부=true인 공급업체를 셉니다."
    assert "0일 수" not in found.spec.reason and "오늘 기준" not in found.spec.reason
    # An assumed word's meaning is kept whole rather than left empty (it may become a term).
    assert found.spec.assumed_terms[0].meaning
    shown = " ".join(str(n.params.get("text", "")) for n in found.notes if n.code == "text")
    assert "0일 수" not in shown and "데이터가 없어" not in shown
