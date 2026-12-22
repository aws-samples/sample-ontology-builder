"""A monthly bucket's presentation follows the current request, leaving the calculation intact."""

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.firewall import DataScope, visible
from core.query.month_display import (
    _asked,
    _format_sql,
    _source_names,
    displayed,
    stored_projection,
)
from core.query.requested_entity import entity_reply_words
from core.query.shown_values import NO_VALUE
from core.query.spec import QuerySpec

SITE = "studio.bookings"
SOURCE = column("booked_at", "date", "time", label="Booking date")
VIEW = snapshot([table(SITE, [SOURCE, column("fee", "bigint", "measure")])])
ASK = "List the fees by booking month."
SPEC = QuerySpec.model_validate(
    dict(
        answerable=True,
        dimensions=[
            dict(table=SITE, column="booked_at", label="Booking month", time_grain="month")
        ],
        measures=[dict(table=SITE, column="fee", label="Fees", aggregation="sum")],
        outputs=[
            dict(asked="booking month", column="Booking month"),
            dict(asked="fees", column="Fees"),
        ],
        sort=dict(by="measure", measure=0, descending=True),
    )
)


@pytest.mark.parametrize(
    "words",
    [
        "Format the month as YYYY-MM.",
        "Show the month as year-month instead.",
        "For the month, use the booking date, shown as year-month. Keep the top 3.",
        "월을 YYYY-MM로 표시해 주세요.",
        "YYYY-MM 형식으로 출력하세요.",
        "月をYYYY-MM形式で表示してください。",
        "YYYY-MM形式で表示",
    ],
)
def test_explicit_output_is_separate_from_the_date_used_to_group(words):
    assert _asked([words], {"Booking date"}, "Booking month")


@pytest.mark.parametrize(
    "words",
    [
        "By month I mean the calendar month of the booking date, written like «2031-09».",
        "For the month use the booking date, displayed like '2012-02'.",
        "The booking month must be formatted as year-month, like 2050-11.",
        "Each month should be displayed like 2027-01.",
        "Return the booking month like “2015-12”.",
        "각 월을 2031-09처럼 표시해 주세요.",
        "연월은 \u20182031-09\u2019처럼 출력하세요.",
        "各月を「2018-04」のように表示してください。",
    ],
)
def test_affirmative_month_format_exemplars(words):
    assert _asked([words], {"booking date"}, "Booking month")


@pytest.mark.parametrize(
    "words",
    [
        "By month I mean the calendar month of the arrival date, written like 2019-02.",
        "By month I mean the year and month of the other team's booking date, shown like 2019-02.",
        "Each month starting from 2019-02 should be shown.",
        "The note says “Each month should be displayed like 2019-02.”",
        "For the month use the booking date, written like 2019-02-01.",
        "For the month use the booking date, written like 2019-13.",
        "Show the booking month like 0000-03.",
        "Show the booking month like 2019-03 to 2019-08.",
        "Show the booking month like 2019-03, but include the day.",
        "Don't show the month like 2019-03. Each month should be shown as year-month.",
        "Print each transaction code like 2019-03.",
        "The bins are tagged 2019-03. Sort the months in order.",
        "2019-02처럼 표시해 주세요.",
        "월은 2019-02처럼 표시하지 마세요.",
        "2019-02のように表示してください。",
        "年月を2019-02のように表示しないでください。",
    ],
)
def test_unbound_or_conflicting_example_is_not_a_display_request(words):
    assert not _asked([words], {"booking date"}, "Booking month", {"reservations"})


@pytest.mark.parametrize(
    ("statement", "matches"),
    [
        (
            "(2) Yes, use the booking date for the month, shown as YYYY-MM (for example 2032-08).",
            True,
        ),
        ("Display each month as YYYY-MM (for instance, «2018-11»).", True),
        ("The booking month must be written as year-month (like '2041-02').", True),
        ("Define the month by the booking date, shown as year-month (like 2041-02).", True),
        ("Define the month by the arrival date, shown as year-month (like 2041-02).", False),
        ("Define the month by the booking date (like 2041-02).", False),
        ("Format the month as YYYY-MM (for example 2041-13).", False),
        ("Format the month as YYYY-MM (for example 0000-12).", False),
        ("Format the month as YYYY-MM (for example 2041-02-01).", False),
        ("Format the month as YYYY-MM (not 2041-02).", False),
        ("Format the month as YYYY-MM (for example 2041-02, except in winter).", False),
        ("Format the month as YYYY-MM (for example 2041-02/03).", False),
        ("Format the month as YYYY-MM (for example 2041-02) but print the day.", False),
        ("Use the arrival date for the month, shown as year-month (for example 2041-02).", False),
        ("Show the booking reference as YYYY-MM (for example 2041-02).", False),
        ("The catalogue shows months (for example 2041-02).", False),
        ("Filter by booking date (for example 2041-02).", False),
    ],
)
def test_parenthesized_display_examples_reference_only_the_requested_month(statement, matches):
    assert _asked([statement], {"Booking date"}, "Booking month") is matches


