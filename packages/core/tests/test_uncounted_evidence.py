"""What the calculations of a project's documents and the data say of the rows a rule leaves out
of every figure (core.query.uncounted_evidence): which rows each calculation read with the rule
counts, and whether those and the rule leave out the same ones. A made-up survey, its queries run
on DuckDB."""

from collections.abc import Collection, Sequence
from datetime import date
from typing import Any

import pytest
from test_query_semantics import column, join, snapshot
from test_repeated_rows import ident, keyed
from test_rows_alike import Asks

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, RuleLeft
from core.knowledge.model import KnowledgeSnapshot
from core.query import uncounted_evidence as module
from core.query.document_uncounted import Counted, RowsOut
from core.query.held import HeldDefinition
from core.query.spec import Condition, ConditionTree
from core.query.uncounted_evidence import (
    Carried,
    Carrying,
    carried,
    read_out,
    read_with,
    waiting,
)

DESKS, SHEETS, MARKS, PAIRS = "svy.desks", "svy.sheets", "svy.marks", "svy.pairs"
FIRST = join(PAIRS, SHEETS, ("first_id", "sheet_id"))
SECOND = join(PAIRS, SHEETS, ("second_id", "sheet_id"))
FIRST.id, SECOND.id = "first", "second"
SURVEY = snapshot(
    [
        keyed(DESKS, ident("desk_id", "string"), role="dimension"),
        keyed(
            SHEETS,
            ident("sheet_id"),
            ident("desk_id", "string"),
            column("state", "string", "code", values=["D", "P", "X", "T"]),
            column("voided_on", "date", "time"),
            column("remark", "string", "attribute"),
            column("pages", "bigint", "measure"),
            column("weight", "double", "measure"),
            column("said", "array<string>", "attribute"),
            column("spare", "string", "attribute"),
        ),
        keyed(MARKS, ident("mark_id"), ident("sheet_id"), column("score", "bigint", "measure")),
        # Two sheets read side by side.
        keyed(PAIRS, ident("pair_id"), ident("first_id"), ident("second_id")),
    ],
    [
        join(SHEETS, DESKS, ("desk_id", "desk_id")),
        join(MARKS, SHEETS, ("sheet_id", "sheet_id")),
        FIRST,
        SECOND,
    ],
)
DAY = date(2031, 6, 1)
SHEET_ROWS: list[tuple] = [
    (1, "d1", "D", None, None, 4, 1.5, None, None),
    (2, "d1", "D", None, "late", 6, 1.0, None, None),
    (3, "d2", "P", None, None, 2, 1.0, None, None),
    (4, "d1", "X", date(2031, 5, 2), "tried", 0, None, None, None),
    (5, "d2", "T", date(2031, 5, 3), "tried", 3, None, None, None),
]


def state(*values: str, op: Any = "in", via: tuple[str, ...] = ()) -> Condition:
    value: Any = list(values) if op in ("in", "not in") else values[0]
    return Condition(table=SHEETS, column="state", op=op, value=value, via=list(via))


OUT = state("X", "T")
SAID = "Blank and trial sheets are in none of our figures."


def measure(of: str = SHEETS, *filters: Any, **more: Any) -> dict[str, Any]:
    kept = [c.model_dump(mode="json") for c in filters]
    return {"aggregation": "count", "table": of, "label": "n", "filters": kept, **more}


def held(name: str, *measures: dict[str, Any], **more: Any) -> HeldDefinition:
    """A calculation as it is held: the rows its measures count."""
    of = {"kind": "measures", "measures": list(measures)} if measures else {}
    said = {"id": f"doc:{name}", "term": name, "words": name, "whole": True, "table": SHEETS}
    return HeldDefinition.model_validate({**said, **of, **more})


ANSWERS = held("Answers", measure(SHEETS, state("D", "P")))
PAGES = held(
    "Pages", measure(SHEETS, state("X", "T", op="not in"), aggregation="sum", column="pages")
)
DONE = held("Done", measure(SHEETS, state("D", op="=")))
SCORE = held(
    "Score", measure(MARKS, state("D", "P"), aggregation="sum", column="score"), table=MARKS
)
MARKED = held("Marked", measure(MARKS), table=MARKS)
EVERY = held("Every sheet", measure())
BLANKS = held("Blanks", measure(SHEETS, state("X", op="=")))


