"""The day from which on a document counts rows as it says ("it holds for every stay that ended
from 1 May 2031"), where it says nothing of those before: read of its words, and of its rules,
beside a calculation written for every row (core.query.document_calculation), in the project's
languages; what a question asks of it is test_in_force's. A made-up kennel; no model is asked."""

from typing import Any, NamedTuple

import pytest
from test_calculation_reading import definition
from test_calculation_things import concept
from test_in_force import (
    DAY,
    EN,
    KENNEL,
    SAID,
    STAY,
    STAYS,
    WALK,
    WALKS,
    Said,
    of,
    stays,
    whole,
)
from test_open_classes import Reads
from test_query_semantics import column, join, snapshot

from core.documents.definition_rules import Rule
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query import document_calculation as dc
from core.query.definition_meaning import forms_of, one_of_documents, short_of_rules
from core.query.document_held import document_id, minted
from core.query.held import HeldDefinition


class Also(NamedTuple):
    """The same of a day of its middle and of a month alone, and what another reading would ask of
    the rows before it."""

    mid: str
    month: str
    asks: str


ALSO = {
    "en": Also(
        "It holds for every stay that ended from 14 May 2031.",
        "It holds for every stay that ended from May 2031.",
        "How is it counted for a stay that ended before 1 May 2031?",
    ),
    "ko": Also(
        "2031년 5월 14일부터 끝난 숙박에 적용한다.",
        "2031년 5월부터 끝난 숙박에 적용한다.",
        "2031년 5월 1일 전에 끝난 숙박은 어떻게 세나요?",
    ),
    "ja": Also(
        "2031年5月14日以降に終わった宿泊に適用する。",
        "2031年5月以降に終わった宿泊に適用する。",
        "2031年5月1日より前に終わった宿泊はどう数えますか?",
    ),
}
LANGUAGES = pytest.mark.parametrize(
    ("said", "also"), [(SAID[x], ALSO[x]) for x in SAID], ids=list(SAID)
)
LOAD = "SUM(walks.minutes) FILTER (WHERE walks.minutes >= 10)"


def record(said: Said, sql: str = LOAD, clause: str = "", **more: Any) -> dict:
    """A reading of the words, from the day on."""
    day = {"quote": clause or said.since, "day": DAY, "column": "stays.left_on"}
    return {
        "kind": "measures",
        "says_how": said.how,
        "measures": [{"label": said.word, "sql": sql}],
        "from_day": day,
        **more,
    }


def words(said: Said, clause: str | None = None) -> DocumentDefinition:
    return definition(said.word, f"{said.how}\n{said.since if clause is None else clause}")


def read_as(d: DocumentDefinition, wrote: dict, *rules: Rule, view=KENNEL):
    return dc.held_to_words(view, d, [], wrote, rules)


def held(d: DocumentDefinition, wrote: dict, *rules: Rule) -> HeldDefinition:
    found = read_as(d, wrote, *rules)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def faults(d: DocumentDefinition, wrote: dict, *rules: Rule) -> list[str]:
    found = read_as(d, wrote, *rules)
    assert isinstance(found, list), found
    return [f.code for f in found]


@LANGUAGES
def test_the_day_stands_beside_a_calculation_written_for_every_row(said, also):
    found = held(words(said), record(said))
    assert found.since is not None and found.since.says == said.since
    at = found.since.rows
    assert (at.table, at.column, at.op, at.value) == (STAY, "left_on", ">=", DAY)
    assert found.structure() == whole(said).structure()
    # No part of what is computed: the same calculation with no day is written alike.
    plain = held(words(said, ""), {**record(said), "from_day": None})
    assert plain.since is None and plain.structure() == found.structure()
    assert plain.tag() == found.tag() and "since" not in plain.model_dump()
    # Nor is its clause one of those left out, as an answer says them.
    kept = read_as(words(said), record(said))
    assert kept.left_out == []


@LANGUAGES
def test_a_day_another_document_says_is_taken_from_it_whatever_the_reading_calls_its_rule(
    said, also
):
    """The clause is quoted from it, and a question is told it: a rule that is said to change
    nothing of the number is not only what the calculation was read beside."""
    memo, evening = (Rule(x, of="Memo.pdf") for x in (said.since, f"{said.word}: 19:00."))
    unchanged = [{"n": n, "use": "unchanged"} for n in (1, 2)]
    plain, dated = words(said, ""), {**record(said), "rules": unchanged}
    found = read_as(plain, dated, evening, memo)
    assert HeldDefinition.model_validate(found.held).since.says == said.since
    assert found.carried == [2]
    # Not where the definition's own document says it: beside the word, or in a rule of its own.
    assert read_as(words(said), dated, evening, memo).carried == []
    assert read_as(plain, dated, Rule(said.since), memo).carried == []


