"""A name an answer filters by that no value of its column is (query/unheld_names.py), from the run
that finds nothing to the answer given: its writer is told once what the column holds, and writes
the name as it is stored, asks which is meant, or keeps the condition of a thing that is not there,
whose 0 is said with why. An invented nursery: greenhouses, and the seedlings moved into them."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path as FilePath

import pytest

from core.knowledge.model import TermKnowledge, TermRef
from core.query import unheld_names
from core.query.answer import answer
from core.query.intent import IntentError
from core.query.spec import QuerySpec
from core.query.unheld_names import READ, said, sent_back, unheld

sys.path.insert(0, str(FilePath(__file__).parent))
from test_empty_items import ran
from test_left_empty_told import NoModel, Writes
from test_query_semantics import column, join, snapshot, table

T = date(2026, 6, 1)
NAMES = ["Birch 1", "Birch 2", "Birch 12", "Cedar 2", "Cedar 3"]
MANY = 1_000_000  # rows the profile did not read whole


def houses(names=NAMES, rows=5, **extra):
    """The greenhouses; `names`: those the knowledge lists (none: not listed)."""
    return table(
        "nursery.houses",
        [
            column("house_no", "string", "identifier", label="House number"),
            column("name", "string", "dimension", label="House name", values=list(names)),
            column("shut", "string", "code", **extra),
        ],
        role="dimension",
        label="Greenhouses",
        key_columns=["house_no"],
        key_verified=True,
        rows=rows,
        partition_bytes=1000,
    )


MOVES = table(
    "nursery.moves",
    [
        column("move_no", "string", "identifier"),
        column("house_no", "string", "identifier"),
        column("plants", "bigint", "measure", label="Plants"),
        column("moved_on", "date", "time"),
    ],
    rows=5,
    partition_bytes=1000,
)
JOIN = join("nursery.moves", "nursery.houses", ("house_no", "house_no"))


def known(of=None, **extra):
    return snapshot([MOVES, of or houses()], [JOIN], **extra)


ROWS = {
    "nursery.houses": [(f"h{i}", name, "N") for i, name in enumerate(NAMES, start=1)],
    "nursery.moves": [
        ("m1", "h1", 10, date(2026, 5, 2)),
        ("m2", "h2", 25, date(2026, 5, 3)),
        ("m3", "h2", 15, date(2026, 5, 20)),
        ("m4", "h3", 7, date(2026, 5, 21)),
        ("m5", "h4", 3, date(2026, 5, 30)),  # and none into the fifth
    ],
}


def named(value, op="=", **more) -> dict:
    return {"table": "nursery.houses", "column": "name", "op": op, "value": value} | more


def moved(*filters: dict, **extra) -> dict:
    """The spec of how many times seedlings were moved, over `filters`."""
    return {
        "answerable": True,
        "measures": [
            {"table": "nursery.moves", "aggregation": "count", "label": "moves"},
        ],
        "filters": list(filters),
    } | extra


RIGHT = moved(named("Birch 2"))
ASKED = "How many moves into house 2 were there?"
# A question that says every name the specs below write.
ALL = f"{ASKED} And into 2번, Birch 2, Birch 7, Cedar 3, Maple 9 or house 3?"


def by(engine, of=None, run=None, asked=ALL, **options):
    of = of or known()
    options = {"client": NoModel(), "check": False, "later": ()} | options
    return answer(
        asked, of, model_id="m", engine=engine, run_sql=run or ran(known=of, rows=ROWS), today=T,
        **options,
    )  # fmt: skip


def codes(found) -> list[str]:
    return [n.code for n in found.notes if "unheld" in n.code]


# Told once, and what its writer does then.


@pytest.mark.parametrize(
    ("asked", "value", "op"),
    [
        ("How many moves into house 2 were there?", "house 2", "="),
        ("2번 온실에는 몇 번 옮겼어?", "2번", "="),
        ("2번 온실에는 몇 번 옮겼어?", "%2번 온실%", "like"),
        ("2号室には何回移しましたか?", "2号", "="),
        ("How many moves into house 2 or No. 2 were there?", ["house 2", "No. 2"], "in"),
    ],
)
def test_a_name_written_as_the_question_says_it_is_told_of_and_written_as_stored(asked, value, op):
    engine = Writes(moved(named(value, op)), RIGHT)
    found = by(engine, asked=asked)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["2"]])
    assert codes(found) == ["answer.retried_name_unheld"]
    [told] = engine.told
    # What it is told: the values stored, those of the same number first, never 12 for 2.
    assert "nursery.houses.name" in told
    assert told.index("'Birch 2'") < told.index("'Birch 1'") < told.index("'Birch 12'")
    assert told.index("'Cedar 2'") < told.index("'Birch 1'")


def test_the_condition_of_a_thing_that_is_not_there_is_kept_and_its_0_said_with_why():
    engine = Writes(moved(named("Maple 9")))
    found = by(engine)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", [["0"]], 2)
    # Nothing was read otherwise, so it is not said to have been.
    assert codes(found) == ["filter.value_unheld"]
    [why] = [n for n in found.notes if n.code == "filter.value_unheld"]
    assert why.params == {"table": "Greenhouses", "column": "House name", "value": "Maple 9"}


def test_the_nearest_names_are_said_where_one_shares_a_word_or_a_number():
    found = by(Writes(moved(named("%Birch 7%", "like"))))
    [why] = [n for n in found.notes if n.code == "filter.value_unheld_near"]
    assert why.params["value"] == "Birch 7"
    assert why.params["values"] == "Birch 1, Birch 2, Birch 12"
    # Those that share the most of it alone.
    found = by(Writes(moved(named("Birch 2 annex"))), asked="How many moves into Birch 2 annex?")
    [why] = [n for n in found.notes if n.code == "filter.value_unheld_near"]
    assert why.params["values"] == "Birch 2"


def test_what_its_writer_asks_back_is_asked():
    which = {"term": "house 2", "question": "Which house 2?",
             "options": [{"label": "Birch 2"}, {"label": "Cedar 2"}]}  # fmt: skip
    engine = Writes(moved(named("house 2")), {"answerable": False, "clarify": which})
    found = by(engine)
    assert found.status == "needs_clarification" and found.clarification.term == "house 2"


@pytest.mark.parametrize(
    "after",
    [
        {"answerable": False, "unsupported": "other", "reason": "it cannot be told"},
        IntentError("not a spec", "{}"),
        RuntimeError("the model is away"),
    ],
    ids=["refuses", "no spec", "crashes"],
)
def test_the_first_answer_stands_where_the_reading_after_it_gives_none(after):
    found = by(Writes(moved(named("house 2")), after))
    assert (found.status, found.rows) == ("answered", [["0"]])
    assert codes(found) == ["filter.value_unheld_near"]


def test_a_figure_of_a_name_not_held_beside_one_that_is_counted_is_told_of():
    def beside(name):
        own = {"table": "nursery.moves", "aggregation": "count", "label": "in it"}
        return moved(measures=[*moved()["measures"], own | {"filters": [named(name)]}])

    engine = Writes(beside("house 2"), beside("Birch 2"))
    assert by(engine).rows == [["5", "2"]]
    assert "'Birch 2'" in engine.told[0]


def average(name):
    plants = {"table": "nursery.moves", "aggregation": "avg", "column": "plants",
              "label": "plants"}  # fmt: skip
    return moved(named(name), measures=[plants])


def test_an_average_of_no_row_is_told_which_name_is_not_held_and_only_once():
    engine = Writes(average("house 2"), average("Birch 2"))
    assert by(engine).rows == [["20.0"]]
    assert len(engine.told) == 1 and "'Birch 2'" in engine.told[0]
    kept = Writes(average("Maple 9"))
    found = by(kept)
    assert len(kept.asked) == 2 and codes(found)[-1] == "filter.value_unheld"
    assert [f.kind for f in found.fallthrough] == ["empty"]  # a later path's, as it was
    counts = Writes(average("house 2"), moved(named("house 2")))  # the name kept, 0 of it now
    assert by(counts).rows == [["0"]] and len(counts.asked) == 2


def test_an_average_of_no_row_is_no_answer_to_stand_where_none_comes_after_it():
    refuses = {"answerable": False, "unsupported": "other", "reason": "it cannot be told"}
    found = by(Writes(average("house 2"), refuses))
    assert found.status == "not_answerable" and found.fallthrough


def test_a_breakdown_of_no_row_is_told_of():
    by_day = {"dimensions": [{"table": "nursery.moves", "column": "moved_on",
                              "time_grain": "month", "label": "month"}]}  # fmt: skip
    engine = Writes(moved(named("2번")) | by_day, RIGHT | by_day)
    assert len(by(engine).rows) == 1 and "'Birch 2'" in engine.told[0]


# The condition that stood beside the name.


SITE = {"table": "nursery.houses", "column": "site", "op": "=", "value": "Birch lane"}
MOVED_FROM = JOIN.model_copy(update={"id": "from", "pairs": [("from_no", "house_no")]})
INTO, FROM = {"via": [JOIN.id]}, {"via": [MOVED_FROM.id]}


def two_ways():
    """Moves from one house into another: which of the two is meant is chosen, and kept."""
    at = houses().model_copy(
        update={"columns": [*houses().columns[:2], column("site", "string", "dimension")]}
    )
    moves = MOVES.model_copy(
        update={"columns": [*MOVES.columns[:2], column("from_no", "string", "identifier")]}
    )
    rows = {
        "nursery.houses": [(f"h{i}", n, f"{n.split()[0]} lane") for i, n in enumerate(NAMES, 1)],
        "nursery.moves": [("m1", "h2", "h1"), ("m2", "h2", "h4"), ("m3", "h1", "h2"),
                          ("m4", "h4", "h1")],
    }  # fmt: skip
    of = snapshot([moves, at], [JOIN, MOVED_FROM])
    return of, ran(known=of, rows=rows)


@pytest.mark.parametrize("where", ["filters", "a figure's own"])
def test_a_condition_the_stored_name_says_too_is_put_back_and_the_way_chosen_kept(where):
    """Into house 2 at Birch lane: named "Birch 2", the site is left out of the second writing."""

    def into(*filters):
        if where == "filters":
            return moved(*filters)
        return moved(measures=[moved()["measures"][0] | {"filters": [*filters]}])

    of, run = two_ways()
    engine = Writes(into(named("house 2") | INTO, SITE | INTO), into(named("Birch 2") | INTO))
    found = by(engine, of, run, asked="How many moves into house 2 at Birch lane?")
    assert (found.status, found.rows) == ("answered", [["2"]]), found.message
    assert codes(found) == ["answer.retried_name_unheld"]
    held = found.spec.filters or found.spec.measures[0].filters
    assert {(c.column, c.value) for c in held} == {("name", "Birch 2"), ("site", "Birch lane")}


def test_the_thing_said_by_its_number_in_place_of_its_name_is_counted():
    of, run = two_ways()
    number = named("h2") | {"column": "house_no"} | INTO
    engine = Writes(moved(named("house 2") | INTO, SITE | INTO), moved(number))
    asked = "How many moves into house 2 at Birch lane, h2?"
    assert by(engine, of, run, asked=asked).rows == [["2"]]


def test_a_name_at_another_place_than_the_question_said_counts_nothing():
    of, run = two_ways()
    engine = Writes(moved(named("house 2") | INTO, SITE | INTO), moved(named("Cedar 2") | INTO))
    found = by(engine, of, run, asked="How many moves into house 2 at Birch lane?")
    assert found.rows == [["0"]]


def test_the_other_way_is_still_no_answer_to_the_one_chosen():
    of, run = two_ways()
    engine = Writes(moved(named("house 2") | INTO), moved(named("Birch 2") | FROM))
    found = by(engine, of, run)
    assert found.rows == [["0"]] and codes(found) == ["filter.value_unheld_near"]


def put_back(before, again):
    of, _ = two_ways()
    was, now = QuerySpec.model_validate(before), QuerySpec.model_validate(again)
    away = [unheld_names.Unheld("nursery.houses", "name", ("house 2",), ("Birch 2",), 1, False)]
    filled = unheld_names.with_the_rest(of, was, now, away)
    return [
        [(c.column, c.value) for c in filters]
        for filters in (filled.filters, *(m.filters for m in filled.measures))
    ]


def test_only_what_the_second_writing_leaves_out_is_put_back():
    first = moved(named("house 2"), SITE)
    # What it holds the column to is its own, wherever it says it.
    other = SITE | {"value": "Birch road"}
    assert put_back(first, moved(named("Birch 2"), other))[0] == [
        ("name", "Birch 2"), ("site", "Birch road")
    ]  # fmt: skip
    in_figure = moved(measures=[moved()["measures"][0] | {"filters": [named("Birch 2"), SITE]}])
    assert put_back(first, in_figure)[0] == []
    # The name that was told of is not: it is held nowhere.
    assert put_back(first, moved(SITE)) == [[("site", "Birch lane")], []]
    # Nor anything where the figures are others.
    plants = {"table": "nursery.moves", "aggregation": "sum", "column": "plants", "label": "n"}
    assert put_back(first, moved(named("Birch 2"), measures=[plants])) == [
        [("name", "Birch 2")],
        [],
    ]


# What is no name written otherwise: nothing told, nothing said, nothing more asked of the data.


def asked_of_data(spec, of=None):
    """How many queries an answer to `spec` runs, and whether its writer was asked once."""
    executed, of = [], of or known()
    engine = Writes(spec)
    found = by(engine, of, run=ran(executed, known=of, rows=ROWS))
    assert len(engine.asked) == 1 and codes(found) == []
    return len(executed), found


@pytest.mark.parametrize(
    "filters",
    [
        [named("Cedar 3")],  # held, and nothing moved there
        [named(["Cedar 3", "Maple 9"], "in")],  # one of them held
        [{"any_of": [named("Cedar 3"), named("Maple 9")]}],
        [{"any_of": [named("Maple 9"), {"table": "nursery.moves", "column": "plants",
                                        "op": ">", "value": "900"}]}],
        [named("Cedar 3"), named("Maple 9", "!=")],
        [named("Cedar 3"), named(["Maple 9"], "not in")],
        [named("Cedar 3"), {"none_of": [named("Maple 9")]}],
        [named("%2%", "like"), {"table": "nursery.moves", "column": "plants", "op": ">",
                                "value": "900"}],
    ],
    ids=["held", "one of a list", "one of any", "or more plants", "not", "not in", "none of",
         "a word of some"],
)  # fmt: skip
def test_nothing_is_said_of_a_name_the_data_holds_or_that_takes_no_row_away(filters):
    unlisted = known(houses(names=(), rows=5))
    ran_, found = asked_of_data(moved(*filters))
    assert found.rows == [["0"]]
    # Where the knowledge does not list the names, one query reads them, and only then.
    more, _ = asked_of_data(moved(*filters), unlisted)
    assert more - ran_ in (0, 1)


def test_an_answer_that_found_something_asks_the_data_nothing_more():
    unlisted = known(houses(names=(), rows=MANY))
    executed = []
    engine = Writes(RIGHT)
    found = by(engine, unlisted, run=ran(executed, known=unlisted, rows=ROWS))
    assert found.rows == [["2"]] and len(engine.asked) == 1
    assert not [q for q in executed if "DISTINCT" in q]


def test_every_name_of_an_any_of_not_held_is_told_of():
    engine = Writes(moved({"any_of": [named("house 2"), named("house 3")]}), RIGHT)
    assert by(engine).rows == [["2"]]
    assert "'house 2'" in engine.told[0] and "'house 3'" in engine.told[0]


def test_a_condition_the_code_added_is_not_its_writer_s_to_mend():
    """A default filter of the project's whose value no row holds any more."""
    ours = TermKnowledge(
        term="our houses", meaning="ours", default_filter=True, source="t", added_by="a",
        refers=[TermRef(table="nursery.houses", column="shut", values=["ours"])],
        added_at=datetime.now(UTC),
    )  # fmt: skip
    of = known(terms=[ours])
    spec = moved(dimensions=[{"table": "nursery.houses", "column": "house_no", "label": "no"}])
    engine = Writes(spec)
    found = by(engine, of)
    assert found.rows == [] and len(engine.asked) == 1 and codes(found) == []