def carry(
    *of: HeldDefinition, view: KnowledgeSnapshot = SURVEY, told: Sequence[HeldDefinition] = ()
) -> Carried | None:
    """What calculations hold of the rows, those of `told` having been told which they are."""
    every = [*(Carrying(d.term, d) for d in of), *(Carrying(d.term, d, True) for d in told)]
    return carried(view, every, OUT)


# ---- the calculations read with a rule -----------------------------------------------------


def definition(
    of: HeldDefinition | None,
    *rules: RuleLeft,
    document: str = "d",
    word: str = "",
    told: list[RuleLeft] | None = None,
) -> DocumentDefinition:
    held = of.model_dump(mode="json") if of else None
    read = ReadCalculation(held=held, in_it=[*rules], rows_told=told)
    word = word or (of.term if of else "w")
    return DocumentDefinition(word=word, meaning="m", document_id=document, calculation=read)


def test_the_calculations_that_carry_the_statement_out_are_each_taken_once():
    ours, theirs = RuleLeft(says=SAID), RuleLeft(says=SAID, of=["d", "e"])
    spaced = RuleLeft(says=f" {SAID.upper()}  ")
    given = [
        definition(ANSWERS, spaced),
        definition(ANSWERS, ours, word="Replies"),  # the same calculation under another word
        definition(PAGES, theirs, document="f"),
        definition(DONE, RuleLeft(says=SAID, of=["e"])),  # said by another document alone
        definition(SCORE, ours, document="e"),  # its own document's, which is not this one
        definition(BLANKS, RuleLeft(says="Blank sheets are thrown away.")),
        definition(None, ours),
        DocumentDefinition(word="never read", meaning="m", document_id="d"),
    ]
    assert read_with(given, "d", SAID) == [Carrying("Answers", ANSWERS), Carrying("Pages", PAGES)]
    assert [one.word for one in read_with(given, "e", SAID)] == ["Pages", "Done", "Score"]
    assert read_with(given, "g", SAID) == []


def test_which_of_them_were_told_the_rule_s_rows_is_known_of_each_rule_by_itself():
    ours, other = RuleLeft(says=SAID), RuleLeft(says="Trial sheets are thrown away.")
    spaced = RuleLeft(says=f" {SAID.upper()}  ")
    given = [
        definition(ANSWERS, ours, other, told=[spaced]),
        definition(PAGES, ours, other, told=[other]),  # told of the other rule alone
        definition(DONE, ours),
        # Another document's: it was told what that one says.
        definition(SCORE, RuleLeft(says=SAID, of=["e"]), told=[RuleLeft(says=SAID, of=["e"])]),
    ]

    def told(document: str, says: str, to: Collection[str] = ()) -> dict[str, bool]:
        return {one.word: one.told for one in read_with(given, document, says, to)}

    assert told("d", SAID) == {"Answers": True, "Pages": False, "Done": False}
    assert told("d", other.says) == {"Answers": False, "Pages": True}
    assert told("e", SAID) == {"Score": True}
    # One that waited for the rows was told them, where what it holds does not say; not where it
    # was read without them since, as what else the documents say answered what it asked.
    waited = [left_open(ours, word=word) for word in ("Pages", "Done")]
    to = waiting(waited, "d", SAID)
    assert told("d", SAID, to) == {"Answers": True, "Pages": False, "Done": True}
    given[2] = definition(DONE, ours, told=[])
    assert len(to) == 2 and told("d", SAID, to)["Done"] is False
    # Of two statements of one word, what one of them was told the calculation was.
    twice = [definition(DONE, ours), definition(DONE, ours, told=[ours])]
    for each in (twice, twice[::-1]):
        assert read_with(each, "d", SAID) == [Carrying("Done", DONE, True)]


def left_open(*rules: RuleLeft, why: str = "open", **more: Any) -> DocumentDefinition:
    given = definition(None, *rules, **more)
    assert given.calculation is not None
    asks = given.calculation.model_copy(update={"why": why})
    return given.model_copy(update={"calculation": asks})