@LANGUAGES
def test_a_month_said_with_its_year_is_from_its_first_day(said, also):
    found = held(words(said, also.month), record(said, clause=also.month))
    assert found.since is not None and found.since.rows.value == DAY
    late = {**record(said, clause=also.month)["from_day"], "day": "2031-05-02"}
    assert faults(words(said, also.month), {**record(said), "from_day": late}) == [
        "from_day_unsaid"
    ]
    # Of a day it says, no other of that month.
    for whole_, first in ((said.since, "2031-05-02"), (also.mid, DAY)):
        other = {**record(said, clause=whole_)["from_day"], "day": first}
        assert faults(words(said, whole_), {**record(said), "from_day": other}) == [
            "from_day_unsaid"
        ]


@pytest.mark.parametrize("day", ["令和13年5月1日", "令和十三年五月一日", "二〇三一年五月一日"])
def test_a_year_of_an_era_and_figures_in_letters_write_a_day_as_any_other(day):
    said, month = SAID["ja"], f"{day.partition('月')[0]}月"
    for clause in (
        f"{day}以降に終わった宿泊に適用する。",
        f"{month}以降に終わった宿泊に適用する。",
    ):
        found = held(words(said, clause), record(said, clause=clause))
        assert found.since is not None and found.since.rows.value == DAY
        for other in ("2030-05-01", "2032-05-01", "2031-04-01", "2031-05-02"):
            late = {**record(said, clause=clause)["from_day"], "day": other}
            assert faults(words(said, clause), {**record(said), "from_day": late}) == [
                "from_day_unsaid"
            ]
    # And one that a condition of the calculation is on, none of its figures left unsaid.
    clause = f"{day}以降に終わった宿泊の分だけを数える。"
    since = {**record(said, sql=f"{LOAD[:-1]} AND stays.left_on >= DATE '{DAY}')")}
    assert held(words(said, clause), {**since, "from_day": None}).since is None


@pytest.mark.parametrize(
    ("written", "day"),
    [
        ("明治元年10月23日", "1868-10-23"),
        ("明治45年7月29日", "1912-07-29"),
        ("大正元年7月30日", "1912-07-30"),
        ("昭和元年12月25日", "1926-12-25"),
        ("昭和 64 年 1 月 7 日", "1989-01-07"),
        ("平成 十二 年 三 月 四 日", "2000-03-04"),
        ("平成元年1月8日", "1989-01-08"),
        ("平成三十一年四月三十日", "2019-04-30"),
        ("令和元年五月", "2019-05-01"),
        ("令和1年5月1日", "2019-05-01"),
        ("令和一年五月一日", "2019-05-01"),
        ("平成1年1月8日", "1989-01-08"),
        ("令和30年4月1日", "2048-04-01"),
        ("令和九十九年十二月三十一日", "2117-12-31"),
        ("令和１３年１０月２０日", "2031-10-20"),
        ("令和十年十月十日", "2028-10-10"),
        ("二〇三〇年十二月二十一日", "2030-12-21"),
        ("令和13.4.5", "2031-04-05"),
    ],
)
def test_an_era_s_years_are_counted_from_its_first(written, day):
    [((start, end), found)] = dc.day_places(f"第3版は{written}に出た。")
    assert found.isoformat() == day and written.startswith(f"第3版は{written}"[start:end])


def test_a_day_of_an_era_s_year_still_to_come_is_counted_from():
    said, clause = SAID["ja"], "令和30年4月1日以降に終わった宿泊に適用する。"
    since = {**record(said, clause=clause)["from_day"], "day": "2048-04-01"}
    found = held(words(said, clause), {**record(said), "from_day": since})
    assert found.since is not None and found.since.rows.value == "2048-04-01"


@pytest.mark.parametrize(
    "written", ["令和13年度", "令和13年", "五月一日", "令和13年13月", "十年", "12031年5月1日"]
)
def test_a_year_or_a_day_by_itself_writes_no_day_to_count_from(written):
    assert dc.day_places(f"第3版は{written}に出た。") == []


