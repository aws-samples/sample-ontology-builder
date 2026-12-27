"""A document's definition by the many rows of each thing, as a model reads it and code holds it
to the words (core.query.document_things): EACH(column, aggregate), whose column says which
thing the rows are gathered by. The words name the thing; gathered by another of the same rows,
all the rest of the reading is right and the number is not. Synthetic tables, in the three
languages; what is held is computed on rows and compared with numbers counted here."""

import json
import operator
from datetime import date
from statistics import mean, pvariance

import pytest
from figure_sql import answered, held_to_words
from test_query_semantics import column, join, run, snapshot, table
from test_same_rows import measured

from core.documents.definition_rules import Rule
from core.documents.given_rules import tables_read
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import Concept, ConceptBinding, TextForm
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

KILNS = table(
    "studio.kilns",
    [
        column("kiln_id", "string", "identifier"),
        column("hall", "string", "code", values=["east", "west"], label="Hall"),
        column("volume", "double", "measure", label="Volume"),
    ],
    role="dimension",
    label="Kilns",
    key_columns=["kiln_id"],
    key_verified=True,
)
SCHOOLS = table(
    "studio.schools",
    [column("school_id", "string", "identifier"), column("town", "string", "attribute")],
    role="dimension",
    label="Schools",
    key_columns=["school_id"],
    key_verified=True,
)
POTTERS = table(
    "studio.potters",
    [
        column("potter_id", "string", "identifier"),
        column("school_id", "string", "identifier"),
        column("rank", "string", "code", values=["junior", "senior"], label="Rank"),
    ],
    role="dimension",
    label="Potters",
    key_columns=["potter_id"],
    key_verified=True,
)
FIRINGS = table(
    "studio.firings",
    [
        column("firing_id", "string", "identifier"),
        column("kiln_id", "string", "identifier"),
        column("potter_id", "string", "identifier"),
        column("day", "date", "time"),
        column("kind", "string", "code", values=["bisque", "glaze"], label="Kind"),
        column("heat", "double", "measure", label="Heat"),
        column("pots", "bigint", "measure", label="Pots"),
    ],
    label="Firings",
    key_columns=["firing_id"],
    key_verified=True,
)
LOANS = table(
    "studio.loans",
    [
        column("loan_id", "string", "identifier"),
        column("giver_id", "string", "identifier", label="Giver"),
        column("taker_id", "string", "identifier", label="Taker"),
        column("pots", "bigint", "measure", label="Pots"),
    ],
    label="Loans",
    key_columns=["loan_id"],
    key_verified=True,
)
LEAKS = table(
    "studio.leaks",
    [
        column("leak_id", "string", "identifier"),
        column("kiln_id", "string", "identifier"),
        column("side", "string", "dimension", label="Side"),
        column("gas", "double", "measure", label="Gas"),
    ],
    label="Leaks",
    key_columns=["leak_id"],
    key_verified=True,
)


def concept(name: str, ko: str, ja: str, *of: str) -> Concept:
    """A concept by its three names, its instances the rows of the first table named."""
    first, *rest = (x.rpartition(".") for x in of)
    return Concept(
        name=name.lower(),
        label=name,
        bindings=[
            ConceptBinding(table=first[0], columns=[first[2]], identity=True),
            *(ConceptBinding(table=t, columns=[c]) for t, _, c in rest),
        ],
        i18n={
            language: TextForm(label=label, origin="edited", basis="b")
            for language, label in (("ko", ko), ("ja", ja))
        },
    )


GIVEN = join("studio.loans", "studio.potters", ("giver_id", "potter_id"))
TAKEN = join("studio.loans", "studio.potters", ("taker_id", "potter_id")).model_copy(
    update={"id": "studio.loans->studio.potters#taken"}
)
JOINS = [
    join("studio.firings", "studio.kilns", ("kiln_id", "kiln_id")),
    join("studio.firings", "studio.potters", ("potter_id", "potter_id")),
    join("studio.potters", "studio.schools", ("school_id", "school_id")),
    join("studio.leaks", "studio.kilns", ("kiln_id", "kiln_id")),
    GIVEN,
    TAKEN,
]
CONCEPTS = [
    concept(
        "Kiln",
        "가마",
        "窯",
        "studio.kilns.kiln_id",
        "studio.firings.kiln_id",
        "studio.leaks.kiln_id",
    ),
    concept(
        "Potter",
        "도예가",
        "陶芸家",
        "studio.potters.potter_id",
        "studio.firings.potter_id",
        "studio.loans.giver_id",
        "studio.loans.taker_id",
    ),
    concept("School", "학교", "学校", "studio.schools.school_id", "studio.potters.school_id"),
]
STUDIO = snapshot(
    [KILNS, SCHOOLS, POTTERS, FIRINGS, LOANS, LEAKS],
    [j.model_copy(update={"parent_unique": True, "coverage": 1.0}) for j in JOINS],
).model_copy(update={"concepts": CONCEPTS})
DAY = date(2026, 5, 4)
ROWS = {
    "studio.kilns": [
        ("k1", "east", 3.0),
        ("k2", "west", 1.0),
        ("k3", "east", 2.5),
        ("k4", "west", 4.0),
    ],
    "studio.schools": [("s1", "North"), ("s2", "South")],
    "studio.potters": [
        ("p1", "s1", "junior"),
        ("p2", "s1", "senior"),
        ("p3", "s2", "senior"),
        ("p4", "s2", "junior"),
    ],
    # k4 is never fired, p4 fires nothing, and one firing is of no kiln known.
    "studio.firings": [
        ("f1", "k1", "p1", DAY, "glaze", 950.0, 10),
        ("f2", "k1", "p2", DAY, "glaze", 890.0, 2),
        ("f3", "k1", "p1", DAY, "bisque", 910.0, 6),
        ("f4", "k2", "p1", DAY, "bisque", 1000.0, 1),
        ("f5", "k2", "p1", DAY, "bisque", None, 3),
        ("f6", "k3", "p3", DAY, "glaze", 800.0, 5),
        ("f7", None, "p2", DAY, "glaze", 2000.0, 50),
    ],
    "studio.loans": [("l1", "p1", "p2", 8), ("l2", "p1", "p3", 4), ("l3", "p2", "p1", 3)],
    "studio.leaks": [
        ("x1", "k1", "left", 4.0),
        ("x2", "k1", "right", 3.0),
        ("x3", "k2", "left", 5.0),
    ],
}