def test_a_rule_is_waited_for_by_each_definition_it_rules_that_was_left_open():
    ours, theirs = RuleLeft(says=f" {SAID.upper()} "), RuleLeft(says=SAID, of=["e"])
    [one] = waiting([definition(ANSWERS, ours), left_open(ours)], "d", SAID)
    # Known by what its document says of its word, under whatever id it is registered.
    again = left_open(ours).model_copy(update={"candidate_id": "c9"})
    assert waiting([again], "d", SAID) == {one}
    more = [again, left_open(ours, word="v"), again.model_copy(update={"meaning": "n"})]
    # And another document that defines the word in the same words is another definition.
    more.append(left_open(RuleLeft(says=SAID, of=["d"]), document="e"))
    assert len(waiting(more, "d", SAID)) == 4
    # Another document's rule is that one's.
    assert waiting([left_open(theirs)], "e", SAID)
    assert not waiting([left_open(theirs)], "d", SAID)
    held_or_not = [
        definition(ANSWERS, ours),
        left_open(ours, why="readings_apart"),
        left_open(RuleLeft(says="Blank sheets are thrown away.")),
        left_open(),
        DocumentDefinition(word="never read", meaning="m", document_id="d"),
    ]
    assert not waiting(held_or_not, "d", SAID)


def test_a_number_of_each_row_and_the_names_of_some_count_no_rows():
    figure = held("Weight", kind="figure", figure={"column": {"table": SHEETS, "column": "pages"}})
    label = {"when": state("D").model_dump(mode="json"), "label": "done"}
    classes = held("Kind", kind="classes", labels={"branches": [label]})
    kept = held("An answer", kind="condition", condition=state("D", "P").model_dump(mode="json"))
    rule = RuleLeft(says=SAID)
    given = [definition(x, rule) for x in (figure, classes, kept)]
    assert read_with(given, "d", SAID) == [Carrying("An answer", kept)]


# ---- what they hold of the rows -----------------------------------------------------------------


def test_each_calculation_holds_what_it_says_of_the_rules_rows_and_the_tables_it_counts():
    long = Condition(table=SHEETS, column="pages", op=">", value="1")
    few = held("Long answers", measure(SHEETS, long, state("D", op="=")))
    found = carry(ANSWERS, few, SCORE)
    assert found == Carried(
        by=("Answers", "Long answers", "Score"),
        tables=(Counted(table=SHEETS), Counted(table=MARKS)),
        own=(state("D", "P"), state("D", op="=")),
        whole=(state("D", "P"), ConditionTree(all_of=[long, state("D", op="=")])),
    )
    # One that holds all another does and more counts no row that one does not.
    found = carry(few, DONE)
    assert found is not None and found.whole == found.own == (state("D", op="="),)


def test_one_that_counts_the_rows_whatever_they_are_takes_the_rule_for_another():
    share = held("Share", measure(SHEETS, state("D", op="=")), measure())
    for one in (EVERY, share):
        assert carry(ANSWERS, one) is None
    # By another column alone is by no word of the rule.
    late = Condition(table=SHEETS, column="remark", op="=", value="late")
    assert carry(ANSWERS, held("Late", measure(SHEETS, late))) is None
    # A condition that another table's rows may meet instead says nothing of these.
    high = Condition(table=MARKS, column="score", op=">", value="5", via=[])
    either = ConditionTree(any_of=[state("D"), high])
    assert carry(ANSWERS, held("Either", measure(SHEETS, either))) is None


def test_what_was_told_the_rows_is_no_word_for_the_rule_and_tells_which_tables_it_is_of():
    nothing = Carried(by=(), tables=(), own=(), whole=())
    assert carry() == carry(told=[ANSWERS, PAGES, SCORE]) == nothing
    # Borne out by one that was not, it is of the tables that both count without those rows.
    marks = Counted(table=MARKS)
    found = carry(ANSWERS, told=[SCORE])
    assert found is not None and found.by == ("Answers",)
    assert found.tables == (Counted(table=SHEETS), marks) and found.own == (state("D", "P"),)
    assert carry(ANSWERS) == found._replace(tables=(Counted(table=SHEETS),))
    # Not of one that another counts whatever its rows are, told or not.
    for one in ({"told": [MARKED, SCORE]}, {"told": [MARKED]}):
        found = carry(ANSWERS, SCORE, **one)
        assert found is not None and marks not in found.tables
    # And one that counts the rule's own rows whatever they are takes it for another, told or not.
    assert carry(ANSWERS, PAGES, told=[EVERY]) is None


