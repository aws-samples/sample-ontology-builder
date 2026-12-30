"""In which unit a document says its data is kept, and in which figures of it are given
(core.query.document_units): which of its statements speak of one, and two readings of what those
say of the project's columns of numbers, held to their words and to the catalog. A made-up shop
whose till file is written in cents and whose stock is weighed in grams, in the three
languages."""

import json
from collections.abc import Sequence
from typing import Any

import pytest
from test_document_repeats import Client, Says, stated
from test_query_semantics import column, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.model import KnowledgeSnapshot
from core.query import document_units as module
from core.query.document_units import (
    MOST_BY,
    READINGS,
    KeptUnit,
    Names,
    Read,
    amounts,
    amounts_text,
    asking,
    find,
    finding,
    parts_of,
    read,
)

TILL, STOCK = "shop.till", "shop.stock"
SHOP = snapshot(
    [
        table(
            TILL,
            [
                column("sale_id", "bigint", "identifier"),
                column("day", "date", "time"),
                column("taken", "bigint", "measure", label="Taken", unit="cents"),
                column("tip", "integer", "measure", description="What was left on the table."),
                column("items", "bigint", "measure", source_description="How many were sold."),
                column("till_no", "bigint", "code"),
                column("month", "bigint", "attribute", partition_key=True),
                column("note", "string", "attribute"),
            ],
            label="Till",
            grain="one sale",
        ),
        table(
            STOCK,
            [
                column("item_id", "bigint", "identifier"),
                column("weight", "decimal(12,3)", "measure"),
                column("shelf_life", "double", "measure"),
            ],
        ),
        table("shop.staff", [column("name", "string", "attribute")]),
    ],
    [],
)
TAKEN, TIP, ITEMS = "shop.till.taken", "shop.till.tip", "shop.till.items"
WEIGHT = "shop.stock.weight"

IN_CENTS = {
    "en": "The till file is written in cents.",
    "ko": "계산대 파일은 센트로 적는다.",
    "ja": "レジのファイルはセントで記録する。",
}
CENTS_SAID = {
    "en": "is written in cents",
    "ko": "센트로 적는다",
    "ja": "セントで記録する",
}
IN_DOLLARS = {
    "en": "Our reports show every amount in dollars.",
    "ko": "보고서의 금액은 모두 달러로 보인다.",
    "ja": "報告書の金額はすべてドルで示す。",
}
DOLLARS_SAID = {
    "en": "show every amount in dollars",
    "ko": "금액은 모두 달러로 보인다",
    "ja": "金額はすべてドルで示す",
}
CENTS = {"en": "cents", "ko": "센트", "ja": "セント"}
DOLLARS = {"en": "dollars", "ko": "달러", "ja": "ドル"}
GRAMS = {"en": "grams", "ko": "그램", "ja": "グラム"}
EACH_LANGUAGE = pytest.mark.parametrize("language", IN_CENTS)