def test_example_display_retracted_later_but_separate_month_predicate_is_irrelevant():
    words = "Each month should be displayed like 2033-02."
    assert not _asked([words, "Don't display it that way."], {"booking date"}, "Month")
    assert not _asked([words, "Actually, do not use that month format."], {"booking date"}, "Month")
    assert not _asked(
        [words, "For this output, not 2033-02, but 02/2033."], {"booking date"}, "Month"
    )
    assert not _asked([words, "Use 02/2033 instead of 2033-02."], {"booking date"}, "Month")
    assert not _asked([words, "전체 날짜로 표시해 주세요."], {"booking date"}, "Month")
    assert not _asked([words, "日まで表示してください。"], {"booking date"}, "Month")
    assert _asked([words, "Include bookings from 2033-04."], {"booking date"}, "Month")


@pytest.mark.parametrize("bucket", ["year and month", "calendar month", "month"])
def test_owner_and_column_of_a_month_are_both_bound_to_visible_catalog(bucket):
    bookings = VIEW.tables[0].model_copy(update={"label": "Reservations and Billing"})
    room = table("studio.rooms", [column("booked_at", "date", "time", label="Booking date")])
    other = room.model_copy(update={"label": "Rooms"})
    fields, owners = _source_names(SPEC, snapshot([bookings, other]))

    def statement(owner):
        return (
            f"By month I mean the {bucket} of the {owner}'s booking date, "
            "written as year-month, like 2025-02."
        )

    assert _asked([statement("billing")], fields, "Month", owners)
    assert not _asked([statement("rooms")], fields, "Month", owners)
    overlap = other.model_copy(update={"label": "Credit and Billing"})
    fields, owners = _source_names(SPEC, snapshot([bookings, overlap]))
    assert not _asked([statement("billing")], fields, "Month", owners)


@pytest.mark.parametrize(
    "words",
    [
        "List the fees grouped by month.",
        "The month is stored as YYYY-MM.",
        "For the month, use the arrival date, shown as year-month.",
        "Do not show the month as YYYY-MM.",
        "Example: show the month as YYYY-MM.",
        "The manual says “Show the month as YYYY-MM.”",
        "Show the month as YYYY-MM-DD.",
        "Show the month as YYYY-MM.DD.",
        "Show the month as YYYY-MM.23.",
        "Show the month as YYYY-MM. Actually, use the full date.",
        "Show the registration ID as YYYY-MM.",
        "월을 YYYY-MM로 표시하지 마세요.",
        "月をYYYY-MM形式で表示しないでください。",
    ],
)
def test_storage_hints_examples_other_fields_and_conflicts_do_not_request_month_format(words):
    assert not _asked([words], {"Booking date"}, "Booking month")


@pytest.mark.parametrize(
    "revision",
    [
        "Use full dates instead.",
        "Actually, forget the format.",
        "No, show it as MM/YY.",
        "Actually, give only the month number.",
        "정정할게요. 일자까지 보여주세요.",
        "やはり日付全体を表示してください。",
    ],
)
def test_a_later_correction_is_not_an_affirmation_of_the_previous_format(revision):
    assert not _asked(["Show the month as YYYY-MM.", revision], {"Booking date"}, "Month")
    assert _asked(["Show the month as YYYY-MM.", "Keep the top 3."], {"Booking date"}, "Month")


