"""A table that lists every registered thing it is broken down by, where a document has it so
(query/whole_list.py), run on rows: which rules are read and of which tables, what is run
again and shown, and every way the answer stands as it was."""

import json
import sys
from functools import partial
from pathlib import Path

import pytest

from core.analysis.athena import QueryFailed, QueryResult, ScanStopped
from core.documents.evidence import GivenRule
from core.query import whole_list
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import QuerySpec, Top
from core.query.whole_list import MOST_RULES, TOOL, as_written, kept_empty, listing_of
from core.sources.athena_glue import SourceUnreachable

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_roster import (
    COUNT,
    FEES,
    HOURS,
    KNOWN,
    MARCH,
    NAMED,
    REGION,
    ROWS,
    SEEN,
    T,
    shop,
    where,
)
from test_plan_roster import spec as of_period
from test_query_semantics import loaded
from trino_duckdb import to_duckdb

QUESTION = "Repairs, fees and hours by shop in March 2026?"
spec = partial(of_period, period=MARCH.model_copy(update={"quote": "March 2026"}))
LISTED = "A report by shop lists every shop. One with no repair is left empty, not written as 0."
ROUNDED = "Fees are shown in whole dollars."
PLAIN = NAMED.model_copy(update={"fill": False})
OF_SHOPS = spec([COUNT, FEES, HOURS], [PLAIN])
COUNTED = [
    ["Alder", "2", "40.0", "2.0"],
    ["(값 없음)", "2", "9.0", "3.0"],
    ["Birch", "1", "5.0", None],
]
EMPTY = [["Cedar", None, None, None], ["Dogwood", None, None, None]]
ZERO = [["Cedar", "0", "0.0", None], ["Dogwood", "0", "0.0", None]]


def rule(says: str = LISTED, groups: bool = True) -> GivenRule:
    given = GivenRule(says=says, document="reports.md")
    given.groups = groups
    return given


def known(*rules: GivenRule, of=KNOWN):
    view = of.model_copy()
    view._document_rules = list(rules or (rule(ROUNDED, groups=False), rule()))
    return view


def said(lists="every", number=1, nothing="blank", only=()) -> dict:
    return {"lists": lists, "rule": number, "only": [*only], "nothing": nothing}


class Model:
    """Writes `specs` in turn, the last again and again; reads the table as `listing` (a tool
    input, a whole answer's blocks, or an error raised), and lets every answer be."""

    def __init__(self, *specs: QuerySpec | dict, listing=None, reviews=()):
        self.specs = [s if isinstance(s, dict) else written(s) for s in specs]
        self.listing, self.reviews = said() if listing is None else listing, list(reviews)
        self.read: list[dict] = []
        self.wrote: list[dict] = []
        self.reviewed: list[dict] = []

    def converse(self, **request):
        choice = request.get("toolConfig", {}).get("toolChoice", {})
        name = choice.get("tool", {}).get("name")
        blocks: list = []
        if name == TOOL:
            self.read.append(request)
            if isinstance(self.listing, Exception):
                raise self.listing
            blocks = self.listing if isinstance(self.listing, list) else [used(self.listing)]
        elif name == "record_review":
            self.reviewed.append(json.loads(request["messages"][0]["content"][0]["text"]))
            verdict = self.reviews.pop(0) if self.reviews else {"answers": True}
            blocks = [used(verdict, name)]
        else:
            self.wrote.append(request)
            spec_ = self.specs.pop(0) if len(self.specs) > 1 else self.specs[0]
            blocks = [used(spec_, "record_query")]
        return {
            "output": {"message": {"content": blocks}},
            "usage": {"inputTokens": 100, "outputTokens": 10},
            "stopReason": "tool_use",
        }


def written(asked: QuerySpec) -> dict:
    return asked.model_dump(mode="json", exclude_none=True, exclude_defaults=True)


def used(given: dict, name: str = TOOL) -> dict:
    return {"toolUse": {"name": name, "input": given}}