class Reads(Says):
    """A model that answers one call after another: with these units, or by failing."""

    def __call__(self, messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        said = super().__call__(messages)
        assert said is not None
        return {"units": said["rules"]}


def kept(n: int = 1, quote: str = CENTS_SAID["en"], names: Any = None) -> dict[str, Any]:
    return {"n": n, "quote": quote, "names": names or CENTS}


def given(
    n: int = 2, quote: str = DOLLARS_SAID["en"], names: Any = None, op: str = "/", by: Any = 100
) -> dict[str, Any]:
    return {"n": n, "quote": quote, "names": names or DOLLARS, "op": op, "by": by}


def unit(*columns: str, **said: Any) -> dict[str, Any]:
    return {"columns": [*columns], **({"kept": kept(), "given": given()} | said)}


BOTH = [IN_CENTS["en"], IN_DOLLARS["en"]]


def read_by(
    model: Says, *said: str, places: Sequence[int] | None = None, **more: Any
) -> Read | None:
    statements = stated(*(said or BOTH))
    of = range(len(statements)) if places is None else places
    found = read(statements, {0: "Money"}, [*of], more.pop("view", SHOP), model, **more)
    assert len(model.asked) <= model.most, "asked more often than there were answers"
    return found


def both(*answer: dict[str, Any]) -> Reads:
    return Reads(*[[*answer]] * READINGS)


def only(found: Read | None) -> KeptUnit:
    assert found is not None and (found.apart, found.lost) == ({}, [])
    [one] = found.kept
    return one


# ---- what the statements say ------------------------------------------------------------------


@EACH_LANGUAGE
def test_the_columns_of_a_unit_are_kept_with_the_clauses_that_say_it(language: str):
    said = unit(
        TAKEN,
        TIP,
        kept=kept(quote=CENTS_SAID[language]),
        given=given(quote=DOLLARS_SAID[language]),
    )
    model = both(said)
    one = only(read_by(model, IN_CENTS[language], IN_DOLLARS[language]))
    assert (one.table, one.columns) == (TILL, ["taken", "tip"])
    assert (one.kept.statement, one.kept.quote) == ("s0", CENTS_SAID[language])
    assert one.given is not None and one.kept.names == CENTS and one.given.names == DOLLARS
    assert (one.given.statement, one.given.quote) == ("s1", DOLLARS_SAID[language])
    assert (one.op, one.by, one.turned) == ("/", 100, True)
    assert one.statements == ["s0", "s1"]
    assert len(model.asked) == READINGS and model.told == []


def test_one_statement_may_say_both_and_a_unit_may_be_multiplied():
    says = "One entry of the stock list is a thousand grams, and it is read in grams."
    sheets = {"en": "kilograms", "ko": "킬로그램", "ja": "キログラム"}
    said = unit(
        WEIGHT,
        kept=kept(quote="is a thousand grams", names=sheets),
        given=given(1, "it is read in grams", GRAMS, op="*", by=1000.0),
    )
    one = only(read_by(both(said), says))
    assert (one.table, one.columns, one.op, one.by) == (STOCK, ["weight"], "*", 1000)
    assert one.statements == ["s0"] and one.turned


def test_where_nothing_says_how_they_are_given_the_unit_alone_is_kept():
    one = only(read_by(both(unit(TAKEN, given=None)), IN_CENTS["en"]))
    assert one.given is None and not one.turned and one.statements == ["s0"]
    assert '"given"' not in one.model_dump_json()
    # Given in the unit they are kept in, nothing turns them.
    said = unit(TAKEN, given=given(quote="show every amount in cents", names=CENTS, by=1))
    one = only(read_by(both(said), IN_CENTS["en"], "Our reports show every amount in cents."))
    assert one.given is not None and not one.turned


def test_columns_of_other_tables_statements_or_units_are_apart():
    says = [*BOTH, "Weights are entered in grams.", "Tips are given in cents."]
    weighed = unit(WEIGHT, kept=kept(3, "are entered in grams", GRAMS), given=None)
    tips = unit(TIP, given=given(4, "are given in cents", CENTS, by=1))
    found = read_by(both(unit(TAKEN), weighed, tips), *says)
    assert found is not None
    assert [(x.table, x.columns, x.turned) for x in found.kept] == [
        (TILL, ["taken"], True),
        (STOCK, ["weight"], False),
        (TILL, ["tip"], False),
    ]


@pytest.mark.parametrize(
    "one",
    [
        KeptUnit(
            table=TILL,
            columns=["taken"],
            kept=module.Unit(statement="s0", quote="q", names=CENTS),
            given=module.Unit(statement="s1", quote="r", names=DOLLARS),
            op="/",
            by=100,
        ),
        KeptUnit(
            table=TILL,
            columns=["taken"],
            kept=module.Unit(statement="s0", quote="q", names=CENTS),
        ),
    ],
)
def test_what_is_kept_reads_back_as_it_was(one: KeptUnit):
    assert KeptUnit.model_validate_json(one.model_dump_json()) == one


# ---- two readings -------------------------------------------------------------------------


def test_two_readings_that_turn_a_column_alike_are_one_whatever_they_call_its_unit():
    pounds = {**DOLLARS, "en": "US dollars"}
    model = Reads([unit(TAKEN)], [unit("SHOP.till.Taken", given=given(names=pounds))])
    one = only(read_by(model))
    assert one.given is not None and one.given.names == DOLLARS  # as the first has it


@pytest.mark.parametrize(
    ("another", "alike"),
    [
        # Of a unit no figure is given in another of: by one name, or by one statement.
        (kept(quote="written in cents"), True),
        (kept(names={**CENTS, "en": "Cent"}), True),
        (kept(3, "Everything is in cents"), True),
        (kept(3, "Everything is in cents", {**CENTS, "en": "pennies"}), False),
    ],
)
def test_a_unit_that_is_kept_alone_is_told_by_its_name_or_its_statement(
    another: dict[str, Any], alike: bool
):
    one, other = unit(TAKEN, given=None), unit(TAKEN, kept=another, given=None)
    model = Reads([one], [other], *([] if alike else [[]]))
    found = read_by(model, *BOTH, "Everything is in cents.")
    assert found is not None and [x.columns for x in found.kept] == ([["taken"]] if alike else [])
    assert found.apart == ({} if alike else {f"{TILL}.taken": "turn_apart"})


def test_a_third_reading_settles_what_the_two_part_on():
    right, wrong = [unit(TAKEN)], [unit(TAKEN, given=given(by=1000))]
    alone, none = [unit(TAKEN, given=None)], list[dict[str, Any]]()
    for one, another, third, by, apart in (
        (right, wrong, right, 100, None),
        (wrong, right, right, 100, None),
        (right, none, right, 100, None),
        (right, none, none, None, None),
        (right, alone, alone, 1, None),
        (right, wrong, none, None, "turn_apart"),
        (right, wrong, alone, None, "given_apart"),
        (right, alone, none, None, "given_apart"),
        (none, right, wrong, None, "turn_apart"),
    ):
        model = Reads(one, another, third)
        found = read_by(model)
        assert found is not None and len(model.asked) == READINGS + 1
        assert [x.by for x in found.kept] == ([] if by is None else [by])
        assert found.apart == ({f"{TILL}.taken": apart} if apart else {})


def test_one_column_the_two_part_on_is_no_reason_to_leave_another():
    model = Reads([unit(TAKEN, ITEMS)], [unit(TAKEN)], [unit(TAKEN, TIP)])
    one = only(read_by(model))
    assert one.columns == ["taken"]
    # One of the three alone says it of the counts, and of the tips: two say nothing of either.


def test_nothing_is_read_where_a_call_did_not_answer():
    failures: list[Exception] = []
    model = Reads([unit(TAKEN)], TimeoutError("slow"))
    assert read_by(model, failed=failures.append) is None
    assert [type(x) for x in failures] == [TimeoutError] and len(model.asked) == READINGS
    assert read_by(Reads(), begin=lambda: False) is None
    # The third is of what the two part on alone, and may be missing.
    parts = Reads([unit(TAKEN), unit(WEIGHT, given=None)], [unit(TAKEN)], TimeoutError("slow"))
    found = read_by(parts)
    assert found is not None and found.apart == {f"{STOCK}.weight": "columns_apart"}
    assert [x.columns for x in found.kept] == [["taken"]]


# ---- held to the words and to the catalog -----------------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "code"),
    [
        (unit(), "no_columns"),
        (unit("shop.till.till_no"), "unknown_column"),  # a code is no amount
        (unit(TAKEN, "shop.till.note"), "unknown_column"),
        (unit("taken"), "unknown_column"),
        (unit(TAKEN, kept=kept(9)), "unknown_statement"),
        (unit(TAKEN, kept=kept(0)), "unknown_statement"),
        (unit(TAKEN, kept=kept(3, "Everything is in cents")), "unknown_statement"),  # not asked of
        (unit(TAKEN, kept=kept(quote="is kept in cents")), "misquoted"),
        (unit(TAKEN, kept=kept(quote="")), "misquoted"),
        (unit(TAKEN, given=given(quote="show dollars")), "misquoted"),
        (unit(TAKEN, kept=kept(names={**CENTS, "ja": " "})), "unnamed"),
        (unit(TAKEN, given=given(by=0.01)), "no_whole_number"),
        (unit(TAKEN, given=given(by=2.5)), "no_whole_number"),
        (unit(TAKEN, given=given(by=0)), "no_whole_number"),
        (unit(TAKEN, given=given(by=MOST_BY * 10)), "no_whole_number"),
        (unit(TAKEN, given=given(op="+")), "not_of_its_form"),
        ({"columns": [TAKEN]}, "not_of_its_form"),
        (unit(TAKEN, kept={"n": 1, "quote": CENTS_SAID["en"]}), "not_of_its_form"),
    ],
)
def test_what_does_not_hold_is_told_back_once_and_kept_only_where_it_then_holds(
    wrote: dict[str, Any], code: str
):
    says = [*BOTH, "Everything is in cents."]
    model = Reads([wrote], [unit(TAKEN)], [wrote], [unit(TAKEN)])
    found = read_by(model, *says, places=[0, 1])
    assert found is not None and [x.columns for x in found.kept] == [["taken"]]
    assert found.lost == [code] and len(model.told) == READINGS
    assert all(x.startswith("Of this answer some does not hold:\n- ") for x in model.told)
    never = read_by(Reads(*[[wrote]] * 4), *says, places=[0, 1])
    assert never == Read([], {}, [code])


