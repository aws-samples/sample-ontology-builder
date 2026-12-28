"""A rule that has only some of the registered things listed in a table ("every shop that was open
in the month"): a table of all of them, those it leaves out standing there with nothing, is not
what it says, and the question is a later path's (core.query.whole_list). Made-up shops: one opened
in June, one closed in May, one that only stores bicycles."""

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_roster import COUNT, HOURS, REPAIRS, shop
from test_plan_roster import spec as of_period
from test_query_semantics import column, join, snapshot, table
from test_repeated_rows_answer import direct
from test_whole_list import Model, asked_of, codes, rule, said

from core.documents.evidence import GivenRule
from core.query.path import Path as LaterPath
from core.query.rules_unheld import RULE_UNHELD
from core.query.spec import Period, QuerySpec

D = date
SHOPS = table(
    "x.shops",
    [
        column("shop_id", "string", "identifier"),
        column("shop_name", "string", "attribute"),
        column("opened", "date", "time"),
        column("closed", "date", "time"),
        column("work", "string", "code", values=["R", "S"]),
    ],
    role="dimension",
    key_columns=["shop_id"],
    key_verified=True,
    names={"shop_id": "shop_name"},
)
KNOWN = snapshot([SHOPS, REPAIRS], [join("x.repairs", "x.shops", ("shop_id", "shop_id"))])
ROWS = {
    "x.shops": [
        ("s1", "Alder", D(2020, 1, 1), None, "R"),
        ("s2", "Birch", D(2021, 1, 1), None, "R"),
        ("s3", "Cedar", D(2022, 1, 1), None, "R"),
        ("s4", "Dogwood", D(2026, 6, 1), None, "R"),
        ("s5", "Elm", D(2020, 1, 1), D(2026, 5, 10), "R"),
        ("s6", "Fir", D(2020, 1, 1), None, "S"),
    ],
    "x.repairs": [
        ("r1", "s1", D(2026, 4, 2), "tyre", 10.0, 1.0),
        ("r2", "s1", D(2026, 4, 5), "chain", 30.0, 3.0),
        ("r3", "s2", D(2026, 4, 9), "tyre", 5.0, 2.0),
        ("r4", "s4", D(2026, 6, 9), "tyre", 7.0, 2.0),
    ],
}
APRIL = Period(start=D(2026, 4, 1), end=D(2026, 4, 30), quote="April 2026")
ASKED = {
    "en": "Repairs by shop in April 2026?",
    "ko": "2026년 4월(April 2026) 매장별 수리 건수는?",
    "ja": "2026年4月(April 2026)の店舗別の修理件数を教えて。",
}
# What each says, and the words by which it has fewer than all of them listed.
SOME = {
    "en": (
        "A report by shop lists every shop that was open in the month and takes repairs. One with "
        "no repair is left empty, not written as 0.",
        ["was open in the month", "takes repairs"],
    ),
    "ko": (
        "매장별 표에는 그 달에 열려 있고 수리를 받는 매장을 모두 싣는다. 수리가 없던 매장은 0이 "
        "아니라 빈칸으로 둔다.",
        ["그 달에 열려 있고", "수리를 받는"],
    ),
    "ja": (
        "店舗別の表には、その月に開いていて修理を受け付ける店をすべて載せる。修理がなかった店は0と"
        "せず空欄にする。",
        ["その月に開いていて", "修理を受け付ける"],
    ),
}
LANGUAGES = pytest.mark.parametrize("language", list(ASKED))
BY_SHOP = shop("shop_name", "x.shops", fill=False)
EVERY = BY_SHOP.model_copy(update={"fill": True})
ALL = "A report by shop lists every shop, also one with no repair in the month."


def spec(*measures: Any, by: Any = BY_SHOP, **fields: Any) -> QuerySpec:
    return of_period([*measures], [by], period=APRIL, **fields)


