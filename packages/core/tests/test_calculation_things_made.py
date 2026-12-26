"""A definition that keeps things by a number no one aggregate of a column gives (core.query.
document_things): the average of two columns added up, the share of a thing's rows, a formula of
several figures; and things their rows say nothing of, told by the row each belongs to. What is held
keeps the things the SQL as it was written keeps where the engine runs it. Synthetic tables, in
the three languages."""

from datetime import date
from itertools import product
from statistics import mean, pvariance

import pytest
from test_calculation_things import (
    CONCEPTS,
    FIRINGS,
    JOINS,
    OVER_900,
    ROWS,
    STUDIO,
    counted,
    defined,
    faults,
    held,
    kept,
    made,
    of_each,
    one_so_far,
    open_for,
    read_as,
    refused,
)
from test_query_semantics import _ran, column, compiled, join, loaded, table
from test_written_sql import PLANT as CHECKED
from test_written_sql import ROWS as OF_CHECKS

from core.knowledge.document_definitions import within_view
from core.knowledge.model import TextForm
from core.query import document_calculation as dc
from core.query.document_things import _rows_in
from core.query.spec import Dimension, Measure, QuerySpec
from core.query.written_sql import NotComputed, NotRead, Reader

HARSH = {
    "en": defined(
        "Harsh kiln", "A kiln is harsh when heat and pots add up to over 905 on average."
    ),
    "ko": defined("가혹한 가마", "열과 기물 수를 더한 값의 평균이 905를 넘는 가마를 말한다."),
    "ja": defined("過酷な窯", "熱と器の数を足した値の平均が905を超える窯を過酷な窯とする。"),
}
OVER_905 = "EACH(firings.kiln_id, AVG(firings.heat + firings.pots)) > 905"
KINDS = ("glaze", "bisque")


@pytest.mark.parametrize("language", HARSH)
def test_a_thing_is_told_by_a_number_computed_on_each_of_its_rows(language):
    found = held(HARSH[language], kept(OVER_905))
    assert (found.kind, found.table, found.condition) == ("condition", "studio.kilns", None)
    [rows] = found.rows_in
    assert (rows.table, rows.subject, rows.filters) == ("studio.firings", "studio.kilns", [])
    assert rows.having is not None and rows.having.aggregation == "made"
    [figure] = rows.having.figures
    assert (figure.aggregation, rows.having.by, rows.having.formula) == ("avg", None, None)
    sums = {k: [r[5] + r[6] for r in rows if r[5] is not None] for k, rows in of_each(1).items()}
    assert counted(found) == sum(mean(s) > 905 for s in sums.values()) == 2
    # By the kiln's own key it is the same, and by who fired it another thing than the words'.
    assert (
        held(HARSH[language], kept(OVER_905.replace("firings.kiln_id", "kilns.kiln_id"))) == found
    )
    assert faults(HARSH[language], kept(OVER_905.replace("kiln_id", "potter_id"))) == [
        "thing_unsaid"
    ]


GLAZED = {
    "en": defined("Glaze kiln", "A kiln of whose firings 50% or more are of the kind glaze."),
    "ko": defined("유약 가마", "소성 가운데 glaze 종류의 비율이 50% 이상인 가마."),
    "ja": defined("釉薬の窯", "焼成のうち種類がglazeのものの割合が50%以上の窯。"),
}
SHARE = (
    "EACH(firings.kiln_id, COUNT(*) FILTER (WHERE firings.kind = 'glaze') * 1.0 / COUNT(*)) >= 0.5"
)


@pytest.mark.parametrize("language", GLAZED)
def test_a_thing_is_told_by_the_share_of_its_rows(language):
    found = held(GLAZED[language], kept(SHARE))
    [rows] = found.rows_in
    # Not every one of its figures counts the glaze firings: they are none of the kiln's rows.
    assert (rows.filters, rows.present) == ([], True)
    assert rows.having is not None and [f.aggregation for f in rows.having.figures] == ["count"] * 2
    assert [len(f.filters) for f in rows.having.figures] == [1, 0]
    assert counted(found) == 2  # k1 of 2 in 3, and k3
    # Under a half is k2, of none in 2; k4 was never fired and has no share.
    fewer = held(GLAZED[language], kept(SHARE.replace(">=", "<")))
    assert counted(fewer) == 1


