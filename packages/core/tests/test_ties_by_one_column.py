"""Rows of two tables of one subject are tied where both name it by the same columns of it
(definition tables rows_in.tie, point.pick), whichever those are. One that holds its code and
one that holds its id name it by values that never meet: compared, nobody had rows elsewhere
and no date was found, whatever the tables held, so whose rows they are is refused. Unless the
analysis measured the two to hold the same values: there the code is the id. Synthetic tables
only."""

from datetime import timedelta
from itertools import permutations

import pytest
from test_query_semantics import _plain, _ran, column, snapshot
from test_same_rows import (
    BUYER,
    CODE,
    CUSTOMER,
    INVOICE,
    PAYER,
    filled,
    ident,
    joined,
    table,
    world,
)
from test_same_rows_alike import AMOUNT, READ_ON

from core.knowledge.model import SharedAxis
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    DatePoint,
    Dimension,
    During,
    Funnel,
    InnerQuery,
    Measure,
    QuerySpec,
    RowsHaving,
    RowsIn,
    Step,
    Window,
)

STAY = "d.stay"
ISSUED = ColumnRef(table=INVOICE, column="issued_on")
CAME = ColumnRef(table=STAY, column="came")
SAME = [("id", "id"), ("code", "code")]
APART = [("code", "id"), ("id", "code")]
# The column of the invoices that names their customer by its id, and by its code.
HOLDS = {"id": "buyer", "code": "buyer_code"}


def shop(invoices, stays):
    """Two invoices of each of 30 customers over five days; a stay long before them of each of
    the first twenty, and one among them of each of the first ten. `invoices`, `stays`: the
    customer's column each names its customer by."""
    known, rows = world(joins=({"id": BUYER, "code": CODE}[invoices],))
    invoice = known.table(INVOICE)
    dated = invoice.model_copy(
        update={"columns": [*invoice.columns, column("issued_on", "date", "time")]}
    )
    rows[INVOICE] = [(*row, READ_ON + timedelta(days=i % 5)) for i, row in enumerate(rows[INVOICE])]
    stay = table(
        STAY,
        [
            ident("id"),
            ident("customer"),
            column("came", "date", "time"),
            column("left", "date", "time"),
        ],
        key_columns=["id"],
        label="stay",
    )
    letter = {"id": "c", "code": "k"}[stays]
    rows[STAY] = [
        (f"s{n}", f"{letter}{who}", READ_ON + timedelta(days=came), READ_ON + timedelta(days=left))
        for n, (who, came, left) in enumerate(
            [*((i, -10, -8) for i in range(20)), *((i, 1, 3) for i in range(10))]
        )
    ]
    tables = [dated if t.id == INVOICE else t for t in known.tables]
    stayed = joined("stayed", STAY, CUSTOMER, ("customer", stays))
    return known.model_copy(
        update={"tables": [*tables, stay], "joins": [*known.joins, stayed]}
    ), rows


def ask(**more):
    return QuerySpec(answerable=True, **{"measures": [AMOUNT], "limit": 1000} | more)


def of_those(**more):
    return AMOUNT.model_copy(update={"label": "of those", **more})


def amount(kept):
    """What the invoices kept come to: each by its number, whose customer it is and its day."""
    return sum(i for i in range(60) if kept(i % 30, i % 5))


def days(start, end):
    """The mean of the days between two dates of each invoice, of those with both."""
    return Measure(
        table=INVOICE,
        aggregation="avg",
        label="days",
        between=Between(start=start, end=end, unit="day"),
    )


THOSE = RowsIn(table=STAY)
TWICE = RowsHaving(aggregation="count", op=">=", value=2)
BY_ID = Dimension(table=INVOICE, column="id", label="invoice")
WITHIN = RowsIn(table=STAY, date="came", of=ISSUED, start_days=-3, end_days=1)
SINCE_THE_LAST = Window(column=ISSUED, anchor=CAME, start_days=0, end_days=2)
OF_THE_STAY = DatePoint(table=STAY, column="came")
OF_THE_INVOICE = DatePoint(table=INVOICE, column="issued_on")
OF_THE_FIRST_TWENTY = [i for i in range(60) if i % 30 < 20]

