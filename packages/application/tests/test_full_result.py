"""Every row of an answer the screen cut, in a file (application/questions/full_result.py): the
answers here are made by the product's own paths over a database, kept as it keeps them, and run
again by the run that makes the file. What is in it is held to the data and to the screen's rows;
who gets it, to what they may read."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from full_result_world import (
    EACH_ORDER_SQL,
    NOW,
    ORDERS,
    ROWS,
    SHOPS,
    World,
    by,
    each_order,
    figure,
    fill,
    knowledge,
    order_row,
    rows_of,
    screens_own,
)

from application.knowledge.evaluation_results import whole_rows
from application.questions import full_result
from application.questions.answer_scope import SOURCE, within_scope
from application.questions.full_result import NotGiven
from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge, TermRef, ValueLabel
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import RowScope
from core.query.shown_values import NO_VALUE
from core.query.spec import AskedOutput, Top

LEFT_OUT = (
    "INSERT INTO shop.orders VALUES (999999, DATE '2025-01-01', '1', 'P', 'left out', 9, 9, 'Y')"
)
RULE_HIDDEN = DataScope(denied_columns=frozenset({f"{ORDERS}.is_test"}))
THREE_STATES = DataScope(
    rows=(RowScope(values=frozenset({"P", "R", "X"}), table=ORDERS, column="state"),)
)


@pytest.fixture
def db():
    with duckdb.connect(config={"threads": 1}) as opened:
        fill(opened)
        yield opened


def by_path(world, path, monkeypatch):
    if path == "queryspec":
        return world.answered(each_order())
    return world.ontop() if path == "ontop" else world.direct(monkeypatch)


@pytest.mark.parametrize("rule", [False, True])
@pytest.mark.parametrize("path", ["queryspec", "ontop", "direct"])
def test_the_file_is_the_screens_own_and_goes_on_to_the_last_row(db, monkeypatch, path, rule):
    if rule:
        db.execute(LEFT_OUT)
    world = World(db, knowledge(rule=rule))
    made = by_path(world, path, monkeypatch)
    assert made.engine == path
    assert len(made.rows) == 1000 and made.total_rows == ROWS
    world.kept(made)

    text = world.made()
    # To the byte what the screen writes of the rows it holds, and then the rest.
    assert text.startswith(screens_own(made) + "\n")
    head, rows = rows_of(text)
    assert head == made.columns
    assert len(rows) == made.total_rows == world.questions.get("p", "q").full_result.rows

    # Each order once, as the data has it, and the one the knowledge leaves out never.
    held = [orders_cells(head, order_row(int(row[column_of(head, "order")]))) for row in rows]
    assert rows == held
    orders = [int(row[column_of(head, "order")]) for row in rows]
    assert sorted(orders) == list(range(ROWS))


def column_of(head, title):
    return [c.lower() for c in head].index(title)


def orders_cells(head, order):
    """An order's line, as a spreadsheet reads it back."""
    shop = order["Shop"]
    said = {
        **{name.lower(): in_a_cell(order[name] or NO_VALUE) for name in ("Shop", "State", "Memo")},
        **{name.lower(): order[name] for name in ("Order", "Amount", "Serial")},
        "total": order["Amount"],
        "state name": {"P": 'Paid, "in full"', "R": "'=Returned"}.get(order["State"], ""),
        "shop name": f"Shop, {shop}" if shop not in (None, "49") else "",
    }
    return [said[title.lower()] for title in head]


def in_a_cell(text):
    """Words as they are read back: those a spreadsheet would run have an apostrophe before."""
    return f"'{text}" if text[0] in "=-" else text


def test_a_keys_name_is_read_for_the_rows_past_those_shown_too(db, monkeypatch):
    world = World(db)
    sql = "SELECT t.id, t.shop_id, COUNT(*) AS n FROM shop.orders t GROUP BY 1, 2 ORDER BY 1"
    made = world.direct(monkeypatch, sql)
    assert made.columns == ["id", "shop_id", "Shop name", "n"]
    world.kept(made)
    text = world.made()
    assert text.startswith(screens_own(made) + "\n")
    _, rows = rows_of(text)
    # The last order's shop has a name; a key of no shop, and an order of none, have not.
    assert rows[1448] == ["1448", "48", "Shop, 48", "1"]
    assert rows[1449] == ["1449", "49", "", "1"]
    assert rows[97 * 15] == ["1455", NO_VALUE, "", "1"]
    # The names were read once, whole, not a thousand keys at a time.
    assert [sql.count("shop_name") for sql in world.asked] == [1, 0]