GLOSSY = {
    "en": defined("Glossy kiln", "A kiln of more glaze firings than bisque ones."),
    "ko": defined("광택 가마", "glaze 소성이 bisque 소성보다 많은 가마."),
    "ja": defined("艶の窯", "glazeの焼成がbisqueの焼成より多い窯。"),
}


@pytest.mark.parametrize("language", GLOSSY)
def test_a_thing_is_told_by_one_number_of_its_rows_against_another(language):
    """Written as two numbers of it, or as one made of them: it is one reading."""
    glaze, bisque = (f"COUNT(firings.*) FILTER (WHERE firings.kind = '{k}')" for k in KINDS)
    of_each_ = "EACH(firings.kiln_id, {})".format
    two = held(GLOSSY[language], kept(f"{of_each_(glaze)} > {of_each_(bisque)}"))
    assert dc.alike(
        STUDIO, two, held(GLOSSY[language], kept(f"{of_each_(f'{glaze} - {bisque}')} > 0"))
    )
    kinds = {k: [r[4] for r in rows] for k, rows in of_each(1).items()}
    assert counted(two) == sum(x.count("glaze") > x.count("bisque") for x in kinds.values()) == 2
    # A kiln of no firing has as many of the one as of the other: none.
    no_more = held(GLOSSY[language], kept(f"{of_each_(glaze)} <= {of_each_(bisque)}"))
    assert counted(no_more) == len(ROWS["studio.kilns"]) - 2
    # One day against another is no number a limit is of.
    late = f"{of_each_('MAX(firings.day)')} > {of_each_('MIN(firings.day)')}"
    assert faults(GLOSSY[language], kept(late)) == ["rows_in.having_number"]


BUSY = {
    "en": defined("Busy school", "A school whose potters fire more than 20 pots in all."),
    "ko": defined("바쁜 학교", "소속 도예가가 소성한 기물이 모두 20개를 넘는 학교."),
    "ja": defined("忙しい学校", "所属する陶芸家が焼いた器が合わせて20個を超える学校。"),
}
OF_SCHOOLS = "EACH(potters.school_id, SUM(firings.pots)) > 20"


@pytest.mark.parametrize("language", BUSY)
def test_a_thing_its_rows_say_nothing_of_is_told_by_the_row_each_belongs_to(language):
    """A firing has no school of its own: it is of the school of its potter."""
    found = held(BUSY[language], kept(OF_SCHOOLS))
    assert found.table == "studio.schools"
    [rows] = found.rows_in
    assert rows.having is not None and rows.having.by is not None
    assert (rows.having.by.table, rows.having.by.column) == ("studio.potters", "school_id")
    potters = {p: s for p, s, _ in ROWS["studio.potters"]}
    pots: dict[str, int] = {}
    for p, fired in of_each(2).items():
        pots[potters[p]] = pots.get(potters[p], 0) + sum(r[6] for r in fired)
    assert counted(found) == sum(n > 20 for n in pots.values()) == 1
    # By the school's own key it is one reading with it.
    its_own = held(BUSY[language], kept(OF_SCHOOLS.replace("potters.", "schools.")))
    assert counted(its_own) == 1 and dc.alike(STUDIO, found, its_own)
    # A count of none is so of a school of no firing: both have more than none.
    none = kept("EACH(potters.school_id, COUNT(firings.*)) = 0")
    d = defined(BUSY[language].word, "A school whose potters fired nothing. 학교 学校")
    idle = held(d, none)
    assert (idle.rows_in[0].present, counted(idle)) == (False, 0)
    south = {**ROWS, "studio.firings": [r for r in ROWS["studio.firings"] if r[2] != "p3"]}
    assert counted(idle, south) == 1