# A question of each kind that reads another table's rows of the invoices' customers, and what
# it answers.
ROWS = {
    "those with": (ask(rows_in=[THOSE]), [(amount(lambda who, _: who < 20),)]),
    "those without": (
        ask(rows_in=[RowsIn(table=STAY, present=False)]),
        [(amount(lambda who, _: who >= 20),)],
    ),
    "those with two": (
        ask(rows_in=[RowsIn(table=STAY, having=TWICE)]),
        [(amount(lambda who, _: who < 10),)],
    ),
    "those whose stays are asked of by name": (
        ask(rows_in=[RowsIn(table=STAY, subject=CUSTOMER)]),
        [(amount(lambda who, _: who < 20),)],
    ),
    "those with one within days": (
        ask(rows_in=[WITHIN]),
        [(amount(lambda who, on: who < 10 and on >= 1),)],
    ),
    "one figure's": (
        ask(measures=[AMOUNT, of_those(rows_in=[THOSE])]),
        [(amount(lambda *_: True), amount(lambda who, _: who < 20))],
    ),
    "a breakdown": (
        ask(dimensions=[Dimension(table=INVOICE, column="", label="stayed", rows_in=THOSE)]),
        sorted([amount(lambda who, _: who < 20), amount(lambda who, _: who >= 20)]),
    ),
    "under an outer question": (
        ask(
            over=InnerQuery(measures=[AMOUNT], dimensions=[BY_ID], rows_in=[THOSE]),
            measures=[Measure(table="over", aggregation="sum", column="m0", label="all")],
        ),
        [(amount(lambda who, _: who < 20),)],
    ),
    "while they stay": (
        ask(during=During(column=ISSUED, table=STAY, start="came", end="left")),
        [(amount(lambda who, on: who < 10 and 1 <= on <= 3),)],
    ),
}
DATES = {
    "within days of the last": (
        ask(windows=[SINCE_THE_LAST]),
        [(amount(lambda who, on: who < 10 and 1 <= on < 3),)],
    ),
    "one figure's window": (
        ask(measures=[AMOUNT, of_those(window=SINCE_THE_LAST)]),
        [(amount(lambda *_: True), amount(lambda who, on: who < 10 and 1 <= on < 3))],
    ),
    "since the first": (
        ask(measures=[days(OF_THE_STAY, OF_THE_INVOICE)]),
        [(sum(10 + i % 5 for i in OF_THE_FIRST_TWENTY) / len(OF_THE_FIRST_TWENTY),)],
    ),
    "until the last": (
        ask(measures=[days(OF_THE_INVOICE, OF_THE_STAY.model_copy(update={"pick": "latest"}))]),
        [
            (
                sum((1 if i % 30 < 10 else -10) - i % 5 for i in OF_THE_FIRST_TWENTY)
                / len(OF_THE_FIRST_TWENTY),
            )
        ],
    ),
}


def answered(known, rows, spec):
    """The answer's rows, or the code the question is refused by."""
    try:
        planned = compile_plan(known, spec)
    except PlanRefusal as refusal:
        return refusal.code
    return [tuple(map(_plain, row)) for row in _ran(filled(known, rows), planned.sql)]


@pytest.mark.parametrize("asked", ROWS)
@pytest.mark.parametrize(("invoices", "stays"), APART)
def test_rows_that_name_their_customer_by_a_code_and_by_an_id_are_not_tied(invoices, stays, asked):
    """None had rows elsewhere, and every one was without."""
    assert answered(*shop(invoices, stays), ROWS[asked][0]) == "rows_in.tie"


@pytest.mark.parametrize("asked", DATES)
@pytest.mark.parametrize(("invoices", "stays"), APART)
def test_a_date_of_rows_that_name_their_customer_by_another_column_is_not_picked(
    invoices, stays, asked
):
    """No row had a date to be measured from: the answer was empty, or of no row."""
    assert answered(*shop(invoices, stays), DATES[asked][0]) == "point.tie"


@pytest.mark.parametrize("asked", {**ROWS, **DATES})
@pytest.mark.parametrize(("invoices", "stays"), SAME)
def test_rows_that_name_their_customer_by_one_column_are_tied_whichever_it_is(
    invoices, stays, asked
):
    spec, right = {**ROWS, **DATES}[asked]
    found = answered(*shop(invoices, stays), spec)
    if asked == "a breakdown":
        found = sorted(amount for *_, amount in found)
    assert found == [pytest.approx(row) for row in right]