def of_each(place: int) -> dict[str, list[tuple]]:
    """The firings of each thing, by the place of the column that says which."""
    found: dict[str, list[tuple]] = {}
    for row in ROWS["studio.firings"]:
        if row[place] is not None:
            found.setdefault(row[place], []).append(row)
    return found


HEATS = {k: [r[5] for r in rows if r[5] is not None] for k, rows in of_each(1).items()}


def defined(word: str, *said: str) -> DocumentDefinition:
    return DocumentDefinition(
        word=word, meaning=said[0], document_id="d1", quotes=list(said), formula=""
    )


def kept(sql: str, **more) -> dict:
    return {"kind": "condition", "condition": sql, **more}


def made(*sql: str, **more) -> dict:
    """Measures, the last of them the definition's number."""
    written = [{"label": f"n{i}", "sql": s} for i, s in enumerate(sql)]
    return {"kind": "measures", "measures": written, **more}


def read_as(d: DocumentDefinition, wrote: dict, *rules: Rule, view=STUDIO):
    return held_to_words(view, d, [], wrote, rules)


def held(d: DocumentDefinition, wrote: dict, *rules: Rule, view=STUDIO) -> HeldDefinition:
    found = read_as(d, wrote, *rules, view=view)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def faults(d: DocumentDefinition, wrote: dict, *rules: Rule, view=STUDIO) -> list[str]:
    found = read_as(d, wrote, *rules, view=view)
    assert isinstance(found, list), found
    return [f.code for f in found]


def open_for(d: DocumentDefinition, wrote: dict, *rules: Rule, view=STUDIO) -> list[tuple]:
    """What a definition lacks that is not held."""
    found = read_as(d, wrote, *rules, view=view)
    assert isinstance(found, ReadCalculation), found
    assert (found.held, found.why) == (None, "open")
    return [(x.name, x.why) for x in found.lacks]


def counted(d: HeldDefinition, rows=ROWS, view=STUDIO):
    """The definition's number on the rows: the last of its measures."""
    [measures] = run(view, dc.alone(d), rows)
    return measures[-1]


# ---- things decided by what their rows come to -------------------------------------------

HOT = {
    "en": defined("Hot kiln", "A kiln is hot when the average heat of its firings is over 900."),
    "ko": defined("고온 가마", "소성 열의 평균이 900을 넘는 가마를 고온 가마라고 한다."),
    "ja": defined("高温の窯", "焼成の熱の平均が900を超える窯を高温の窯とする。"),
}
OVER_900 = "EACH(firings.kiln_id, AVG(firings.heat)) > 900"


@pytest.mark.parametrize("language", HOT)
def test_a_thing_is_told_by_what_its_rows_come_to(language):
    found = held(HOT[language], kept(OVER_900))
    assert (found.kind, found.table, found.condition) == ("condition", "studio.kilns", None)
    [rows] = found.rows_in
    assert (rows.table, rows.subject) == ("studio.firings", "studio.kilns")
    assert (rows.present, rows.within, rows.filters) == (True, "question", [])
    assert rows.having is not None and rows.having.model_dump() == {
        "aggregation": "avg",
        "column": "heat",
        "op": ">",
        "value": 900.0,
    }
    assert counted(found) == sum(mean(h) > 900 for h in HEATS.values()) == 2
    # The thing by its own key is the same thing.
    assert held(HOT[language], kept(OVER_900.replace("firings.kiln_id", "kilns.kiln_id"))) == found


@pytest.mark.parametrize("language", HOT)
def test_the_one_class_a_word_is_the_name_of_is_the_rows_it_means(language):
    """2026-12-27: a page that defines its grades one by one, each by a number of a thing's
    many rows, was read as one class each, which no number of many rows is read for."""
    word, limit = HOT[language], "EACH(firings.kiln_id, AVG(firings.heat)) > 900"
    one = {"kind": "classes", "says_how": word.quotes[0]}
    of_it = one | {"classes": [{"name": f" {word.word.upper()} ", "condition": limit}]}
    assert held(word, of_it) == held(word, kept(limit, says_how=word.quotes[0]))
    # Called otherwise, or beside another, it is a class, and one of every row is none.
    named = [{"name": word.word, "condition": limit}, {"name": "x", "condition": limit}]
    for classes in (named[1:], named, named[::-1]):
        [(_, why)] = open_for(word, one | {"classes": classes})
        assert why == "operation"
    for every_row in ({}, {"condition": "TRUE"}):
        [fault] = read_as(word, one | {"classes": [{"name": word.word} | every_row]})
        assert "a class of every row tells no row from another" in fault.said
    # One the words give no limit is asked for it, whatever is written of it.
    about = {"name": word.word, "condition": limit, "typical": word.quotes[0], "asks": "?"}
    [(name, _)] = open_for(word, one | {"classes": [about]})
    assert name == word.word


def test_a_number_of_the_one_class_s_name_is_the_name_s_as_the_words_write_it():
    third = defined("Grade 3 kiln", "A GRADE-3 kiln: the average heat of its firings is over 900.")
    of_it = {"classes": [{"name": "GRADE-3 kiln", "condition": OVER_900}]}
    assert held(third, {"kind": "classes", **of_it}).rows_in[0].having.value == 900


@pytest.mark.parametrize("language", HOT)
def test_gathered_by_another_thing_of_the_same_rows_it_is_told_so(language):
    [fault] = read_as(HOT[language], kept(OVER_900.replace("kiln_id", "potter_id")))
    assert fault.code == "thing_unsaid"
    assert "firings.potter_id" in fault.said and "firings.kiln_id (" in fault.said