def asked_of(model: Model, view=None, *, question=QUESTION, rows=ROWS, fails=None, **more):
    """The answer, and the queries run for it. `fails`: raised by each query but the first."""
    view = view or known()
    db, ran = loaded(view, rows), []

    def run_sql(table_: str, sql: str, *checked, **options) -> QueryResult:
        ran.append(sql)
        if fails is not None and len(ran) > 1:
            raise fails
        read = db.execute(to_duckdb(sql))
        found = [[None if v is None else str(v) for v in r] for r in read.fetchall()]
        return QueryResult([c[0] for c in read.description], found, 0)

    given = {"client": model, "model_id": "m", "run_sql": run_sql, "today": T, "check": True}
    return answer(question, view, **(given | more)), ran


def codes(found) -> list[str]:
    return [n.code for n in found.notes]


def test_every_registered_one_is_listed_as_the_document_says_and_left_empty():
    model = Model(OF_SHOPS)
    found, ran = asked_of(model)
    assert found.status == "answered" and found.rows == [*COUNTED, *EMPTY]
    assert len(ran) == 2 and len(model.wrote) == 1
    # Said: the document whose rule it is, which were listed so and what they show.
    [ruled] = [n for n in found.notes if n.code == "document.whole_list"]
    assert ruled.params == {"breakdown": "shop", "document": "reports.md"}
    assert codes(found).count("roster.every_blank") == 1 and "roster.every" not in codes(found)
    # The answer's spec is the one that ran: asked again it is the same rows.
    [shops] = found.spec.dimensions
    assert shops.fill and shops.blank and found.sql.count("FULL OUTER JOIN") == 1
    # What was read: the question, the table's breakdown and columns, those rules alone.
    [request] = model.read
    told = json.loads(request["messages"][0]["content"][0]["text"])
    assert told == {
        "question": QUESTION,
        "by": ["shop"],
        "columns": ["shop", "repairs", "fees", "hours"],
        "rules": [{"number": 1, "says": LISTED, "document": "reports.md"}],
    }
    assert request["system"][0]["text"] == whole_list.system()
    # The review reads the table as it is shown, and the reading is spent as the others are.
    [reviewed] = model.reviewed
    assert reviewed["first_rows"][3:] == EMPTY and any("reports.md" in n for n in reviewed["notes"])
    assert found.tokens["input"] == 300 and {"query", "review"} <= set(found.elapsed_ms)


@pytest.mark.parametrize("nothing", ["zero", "unsaid"])
def test_a_count_of_none_is_zero_where_the_rule_leaves_nothing_empty(nothing):
    found, ran = asked_of(Model(OF_SHOPS, listing=said(nothing=nothing)))
    assert found.rows == [*COUNTED, *ZERO] and len(ran) == 2
    assert "roster.every" in codes(found) and "document.whole_list" in codes(found)
    assert not found.spec.dimensions[0].blank


def test_the_rule_named_is_the_one_said_and_what_the_person_told_is_read():
    other = rule("A list by region shows each region with a shop.")
    model = Model(OF_SHOPS, listing=said(number=2))
    told = [{"term": "hours", "meaning": "the hours column"}]
    view = known(other, rule())
    view._document_rules[1]["document"] = "shops.md"
    found, _ = asked_of(model, view, answered=told)
    [ruled] = [n for n in found.notes if n.code == "document.whole_list"]
    assert ruled.params["document"] == "shops.md"
    asked = json.loads(model.read[0]["messages"][0]["content"][0]["text"])
    assert asked["told"] == told and [r["number"] for r in asked["rules"]] == [1, 2]
    # No more of them than one request reads.
    many = Model(OF_SHOPS)
    asked_of(many, known(*(rule(f"{LISTED} ({n})") for n in range(MOST_RULES + 5))))
    asked = json.loads(many.read[0]["messages"][0]["content"][0]["text"])
    assert len(asked["rules"]) == MOST_RULES


@pytest.mark.parametrize(
    "listing",
    [
        said("counted", 0, "unsaid"),
        said("counted", 1),
        said(number=0),
        said(number=2),
        said(number="1"),
        # What leaves some of them out is read with it, or nothing is.
        {"lists": "every", "rule": 1, "nothing": "blank"},
        said() | {"only": "that takes repairs"},
        said() | {"only": [1]},
        {},
        [{"text": "every"}],
        [used(said()), used(said())],
        [used(said(), "record_review")],
        RuntimeError("model down"),
    ],
)
def test_the_answer_stands_where_no_rule_is_named(listing):
    model = Model(OF_SHOPS, listing=listing)
    found, ran = asked_of(model)
    assert found.status == "answered" and found.rows == COUNTED and len(ran) == 1
    assert len(model.read) == 1 and not found.spec.dimensions[0].fill
    assert not {"document.whole_list", "roster.every", "roster.every_blank"} & {*codes(found)}