def test_the_largest_number_a_unit_is_of_another_is_one():
    one = only(read_by(both(unit(TAKEN, given=given(by=MOST_BY)))))
    assert one.by == MOST_BY


def test_one_column_recorded_in_two_units_is_told_back():
    twice = [unit(TAKEN), unit(TAKEN, TIP, given=given(by=1000))]
    found = read_by(Reads(twice, [unit(TAKEN)], twice, [unit(TAKEN)]))
    assert found is not None and found.lost == ["said_twice"]
    assert [(x.columns, x.by) for x in found.kept] == [(["taken"], 100), (["tip"], 1000)]
    # In one unit twice, it is in one.
    assert only(read_by(both(unit(TAKEN), unit(TAKEN, TIP)))).columns == ["taken", "tip"]


def test_it_is_told_back_only_while_there_is_time():
    wrote = [unit(TAKEN, given=given(by=0.01))]
    turns = iter([True, False, True, False])
    model = Reads(wrote, wrote)
    found = read_by(model, begin=lambda: next(turns, False))
    assert found == Read([], {}, ["no_whole_number"]) and model.told == []


def test_an_entry_that_does_not_hold_fails_no_other():
    model = Reads(*[[unit(TAKEN), unit(WEIGHT, kept=kept(7))]] * 4)
    found = read_by(model)
    assert found is not None and [x.columns for x in found.kept] == [["taken"]]
    # An answer of no such list says nothing.
    assert read_by(Reads(*["no list"] * READINGS)) == Read([], {}, [])  # type: ignore[list-item]