def test_a_spec_written_before_is_run_as_it_was_and_its_0_said_with_why():
    engine = Writes(moved(named("house 2")), replayed=True)
    found = by(engine)
    assert found.rows == [["0"]] and len(engine.asked) == 1
    assert codes(found) == ["filter.value_unheld_near"]


# What the column holds, read off the knowledge or by one query through the person's rules.


def looked(spec, of, run=None):
    read = QuerySpec.model_validate(spec)
    return unheld(of, read, read, run or ran(known=of, rows=ROWS))


def test_names_the_knowledge_does_not_list_whole_are_read_by_one_query():
    of, executed = known(houses(names=(), rows=MANY)), []
    [found] = looked(moved(named("2번")), of, ran(executed, known=of, rows=ROWS))
    assert found.stored[:2] == ("Birch 2", "Cedar 2") and found.near == 2 and not found.more
    assert len(executed) == 1


def test_the_names_nearest_to_it_are_read_before_the_others():
    of = known(houses(names=(), rows=MANY))
    first = [(f"h{i}", f"Ash {i + 100}", "N") for i in range(READ + 5)]
    run = ran(known=of, rows=ROWS | {"nursery.houses": [*first, ("z", "Yew 9", "N")]})
    assert looked(moved(named("Yew 9")), of, run) == []
    [found] = looked(moved(named("9번")), of, run)
    assert found.stored[0] == "Yew 9" and found.near == 1 and found.more