def test_nothing_is_read_where_no_rule_is_of_which_are_listed():
    model = Model(OF_SHOPS)
    found, ran = asked_of(model, known(rule(ROUNDED, groups=False)))
    assert found.rows == COUNTED and model.read == [] and len(ran) == 1
    # Nor by a run that has no model to ask.
    asked = OF_SHOPS.model_dump(mode="json")
    found, ran = asked_of(None, engine=ReplayEngine(QuerySpec.model_validate(asked)), check=False)
    assert found.rows == COUNTED and len(ran) == 1


KIND = {"table": "x.repairs", "column": "kind", "label": "kind"}
DAY = {"table": "x.repairs", "column": "done_on", "label": "day", "time_grain": "day"}


@pytest.mark.parametrize(
    "asked",
    [
        written(OF_SHOPS) | {"dimensions": [DAY]},
        written(OF_SHOPS) | {"dimensions": [written(OF_SHOPS)["dimensions"][0], DAY]},
        written(OF_SHOPS) | {"top": {"n": 2}},
        written(OF_SHOPS) | {"offset": 1},
        # Which kinds a shop with no repair has is not known: the plan lists none so.
        written(OF_SHOPS) | {"dimensions": [written(OF_SHOPS)["dimensions"][0], KIND]},
        # One figure of all of them.
        written(OF_SHOPS) | {"dimensions": []},
    ],
)
def test_a_table_no_rule_of_which_are_listed_can_be_of_is_not_read(asked):
    model = Model(asked)
    found, _ = asked_of(model)
    assert found.status == "answered" and model.read == []


def test_a_condition_of_the_question_says_which_there_are():
    north = where("x.shops", "region", "north")
    asked = spec([COUNT], [PLAIN], filters=[north])
    # Each shop of the north has a repair: the list adds none, and nothing is said of it.
    found, ran = asked_of(
        Model(asked), question="Repairs by shop of the region north in March 2026?"
    )
    assert found.rows == [["Alder", "2"], ["Birch", "1"]] and len(ran) == 2
    assert "document.whole_list" not in codes(found) and not found.spec.dimensions[0].fill
    # By two columns of the one registered row, and of two tables' figures.
    both = spec([COUNT, SEEN], [PLAIN, REGION])
    found, _ = asked_of(Model(both))
    assert found.rows[-1] == ["Dogwood", "east", None, None]
    assert ["Cedar", "south", "0", "2"] in found.rows
    [ruled] = [n for n in found.notes if n.code == "document.whole_list"]
    assert ruled.params["breakdown"] == "shop, region"


@pytest.mark.parametrize(
    "error",
    [QueryFailed("no"), ScanStopped("stopped", 1), SourceUnreachable("away")],
)
def test_the_answer_stands_where_the_list_does_not_run(error):
    found, ran = asked_of(Model(OF_SHOPS), fails=error)
    assert found.status == "answered" and found.rows == COUNTED and len(ran) == 2
    assert "document.whole_list" not in codes(found) and not found.spec.dimensions[0].fill


def test_the_answer_stands_where_the_list_would_read_past_the_questions_budget(monkeypatch):
    from core.query import answer as path

    real, sizes = path.estimate, []

    def sized(source, sql):
        sizes.append(sql)
        found = real(source, sql)
        return found if "FULL OUTER JOIN" not in sql else Over()

    class Over:
        refusing_bytes = path.QUESTION_SCAN_BUDGET_BYTES + 1

    monkeypatch.setattr(path, "estimate", sized)
    found, ran = asked_of(Model(OF_SHOPS))
    assert found.rows == COUNTED and len(ran) == 1 and "FULL OUTER JOIN" in sizes[-1]


ASKED_WHOLE = spec([COUNT, FEES, HOURS], [NAMED])