@LANGUAGES
def test_a_day_the_document_says_elsewhere_is_read_of_its_rule(said, also):
    rule = Rule(says=said.since, quote=said.since)
    wrote = record(said, rules=[{"n": 1, "use": "computed"}])
    assert held(words(said, ""), wrote, rule).since is not None
    # A rule of a day that neither a condition nor the reading's own clause is on is told of.
    without = {**wrote, "from_day": None}
    assert faults(words(said, ""), without, rule) == ["rule_undated"]


def wrong(**of: str) -> dict:
    return {**record(EN), "from_day": {**record(EN)["from_day"], **of}}


@pytest.mark.parametrize(
    ("wrote", "told"),
    [
        (wrong(day="2031-05-02"), "from_day_unsaid"),
        (wrong(day="1 May 2031"), "from_day_unsaid"),
        (wrong(quote="It holds for every stay"), "from_day_unsaid"),
        (wrong(quote="It holds for a stay that ended from 1 May 2031"), "misquoted"),
        (wrong(column="stays.fee"), "from_day_unread"),
        (wrong(column="stays.size"), "from_day_unread"),
        (wrong(column="stays.ended"), "from_day_unread"),
        (wrong(column="COALESCE(stays.left_on, stays.came_on)"), "from_day_unread"),
        ({**record(EN), "says_how": EN.since}, "how_left_out"),
    ],
    ids=[
        "another day", "no day", "a clause of no day", "not theirs", "no date", "a code",
        "no column", "two dates", "how it is made",
    ],
)  # fmt: skip
def test_a_day_that_is_not_the_words_own_is_told(wrote, told):
    assert told in faults(words(EN), wrote)


def test_a_clause_that_is_not_the_words_is_told_as_that_of_the_day():
    found = read_as(words(EN), wrong(quote="Every stay that ended from 1 May 2031"))
    assert [f.said for f in found if f.code == "misquoted"] == [
        "from_day quotes what the words do not say: 'Every stay that ended from 1 May 2031'"
    ]


def test_a_column_its_clause_names_is_told_by_the_day():
    clause = "It holds for every stay whose left_on is 1 May 2031 or later."
    d = words(EN, clause).model_copy(update={"named": [(STAY, "left_on")]})
    assert held(d, record(EN, clause=clause)).since is not None
    assert faults(d, {**record(EN), "from_day": None}) == ["number_unused", "name_unread"]


@pytest.mark.parametrize("column_", ["stays.left_on", "stays.came_on"])
@pytest.mark.parametrize("sign", [">=", "<"])
def test_a_calculation_that_counts_by_the_day_itself_has_none_beside_it(sign, column_):
    twice = record(EN, sql=f"{LOAD[:-1]} AND {column_} {sign} DATE '{DAY}')")
    assert faults(words(EN), twice) == ["from_day_twice"]
    # With none beside it, it is what the words of a day on each side of it come to.
    assert held(words(EN), {**twice, "from_day": None}).since is None


def test_a_date_the_rows_counted_do_not_reach_tells_none_of_them():
    apart = snapshot([STAYS, WALKS])
    found = read_as(words(EN), record(EN), view=apart)
    assert isinstance(found, list) and [f.code for f in found] == ["from_day_unread"]


def test_which_relation_the_date_is_read_by_is_its_owners_to_say():
    twice = WALKS.model_copy(
        update={"columns": [*WALKS.columns, column("next_id", "string", "identifier")]}
    )
    ways = [join(WALK, STAY, ("stay_id", "stay_id")), join(WALK, STAY, ("next_id", "stay_id"))]
    ways[1] = ways[1].model_copy(update={"id": "next"})
    view = snapshot([STAYS, twice], ways)
    found = read_as(words(EN), record(EN), view=view)
    assert found.why == "open" and [x.why for x in found.lacks] == ["which_join"]
    # Though the first of its figures is of the stays themselves.
    how = "The walk time is the minutes walked over the number of stays."
    each = [
        {"label": "stays", "sql": "COUNT(stays.stay_id)"},
        {"label": "minutes walked", "sql": "SUM(walks.minutes)"},
        {"label": "walk time", "sql": '"minutes walked" / "stays"'},
    ]
    made = {**record(EN), "says_how": how, "measures": each}
    found = read_as(definition("Walk time", f"{how}\n{EN.since}"), made, view=view)
    assert found.why == "open" and [x.why for x in found.lacks] == ["which_join"]