def test_the_columns_are_titled_as_the_screen_titles_them(db):
    world = World(db)
    made = world.answered(each_order())
    world.kept(made)
    titles = ["주문", "상태", "상태 이름", "메모, 비고", "=금액", "일련번호"]
    text = world.made(titles)
    assert text.startswith(screens_own(made, titles) + "\n")
    assert rows_of(text)[0] == ["주문", "상태", "상태 이름", "메모, 비고", "'=금액", "일련번호"]


@pytest.mark.parametrize("scope", [EVERYTHING, RULE_HIDDEN], ids=["rule seen", "rule hidden"])
def test_the_question_listed_its_columns_in_another_order(db, scope):
    db.execute(LEFT_OUT)
    world = World(db, knowledge(rule=True))
    world.scope = scope
    order = ["Serial", "Memo", "Amount", "Order"]
    made = world.answered(
        each_order(
            dimensions=[by("id", "Order"), by("memo", "Memo")],
            outputs=[AskedOutput(asked=title.lower(), column=title) for title in order],
        )
    )
    assert made.columns == order
    world.kept(made)
    text = world.made()
    assert text.startswith(screens_own(made) + "\n")
    _, rows = rows_of(text)
    assert len(rows) == ROWS and "999999" not in {row[3] for row in rows}


@pytest.mark.parametrize(
    ("spec", "said"),
    [
        # The first 1,000 by a figure, as many as are shown: all that was asked.
        ({"top": Top(n=1000)}, full_result.NOT_CUT),
        ({"dimensions": [by("state", "State")]}, full_result.NOT_CUT),
        # A series past the screen keeps its newest.
        (
            {
                "dimensions": [by("day", "Day", time_grain="day")],
                "measures": [figure("serial", "max", "Serial")],
            },
            full_result.SELECTED,
        ),
    ],
)
def test_a_spec_that_chose_its_rows_or_showed_them_all_is_not_run_again(db, spec, said):
    world = World(db)
    refused_unread(world, world.answered(each_order(**spec)), said)


def test_an_answer_cut_under_the_questions_own_number_keeps_it(db):
    world = World(db)
    made = world.answered(each_order())
    refused_unread(
        world,
        made.model_copy(update={"spec": each_order(top=Top(n=1000))}),
        full_result.SELECTED,
    )


def refused_unread(world, made, said):
    """Asked for all of it, refused so, with no query run and no run begun."""
    world.kept(made)
    world.asked.clear()
    with pytest.raises(NotGiven) as refused:
        world.ask()
    assert str(refused.value) == said
    assert world.asked == [] and world.questions.get("p", "q").full_result is None


@pytest.mark.parametrize(
    ("sql", "written", "said"),
    [
        # Its writer chose how many: 1,200 of 1,500, or just those the screen shows.
        (EACH_ORDER_SQL + " LIMIT 1200", {}, full_result.UNPROVED),
        (EACH_ORDER_SQL + " LIMIT 1001", {}, full_result.UNPROVED),
        (EACH_ORDER_SQL + " LIMIT 1000", {}, full_result.NOT_CUT),
        (EACH_ORDER_SQL + " OFFSET 100", {}, full_result.UNPROVED),
        # "The latest 1,000 days", kept inside the screen's cap.
        (
            "SELECT t.day AS d, SUM(t.serial) AS n FROM shop.orders t GROUP BY t.day",
            {"time_axis": "d"},
            full_result.SELECTED,
        ),
    ],
)
def test_sql_that_chose_its_rows_is_not_run_without_its_limit(db, monkeypatch, sql, written, said):
    world = World(db)
    made = world.direct(monkeypatch, sql, **written)
    assert len(made.rows) == 1000
    refused_unread(world, made, said)


def test_rows_never_counted_past_those_shown_prove_nothing(db, monkeypatch):
    world = World(db)
    made = world.direct(monkeypatch)
    refused_unread(world, made.model_copy(update={"total_rows": None}), full_result.UNPROVED)
    # Counted, and more than a file holds: said before any query runs.
    many = made.model_copy(update={"total_rows": full_result.ROWS_MOST + 1})
    refused_unread(world, many, full_result.TOO_LARGE)


@pytest.mark.parametrize("path", ["queryspec", "direct"])
def test_one_held_to_some_rows_is_given_those_alone(db, monkeypatch, path):
    world = World(db)
    world.scope = THREE_STATES
    made = by_path(world, path, monkeypatch)
    assert made.total_rows == 1125
    world.kept(made)
    text = world.made()
    assert text.startswith(screens_own(made) + "\n")
    head, rows = rows_of(text)
    assert len(rows) == 1125
    assert {row[column_of(head, "state")] for row in rows} == {"P", "R", "X"}


