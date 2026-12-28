"""The one row a document counts of each thing, as a model tells it apart from what it computes and
code holds it to the words and writes it into the calculation (core.query.document_one_row). A
made-up log of bells: a ringing noted wrongly is noted again, and its last note counts. In the
three languages; what is held is computed on rows and compared with numbers counted by hand, and
each time with what all the notes together come to, which is another number."""

import json
from datetime import date, datetime

import pytest
from figure_sql import held_to_words
from test_calculation_things import Writes, concept
from test_query_semantics import column, join, run, snapshot, table
from test_same_rows import measured

from core.documents.definition_rules import Rule
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, read_by
from core.knowledge.model import KnowledgeSnapshot, TextForm, ValueLabel
from core.query import definition_meaning as dm
from core.query import document_calculation as dc
from core.query.document_one_row import told_by_columns
from core.query.held import HeldDefinition
from core.query.spec import (
    Condition,
    ConditionTree,
    Measure,
    OneRow,
    Period,
    QuerySpec,
    RowOrder,
)

NOTES, TOWERS, PULLS = "bells.notes", "bells.towers", "bells.pulls"


def named(ko: str, ja: str) -> dict[str, TextForm]:
    return {k: TextForm(label=v, origin="edited", basis="b") for k, v in (("ko", ko), ("ja", ja))}


BELLS = snapshot(
    [
        table(
            TOWERS,
            [
                column("tower_id", "string", "identifier"),
                column("bells", "bigint", "measure", label="Bells"),
            ],
            role="dimension",
            label="Towers",
            key_columns=["tower_id"],
            key_verified=True,
        ),
        table(
            "bells.ringers",
            [column("ringer_id", "string", "identifier"), column("age", "bigint", "measure")],
            role="dimension",
            label="Ringers",
            key_columns=["ringer_id"],
            key_verified=True,
        ),
        table(
            NOTES,
            [
                column("note_id", "bigint", "identifier"),
                column("ringing_no", "string", "identifier"),
                column("tower_id", "string", "identifier"),
                column("ringer_id", "string", "identifier"),
                column("day", "date", "time", label="Day", i18n=named("날", "日")),
                column(
                    "noted_at",
                    "timestamp",
                    "time",
                    label="Time of note",
                    i18n=named("적은 시각", "書いた時刻"),
                ),
                column(
                    "state",
                    "string",
                    "code",
                    values=["M", "R", "V"],
                    label="State",
                    value_labels={
                        "M": ValueLabel(meaning="missed"),
                        "R": ValueLabel(meaning="rung"),
                        "V": ValueLabel(meaning="struck out"),
                    },
                ),
                column("strokes", "bigint", "measure", label="Strokes"),
            ],
            label="Notes",
            key_columns=["note_id"],
            key_verified=True,
        ),
        table(
            PULLS,
            [
                column("pull_id", "string", "identifier"),
                column("note_id", "bigint", "identifier"),
                column("minutes", "bigint", "measure", label="Minutes"),
            ],
            label="Pulls",
            key_columns=["pull_id"],
            key_verified=True,
        ),
    ],
    [
        j.model_copy(update={"parent_unique": True, "coverage": 1.0})
        for j in (
            join(NOTES, TOWERS, ("tower_id", "tower_id")),
            join(NOTES, "bells.ringers", ("ringer_id", "ringer_id")),
            join(PULLS, NOTES, ("note_id", "note_id")),
        )
    ],
).model_copy(
    update={
        "concepts": [
            concept("Tower", "종탑", "塔", "bells.towers.tower_id", "bells.notes.tower_id"),
            concept(
                "Ringer", "종지기", "鐘つき", "bells.ringers.ringer_id", "bells.notes.ringer_id"
            ),
            concept("Ringing", "타종", "打鐘", "bells.notes.ringing_no"),
        ]
    }
)
MAY = (date(2031, 5, 4), date(2031, 5, 5), date(2031, 5, 6))


def at(day: int, hour: int) -> datetime:
    return datetime(2031, 5, day, hour)


# The last note of n1 is 12 strokes; n2 was missed and is not; n3's later note was put in first;
# n4 was missed; n5's last note is struck out; and one note says no ringing.
ROWS = {
    TOWERS: [("t1", 8), ("t2", 5), ("t3", 3)],
    "bells.ringers": [("r1", 30), ("r2", 40)],
    NOTES: [
        (1, "n1", "t1", "r1", MAY[0], at(4, 10), "R", 10),
        (2, "n1", "t1", "r1", MAY[0], at(4, 12), "R", 12),
        (3, "n2", "t1", "r2", MAY[0], at(4, 11), "M", 0),
        (4, "n2", "t1", "r2", MAY[0], at(4, 13), "R", 7),
        (5, "n3", "t2", "r1", MAY[1], at(5, 9), "R", 100),
        (6, "n3", "t2", "r1", MAY[1], at(5, 8), "M", 0),
        (7, "n4", "t2", "r2", MAY[1], at(5, 10), "M", 0),
        (8, "n5", "t3", "r1", MAY[2], at(6, 10), "R", 30),
        (9, "n5", "t3", "r1", MAY[2], at(6, 11), "V", 31),
        (10, None, "t3", "r2", MAY[2], at(6, 12), "R", 500),
    ],
    PULLS: [("p1", 1, 5), ("p2", 2, 6), ("p3", 4, 7), ("p4", 9, 8), ("p5", 5, 9)],
}
LAST_ONE = {
    "en": "A ringing noted wrongly is noted again, and its last note is the one that counts.",
    "ko": "잘못 적은 타종은 다시 적으며, 같은 타종은 마지막에 적은 것만 센다.",
    "ja": "書き間違えた打鐘は書き直し、同じ打鐘は最後に書いたものだけを数える。",
}
EACH_LANGUAGE = pytest.mark.parametrize("language", LAST_ONE)
NOT_ONE = [("one row of each: notes", "operation")]  # which of them counts is not told


def defined(word: str, *said: str) -> DocumentDefinition:
    return DocumentDefinition(
        word=word, meaning=said[0], document_id="d1", quotes=list(said), formula=""
    )


def last(quote: str, **more) -> dict:
    """What a reading tells of the last note of each ringing."""
    return {
        "quote": quote,
        "each": ["notes.ringing_no"],
        "order": ["notes.noted_at DESC"],
        **more,
    }


def made(*sql: str, **more) -> dict:
    written = [{"label": f"n{i}", "sql": s} for i, s in enumerate(sql)]
    return {"kind": "measures", "measures": written, **more}


def kept(sql: str | None, **more) -> dict:
    return {"kind": "condition", "condition": sql, **more}


def read_as(d: DocumentDefinition, wrote: dict, *rules: Rule, view=BELLS, named=()):
    """What is held of it. A state its words name and the calculation does not look at is told
    to be named in passing: whether it is is no matter of which row counts."""
    if "notes.state" not in str(wrote):
        states = [w for w in ("rung", "missed", "struck out") if any(w in q for q in d.quotes)]
        aside = [{"quote": w, "why": "note"} for w in states]
        wrote = wrote | ({"left_out": [*wrote.get("left_out", []), *aside]} if aside else {})
    return held_to_words(view, d, list(named), wrote, rules)


def held(d: DocumentDefinition, wrote: dict, *rules: Rule, view=BELLS) -> HeldDefinition:
    found = read_as(d, wrote, *rules, view=view)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def faults(d: DocumentDefinition, wrote: dict, *rules: Rule, view=BELLS) -> dict[str, str]:
    found = read_as(d, wrote, *rules, view=view)
    assert isinstance(found, list), found
    return {f.code: f.said for f in found}


def lacks(d: DocumentDefinition, wrote: dict, *rules: Rule, view=BELLS) -> list[tuple[str, str]]:
    found = read_as(d, wrote, *rules, view=view)
    assert isinstance(found, ReadCalculation), found
    assert (found.held, found.why) == (None, "open")
    return [(x.name, x.why) for x in found.lacks]


def counted(d: HeldDefinition, view=BELLS, rows=ROWS):
    [measures] = run(view, dc.alone(d), rows)
    return measures[-1]


def one(*each: str, **said) -> ConditionTree:
    return ConditionTree(one_row=OneRow(table=NOTES, each=list(each), **said))


LAST = one("ringing_no", by="noted_at")
LOUD, LARGE = kept("notes.strokes >= 100"), "towers.bells >= 5"

# ---- written into every kind of calculation -------------------------------------------------

STROKES = {
    "en": defined("Strokes rung", f"The strokes of all the ringings, added up. {LAST_ONE['en']}"),
    "ko": defined("친 횟수", f"모든 타종의 횟수를 더한 것이다. {LAST_ONE['ko']}"),
    "ja": defined("打数", f"すべての打鐘の回数を足したものである。{LAST_ONE['ja']}"),
}
MISSED = {
    "en": defined("Missed ringing", f"A ringing noted as missed. {LAST_ONE['en']}"),
    "ko": defined("빠뜨린 타종", f"빠뜨렸다고(missed) 적은 타종. {LAST_ONE['ko']}"),
    "ja": defined("鳴らし忘れ", f"鳴らし忘れ(missed)と書いた打鐘。{LAST_ONE['ja']}"),
}
IS_MISSED = "notes.state = 'M'"
OF_MISSED = {"table": NOTES, "column": "state", "value": "M", "words": "missed"}


