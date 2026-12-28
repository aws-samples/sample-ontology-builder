"""Which of several relations between two tables a document's words mean: told by the name of the
column it goes by, or by the word that name has where the other's has another ("the jars a potter
decorated": the decorating potter, not the shaping one). What each thing's rows come to is then of
the rows that are of it by that relation (core.query.document_things), and what is read of another
table through several relations, each quoted for, is of the row they start from. In the three
languages; every number counted by hand. Synthetic data."""

import pytest
from figure_sql import held_to_words
from test_calculation_things import concept, defined, kept, made
from test_query_semantics import column, join, run, snapshot, table
from test_same_rows import measured

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import TextForm
from core.query import document_calculation as dc
from core.query.document_things import told_by_name
from core.query.held import HeldDefinition

JARS, POTTERS = "studio.jars", "studio.potters"


def named(name: str, en: str, ko: str, ja: str):
    """A column by what it is called in the three languages."""
    forms = {"ko": ko, "ja": ja}
    i18n = {k: TextForm(label=v, origin="edited", basis="b") for k, v in forms.items()}
    return column(name, "string", "identifier", label=en).model_copy(update={"i18n": i18n})


SHAPED = join(JARS, POTTERS, ("shaped_by", "potter_id"))
DECORATED = join(JARS, POTTERS, ("decorated_by", "potter_id")).model_copy(
    update={"id": "the potter who decorated it"}
)
STUDIO = snapshot(
    [
        table(
            JARS,
            [
                column("jar_id", "string", "identifier"),
                named("shaped_by", "Shaping potter", "빚은 도예가", "形作った陶工"),
                named("decorated_by", "Decorating potter", "칠한 도예가", "絵付けした陶工"),
                column("litres", "double", "measure", label="Litres"),
            ],
            label="Jars",
            key_columns=["jar_id"],
            key_verified=True,
        ),
        table(
            POTTERS,
            [
                column("potter_id", "string", "identifier"),
                column("rank", "string", "code", values=["junior", "senior"], label="Rank"),
            ],
            role="dimension",
            label="Potters",
            key_columns=["potter_id"],
            key_verified=True,
        ),
    ],
    [j.model_copy(update={"parent_unique": True, "coverage": 1.0}) for j in (SHAPED, DECORATED)],
).model_copy(
    update={
        "concepts": [
            concept(
                "Potter",
                "도예가",
                "陶工",
                f"{POTTERS}.potter_id",
                f"{JARS}.shaped_by",
                f"{JARS}.decorated_by",
            )
        ]
    }
)
ROWS = {
    POTTERS: [("p1", "junior"), ("p2", "senior"), ("p3", "senior"), ("p4", "junior")],
    JARS: [
        ("j1", "p1", "p2", 10.0),
        ("j2", "p1", "p2", 6.0),
        ("j3", "p2", "p2", 4.0),
        ("j4", "p2", "p1", 25.0),
        ("j5", "p3", None, 9.0),
        ("j6", None, "p3", 3.0),
        ("j7", "p1", "p4", 2.0),
    ],
}
WHICH = [("jars → potters", "which_join")]


def held(d: DocumentDefinition, wrote: dict, view=STUDIO) -> HeldDefinition:
    found = held_to_words(view, d, [], wrote)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def open_for(d: DocumentDefinition, wrote: dict, view=STUDIO) -> list[tuple]:
    found = held_to_words(view, d, [], wrote)
    assert isinstance(found, ReadCalculation), found
    assert (found.held, found.why) == (None, "open")
    return [(x.name, x.why) for x in found.lacks]


def comes_to(d: HeldDefinition, rows=ROWS, view=STUDIO):
    [row] = run(view, dc.alone(d), rows)
    return row[-1]


def by_way(name: str, way, said: str) -> dict:
    """Potters read through one relation, with the words quoted for it."""
    return {"name": name, "table": "potters", "via": [way.id], "said": said}


# ---- what each thing's rows come to -------------------------------------------------------

STEADY = {
    "en": defined("Steady hand", "A potter's hand is steady once 3 jars or more are decorated."),
    "ko": defined("고른 손", "칠한 항아리가 3개 이상인 도예가를 고른 손이라고 한다."),
    "ja": defined("確かな手", "絵付けした壺が3つ以上ある陶工を確かな手とする。"),
}
MANY = "EACH({}, COUNT(jars.*)) >= 3"


