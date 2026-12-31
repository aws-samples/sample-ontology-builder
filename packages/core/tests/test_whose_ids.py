"""An answer's ids held against what the same words show in the other answers of its request
(query/whose_ids.py): the ranks of orders by the score of their deliveries, whose ids stand under
"order ID". Synthetic: an order has one delivery or several, and the two ids sort opposite ways."""

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path as FilePath
from typing import Any

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import Concept, ConceptBinding, KnowledgeSnapshot
from core.query import whose_ids
from core.query.answer import ID_OF_ANOTHER, answer
from core.query.asked_words import asked as asked_words
from core.query.direct import DOUBTED_SAID, answer_directly
from core.query.path import Path, PathAnswer
from core.query.spec import QuerySpec
from core.query.whose_ids import answers_beside, of_another

sys.path.insert(0, str(FilePath(__file__).parent))
from test_doubted_sql_again import Model, said_back
from test_query_semantics import _plain, _ran, column, join, loaded, table

ORDERS, DELIVERIES, BUYERS = "shop.orders", "shop.deliveries", "shop.buyers"
TABLES = [
    table(ORDERS, [
        column("order_no", "varchar", "identifier"), column("buyer_no", "varchar", "identifier"),
        column("placed", "date", "time"),
    ], key_columns=["order_no"], label="Order"),
    table(DELIVERIES, [
        column("delivery_no", "varchar", "identifier"), column("order_no", "varchar", "identifier"),
        column("score", "bigint", "measure"),
    ], key_columns=["delivery_no"], label="Delivery"),
    table(BUYERS, [
        column("buyer_no", "varchar", "identifier"), column("city", "varchar", "dimension"),
    ], key_columns=["buyer_no"], label="Buyer"),
]  # fmt: skip
JOINS = [
    join(DELIVERIES, ORDERS, ("order_no", "order_no")),
    join(ORDERS, BUYERS, ("buyer_no", "buyer_no")),
]
KNOWN = KnowledgeSnapshot(
    project_id="p", version=1, created_at="2026-01-01T00:00:00Z", tables=TABLES, joins=JOINS,
    metrics=[], concepts=[], code_domains=[], analysis_runs=[], base_language="en",
)  # fmt: skip
# The later an order's id, the earlier its delivery's; one order has two deliveries.
ROWS = {
    ORDERS: [("o1", "b1", "2026-01-01"), ("o2", "b2", "2026-01-02"), ("o3", "b1", "2026-01-03")],
    DELIVERIES: [("d9", "o1", 5), ("d8", "o2", 5), ("d7", "o3", 3), ("d6", "o3", 2)],
    BUYERS: [("b1", "north"), ("b2", "south")],
}
QUESTION = "The rank of each order by its delivery score, equal scores by order ID"
BY_DELIVERY = (
    'SELECT d.delivery_no AS "order ID", SUM(d.score) AS score, '
    "ROW_NUMBER() OVER (ORDER BY SUM(d.score) DESC, d.delivery_no) AS rank "
    "FROM shop.deliveries d JOIN shop.orders o ON d.order_no = o.order_no GROUP BY 1 ORDER BY 3"
)
BY_ORDER = BY_DELIVERY.replace("d.delivery_no", "o.order_no")
COLUMNS = ["order ID", "score", "rank"]


@dataclass
class Shown:
    """Another answer: what it lists, its SQL, or its spec."""

    sql: str = ""
    columns: tuple[str, ...] = ()
    spec: QuerySpec | None = None
    engine: str = "direct"


def listed(**by_word: str) -> Shown:
    """An answer whose spec lists ids of the deliveries by these words, each a table.column."""
    dimensions = []
    for word, at in by_word.items():
        at_table, _, name = at.rpartition(".")
        dimensions.append({"table": at_table, "column": name, "label": word.replace("_", " ")})
    spec = {
        "answerable": True,
        "measures": [{"table": DELIVERIES, "aggregation": "count", "label": "deliveries"}],
        "dimensions": dimensions,
    }
    return Shown(spec=QuerySpec.model_validate(spec), engine="queryspec")


BOTH = listed(order_ID=f"{ORDERS}.order_no", delivery_ID=f"{DELIVERIES}.delivery_no")
ORDER_ALONE = listed(order_ID=f"{ORDERS}.order_no")


def mixed(sql: str, *others: Shown, known=KNOWN, question=QUESTION, columns=COLUMNS):
    with answers_beside(lambda: others):
        return of_another(known, question, sql, columns)