def coded_as_ids(invoices, stays):
    """The shop, its customers' codes being their ids."""
    known, rows = shop(invoices, stays)
    rows[CUSTOMER] = [(who, who, *rest) for who, _, *rest in rows[CUSTOMER]]
    rows[INVOICE] = [(i, b, p, b, *rest) for i, b, p, _, *rest in rows[INVOICE]]
    rows[STAY] = [(s, who.replace("k", "c"), *rest) for s, who, *rest in rows[STAY]]
    return known, rows


def measured_alike(known, column_, other="customer", *, turned=False):
    """What the analysis found: a column of the invoices and one of the stays hold the same."""
    ends = [(INVOICE, column_), (STAY, other)]
    (mine, its), (theirs, other_) = reversed(ends) if turned else ends
    pair = {"table": mine, "column": its, "other_table": theirs, "other_column": other_}
    alike = SharedAxis(id="alike", shared=20, overlap=1.0, **pair)
    return known.model_copy(update={"shared_domains": [alike]})


@pytest.mark.parametrize("asked", {**ROWS, **DATES})
@pytest.mark.parametrize(("invoices", "stays"), APART)
def test_a_code_measured_to_hold_the_id_ties_the_rows_as_the_id_does(invoices, stays, asked):
    spec, right = {**ROWS, **DATES}[asked]
    known, rows = coded_as_ids(invoices, stays)
    for turned in (False, True):
        found = answered(measured_alike(known, HOLDS[invoices], turned=turned), rows, spec)
        if asked == "a breakdown":
            found = sorted(amount for *_, amount in found)
        assert found == [pytest.approx(row) for row in right]
    # Not measured, that they meet is not known; nor by what was measured of other columns.
    refused = "point.tie" if asked in DATES else "rows_in.tie"
    assert answered(known, rows, spec) == refused
    assert answered(measured_alike(known, "payer"), rows, spec) == refused
    assert answered(measured_alike(known, HOLDS[invoices], "id"), rows, spec) == refused


@pytest.mark.parametrize(("invoices", "stays"), [*SAME, *APART])
def test_the_customers_are_tied_to_each_by_the_column_it_names_them_by(invoices, stays):
    """Only two tables are compared by it: the customers hold both."""
    known, rows = shop(invoices, stays)
    count = Measure(table=CUSTOMER, aggregation="count", label="customers")
    for elsewhere, many in ((INVOICE, 30), (STAY, 20)):
        there = ask(measures=[count], rows_in=[RowsIn(table=elsewhere)])
        assert answered(known, rows, there) == [(many,)]
    lacking = ask(measures=[count], rows_in=[RowsIn(table=STAY, present=False)])
    assert answered(known, rows, lacking) == [(10,)]
    # The figures of the two by the customer they share, whom each reaches by its own.
    beside = ask(
        measures=[AMOUNT, Measure(table=STAY, aggregation="count", label="stays")],
        dimensions=[Dimension(table=CUSTOMER, column="name", label="who")],
    )
    of = {who: (paid, stays) for who, paid, stays in answered(known, rows, beside)}
    assert of["name 3"] == (3 + 33, 2) and of["name 12"] == (12 + 42, 1)


# ---- a subject of two columns -------------------------------------------------------------

UNIT, WORK, CHECK = "d.unit", "d.work", "d.check"
SITES = [(site, no) for site in ("north", "south") for no in range(12)]
BOTH = [("site", "site"), ("mark", "no")]


def unit_of(site, no):
    return {"site": site, "no": f"n{no}", "alias": f"a{no}", "town": f"{site} town"}