def test_every_one_the_writer_asked_for_shows_what_the_rule_has_written_for_none():
    model = Model(ASKED_WHOLE)
    found, ran = asked_of(model)
    assert found.rows == [*COUNTED, *EMPTY] and len(ran) == 2 and len(model.read) == 1
    assert found.spec.dimensions[0].blank and "document.whole_list" in codes(found)
    # Written as 0, or said by no rule: as the writer has it, and no second query.
    for nothing in ("zero", "unsaid"):
        found, ran = asked_of(Model(ASKED_WHOLE, listing=said(nothing=nothing)))
        assert found.rows == [*COUNTED, *ZERO] and len(ran) == 1
        assert "document.whole_list" not in codes(found)
    # None of them has nothing: there is nothing to read.
    busy = {**ROWS, "x.shops": ROWS["x.shops"][:2]}
    model = Model(ASKED_WHOLE)
    found, ran = asked_of(model, rows=busy)
    assert len(ran) == 1 and model.read == []
    # Nor has one with a repair and no visit nothing: its 0 is what was counted.
    model = Model(spec([COUNT, SEEN], [NAMED]))
    found, ran = asked_of(model, rows=busy)
    assert ["Birch", "1", "0"] in found.rows and model.read == []
    # An average has no value for one with nothing, whatever is written there: what is read is
    # whether every one is listed.
    model = Model(spec([HOURS], [NAMED]))
    found, ran = asked_of(model)
    assert ["Cedar", None] in found.rows and len(ran) == 1 and len(model.read) == 1
    assert "document.whole_list" not in codes(found) and not found.spec.dimensions[0].blank


def test_one_asked_whole_beside_one_that_is_not_is_left_as_it_was_asked():
    beside = spec([COUNT], [NAMED, REGION])
    found, _ = asked_of(Model(beside))
    assert [(d.fill, d.blank) for d in found.spec.dimensions] == [(True, True), (False, False)]
    [ruled] = [n for n in found.notes if n.code == "document.whole_list"]
    assert ruled.params["breakdown"] == "shop"


def before(answered) -> PreviousAnswer:
    return PreviousAnswer(
        question=QUESTION, engine="queryspec", sql=answered.sql, spec=answered.spec,
        columns=tuple(answered.columns), tables=frozenset({"x.repairs", "x.shops"}),
    )  # fmt: skip


def test_a_follow_up_keeps_what_the_answer_before_shows_of_one_with_nothing():
    first, _ = asked_of(Model(OF_SHOPS))
    fewer = written(spec([COUNT], [NAMED])) | {"edits_previous": True, "changed": []}
    fewer["changed"] = [{"part": "measures", "previous": "fees"}]
    model = Model(fewer)
    with following(before(first)):
        found, ran = asked_of(model, question="Only the repairs of each?")
    assert found.status == "answered" and len(ran) == 1 and model.read == []
    assert found.rows[-2:] == [["Cedar", None], ["Dogwood", None]]
    assert found.spec.dimensions[0].blank and "roster.every_blank" in codes(found)
    # Its writer reads that every one is listed, never the mark of the code.
    wrote = json.dumps(model.wrote[0], ensure_ascii=False)
    assert '\\"fill\\": true' in wrote and "blank" not in wrote
    # Written by the ones counted alone, it is read again whether every one is listed.
    model = Model(fewer | {"dimensions": [written(OF_SHOPS)["dimensions"][0]]})
    with following(before(first)):
        found, ran = asked_of(model, question="Only the repairs of each?")
    assert len(model.read) == 1 and len(ran) == 2
    assert found.rows[-2:] == [["Cedar", None], ["Dogwood", None]]


def test_what_is_kept_empty_is_of_the_same_things_listed_whole():
    blank = NAMED.model_copy(update={"blank": True})
    first = spec([COUNT], [blank])
    kept = kept_empty(spec([FEES], [NAMED, REGION]), first)
    assert [d.blank for d in kept.dimensions] == [True, False]
    for asked in (OF_SHOPS, spec([COUNT], [shop()]), spec([COUNT], [])):
        assert kept_empty(asked, first) is asked
    asked = spec([COUNT], [NAMED])
    assert kept_empty(asked, None) is asked and kept_empty(asked, ASKED_WHOLE) is asked
    assert as_written(first) == spec([COUNT], [NAMED]) and as_written(asked) is asked