@EACH_LANGUAGE
def test_the_last_row_of_each_thing_is_added_up(language):
    wrote = made("SUM(notes.strokes)")
    found = held(STROKES[language], wrote | {"one_row": last(LAST_ONE[language])})
    [strokes] = found.measures
    assert (strokes.aggregation, strokes.column, strokes.filters) == ("sum", "strokes", [LAST])
    assert counted(found) == 12 + 7 + 100 + 0 + 31
    assert counted(held(STROKES[language], wrote)) == sum(r[-1] for r in ROWS[NOTES]) == 690


@EACH_LANGUAGE
def test_the_rows_a_word_means_are_those_whose_last_row_is_so(language):
    """n2 and n3 were noted as missed once: the note that counts says otherwise."""
    wrote = kept(IS_MISSED, codes=[OF_MISSED])
    found = held(MISSED[language], wrote | {"one_row": last(LAST_ONE[language])})
    missed = Condition(table=NOTES, column="state", op="=", value="M")
    assert found.condition == ConditionTree(all_of=[missed, LAST])
    assert counted(found) == 1  # n4
    assert counted(held(MISSED[language], wrote)) == 3


PER_DAY = {
    "en": defined(
        "Rings", "Rings are counted by tower and day: a tower rung twice on one day rang once."
    ),
    "ko": defined("울림", "울림은 종탑과 날로 센다. 한 종탑을 같은 날 두 번 쳐도 한 번이다."),
    "ja": defined(
        "響き", "響きは塔と日の組み合わせで数える。同じ日に同じ塔で二度打っても一度である。"
    ),
}


@EACH_LANGUAGE
def test_different_pairs_of_two_columns_are_one_row_of_each_with_no_other_condition(language):
    word = PER_DAY[language]
    of_each = {"quote": word.meaning, "each": ["notes.tower_id", "notes.day"]}
    found = held(word, kept(None, one_row=of_each))
    assert (found.kind, found.table) == ("condition", NOTES)
    assert found.condition == one("tower_id", "day") and counted(found) == 3
    # A condition of no rows told is none where no row of each is told either.
    assert "form" in faults(word, kept(None))


def test_the_others_of_a_class_are_the_others_of_the_rows_that_count():
    said = f"A loud ringing has 100 strokes or more, and all the others are quiet. {LAST_ONE['en']}"
    word = defined("Loudness", said)
    classes = [
        {"name": "loud", "condition": "notes.strokes >= 100"},
        {"name": "quiet", "rest": "all the others"},
    ]
    found = held(word, {"kind": "classes", "classes": classes, "one_row": last(LAST_ONE["en"])})
    assert found.labels is not None and found.labels.otherwise is None
    assert [b.label for b in found.labels.branches] == ["loud", "quiet"]
    assert found.labels.branches[1].when == LAST
    told = {row[0]: row[1] for row in run(BELLS, dc.alone(found), ROWS)}
    assert (told["loud"], told["quiet"]) == (1, 4)  # n3; n1, n2, n4 and n5
    assert told[None] == 5


def test_a_number_of_the_row_that_counts_is_of_that_row_alone():
    said = f"The length of a ringing is 2 seconds for each stroke. {LAST_ONE['en']}"
    wrote = {"kind": "figure", "figure": "notes.strokes * 2"}
    found = held(defined("Length", said), wrote | {"one_row": last(LAST_ONE["en"])})
    assert found.figure is not None and found.figure.case is not None
    assert [b.when for b in found.figure.case.branches] == [LAST]
    assert found.figure.case.otherwise is None
    assert counted(found) == pytest.approx(2 * 150 / 5)
    # The column as it is, of the row that counts, is computed: of every row it is no calculation.
    bare = defined("Heard", f"How many strokes were heard at a ringing. {LAST_ONE['en']}")
    column_alone = {"kind": "figure", "figure": "notes.strokes"}
    assert "column" in faults(bare, column_alone)
    assert counted(held(bare, column_alone | {"one_row": last(LAST_ONE["en"])})) == 30


def test_a_number_of_each_thing_is_made_of_the_rows_that_count():
    said = f"The average of the strokes of each tower. {LAST_ONE['en']}"
    wrote = made("AVG(EACH(notes.tower_id, SUM(notes.strokes)))")
    found = held(defined("Tower strokes", said), wrote | {"one_row": last(LAST_ONE["en"])})
    assert found.over is not None
    assert [m.filters for m in found.over.measures] == [[LAST]]
    assert counted(found) == pytest.approx((19 + 100 + 31) / 3)


@pytest.mark.parametrize(
    ("order", "kept_by", "strokes"),
    [
        (["notes.noted_at DESC"], {"by": "noted_at"}, 150),
        (["notes.noted_at asc"], {"by": "noted_at", "earliest": True}, 10 + 0 + 0 + 0 + 30),
        (
            ["notes.day DESC", "notes.noted_at ASC"],
            {"by": "day", "then": [RowOrder(column="noted_at", earliest=True)]},
            40,
        ),
        (
            ["notes.noted_at DESC NULLS LAST", "notes.note_id DESC"],
            {"by": "noted_at", "then": [RowOrder(column="note_id")]},
            150,
        ),
        ([], {}, 10 + 0 + 100 + 0 + 30),
    ],
)
def test_the_row_is_the_last_or_the_first_by_what_is_said_and_then_by_what_is_said_next(
    order, kept_by, strokes
):
    found = held(
        STROKES["en"],
        made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"], order=order)),
    )
    assert found.measures[0].filters == [one("ringing_no", **kept_by)]
    assert counted(found) == strokes


VOID = {
    "en": "A note that was struck out is no note.",
    "ko": "지운(struck out) 줄은 적은 것이 아니다.",
    "ja": "消した(struck out)行は書いたものではない。",
}
OF_VOID = {"table": NOTES, "column": "state", "value": "V", "words": "struck out"}


@EACH_LANGUAGE
def test_a_row_that_cannot_be_the_one_is_left_out_before_it_is_picked(language):
    """The last note of n5 is struck out: the one before it counts, and is lost where the state is
    asked of the row picked."""
    word = STROKES[language]
    word = word.model_copy(update={"quotes": [*word.quotes, VOID[language]]})
    among = {"among": "notes.state <> 'V'", "among_said": VOID[language]}
    wrote = made("SUM(notes.strokes)", codes=[OF_VOID])
    before = held(word, wrote | {"one_row": last(LAST_ONE[language], **among)})
    left_out = Condition(table=NOTES, column="state", op="!=", value="V")
    [rows] = before.measures[0].filters
    assert rows == one("ringing_no", by="noted_at", among=[left_out])
    assert counted(before) == 149  # 30 of n5
    after = made("SUM(notes.strokes) FILTER (WHERE notes.state <> 'V')", codes=[OF_VOID])
    assert counted(held(word, after | {"one_row": last(LAST_ONE[language])})) == 119
    # Which rows cannot be it is what a clause of the words says.
    unsaid = {"among": "notes.state <> 'V'"}
    told = faults(word, wrote | {"one_row": last(LAST_ONE[language], **unsaid)})
    assert list(told) == ["one_row_among_unsaid"]
    unsaid |= {"among_said": "A missed one is none."}
    told = faults(word, wrote | {"one_row": last(LAST_ONE[language], **unsaid)})
    assert list(told) == ["misquoted"] and "'A missed one is none.'" in told["misquoted"]


def test_a_column_told_twice_is_one():
    twice = last(LAST_ONE["en"], each=["notes.ringing_no", "notes.ringing_no"])
    found = held(STROKES["en"], made("SUM(notes.strokes)", one_row=twice))
    assert found.measures[0].filters == [LAST]


def test_a_class_with_no_limit_stays_open_beside_those_of_the_rows_that_count():
    clause = "a quiet one is usually around 10"
    said = f"A ringing of 100 strokes or more is loud, and {clause}. {LAST_ONE['en']}"
    loud = {"name": "loud", "condition": "notes.strokes >= 100"}
    quiet = {"name": "quiet", "typical": clause, "asks": "Up to how many?"}
    wrote = {"kind": "classes", "classes": [loud, quiet], "one_row": last(LAST_ONE["en"])}
    found = held(defined("Loudness", said), wrote)
    assert found.labels is not None and [b.label for b in found.labels.branches] == ["loud"]
    assert [c.name for c in found.open_classes] == ["quiet"]