def test_a_day_of_what_the_many_rows_of_one_thing_come_to_is_left_open():
    how = "A long stay is one whose walks add up to more than 50 minutes."
    d = definition("Long stay", f"{how}\n{EN.since}")
    each = "EACH(walks.stay_id, SUM(walks.minutes)) > 50"
    wrote = {**record(EN), "says_how": how, "kind": "condition", "condition": each, "measures": []}
    found = read_as(d, wrote)
    assert found.why == "open" and [(x.name, x.why) for x in found.lacks] == [
        (EN.since, "operation")
    ]


# The kennel, each stay one row of it, and what a stay is called.
OF_STAYS = snapshot(
    [
        STAYS.model_copy(update={"key_columns": ["stay_id"], "key_verified": True}),
        WALKS.model_copy(update={"key_columns": ["walk_id"], "key_verified": True}),
    ],
    KENNEL.joins,
).model_copy(
    update={"concepts": [concept("Stay", "숙박", "宿泊", f"{STAY}.stay_id", f"{WALK}.stay_id")]}
)
OF_AN_EDITION = {
    "en": (
        "A long stay is one whose walks add up to more than 50 minutes.",
        "Page 7 lists them.",
        "| Third edition | 1 May 2031 | Long stays are told by the minutes walked |",
    ),
    "ko": (
        "긴 숙박은 산책 시간을 더해 50분을 넘는 숙박이다.",
        "목록은 7쪽에 있다.",
        "| 제3판 | 2031년 5월 1일 | 긴 숙박을 산책한 시간으로 정했다 |",
    ),
    "ja": (
        "長い宿泊とは、散歩の合計が50分を超える宿泊をいう。",
        "一覧は7ページにある。",
        "| 第3版 | 2031年5月1日 | 長い宿泊を散歩した時間で決めることにした |",
    ),
}


class Again(Reads):
    """A model that writes the same again whenever something of it is asked."""

    def converse(self, **request: Any) -> dict[str, Any]:
        if len(request["messages"]) > 1:
            self.records.insert(0, self.last)
        self.last = self.records[0]
        return super().converse(**request)


@pytest.mark.parametrize("lang", OF_AN_EDITION)
def test_whether_a_day_is_of_the_rows_of_a_thing_is_told_by_two_readings_of_three(lang):
    """2026-12-27: the day an edition of the page is of was read once as the day from which on its
    rows are counted so. That reading ended it, and the next was never asked for."""
    how, page, edition = OF_AN_EDITION[lang]
    d, rule = definition("Long stay", how, page), Rule("The page was changed.", edition)
    aside, of_edition = ({"quote": x, "why": "note"} for x in (page, edition))

    def reads(*wrote: dict) -> tuple[ReadCalculation, int]:
        model = Again(*wrote)
        found = dc.read(model, "m", OF_STAYS, d, [], "the catalog", [rule])
        return found, len(wrote) - len(model.records)

    def long(minutes: int = 50, **more: Any) -> dict:
        each = f"EACH(walks.stay_id, SUM(walks.minutes)) > {minutes}"
        kept = {"kind": "condition", "says_how": how, "condition": each}
        left = {"left_out": [aside], "rules": [{"n": 1, "use": "unchanged"}]}
        return {**kept, **left, **more}

    noted = long(left_out=[aside, of_edition])
    dated = long(from_day={"quote": edition, "day": DAY, "column": "stays.left_on"})
    for readings in ((noted, dated, noted), (dated, noted, noted)):
        found, asked = reads(*readings)
        assert asked == 3 and found.held is not None
        kept = HeldDefinition.model_validate(found.held)
        assert kept.since is None and kept.rows_in and found.left_out == [page, edition]
    # By two alike and no fewer; and the day two say it is of leaves it open.
    missing = [{"name": "stays", "why": "other", "asks": "?"}]
    for *readings, asked in (
        (noted, dated, dated, 3),
        (dated, noted, dated, 3),
        (dated, dated, 2),
        (dated, long(missing=missing), 2),
        (dated, noted, long(left_out=noted["left_out"], minutes=51), 3),
    ):
        found, times = reads(*readings)
        assert (found.held, found.why, times) == (None, "open", asked)
        assert [(x.name, x.why) for x in found.lacks] == [(edition, "operation")]
    # Of no calculation it is no more than what the words leave open.
    wrong = {**dated, "condition": "EACH(walks.stay_id, SUM(walks.minutes)) > 60"}
    found, asked = reads(wrong)
    assert (found.held, found.why, asked) == (None, "open", 1)