# ---- which statements speak of one -------------------------------------------------------------


def test_the_statements_that_speak_of_a_unit_are_found_among_those_shown():
    asked: list[Any] = []

    def ask(messages: list[dict[str, Any]]) -> dict[str, Any]:
        asked.append(json.loads(messages[0]["content"][0]["text"]))
        return {"kept": [4, 2, 2, 9], "given": "[3]"}

    statements = stated("The shop is open.", *BOTH, "Weights are entered in grams.")
    assert find(statements, {0: " Money "}, [1, 2, 3], ask) == ([1, 3], [2])
    assert asked == [
        {
            "statements": [
                {"n": 2, "under": "Money", "says": BOTH[0]},
                {"n": 3, "under": "Money", "says": BOTH[1]},
                {"n": 4, "under": "Money", "says": "Weights are entered in grams."},
            ]
        }
    ]
    assert find(statements, {}, [0], lambda _: {}) == ([], [])
    assert find(statements, {}, [0], lambda _: None) == ([], [])
    assert find(statements, {}, [0], lambda _: {"kept": "some"}) is None


def test_a_long_document_is_shown_in_parts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(module, "FOUND_AT_ONCE", 2)
    monkeypatch.setattr(module, "MOST_FOUND", 2)
    assert parts_of(stated("a")) == [[0]]
    assert parts_of(stated("a", "b", "c")) == [[0, 1], [2]]
    assert parts_of(stated(*"abcdef")) == [[0, 1], [2, 3]]
    assert parts_of([]) == []