def test_several_conditions_of_the_rows_that_can_be_it_are_all_of_them():
    word = defined("Strokes rung", *STROKES["en"].quotes, VOID["en"], "A missed one is no note.")
    among = {
        "among": "notes.state <> 'V' AND notes.state <> 'M'",
        "among_said": "A missed one is no note",
    }
    wrote = made("SUM(notes.strokes)", codes=[OF_VOID, OF_MISSED])
    found = held(word, wrote | {"one_row": last(LAST_ONE["en"], **among)})
    [rows] = found.measures[0].filters
    assert rows.one_row is not None and [c.value for c in rows.one_row.among] == ["V", "M"]
    either = {**among, "among": "notes.state = 'R' OR notes.strokes IS NOT NULL"}
    codes = [{"table": NOTES, "column": "state", "value": "R", "words": "ringing"}]
    found = held(
        word, made("SUM(notes.strokes)", codes=codes, one_row=last(LAST_ONE["en"], **either))
    )
    [rows] = found.measures[0].filters
    assert rows.one_row is not None and len(rows.one_row.among) == 1
    many = " AND ".join(f"notes.strokes <> {n}" for n in range(17))
    [(_, why)] = lacks(word, made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"], among=many)))
    assert why == "operation"


# ---- rows of other tables ----------------------------------------------------------------------


OF_TOWER = "Of each tower its last note counts."
BY_TOWER = {"quote": OF_TOWER, "each": ["notes.tower_id"], "order": ["notes.noted_at DESC"]}
OF_RUNG = {"table": NOTES, "column": "state", "value": "R", "words": "rung"}


@pytest.mark.parametrize(
    ("whose", "when", "codes", "bells"),
    [
        ("towers whose note says rung", "notes.state = 'R'", [OF_RUNG], 8 + 3),  # t2 was missed
        (
            "towers of 5 bells or more whose note says rung",
            "towers.bells >= 5 AND notes.state = 'R'",
            [OF_RUNG],
            8,
        ),
        (
            "towers whose note has more strokes than the tower has bells",
            "notes.strokes > towers.bells",
            [],
            3,
        ),
        # What a tower with no note meets too is no condition on its note.
        ("towers whose note has no state", "notes.state IS NULL", [], None),
        ("towers whose note says other than missed", "notes.state <> 'M'", [OF_MISSED], None),
        # Nor is one on the tower.
        ("towers of 5 bells or more", "towers.bells >= 5", [], None),
        ("towers whose 2 times the bells are 10 or more", "towers.bells * 2 >= 10", [], None),
    ],
)
def test_what_each_thing_s_parent_holds_is_added_up_by_the_rows_that_count(
    whose, when, codes, bells
):
    """The bells of a tower are counted once: it has one last note."""
    word = defined("Bells at work", f"The bells of the {whose}.", OF_TOWER)
    wrote = made(f"SUM(towers.bells) FILTER (WHERE {when})", codes=codes, one_row=BY_TOWER)
    if bells is None:
        assert list(faults(word, wrote)) == ["one_row_unread"]
        return
    found = held(word, wrote)
    [added] = found.measures
    assert (added.table, added.column) == (NOTES, None) and added.expression is not None
    assert added.expression.column is not None and added.expression.column.table == TOWERS
    assert counted(found) == bells


def test_a_parent_of_many_things_is_none_of_the_rows_that_count():
    word = defined("Bells at work", "The bells of the towers whose note says rung.", OF_TOWER)
    wrote = made("SUM(towers.bells) FILTER (WHERE notes.state = 'R')", codes=[OF_RUNG])
    assert held(word, wrote | {"one_row": BY_TOWER})
    # Of ringings a tower has many: its bells are not added up by them.
    of_ringing = defined(word.word, word.meaning, LAST_ONE["en"])
    told = faults(of_ringing, wrote | {"one_row": last(LAST_ONE["en"])})
    assert list(told) == ["one_row_unread"]
    # Where a note says of two towers which they are, whose bells are meant is asked.
    view = with_another(NOTES, "near_id", TOWERS)
    asked = lacks(word, wrote | {"one_row": BY_TOWER}, view=view)
    assert asked == [("notes \u2192 towers", "which_join")]
    # How many of the bells are written down is counted of the towers alone.
    how_many = made("COUNT(towers.bells) FILTER (WHERE notes.state = 'R')", codes=[OF_RUNG])
    assert "one_row_unread" in faults(word, how_many | {"one_row": BY_TOWER})


def test_a_row_of_no_parent_counts_for_none_of_them():
    """A tower that no list has is noted too: it is none of the towers counted."""
    word = defined("Towers at work", "How many towers have a note that says rung.", OF_TOWER)
    wrote = made("COUNT(towers.*) FILTER (WHERE notes.state = 'R')", codes=[OF_RUNG])
    every = held(word, wrote | {"one_row": BY_TOWER})
    assert counted(every) == 2  # t1 and t3
    # Where each note is known to be of one, nothing more is asked of it.
    rung = Condition(table=NOTES, column="state", op="=", value="R")
    assert every.measures[0].filters == [rung, one("tower_id", by="noted_at")]
    known = [j.model_copy(update={"coverage": 0.9}) for j in BELLS.joins]
    view = BELLS.model_copy(update={"joins": known})
    rows = ROWS | {NOTES: [*ROWS[NOTES], (11, "n6", "t9", "r1", MAY[2], at(6, 13), "R", 1)]}
    assert counted(held(word, wrote | {"one_row": BY_TOWER}, view=view), view, rows) == 2
    notes = made("COUNT(notes.*) FILTER (WHERE notes.state = 'R')", codes=[OF_RUNG])
    assert counted(held(word, notes | {"one_row": BY_TOWER}, view=view), view, rows) == 3
    # What a tower holds is none of a tower that is not there.
    bells = made("SUM(towers.bells) FILTER (WHERE notes.state = 'R')", codes=[OF_RUNG])
    known_or_not = (held(word, bells | {"one_row": BY_TOWER}, view=v) for v in (view, BELLS))
    assert len({str(x.measures[0].filters) for x in known_or_not}) == 1


def with_another(child: str, name: str, parent: str) -> KnowledgeSnapshot:
    """The catalog where a row of `child` says by `name` which other row of `parent` it is of."""
    [first] = [j for j in BELLS.joins if (j.child_table, j.parent_table) == (child, parent)]
    [(_, key)] = first.pairs
    [type_] = [c.type for c in BELLS.table(parent).columns if c.name == key]
    tables = [
        t.model_copy(update={"columns": [*t.columns, column(name, type_, "identifier")]})
        if t.id == child
        else t
        for t in BELLS.tables
    ]
    second = first.model_copy(update={"id": f"{first.id}#{name}", "pairs": [(name, key)]})
    return BELLS.model_copy(update={"tables": tables, "joins": [*BELLS.joins, second]})


def test_the_row_that_counts_is_read_by_the_relation_its_rows_are_read_by():
    # The two have reached one note of every pull so far: which is meant is not asked.
    so_far = ROWS | {
        NOTES: [(i, f"n{i}", "t1", "r1", MAY[0], at(4, 10), "R", 1) for i in range(60)],
        PULLS: [(f"q{i}", i, 1, i) for i in range(60)],
    }
    apart = with_another(PULLS, "after_id", NOTES)
    view = measured(apart, so_far)
    first, second = (j.id for j in view.joins if j.child_table == PULLS)
    word = defined(
        "Minutes after",
        "The minutes of the pulls made after a note of 10 strokes or more.",
        LAST_ONE["en"],
    )
    after = {"name": "before_it", "table": "notes", "via": [second], "said": "made after a note"}
    minutes = "SUM(pulls.minutes) FILTER (WHERE before_it.strokes >= 10)"
    wrote = made(minutes, through=[after], one_row=last(LAST_ONE["en"]))
    found = held(word, wrote, view=view)
    [strokes, row] = found.measures[0].filters
    assert row.one_row is not None and row.one_row.via == [second]
    # By the notes before them, of which the first and the eighth are not the last of theirs.
    pulls = [
        ("p1", 2, 5, 1),
        ("p2", 1, 6, 2),
        ("p3", 1, 7, 5),
        ("p4", 2, 8, 7),
        ("p5", 2, 9, 8),
    ]
    assert counted(found, view, ROWS | {PULLS: pulls}) == 6 + 7
    # Kept by the other relation, it is another number once the two part.
    other = row.model_copy(update={"one_row": row.one_row.model_copy(update={"via": [first]})})
    by_other = found.measures[0].model_copy(update={"filters": [strokes, other]})
    parted = found.model_copy(update={"measures": [by_other]})
    one, two_ = (x.model_dump(mode="json") for x in (found, parted))
    assert dc._one_figure(view, one, two_) and not dc._one_figure(apart, one, two_)
    # Where any of them counts, each of them has pulls of its own.
    row_of = {"quote": LAST_ONE["en"], "each": ["notes.ringing_no"]}
    wrote = made(minutes, through=[after], one_row=row_of)
    assert lacks(word, wrote, view=view) == NOT_ONE
    # Read by both, which of its notes has to count is not told.
    own = {"name": "its_own", "table": "notes", "via": [first], "said": "of the pulls"}
    both = minutes[:-1] + " AND its_own.strokes >= 10)"
    wrote = made(both, through=[after, own], one_row=last(LAST_ONE["en"]))
    assert lacks(word, wrote, view=view) == NOT_ONE


def test_the_rows_a_word_means_belong_to_rows_that_count():
    word = defined("Long pull", f"A pull of 5 minutes or more. {LAST_ONE['en']}")
    wrote = kept("pulls.minutes >= 5")
    assert counted(held(word, wrote)) == 5
    found = held(word, wrote | {"one_row": last(LAST_ONE["en"])})
    assert found.table == PULLS and counted(found) == 4  # p1 is of the first note of n1


def test_rows_that_belong_to_a_row_that_does_not_count_do_not_count():
    word = defined("Minutes pulled", f"The minutes of all the pulls. {LAST_ONE['en']}")
    wrote = made("SUM(pulls.minutes)")
    found = held(word, wrote | {"one_row": last(LAST_ONE["en"])})
    assert found.measures[0].filters == [LAST]
    assert counted(found) == 6 + 7 + 8 + 9 and counted(held(word, wrote)) == 35
    # Beside a number of the notes, one of the pulls that says nothing of them may be of all.
    ratio = ("SUM(pulls.minutes)", "SUM(notes.strokes)", '"n0" / "n1"')
    said = {"one_row": last(LAST_ONE["en"])}
    assert lacks(word, made(*ratio) | said) == NOT_ONE
    by_state = ratio[0] + " FILTER (WHERE notes.strokes IS NOT NULL)"
    both = held(word, made(by_state, *ratio[1:]) | said)
    assert [LAST in m.filters for m in both.measures[:2]] == [True, True]
    assert counted(both) == pytest.approx(30 / 150)


def test_a_row_told_apart_and_read_by_nothing_is_told_so():
    word = defined("Bells hung", f"The bells of all the towers. {LAST_ONE['en']}")
    told = faults(word, made("SUM(towers.bells)", one_row=last(LAST_ONE["en"])))
    assert list(told) == ["one_row_unread"]


# ---- where nothing says which of them counts --------------------------------------------------

OF_A_DAY = "A tower noted twice on one day is counted once."
MISSED_DAY = {
    "en": defined("Missed day", f"A day a tower was noted as missed. {OF_A_DAY}"),
    "ko": defined(
        "빠진 날",
        "종탑을 빠뜨렸다고(missed) 적은 날. 한 종탑을 같은 날 두 번 적어도 한 번으로 센다.",
    ),
    "ja": defined(
        "忘れた日", "塔を鳴らし忘れた(missed)と書いた日。同じ塔を同じ日に二度書いても一度と数える。"
    ),
}
MISSED_NOTES = "COUNT(*) FILTER (WHERE notes.state = 'M')"
IS_VOID = {"codes": [OF_VOID | {"words": "struck out"}]}


def any_day(word: DocumentDefinition, **more) -> dict:
    """What a reading tells of one note of each tower and day, whichever it is."""
    each = ["notes.tower_id", "notes.day"]
    return {"one_row": {"quote": word.meaning, "each": each, **more}}


def is_state(value: str) -> Condition:
    return Condition(table=NOTES, column="state", op="=", value=value)


@EACH_LANGUAGE
def test_where_any_of_the_rows_is_the_one_what_it_has_to_be_is_asked_of_each_of_them(language):
    """Of t1 on the 4th and of t2 on the 5th one note says missed, and the first does not: asked
    of the first alone, no tower was missed on any day."""
    word, codes = MISSED_DAY[language], {"codes": [OF_MISSED]}
    days = held(word, kept(IS_MISSED, **codes, **any_day(word)))
    assert days.condition == one("tower_id", "day", among=[is_state("M")])
    assert counted(days) == 2
    # Written as the number of them, or told as what the one has to be, it is the same.
    number = held(word, made(MISSED_NOTES, **codes, **any_day(word)))
    assert number.measures[0].filters == [days.condition] and counted(number) == 2
    told = any_day(word, among=IS_MISSED, among_said=word.meaning)
    for sql in (None, IS_MISSED):
        assert held(word, kept(sql, **codes, **told)) == days


def test_each_number_of_such_rows_asks_its_own_of_them():
    word = defined("Share missed", f"The days a tower was missed, of all its days. {OF_A_DAY}")
    of_all = (MISSED_NOTES, "COUNT(notes.*)", '"n0" / "n1"')
    found = held(word, made(*of_all, codes=[OF_MISSED], **any_day(word)))
    of_missed, every = one("tower_id", "day", among=[is_state("M")]), one("tower_id", "day")
    assert [m.filters for m in found.measures] == [[of_missed], [every], []]
    assert counted(found) == pytest.approx(2 / 3)
    # As those of each thing do.
    word = defined("Days missed", f"The most days on which one tower was missed. {OF_A_DAY}")
    each = "MAX(EACH(notes.tower_id, COUNT(notes.*) FILTER (WHERE notes.state = 'M')))"
    found = held(word, made(each, codes=[OF_MISSED], **any_day(word)))
    assert found.over is not None and found.over.measures[0].filters == [of_missed]
    assert counted(found) == 1
    # Of a day two ringers rang the tower, the one note counts for one of them alone.
    word = defined("Days rung", f"The most days on which one ringer rang a tower. {OF_A_DAY}")
    each = made("MAX(EACH(notes.ringer_id, COUNT(notes.*)))", **any_day(word))
    assert lacks(word, each) == NOT_ONE
    by_name = made("MAX(EACH(ringers.ringer_id, COUNT(notes.*)))", **any_day(word))
    assert lacks(word, by_name) == NOT_ONE
    by_tower = made("MAX(EACH(towers.tower_id, COUNT(notes.*)))", **any_day(word))
    assert counted(held(word, by_tower)) == 1
    word = defined("Minutes struck", f"The minutes of the pulls of struck out notes. {OF_A_DAY}")
    minutes = "SUM(pulls.minutes) FILTER (WHERE notes.state = 'V' AND pulls.minutes IS NOT NULL)"
    assert lacks(word, made(minutes, **IS_VOID, **any_day(word))) == NOT_ONE


def test_what_belongs_to_each_of_the_rows_is_of_none_where_any_is_the_one():
    """The pulls of the one note of a day are other pulls than those of the other note of it."""
    word = defined("Long pull", f"A pull of 5 minutes or more. {OF_A_DAY}")
    assert lacks(word, kept("pulls.minutes >= 5") | any_day(word)) == NOT_ONE
    figure = {"kind": "figure", "figure": "pulls.minutes * 2"}
    assert lacks(word, figure | any_day(word)) == NOT_ONE
    for sql in ("SUM(pulls.minutes)", "COUNT(pulls.*)"):
        assert lacks(word, made(sql, **any_day(word))) == NOT_ONE


def test_what_is_asked_of_another_row_of_the_table_is_not_asked_of_the_one():
    """The state of the note before a note is not the note's own, for all it is of one column."""
    notes = BELLS.table(NOTES)
    notes = notes.model_copy(
        update={"columns": [*notes.columns, column("after_id", "bigint", "identifier")]}
    )
    before = join(NOTES, NOTES, ("after_id", "note_id")).model_copy(
        update={"parent_unique": True, "coverage": 1.0}
    )
    view = BELLS.model_copy(
        update={
            "tables": [notes if t.id == NOTES else t for t in BELLS.tables],
            "joins": [*BELLS.joins, before],
        }
    )
    word = defined("Noted after", f"A note made after a note that was missed. {OF_A_DAY}")
    way = {"name": "before_it", "table": "notes", "via": [before.id], "said": "after a note"}
    wrote = kept("before_it.state = 'M'", codes=[OF_MISSED], through=[way])
    noted = [(*row, i) for i, row in enumerate(ROWS[NOTES])]  # each after the one written before
    [found] = [held(word, wrote, view=view)]
    assert counted(found, view, ROWS | {NOTES: noted}) == 3
    assert lacks(word, wrote | any_day(word), view=view) == NOT_ONE


def test_a_number_of_the_rows_a_condition_holds_on_is_of_one_of_those():
    word = defined("Struck", f"4 for a tower struck out on a day. {OF_A_DAY}")
    pick = one("tower_id", "day", among=[is_state("V")])
    for more, left in (("", None), (" AND towers.bells IS NOT NULL", TOWERS)):
        sql = f"CASE WHEN notes.state = 'V'{more} THEN 4 END"
        found = held(word, {"kind": "figure", "figure": sql} | IS_VOID | any_day(word))
        assert found.figure is not None and found.figure.case is not None
        [branch] = found.figure.case.branches
        assert branch.when == pick
        inner = branch.then.case.branches[0].when if branch.then.case else None
        assert (inner and inner.table) == left


def test_what_they_all_reach_is_asked_of_the_one_and_what_they_may_not_is_open():
    word = defined("Large day", f"A day of a tower of 5 bells or more. {OF_A_DAY}")
    found = held(word, kept("towers.bells >= 5 AND notes.strokes IS NOT NULL") | any_day(word))
    assert found.condition is not None
    [bells, pick] = found.condition.all_of
    assert bells.table == TOWERS and [c.column for c in pick.one_row.among] == ["strokes"]
    assert counted(found) == 2
    word = defined("Old day", f"A day of a ringer of 35 years or more, or of 0 strokes. {OF_A_DAY}")
    for sql in (
        "ringers.age >= 35 AND notes.strokes = 0",
        "ringers.age >= 35 OR notes.strokes = 0",
        "towers.bells >= 35 OR notes.strokes = 0",
    ):
        assert lacks(word, kept(sql) | any_day(word)) == NOT_ONE
    # More than a question keeps for one row.
    many = " AND ".join(f"notes.strokes <> {i}" for i in range(17))
    assert lacks(word, kept(many) | any_day(word)) == NOT_ONE


STATES = [
    {"name": "struck out", "condition": "notes.state = 'V'"},
    {"name": "4 or more", "condition": "notes.strokes >= 4"},
]


@pytest.mark.parametrize(
    ("wrote", "by"),
    [
        ({"kind": "figure", "figure": "CASE WHEN notes.state = 'V' THEN 0 ELSE 4 END"}, "state"),
        (
            {
                "kind": "figure",
                "figure": "CASE WHEN notes.state = 'V' THEN 0 WHEN notes.strokes > 4 THEN 4 END",
            },
            "state, notes.strokes",
        ),
        (made("SUM(CASE WHEN notes.strokes > 4 THEN 4 ELSE 0 END)"), "strokes"),
        ({"kind": "classes", "classes": STATES}, "state, notes.strokes"),
        # The day they are alike in, and the bells of the tower they are.
        ({"kind": "figure", "figure": "CASE WHEN notes.day IS NULL THEN 0 ELSE 4 END"}, ""),
        ({"kind": "figure", "figure": "CASE WHEN towers.bells > 4 THEN 4 ELSE 0 END"}, ""),
    ],
)
def test_a_case_by_what_such_rows_may_differ_in_is_told_back(wrote, by):
    said = f"4 for a tower and a day, 0 for one struck out; 4 or more, over 4. {OF_A_DAY}"
    word = defined("Points", said)

    def told(more: dict) -> str:
        found = read_as(word, wrote | IS_VOID | more)
        found = found if isinstance(found, list) else []
        return "".join(f.said for f in found if f.code == "one_row_undecided")

    said = told(any_day(word))
    assert f"goes by notes.{by}, in which" in said if by else not said
    # Where the words say which of them counts, it is that one's.
    assert not told(any_day(word, order=["notes.noted_at DESC"]))


# ---- held to the words --------------------------------------------------------------------------


@EACH_LANGUAGE
def test_the_rows_are_of_what_the_clause_says_has_several(language):
    word, clause = STROKES[language], LAST_ONE[language]
    wrote = made("SUM(notes.strokes)")
    by_ringer = last(clause, each=["notes.ringer_id"])
    told = faults(word, wrote | {"one_row": by_ringer})
    assert list(told) == ["one_row_unsaid"]
    assert "tell of another thing: notes.ringing_no" in told["one_row_unsaid"]
    # Of two columns each is said somewhere: the ringer in no place.
    both = last(clause, each=["notes.ringing_no", "notes.ringer_id"])
    told = faults(word, wrote | {"one_row": both})
    assert list(told) == ["one_row_unsaid"] and "notes.ringer_id," in told["one_row_unsaid"]
    assert "do not tell of that thing" in told["one_row_unsaid"]


def test_the_thing_is_said_by_the_clause_before_what_it_stands_in_and_the_rest():
    """A clause that names nothing is of what its own sentence is about; and that before what the
    definition is about."""
    short = "The last one counts."
    word = defined("Ringer's strokes", "The strokes of a ringer, added up.")
    rule = Rule(f"A ringing noted wrongly is noted again. {short}")
    wrote = made("SUM(notes.strokes)", rules=[{"n": 1, "use": "computed"}])
    assert counted(held(word, wrote | {"one_row": last(short)}, rule)) == 150
    by_ringer = last(short, each=["notes.ringer_id"])
    assert "one_row_unsaid" in faults(word, wrote | {"one_row": by_ringer}, rule)
    # What it names itself comes before what else its own statement tells of.
    of_all = defined("Strokes rung", f"The strokes of all the ringings, added up. {OF_TOWER}")
    told = faults(of_all, made("SUM(notes.strokes)", one_row=last(OF_TOWER)))
    assert list(told) == ["one_row_unsaid"]
    assert "tell of another thing: notes.tower_id" in told["one_row_unsaid"]
    assert held(of_all, made("SUM(notes.strokes)", one_row=BY_TOWER))
    # Said by the definition, where the rule names nothing.
    plain = Rule(f"What is noted wrongly is noted again. {short}")
    assert held(word, wrote | {"one_row": by_ringer}, plain)
    assert "one_row_unsaid" in faults(word, wrote | {"one_row": last(short)}, plain)


def test_the_clause_stands_in_the_words_the_calculation_is_written_by():
    word = defined("Strokes rung", "The strokes of all the ringings, added up.")
    rule = Rule(LAST_ONE["en"])
    wrote = made("SUM(notes.strokes)", one_row=last("a ringing  noted wrongly is noted again"))
    assert "misquoted" in faults(word, wrote)
    computed = {"rules": [{"n": 1, "use": "computed"}]}
    assert held(word, wrote | computed, rule)
    # Carried out by nothing, the rule says nothing of it.
    assert "misquoted" in faults(word, wrote | {"rules": [{"n": 1, "use": "unchanged"}]}, rule)
    assert "misquoted" in faults(word, wrote | computed | {"one_row": last(" ... ")}, rule)
    # A rule of another word says which rows count of that word.
    of_other = Rule(LAST_ONE["en"], about="Length", defines=True)
    told = faults(word, wrote | computed, of_other)
    assert list(told) == ["rule_of_another"] and "`one_row`" in told["rule_of_another"]
    # One that is only placed on that word may say it of these rows too.
    assert held(word, wrote | computed, of_other._replace(defines=False))
    # Its own words say it too: that the rule of another says the same is nothing to it.
    own = made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"]))
    assert held(STROKES["en"], own | computed, of_other)


def test_what_a_row_itself_is_called_and_the_day_say_nothing_of_which_thing_it_is_of():
    """ "Of several notes the last" names the rows, and leaves whose they are to the rest."""
    word = defined("Strokes rung", "The strokes of all the ringings, added up.")
    rule = Rule("Of several notes the last one counts.")
    wrote = made("SUM(notes.strokes)", rules=[{"n": 1, "use": "computed"}])
    assert held(word, wrote | {"one_row": last("Of several notes the last one counts")}, rule)
    said = "Rings are counted by tower, once however often it is rung between two midnights."
    of_each = {"quote": said, "each": ["notes.tower_id", "notes.day"]}
    assert counted(held(defined("Rings", said), kept(None, one_row=of_each))) == 3


def wear(*columns, **more) -> KnowledgeSnapshot:
    """The catalog, and how worn the ropes are: rows of one thing and no other."""
    seen = [
        column("line_id", "bigint", "identifier"),
        *columns,
        column("seen_at", "timestamp", "time", label="Time seen"),
        column("place", "string", "code", label="Place"),
        column("worn", "bigint", "measure", label="Worn"),
    ]
    each = table(
        "bells.wear", seen, label="Wear", key_columns=["line_id"], key_verified=True, **more
    )
    return BELLS.model_copy(update={"tables": [*BELLS.tables, each]})


def test_rows_of_one_thing_and_no_other_are_of_it_where_no_words_name_it():
    view = wear(column("rope_no", "string", "identifier"))
    word = defined("Worn away", "How much is worn, added up.")
    rows = {
        "bells.wear": [
            (1, "r1", at(4, 1), "A", 5),
            (2, "r1", at(4, 2), "B", 6),
            (3, "r2", at(4, 1), "B", 7),
        ]
    }

    def read(clause: str):
        of_each = {"quote": clause, "each": ["wear.rope_no"], "order": ["wear.seen_at DESC"]}
        more = {"rules": [{"n": 1, "use": "computed"}], "one_row": of_each}
        return read_as(word, made("SUM(wear.worn)", **more), Rule(clause), view=view)

    found = read("The last one is the one that counts.")
    assert isinstance(found, ReadCalculation) and found.held
    assert counted(HeldDefinition.model_validate(found.held), view, rows) == 13
    # The clause itself names what else they could be of.
    told = read("Of each place the last one is the one that counts.")
    assert isinstance(told, list) and [f.code for f in told] == ["one_row_unsaid"]
    # Rows of several things are of none where none is named.
    clause = "The last one is the one that counts."
    word = defined("Struck", f"How many strokes, added up. {clause}")
    told = faults(word, made("SUM(notes.strokes)", one_row=last(clause)))
    assert list(told) == ["one_row_unsaid"]
    assert "do not tell of that thing" in told["one_row_unsaid"]


def test_rows_of_no_thing_are_told_by_their_day():
    view = wear(column("day", "date", "time", label="Day"))
    clause = "A day written twice counts as it was written last."
    word = defined("Worn away", "How much was worn on all the days, added up.", clause)
    of_each = {"quote": clause, "each": ["wear.day"], "order": ["wear.seen_at DESC"]}
    found = held(word, made("SUM(wear.worn)", one_row=of_each), view=view)
    rows = [
        (1, MAY[0], at(4, 1), "A", 5),
        (2, MAY[0], at(4, 2), "B", 6),
        (3, MAY[1], at(5, 1), "B", 7),
    ]
    assert counted(found, view, {"bells.wear": rows}) == 13


def test_a_key_nothing_has_counted_may_be_what_the_rows_are_alike_in():
    said = "A note id is now and then put in twice, and is one note."
    word = defined("Notes made", said)
    of_each = {"quote": said, "each": ["notes.note_id"], "order": ["notes.noted_at DESC"]}
    assert list(faults(word, kept(None, one_row=of_each))) == ["one_row_of_one"]
    notes = BELLS.table(NOTES).model_copy(update={"key_verified": False})
    view = BELLS.model_copy(
        update={"tables": [notes if t.id == NOTES else t for t in BELLS.tables]}
    )
    assert held(word, kept(None, one_row=of_each), view=view)


@pytest.mark.parametrize(
    ("each", "code"),
    [
        (["notes.note_id"], "one_row_of_one"),
        (["notes.ringing_no", "notes.note_id"], "one_row_of_one"),
        (["notes.day"], "one_row_of_no_thing"),
        (["notes.strokes"], "one_row_of_no_thing"),
        (["notes.day", "notes.strokes"], "one_row_of_no_thing"),
        (["notes.ringing_no", "notes.strokes"], "one_row_by_size"),
    ],
)
def test_rows_alike_in_nothing_or_in_no_thing_are_told_so(each, code):
    wrote = made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"], each=each))
    assert list(faults(STROKES["en"], wrote)) == [code]


def test_a_set_of_columns_no_two_rows_share_leaves_nothing_to_pick():
    notes = BELLS.table(NOTES)
    alike = notes.model_copy(update={"unique_sets": [["tower_id", "noted_at"]]})
    view = BELLS.model_copy(
        update={"tables": [alike if t.id == NOTES else t for t in BELLS.tables]}
    )
    said = "Of each tower its note of one time of note counts."
    of_each = {"quote": said, "each": ["notes.tower_id", "notes.noted_at"]}
    word = defined("Rings", said)
    assert list(faults(word, kept(None, one_row=of_each), view=view)) == ["one_row_of_one"]
    assert held(word, kept(None, one_row=of_each))


CLAUSE_OF_A_DATE = {
    "en": "Of each ringing the note of the last day counts.",
    "ko": "같은 타종은 마지막 날의 것만 센다.",
    "ja": "同じ打鐘は最後の日のものだけを数える。",
}


@EACH_LANGUAGE
def test_a_date_the_clause_names_is_what_the_rows_are_put_in_order_by(language):
    clause = CLAUSE_OF_A_DATE[language]
    word = defined(STROKES[language].word, STROKES[language].meaning, clause)
    wrote = made("SUM(notes.strokes)")
    told = faults(word, wrote | {"one_row": last(clause)})
    assert list(told) == ["one_row_by_another"] and "notes.day" in told["one_row_by_another"]
    assert held(word, wrote | {"one_row": last(clause, order=["notes.day DESC"])})
    # Then by another: the clause's own comes first, or beside it.
    assert held(
        word, wrote | {"one_row": last(clause, order=["notes.day DESC", "notes.noted_at DESC"])}
    )
    # No order at all is none of another's.
    assert held(word, wrote | {"one_row": last(clause, order=[])})


def test_a_date_named_beside_the_clause_says_no_order():
    word = defined("Strokes rung", f"The strokes of a day, added up. {LAST_ONE['en']}")
    assert held(word, made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"])))


def test_the_day_the_rows_are_alike_in_is_none_they_are_put_in_order_by():
    clause = "Of each tower the last note of a day counts."
    word = defined("Strokes rung", STROKES["en"].meaning, clause)
    of_each = {"each": ["notes.tower_id", "notes.day"], "quote": clause}
    wrote = made("SUM(notes.strokes)")
    found = held(word, wrote | {"one_row": of_each | {"order": ["notes.noted_at DESC"]}})
    assert counted(found) == 7 + 0 + 500


@pytest.mark.parametrize(
    ("language", "said"),
    [
        ("en", "Of each ringing the last 1 note counts."),
        ("ko", "같은 타종은 마지막 1건만 센다."),
        ("ja", "同じ打鐘は最後の１件だけを数える。"),
    ],
)
def test_the_one_of_the_last_one_is_no_number_of_the_calculation(language, said):
    word = defined(STROKES[language].word, STROKES[language].meaning, said)
    wrote = made("SUM(notes.strokes)")
    assert held(word, wrote | {"one_row": last(said)})
    assert list(faults(word, wrote)) == ["number_unused"]
    # Any other number of the clause is, and so is a 1 that stands elsewhere.
    twice = said.replace("1", "12").replace("\uff11", "12")
    word = defined(STROKES[language].word, STROKES[language].meaning, twice)
    assert list(faults(word, wrote | {"one_row": last(twice)})) == ["number_unused"]
    word = defined(STROKES[language].word, STROKES[language].meaning, said, "1 !")
    assert list(faults(word, wrote | {"one_row": last(said)})) == ["number_unused"]


def test_another_number_of_the_clause_is_read_whole():
    clause = "Of each ringing the last note of 12 strokes or more counts."
    word = defined("Strokes rung", STROKES["en"].meaning, clause)
    among = {"among": "notes.strokes >= 12", "among_said": clause}
    found = held(word, made("SUM(notes.strokes)", one_row=last(clause, **among)))
    assert counted(found) == 12 + 100 + 31


# ---- what is not read, and what is not computed ------------------------------------------------


@pytest.mark.parametrize(
    ("more", "told"),
    [
        ({"each": ["notes.ringing_no", "towers.tower_id"]}, "columns of one table"),
        ({"order": ["towers.bells DESC"]}, "columns of one table"),
        ({"order": ["notes.noted_at"]}, "says no way"),
        ({"order": ["latest"]}, "says no way"),
        ({"each": ["notes.strokes + 1"]}, "more than a column"),
        ({"each": ["notes.nothing"]}, "nothing"),
    ],
)
def test_what_of_the_row_does_not_read_is_told_back(more, told):
    wrote = made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"], **more))
    found = faults(STROKES["en"], wrote)
    assert list(found) == ["sql"] and told in found["sql"]


@pytest.mark.parametrize(
    "more",
    [
        {"order": ["notes.noted_at DESC NULLS FIRST"]},
        {"among": "towers.bells > 1"},
    ],
)
def test_what_no_question_picks_a_row_by_is_what_it_lacks(more):
    [(_, why)] = lacks(
        STROKES["en"], made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"], **more))
    )
    assert why == "operation"


@pytest.mark.parametrize(
    "sql",
    [
        "notes.noted_at = EACH(notes.ringing_no, MAX(notes.noted_at))",
        "EACH(notes.ringing_no, MIN(notes.noted_at)) = (notes.noted_at)",
        "ROW_NUMBER() OVER (PARTITION BY notes.ringing_no ORDER BY notes.noted_at DESC) = 1",
        "1 = RANK() OVER (PARTITION BY notes.ringing_no ORDER BY notes.noted_at DESC)",
        "(DENSE_RANK() OVER (PARTITION BY notes.ringing_no ORDER BY notes.noted_at)) = (1)",
        "(notes.noted_at) = (EACH(notes.ringing_no, (MAX((notes.noted_at)))))",
    ],
)
def test_a_row_picked_in_the_sql_is_told_to_one_row(sql):
    found = faults(MISSED["en"], kept(f"{sql} AND {IS_MISSED}", codes=[OF_MISSED]))
    assert list(found) == ["sql"] and "is told in `one_row`" in found["sql"]


BY_TEXT = "CONCAT(notes.tower_id, '|', CAST(notes.day AS VARCHAR))"


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        ("COUNT(DISTINCT CAST(notes.tower_id AS VARCHAR) || '|' || CAST(notes.day AS VARCHAR))", 1),
        (f"COUNT(DISTINCT {BY_TEXT}) FILTER (WHERE notes.state = 'M')", 1),
        (f"COUNT(DISTINCT CASE WHEN notes.state = 'M' THEN ({BY_TEXT}) END)", 1),
        ("COUNT(DISTINCT CONCAT_WS('|', notes.tower_id, notes.day, notes.ringer_id))", 1),
        ("COUNT(DISTINCT (notes.tower_id, notes.day))", 1),
        ("COUNT(DISTINCT ROW(notes.tower_id, notes.day))", 1),
        ("COUNT(DISTINCT notes.tower_id, notes.day)", 1),
        # One column, of two tables, a day of a time, what is no column, and all of them.
        ("COUNT(DISTINCT notes.tower_id || '|')", 0),
        ("COUNT(DISTINCT notes.tower_id || CAST(notes.tower_id AS VARCHAR))", 0),
        ("COUNT(DISTINCT CONCAT(notes.day, CAST(towers.bells AS VARCHAR)))", 0),
        ("COUNT(DISTINCT CONCAT(notes.tower_id, CAST(DATE(notes.noted_at) AS VARCHAR)))", 0),
        ("COUNT(DISTINCT CONCAT(notes.tower_id, notes.day, COALESCE(notes.ringer_id, '-')))", 0),
        (f"COUNT({BY_TEXT})", 0),
        ("MAX(DISTINCT notes.tower_id, notes.day)", 0),
        # Of each thing, the pairs are its own.
        (f"MAX(EACH(notes.ringer_id, COUNT(DISTINCT {BY_TEXT})))", 0),
    ],
)
def test_different_pairs_counted_in_the_sql_are_told_to_one_row(sql, told):
    found = read_as(MISSED_DAY["en"], made(sql, codes=[OF_MISSED]))
    if told:
        assert isinstance(found, list) and [f.code for f in found] == ["sql"]
        assert "told in `one_row`: its `each` holds those columns" in found[0].said
    else:
        said = "".join(f.said for f in found) if isinstance(found, list) else str(found)
        assert "one_row" not in said