def units(*pairs):
    """Units known by their site and their number, each with an alias on its site and the
    site's town; two works on each, and a check of each of a site's first seven, which names
    its unit by `pairs`."""
    unit = table(
        UNIT,
        [ident(name) for name in unit_of("", 0)],
        role="dimension",
        key_columns=["site", "no"],
        key_verified=True,
    )
    hours, done = column("hours", "bigint", "measure"), column("done_on", "date", "time")
    work = table(WORK, [ident("id"), ident("site"), ident("no"), hours, done], key_columns=["id"])
    seen = column("seen_on", "date", "time")
    check = table(CHECK, [ident("id"), ident("site"), ident("mark"), seen], key_columns=["id"])
    known = snapshot(
        [unit, work, check],
        [
            joined("worked", WORK, UNIT, ("site", "site"), ("no", "no")),
            joined("checked", CHECK, UNIT, *pairs),
        ],
    )
    said = {"mark": "no", **dict(pairs)}
    rows = {UNIT: [tuple(unit_of(*at).values()) for at in SITES], WORK: [], CHECK: []}
    for i, (site, no) in enumerate(SITES * 2):
        rows[WORK].append((f"w{i}", site, f"n{no}", i, READ_ON + timedelta(days=i % 3)))
    for i, (site, no) in enumerate(SITES):
        if no < 7:
            its = unit_of(site, no)
            seen_on = READ_ON - timedelta(days=no)
            rows[CHECK].append((f"k{i}", its[said["site"]], its[said["mark"]], seen_on))
    return known, rows


HOURS = Measure(table=WORK, aggregation="sum", column="hours", label="hours")
CHECKED = ask(measures=[HOURS], rows_in=[RowsIn(table=CHECK, subject=UNIT)])
SINCE_A_CHECK = ask(
    measures=[
        Measure(
            table=WORK,
            aggregation="avg",
            label="days",
            between=Between(
                start=DatePoint(table=CHECK, column="seen_on", per=UNIT),
                end=DatePoint(table=WORK, column="done_on"),
            ),
        )
    ]
)
DONE_WHILE = ask(
    measures=[HOURS],
    during=During(
        column=ColumnRef(table=WORK, column="done_on"),
        table=CHECK,
        start="seen_on",
        end="seen_on",
        per=UNIT,
    ),
)


@pytest.mark.parametrize(
    "pairs", [[("site", "site"), ("mark", "alias")], [("site", "town"), ("mark", "no")]]
)
def test_a_subject_of_two_columns_named_by_another_for_one_of_them_is_not_tied(pairs):
    apart = units(*pairs)
    assert answered(*apart, CHECKED) == "rows_in.tie"
    assert answered(*apart, DONE_WHILE) == "rows_in.tie"
    assert answered(*apart, SINCE_A_CHECK) == "point.tie"


@pytest.mark.parametrize("pairs", list(permutations(BOTH)))
def test_a_subject_of_two_columns_named_by_both_is_tied_however_they_are_written(pairs):
    known, rows = units(*pairs)
    of = [i for i in range(48) if SITES[i % 24][1] < 7]
    assert answered(known, rows, CHECKED) == [(sum(of),)]
    assert answered(known, rows, DONE_WHILE) == [
        (sum(i for i in of if SITES[i % 24][1] == i % 3 == 0),)
    ]
    passed = [SITES[i % 24][1] + i % 3 for i in of]
    assert answered(known, rows, SINCE_A_CHECK) == [(pytest.approx(sum(passed) / len(passed)),)]


def test_a_subject_of_two_columns_named_by_one_of_them_is_not_tied():
    """The site alone is of no one unit."""
    known, rows = units(("site", "site"))
    assert answered(known, rows, CHECKED) == "rows_in.tie"
    assert answered(known, rows, SINCE_A_CHECK) == "point.tie"


# ---- the steps of a funnel ----------------------------------------------------------------


def step(label, table_=STAY, subject="customer", time="came"):
    return Step(label=label, table=table_, subject=subject, time=time)


def funnel(*steps):
    first = steps[0]
    return QuerySpec(
        answerable=True,
        funnel=Funnel(table=first.table, subject=first.subject, time=first.time, steps=list(steps)),
    )


def invoiced(by, label="invoiced"):
    return step(label, INVOICE, HOLDS[by], "issued_on")


STAYED = step("stayed")


def reached(known, rows, spec):
    """How many got to each step, or the code the question is refused by."""
    found = answered(known, rows, spec)
    return found if isinstance(found, str) else [many for _, _, many, _ in found]


@pytest.mark.parametrize(("invoices", "stays"), APART)
def test_steps_that_name_their_customer_by_a_code_and_by_an_id_are_of_no_one_customer(
    invoices, stays
):
    """None of those who stayed was ever invoiced after."""
    known, rows = shop(invoices, stays)
    for spec in (funnel(STAYED, invoiced(invoices)), funnel(invoiced(invoices), STAYED)):
        assert reached(known, rows, spec) == "funnel.step_subject"