def test_whose_the_rows_are_is_held_to_the_words_on_the_way_there_too():
    """A firing is of a kiln and of a potter, and its potter of a school: named another of these
    than the one it is gathered by, or none of them, it is told."""
    of_schools = kept(OF_SCHOOLS)
    [fault] = read_as(defined("Busy", "A potter who fires more than 20 pots in all."), of_schools)
    assert fault.code == "thing_unsaid" and "firings.potter_id (" in fault.said
    assert faults(defined("Busy", "More than 20 pots in all."), of_schools) == ["thing_unsaid"]
    # What the potter's row says besides is another as well: whom each was taught by.
    masters = table(
        "studio.masters",
        [column("master_id", "string", "identifier"), column("name", "string", "attribute")],
        role="dimension",
        label="Masters",
        key_columns=["master_id"],
        key_verified=True,
    )
    taught = join("studio.potters", masters.id, ("master_id", "master_id"))
    potters = next(t for t in STUDIO.tables if t.id == "studio.potters")
    potters = potters.model_copy(
        update={"columns": [*potters.columns, column("master_id", "string", "identifier")]}
    )
    view = STUDIO.model_copy(
        update={
            "tables": [*(t for t in STUDIO.tables if t.id != potters.id), potters, masters],
            "joins": [*STUDIO.joins, taught.model_copy(update={"parent_unique": True})],
        }
    )
    [fault] = read_as(
        defined("Busy", "Masters of more than 20 pots in all."), of_schools, view=view
    )
    assert fault.code == "thing_unsaid" and "potters.master_id (Masters" in fault.said
    of_masters = kept(OF_SCHOOLS.replace("school_id", "master_id"))
    d = defined("Busy master", "Masters whose potters fire more than 20 pots in all.")
    assert held(d, of_masters, view=view).table == masters.id
    assert faults(BUSY["en"], of_masters, view=view) == ["thing_unsaid"]


def test_a_thing_is_named_as_the_column_that_says_it_on_the_way_is():
    """The words call a school what the potter's own column is called, and the reading has the
    school's key: it is that thing, not another than the one it is gathered by."""
    potters = next(t for t in STUDIO.tables if t.id == "studio.potters")
    columns = [
        c.model_copy(update={"label": "Training place"}) if c.name == "school_id" else c
        for c in potters.columns
    ]
    trained = potters.model_copy(update={"columns": columns})
    tables = [trained if t.id == trained.id else t for t in STUDIO.tables]
    view = STUDIO.model_copy(update={"tables": tables})
    d = defined("Busy", "A training place whose potters fire more than 20 pots in all.")
    for key in ("potters.school_id", "schools.school_id"):
        wrote = kept(OF_SCHOOLS.replace("potters.school_id", key))
        assert held(d, wrote, view=view).table == "studio.schools"
        assert faults(d, wrote) == ["thing_unsaid"]


@pytest.mark.parametrize("language", BUSY)
def test_a_thing_no_concept_is_of_is_called_as_its_table_is_in_each_language(language):
    forms = {"ko": "학교", "ja": "学校"}
    i18n = {k: TextForm(label=v, origin="edited", basis="b") for k, v in forms.items()}
    tables = [
        t.model_copy(update={"label": "School", "i18n": i18n}) if t.name == "schools" else t
        for t in STUDIO.tables
    ]
    concepts = [c for c in STUDIO.concepts if c.name != "school"]
    view = STUDIO.model_copy(update={"tables": tables, "concepts": concepts})
    assert held(BUSY[language], kept(OF_SCHOOLS), view=view).table == "studio.schools"
    # In a language it has no name in, the words are not known to say it.
    bare = view.model_copy(
        update={"tables": [t.model_copy(update={"i18n": {}}) for t in view.tables]}
    )
    unsaid = [] if language == "en" else ["thing_unsaid"]
    found = read_as(BUSY[language], kept(OF_SCHOOLS), view=bare)
    assert ([f.code for f in found] if isinstance(found, list) else []) == unsaid


def test_of_two_ways_to_the_thing_its_owner_is_asked_which():
    """A loan is of a school by who gives it and by who takes it. And a firing that says its school
    by itself is of that one, or of its potter's."""
    lent = defined("Lending school", "A school whose potters loan more than 5 pots in all.")
    for key in ("potters.school_id", "schools.school_id"):
        wrote = kept(f"EACH({key}, SUM(loans.pots)) > 5")
        assert open_for(lent, wrote) == [("loans → schools", "which_join")]
    fired = FIRINGS.model_copy(
        update={"columns": [*FIRINGS.columns, column("school_id", "string", "identifier")]}
    )
    where = join(fired.id, "studio.schools", ("school_id", "school_id"))
    view = STUDIO.model_copy(
        update={
            "tables": [*(t for t in STUDIO.tables if t.id != fired.id), fired],
            "joins": [*STUDIO.joins, where.model_copy(update={"parent_unique": True})],
        }
    )
    which = [("firings → schools", "which_join")]
    assert open_for(BUSY["en"], kept(OF_SCHOOLS), view=view) == which
    itself = held(BUSY["en"], kept(OF_SCHOOLS.replace("potters.", "firings.")), view=view)
    assert itself.rows_in[0].having is not None and itself.rows_in[0].having.aggregation == "sum"