def test_what_the_person_was_not_shown_is_left_out_of_the_file_too(db):
    db.execute(LEFT_OUT)
    world = World(db, knowledge(rule=True))
    world.scope = RULE_HIDDEN
    made = world.answered(each_order())
    assert "is_test" not in made.sql and "rows.hidden_rule" in {n.code for n in made.notes}
    world.kept(made)
    _, rows = rows_of(world.made())
    assert len(rows) == ROWS and "999999" not in {row[0] for row in rows}
    [ran] = world.asked
    assert "is_test" in ran


def test_a_default_the_person_may_not_see_holds_the_file_to_its_rows_too(db):
    ours = TermKnowledge(
        term="our shops",
        meaning="the shops of ours",
        refers=[TermRef(table=ORDERS, column="shop_id", values=[str(i) for i in range(40)])],
        default_filter=True,
        source="test",
        added_by="owner",
        added_at=NOW,
    )
    world = World(db, knowledge(terms=[ours]))
    world.scope = DataScope(denied_columns=frozenset({f"{ORDERS}.shop_id"}))
    made = world.answered(each_order())
    assert "shop_id" not in made.sql and made.total_rows == 1187
    world.kept(made)
    _, rows = rows_of(world.made())
    assert len(rows) == 1187
    assert not {int(row[0]) % 50 for row in rows} & set(range(40, 50))


def test_a_path_that_cannot_leave_a_hidden_rules_rows_out_gives_no_file(db):
    """Ontop's SQL ran with the rule and is kept without it: what is kept would count them."""
    db.execute(LEFT_OUT)
    world = World(db, knowledge(rule=True))
    world.scope = RULE_HIDDEN
    made = world.ontop()
    assert "999999" not in {row[0] for row in made.rows} and "is_test" not in made.sql
    refused_unread(world, made, full_result.UNPROVED)
    # Were its rows counted, the run itself would refuse.
    world.kept(made.model_copy(update={"total_rows": ROWS}))
    assert ended_without_a_file(world) == full_result.NOT_READABLE


def ended_without_a_file(world, *, read=False):
    """The run asked for, and why it made no file; `read`: only once its query had run."""
    question, new = world.ask()
    assert new
    result = world.run(question)
    assert result.status == "failed" and world.files.items == {}
    assert bool(world.asked) is read, world.asked
    return result.error


@pytest.mark.parametrize(
    "narrowed",
    [
        DataScope(tables=frozenset({SHOPS})),
        DataScope(denied_columns=frozenset({f"{ORDERS}.memo"})),
        THREE_STATES,
        DataScope(rows=(RowScope(values=frozenset({"1"}), table=ORDERS, column="shop_id"),)),
    ],
    ids=["table", "column", "rows", "another rule of rows"],
)
def test_one_who_may_read_less_since_gets_no_file(db, narrowed):
    world = World(db)
    question = world.kept(world.answered(each_order()))
    asked, _ = world.ask()
    # Narrowed once it was asked for, before its run read anything.
    world.scope = narrowed
    result = world.run(asked)
    assert (result.status, result.error) == ("failed", full_result.NOT_READABLE)
    assert world.asked == [] and world.files.items == {}
    # And the answer itself is not theirs to read: nor is one asked for anew, made.
    assert within_scope(question, world.scope, world.runner.relations("p")).withheld
    assert ended_without_a_file(world) == full_result.NOT_READABLE


def test_a_file_made_before_their_scope_changed_is_not_given_after(db):
    world = World(db)
    world.scope = THREE_STATES
    world.kept(world.answered(each_order()))
    assert len(rows_of(world.made())[1]) == 1125
    [held] = world.files.items
    # They read every row now: the file of some is not all they may read.
    world.scope = EVERYTHING
    question = world.questions.get("p", "q")
    assert full_result.state_of(question, world.scope, world.files).status == "none"
    assert len(rows_of(world.made())[1]) == ROWS
    assert held not in world.files.items
    # Nor is that one given to who reads some of it.
    world.scope = THREE_STATES
    question = world.questions.get("p", "q")
    assert full_result.state_of(question, world.scope, world.files).status == "none"


def test_an_answer_no_longer_there_gives_no_file(db):
    world = World(db)
    world.kept(world.answered(each_order()))
    asked, _ = world.ask()
    kept = world.questions.get("p", "q")
    world.questions.put(kept.model_copy(update={"answer": None, "status": "failed"}))
    result = world.run(asked)
    assert (result.status, result.error) == ("failed", full_result.NOT_READABLE)
    with pytest.raises(NotGiven, match="not_readable"):
        world.ask()
    assert world.files.items == {} and world.asked == []