NEVER = {
    "en": defined("Unfired kiln", "A kiln never fired so far."),
    "ko": defined("미소성 가마", "지금까지 한 번도 소성하지 않은 가마."),
    "ja": defined("未焼成の窯", "これまで一度も焼成していない窯。"),
}


@pytest.mark.parametrize("language", NEVER)
@pytest.mark.parametrize("sql", ["= 0", "< 1", "<= 0"])
def test_never_is_a_thing_no_row_is_of_and_takes_no_number(language, sql):
    found = held(NEVER[language], kept(f"EACH(firings.kiln_id, COUNT(*)) {sql}"))
    [rows] = found.rows_in
    assert (rows.present, rows.having, rows.within) == (False, None, "question")
    assert counted(found) == 1  # k4


SIGNS = {
    "<": operator.lt,
    "<=": operator.le,
    "!=": operator.ne,
    ">=": operator.ge,
    ">": operator.gt,
    "=": operator.eq,
}


@pytest.mark.parametrize(
    ("said", "sign", "limit", "present", "having"),
    [
        ("fewer than 3 firings", "<", 3, False, (">=", 3)),
        ("no more than 2 firings", "<=", 2, False, (">", 2)),
        ("any number of firings but 1", "!=", 1, False, ("=", 1)),
        ("2 firings or more", ">=", 2, True, (">=", 2)),
        ("exactly 2 firings", "=", 2, True, ("=", 2)),
        ("at least one firing", ">=", 1, True, None),
        ("any firing at all", ">", 0, True, None),
    ],
)
def test_a_number_of_rows_so_of_none_is_so_of_a_thing_no_row_is_of(
    said, sign, limit, present, having
):
    d = defined("Tried kiln", f"A kiln of {said}.")
    found = held(d, kept(f"EACH(kilns.kiln_id, COUNT(firings.firing_id)) {sign} {limit}"))
    [rows] = found.rows_in
    assert (rows.present, rows.filters) == (present, [])
    assert (rows.having and (rows.having.op, rows.having.value)) == having
    assert rows.having is None or (rows.having.aggregation, rows.having.column) == ("count", None)
    number = {"k4": 0} | {k: len(rows) for k, rows in of_each(1).items()}
    assert counted(found) == sum(SIGNS[sign](n, limit) for n in number.values())


def test_two_limits_are_both_held_and_a_number_no_words_write_is_none():
    some = defined("Worn kiln", "A kiln fired from 2 to 3 times.")
    between = held(some, kept("EACH(firings.kiln_id, COUNT(*)) BETWEEN 2 AND 3"))
    assert [r.present for r in between.rows_in] == [True, False] and counted(between) == 2
    assert faults(some, kept("EACH(firings.kiln_id, COUNT(*)) BETWEEN 2 AND 4")) == [
        "number_invented",
        "number_unused",
    ]
    # A 1 that says no more than that there is one is no number; one that says more is.
    assert faults(some, kept("EACH(firings.kiln_id, COUNT(*)) > 1"))[0] == "number_invented"


def test_rows_that_hold_a_value_and_those_of_a_kind_are_the_ones_that_count():
    unread = defined("Unread kiln", "A kiln of which no heat was ever read.")
    found = held(unread, kept("EACH(firings.kiln_id, COUNT(firings.heat)) = 0"))
    [f] = found.rows_in[0].filters
    assert (f.column, f.op, found.rows_in[0].present) == ("heat", "is not null", False)
    fewer = ROWS | {"studio.firings": [r for r in ROWS["studio.firings"] if r[5] != 1000.0]}
    assert counted(found) == 1 and counted(found, fewer) == 2  # k4, and k2 of a heat not read
    glazed = defined("Glaze kiln", "A kiln that had more than 1 glaze firing.")
    wrote = "EACH(firings.kiln_id, COUNT(*) FILTER (WHERE firings.kind = 'glaze')) > 1"
    assert counted(held(glazed, kept(wrote))) == 1  # k1
    shared = defined("Shared kiln", "A kiln fired by more than 1 potter.")
    found = held(shared, kept("EACH(firings.kiln_id, COUNT(DISTINCT firings.potter_id)) > 1"))
    [rows] = found.rows_in
    assert rows.having is not None
    assert (rows.having.aggregation, rows.having.column) == ("count_distinct", "potter_id")
    assert counted(found) == 1  # k1
    lone = defined("Lone kiln", "A kiln fired by no potter known.")
    found = held(lone, kept("EACH(firings.kiln_id, COUNT(DISTINCT firings.potter_id)) = 0"))
    assert [(f.column, f.op) for f in found.rows_in[0].filters] == [("potter_id", "is not null")]
    assert (found.rows_in[0].present, found.rows_in[0].having) == (False, None)


# ---- whenever its rows are of -------------------------------------------------------------


@pytest.mark.parametrize(
    ("language", "said"),
    [("en", "never fired so far"), ("ko", "지금까지 한 번도"), ("ja", "これまで一度も")],
)
def test_words_that_have_every_row_count_whenever_it_is_of_are_quoted(language, said):
    wrote = "EACH(firings.kiln_id, COUNT(*), '{}') = 0"
    found = held(NEVER[language], kept(wrote.format(said)))
    assert found.rows_in[0].within == "ever"
    [fault] = read_as(NEVER[language], kept(wrote.format("in all its life")))
    assert fault.code == "misquoted" and "'in all its life'" in fault.said
    # Of a number of each thing, which days are meant is the question's.
    average = made("AVG(EACH(firings.kiln_id, SUM(firings.pots), 'so far'))")
    [fault] = read_as(defined("Mean pots", "The average pots of each kiln so far."), average)
    assert fault.code == "sql" and "the question's" in fault.said