@pytest.mark.parametrize(("invoices", "stays"), SAME)
def test_steps_that_name_their_customer_by_one_column_are_followed_whichever_it_is(invoices, stays):
    known, rows = shop(invoices, stays)
    assert reached(known, rows, funnel(STAYED, invoiced(invoices))) == [20, 20]
    # Of those invoiced, who stayed on that day or after it.
    late = {i % 30 for i in range(60) if i % 30 < 10 and i % 5 <= 1}
    assert reached(known, rows, funnel(invoiced(invoices), STAYED)) == [30, len(late)]


def test_a_step_is_held_to_every_one_before_it():
    known, rows = shop("id", "id")
    both = known.model_copy(
        update={"joins": [*known.joins, joined(CODE, INVOICE, CUSTOMER, ("buyer_code", "code"))]}
    )
    again = funnel(STAYED, invoiced("id"), invoiced("code", "invoiced again"))
    with pytest.raises(PlanRefusal) as error:
        compile_plan(both, again)
    assert error.value.code == "funnel.step_subject"
    assert error.value.params == {
        "step": "invoiced again",
        "other": "stayed",
        "table_label": "customer",
        "column_label": "code",
        "other_label": "id",
    }
    # Of one table's rows too: the same invoice's code and id are of one customer.
    assert reached(both, rows, funnel(invoiced("id"), invoiced("code"))) == "funnel.step_subject"
    # Nothing is known of the first step's: the second and the third are apart.
    unknown = both.model_copy(update={"joins": [j for j in both.joins if j.id != "stayed"]})
    assert reached(unknown, rows, again) == "funnel.step_subject"
    assert reached(both, rows, funnel(STAYED, invoiced("id"), invoiced("id", "again"))) == [
        20,
        20,
        0,
    ]


def test_two_columns_of_one_table_that_hold_one_column_s_values_are_followed():
    known, rows = shop("id", "id")
    paid = joined(PAYER, INVOICE, CUSTOMER, ("payer", "id"))
    known = known.model_copy(update={"joins": [*known.joins, paid]})
    # Its second invoice, of the same day.
    later = Condition(table=INVOICE, column="amount", op=">=", value="30")
    then = step("paid", INVOICE, "payer", "issued_on").model_copy(update={"filters": [later]})
    assert reached(known, rows, funnel(invoiced("id"), then)) == [30, 30]


def test_steps_not_known_to_name_a_customer_by_two_columns_are_counted_as_they_are():
    known, rows = shop("code", "id")
    spec = funnel(STAYED, invoiced("code"))

    def stay_joins(*joins):
        kept = [j for j in known.joins if j.id != "stayed"]
        return known.model_copy(update={"joins": [*kept, *joins]})

    by_id = joined("stayed", STAY, CUSTOMER, ("customer", "id"))
    # Nothing is known of what the stays name.
    assert reached(stay_joins(), rows, spec) == [20, 0]
    # Another parent's column: whether one is the other is not known.
    elsewhere = joined("stayed", STAY, "d.region", ("customer", "id"))
    assert reached(stay_joins(elsewhere), rows, spec) == [20, 0]
    # A pair of columns together, neither naming a customer alone.
    paired = joined("stayed", STAY, CUSTOMER, ("customer", "id"), ("id", "region"))
    assert reached(stay_joins(paired), rows, spec) == [20, 0]
    # One of a dictionary's groups: its code names a row there only among the group's.
    grouped = joined(
        "stayed", STAY, CUSTOMER, ("customer", "id"), parent_conditions=[("region", "r1")]
    )
    assert reached(stay_joins(grouped), rows, spec) == [20, 0]
    # The rows that hold a customer's id hold its code there too: one column names both.
    also = joined("stayed_code", STAY, CUSTOMER, ("customer", "code"))
    assert reached(stay_joins(by_id, also), rows, spec) == [20, 0]


def test_steps_measured_to_hold_the_same_values_are_followed():
    """The customers' codes are their ids: the analysis found the two columns' values alike."""
    known, rows = coded_as_ids("code", "id")
    known = measured_alike(known, "buyer_code")
    assert reached(known, rows, funnel(STAYED, invoiced("code"))) == [20, 20]