def test_a_condition_the_code_read_otherwise_is_not_looked_at():
    """A pattern counted as the values it matched, say: its words are no more in what ran."""
    of, executed = known(), []
    wrote, ran_ = (QuerySpec.model_validate(moved(named(n))) for n in ("house 2", "Cedar 3"))
    assert unheld(of, wrote, ran_, ran(executed, known=of, rows=ROWS)) == [] and not executed


def test_a_name_a_sampled_list_lacks_is_read_before_it_is_told_of():
    of = known(houses(names=["Birch 1"], rows=MANY))
    assert looked(moved(named("Birch 2")), of) == []
    assert [u.written for u in looked(moved(named("Birch 9")), of)] == [("Birch 9",)]


@pytest.mark.parametrize("unread", ["too large", "no size", "fails", "no runner"])
def test_nothing_is_told_of_names_that_cannot_be_read(unread):
    size = {"too large": 1024**4, "no size": None}.get(unread, 1000)
    of = known(houses(names=(), rows=MANY).model_copy(update={"partition_bytes": size}))

    def fails(*_args, **_options):
        raise RuntimeError("the warehouse is away")

    run = {"fails": fails}.get(unread, ran(known=of, rows=ROWS))
    read = QuerySpec.model_validate(moved(named("house 2")))
    assert unheld(of, read, read, None if unread == "no runner" else run) == []