def test_a_stored_answer_is_run_as_it_was_and_one_doubted_is_sent_back_as_it_was_written():
    first, _ = asked_of(Model(OF_SHOPS))
    model = Model(OF_SHOPS)
    again, ran = asked_of(model, engine=ReplayEngine(first.spec))
    assert again.rows == first.rows and len(ran) == 1 and model.read == []
    # One kept from before such a list was made shows the rows it showed.
    again, ran = asked_of(model, engine=ReplayEngine(OF_SHOPS))
    assert again.rows == COUNTED and len(ran) == 1 and model.read == []
    # Doubted by the review, and with the documents' rules again: the spec sent back is the
    # writer's to write again.
    doubt = {"answers": False, "problem": "the fees are of all shops", "kind": "figure"}
    model = Model(OF_SHOPS, OF_SHOPS, reviews=[doubt, doubt])
    found, _ = asked_of(model)
    assert found.status == "answered" and found.rows == [*COUNTED, *EMPTY]
    assert len(model.wrote) == 2 and "blank" not in json.dumps(model.wrote[1])


def test_what_the_reading_names_is_held_to_the_rules_given():
    rules = [rule(), rule("Another")]

    def read(**reading):
        return listing_of({"output": {"message": {"content": [used(said(**reading))]}}}, rules)

    named = read(number=2)
    assert named is not None and named.rule is rules[1] and named.blank and named.only is None
    assert read(only=["", " "]).only is None
    # The rule that leaves some of them out: that of the words copied, however they are marked.
    assert read(number=2, only=["Lists every SHOP."]).only is rules[0]
    assert read(number=2, only=["some other words"]).only is rules[1]
    for response in ({}, {"output": {}}, {"output": {"message": {"content": ["text"]}}}):
        assert listing_of(response, rules) is None


def test_all_that_is_read_of_an_answer_is_asked_for():
    model = Model(OF_SHOPS)
    asked_of(model)
    [tool] = model.read[0]["toolConfig"]["tools"]
    asked = tool["toolSpec"]["inputSchema"]["json"]
    assert {*asked["required"]} == {*asked["properties"]} == {*said()}
    assert asked["properties"]["only"] == {"type": "array", "items": {"type": "string"}}


def test_a_list_cut_at_the_rows_shown_is_not_listed_further():
    many = [(f"n{i}", f"Shop {i:04}", "north", None, "N") for i in range(1010)]
    repairs = [(f"r{i}", f"n{i}", None, "tyre", 1.0, 1.0) for i in range(1005)]
    asked = {"question": "Repairs by shop?", "rows": {"x.shops": many, "x.visits": []}}
    model = Model(spec([COUNT], [PLAIN], period=None))
    asked["rows"]["x.repairs"] = repairs
    found, ran = asked_of(model, **asked)
    assert len(found.rows) == 1000 and model.read == []
    assert not [sql for sql in ran if "FULL OUTER JOIN" in sql]
    # Nor where it would be cut with those of nothing in it: each one counted is shown.
    asked["rows"]["x.repairs"] = repairs[:900]
    found, ran = asked_of(model, **asked)
    assert len(found.rows) == 900 and len(model.read) == 1 and len(ran) == 2


def test_only_a_table_of_figures_by_things_is_one_of_every_one():
    assert whole_list.of_things(OF_SHOPS) and whole_list.of_things(ASKED_WHOLE)
    for other in ({"top": Top(n=1)}, {"offset": 1}, {"measures": []}, {"dimensions": []}):
        assert not whole_list.of_things(OF_SHOPS.model_copy(update=other))
    # Listed by the code already: what it shows of one with nothing is settled.
    assert not whole_list.of_things(whole_list.whole(OF_SHOPS, blank=True))


def test_a_thing_registered_twice_by_a_name_is_one_row():
    """Two shops of one name are one row of a table by name, listed once."""
    twins = [*ROWS["x.shops"], ("s5", "Dogwood", "west", None, "N")]
    found, _ = asked_of(Model(OF_SHOPS), rows={**ROWS, "x.shops": twins})
    assert [r[0] for r in found.rows].count("Dogwood") == 1