def test_other_numbers_of_each_thing_and_ranks_of_all_are_none_of_a_row_picked():
    for sql in (
        "notes.strokes = EACH(notes.ringing_no, MAX(notes.noted_at))",
        "notes.strokes > EACH(notes.ringing_no, MAX(notes.strokes))",
        "ROW_NUMBER() OVER (ORDER BY notes.noted_at DESC) = 1",
        "ROW_NUMBER() OVER (PARTITION BY notes.ringing_no ORDER BY notes.noted_at DESC) = 2",
        "ROW_NUMBER() OVER (PARTITION BY notes.ringing_no ORDER BY notes.noted_at DESC) > 1",
        "COUNT(*) OVER (PARTITION BY notes.ringing_no) = 1",
        "notes.strokes = EACH(notes.ringing_no, AVG(notes.strokes))",
    ):
        found = read_as(MISSED["en"], kept(sql))
        said = "".join(f.said for f in found) if isinstance(found, list) else str(found)
        assert "is told in `one_row`" not in said


def test_a_day_from_which_rows_count_and_things_kept_by_many_rows_are_not_computed_beside_it():
    since = "It holds for every ringing of a day from 5 May 2031."
    word = defined("Strokes rung", *STROKES["en"].quotes, since)
    from_day = {"quote": since, "day": "2031-05-05", "column": "notes.day"}
    wrote = made("SUM(notes.strokes)", from_day=from_day)
    assert held(word, wrote)
    said = {"one_row": last(LAST_ONE["en"])}
    assert lacks(word, wrote | said) == [(since, "operation")]
    busy = defined("Busy tower", f"A tower of 2 ringings or more. {LAST_ONE['en']}")
    many = kept("EACH(notes.tower_id, COUNT(notes.*)) >= 2")
    assert held(busy, many)
    [(name, why)] = lacks(busy, many | said)
    assert why == "operation" and name.startswith("EACH(notes.tower_id")