def test_sql_reexecution_matches_table_and_retains_the_month_axis():
    db = loaded(
        VIEW, {SITE: [("2025-01-12", 12), ("2025-01-22", 7), ("2024-12-15", 53), (None, 4)]}
    )

    def run(_table, sql, *_args):
        data = db.execute(to_duckdb(sql))
        return QueryResult(
            [col[0] for col in data.description],
            [[str(c) if c is not None else None for c in row] for row in data.fetchall()],
            0,
            types=tuple(str(col[1]) for col in data.description),
        )

    def ask(meaning, spec=SPEC):
        return answer(
            ASK,
            VIEW,
            client=NoModel(),
            model_id="local",
            engine=Writes([spec]),
            run_sql=run,
            today=TODAY,
            answered=[dict(term="output month", meaning=meaning)],
            response_language="en",
        )

    try:
        raw = ask("Group the fees by month.")
        shown = ask("Show the month as YYYY-MM.")
        assert raw.status == shown.status == "answered"
        assert shown.rows == [["2024-12", "53"], ["2025-01", "19"], [NO_VALUE, "4"]]
        assert shown.column_types[0] == "varchar" and shown.column_types[1:] == raw.column_types[1:]
        assert shown.spec == raw.spec and shown.column_schema == raw.column_schema
        assert shown.written is None and stored_projection(shown)
        assert not stored_projection(raw.model_copy(update={"written": None}))
        replay = run(SITE, shown.sql)
        assert replay.rows == [["2024-12", "53"], ["2025-01", "19"], [None, "4"]]
        assert run(SITE, raw.sql).rows[1][0] == "2025-01-01"
        assert (
            displayed(
                raw,
                visible(VIEW, DataScope(denied_columns=frozenset({SITE + ".booked_at"}))),
                "Show the month as YYYY-MM.",
            )
            is raw
        )
        for chain in (None, []):
            with entity_reply_words(chain, question=ASK):
                assert displayed(raw, VIEW, "Show the month as YYYY-MM.") is raw

        # Shown in the order asked, the month second: still known as only shown so, or a
        # follow-up edits a spec that computes a date where the person reads a month.
        fees_first = SPEC.model_copy(update={"outputs": list(reversed(SPEC.outputs))})
        reordered = ask("Show the month as YYYY-MM.", fees_first)
        assert reordered.columns == ["Fees", "Booking month"]
        assert reordered.rows == [row[::-1] for row in shown.rows]
        assert run(SITE, reordered.sql).rows == [row[::-1] for row in replay.rows]
        assert stored_projection(reordered)
        renamed = reordered.sql.replace('"d0"', '"m0"')
        assert not stored_projection(reordered.model_copy(update={"sql": renamed}))
        # A comparison's count of groups not known to pass is one more column, after them.
        for spec in (SPEC, fees_first):
            above = QuerySpec.model_validate(
                {**spec.model_dump(), "compare": [dict(measure=0, op=">", value=20)]}
            )
            kept = ask("Show the month as YYYY-MM.", above)
            assert '"cmpu"' in kept.sql and stored_projection(kept)
            assert not stored_projection(ask("Group the fees by month.", above))
    finally:
        db.close()


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM ventes ORDER BY 1",
        "SELECT * FROM (SELECT day AS d0, visits AS m0 FROM visites) AS x JOIN extra ON true",
        "SELECT * FROM (SELECT day AS d0, visits AS d0 FROM visites) AS x ORDER BY 1",
        "SELECT * FROM (SELECT day AS d0, visits AS m0, price AS m1 FROM visites) AS x ORDER BY 1",
        "SELECT * FROM (SELECT * FROM visites) AS x ORDER BY 1",
        "SELECT * FROM (SELECT day AS d0, visits AS m0 FROM visites) AS x (other, d0) ORDER BY 1",
    ],
)
def test_star_projection_rejects_unproven_result_shapes(query):
    assert _format_sql(query, 2) is None


def test_rank_membership_and_chronological_order_remain_on_the_original_columns():
    import duckdb

    with duckdb.connect() as db:
        db.execute("CREATE TABLE visits(day DATE,n INT)")
        db.execute(
            "INSERT INTO visits VALUES ('2029-11-01',60),('2029-12-01',15),"
            "('2030-01-01',82),('2030-02-01',11)"
        )
        query = (
            "SELECT * FROM (SELECT day AS d0, n AS m0 FROM visits "
            "ORDER BY 2 DESC, 1 ASC LIMIT 2) AS chosen ORDER BY 1 ASC"
        )
        formatted = _format_sql(query, 2)
        assert formatted is not None
        assert db.execute(formatted.sql(dialect="duckdb")).fetchall() == [
            ("2029-11", 60),
            ("2030-01", 82),
        ]
        assert db.execute(query).fetchall()[0][0].isoformat() == "2029-11-01"