def test_the_rows_of_another_table_are_counted_without_them_where_every_calculation_says_so():
    tables = [Counted(table=SHEETS)]
    long = Condition(table=SHEETS, column="pages", op=">", value="5")
    either = ConditionTree(any_of=[state("D"), long])  # a long sheet, blank or not
    for one in (either, ConditionTree(any_of=[state("D"), long, state("X")])):
        found = carry(ANSWERS, held("Either", measure(MARKS, one), table=MARKS))
        assert found is not None and (found.by, [*found.tables]) == (("Answers",), tables)
    found = carry(ANSWERS, MARKED)
    assert found is not None and (found.by, [*found.tables]) == (("Answers",), tables)
    found = carry(ANSWERS, SCORE, MARKED)
    assert found is not None and [*found.tables] == tables
    assert found.by == ("Answers", "Score")
    alone = carry(SCORE)  # of no calculation that counts the sheets themselves
    assert alone is not None and [*alone.tables] == [Counted(table=MARKS)]


def test_they_are_by_one_relation_and_the_same_in_all():
    first = held("First", measure(PAIRS, state("D", via=("first",))), table=PAIRS)
    second = held("Second", measure(PAIRS, state("D", via=("second",))), table=PAIRS)
    found = carry(ANSWERS, first)
    assert found is not None
    assert [*found.tables] == [Counted(table=SHEETS), Counted(table=PAIRS, via=["first"])]
    for others in ((first, second), (first, held("Pairs", measure(PAIRS), table=PAIRS))):
        found = carry(ANSWERS, *others)
        assert found is not None and [*found.tables] == [Counted(table=SHEETS)]
    # Which of the two sheets a pair is judged by, nothing says; and by both is by neither.
    unsaid = held("Unsaid", measure(PAIRS, state("D")), table=PAIRS)
    both = measure(PAIRS, state("D", via=("first",)), state("D", via=("second",)))
    for one in (unsaid, held("Both", both, table=PAIRS)):
        found = carry(ANSWERS, one)
        assert found is not None and (found.by, len(found.tables)) == (("Answers",), 1)


def test_rows_elsewhere_are_counted_and_those_picked_for_a_date_are_not():
    kept = {"table": SHEETS, "filters": [state("D").model_dump(mode="json")], "within": "ever"}
    busy = held("Busy desks", measure(DESKS, rows_in=[kept]), table=DESKS)
    found = carry(busy)
    assert found is not None and [*found.tables] == [Counted(table=SHEETS)]
    assert found.own == (state("D"),)
    any_sheet = {**kept, "filters": []}
    assert carry(busy, held("Desks", measure(DESKS, rows_in=[any_sheet]), table=DESKS)) is None
    ended = {"start": {"table": SHEETS, "column": "voided_on", "pick": "latest"}}
    ended["end"] = {"table": MARKS, "column": "mark_id"}
    days = measure(MARKS, state("D", "P"), aggregation="avg", between=ended)
    found = carry(held("Days", days, table=MARKS))
    assert found is not None and [*found.tables] == [Counted(table=MARKS)]


# ---- what the data says of the two -----------------------------------------------------------


def told(
    *of: HeldDefinition,
    rows: list[tuple] = SHEET_ROWS,
    others: tuple[Any, ...] = (),
    asks: Asks | None = None,
    view: KnowledgeSnapshot = SURVEY,
    budget: int = 10**6,
    by_rows: Sequence[HeldDefinition] = (),
    **more: Any,
) -> RowsOut:
    found = carry(*of, view=view, told=by_rows)
    assert found is not None
    asks = asks or Asks({SHEETS: rows}, view)
    return read_out(view, OUT, found, others, asks, budget, read_on=DAY, **more)