def test_rows_no_order_and_no_key_tell_apart_are_asked_for():
    """Nothing says which of the notes it is, and another could be kept each time."""
    notes = BELLS.table(NOTES).model_copy(update={"key_verified": False})
    view = BELLS.model_copy(
        update={"tables": [notes if t.id == NOTES else t for t in BELLS.tables]}
    )
    wrote = made("SUM(notes.strokes)")
    unsaid = wrote | {"one_row": last(LAST_ONE["en"], order=[])}
    [(_, why)] = lacks(STROKES["en"], unsaid, view=view)
    assert why == "operation"
    assert held(STROKES["en"], wrote | {"one_row": last(LAST_ONE["en"])}, view=view)


# ---- two readings ------------------------------------------------------------------------------


def two(wrote: dict, first: dict, second: dict) -> bool:
    """Whether two readings that tell the row so are one."""
    a, b = (held(FULL, wrote | {"one_row": last(LAST_ONE["en"], **x)}) for x in (first, second))
    assert dc.alike(BELLS, a, b) == dc.alike(BELLS, b, a)
    return dc.alike(BELLS, a, b)


FULL = defined(
    "Strokes rung", *STROKES["en"].quotes, VOID["en"], "A ringing is of one tower and one ringer."
).model_copy(update={"kind": "metric"})
NOT_VOID = {"among": "notes.state <> 'V'", "among_said": VOID["en"]}
TIMED = {"among": "notes.noted_at IS NOT NULL", "among_said": VOID["en"]}
SUM = made("SUM(notes.strokes)", codes=[OF_VOID])
LOUD_TOO = kept("notes.state = 'R' AND notes.strokes IS NOT NULL", codes=[OF_RUNG])


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ({}, {}, True),
        (
            {"each": ["notes.ringing_no", "notes.tower_id"]},
            {"each": ["notes.tower_id", "notes.ringing_no"]},
            True,
        ),
        ({}, {"each": ["notes.ringing_no", "notes.tower_id"]}, False),
        ({}, {"order": ["notes.noted_at ASC"]}, False),
        ({}, {"order": ["notes.day DESC"]}, False),
        ({}, {"order": []}, False),
        ({}, {"order": ["notes.noted_at DESC", "notes.day DESC"]}, False),
        (NOT_VOID, {**NOT_VOID, "among": "NOT (notes.state = 'V')"}, True),
        ({}, NOT_VOID, False),
        (NOT_VOID, {**NOT_VOID, "among": "notes.state = 'V'"}, False),
        # A ringing of no note with a time has one that counts by the one, and none by the other.
        ({}, TIMED, False),
        (NOT_VOID, {**NOT_VOID, "among": f"{TIMED['among']} AND notes.state <> 'V'"}, False),
        (TIMED, {"among": "notes.day IS NOT NULL", "among_said": VOID["en"]}, False),
    ],
)
def test_two_readings_pick_one_row_where_they_tell_the_same_one(first, second, same):
    assert two(SUM, first, second) is same