@pytest.mark.parametrize("names", [NAMES[:1] + NAMES[2:], ()], ids=["listed", "read"])
def test_a_name_only_rows_kept_from_the_reader_hold_is_neither_held_nor_named(names):
    """Rows a rule leaves out of every figure: the name they hold is one the data has not, and
    neither the writer nor the person is given it."""
    of = known(houses(names=names, rows=5 if names else MANY, excludes_rows_when="Y"))
    rows = ROWS | {
        "nursery.houses": [(no, n, "Y" if n == "Birch 2" else "N")
                           for no, n, _ in ROWS["nursery.houses"]]
    }  # fmt: skip
    for name in ("Birch 2", "house 2"):
        found = looked(moved(named(name)), of, ran(known=of, rows=rows))
        assert [u.written for u in found] == [(name,)]
        assert "Birch 2" not in found[0].stored
        shown = sent_back(of, found).replace(f"{name!r}은(는)", "") + said(of, found)[0].text
        assert "Birch 2" not in shown.replace(f"'{name}'에", "")


def test_a_text_of_fixed_width_is_held_with_its_padding():
    padded = [f"{n:<12}" for n in NAMES]
    assert looked(moved(named("Birch 2")), known(houses(names=padded))) == []


def test_a_column_of_days_is_no_name_s():
    days = houses().model_copy(
        update={"columns": [column("name", "string", "time", values=["2020-01-01"])]}
    )
    read = QuerySpec.model_validate(moved(named("2021-01-01")))
    assert unheld(known(days), read, read, None) == []
    words = known(houses(names=["2020-01-01"]))
    assert [u.written for u in unheld(words, read, read, None)] == [("2021-01-01",)]


def test_a_pattern_in_more_values_than_are_read_is_not_told_of():
    """Every one of the first names read holds 12 as part of a longer number; a name after them may
    hold it as a word."""
    of = known(houses(names=(), rows=MANY))
    rows = ROWS | {"nursery.houses": [(f"h{i}", f"A 12{i:04}", "N") for i in range(READ + 5)]}
    assert looked(moved(named("%12%", "like")), of, ran(known=of, rows=rows)) == []
    [found] = looked(moved(named("%13%", "like")), of, ran(known=of, rows=rows))
    assert found.more and len(found.stored) == READ


def test_what_is_told_and_said_is_bounded():
    many = [f"Birch {i}" for i in range(1, 60)]
    of = known(houses(names=many, rows=60))
    found = looked(moved(named("Birch 99")), of)
    assert sent_back(of, found).count("'Birch ") == unheld_names.TOLD + 1  # and the one it wrote
    [why] = said(of, found)
    assert why.params["values"].count("Birch") == unheld_names.SAID
    assert why.params["values"].endswith(", …")
    assert sent_back(of, []) == "" and said(of, []) == []