def test_the_one_way_there_is_has_to_be_the_one_written():
    """By a longer way to the same schools (each hall is run by one) a firing is of the school of
    its kiln's hall, and by the shortest of its potter's: what is written is not what would be
    read."""
    kilns = next(t for t in STUDIO.tables if t.id == "studio.kilns")
    halls = table(
        "studio.halls",
        [column("hall_id", "string", "identifier"), column("school_id", "string", "identifier")],
        role="dimension",
        label="Halls",
        key_columns=["hall_id"],
        key_verified=True,
    )
    kilns = kilns.model_copy(
        update={"columns": [*kilns.columns, column("hall_id", "string", "identifier")]}
    )
    more = [
        join(kilns.id, halls.id, ("hall_id", "hall_id")),
        join(halls.id, "studio.schools", ("school_id", "school_id")),
    ]
    view = STUDIO.model_copy(
        update={
            "tables": [*(t for t in STUDIO.tables if t.id != kilns.id), kilns, halls],
            "joins": [*STUDIO.joins, *(j.model_copy(update={"parent_unique": True}) for j in more)],
        }
    )
    assert held(BUSY["en"], kept(OF_SCHOOLS), view=view).table == "studio.schools"
    by_hall = kept(OF_SCHOOLS.replace("potters.", "halls."))
    assert open_for(BUSY["en"], by_hall, view=view) == [("firings → schools", "which_join")]


def test_relations_that_reached_one_row_so_far_are_one_way_to_the_thing_until_they_part():
    told, parted, _ = one_so_far()
    lent = defined("Lending school", "A school whose potters loan more than 5 pots in all.")
    wrote = kept("EACH(potters.school_id, SUM(loans.pots)) > 5")
    found = held(lent, wrote, view=told)
    assert refused(told, found) == "" and refused(parted, found) == "path.ambiguous"
    assert open_for(lent, wrote, view=parted) == [("loans → schools", "which_join")]


def test_one_kept_from_a_column_it_is_told_by_is_not_given_it():
    """What the number is made of, and what the row each belongs to says of whose it is."""
    d = BUSY["en"].model_copy(update={"calculation": read_as(BUSY["en"], kept(OF_SCHOOLS))})
    assert within_view(STUDIO, d)
    for name, hidden in (("potters", "school_id"), ("firings", "pots")):
        tables = [
            t.model_copy(update={"columns": [c for c in t.columns if c.name != hidden]})
            if t.name == name
            else t
            for t in STUDIO.tables
        ]
        assert not within_view(STUDIO.model_copy(update={"tables": tables}), d), hidden


# ---- what a thing of no row, or of no number, is ---------------------------------------------


def test_what_is_taken_for_0_where_there_is_none_keeps_the_things_of_no_row():
    dry = defined("Dry kiln", "A kiln that leaks less than 6 gas in all, or never leaks.")
    gas = "EACH(leaks.kiln_id, SUM(leaks.gas))"
    for sql in (f"COALESCE({gas}, 0)", "EACH(leaks.kiln_id, COALESCE(SUM(leaks.gas), 0))"):
        found = held(dry, kept(f"{sql} < 6"))
        assert [(r.present, r.having.op) for r in found.rows_in if r.having] == [(False, ">=")]
        assert counted(found) == 3  # k2 of 5, k3 and k4 of none
        # Where 0 is not so, it is as if nothing were taken for it.
        over = [held(dry, kept(f"{x} > 6")) for x in (sql, gas)]
        assert over[0] == over[1] and counted(over[0]) == 1
    plain = held(dry, kept(f"{gas} < 6"))
    assert counted(plain) == 1 and not dc.alike(STUDIO, plain, held(dry, kept(f"{sql} < 6")))
    # Of a figure the number is made of, no spec has it.
    both = f"{gas[:-1]} + COALESCE(MAX(leaks.gas), 0)) < 6"
    assert [why for _, why in open_for(dry, kept(both))] == ["operation"]