def test_that_the_row_picked_has_a_time_is_asked_before_or_after_it_is_picked_alike():
    """One without is picked only where no other row is: the two are one, whichever is written."""
    after = made("SUM(notes.strokes) FILTER (WHERE notes.noted_at IS NOT NULL)")
    a, b, c = (
        held(FULL, wrote | {"one_row": last(LAST_ONE["en"], **more)})
        for wrote, more in ((SUM, TIMED), (after, {}), (SUM, {}))
    )
    assert dc.alike(BELLS, a, b) and dc.alike(BELLS, b, a)
    assert not dc.alike(BELLS, b, c)
    # Of another column it is not so: an older row that has a day stands in for one that has none.
    dated = {"among": "notes.day IS NOT NULL", "among_said": VOID["en"]}
    after = made("SUM(notes.strokes) FILTER (WHERE notes.day IS NOT NULL)")
    a, b = (
        held(FULL, wrote | {"one_row": last(LAST_ONE["en"], **more)})
        for wrote, more in ((SUM, dated), (after, {}))
    )
    assert not dc.alike(BELLS, a, b)


def test_a_reading_of_every_row_is_none_of_the_row_that_counts():
    loud = defined("Loudness", f"A loud ringing has 100 strokes or more. {LAST_ONE['en']}")
    classes = [{"name": "loud", "condition": "notes.strokes >= 100"}]
    for word, wrote in (
        (FULL, made("SUM(notes.strokes)")),
        (FULL, made("AVG(EACH(notes.tower_id, SUM(notes.strokes)))")),
        (loud, kept("notes.strokes >= 100")),
        (loud, {"kind": "classes", "classes": classes}),
    ):
        every, last_ = (held(word, w) for w in (wrote, wrote | {"one_row": last(LAST_ONE["en"])}))
        assert dc.alike(BELLS, last_, last_) and not dc.alike(BELLS, every, last_)