# ---- which thing --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "code"),
    [
        ("firings.firing_id", "thing_of_one_row"),
        ("firings.heat", "thing_unknown"),
        ("firings.day", "thing_unknown"),
        ("kilns.volume", "thing_unknown"),
    ],
)
def test_the_rows_are_gathered_by_what_says_which_thing_they_are_of(key, code):
    assert faults(HOT["en"], kept(f"EACH({key}, AVG(firings.heat)) > 900")) == [code]
    assert faults(MEAN_HEAT["en"], made(f"AVG(EACH({key}, SUM(firings.heat)))")) == [code]
    # What else is wrong is told with it: it is written again once.
    both = kept(f"EACH({key}, AVG(firings.heat)) > 800")
    assert {*faults(HOT["en"], both)} == {code, "number_invented", "number_unused"}


def test_what_a_code_puts_together_is_no_row_of_a_table_and_is_not_kept_by_its_rows():
    warm = defined("Warm kind", "A kind of firing is warm when its average heat is over 900.")
    name = "EACH(firings.kind, AVG(firings.heat))"
    assert open_for(warm, kept(f"{name} > 900")) == [(name, "operation")]
    # A number over the kinds is one: the two of them.
    level = defined("Kind heat", "The average heat of each kind of firing, averaged.")
    each = [mean(r[5] for r in rows if r[5] is not None) for rows in of_each(4).values()]
    assert counted(held(level, made(f"AVG({name})"))) == pytest.approx(mean(each))


def test_the_rules_that_are_carried_out_name_the_thing_where_its_own_words_do_not():
    d = defined("High load", "More than 12 pots in all.")
    wrote = kept("EACH(firings.kiln_id, SUM(firings.pots)) > 12")
    assert faults(d, wrote) == ["thing_unsaid"]
    rule = Rule("The load is told of each kiln.")
    used, unused = (wrote | {"rules": [{"n": 1, "use": u}]} for u in ("computed", "unchanged"))
    assert counted(held(d, used, rule)) == 1  # k1 of 18
    # A rule that is not carried out says nothing of it; its own words go before a rule's.
    assert faults(d, unused, rule) == ["thing_unsaid"]
    own = defined("High load", "A potter of more than 12 pots in all.")
    assert faults(own, used, rule) == ["thing_unsaid"]


def test_the_word_itself_and_the_definitions_it_names_name_the_thing_too():
    average = made("AVG(EACH(firings.kiln_id, SUM(firings.pots)))")
    assert counted(held(defined("Mean kiln load", "The average of the pots."), average)) == 9
    assert faults(defined("Mean load", "The average of the pots."), average) == ["thing_unsaid"]
    # "The average load, by school": whose load it is stands in the load's own definition.
    load = defined("Load", "The pots a kiln fires in all.")
    mean_load = defined("Mean load", "The average Load of the potters of a school.")
    found = held_to_words(STUDIO, mean_load, [load], average)
    assert isinstance(found, ReadCalculation) and found.held
    # A limit's thing is named by its own words first: a high one is no kiln here.
    high = defined("High", "A potter of a Load over 12.")
    limit = kept("EACH(firings.kiln_id, SUM(firings.pots)) > 12")
    told = held_to_words(STUDIO, high, [load], limit)
    assert isinstance(told, list) and [f.code for f in told] == ["thing_unsaid"]


def called(name: str, language: str, label: str):
    """The studio, a concept of it called otherwise in one language."""
    form = {language: TextForm(label=label, origin="edited", basis="b")}
    concepts = [
        c.model_copy(update={"i18n": c.i18n | form}) if c.name == name else c
        for c in STUDIO.concepts
    ]
    return STUDIO.model_copy(update={"concepts": concepts})


@pytest.mark.parametrize(
    ("language", "label", "said", "unsaid"),
    [
        ("ko", "방", "열의 평균이 900을 넘는 방.", "그 방법으로 잰 열의 평균이 900을 넘는 것."),
        ("ja", "窯", "熱の平均が900を超える窯。", "窯業の熱の平均が900を超えるもの。"),
    ],
)
def test_a_name_of_one_letter_is_a_word_by_itself(language, label, said, unsaid):
    view = called("kiln", language, label)
    assert held(defined("A", said), kept(OVER_900), view=view).table == "studio.kilns"
    assert faults(defined("A", unsaid), kept(OVER_900), view=view) == ["thing_unsaid"]


def with_notes(of: str, *held_by: str):
    """The studio with notes of each kiln or potter, a row for each: its key is theirs, and its
    row is one of them too. `held_by`: the columns that hold it."""
    key = f"{of}_id"
    notes = table(
        f"studio.{of}_notes",
        [column(key, "string", "identifier"), column("note", "string", "attribute")],
        label=f"{of.capitalize()} notes",
        key_columns=[key],
        key_verified=True,
    )
    joins = []
    for child, _, its in (name.rpartition(".") for name in held_by):
        one = join(child, notes.id, (its, key))
        joins.append(one.model_copy(update={"id": f"{one.id}#{its}", "parent_unique": True}))
    binding = ConceptBinding(table=notes.id, columns=[key], identity=True)
    concepts = [
        c.model_copy(update={"bindings": [binding, *c.bindings]}) if c.name == of else c
        for c in STUDIO.concepts
    ]
    more = {"tables": [notes, *STUDIO.tables], "joins": [*joins, *STUDIO.joins]}
    return STUDIO.model_copy(update=more | {"concepts": concepts})


def test_of_several_tables_of_the_things_it_is_the_one_the_column_is_named_for():
    view = with_notes("kiln", "studio.firings.kiln_id")
    assert held(HOT["en"], kept(OVER_900), view=view).table == "studio.kilns"