def test_made_of_numbers_of_rows_it_is_so_of_a_thing_of_no_row_as_they_are():
    d = defined("Bisque kiln", "A kiln whose glaze firings less its bisque ones come to 0 or less.")
    glaze, bisque = (f"COUNT(*) FILTER (WHERE firings.kind = '{k}')" for k in ("glaze", "bisque"))
    found = held(d, kept(f"EACH(firings.kiln_id, {glaze} - {bisque}) <= 0"))
    assert (found.rows_in[0].present, counted(found)) == (False, 2)  # k2, and k4 of none


def test_a_sum_of_none_of_a_thing_s_rows_is_not_taken_for_0_where_nothing_says_so():
    """To a spec it is 0 where the thing has other rows; the SQL gives it no number, and a kiln with
    no such firing at all has none either way. Told apart, the two are one form no spec has."""
    d = defined("Light kiln", "A kiln whose firings of the kind glaze, or over 990, take 9 pots.")
    some = "SUM(firings.pots) FILTER (WHERE firings.kind = 'glaze' OR firings.heat > 990)"
    name = f"EACH(firings.kiln_id, {some})"
    assert [why for _, why in open_for(d, kept(f"{name} < 9"))] == ["operation"]
    assert counted(held(d, kept(f"{name} > 9"))) == 1  # k1 of 12; k2 has 1, k3 5
    assert counted(held(d, kept(f"COALESCE({name}, 0) < 9"))) == 3  # and k4 of none
    # A condition of its own rows alone says which they are, and one of no such row is none.
    glazed = name.replace(" OR firings.heat > 990", "")
    quoted = [{"quote": "or over 990", "why": "note"}]
    assert counted(held(d, kept(f"{glazed} < 9", left_out=quoted))) == 1  # k3; k2 has no glaze
    # What the row it belongs to says is no condition of its own.
    senior = "SUM(firings.pots) FILTER (WHERE potters.rank = 'senior')"
    d = defined("Old hands kiln", "A kiln whose firings by a senior potter take under 5 pots.")
    assert [why for _, why in open_for(d, kept(f"EACH(firings.kiln_id, {senior}) < 5"))] == [
        "operation"
    ]
    by_seniors = senior.replace("SUM(firings.pots)", "COUNT(*)")
    d = defined("Junior kiln", "A kiln no senior potter ever fired.")
    assert counted(held(d, kept(f"EACH(firings.kiln_id, {by_seniors}) = 0"))) == 2  # k2 and k4


# ---- what of it is held to the words ---------------------------------------------------------


def test_its_figures_are_held_to_the_words_as_a_measure_s_are():
    by_n = "divided by how many there are"
    d = defined("Uneven kiln", f"A kiln whose heats have a variance, {by_n}, over 600.")
    sql = "EACH(firings.kiln_id, VAR_POP(firings.heat)) > 600"
    found = held(d, kept(sql, divisor_said=by_n))
    heats = [[r[5] for r in rows if r[5] is not None] for rows in of_each(1).values()]
    assert counted(found) == sum(pvariance(h) > 600 for h in heats) == 1
    assert faults(d, kept(sql)) == ["divisor"]
    squares = "AVG(firings.heat * firings.heat) - AVG(firings.heat) * AVG(firings.heat)"
    assert faults(d, kept(f"EACH(firings.kiln_id, {squares}) > 600")) == ["rounding"]
    # Every number of its formula, and of its figures' conditions, is one the words say.
    shares = defined("Glaze kiln", "A kiln of whose firings half or more are of the kind glaze.")
    assert "number_invented" in faults(shares, kept(SHARE))
    d = defined("Hot kiln", "A kiln of an average heat over 900.")
    more = OVER_900.replace(
        "AVG(firings.heat)", "AVG(firings.heat) FILTER (WHERE firings.pots > 1)"
    )
    assert faults(d, kept(more)) == ["number_invented"]