def test_a_rule_said_not_to_be_written_beside_a_day_is_the_rule_s_to_settle():
    """One of three that leaves the number of a rule out has not said that it changes nothing."""
    how, _, edition = OF_AN_EDITION["en"]
    rules = [Rule("The page was changed.", edition), Rule("A stay of 9 walks is long as well.")]
    d = definition("Long stay", how)
    aside = [{"quote": x, "why": "note"} for x in (edition, rules[1].says)]
    each = "EACH(walks.stay_id, SUM(walks.minutes)) > 50"
    wrote = {"kind": "condition", "says_how": how, "condition": each}

    def answered(use: str, **more: Any) -> dict:
        return {**wrote, "rules": [{"n": 1, "use": "unchanged"}, {"n": 2, "use": use}], **more}

    noted = answered("unchanged", left_out=aside)
    day = {"quote": edition, "day": DAY, "column": "stays.left_on"}
    marked = answered("unwritten", left_out=aside[1:], from_day=day)
    model = Again(noted, marked, noted)
    found = dc.read(model, "m", OF_STAYS, d, [], "the catalog", rules)
    assert (found.held, found.why, len(model.records)) == (None, "open", 1)


def test_of_three_readings_two_on_each_matter_are_of_one_day_too():
    """What the number is told by two, whose it is by two, and from which day on by all three."""

    def read_(kind: str, of_: str, **more: Any) -> ReadCalculation:
        expression = {"column": {"table": STAY, "column": of_}}
        if kind == "figure":
            found = stays(kind, figure=expression, **more)
        else:
            total = {"aggregation": "sum", "table": STAY, "label": "n", "expression": expression}
            found = stays(kind, measures=[total], **more)
        return ReadCalculation(held=found.model_dump(mode="json"))

    later = {"rows": of("left_on", ">=", "2031-06-01"), "says": EN.since}
    each, total, other = read_("figure", "tip"), read_("measures", "tip"), read_("measures", "fee")
    assert dc._by_two_on_each(KENNEL, [each, total, other]) == total
    # Made of the rules any of the three says it carries out; where one does not say, of any.
    those = enumerate((each, total, other), 1)
    told = [read.model_copy(update={"carried": [n]}) for n, read in those]
    assert dc._by_two_on_each(KENNEL, told).carried == [1, 2, 3]
    assert dc._by_two_on_each(KENNEL, [*told[:2], other]).carried is None
    for since in (later, None):
        apart = read_("measures", "fee", since=since)
        assert dc._by_two_on_each(KENNEL, [each, total, apart]) is None
        assert dc._by_two_on_each(KENNEL, [apart, each, total]) is None


@LANGUAGES
def test_two_readings_are_one_where_they_count_from_one_day_by_one_date(said, also):
    def reads(*wrote: dict) -> ReadCalculation:
        return dc.read(Reads(*wrote), "m", KENNEL, words(said), [], "the catalog")

    other = {**record(said)["from_day"], "column": "stays.came_on"}
    aside = [{"quote": said.since, "why": "note"}]
    dated, by_other = record(said), {**record(said), "from_day": other}
    without = {**record(said), "from_day": None, "left_out": aside}
    of = [reads(dated, dated), reads(dated, by_other, dated), reads(without, dated, dated)]
    assert all(HeldDefinition.model_validate(x.held).since is not None for x in of)
    assert reads(dated, without, without).held.get("since") is None
    assert reads(dated, by_other, without).why == "readings_apart"
    # Which words of the clause each quotes is one.
    part = {**dated["from_day"], "quote": said.since[:-1]}
    assert reads(dated, {**record(said), "from_day": part}).held is not None
    # One that asks how the rows before it are counted asks what the other leaves to a question.
    asking = {**without, "missing": [{"name": said.word, "why": "which_rows", "asks": also.asks}]}
    assert reads(dated, asking, dated).held is not None
    more = {"name": "stays", "why": "which_rows", "asks": "?"}
    assert reads(dated, {**asking, "missing": [*asking["missing"], more]}).why == "open"


def defined(said: Said, wrote: dict, of: str = "guide") -> DocumentDefinition:
    """The document's definition with what its words were read to."""
    d = words(said).model_copy(update={"document_id": of, "document_name": of})
    found = read_as(d, wrote)
    assert isinstance(found, ReadCalculation) and found.held, found
    return d.model_copy(update={"calculation": found})