def test_readings_are_held_where_two_tell_one_row():
    of_last, of_first = (
        made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"], order=[f"notes.noted_at {way}"]))
        for way in ("DESC", "ASC")
    )
    every = made("SUM(notes.strokes)")
    word = STROKES["en"]

    def read(*records):
        return dc.read(Writes(*records), "m", BELLS, word, [word], "the catalog")

    found = read(of_last, of_last)
    assert found.held is not None and counted(HeldDefinition.model_validate(found.held)) == 150
    found = read(every, of_last, of_last)
    assert found.held is not None and counted(HeldDefinition.model_validate(found.held)) == 150
    assert read(of_last, of_first, every).why == "readings_apart"


def test_of_three_that_part_the_total_of_the_row_that_counts_is_held_by_two_on_each():
    """One adds up what another writes of a row, and a third adds up another number."""
    words = f"The length of a ringing is 2 seconds for each stroke. {LAST_ONE['en']}"
    word, said = defined("Length", words), {"one_row": last(LAST_ONE["en"])}
    each = {"kind": "figure", "figure": "notes.strokes * 2"} | said
    total = made("SUM(notes.strokes * 2)") | said
    other = made("SUM(notes.strokes) FILTER (WHERE notes.strokes >= 2)") | said
    found = dc.read(Writes(each, total, other), "m", BELLS, word, [word], "the catalog")
    assert found.held is not None and found.held["kind"] == "measures"
    assert counted(HeldDefinition.model_validate(found.held)) == 300
    every = made("SUM(notes.strokes * 2)")
    parted = dc.read(Writes(each, every, other), "m", BELLS, word, [word], "the catalog")
    assert parted.why == "readings_apart"


def test_a_row_picked_is_told_by_a_column_no_catalog_has():
    one_pick = held(SUM_WORD, SUM_LAST)
    again = held(SUM_WORD, SUM_LAST | {"one_row": last(LAST_ONE["en"], order=["notes.day DESC"])})
    first, second, third = told_by_columns([one_pick, again, one_pick])
    names = [
        [c.column for m in x.measures for c in m.filters if isinstance(c, Condition)]
        for x in (first, second, third)
    ]
    assert names[0] == names[2] != names[1] and all("\x00" in name for [name] in names)


SUM_WORD, SUM_LAST = STROKES["en"], made("SUM(notes.strokes)", one_row=last(LAST_ONE["en"]))


def test_two_documents_say_one_thing_where_both_count_the_same_row():
    word, wrote = MISSED["en"], kept(IS_MISSED, codes=[OF_MISSED])
    said = {"one_row": last(LAST_ONE["en"])}
    every, last_, again = (held(word, w) for w in (wrote, wrote | said, wrote | said))
    of_every, of_last, as_well = map(dm._of_held, (every, last_, again))
    assert dm._means(BELLS, of_last, as_well) == "same"
    assert dm._means(BELLS, of_every, of_last) == dm._means(BELLS, of_last, of_every) == "apart"
    sums = [held(STROKES["en"], w) for w in (made("SUM(notes.strokes)"), SUM_LAST, SUM_LAST)]
    of_every, of_last, as_well = map(dm._of_held, sums)
    assert dm._means(BELLS, of_last, as_well) == "same"
    assert dm._means(BELLS, of_every, of_last) == "apart"
    two_of = ("SUM(notes.strokes)", "COUNT(notes.*)", '"n0" / "n1"')
    rates = [held(STROKES["en"], made(*two_of) | w) for w in ({}, said, said)]
    of_every, of_last, as_well = map(dm._of_held, rates)
    assert (of_last.kind, dm._means(BELLS, of_last, as_well)) == ("held", "same")
    assert dm._means(BELLS, of_every, of_last) == "apart"
    assert {(NOTES, "ringing_no"), (NOTES, "noted_at")} <= of_last.columns()