def test_a_row_a_day_of_each_thing_is_gathered_by_its_key_but_for_the_day():
    """What the gauge of each kiln read, a row a day: the kiln is that table's own subject, and
    the rows of all its days are gathered by it, the kiln's row in the table of the kilns."""
    gauged = table(
        "studio.gauged",
        [
            column("day", "date", "time", partition_key=True),
            column("kiln_id", "string", "identifier"),
            column("gas", "double", "measure", label="Gas"),
        ],
        label="Gauged",
        key_columns=["day", "kiln_id"],
        key_verified=True,
        temporal_partition_keys=["day"],
        latest_partition={"day": "2026-05-06"},
    )
    read_off = join(gauged.id, KILNS.id, ("kiln_id", "kiln_id"))
    view = STUDIO.model_copy(
        update={
            "tables": [*STUDIO.tables, gauged],
            "joins": [*STUDIO.joins, read_off.model_copy(update={"parent_unique": True})],
        }
    )
    ever = "over all the days it was gauged"
    d = defined("Gassy kiln", f"A kiln whose gas comes to more than 5 {ever}.")
    found = held(d, kept(f"EACH(gauged.kiln_id, SUM(gauged.gas), '{ever}') > 5"), view=view)
    assert found.table == KILNS.id
    assert [(r.table, r.subject, r.within) for r in found.rows_in] == [
        (gauged.id, KILNS.id, "ever")
    ]
    days = [date(2026, 5, n) for n in (4, 5, 6)]
    rows = ROWS | {gauged.id: [*((day, "k1", 2.0) for day in days), (DAY, "k2", 5.0)]}
    assert counted(found, rows, view) == 1  # k1, in none of its days alone


def test_a_key_not_counted_to_be_one_is_no_row_s_own():
    loose = [t.model_copy(update={"key_verified": t.id != FIRINGS.id}) for t in STUDIO.tables]
    view = STUDIO.model_copy(update={"tables": loose})
    d = defined("Mean pots", "The average, over the firing ids, of the pots of each.")
    average = made("AVG(EACH(firings.firing_id, SUM(firings.pots)))")
    assert faults(d, average) == ["thing_of_one_row"]
    assert counted(held(d, average, view=view), view=view) == 77 / 7


@pytest.mark.parametrize(
    ("said", "sql", "found"),
    [
        # A leak is of a kiln, and of nothing else.
        ("More than 5 gas in all.", "SUM(leaks.gas)", 1),
        ("가스를 모두 더해 5를 넘는 것.", "SUM(leaks.gas)", 1),
        ("ガスの合計が5を超えるもの。", "SUM(leaks.gas)", 1),
        # The words name another way its rows can be put together: a kind of them, or of what
        # they are of.
        ("A side of more than 5 gas in all.", "SUM(leaks.gas)", None),
        ("A hall of more than 5 gas in all.", "SUM(leaks.gas)", None),
        # A column that says which rows count is none.
        (
            "More than 5 gas in all, on the side left.",
            "SUM(leaks.gas) FILTER (WHERE leaks.side = 'left')",
            0,
        ),
    ],
)
def test_rows_of_one_thing_alone_need_no_name_of_it(said, sql, found):
    d, wrote = defined("Leaky", said), kept(f"EACH(leaks.kiln_id, {sql}) > 5")
    if found is None:
        assert faults(d, wrote) == ["thing_unsaid"]
    else:
        assert counted(held(d, wrote)) == found


def test_a_word_that_ends_in_another_thing_is_not_what_is_kept():
    """A school is no potter, though the potters are kept right: which of a school's potters
    make it one is not said."""
    wrote = kept("EACH(firings.potter_id, SUM(firings.pots)) > 12")
    said = "When a potter fires more than 12 pots in all."
    for word in ("Busy school", "바쁜 학교", "忙しい学校"):
        [fault] = read_as(defined(word, said), wrote)
        assert fault.code == "thing_of_another" and repr(word) in fault.said
    for word in ("Busy potter", "Busy school potter", "바쁜 도예가", "忙しい陶芸家", "Busy"):
        assert counted(held(defined(word, said), wrote)) == 2, word  # p1 and p2
    # Nor is it one where the word only begins with the other.
    for word in ("School pride", "학교의 자랑", "学校の誇り"):
        assert counted(held(defined(word, said), wrote)) == 2, word
    # What has one of the things to be told by is told by it.
    assert held(defined("Busy firing", said), wrote).table == "studio.potters"


# ---- by which relation --------------------------------------------------------------------

GENEROUS = defined("Generous potter", "A potter whose loans come to more than 10 pots.")
LOANED = "EACH({}, SUM(loans.pots)) > 10"
MEAN_LOAN = "AVG(EACH({}, SUM(loans.pots)))"
OF_POTTERS = defined("Mean loan", "The average, over the potters, of the pots each loans in all.")
OF_GIVERS = defined("Mean giving", "The average, over the givers, of the pots each loans.")
KEYS = ("loans.giver_id", "loans.taker_id", "potters.potter_id")


def test_of_two_relations_the_words_tell_which_or_its_owner_is_asked():
    which = [("loans → potters", "which_join")]
    for key in KEYS:
        assert open_for(GENEROUS, kept(LOANED.format(key))) == which
        assert open_for(OF_POTTERS, made(MEAN_LOAN.format(key))) == which
    # Named by what the column alone is called, it is the one the words tell.
    assert counted(held(OF_GIVERS, made(MEAN_LOAN.format("loans.giver_id")))) == mean([12, 3])
    assert faults(OF_GIVERS, made(MEAN_LOAN.format("loans.taker_id"))) == ["thing_unsaid"]
    # The potters' own key is no more the givers' than the takers': whose it is, a column of the
    # loans says.
    [fault] = read_as(OF_GIVERS, made(MEAN_LOAN.format("potters.potter_id")))
    assert fault.code == "thing_unsaid" and "loans.giver_id (Giver)" in fault.said
    # Both named, neither is told from the other.
    both = defined("Mean loan", "The average pots of each potter, giver and taker.")
    assert open_for(both, made(MEAN_LOAN.format("loans.giver_id"))) == which
    # Nor is one of them where the potters are the rows of two tables.
    view = with_notes("potter", "studio.loans.giver_id", "studio.loans.taker_id")
    [(name, why)] = open_for(OF_POTTERS, made(MEAN_LOAN.format("loans.giver_id")), view=view)
    assert why == "which_join" and name.startswith("loans → potter")