@pytest.mark.parametrize("language", STEADY)
def test_the_relation_is_told_by_the_word_its_name_has_and_the_other_s_has_not(language):
    found = held(STEADY[language], kept(MANY.format("jars.decorated_by")))
    [rows] = found.rows_in
    assert (rows.table, rows.subject, found.table) == (JARS, POTTERS, POTTERS)
    assert rows.having is not None and rows.having.by is not None
    assert (rows.having.by.table, rows.having.by.column) == (JARS, "decorated_by")
    assert comes_to(found) == 1  # p2, who shaped one
    # By the other it is not what the words say, and by the potter's own key it is not said which.
    for other in ("jars.shaped_by", "potters.potter_id"):
        assert open_for(STEADY[language], kept(MANY.format(other))) == WHICH


@pytest.mark.parametrize("language", STEADY)
def test_read_through_the_relation_by_a_name_of_its_own_it_is_the_same(language):
    d = STEADY[language]
    decorator = by_way("decorator", DECORATED, d.quotes[0])
    wrote = kept(MANY.format("decorator.potter_id"), through=[decorator])
    assert held(d, wrote) == held(d, kept(MANY.format("jars.decorated_by")))
    shaper = by_way("shaper", SHAPED, d.quotes[0])
    assert open_for(d, kept(MANY.format("shaper.potter_id"), through=[shaper])) == WHICH


@pytest.mark.parametrize(
    "said",
    [
        "A potter has a steady hand with 3 jars or more.",
        "A potter has a steady hand when the jars shaped or decorated are 3 or more.",
        "A potter has a steady hand when the decor of 3 jars or more is good.",
    ],
)
def test_told_by_no_word_or_by_both_it_is_its_owner_s_to_say(said):
    d = defined("Steady hand", said)
    for key in ("jars.decorated_by", "jars.shaped_by"):
        assert open_for(d, kept(MANY.format(key))) == WHICH


def test_that_there_is_any_row_or_none_is_of_the_relation_the_words_tell():
    never = defined("Plain hand", "A potter with a plain hand has decorated no jar so far.")
    found = held(never, kept("EACH(jars.decorated_by, COUNT(jars.*)) = 0"))
    assert (found.rows_in[0].present, comes_to(found)) == (False, 0)
    ever = defined("Bright hand", "A potter with a bright hand has shaped a jar.")
    assert comes_to(held(ever, kept("EACH(jars.shaped_by, COUNT(jars.*)) > 0"))) == 3
    assert comes_to(held(never, kept("EACH(jars.decorated_by, SUM(jars.litres)) IS NULL"))) == 0
    either = defined("Any hand", "A potter with any hand decorated 3 jars or more, or is senior.")
    of_two = kept(f"{MANY.format('jars.decorated_by')} OR potters.rank = 'senior'")
    assert comes_to(held(either, of_two)) == 2  # p2 and p3


def test_a_number_made_of_each_is_told_so_too():
    mean = "AVG(EACH({}, SUM(jars.litres)))"
    d = defined("Mean decoration", "The average, over the potters, of the litres each decorated.")
    # p2 20, p1 25, p3 3, p4 2; and of who shaped them p1 18, p2 29, p3 9.
    assert comes_to(held(d, made(mean.format("jars.decorated_by")))) == 12.5
    assert open_for(d, made(mean.format("jars.shaped_by"))) == WHICH
    decorator = by_way("decorator", DECORATED, "each decorated")
    wrote = made(mean.format("decorator.potter_id"), through=[decorator])
    assert comes_to(held(d, wrote)) == 12.5
    untold = made(mean.format("decorator.potter_id"), through=[decorator | {"said": "the potters"}])
    assert open_for(d, untold) == WHICH


def test_two_readings_are_one_by_one_relation_and_two_by_two():
    d = defined("Both hands", "A potter shaped or decorated 3 jars or more.")
    of_two = f"{MANY.format('jars.shaped_by')} OR {MANY.format('jars.decorated_by')}"
    assert open_for(d, kept(of_two)) == WHICH
    decorated = held(STEADY["en"], kept(MANY.format("jars.decorated_by")))
    shaped = defined("Steady hand", "A potter's hand is steady once 3 jars or more are shaped.")
    other = held(shaped, kept(MANY.format("jars.shaped_by")))
    assert not dc.alike(STUDIO, decorated, other)
    again = held(STEADY["en"], kept("EACH(jars.decorated_by, COUNT(DISTINCT jars.jar_id)) >= 3"))
    assert dc.alike(STUDIO, decorated, again)