def test_the_date_is_read_by_who_may_see_it_as_every_column_of_the_calculation_is():
    from core.knowledge.document_definitions import read_by

    assert (STAY, "left_on", False) in {*read_by(whole().model_dump(mode="json"))}


def test_a_sentence_read_with_no_day_says_less_than_the_calculation():
    structure = StructuredDefinition.model_validate(
        {
            "table": WALK,
            "aggregation": "sum",
            "column": "minutes",
            "conditions": [{"table": WALK, "column": "minutes", "op": ">=", "value": "10"}],
            "mapped": True,
        }
    ).model_dump(mode="json")
    dated = defined(EN, record(EN)).model_copy(update={"structure": structure})
    assert short_of_rules(KENNEL, [dated]) == {0}
    plain = dated.model_copy(update={"calculation": dated.calculation.model_copy()})
    plain.calculation.held = {k: v for k, v in dated.calculation.held.items() if k != "since"}
    assert short_of_rules(KENNEL, [plain]) == set()


def test_what_is_made_of_one_is_given_to_a_question_where_it_counts_from_the_same_day():
    """Its rows before that day are its document's to say too, and the question asks of them."""
    d = defined(EN, record(EN))
    assert dc.as_read(KENNEL, d, [d]).since.rows.value == DAY
    aside = [{"quote": EN.since, "why": "note"}]
    plain = defined(EN, {**record(EN), "from_day": None, "left_out": aside})
    pinned = {EN.word: dc.says(d)}

    def made(of_: DocumentDefinition) -> DocumentDefinition:
        found = of_.model_copy(update={"word": "Load twice"})
        kept = of_.calculation.held | {"id": document_id("guide", found.word), "term": found.word}
        update = {"held": kept, "written_with": pinned}
        found.calculation = of_.calculation.model_copy(update=update)
        return found

    each = {"dated": d, "plain": plain}
    given = {
        (a, b): dc.as_read(KENNEL, made(each[a]), [made(each[a]), each[b]]) is not None
        for a in each
        for b in each
    }
    assert given == {
        ("dated", "dated"): True, ("dated", "plain"): True,
        ("plain", "dated"): False, ("plain", "plain"): True,
    }  # fmt: skip
    later = d.model_copy(update={"calculation": d.calculation.model_copy(deep=True)})
    later.calculation.held["since"]["rows"]["value"] = "2031-06-01"
    assert dc.as_read(KENNEL, made(d), [made(d), later]) is None


def test_a_formula_code_reads_is_none_where_its_document_counts_from_a_day():
    d = definition("Stay price", "Stay price = fee - tip", EN.since)
    d = d.model_copy(update={"formula": "Stay price = fee - tip"})
    assert minted(KENNEL, d).held is not None
    wrote = {
        "kind": "figure", "figure": "stays.fee - stays.tip", "from_day": record(EN)["from_day"],
    }  # fmt: skip
    found = read_as(d, wrote)
    assert found.held["since"]["rows"]["value"] == DAY
    dated = d.model_copy(update={"calculation": found})
    assert (minted(KENNEL, dated).held, minted(KENNEL, dated).why) == (None, "from_a_day")
    # Nor is one made of it by its formula alone.
    twice = d.model_copy(update={"word": "Twice", "formula": "Twice = Stay price * 2"})
    assert minted(KENNEL, twice, [d]).held is not None
    assert minted(KENNEL, twice, [dated]).why == "from_a_day"


def test_documents_that_count_from_other_days_say_two_things():
    wrote = record(EN)
    a, b = defined(EN, wrote), defined(EN, wrote, of="memo")
    later = "It holds for every stay that ended from 1 June 2031."
    c = words(EN, later).model_copy(update={"document_id": "memo", "document_name": "memo"})
    day = {"quote": later, "day": "2031-06-01", "column": "stays.left_on"}
    c.calculation = read_as(c, {**wrote, "from_day": day})
    held_of = [HeldDefinition.model_validate(x.calculation.held) for x in (a, b, c)]
    assert dc.alike(KENNEL, held_of[0], held_of[1])
    assert not dc.alike(KENNEL, held_of[0], held_of[2])
    assert dc.read_otherwise(KENNEL, a, a.calculation, [b]) == []
    assert dc.read_otherwise(KENNEL, a, a.calculation, [c]) == ["memo"]
    assert one_of_documents(KENNEL, [a, c], [a, c]) is None
    assert [f.since.value for f in forms_of(KENNEL, [a], [a])] == [DAY]