def test_a_sentence_that_says_less_than_the_row_that_counts_is_short_of_the_rules():
    word = MISSED["en"]
    read = StructuredDefinition(
        mapped=True,
        table=NOTES,
        conditions=[{"table": NOTES, "column": "state", "op": "=", "value": "M"}],
    )
    wrote = kept(IS_MISSED, codes=[OF_MISSED])
    for more, short in (({"one_row": last(LAST_ONE["en"])}, {0}), ({}, set())):
        calculation = read_as(word, wrote | more)
        whole = word.model_copy(
            update={"structure": read.model_dump(mode="json"), "calculation": calculation}
        )
        assert dm.short_of_rules(BELLS, [whole]) == short


# ---- a word made of one that is counted so -----------------------------------------------------

SHARE_MISSED = {
    "en": defined("Share missed", "The number of missed ringings divided by all the ringings."),
    "ko": defined("빠뜨린 비율", "빠뜨린 타종의 수를 모든 타종의 수로 나눈 것이다."),
    "ja": defined("鳴らし忘れ率", "鳴らし忘れの数をすべての打鐘の数で割ったものである。"),
}
A_SHARE = made(MISSED_NOTES, "COUNT(notes.*)", '"n0" / "n1"', codes=[OF_MISSED])


def made_of(other: DocumentDefinition, its: dict, d: DocumentDefinition, wrote: dict):
    """What is read of `d` with a word of its, `other`, read by itself; and whether it stands."""
    other = other.model_copy(update={"calculation": read_as(other, its)})
    found = read_as(d, wrote, named=[other])
    assert isinstance(found, ReadCalculation) and found.held, found
    d = d.model_copy(update={"calculation": found})
    stands = dc.as_read(BELLS, d, [d, other]) is not None
    assert dc.takes_otherwise(BELLS, found, other.calculation) is not stands
    return HeldDefinition.model_validate(found.held), stands


@EACH_LANGUAGE
def test_a_word_made_of_one_that_counts_by_its_last_row_counts_by_that_row_too(language):
    """The clause is said of the other word alone, and a reading of this one may pass it by."""
    said = {"one_row": last(LAST_ONE[language])}
    missed = (MISSED[language], kept(IS_MISSED, codes=[OF_MISSED], **said))
    every, stands = made_of(*missed, SHARE_MISSED[language], A_SHARE)
    assert (counted(every), stands) == (pytest.approx(3 / 10), False)
    of_last, stands = made_of(*missed, SHARE_MISSED[language], A_SHARE | said)
    assert (counted(of_last), stands) == (pytest.approx(1 / 5), True)
    # As by another row than the one that counts for the other word.
    another = {"one_row": last(LAST_ONE[language], order=["notes.strokes DESC"])}
    assert made_of(*missed, SHARE_MISSED[language], A_SHARE | another)[1] is False


@pytest.mark.parametrize(
    ("said", "wrote", "stands"),
    [
        # What the missed ringing is made of, whatever is counted by it.
        ("A silent ringing: a missed ringing.", kept(IS_MISSED, codes=[OF_MISSED]), False),
        (
            "Minutes lost: the minutes of the pulls of the missed ringings.",
            made("SUM(pulls.minutes) FILTER (WHERE notes.state = 'M')", codes=[OF_MISSED]),
            False,
        ),
        # Something else of the same rows, and rows of another table.
        ("A long note has 100 strokes or more, a missed ringing or not.", LOUD, True),
        ("A large tower has 5 bells or more, a missed ringing or not.", kept(LARGE), True),
    ],
)
def test_a_word_that_reads_nothing_of_what_the_other_is_made_of_is_none_of_its_rows(
    said, wrote, stands
):
    counts = {"one_row": last(LAST_ONE["en"])}
    missed = (MISSED["en"], kept(IS_MISSED, codes=[OF_MISSED], **counts))
    word = defined(said.partition(":")[0][:20], said)
    assert made_of(*missed, word, wrote)[1] is stands
    # Read by itself to every row, the other word is counted so in what is made of it as well.
    assert made_of(missed[0], kept(IS_MISSED, codes=[OF_MISSED]), word, wrote)[1] is True


@pytest.mark.parametrize(
    ("said", "wrote", "stands"),
    [
        ("One of the rings with 100 strokes or more.", LOUD, False),
        ("A tower of 5 bells or more, whatever its rings.", kept(LARGE), True),
    ],
)
def test_a_word_made_of_no_more_than_the_rows_that_count_reads_their_table(said, wrote, stands):
    rings = PER_DAY["en"]
    its = kept(None, one_row={"quote": rings.meaning, "each": ["notes.tower_id", "notes.day"]})
    assert made_of(rings, its, defined("Heavy", said), wrote)[1] is stands


def test_a_word_made_of_one_that_any_row_counts_for_asks_more_of_that_row():
    rings = PER_DAY["en"]
    of_each = {"quote": rings.meaning, "each": ["notes.tower_id", "notes.day"]}
    no_void = {"among": "notes.state <> 'V'", "among_said": VOID["en"]}
    word = defined("Loud ring", f"One of the rings with 100 strokes or more. {VOID['en']}")
    word = word.model_copy(update={"quotes": [rings.meaning, *word.quotes]})
    every, some = kept(None, one_row=of_each), kept(None, one_row=of_each | no_void)
    told = {"codes": [OF_VOID]}
    rings = rings.model_copy(update={"quotes": [*rings.quotes, VOID["en"]]})
    for its, wrote, stands in (
        (every, LOUD | {"one_row": of_each}, True),
        (every, LOUD | {"one_row": of_each | no_void} | told, True),
        (some | told, LOUD | {"one_row": of_each | no_void} | told, True),
        # A note the other word leaves out may be the one it counts.
        (some | told, LOUD | {"one_row": of_each}, False),
        (every, LOUD | {"one_row": of_each | {"each": ["notes.tower_id"]}}, False),
        (every, LOUD | {"one_row": of_each | {"order": ["notes.noted_at DESC"]}}, False),
    ):
        assert made_of(rings, its, word, wrote)[1] is stands


def test_what_tells_which_row_counts_is_nothing_a_word_is_made_of():
    its = SUM | {"one_row": last(LAST_ONE["en"], **NOT_VOID)}
    word = defined("Rung note", "A note of a ringing that was rung, however many strokes rung.")
    assert made_of(FULL, its, word, kept("notes.state = 'R'", codes=[OF_RUNG]))[1] is True
    assert made_of(FULL, its, word, LOUD_TOO)[1] is False
    # Nor is a column of another table by the same name.
    rung = defined("Towers rung", f"The number of towers of the ringings. {LAST_ONE['en']}")
    its = made("COUNT(DISTINCT notes.tower_id)", one_row=last(LAST_ONE["en"]))
    word = defined("All towers", "The number of all the towers, whether towers rung or not.")
    assert made_of(rung, its, word, made("COUNT(DISTINCT towers.tower_id)"))[1] is True
    assert made_of(rung, its, word, made("COUNT(DISTINCT notes.tower_id)"))[1] is False


# ---- what it is given to -----------------------------------------------------------------------


def test_what_is_held_is_kept_as_json_and_read_back_as_it_was():
    word = STROKES["en"]
    found = read_as(word, SUM_LAST)
    assert isinstance(found, ReadCalculation)
    stored = json.loads(json.dumps(found.model_dump(mode="json")))
    again = word.model_copy(update={"calculation": ReadCalculation.model_validate(stored)})
    assert dc.as_read(BELLS, again, [again]) == HeldDefinition.model_validate(found.held)


def test_all_the_columns_that_tell_the_row_are_read_by_it():
    """A person who may not read what the rows are put in order by is not given the number."""
    among = {"order": ["notes.day DESC", "notes.note_id ASC"], **NOT_VOID}
    found = held(FULL, SUM | {"one_row": last(LAST_ONE["en"], **among)})
    read_ = {(t, c) for t, c, _ in read_by(found.model_dump(mode="json")) if c}
    of_row = {"ringing_no", "day", "note_id", "state", "strokes"}
    assert read_ == {(NOTES, name) for name in of_row}


def test_the_columns_that_tell_the_row_answer_for_the_names_the_words_say():
    word = FULL.model_copy(update={"named": [(NOTES, "noted_at"), (NOTES, "ringing_no")]})
    text = "The time is in noted_at, and ringing_no says which."
    word = word.model_copy(update={"quotes": [*word.quotes, text]})
    assert held(word, SUM_LAST)
    told = faults(word, made("SUM(notes.strokes)"))
    assert list(told) == ["name_unread"] and "noted_at" in told["name_unread"]
    # So does what the rows of one thing are alike in.
    word = PER_DAY["en"].model_copy(update={"named": [(NOTES, "day")]})
    of_each = {"quote": word.meaning, "each": ["notes.tower_id", "notes.day"]}
    assert held(word, kept(None, one_row=of_each))
    of_tower = of_each | {"each": ["notes.tower_id"]}
    assert list(faults(word, kept(None, one_row=of_tower))) == ["name_unread"]


def test_a_question_asks_of_the_row_that_counts_and_is_never_shown_how_to_write_one():
    from core.query.plan.held import placed

    found = held(STROKES["en"], SUM_LAST)
    by_day = {"table": NOTES, "column": "day"}
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(definition=found.id, label="strokes")],
        period=Period(start=MAY[0], end=MAY[1], column=by_day),
    )
    spec = placed(asked, {found.id: found}).spec
    assert run(BELLS, spec, ROWS) == [(12 + 7 + 100,)]
    assert "one_row" in json.dumps(dc.tool_spec())
    assert "one_row" not in json.dumps(QuerySpec.model_json_schema())