def told(asked: QuerySpec, *rules: GivenRule, language: str = "en", **reading: Any) -> Any:
    """The answer, the queries run, and the model that wrote its spec and read the rules."""
    more = {k: reading.pop(k) for k in ("rows", "later") if k in reading}
    view = KNOWN.model_copy()
    view._document_rules = [*rules]
    model = Model(asked, listing=said(**reading))
    given = {"rows": ROWS, "later": [LaterPath("direct", direct)], "check": False} | more
    found, ran = asked_of(
        model, view, question=ASKED[language], response_language=language, **given
    )
    return found, ran, model


@LANGUAGES
def test_a_table_the_rules_list_only_some_in_is_a_later_path_s(language: str):
    """Counted, two shops had a repair. All six would be in it, one of them not open yet."""
    says, words = SOME[language]
    found, ran, model = told(spec(COUNT), rule(says), language=language, only=words)
    assert (found.engine, found.rows) == ("direct", [["7"]])
    [handed] = found.fallthrough
    assert (handed.engine, handed.code) == ("queryspec", RULE_UNHELD)
    assert "document.whole_list" not in codes(found)
    assert len(model.read) == 1 and len(ran) == 2
    # With no path after it no table is shown, and it is said why, in the document's words.
    alone, _, _ = told(spec(COUNT), rule(says), language=language, only=words, later=[])
    assert (alone.status, alone.rows) == ("not_answerable", [])
    assert says in alone.message


@LANGUAGES
def test_so_is_one_its_writer_listed_every_one_in(language: str):
    says, words = SOME[language]
    for figure in (COUNT, HOURS):  # none of it is written 0, or left empty
        asked = spec(figure, by=EVERY)
        found, ran, model = told(asked, rule(says), language=language, only=words)
        assert (found.engine, found.rows) == ("direct", [["7"]])
        assert len(model.read) == 1 and len(ran) == 1
        # Listing every one, it stands as its writer has it.
        found, _, _ = told(asked, rule(ALL), language=language, nothing="unsaid")
        assert (found.engine, len(found.rows)) == ("queryspec", 6)


def test_a_table_with_nothing_empty_in_it_stands():
    """Each one that is registered had a repair: none is there that the rule leaves out."""
    says, words = SOME["en"]
    rows = ROWS | {"x.shops": ROWS["x.shops"][:2]}
    found, ran, model = told(spec(COUNT), rule(says), only=words, rows=rows)
    assert (found.engine, found.rows) == ("queryspec", [["Alder", "2"], ["Birch", "1"]])
    assert len(model.read) == 1 and len(ran) == 2 and "document.whole_list" not in codes(found)
    # Written so by its writer, there is nothing to read.
    found, ran, model = told(spec(COUNT, by=EVERY), rule(says), only=words, rows=rows)
    assert (found.engine, len(found.rows)) == ("queryspec", 2)
    assert model.read == [] and len(ran) == 1


def test_a_table_the_rules_say_nothing_of_stands():
    """Those of a question for some of them, or by another thing, are the ones counted."""
    says, words = SOME["en"]
    for reading in ({"lists": "counted", "number": 0}, {"lists": "counted", "only": words}):
        found, ran, _ = told(spec(COUNT), rule(says), **reading)
        assert (found.engine, len(found.rows), len(ran)) == ("queryspec", 2, 1)


def test_what_leaves_some_out_is_looked_for_in_every_rule_given():
    """One rule says what is written of a shop with nothing, another which shops are listed."""
    empty = rule("A shop with no repair is left empty in a table by shop, not written as 0.")
    some = rule("Shops that only store bicycles are not in the tables by shop.")
    words = ["Shops that only store bicycles are not in the tables"]
    found, _, _ = told(spec(COUNT), empty, some, only=words, later=[])
    assert found.status == "not_answerable" and some["says"] in found.message
    # Neither leaves one out: every one is listed, by the rule it goes by.
    found, _, _ = told(spec(COUNT), empty, rule(ALL), number=2)
    assert (found.engine, len(found.rows)) == ("queryspec", 6)
    assert "document.whole_list" in codes(found)