def test_the_rule_and_the_calculations_leave_out_the_same_rows():
    """However each writes which rows it counts; and one column has a value in none but those left
    out: a remark is in one of the others too, a weight in others alone, and what is spare in
    none."""
    asks = Asks({SHEETS: SHEET_ROWS}, SURVEY)
    found = told(ANSWERS, PAGES, asks=asks)
    assert found == RowsOut(rows=5, out=2, only=["voided_on"], scanned_bytes=20, read_on=DAY)
    assert found.borne_out and len(asks.asked) == 2


def test_a_row_the_rule_leaves_out_and_a_calculation_counts_speaks_against_it():
    found = told(ANSWERS, BLANKS)
    assert (found.out, found.counted, found.unsaid, found.borne_out) == (2, 1, 0, False)


def test_a_row_no_calculation_counts_and_no_rule_leaves_out_speaks_against_it():
    """Sheets on the way are counted by none of them: they take the rule for one of more rows. A
    rule of its own may say so."""
    asks = Asks({SHEETS: SHEET_ROWS}, SURVEY)
    found = told(DONE, held("Too", measure(SHEETS, state("D"))), asks=asks)
    assert (found.out, found.counted, found.unsaid, found.borne_out) == (2, 0, 1, False)
    assert len(asks.asked) == 1  # nothing further is asked of it
    assert told(DONE, others=(state("P", op="="),)).borne_out
    # That a calculation leaves rows out by another column says nothing of the rule.
    long = Condition(table=SHEETS, column="pages", op=">", value="5")
    assert told(held("Long", measure(SHEETS, long, state("D", "P")))).borne_out


def test_what_was_told_the_rows_hides_nothing_that_speaks_against_the_rule_and_may_do_so_itself():
    """The document says that trial sheets are in no figure, and the rule was read to leave out the
    blank ones too. Two that were told so leave out just what the rule does."""
    by_rows = [
        held(name, measure(SHEETS, ConditionTree(none_of=[OUT]))) for name in ("Reach", "Pace")
    ]
    in_words = held("Handed in", measure(SHEETS, ConditionTree(none_of=[state("T", op="=")])))
    found = told(in_words, by_rows=by_rows)
    assert (found.out, found.counted, found.borne_out) == (2, 1, False)
    # What the others leave out for nothing said is not said by what was told: sheets on the way.
    found = told(DONE, by_rows=by_rows)
    assert (found.unsaid, found.borne_out) == (1, False)
    # One that was told them and counts some of them all the same is against it too.
    assert told(ANSWERS, PAGES, by_rows=by_rows).borne_out
    found = told(ANSWERS, PAGES, by_rows=[in_words])
    assert (found.counted, found.unsaid, found.borne_out) == (1, 0, False)


def test_a_row_that_says_nothing_of_itself_is_none_the_rule_leaves_out():
    unsaid = [*SHEET_ROWS, (6, "d1", None, None, None, 1, 1.0, None, None)]
    assert told(ANSWERS, rows=unsaid).unsaid == 1
    neither = held("Answers", measure(SHEETS, ConditionTree(none_of=[OUT])))
    found = told(neither, rows=unsaid)
    assert (found.rows, found.unsaid, found.borne_out) == (6, 0, True)


def test_of_a_rule_that_leaves_no_row_out_nothing_is_told():
    asks = Asks({SHEETS: SHEET_ROWS[:3]}, SURVEY)
    found = told(ANSWERS, asks=asks)
    assert (found.rows, found.out, found.borne_out, len(asks.asked)) == (3, 0, False, 1)
    assert told(ANSWERS, rows=[]).rows == 0