def test_another_thing_s_ids_under_a_word_of_the_request_are_told_from_its_other_answers():
    found = mixed(BY_DELIVERY, BOTH)
    assert found is not None and found.apart == "delivery ID"
    assert (found.shown.column, found.shown.whose) == ("deliveries.delivery_no", "Delivery")
    assert (found.meant.column, found.meant.whose) == ("orders.order_no", "Order")
    # The column of the SQL's own tables to show instead: the thing's own table's.
    assert found.instead == "orders.order_no"
    for words in ("'order ID'", "orders.order_no(Order)", "deliveries.delivery_no(Delivery)"):
        assert words in found.said
    # Where no other answer shows this id by a word of its own, the word may be of both.
    alone = mixed(BY_DELIVERY, ORDER_ALONE)
    assert "'delivery ID'(으)로 보입니다" in found.said
    assert alone is not None and alone.apart == "" and "다른 결과는" not in alone.said
    # The two words may be of two answers: that one names this id is what tells them apart.
    delivery = listed(delivery_ID=f"{DELIVERIES}.delivery_no")
    assert mixed(BY_DELIVERY, ORDER_ALONE, delivery) == found
    # Read where the orders' own table is not: by the deliveries' reference to them.
    direct = 'SELECT delivery_no AS "order ID", score FROM shop.deliveries'
    assert mixed(direct, BOTH, columns=["order ID", "score"]).instead == "deliveries.order_no"


@pytest.mark.parametrize(
    "sql, others",
    [
        # The id asked, from its own table or by a reference to it; no other answer, or none of it.
        (BY_ORDER, [BOTH]),
        (BY_DELIVERY.replace("d.delivery_no", "d.order_no"), [BOTH]),
        (BY_DELIVERY, []),
        (BY_DELIVERY, [listed(delivery_ID=f"{DELIVERIES}.delivery_no")]),
        # Another answer uses the word of this id too.
        (BY_DELIVERY, [BOTH, listed(order_ID=f"{DELIVERIES}.delivery_no")]),
        # What it shows is no id as it is stored, or is not to be told.
        (BY_DELIVERY.replace("d.delivery_no", "UPPER(d.delivery_no)"), [BOTH]),
        (BY_DELIVERY.replace("d.delivery_no", "d.score"), [BOTH]),
        ("not a query (", [BOTH]),
        (BY_DELIVERY.replace(', ROW_NUMBER', ', 1, ROW_NUMBER'), [BOTH]),
        # Another answer that shows none.
        (BY_DELIVERY, [Shown(sql="SELECT COUNT(*) FROM shop.orders", columns=("orders",))]),
        (BY_DELIVERY, [Shown(sql="not a query (", columns=("order ID",))]),
    ],
)  # fmt: skip
def test_an_id_that_is_the_one_asked_or_is_not_told_apart_is_let_be(sql, others):
    assert mixed(sql, *others) is None


def test_only_a_word_the_question_says_is_held_and_other_answers_are_read_for_one_alone():
    assert mixed(BY_DELIVERY, BOTH, question="Rank them by delivery score") is None
    read = []
    with answers_beside(lambda: read.append(1) or [BOTH]):
        assert of_another(KNOWN, "Rank them", BY_DELIVERY, COLUMNS) is None and read == []
        assert of_another(KNOWN, QUESTION, BY_DELIVERY, COLUMNS) is not None and read == [1]
    assert of_another(KNOWN, QUESTION, BY_DELIVERY, COLUMNS) is None  # there are no others


def test_another_answer_is_read_by_the_sql_that_wrote_it_and_through_a_cast():
    sql = (
        "SELECT CAST(o.order_no AS VARCHAR) AS a, d.delivery_no AS b FROM shop.deliveries d "
        "JOIN shop.orders o ON d.order_no = o.order_no"
    )
    other = Shown(sql=sql, columns=("Order ID", "delivery ID"))
    found = mixed(BY_DELIVERY, other)
    assert found is not None and found.apart == "delivery ID"
    # A spec another path was asked after says nothing of what that path's SQL shows.
    other.spec = listed(order_ID=f"{DELIVERIES}.delivery_no").spec
    assert mixed(BY_DELIVERY, other) == found


def test_a_copy_of_a_table_is_not_held_to_the_ids_of_another():
    """One part a region: each shows its own table's ids by one word."""
    east = [t.model_copy(update={"id": f"east.{t.name}", "database": "east"}) for t in TABLES]
    lead = join("east.deliveries", "east.orders", ("order_no", "order_no"))
    known = KNOWN.model_copy(update={"tables": [*TABLES, *east], "joins": [*JOINS, lead]})
    sql = BY_ORDER.replace("shop.", "east.")
    assert mixed(sql, BOTH, known=known) is None
    assert mixed(BY_DELIVERY.replace("shop.", "east."), BOTH, known=known) is None


def test_a_thing_is_the_concept_its_column_names_one_of_wherever_it_is_kept():
    """Two tables' ids that no join leads between, of one concept: one thing."""
    bindings = [
        ConceptBinding(table=ORDERS, columns=["order_no"], identity=True),
        ConceptBinding(table="old.orders", columns=["no"]),
        ConceptBinding(table=DELIVERIES, columns=["delivery_no"], aligned=False),
    ]
    old = table("old.orders", [column("no", "varchar", "dimension")], label="Orders before 2020")
    concept = Concept(name="order", label="Customer order", bindings=bindings)
    known = KNOWN.model_copy(update={"tables": [*TABLES, old], "concepts": [concept]})
    was = Shown(sql='SELECT no AS "order ID" FROM old.orders', columns=("order ID",))
    assert mixed(BY_ORDER, was, known=known) is None
    found = mixed(BY_DELIVERY, was, known=known)
    assert found is not None and found.meant.whose == "Customer order"