def test_an_answer_withdrawn_with_the_document_it_was_read_by_gives_no_file(db):
    """Even to one who reads all of the data: the document's edition is no longer the project's."""
    world = World(db)
    made = world.answered(each_order())
    read_by = {"document:guide#analysis-1/orders.amount": "edition-1"}
    question = world.kept(made.model_copy(update={"document_definitions": read_by}))
    assert within_scope(question, EVERYTHING, world.runner.relations("p")).withheld == SOURCE
    assert ended_without_a_file(world) == full_result.NOT_READABLE


def test_another_answer_since_is_not_the_one_asked_for(db):
    world = World(db)
    world.kept(world.answered(each_order()))
    asked, _ = world.ask()
    kept = world.questions.get("p", "q")
    other = world.answered(each_order(measures=[figure("serial", "sum", "Serial")]))
    world.questions.put(kept.model_copy(update={"answer": other}))
    assert world.run(asked).error == full_result.NOT_READABLE
    # Asked for again, it is of the answer there is.
    assert rows_of(world.made())[0] == ["Order", "State", "State name", "Memo", "Serial"]


def test_a_code_named_otherwise_since_is_named_as_the_answer_shows_it(db):
    world = World(db)
    made = world.answered(each_order())
    world.kept(made)
    renamed = world.known.model_copy(deep=True)
    renamed.table(ORDERS).columns[3].value_labels["P"] = ValueLabel(meaning="Settled")
    world.publish(renamed)
    text = world.made()
    assert text.startswith(screens_own(made) + "\n") and "Settled" not in text


def test_rows_left_out_by_another_rule_since_are_not_run_as_they_were(db):
    db.execute(LEFT_OUT)
    world = World(db, knowledge(rule=True))
    world.kept(world.answered(each_order()))
    world.publish(leaving_out("N"))
    assert ended_without_a_file(world) == full_result.NOT_READABLE


def test_a_rule_they_may_not_see_holds_the_file_as_it_is_now(db):
    """The SQL they were shown says nothing of the rule: run again, it is the knowledge's own."""
    db.execute(LEFT_OUT)
    world = World(db, knowledge(rule=True))
    world.scope = RULE_HIDDEN
    world.kept(world.answered(each_order()))
    world.publish(leaving_out("N"))
    assert [row[0] for row in rows_of(world.made())[1]] == ["999999"]
    # Left out by none now, though the answer says that some were: not run without it.
    world.publish(knowledge())
    world.questions.put(world.questions.get("p", "q").model_copy(update={"full_result": None}))
    world.files.items.clear()
    assert ended_without_a_file(world) == full_result.NOT_READABLE


def leaving_out(value):
    changed = knowledge(rule=True)
    changed.table(ORDERS).columns[7].excludes_rows_when = value
    return changed


def test_a_table_the_knowledge_holds_no_more_is_not_read(db):
    world = World(db)
    world.kept(world.answered(each_order()))
    without = knowledge()
    world.publish(without.model_copy(update={"tables": without.tables[1:], "joins": []}))
    assert ended_without_a_file(world) == full_result.NOT_READABLE


def test_columns_that_cannot_be_laid_out_as_shown_cost_no_query(db):
    world = World(db)
    made = world.answered(each_order())
    renamed = made.model_copy(update={"columns": ["Order", "State", "?", "Memo", "Amount", "n"]})
    world.kept(renamed)
    assert ended_without_a_file(world) == full_result.UNLIKE


def test_an_evaluation_reads_the_same_rows_by_its_own_means(db):
    """The one function a stored answer's every row is had by (evaluation_results.whole_rows):
    the scorer's copy of the data here, the person's query in the run above."""
    world = World(db)
    made = world.answered(each_order())
    ran = []

    def of_ones_own(sql):
        ran.append(sql)
        found = db.execute(sql)
        return QueryResult([c[0] for c in found.description], found.fetchall(), 0)

    whole = whole_rows(made, of_ones_own)
    assert len(whole.rows) == made.total_rows and "LIMIT" not in ran[0]
    few = world.answered(each_order(dimensions=[by("state", "State")]))
    chosen = made.model_copy(update={"spec": each_order(top=Top(n=1000))})
    assert whole_rows(few, of_ones_own) is None and whole_rows(chosen, of_ones_own) is None
    assert len(ran) == 1