def one_so_far():
    """Every loan so far is one a potter makes to themselves; then some are to another."""
    loans = [(f"l{i}", f"p{i % 30}", f"p{i % 30}", i % 7) for i in range(60)]
    rows = {
        "studio.potters": [(f"p{i}", "s1", "junior") for i in range(30)],
        "studio.schools": [("s1", "North")],
        "studio.loans": loans,
    }
    told = measured(STUDIO, rows)
    assert [(f.table, f.other_table) for f in told.same_rows] == [
        ("studio.loans", "studio.potters")
    ]
    rows |= {"studio.loans": loans + [(f"m{i}", "p0", "p9", 5) for i in range(60)]}
    parted = measured(told, rows)
    assert parted.same_rows == []
    return told, parted, rows


def refused(view, d: HeldDefinition) -> str:
    return (dc.unbound(view, d) or ("",))[0]


def test_relations_that_reached_one_row_so_far_are_one_until_they_part():
    told, parted, _ = one_so_far()
    kinds = [
        (GENEROUS, kept, LOANED, "rows_in.tie"),
        (OF_POTTERS, made, MEAN_LOAN, "path.ambiguous"),
    ]
    for d, wrote, sql, apart in kinds:
        one, *others = (held(d, wrote(sql.format(key)), view=told) for key in KEYS)
        # Written by any of them it is one reading, of the potter: no relation is named.
        assert all(dc.alike(told, one, other) for other in others)
        assert [refused(view, one) for view in (told, parted)] == ["", apart]
        assert all(refused(parted, other) == apart for other in others)
    assert one.over is not None and one.over.dimensions[0].table == "studio.potters"


def test_a_relation_the_words_tell_stands_once_another_parts_from_it():
    told, parted, rows = one_so_far()
    each: dict[str, int] = {}
    for _, giver, _, pots in rows["studio.loans"]:
        each[giver] = each.get(giver, 0) + pots
    by_name = held(OF_GIVERS, made(MEAN_LOAN.format("loans.giver_id")), view=told)
    # And one read through a relation by a name of its own, which the words are quoted for.
    giver = {"name": "giver", "table": "potters", "via": [GIVEN.id], "said": "over the givers"}
    wrote = made(MEAN_LOAN.format("giver.potter_id"), through=[giver])
    through = held(OF_GIVERS, wrote, view=told)
    for found in (by_name, through):
        assert refused(parted, found) == ""
        assert counted(found, rows, parted) == pytest.approx(mean(each.values()))
    assert dc.alike(told, by_name, through)
    # Told by none, it is the potter whoever it was: one reading with it while they are one.
    untold = held(OF_POTTERS, made(MEAN_LOAN.format("potters.potter_id")), view=told)
    assert dc.alike(told, untold, through) and refused(parted, untold) == "path.ambiguous"
    takers = defined("Mean taking", "The average, over the takers, of the pots each takes.")
    other = held(takers, made(MEAN_LOAN.format("loans.taker_id")), view=told)
    assert not dc.alike(told, other, by_name) and not dc.alike(told, through, other)


# ---- what stands beside -------------------------------------------------------------------


def test_beside_the_limits_a_condition_is_of_the_thing_s_own_row():
    d = defined("Hot east kiln", "A kiln of the hall east of an average heat over 900.")
    found = held(d, kept(f"{OVER_900} AND kilns.hall = 'east'"))
    assert found.condition is not None and counted(found) == 1  # k1
    north = defined("Busy North potter", "A potter of a school in North of more than 1 firing.")
    found = held(north, kept("EACH(firings.potter_id, COUNT(*)) > 1 AND schools.town = 'North'"))
    assert (found.table, counted(found)) == ("studio.potters", 2)  # p1 and p2
    # Of the many rows, one that is so, or all of them: which is meant is asked.
    glaze = defined("Hot glaze kiln", "A kiln of an average heat over 900 and of the kind glaze.")
    [fault] = read_as(glaze, kept(f"{OVER_900} AND firings.kind = 'glaze'"))
    assert fault.code == "thing_of_many_rows" and "firings.kind" in fault.said
    left = defined("Hot left kiln", "A kiln of an average heat over 900, leaking on the side left.")
    [fault] = read_as(left, kept(f"{OVER_900} AND leaks.side = 'left'"))
    assert fault.code == "thing_of_many_rows" and "leaks.side" in fault.said


def test_limits_on_the_rows_of_two_tables_are_of_one_thing():
    d = defined("Poor kiln", "A kiln of more than 1 firing that leaks more than 6 gas in all.")
    fired, leaked = "EACH(firings.kiln_id, COUNT(*)) > 1", "EACH(leaks.kiln_id, SUM(leaks.gas)) > 6"
    wrote = kept(f"{fired} AND {leaked}")
    found = held(d, wrote)
    assert [r.table for r in found.rows_in] == ["studio.firings", "studio.leaks"]
    assert counted(found) == 1  # k1 of 3 firings and 7 gas; k2 leaks 5
    read = d.model_copy(update={"calculation": read_as(d, wrote)})
    assert tables_read(read) == {"studio.kilns", "studio.firings", "studio.leaks"}
    both = defined("Poor kiln", "A kiln, or a potter, of more than 1 firing and of over 20 pots.")
    of_potters = "EACH(firings.potter_id, SUM(firings.pots))"
    assert open_for(both, kept(f"{fired} AND {of_potters} > 20")) == [(of_potters, "operation")]


# ---- a number made of each thing's own ----------------------------------------------------

MEAN_HEAT = {
    "en": defined("Mean kiln heat", "The average heat of each kiln, averaged over the kilns."),
    "ko": defined("가마 평균 열", "가마마다 평균 열을 구해 다시 평균한 값."),
    "ja": defined("窯の平均熱", "窯ごとの平均の熱を、窯の全体で平均した値。"),
}
OF_EACH_KILN = "AVG(EACH(firings.kiln_id, AVG(firings.heat)))"