def test_of_a_rule_that_too_few_carry_out_how_many_rows_there_are_is_read_alone():
    """Nothing is asked of what other rules leave out, or of the columns that those rows fill."""
    asks = Asks({SHEETS: SHEET_ROWS}, SURVEY)
    found = read_out(SURVEY, OUT, None, [state("P")], asks, 10**6, read_on=DAY)
    assert found == RowsOut(rows=5, out=2, scanned_bytes=10, read_on=DAY)
    [(asked, _)] = asks.asked
    assert asked.count("COUNT(") == 2 and "'P'" not in asked
    # What it may cost and how it may fail are as of any other.
    broken = Asks({SHEETS: SHEET_ROWS}, SURVEY, fails=(1,))
    found = read_out(SURVEY, OUT, None, [], broken, 10**6, read_on=DAY)
    assert (found.outcome, found.rows, found.out) == ("failed", 0, 0)
    late = read_out(SURVEY, OUT, None, [], asks, 10**6, time_left=lambda: 0.0, read_on=DAY)
    assert late.outcome == "over_time" and len(asks.asked) == 1


def test_calculations_of_rows_that_exclude_one_another_are_asked_of_together():
    apart = [held(v, measure(SHEETS, state(v, op="="))) for v in ("D", "P")]
    assert told(*apart).borne_out


def test_what_may_be_scanned_and_the_time_there_is_bound_it():
    asks = Asks({SHEETS: SHEET_ROWS}, SURVEY, costs=10)
    found = told(ANSWERS, asks=asks, budget=10)
    assert (found.outcome, found.borne_out, found.scanned_bytes) == ("over_budget", False, 10)
    assert len(asks.asked) == 1
    for turns, asked in (([0.0], 0), ([9.0, 0.0], 1)):
        left = iter(turns)
        asks = Asks({SHEETS: SHEET_ROWS}, SURVEY)
        found = told(ANSWERS, asks=asks, time_left=lambda left=left: next(left))
        assert (found.outcome, len(asks.asked), found.read_on) == ("over_time", asked, DAY)


@pytest.mark.parametrize("which", [1, 2])
def test_a_query_that_fails_leaves_it_unknown_and_says_so(which: int):
    asks = Asks({SHEETS: SHEET_ROWS}, SURVEY, fails=(which,))
    found = told(ANSWERS, asks=asks)
    assert (found.outcome, found.out, found.borne_out) == ("failed", 0, False)
    assert "SYNTAX" in found.reason and len(asks.asked) == which


def on_sheets(**more: Any) -> KnowledgeSnapshot:
    tables = [t.model_copy(update=more) if t.id == SHEETS else t for t in SURVEY.tables]
    return SURVEY.model_copy(update={"tables": tables})


def test_of_a_partitioned_table_what_it_may_scan_is_bounded_before_it_is_asked():
    day = column("day", "string", "time", partition_key=True)
    view = on_sheets(
        columns=[*SURVEY.table(SHEETS).columns, day],
        temporal_partition_keys=["day"],
        partition_columns=["day"],
    )
    asks = Asks({}, view)
    found = told(ANSWERS, asks=asks, view=view, budget=100)
    assert (found.outcome, asks.asked) == ("over_bound", [])


def test_a_column_is_looked_at_where_the_rows_left_out_may_be_all_that_fill_it(
    monkeypatch: pytest.MonkeyPatch,
):
    """Two of five are left out: one that more than two in five hold a value of is not, nor one
    whose values are not compared, the key, or what the rule itself reads."""

    def looked_at(**empty: float) -> list[str]:
        columns = [
            c.model_copy(update={"empty_share": empty.get(c.name)})
            for c in SURVEY.table(SHEETS).columns
        ]
        return module._seldom_filled(on_sheets(columns=columns).table(SHEETS), OUT, 0.55)

    assert looked_at() == ["desk_id", "voided_on", "remark", "pages", "weight", "spare"]
    some = {"remark": 0.4, "pages": 0.0, "desk_id": 0.54, "spare": 0.1}
    assert looked_at(voided_on=0.6, weight=0.55, **some) == ["voided_on", "weight"]
    monkeypatch.setattr(module, "MOST_COLUMNS", 2)
    assert looked_at() == ["desk_id", "voided_on"]
    # None to look at: nothing further is asked.
    full = [c.model_copy(update={"empty_share": 0.0}) for c in SURVEY.table(SHEETS).columns]
    view = on_sheets(columns=full)
    asks = Asks({SHEETS: SHEET_ROWS}, view)
    found = told(ANSWERS, asks=asks, view=view)
    assert (found.borne_out, found.only, len(asks.asked)) == (True, [], 1)