def test_while_the_relations_are_one_a_reading_that_names_none_is_the_same():
    """Every jar so far was decorated by who shaped it; then some are not."""
    potters = [(f"p{i}", "junior") for i in range(30)]
    jars = [(f"j{i}", f"p{i % 30}", f"p{i % 30}", 1.0) for i in range(60)]
    told = measured(STUDIO, {POTTERS: potters, JARS: jars})
    assert told.same_rows
    parted = measured(told, {POTTERS: potters, JARS: jars + [("x", "p1", "p2", 1.0)] * 40})
    assert not parted.same_rows
    by_name = held(STEADY["en"], kept(MANY.format("jars.decorated_by")), told)
    untold = held(STEADY["en"], kept(MANY.format("potters.potter_id")), told)
    assert dc.alike(told, by_name, untold) and dc.alike(told, untold, by_name)
    # Once they part, the one that is told stands.
    assert dc.unbound(parted, by_name) is None
    assert (dc.unbound(parted, untold) or ("",))[0] == "rows_in.tie"


# ---- what is read of another table --------------------------------------------------------

BOTH_JUNIOR = {
    "en": (
        defined("Green jar", "Neither who shaped the jar nor who decorated it is senior."),
        ("who shaped the jar", "who decorated it"),
    ),
    "ko": (
        defined("풋항아리", "빚은 사람도 칠한 사람도 senior가 아닌 항아리."),
        ("빚은 사람도", "칠한 사람도"),
    ),
    "ja": (
        defined("若い壺", "形作った者も絵付けした者もseniorでない壺。"),
        ("形作った者も", "絵付けした者も"),
    ),
}


@pytest.mark.parametrize("language", BOTH_JUNIOR)
def test_what_is_read_through_two_relations_is_of_the_row_they_start_from(language):
    d, (shaping, decorating) = BOTH_JUNIOR[language]
    sql = "shaper.rank <> 'senior' AND decorator.rank <> 'senior'"
    ways = [by_way("shaper", SHAPED, shaping), by_way("decorator", DECORATED, decorating)]
    found = held(d, kept(sql, through=ways))
    assert (found.table, comes_to(found)) == (JARS, 1)  # j7
    # Each has to be told by the words quoted for it.
    for said in ((decorating, shaping), (shaping, shaping), (d.quotes[0], decorating)):
        wrong = [w | {"said": s} for w, s in zip(ways, said, strict=True)]
        assert open_for(d, kept(sql, through=wrong)) == WHICH, said


def test_what_is_read_through_one_of_two_relations_is_told_by_its_words():
    d = defined("Senior jar", "A senior jar is one decorated by a potter who is senior.")
    way = by_way("decorator", DECORATED, "decorated by a potter")
    found = held(d, kept("decorator.rank = 'senior'", through=[way]))
    assert (found.table, comes_to(found)) == (JARS, 4)  # j1, j2, j3 and j6
    for said in ("by a potter", ""):
        untold = kept("decorator.rank = 'senior'", through=[way | {"said": said}])
        assert open_for(d, untold) == WHICH
    # Beside a column of the jars themselves, of those too.
    small = defined("Fine jar", "A jar under 5 litres decorated by a potter who is senior.")
    sql = "jars.litres < 5 AND decorator.rank = 'senior'"
    assert comes_to(held(small, kept(sql, through=[way]))) == 2  # j3 and j6


def test_a_column_is_told_from_others_by_words_of_one_place_in_their_names():
    def told(words: str, column_: str = "decorated_by", other: str = "shaped_by", view=STUDIO):
        return told_by_name(view, JARS, column_, [other], [words])

    for words in ("the decorated ones", "a decoration", "who decorates", "칠한 것", "絵付けした壺"):
        assert told(words) and not told(words, "shaped_by", "decorated_by"), words
    # Said together, said neither, or begun alike by chance.
    for words in ("decorated and shaped", "빚은 것과 칠한 것", "the jars", "a decade", "decor"):
        assert not told(words) and not told(words, "shaped_by", "decorated_by"), words
    # Of names that differ in more than a word nothing is known, nor by a letter or a number.
    [jars, potters] = STUDIO.tables
    for ours, theirs, words in (
        ("Potter A", "Potter B", "A jar"),
        ("Hand 1", "Hand 2", "1 jar"),
        ("Final potter", "Hand", "a final jar"),
    ):
        labels = {"decorated_by": ours, "shaped_by": theirs}
        columns = [
            c.model_copy(update={"label": labels.get(c.name, c.label), "i18n": {}})
            for c in jars.columns
        ]
        renamed = jars.model_copy(update={"columns": columns})
        view = STUDIO.model_copy(update={"tables": [renamed, potters]})
        assert not told(words, view=view) and told(f"{ours}: {words}", view=view)