@pytest.mark.parametrize("language", MEAN_HEAT)
def test_a_number_made_of_each_thing_s_own_is_read_over_a_query_of_each(language):
    found = held(MEAN_HEAT[language], made(OF_EACH_KILN))
    assert (found.kind, found.table) == ("measures", "studio.firings") and found.over is not None
    [key] = found.over.dimensions
    assert (key.table, key.column, key.label) == ("studio.firings", "kiln_id", "Kiln")
    assert [(f.column, f.op) for f in found.over.filters] == [("kiln_id", "is not null")]
    assert counted(found) == pytest.approx(mean(mean(h) for h in HEATS.values()))
    assert counted(found) != pytest.approx(mean(h for each in HEATS.values() for h in each))
    by_potter = made(OF_EACH_KILN.replace("kiln_id", "potter_id"))
    assert faults(MEAN_HEAT[language], by_potter) == ["thing_unsaid"]


POTS = "EACH(firings.kiln_id, SUM(firings.pots))"


@pytest.mark.parametrize(
    ("said", "sql", "number"),
    [
        ("The most firings a kiln has.", ["MAX(EACH(kilns.kiln_id, COUNT(firings.*)))"], 3),
        (
            "How many more pots the kiln of most fires than the kiln of fewest.",
            [f"MAX({POTS})", f"MIN({POTS})", '"n0" - "n1"'],
            18 - 4,
        ),
        ("The median, over the kilns, of the pots of each.", [f"MEDIAN({POTS})"], 5),
        (
            "The average, over the kilns, of the glaze pots of each.",
            [f"AVG({POTS[:-1]} FILTER (WHERE firings.kind = 'glaze')))"],
            mean([12, 5]),
        ),
        (
            "The average, over the kilns, of the pots a firing of each takes.",
            ["AVG(EACH(firings.kiln_id, SUM(firings.pots) / COUNT(*)))"],
            mean([18 / 3, 4 / 2, 5 / 1]),
        ),
        ("The average pots of each hall.", ["AVG(EACH(kilns.hall, SUM(firings.pots)))"], 13.5),
        (
            "The average firings of the kilns that were fired.",
            ["AVG(EACH(firings.kiln_id, COUNT(*)))"],
            mean([3, 2, 1]),
        ),
        (
            "The average, over the schools, of the pots its potters fire.",
            ["AVG(EACH(potters.school_id, SUM(firings.pots)))"],
            mean([10 + 2 + 6 + 1 + 3 + 50, 5]),
        ),
    ],
)
def test_the_numbers_of_each_are_aggregated_as_the_words_say(said, sql, number):
    assert counted(held(defined("Load", said), made(*sql))) == pytest.approx(number)


def test_how_far_apart_the_numbers_of_each_lie_is_held_to_the_words_for_its_divisor():
    """The deviation of the kilns' own averages, and the average of each kiln's own variance."""
    by_n = "divided by how many there are"
    among = defined("Kiln gap", f"The variance of the average heats of the kilns, {by_n}.")
    within = defined("Unevenness", f"The variance of the heats of a kiln, {by_n}, on average.")
    sql = "VAR_POP(EACH(firings.kiln_id, AVG(firings.heat)))"
    found = held(among, made(sql, divisor_said=by_n))
    assert counted(found) == pytest.approx(pvariance([mean(h) for h in HEATS.values()]))
    sql = "AVG(EACH(firings.kiln_id, VAR_POP(firings.heat)))"
    found = held(within, made(sql, divisor_said=by_n))
    assert counted(found) == pytest.approx(mean(pvariance(h) for h in HEATS.values()))
    assert faults(within, made(sql)) == ["divisor"]
    squares = "AVG(firings.heat * firings.heat) - AVG(firings.heat) * AVG(firings.heat)"
    assert faults(within, made(f"AVG(EACH(firings.kiln_id, {squares}))")) == ["rounding"]
    # One made of the numbers of each is told as any is.
    of_each_ = "EACH(firings.kiln_id, AVG(firings.heat))"
    squares = f"AVG({of_each_}) * AVG({of_each_})"
    assert faults(among, made(f"AVG({of_each_} * {of_each_}) - {squares}")) == ["rounding"]
    shares = f"AVG({of_each_} / EACH(firings.kiln_id, SUM(firings.pots)))"
    held(defined("Heat a pot", "The heats of a kiln by its pots, on average."), made(shares))


def test_the_things_no_row_is_of_are_not_left_out_of_an_average_unsaid():
    """By their own key every kiln has a number of firings, k4 its 0, and the query of each has
    none of k4."""
    d = defined("Mean firings", "The average number of firings of the kilns.")
    name = "EACH(kilns.kiln_id, COUNT(firings.*))"
    for sql in (f"AVG({name})", f"MIN({name})", f"MEDIAN({name})"):
        assert open_for(d, made(sql)) == [(name, "operation")]
    # Of no rows there is no heat, and the most and the total are the same with a 0 more.
    found = held(MEAN_HEAT["en"], made(OF_EACH_KILN.replace("firings.kiln_id", "kilns.kiln_id")))
    assert counted(found) == pytest.approx(mean(mean(h) for h in HEATS.values()))
    total = held(defined("Firings", "The firings of the kilns."), made(f"SUM({name})"))
    assert counted(total) == 6
    # Of several numbers of each it is the one aggregated that is asked of.
    two = f"AVG({POTS.replace('firings.kiln_id', 'kilns.kiln_id')})"
    d = defined("Pots a firing", "The average pots of the kilns by the most firings of one.")
    assert counted(held(d, made(two, f"MAX({name})", '"n0" / "n1"'))) == pytest.approx(9 / 3)


def test_a_figure_of_the_rows_beside_the_numbers_of_each_is_not_held():
    d = defined("Kiln share", "The average heat of each kiln over the average heat of a firing.")
    wrote = made(OF_EACH_KILN, "AVG(firings.heat)", '"n0" / "n1"')
    assert [why for _, why in open_for(d, wrote)] == ["operation"]
    # Nor is a number of each where one row's is asked for.
    one = {"kind": "figure", "figure": "EACH(firings.kiln_id, AVG(firings.heat))"}
    assert [why for _, why in open_for(d, one)] == ["operation"]


# ---- two readings -------------------------------------------------------------------------