def test_each_of_two_limits_is_of_the_rows_of_its_own_table():
    d = defined(
        "Poor kiln", "A kiln fired at over 905 heat and pots on average that leaks 3 gas or more."
    )
    most = "EACH(leaks.kiln_id, MAX(leaks.gas) - MIN(leaks.gas)) < 3"
    found = held(d, kept(f"{OVER_905} AND {most}"))
    assert [r.table for r in found.rows_in] == ["studio.firings", "studio.leaks"]
    assert counted(found) == 2  # k1 of 4 and 3 gas, k2 of its one leak
    # One of a school beside one of a kiln is of no one thing.
    both = defined(
        "Poor kiln", "A kiln, or a school, of over 905 heat and pots, or 20 pots in all."
    )
    assert [why for _, why in open_for(both, kept(f"{OVER_905} AND {OF_SCHOOLS}"))] == ["operation"]


# ---- two readings of one ---------------------------------------------------------------------

GLAZE = "COUNT(*) FILTER (WHERE firings.kind = 'glaze')"
MEAN_HEAT = "SUM(firings.heat) / COUNT(firings.heat)"


def _limited(sql: str) -> str:
    """The number of each kiln held to a limit, by "number sign limit"."""
    number, sign, value = sql.rsplit(" ", 2)
    return f"EACH(firings.kiln_id, {number}) {sign} {value}"


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        # An average, by itself and as it is made; a share, by its rows and by a 1 and a 0.
        ("AVG(firings.heat) > 3", f"{MEAN_HEAT} > 3", True),
        ("AVG(firings.heat) > 3", f"{MEAN_HEAT} >= 3", False),
        ("AVG(firings.heat) > 3", "SUM(firings.heat) / COUNT(DISTINCT firings.pots) > 3", False),
        (
            f"{GLAZE} * 1.0 / COUNT(*) > 0.5",
            "AVG(CASE WHEN firings.kind = 'glaze' THEN 1.0 ELSE 0 END) > 0.5",
            True,
        ),
        (f"{GLAZE} * 1.0 / COUNT(*) > 0.5", f"{GLAZE} * 1.0 / COUNT(firings.heat) > 0.5", True),
        (f"{GLAZE} * 1.0 / COUNT(*) > 0.5", f"COUNT(*) * 1.0 / {GLAZE} > 0.5", False),
        # Of the same rows by a condition of them all, whatever they come to.
        (
            "AVG(firings.heat) FILTER (WHERE firings.kind = 'glaze') > 3",
            "SUM(firings.heat) FILTER (WHERE firings.kind = 'glaze') / "
            "COUNT(firings.heat) FILTER (WHERE firings.kind = 'glaze') > 3",
            True,
        ),
        ("AVG(firings.heat) FILTER (WHERE firings.kind = 'glaze') > 3", f"{MEAN_HEAT} > 3", False),
        # "more than 3" of rows is "4 or more", however they are told.
        (
            "COUNT(*) FILTER (WHERE firings.kind = 'glaze' OR firings.pots > 5) > 3",
            "COUNT(*) FILTER (WHERE firings.pots > 5 OR firings.kind = 'glaze') >= 4",
            True,
        ),
        (
            "COUNT(*) FILTER (WHERE firings.kind = 'glaze' OR firings.pots > 5) > 3",
            "COUNT(*) FILTER (WHERE firings.pots > 5 OR firings.kind = 'glaze') >= 3",
            False,
        ),
        (f"{GLAZE} + COUNT(*) > 3", f"{GLAZE} + COUNT(DISTINCT firings.firing_id) > 3", True),
        (f"{GLAZE} + COUNT(*) > 3", f"{GLAZE} + COUNT(*) >= 4", False),
        # What is not computed here (a median) is compared as it is written.
        ("MEDIAN(firings.heat) > 3", "MEDIAN(firings.heat) > 3", True),
        ("MEDIAN(firings.heat) > 3", "MEDIAN(firings.pots) > 3", False),
    ],
)
def test_two_limits_are_one_reading_where_they_compute_one_number(one, other, same):
    """As two measures are (core.query.same_figures): what a figure is where a value is missing is
    not decided there."""
    said = "Of a kiln, the heat and pots of its firings of the kind glaze: 3 or 4, 5, 0.5 of them."
    d = defined("Tried kiln", said)
    whole = {"left_out": [{"quote": "3 or 4, 5, 0.5 of them", "why": "note"}]}
    a, b = (held(d, kept(_limited(sql), **whole)) for sql in (one, other))
    assert dc.alike(STUDIO, a, b) is dc.alike(STUDIO, b, a) is same


# ---- what is kept is what the SQL keeps ------------------------------------------------------