# As the later paths' answers are given.


def path(model, ran):
    db = loaded(KNOWN, ROWS)

    def run_sql(_table, sql, *_):
        ran.append(sql)
        rows = [[None if v is None else str(_plain(v)) for v in row] for row in _ran(db, sql)]
        return QueryResult(COLUMNS, rows, 5, types=["varchar", "bigint", "bigint"])

    return Path(
        "direct",
        lambda question, snapshot, periods: answer_directly(
            question, snapshot, client=model, model_id="m", run_sql=run_sql,
            today=date(2026, 1, 9), periods=periods,
        ),
    )  # fmt: skip


def asked(model, *others: Shown, check=True, language="ko", first: Sequence[Path] = ()) -> Any:
    ran: list[str] = []
    with answers_beside(lambda: others):
        return answer(
            QUESTION, KNOWN, client=model, model_id="m", check=check,
            later=[*first, path(model, ran)],
            run_sql=lambda *_: pytest.fail("the spec path runs nothing here"),
            today=date(2026, 1, 9), response_language=language,
        )  # fmt: skip


YES = {"answers": True}


@pytest.mark.parametrize("other", [BOTH, ORDER_ALONE], ids=["apart", "alone"])
def test_the_part_is_written_again_with_the_id_asked(other):
    """One of its own words, or the word alone: told once, which column it is."""
    model = Model([BY_DELIVERY, BY_ORDER], [YES, YES])
    found = asked(model, other)
    # By order: the two of equal scores the other way round, and the one of two deliveries once.
    assert found.rows == [["o1", "5", "1"], ["o2", "5", "2"], ["o3", "5", "3"]]
    assert (found.status, found.engine, len(model.told)) == ("answered", "direct", 2)
    sql, told = said_back(model.told[1])
    assert sql == BY_DELIVERY and told.startswith(f"{DOUBTED_SAID} 같은 요청의 다른 결과에서")
    assert [f.code for f in found.fallthrough if f.kind == "doubted"] == [ID_OF_ANOTHER]
    # What shows two words' ids as one is not reviewed first: another figure than asked.
    assert len(model.reviewed) == (1 if other is BOTH else 2)


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_kept_it_is_refused_where_the_two_ids_go_by_two_words(language):
    """In the reader's words: what its writer was told names columns, and asks it to write."""
    model = Model([BY_DELIVERY, BY_DELIVERY], [])
    found = asked(model, BOTH, language=language)
    assert (found.status, found.rows, len(model.told)) == ("not_answerable", [], 2)
    said = asked_words(
        "id_apart", options="", word="order ID", own="delivery ID", language=language
    )
    assert found.refusal.code == "review.figure"
    assert found.refusal.params == {"stated": "order ID", "problem": said}
    assert [f.reason for f in found.fallthrough if f.code == ID_OF_ANOTHER] == [said]


def test_kept_where_the_word_may_be_of_both_it_is_the_answer_its_writer_says_it_is():
    model = Model([BY_DELIVERY, BY_DELIVERY], [YES])
    found = asked(model, ORDER_ALONE)
    assert (found.status, len(found.rows), len(model.told)) == ("answered", 4, 2)
    assert len(model.reviewed) == 1
    assert not [f for f in found.fallthrough if f.kind == "doubted"]


def test_what_its_writer_confirms_is_the_answer_whatever_was_kept_of_a_path_before_it():
    sold = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    other = Path("ontop", lambda *_: sold)
    doubted = {"answers": False, "kind": "other", "stated": "rank", "problem": "It ranks none."}
    model = Model([BY_DELIVERY, BY_DELIVERY], [doubted, YES])
    found = asked(model, ORDER_ALONE, first=[other])
    assert (found.status, found.engine, len(found.rows)) == ("answered", "direct", 4)
    assert [f.engine for f in found.fallthrough if f.kind == "doubted"] == ["ontop"]


def test_not_settled_by_its_writer_the_answer_stands_with_the_doubt():
    """It writes nothing that runs: better than none, and than one another path was doubted for."""
    model = Model(
        [BY_DELIVERY, "SELECT gone FROM shop.orders", "SELECT gone FROM shop.orders"], [YES]
    )
    found = asked(model, ORDER_ALONE)
    assert (found.status, len(found.rows)) == ("answered", 4)
    said = asked_words("id_of_another", options="", word="order ID", language="ko")
    assert [f.reason for f in found.fallthrough if f.kind == "doubted"] == [said]


def test_an_answer_of_the_ids_asked_is_reviewed_and_given_as_it_was():
    model = Model([BY_ORDER], [YES])
    found = asked(model, BOTH)
    assert (found.status, len(model.told), len(model.reviewed)) == ("answered", 1, 1)
    assert not [f for f in found.fallthrough if f.kind == "doubted"]


def test_no_sql_is_read_for_a_question_with_no_other_answer(monkeypatch):
    monkeypatch.setattr(whose_ids, "_bind", lambda *_: pytest.fail("nothing to hold it to"))
    assert of_another(KNOWN, QUESTION, BY_DELIVERY, COLUMNS) is None
