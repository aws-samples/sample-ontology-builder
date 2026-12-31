"""What a document's rules say of rows that repeat (core.query.document_repeats): two readings of
it, held to its words and to the catalog, and what bears a rule out. A made-up survey whose answer
sheets are now and then read in twice, in the three languages."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from test_calculation_things import concept
from test_query_semantics import column, join, snapshot, table

from core.documents.model import DocumentStatement, Evidence
from core.knowledge.model import KnowledgeSnapshot, TextForm, ValueLabel
from core.knowledge.rows_alike import RowsAlike
from core.query import document_repeats as module
from core.query.document_repeats import (
    COUNTS,
    ONCE,
    READINGS,
    TOOL,
    Read,
    Repeats,
    asked,
    keys_text,
    read,
    request_text,
    tool_spec,
)
from core.query.spec import Condition, ConditionTree, OneRow, RowOrder

SHEETS, DESKS, MARKS = "svy.sheets", "svy.desks", "svy.marks"


def named(ko: str, ja: str) -> dict[str, TextForm]:
    return {k: TextForm(label=v, origin="edited", basis="b") for k, v in (("ko", ko), ("ja", ja))}


SURVEY = snapshot(
    [
        table(
            DESKS,
            [column("desk_id", "string", "identifier"), column("seats", "bigint", "measure")],
            role="dimension",
            label="Desks",
            i18n=named("창구", "受付"),
            key_columns=["desk_id"],
            key_verified=True,
        ),
        table(
            SHEETS,
            [
                column("sheet_id", "bigint", "identifier"),
                column(
                    "form_ref",
                    "string",
                    "identifier",
                    label="Form reference",
                    i18n=named("서식 참조", "用紙参照"),
                ),
                column("desk_id", "string", "identifier"),
                column("day", "date", "time", label="Answer day", i18n=named("응답일", "回答日")),
                column(
                    "read_at",
                    "timestamp",
                    "time",
                    label="Time of reading",
                    i18n=named("판독 시각", "読取時刻"),
                ),
                column("edition", "bigint", "attribute", label="Edition", i18n=named("판", "版")),
                column(
                    "state",
                    "string",
                    "code",
                    values=["D", "X"],
                    label="State",
                    value_labels={
                        "D": ValueLabel(meaning="done"),
                        "X": ValueLabel(meaning="blank"),
                    },
                ),
                column("pages", "bigint", "measure", label="Pages"),
                column("copy_of", "bigint", "identifier", label="Copy of"),
            ],
            label="Sheets",
            key_columns=["sheet_id"],
            key_verified=True,
            rows=900,
        ),
        table(
            MARKS,
            [
                column("mark_id", "bigint", "identifier"),
                column("sheet_id", "bigint", "identifier"),
                column("score", "bigint", "measure"),
            ],
            label="Marks",
            key_columns=["mark_id"],
            key_verified=True,
        ),
    ],
    [
        join(SHEETS, DESKS, ("desk_id", "desk_id")),
        join(MARKS, SHEETS, ("sheet_id", "sheet_id")),
    ],
).model_copy(
    update={
        "concepts": [concept("Desk", "창구", "受付", "svy.desks.desk_id", "svy.sheets.desk_id")]
    }
)

# A rule that calls what the rows share by another name than the catalog does, and which it says
# is taken.
SAME = {
    "en": "Two sheets of one number are one answer, and the one read in later is void.",
    "ko": "번호가 같은 답안지가 두 장이면 응답 하나로 보고, 나중에 읽힌 것은 무시한다.",
    "ja": "番号が同じ回答用紙が二枚あれば一件の回答とし、後から読み込んだ方は無効とする。",
}
LATER = {
    "en": "the one read in later is void",
    "ko": "나중에 읽힌 것은 무시한다",
    "ja": "後から読み込んだ方は無効とする",
}
# One that names the desk beside it.
OF_A_DESK = {
    "en": "Where a desk reads a sheet of one number twice, the first of them stands.",
    "ko": "창구가 같은 번호의 답안지를 두 번 읽히면 먼저 것이 유효하다.",
    "ja": "受付が同じ番号の用紙を二度読み込んだときは、先のものが有効である。",
}
FIRST = {"en": "the first of them stands", "ko": "먼저 것이 유효하다", "ja": "先のものが有効である"}
# One that says which edition stands, of what the catalog calls it by.
EDITION = {
    "en": "Of the sheets of one form reference the newest edition alone stands.",
    "ko": "서식 참조가 같은 답안지는 가장 새 판만 유효하다.",
    "ja": "用紙参照が同じ用紙は最新の版だけが有効である。",
}
NEWEST = {
    "en": "the newest edition alone stands",
    "ko": "가장 새 판만 유효하다",
    "ja": "最新の版だけが有効である",
}
COPIES = {
    "en": "A copy names the sheet it was made of and is counted nowhere.",
    "ko": "사본에는 원래 답안지를 적으며, 사본은 어디에서도 세지 않는다.",
    "ja": "写しには元の用紙を記し、写しはどこでも数えない。",
}
NOWHERE = {"en": "is counted nowhere", "ko": "어디에서도 세지 않는다", "ja": "どこでも数えない"}
EACH_LANGUAGE = pytest.mark.parametrize("language", SAME)


def stated(*said: str, at: int = 0) -> list[DocumentStatement]:
    return [
        DocumentStatement(
            id=f"s{n}",
            kind="rule",
            text=text,
            evidence=Evidence(segment=at, start=0, end=len(text), quote=text),
        )
        for n, text in enumerate(said)
    ]


def rows(n: int, quote: str, *each: str, **more: Any) -> dict[str, Any]:
    return {"n": n, "kind": "rows", "rows": {"quote": quote, "each": [*each], **more}}


def left(n: int, quote: str, condition: str) -> dict[str, Any]:
    return {"n": n, "kind": "left_out", "left_out": {"quote": quote, "condition": condition}}


def other(n: int, kind: str = "other") -> dict[str, Any]:
    return {"n": n, "kind": kind}


class Says:
    """A model that answers one call after another: with these rules, or by failing."""

    def __init__(self, *answers: list[dict[str, Any]] | Exception):
        self.answers, self.most = list(answers), len(answers)
        self.asked: list[list[dict[str, Any]]] = []

    def __call__(self, messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        self.asked.append([*messages])
        said = self.answers.pop(0) if self.answers else LookupError("asked once more")
        if isinstance(said, Exception):
            raise said
        return {"rules": said}

    @property
    def told(self) -> list[str]:
        """What was sent back, each time it was."""
        last = [m[-1]["content"][0] for m in self.asked]
        return [x["toolResult"]["content"][0]["text"] for x in last if "toolResult" in x]


def read_by(
    model: Says,
    *said: str,
    roles: dict[str, str] | None = None,
    view: KnowledgeSnapshot = SURVEY,
    **more: Any,
) -> Read:
    statements = stated(*said)
    of = roles or {s.id: ONCE for s in statements}
    found = read(statements, {0: "Sheets"}, of, view, model, **more)
    assert len(model.asked) <= model.most, "asked more often than there were answers"
    return found


def both(*answer: dict[str, Any]) -> Says:
    return Says(*[[*answer]] * READINGS)


def only(found: Read) -> Repeats:
    assert found.apart == {} and found.lost == {} and found.unread == []
    [kept] = found.kept
    return kept


# ---- the two kinds kept ----------------------------------------------------------------


@EACH_LANGUAGE
def test_rows_that_are_one_thing_are_kept_by_what_they_are_alike_in(language: str):
    """The words call it a number, and the catalog a form reference: that is no fault, and is
    kept, so that the data has to bear the rule out."""
    model = both(rows(1, SAME[language], "sheets.form_ref", which=LATER[language], order=[]))
    kept = only(read_by(model, SAME[language]))
    assert kept.row == OneRow(table=SHEETS, each=["form_ref"])
    assert (kept.table, kept.statements, kept.which) == (SHEETS, ["s0"], LATER[language])
    assert not kept.told and kept.left_out is None
    assert len(model.asked) == READINGS and model.told == []


@EACH_LANGUAGE
def test_the_row_the_words_say_is_taken_is_kept_by_the_column_that_holds_the_order(language: str):
    model = both(
        rows(
            1,
            EDITION[language],
            "sheets.form_ref",
            which=NEWEST[language],
            order=["sheets.edition DESC"],
        )
    )
    kept = only(read_by(model, EDITION[language]))
    assert kept.row == OneRow(table=SHEETS, each=["form_ref"], by="edition")
    assert kept.told and kept.upheld


@EACH_LANGUAGE
def test_rows_that_say_themselves_that_they_repeat_are_kept_by_their_condition(language: str):
    model = both(left(1, NOWHERE[language], "sheets.copy_of IS NOT NULL"))
    found = read_by(model, COPIES[language])
    kept = only(found)
    assert kept.left_out == Condition(table=SHEETS, column="copy_of", op="is not null", value="")
    assert (kept.table, kept.row, kept.upheld) == (SHEETS, None, True)
    assert found.kinds == {"s0": "left_out"}


def test_the_rows_that_can_be_the_one_are_kept_with_the_clause_that_says_so():
    said = "Two sheets of one form reference are one answer; a blank sheet is never the one."
    model = both(
        rows(
            1,
            "Two sheets of one form reference are one answer",
            "sheets.form_ref",
            among="sheets.state <> 'X'",
            among_said="a blank sheet is never the one",
        )
    )
    kept = only(read_by(model, said))
    assert kept.row is not None and [c.model_dump(include={"column"}) for c in kept.row.among] == [
        {"column": "state"}
    ]


def test_what_is_of_one_number_alone_or_of_no_rows_is_kept_as_no_more_than_read():
    model = both(other(1, "figure"), other(2))
    found = read_by(model, "A reader who came twice on one day is one.", "Sheets are blue.")
    assert found == Read([], {"s0": "figure", "s1": "other"}, {}, {}, [])


# ---- two readings ----------------------------------------------------------------------


def test_two_readings_have_to_say_one_kind_of_a_rule():
    """Where the two part, a third says which of them it is with."""
    one, figure = rows(1, SAME["en"], "sheets.form_ref"), other(1, "figure")
    for third, kinds, apart in (
        (one, {"s0": "rows"}, {}),
        (figure, {"s0": "figure"}, {}),
        (other(1), {}, {"s0": "kinds_apart"}),
    ):
        model = Says([one], [figure], [third])
        found = read_by(model, SAME["en"])
        assert (found.kinds, found.apart, len(model.asked)) == (kinds, apart, READINGS + 1)
        assert [x.table for x in found.kept] == ([SHEETS] if third is one else [])


def test_a_third_reading_is_asked_of_no_rule_the_two_say_alike(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(module, "RULES_AT_ONCE", 2)
    one = rows(1, SAME["en"], "sheets.form_ref")
    said = (SAME["en"], COPIES["en"], "Sheets are blue.")
    copies = left(2, NOWHERE["en"], "sheets.copy_of IS NOT NULL")
    model = Says([one, copies], [other(3)], [other(1), copies], [other(3)], [one, other(2)])
    found = read_by(model, *said)
    # Only the part that holds the rule is, and what the two say of another in it stays.
    assert found.kinds == {"s0": "rows", "s1": "left_out", "s2": "other"} and not found.apart
    asked_of = [json.loads(m[0]["content"][0]["text"]) for m in model.asked]
    assert asked_of[-1] == asked_of[0] != asked_of[1]


@pytest.mark.parametrize(
    ("one", "another"),
    [
        (
            rows(1, SAME["en"], "sheets.form_ref"),
            rows(1, SAME["en"], "sheets.form_ref", "sheets.day"),
        ),
        (
            rows(1, SAME["en"], "sheets.form_ref"),
            rows(
                1,
                SAME["en"],
                "sheets.form_ref",
                among="sheets.state = 'D'",
                among_said="one answer",
            ),
        ),
        (
            left(1, "one answer", "sheets.copy_of IS NOT NULL"),
            left(1, "one answer", "sheets.state = 'X'"),
        ),
    ],
)
def test_two_readings_have_to_say_the_same_rows(one: dict[str, Any], another: dict[str, Any]):
    for pair in ((one, another), (another, one)):
        nothing = [other(1, one["kind"])]  # a third that says nothing that holds
        found = read_by(Says(*([x] for x in pair), nothing, nothing), SAME["en"])
        assert (found.kept, found.apart) == ([], {"s0": "not_said"})
        settled = read_by(Says(*([x] for x in pair), [one]), SAME["en"])
        assert settled.kinds == {"s0": one["kind"]} and len(settled.kept) == 1


def test_of_an_order_as_much_is_kept_as_both_readings_say():
    """A column one of them names further decides between rows the words say no more of; where
    the first is another, no order is said by both."""

    def ordered(*by: str) -> list[dict[str, Any]]:
        more = {"which": NEWEST["en"], "order": [f"sheets.{c}" for c in by]}
        return [rows(1, EDITION["en"], "sheets.form_ref", **more)]

    longer, shorter = ordered("edition DESC", "read_at DESC"), ordered("edition DESC")
    for pair in ((longer, shorter), (shorter, longer)):
        row = only(read_by(Says(*pair), EDITION["en"])).row
        assert row == OneRow(table=SHEETS, each=["form_ref"], by="edition")
    row = only(read_by(Says(longer, longer), EDITION["en"])).row
    assert row is not None and row.then == [RowOrder(column="read_at")]
    for one, another in (
        (shorter, ordered("edition ASC")),
        (shorter, ordered("read_at DESC")),
        (longer, ordered("day DESC", "read_at DESC")),  # alike in the second alone
    ):
        kept = only(read_by(Says(one, another), EDITION["en"]))
        assert kept.row == OneRow(table=SHEETS, each=["form_ref"])
        assert not kept.upheld  # nothing says which, until the data says it is no matter


def test_a_rule_a_call_did_not_answer_is_left_to_be_read_again():
    one = [rows(1, SAME["en"], "sheets.form_ref")]
    failures: list[Exception] = []
    model = Says(one, TimeoutError("slow"))
    found = read_by(model, SAME["en"], failed=failures.append)
    assert (found.kept, found.kinds, found.unread) == ([], {}, ["s0"])
    assert [type(x) for x in failures] == [TimeoutError]
    never = read_by(Says(), SAME["en"], begin=lambda: False)
    assert never.unread == ["s0"]


def test_what_does_not_hold_is_told_back_only_while_there_is_time():
    bad = [rows(1, SAME["en"], "sheets.sheet_id")]
    turns = iter([True, False, True, False])
    model = Says(bad, bad)
    found = read_by(model, SAME["en"], begin=lambda: next(turns, False))
    assert (found.apart, model.told, len(model.asked)) == ({"s0": "one_row_of_one"}, [], 2)


def test_an_answer_of_a_statement_that_was_not_asked_of_is_none():
    answer = [rows(1, SAME["en"], "sheets.form_ref"), other(2), other(9), other(0)]
    found = read_by(both(*answer), SAME["en"], "Sheets are blue.", roles={"s0": ONCE})
    assert found.kinds == {"s0": "rows"} and found.unread == []


def test_a_rule_one_of_two_answers_left_out_is_settled_with_those_that_part():
    """The part is read once more for the rule the two part on: what it says of another that one
    of them did not answer is its second reading."""
    one, blue = rows(1, SAME["en"], "sheets.form_ref"), other(2)
    model = Says([one, blue], [other(1)], [other(1)], [one, blue])
    found = read_by(model, SAME["en"], "Sheets are blue.")
    assert found.kinds == {"s0": "rows", "s1": "other"} and found.unread == []


# ---- several rules of one thing ---------------------------------------------------------


@EACH_LANGUAGE
def test_rules_that_say_one_thing_are_kept_once_with_all_their_statements(language: str):
    """The one that says which row is taken, before the one that says no more than that the rows
    are one thing, whichever stands first; and what one of them names is named."""
    plain, which = SAME[language], EDITION[language]
    of_order = {"which": NEWEST[language], "order": ["sheets.edition DESC"]}
    for said, n in (((plain, which), (1, 2)), ((which, plain), (2, 1))):
        one = rows(n[0], plain, "sheets.form_ref")
        two = rows(n[1], which, "sheets.form_ref", **of_order)
        kept = only(read_by(both(one, two), *said))
        assert kept.row == OneRow(table=SHEETS, each=["form_ref"], by="edition")
        assert kept.statements == [f"s{n[1] - 1}", f"s{n[0] - 1}"] and kept.told
        assert kept.quote == which


def test_rules_of_one_order_keep_as_much_of_it_as_all_say():
    more = "The newest edition alone stands, and of two the one read in last."
    model = both(
        rows(
            1,
            EDITION["en"],
            "sheets.form_ref",
            which=NEWEST["en"],
            order=["sheets.edition DESC"],
        ),
        rows(
            2,
            more,
            "sheets.form_ref",
            which=more,
            order=["sheets.edition DESC", "sheets.read_at DESC"],
        ),
    )
    kept = only(read_by(model, EDITION["en"], more))
    assert kept.row == OneRow(table=SHEETS, each=["form_ref"], by="edition")
    assert kept.statements == ["s0", "s1"]


def test_a_rule_that_names_what_its_rows_are_alike_in_names_it_for_another():
    named = "Two sheets of one form reference are one answer."
    for said, n in (((SAME["en"], named), (1, 2)), ((named, SAME["en"]), (2, 1))):
        one, two = rows(n[0], SAME["en"], "sheets.form_ref"), rows(n[1], named, "sheets.form_ref")
        assert only(read_by(both(one, two), *said)).told


def test_rules_of_other_things_are_each_kept():
    """Rows alike in the desk too are another thing than rows alike in the form alone."""
    model = both(
        rows(
            1, EDITION["en"], "sheets.form_ref", which=NEWEST["en"], order=["sheets.edition DESC"]
        ),
        rows(2, OF_A_DESK["en"], "sheets.form_ref", "sheets.desk_id"),
    )
    found = read_by(model, EDITION["en"], OF_A_DESK["en"])
    assert [x.statements for x in found.kept] == [["s0"], ["s1"]] and not found.apart


def test_a_rule_that_leaves_out_rows_of_a_thing_that_another_takes_is_not_the_same():
    """One takes the newest edition, whatever its state, and the other never a blank."""
    blank = "Of two sheets of one form reference a blank one is never the answer."
    never = {"among": "sheets.state <> 'X'", "among_said": "a blank one is never the answer"}
    model = both(
        rows(
            1, EDITION["en"], "sheets.form_ref", which=NEWEST["en"], order=["sheets.edition DESC"]
        ),
        rows(2, blank, "sheets.form_ref", **never),
    )
    found = read_by(model, EDITION["en"], blank)
    assert (found.kept, found.apart) == ([], {"s0": "rules_apart", "s1": "rules_apart"})


def test_rules_that_take_another_row_of_one_thing_are_none_of_them_kept():
    first = "Of the sheets of one form reference the first one read in stands."
    model = both(
        rows(
            1, EDITION["en"], "sheets.form_ref", which=NEWEST["en"], order=["sheets.edition DESC"]
        ),
        rows(
            2,
            first,
            "sheets.form_ref",
            which="the first one read in stands",
            order=["sheets.read_at ASC"],
        ),
        left(3, NOWHERE["en"], "sheets.copy_of IS NOT NULL"),
    )
    found = read_by(model, EDITION["en"], first, COPIES["en"])
    assert found.apart == {"s0": "rules_apart", "s1": "rules_apart"}
    assert [x.statements for x in found.kept] == [["s2"]]  # the rule of other rows is


def test_what_is_kept_stands_in_the_order_of_the_document():
    model = both(
        rows(1, SAME["en"], "sheets.form_ref"),
        left(2, NOWHERE["en"], "sheets.copy_of IS NOT NULL"),
    )
    found = read_by(model, SAME["en"], COPIES["en"])
    assert [x.statements for x in found.kept] == [["s0"], ["s1"]]


def test_rows_left_out_alike_are_kept_once():
    model = both(
        left(1, NOWHERE["en"], "sheets.copy_of IS NOT NULL"),
        left(2, "never", "NOT sheets.copy_of IS NULL"),
    )
    kept = only(read_by(model, COPIES["en"], "Copies never count."))
    assert kept.statements == ["s0", "s1"]


# ---- held to the words and to the catalog -------------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "code"),
    [
        (rows(1, "Two sheets are a pair", "sheets.form_ref"), "misquoted"),
        (rows(1, "", "sheets.form_ref"), "misquoted"),
        (rows(1, SAME["en"], "sheets.form_ref", which="the last one counts"), "misquoted"),
        (rows(1, SAME["en"], "sheets.form_ref", order=["sheets.read_at ASC"]), "order_unsaid"),
        (
            rows(1, SAME["en"], "sheets.form_ref", among="sheets.state = 'D'"),
            "among_unsaid",
        ),
        (
            rows(
                1, SAME["en"], "sheets.form_ref", which=LATER["en"], order=["sheets.sheet_id ASC"]
            ),
            "order_by_key",
        ),
        (rows(1, SAME["en"], "sheets.sheet_id"), "one_row_of_one"),
        (rows(1, SAME["en"], "sheets.form_ref", "sheets.sheet_id"), "one_row_of_one"),
        (rows(1, SAME["en"], "sheets.pages"), "one_row_of_no_thing"),
        (rows(1, SAME["en"], "sheets.day"), "one_row_of_no_thing"),
        (rows(1, SAME["en"], "sheets.number"), "not_read"),
        (rows(1, SAME["en"], "sheets.form_ref", "marks.score"), "not_read"),
        ({"n": 1, "kind": "rows"}, "not_said"),
        ({"n": 1, "kind": "left_out"}, "not_said"),
        (left(1, "a copy", "sheets.copy_of IS NOT NULL"), "misquoted"),
        (left(1, "one answer", "sheets.copy_of IS NOT NULL AND marks.score = 1"), "of_many_tables"),
        (left(1, "one answer", "sheets.state = 'Q'"), "value_unheld"),
        (
            left(1, "one answer", "sheets.sheet_id IN (SELECT copy_of FROM sheets)"),
            "not_computed",
        ),
    ],
)
def test_what_does_not_hold_is_told_back_once_and_kept_only_where_it_then_holds(
    wrote: dict[str, Any], code: str
):
    good = [rows(1, SAME["en"], "sheets.form_ref", which=LATER["en"])]
    model = Says([wrote], good, [wrote], good)
    assert only(read_by(model, SAME["en"])).row == OneRow(table=SHEETS, each=["form_ref"])
    assert len(model.told) == READINGS and all(x.count("\n- 1: ") == 1 for x in model.told)
    again = Says(*[[wrote]] * 6)
    assert read_by(again, SAME["en"]).apart == {"s0": code} and again.answers == []
    # Once told, it is read as nothing of the kind: what was lost by is kept, for whoever asks.
    lost = read_by(Says([wrote], [other(1)], [wrote], [other(1)]), SAME["en"])
    assert (lost.kept, lost.kinds, lost.lost) == ([], {"s0": "other"}, {"s0": code})
    for once in ([[wrote], [other(1)], [other(1)]], [[other(1)], [wrote], [other(1)]]):
        assert read_by(Says(*once), SAME["en"]).lost == {"s0": code}  # of one reading alone


# One that says the sheets are the same in a size too, by a name the catalog has not.
IN_LENGTH = {
    "en": "Sheets of one form reference, one answer day and one length are one sheet read twice.",
    "ko": "서식 참조와 응답일과 매수가 모두 같은 답안지는 두 번 올라와도 한 장으로 센다.",
    "ja": "用紙参照と回答日と枚数がすべて同じ用紙は、二度入っても一枚と数える。",
}


@EACH_LANGUAGE
def test_a_size_beside_a_key_is_asked_of_once_and_kept_where_it_is_written_again(language: str):
    said = IN_LENGTH[language]
    by_size = [rows(1, said, "sheets.form_ref", "sheets.day", "sheets.pages")]
    model = Says(*[by_size] * 4)
    kept = only(read_by(model, said))
    assert kept.row == OneRow(table=SHEETS, each=["form_ref", "day", "pages"]) and kept.told
    assert len(model.told) == READINGS and model.answers == []
    assert "`each` has pages in it, a size" in model.told[0]
    assert "right as it stands: write the same again" in model.told[0]
    # Asked, a reading may take it out, and the two have to say one thing of it.
    less = [rows(1, said, "sheets.form_ref", "sheets.day")]
    without = only(read_by(Says(by_size, less, by_size, less), said))
    assert without.row == OneRow(table=SHEETS, each=["form_ref", "day"])
    for third, each in ((by_size, ["form_ref", "day", "pages"]), (less, ["form_ref", "day"])):
        last = [third, third] if third is by_size else [third]
        parted = Says(by_size, by_size, less, *last)
        row = only(read_by(parted, said)).row
        assert row is not None and row.each == each and parted.answers == []


def test_a_size_that_was_not_asked_of_is_not_taken_as_meant():
    """What a reading was told of before was another fault: there is no turn left to ask in."""
    said = IN_LENGTH["en"]
    by_size = rows(1, said, "sheets.form_ref", "sheets.day", "sheets.pages")
    unread = rows(1, said, "sheets.number", "sheets.pages")
    assert read_by(Says(*[[unread], [by_size]] * 3), said).apart == {"s0": "one_row_by_size"}
    lost = read_by(Says([by_size], [other(1)], [by_size], [other(1)]), said)
    assert (lost.kept, lost.lost) == ([], {"s0": "one_row_by_size"})


def test_only_what_does_not_hold_or_was_not_answered_is_asked_again():
    said = (SAME["en"], "Sheets are blue.", COPIES["en"])
    bad = rows(1, SAME["en"], "sheets.sheet_id")
    first = [bad, other(2)]
    again = [rows(1, SAME["en"], "sheets.form_ref"), rows(2, "Sheets are blue.", "sheets.day")]
    again.append(left(3, NOWHERE["en"], "sheets.copy_of IS NOT NULL"))
    model = Says(first, again, first, again)
    found = read_by(model, *said)
    # What held the first time is not read again, whatever the second answer says of it.
    assert found.kinds == {"s0": "rows", "s1": "other", "s2": "left_out"}
    [told, _] = model.told
    assert "\n- 1: " in told and "\n- 3: it is not answered" in told and "\n- 2: " not in told


def test_a_rule_that_is_not_of_its_form_fails_no_other():
    bad = {"n": 1, "kind": "rows", "rows": {"quote": SAME["en"]}}
    answer = [bad, left(2, NOWHERE["en"], "sheets.copy_of IS NOT NULL")]
    found = read_by(Says(*[answer] * 4), SAME["en"], COPIES["en"])
    assert found.kinds == {"s1": "left_out"} and found.unread == ["s0"]


@EACH_LANGUAGE
def test_rows_in_an_order_are_of_no_other_thing_than_their_words_name(language: str):
    """Of rows in no order the data tells whether they are one thing, whatever the words call
    it."""
    of_desk = OF_A_DESK[language]
    order = {"which": FIRST[language], "order": ["sheets.read_at ASC"]}
    ordered = [rows(1, of_desk, "sheets.form_ref", **order)]
    model = Says(*[ordered] * 6)
    assert read_by(model, of_desk).apart == {"s0": "one_row_unsaid"}
    assert "desk_id" in model.told[0]
    both_named = both(rows(1, of_desk, "sheets.form_ref", "sheets.desk_id", **order))
    row = only(read_by(both_named, of_desk)).row
    assert row == OneRow(table=SHEETS, each=["form_ref", "desk_id"], by="read_at", earliest=True)
    unordered = both(rows(1, of_desk, "sheets.form_ref", which=FIRST[language]))
    kept = only(read_by(unordered, of_desk))
    assert kept.row == OneRow(table=SHEETS, each=["form_ref"]) and not kept.told


def test_an_order_is_by_the_date_its_clause_names():
    said = "Of two sheets of one form reference the one of the later answer day stands."
    which = "the one of the later answer day stands"
    by = {
        c: [rows(1, said, "sheets.form_ref", which=which, order=[f"sheets.{c} DESC"])]
        for c in ("read_at", "day")
    }
    assert read_by(Says(*[by["read_at"]] * 6), said).apart == {"s0": "one_row_by_another"}
    assert only(read_by(Says(*[by["day"]] * 2), said)).row == OneRow(
        table=SHEETS, each=["form_ref"], by="day"
    )


def test_the_key_of_the_rows_is_an_order_where_it_is_a_time():
    of = SURVEY.table(SHEETS)
    timed = of.model_copy(update={"key_columns": ["read_at"]})
    view = SURVEY.model_copy(
        update={"tables": [timed if t.id == SHEETS else t for t in SURVEY.tables]}
    )
    said = rows(1, SAME["en"], "sheets.form_ref", which=LATER["en"], order=["sheets.read_at ASC"])
    row = only(read_by(both(said), SAME["en"], view=view)).row
    assert row == OneRow(table=SHEETS, each=["form_ref"], by="read_at", earliest=True)


# ---- borne out --------------------------------------------------------------------------


def alike(things: int, same: int, outcome: str = "read") -> RowsAlike:
    return RowsAlike.model_validate({"outcome": outcome, "things": things, "same": same})


@pytest.mark.parametrize(
    ("data", "upheld"),
    [
        (None, False),
        (alike(49, 49), True),
        (alike(112, 111), True),
        (alike(3, 2), True),
        (alike(4, 2), False),  # as many of them written otherwise as again
        (alike(98, 0), False),
        (alike(0, 0, "failed"), False),
        (alike(49, 49, "over_budget"), False),
    ],
)
def test_rows_in_no_order_are_borne_out_by_rows_alike_throughout(
    data: RowsAlike | None, upheld: bool
):
    row = OneRow(table=SHEETS, each=["form_ref"])
    for told in (True, False):
        kept = Repeats(statements=["s0"], quote="q", row=row, told=told, data=data)
        assert kept.upheld is upheld
    ordered = Repeats(
        statements=["s0"], quote="q", row=row.model_copy(update={"by": "edition"}), data=data
    )
    assert ordered.upheld


def test_rows_said_to_be_alike_in_a_size_are_borne_out_where_no_other_size_parts_them():
    """Two entries of one parcel, by hand and by the scanner, are told apart by the way and the time
    and are never alike throughout: the words say that they are of one weight too."""
    parted = alike(6, 0).model_copy(update={"apart": {"way": 6, "typed_at": 5}})
    row = OneRow(table=SHEETS, each=["form_ref", "day", "weight"])

    def borne_out(sizes: set[str], data: RowsAlike | None = parted, **said: Any) -> bool:
        said = {"statements": ["s0"], "quote": "q", "row": row, **said}
        return Repeats(data=data, **said).borne_out(sizes)

    assert borne_out({"weight", "price"})
    assert not borne_out({"weight", "price"}, told=False)
    # What they are alike in is no size, or another size parts them, or nothing was read of them.
    assert not borne_out({"price"})
    assert not borne_out(
        {"weight", "price"}, parted.model_copy(update={"apart": {"way": 6, "price": 1}})
    )
    assert not borne_out({"weight"}, None)
    assert not borne_out({"weight"}, alike(6, 0, "over_budget"))
    # And those borne out without it are, whatever the sizes.
    assert borne_out(set(), alike(3, 3)) and borne_out({"weight"}, alike(3, 3))
    left = Condition(table=SHEETS, column="state", op="=", value="X")
    assert Repeats(statements=["s0"], quote="q", left_out=left).borne_out(set())


def test_where_nothing_repeats_so_far_a_rule_that_names_its_thing_is_borne_out():
    row = OneRow(table=SHEETS, each=["form_ref"])
    for told in (True, False):
        kept = Repeats(statements=["s0"], quote="q", row=row, told=told, data=alike(0, 0))
        assert kept.upheld is told


def test_what_is_kept_reads_back_as_it_was():
    row = OneRow(table=SHEETS, each=["form_ref"])
    tree = ConditionTree(
        any_of=[
            Condition(table=SHEETS, column="copy_of", op="is not null", value=""),
            Condition(table=SHEETS, column="state", op="=", value="X"),
        ]
    )
    for kept in (
        Repeats(statements=["s0"], quote="q", row=row, told=False, data=alike(3, 3)),
        Repeats(statements=["s0"], quote="q", left_out=tree),
    ):
        assert Repeats.model_validate_json(kept.model_dump_json()) == kept
        assert kept.table == SHEETS


# ---- what is asked ------------------------------------------------------------------------


def test_only_a_document_that_says_something_is_counted_once_is_asked():
    statements = stated("a", "b", "c", "d")
    roles: dict[str, str | None] = {"s0": COUNTS, "s1": "date", "s2": COUNTS, "s3": None}
    assert asked(statements, roles) == []
    assert asked(statements, {**roles, "s3": ONCE}) == [[0, 2, 3]]
    assert asked(statements, {}) == []


def test_what_stands_with_a_rule_that_says_it_is_asked_first(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(module, "RULES_AT_ONCE", 2)
    monkeypatch.setattr(module, "MOST_CALLS", 2)
    statements = [
        s.model_copy(
            update={"id": f"s{i}", "evidence": s.evidence.model_copy(update={"segment": at})}
        )
        for i, (at, s) in enumerate(
            zip((0, 0, 1, 1, 2, 2), stated("a", "b", "c", "d", "e", "f"), strict=True)
        )
    ]
    roles: dict[str, str | None] = {s.id: COUNTS for s in statements}
    assert asked(statements, {**roles, "s3": ONCE}) == [[2, 3], [0, 1]]


def test_a_call_is_shown_the_statements_beside_a_rule_that_says_it():
    statements = [
        *stated("Sheets arrive by post.", SAME["en"]),
        *(
            s.model_copy(
                update={"id": f"t{i}", "evidence": s.evidence.model_copy(update={"segment": 1})}
            )
            for i, s in enumerate(stated("Blank sheets do not count.", "Desks close at five."))
        ),
    ]
    roles: dict[str, str | None] = {"s1": ONCE, "t0": COUNTS}
    [part] = asked(statements, roles)
    shown = json.loads(request_text(statements, {0: " Reading in ", 1: "Counting"}, roles, part))
    assert shown == {
        "sections": [
            {
                "heading": "Reading in",
                "statements": [{"says": "Sheets arrive by post."}, {"n": 2, "says": SAME["en"]}],
            },
            {
                "heading": "Counting",
                "statements": [{"n": 3, "says": "Blank sheets do not count."}],
            },
        ]
    }


def test_the_keys_and_the_sizes_are_told_beside_the_catalog():
    told = json.loads(keys_text(SURVEY).removeprefix("KEYS "))
    assert told[SHEETS] == {"key": ["sheet_id"], "rows": 900} and told[MARKS] == {
        "key": ["mark_id"]
    }
    of = SURVEY.table(SHEETS).model_copy(update={"key_verified": False, "rows": None})
    unknown = SURVEY.model_copy(update={"tables": [of]})
    assert json.loads(keys_text(unknown).removeprefix("KEYS ")) == {SHEETS: {}}


class Client:
    """The model service, and what it was asked."""

    def __init__(self, answer: Callable[[], dict[str, Any]]):
        self.answer, self.asked = answer, list[dict[str, Any]]()

    def converse(self, **request: Any) -> dict[str, Any]:
        self.asked.append(request)
        use = {"toolUse": {"toolUseId": "t", "name": TOOL, "input": self.answer()}}
        return {
            "output": {"message": {"role": "assistant", "content": [use]}},
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "stopReason": "tool_use",
        }


def test_the_model_is_shown_the_catalog_and_the_keys_and_what_is_untrusted():
    client = Client(lambda: {"rules": [other(1)]})
    ask = module.asking(client, "m", "CATALOG {}", keys_text(SURVEY))
    assert ask([{"role": "user", "content": [{"text": "{}"}]}]) == {"rules": [other(1)]}
    [request] = client.asked
    texts = [b["text"] for b in request["system"] if "text" in b]
    assert texts[0].startswith("You read what one business document says of rows that repeat")
    assert "CATALOG {}" in texts and keys_text(SURVEY) in texts
    # Every kind the schema offers is told of, and none other.
    kinds = tool_spec()["toolSpec"]["inputSchema"]["json"]["$defs"]["RuleSaid"]["properties"][
        "kind"
    ]["enum"]
    assert kinds == ["rows", "left_out", "figure", "other"]
    assert all(f"- {kind}: " in texts[0] for kind in kinds)