PLANT = CHECKED.model_copy(
    update={
        "tables": [
            t.model_copy(update={"key_verified": bool(t.key_columns)}) for t in CHECKED.tables
        ]
    }
)
NUMBERS = [
    "AVG(checks.heat + checks.noise)",
    "SUM(checks.heat) / COUNT(checks.check_id)",
    "COUNT(checks.check_id) FILTER (WHERE checks.state = 'ok') * 1.0 "
    "/ NULLIF(COUNT(checks.check_id), 0)",
    "COUNT(checks.check_id) FILTER (WHERE checks.heat > 1 OR checks.noise > 15)",
    "COUNT(checks.check_id) FILTER (WHERE machines.line = 'L1')",
    "COUNT(checks.noise) - 2 * COUNT(checks.check_id) FILTER (WHERE checks.state = 'Worn')",
    "COUNT(DISTINCT checks.state) + COUNT(checks.noise)",
    "COUNT(checks.check_id)",
    "MEDIAN(checks.noise)",
    "VAR_POP(checks.heat)",
    "STDDEV_SAMP(checks.noise)",
    "MAX(GREATEST(checks.heat, checks.noise))",
    "MAX(checks.heat) - MIN(checks.noise)",
    "AVG(DATE_DIFF('hour', checks.made_at, checks.left_at))",
    "AVG(DATE_DIFF('day', DATE(checks.made_at), DATE(checks.left_at)))",
    "AVG(COALESCE(checks.heat, 0))",
    "COALESCE(AVG(checks.heat), 0)",
    "COALESCE(SUM(checks.turns), 0)",
    "COALESCE(SUM(checks.heat) / COUNT(checks.noise), 0)",
    "SUM(checks.turns)",
    "MIN(checks.heat)",
]


def _kept_of(db, rows) -> set[str]:
    """The machines rows elsewhere keep, as the engine runs the question."""
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="plant.machines", aggregation="count", label="n")],
        dimensions=[Dimension(table="plant.machines", column="machine_id", label="machine")],
        rows_in=[rows],
    )
    return {machine for machine, *_ in _ran(db, compiled(PLANT, spec).sql)}


@pytest.mark.parametrize("number", NUMBERS)
def test_what_is_held_keeps_the_things_the_sql_keeps(number):
    """As the engine reads the SQL over the checks of each machine: one with no check has the
    number of no rows (0 of a count, and nothing of another aggregate)."""
    db = loaded(PLANT, OF_CHECKS)
    each = (
        f"SELECT m.machine_id FROM plant.machines m WHERE (SELECT {number} FROM plant.checks "
        "LEFT JOIN plant.machines ON checks.machine_id = machines.machine_id "
        "WHERE checks.machine_id = m.machine_id)"
    )
    held_to, refused_ = set(), 0
    limits = (-1, 0, 0.5, 1, 2, 24.6, 30, 1600)
    for sign, value in product(("=", "!=", ">", ">=", "<", "<="), limits):
        written = f"EACH(checks.machine_id, {number}) {sign} {value}"
        try:
            _, [limit] = Reader(PLANT).things(written)
        except NotRead as told:  # always so of a number of rows, or never
            assert "of a number of rows" in str(told)
            refused_ += 1
            continue
        rows = _rows_in(PLANT, limit, "plant.machines")
        assert rows is not None
        found = _kept_of(db, rows)
        assert found == {machine for (machine,) in _ran(db, f"{each} {sign} {value}")}, written
        held_to.add(frozenset(found))
    assert len(held_to) > 1 and refused_ < 30


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("AVG(checks.heat)", "AVG(checks.noise)"),
        ("COUNT(checks.check_id) FILTER (WHERE checks.state = 'ok')", "COUNT(checks.noise) / 2"),
        ("SUM(checks.turns)", "2 * MAX(checks.turns)"),
        ("MAX(checks.noise) - MIN(checks.noise)", "MIN(checks.turns) + 20"),
    ],
)
def test_two_numbers_of_one_thing_keep_the_things_the_sql_keeps(one, other):
    """Each by itself in the SQL: what is between the two is none where either has none."""
    db, of = (
        loaded(PLANT, OF_CHECKS),
        "(SELECT {} FROM plant.checks WHERE machine_id = m.machine_id)",
    )
    each = "EACH(checks.machine_id, {})".format
    kept_, sides = set(), [of.format(x) for x in (one, other)]
    for sign in ("=", "!=", ">", ">=", "<", "<="):
        _, [limit] = Reader(PLANT).things(f"{each(one)} {sign} {each(other)}")
        rows = _rows_in(PLANT, limit, "plant.machines")
        assert rows is not None
        found = _kept_of(db, rows)
        sql = f"SELECT machine_id FROM plant.machines m WHERE {sides[0]} {sign} {sides[1]}"
        assert found == {machine for (machine,) in _ran(db, sql)}, sign
        kept_.add(frozenset(found))
    assert len(kept_) > 1