FIRED = "EACH(firings.kiln_id, COUNT(*))"
GLAZED = "EACH(firings.kiln_id, COUNT(*) FILTER (WHERE firings.kind = 'glaze'))"
GAS = "EACH(leaks.kiln_id, SUM(leaks.gas)) > 2"


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (f"{FIRED} > 2", "EACH(kilns.kiln_id, COUNT(firings.*)) >= 3", True),
        (f"{FIRED} < 3", f"{FIRED} <= 2", True),
        (f"{FIRED} > 2", f"{FIRED} >= 2", False),
        (f"{FIRED} > 2", f"{FIRED} < 3", False),
        (f"{POTS} > 2", f"{POTS} >= 3", False),
        (f"{POTS} > 2", f"{POTS.replace('SUM', 'AVG')} > 2", False),
        (f"{GLAZED} > 2", f"{GLAZED.replace('glaze', 'bisque')} > 2", False),
        (f"{GLAZED} > 2", f"{FIRED} > 2", False),
        (f"{FIRED} > 2 AND kilns.hall = 'east'", f"{FIRED} > 2", False),
        (
            f"{FIRED} > 2 AND kilns.hall = 'east'",
            "kilns.hall IN ('east') AND EACH(kilns.kiln_id, COUNT(firings.firing_id)) >= 3",
            True,
        ),
        (f"{FIRED} > 2 AND {GAS}", f"{GAS} AND {FIRED} > 2", True),
        (f"{FIRED} > 2 AND {GAS}", f"{FIRED} > 2", False),
    ],
)
def test_two_conditions_are_one_reading_where_they_keep_the_same_things(one, other, same):
    said = "A kiln of the hall east by its firings of the kind glaze or bisque, its pots and gas."
    d = defined("Tried kiln", said, "It takes 2 or 3 of them.")
    whole = {"left_out": [{"quote": "It takes 2 or 3 of them.", "why": "note"}]}
    a, b = (held(d, kept(sql, **whole)) for sql in (one, other))
    assert dc.alike(STUDIO, a, b) is dc.alike(STUDIO, b, a) is same


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (OF_EACH_KILN, OF_EACH_KILN.replace("firings.kiln_id", "kilns.kiln_id"), True),
        (OF_EACH_KILN, "AVG(firings.heat)", False),
        (OF_EACH_KILN, "AVG(EACH(firings.kiln_id, SUM(firings.heat)))", False),
        (OF_EACH_KILN, "AVG(EACH(firings.kiln_id, SUM(firings.heat) / COUNT(firings.heat)))", True),
        (OF_EACH_KILN, OF_EACH_KILN.replace("kiln_id", "potter_id"), False),
        (OF_EACH_KILN, OF_EACH_KILN.replace("kiln_id", "kind"), False),
        (OF_EACH_KILN, "MAX(EACH(firings.kiln_id, AVG(firings.heat)))", False),
        (f"MAX({FIRED})", "MAX(EACH(firings.kiln_id, COUNT(DISTINCT firings.firing_id)))", True),
        (
            "SUM(EACH(firings.kiln_id, SUM(firings.pots)))",
            "SUM(EACH(firings.kiln_id, SUM(firings.pots) FILTER (WHERE firings.kind = 'glaze')))",
            False,
        ),
        # What is not computed here (a median) is compared as it is written.
        (f"MEDIAN({POTS})", f"MEDIAN({POTS.replace('firings.kiln_id', 'kilns.kiln_id')})", True),
        (f"MEDIAN({POTS})", f"MEDIAN({POTS.replace('pots', 'heat')})", False),
        (f"MEDIAN({POTS})", f"AVG({POTS})", False),
    ],
)
def test_two_numbers_of_each_are_one_where_they_compute_one(one, other, same):
    said = "Of each kiln and potter, the heat and the pots of its firings of the kind glaze."
    a, b = (held(defined("Load", said), made(sql)) for sql in (one, other))
    assert dc.alike(STUDIO, a, b) is dc.alike(STUDIO, b, a) is same


class Writes:
    """A model that writes one record after another."""

    def __init__(self, *records: dict):
        self.records = list(records)

    def converse(self, **request):
        call = {"toolUseId": "t", "name": dc.TOOL, "input": answered(request, self.records.pop(0))}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "stopReason": "tool_use",
        }


def test_of_two_readings_alike_the_one_that_leaves_the_days_to_the_question_is_held():
    d = NEVER["en"]
    quoted = kept("EACH(firings.kiln_id, COUNT(*), 'never fired so far') = 0")
    plain = kept("EACH(firings.kiln_id, COUNT(*)) = 0")
    for records, within in (
        ((quoted, plain), "question"),
        ((plain, quoted), "question"),
        ((quoted, quoted), "ever"),
    ):
        found = dc.read(Writes(*records), "m", STUDIO, d, [d], "the catalog")
        assert found.held is not None and found.held["rows_in"][0]["within"] == within


def test_a_number_of_each_thing_is_not_taken_of_one_row_by_another_word():
    level = MEAN_HEAT["en"]
    level = level.model_copy(update={"calculation": read_as(level, made(OF_EACH_KILN))})
    warm = defined("Warm firing", "A firing of a Mean kiln heat over 900.")
    of_one = held_to_words(STUDIO, warm, [level], kept("firings.heat > 900"))
    assert isinstance(of_one, ReadCalculation) and of_one.held
    assert dc.takes_otherwise(STUDIO, of_one, level.calculation)
    warm = warm.model_copy(update={"calculation": of_one})
    assert dc.as_read(STUDIO, warm, [warm, level]) is None


def test_what_is_held_is_kept_as_json_and_read_back_as_it_was():
    for d, wrote in ((HOT["en"], kept(OVER_900)), (MEAN_HEAT["en"], made(OF_EACH_KILN))):
        found = read_as(d, wrote)
        assert isinstance(found, ReadCalculation)
        stored = json.loads(json.dumps(found.model_dump(mode="json")))
        again = d.model_copy(update={"calculation": ReadCalculation.model_validate(stored)})
        assert dc.as_read(STUDIO, again, [again]) == HeldDefinition.model_validate(found.held)