# ---- what is asked ------------------------------------------------------------------------------


def test_the_columns_that_may_hold_an_amount_are_the_numbers_that_name_nothing():
    assert amounts(SHOP) == {
        TAKEN: (TILL, "taken"),
        TIP: (TILL, "tip"),
        ITEMS: (TILL, "items"),
        WEIGHT: (STOCK, "weight"),
        "shop.stock.shelf_life": (STOCK, "shelf_life"),
    }


def test_each_is_shown_with_what_is_known_of_it():
    till, stock = json.loads(amounts_text(SHOP))
    assert till == {
        "table": TILL,
        "label": "Till",
        "grain": "one sale",
        "columns": [
            {"column": "taken", "type": "bigint", "label": "Taken", "unit": "cents"},
            {"column": "tip", "type": "integer", "says": "What was left on the table."},
            {"column": "items", "type": "bigint", "says": "How many were sold."},
        ],
    }
    assert [c["column"] for c in stock["columns"]] == ["weight", "shelf_life"]
    assert amounts_text(SHOP.model_copy(update={"tables": [SHOP.table("shop.staff")]})) == ""


def test_a_field_of_a_column_that_holds_objects_is_one_too():
    till = SHOP.table(TILL)
    fee = JsonField(path=["fee"], kind="number", seen=9)
    extra = column("extra", "string", "attribute").model_copy(update={"json_fields": [fee]})
    tables = [till.model_copy(update={"columns": [*till.columns, extra]})]
    view: KnowledgeSnapshot = SHOP.model_copy(update={"tables": tables})
    assert "extra.fee" in amounts_text(view)
    one = only(read_by(both(unit("shop.till.extra.fee")), view=view))
    assert one.columns == ["extra.fee"]


def test_the_model_is_shown_what_it_is_to_read_and_what_is_untrusted():
    client = Client(lambda: {"kept": [1]})
    said = finding(client, "m")([{"role": "user", "content": [{"text": "{}"}]}])
    assert said == {"kept": [1]}
    asking(client, "m", amounts_text(SHOP))([{"role": "user", "content": [{"text": "{}"}]}])
    first, second = client.asked
    for request, tool in ((first, module.FOUND), (second, module.TOOL)):
        assert request["toolConfig"]["toolChoice"] == {"tool": {"name": tool}}
        assert request["modelId"] == "m" and request["system"][-1].keys() == {"cachePoint"}
        texts = [b["text"] for b in request["system"] if "text" in b]
        assert f"record_{'unit_statements' if request is first else 'units'}" in texts[0]
    # The first is shown no column: what the document says alone tells it.
    assert "AMOUNTS\n" not in json.dumps(first["system"])
    assert any(b.get("text", "").startswith("AMOUNTS\n[") for b in second["system"])
    fields = second["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]["$defs"]
    assert fields["Turn"]["enum"] == ["/", "*"]
    assert [*Names.model_fields] == ["en", "ko", "ja"]