def test_a_number_of_rows_over_another_less_one_is_no_limit_a_spec_keeps():
    """Of no row it is 0 over -1, which is under 3; of rows of which one is not ok, over 0."""
    ok, other = (
        f"COUNT(checks.check_id) FILTER (WHERE checks.state {x} 'ok')" for x in ("=", "<>")
    )
    with pytest.raises(NotComputed):
        Reader(PLANT).things(f"EACH(checks.machine_id, {ok} / ({other} - 1)) < 3")
    assert Reader(PLANT).things(f"EACH(checks.machine_id, {ok} / ({other} - 1)) > 3")[1]


SHELVES = table(
    "studio.shelves",
    [
        column("kiln_id", "string", "identifier"),
        column("night", "date", "time"),
        column("used", "bigint", "measure", label="Shelves in use"),
    ],
    label="Shelves in use",
    key_columns=["kiln_id", "night"],
    key_verified=True,
)
IN_USE = {
    "en": defined("Shelves in use", "The shelves in use, by the record of the month's last day."),
    "ko": defined("쓰는 선반 수", "쓰는 선반의 수. 그 달 마지막 날의 기록을 쓴다."),
    "ja": defined("使用中の棚数", "使用中の棚の数。その月の最後の日の記録を使う。"),
}
LAST = "MAX_BY(shelves.used, shelves.night)"


@pytest.mark.parametrize("language", IN_USE)
def test_the_last_record_each_of_several_has_is_told_as_the_reader_writes_it(language):
    """2026-12-27: told in the compiler's words, which are of a question's parts and in Korean,
    one of two readings found the sum of each one's last record and the other the end of a month."""
    view = STUDIO.model_copy(update={"tables": [*STUDIO.tables, SHELVES]})
    word = IN_USE[language]
    [fault] = read_as(word, made(LAST), view=view)
    assert fault.code == "measure.by_shared" and fault.said.isascii()
    each = f"SUM(EACH(shelves.kiln_id, {LAST}))"
    assert f"each kiln_id has a row of its own on one night, and {LAST} is of one" in fault.said
    assert each in fault.said
    [first] = read_as(word, made(LAST.replace("MAX", "MIN")), view=view)
    assert each.replace("MAX", "MIN") in first.said
    end = "SUM(shelves.used) FILTER (WHERE shelves.night = LAST_DAY_OF_MONTH(shelves.night))"
    [fault] = read_as(word, made(end), view=view)
    assert fault.code == "sql" and "SUM(EACH(key, MAX_BY(value, day)))" in fault.said
    # What it is told is read, and gives the number: k1's 5 of the last night, k2's 4 of its own.
    may = [date(2026, 5, day) for day in (29, 30, 31)]
    nights = [("k1", may[0], 9), ("k1", may[2], 5), ("k2", may[0], 7), ("k2", may[1], 4)]
    found = held(word, made(each), view=view)
    assert counted(found, {**ROWS, "studio.shelves": nights}, view) == 9
    # Told apart by two columns, they are not put together by one.
    by_side = SHELVES.model_copy(
        update={
            "columns": [*SHELVES.columns, column("side", "string", "identifier")],
            "key_columns": ["kiln_id", "side", "night"],
        }
    )
    view = STUDIO.model_copy(update={"tables": [*STUDIO.tables, by_side]})
    [fault] = read_as(word, made(LAST), view=view)
    assert "each kiln_id and side has a row" in fault.said and "SUM(" not in fault.said


def test_the_studio_of_these_tests_is_the_one_of_the_others():
    assert {j.id for j in JOINS} <= {j.id for j in STUDIO.joins} and STUDIO.concepts == CONCEPTS