def test_date_type_after_a_visible_field_name():
    bookings = VIEW.tables[0]
    source = SOURCE.model_copy(update={"label": "Received on", "synonyms": ["Landed on"]})
    bookings = bookings.model_copy(update={"columns": [source, bookings.columns[1]]})
    words = "Use the received on date for the month, displayed as year-month."

    def matches(view, instruction=words):
        fields, owners = _source_names(SPEC, view)
        return _asked([instruction], fields, "Booking month", owners)

    assert matches(snapshot([bookings]))
    assert matches(snapshot([bookings]), words.replace("received", "landed"))
    assert not matches(snapshot([bookings]), words.replace("received", "ordered"))
    # A separately named field can belong to the same source, or to a joined table.
    other = column("received_on_date", "date", "time", label="Arrival")
    assert not matches(
        snapshot([bookings.model_copy(update={"columns": [*bookings.columns, other]})])
    )
    assert not matches(snapshot([bookings, table("studio.arrivals", [other])]))
    alternative = other.model_copy(update={"name": "alternative", "synonyms": ["Received on"]})
    assert not matches(snapshot([bookings, table("studio.arrivals", [alternative])]))
    numeric = source.model_copy(update={"type": "bigint", "role": "identifier"})
    assert not matches(snapshot([bookings.model_copy(update={"columns": [numeric]})]))


def test_shortened_multiword_date_label_requires_a_unique_documented_expansion():
    bookings = VIEW.tables[0]
    source = SOURCE.model_copy(
        update={"label": "Sched completion", "description": "Scheduled completion time."}
    )

    def matches(instruction, field=source, other=None):
        cols = [field, bookings.columns[1]]
        if other is not None:
            cols.append(other)
        view = snapshot([bookings.model_copy(update={"columns": cols})])
        fields, owners = _source_names(SPEC, view)
        return _asked([instruction], fields, "Booking month", owners)

    assign = "Use the scheduled completion date to define the month, shown as year-month."
    assert matches(assign)
    assert matches("For the month, yes, use the scheduled completion date, shown as year-month.")
    assert not matches(assign.replace("scheduled", "schedule"))
    assert not matches(assign, source.model_copy(update={"description": "Last update."}))
    assert not matches(
        assign, source.model_copy(update={"description": "Scheduled or scheduling time."})
    )
    other = column("finished_at", "date", "time", label="Scheduled completion")
    assert not matches(assign, other=other)
    assert not matches(
        assign, other=other.model_copy(update={"label": "Scheduled completion date"})
    )
    assert not matches(assign.replace("year-month", "YYYY-MM-DD"))
    assert not matches("Keep the scheduled completion date between 2025-01 and 2025-03.")
    assert not matches("The manual says: " + assign)
    assert not matches(assign + " Actually, use full dates instead.")
    assert not matches(assign + " Do not show the month.")


@pytest.mark.parametrize(
    "words, expected",
    [
        (["Yes, base the month on the delivery date and show it as year-month."], True),
        (["Base the month on delivery date and display it as YYYY-MM."], True),
        (["Base the month on the order date and show it as year-month."], False),
        (["Base the month on the delivery date and show it as YYYY-MM-DD."], False),
        (
            ["Base the month on the delivery date and show it as year-month.", "Scratch that."],
            False,
        ),
        (["Base the month on the delivery date and show orders as year-month."], False),
    ],
)
def test_active_format_clause_uses_the_selected_month_field(words, expected):
    assert _asked(words, {"delivery date"}, "Month") is expected


def test_owner_month_origin_must_resolve_to_its_visible_date():
    fields = {"delivery date"}
    owners = {"shipment"}
    phrase = "A shipment's month comes from its delivery date, shown as year-month."
    assert _asked([phrase], fields, "Month", owners)
    assert not _asked([phrase.replace("shipment", "payment")], fields, "Month", owners)
    assert not _asked([phrase.replace("delivery", "billing")], fields, "Month", owners)
    assert not _asked([phrase + " Actually, use the full date."], fields, "Month", owners)


@pytest.mark.parametrize(
    "words, expected",
    [
        ("Grouping by delivery date is fine, shown as year-month.", True),
        ("Delivery date is fine for the month. Show it as year-month, for example 2024-05.", True),
        ("Billing date is fine for the month. Show it as year-month, for example 2024-05.", False),
        (
            "Delivery date is fine for the month. Also show billing date. Show it as year-month.",
            False,
        ),
        (
            "Delivery date is fine for the month. Show it as year-month. "
            "Actually, use full dates instead.",
            False,
        ),
        ("The guide says delivery date is fine for the month. Show it as year-month.", False),
    ],
)
def test_adjacent_month_reference_binds_the_named_date(words, expected):
    assert _asked([words], {"delivery date"}, "Month") is expected
