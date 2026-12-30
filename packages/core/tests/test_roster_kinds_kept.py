"""What may not be left out of a table that lists every registered thing it is by
(query/roster_kinds.py): each rule on the smallest table that tells it from its opposite. The
haulier of test_roster_kinds.py: twenty on its staff, eight of whom drive."""

import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from core.analysis.athena import QueryResult
from core.bedrock import SHORT_ANSWER_TOKENS
from core.knowledge.model import CodeDomain, TableKnowledge, ValueLabel
from core.query import answer as path
from core.query import roster_kinds
from core.query import spec as written_as
from core.query.plan.bound import BoundRoster
from core.query.roster_kinds import (
    Group,
    Kind,
    Kinds,
    Left,
    kind_columns,
    left_of,
    measuring,
    only_fewer,
    told_apart,
)
from core.query.rules_unheld import RULE_UNHELD
from core.query.spec import (
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    TopPerGroup,
    Unlisted,
)
from core.query.spec_forms import _read_through, dimension_of, grain_of
from core.query.whole_list import as_written
from core.untrusted import BLOCK

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_roster import where
from test_query_semantics import column, join, snapshot, table
from test_roster_kinds import (
    BOXES,
    BY_ID,
    BY_NAME,
    COUNT,
    COUNTED,
    DROVE,
    EVERY,
    KNOWN,
    LISTED,
    QUESTION,
    ROLES,
    ROWS,
    STAFF,
    Reader,
    asked,
    note_of,
    roster_of,
    ruled,
    runs_table,
    spec,
    staff_table,
    stands,
)
from test_whole_list import said as listed_as
from test_whole_list import used

D = date
ROLE = Dimension(table="x.staff", column="role", label="역할")
OTHERS = {"called": "기사", "column": 1, "left_out": ["OF", "MG"]}


def with_columns(*more, **of) -> TableKnowledge:
    """The register of the staff, with columns more than its own."""
    register = staff_table(**of)
    return register.model_copy(update={"columns": [*register.columns, *more]})


def rows_of(counted: int, empty: int) -> list[list]:
    drove = [[f"기사{i}", str(i)] for i in range(1, counted + 1)]
    return [*drove, *([f"사무{i}", "0"] for i in range(1, empty + 1))]


def measured(of: QuerySpec, rows: list[list], roster: BoundRoster | None, view=KNOWN) -> bool:
    """Whether the kinds of what a table of `rows` lists are looked at: a measuring query made."""
    made: list[QuerySpec] = []

    def never(*_: Any) -> None:
        raise AssertionError("read or run of what was not measured")

    found: Any = roster_kinds.of_its_kinds(
        view, of, QueryResult([], rows, 0), roster,
        measure=made.append, read=never, compiled=never, run=never,
    )  # fmt: skip
    assert found is None
    return bool(made)


def sent(model: Reader) -> dict:
    return json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])


# ----- Which tables are looked at -----------------------------------------------------------


@pytest.mark.parametrize(("empty", "looked"), [(2, False), (3, True)])
def test_three_rows_of_nothing_are_asked_about_and_two_are_not(empty, looked):
    """One or two with nothing are most often right as they are: such a table is left alone."""
    assert measured(spec(), rows_of(7, empty), roster_of()) == looked


def test_a_table_cut_is_left_as_it_is(monkeypatch):
    """Who is not among the rows shown is not known, so no row shown is taken off for a kind."""
    for shown, looked in ((11, False), (12, True)):
        monkeypatch.setattr(written_as, "ROWS_SHOWN", shown)
        assert measured(spec(), rows_of(7, 5), roster_of()) == looked


def test_the_first_few_of_each_group_are_left_as_they_are():
    """The first three of each role are of every role: the office workers among them are asked."""
    whole = spec(dimensions=[ROLE, EVERY])
    rows = [["DR" if row[0].startswith("기사") else "OF", *row] for row in rows_of(3, 3)]
    first = whole.model_copy(update={"top_per_group": TopPerGroup(dimension=0, n=3)})
    assert not measured(first, rows, roster_of(spec_=first))
    assert measured(whole, rows, roster_of(spec_=whole))


def test_a_table_a_kind_is_left_out_of_already_is_not_read_again():
    """What was read of its question once is not read otherwise, by another column of theirs, when
    it is run on."""
    team = column("team", "string", "dimension", values=["a", "b"])
    known = snapshot([with_columns(team), runs_table()], [DROVE])
    marked = EVERY.model_copy(update={"unlisted": Unlisted(column="role", values=["OF"])})
    every_role = ROLE.model_copy(update={"fill": True})
    rows = [[name, "DR", n] for name, n in rows_of(7, 3)]
    for by, looked in (([marked, every_role], False), ([EVERY, every_role], True)):
        of = spec(dimensions=by)
        assert measured(of, rows, roster_of(known, of), known) == looked


def test_a_table_of_no_figure_or_of_no_register_is_left_as_it_is():
    """Neither has a row with nothing to ask about, and neither is a failure of the answer."""
    names = [[name] for name, _ in rows_of(7, 5)]
    assert not measured(spec(measures=[]), names, roster_of())
    assert not measured(spec(), rows_of(7, 5), None)


DEPOTS = table(
    "x.depots",
    [
        column("depot_id", "string", "identifier"),
        column("name", "string", "attribute", label="영업소"),
        column("grade", "string", "dimension", values=["a", "b"]),
    ],
    role="dimension",
    key_columns=["depot_id"],
    key_verified=True,
    names={"depot_id": "name"},
)
AT = join("x.staff", "x.depots", ("depot_id", "depot_id"))
OF_DEPOTS = snapshot(
    [with_columns(column("depot_id", "string", "identifier")), runs_table(), DEPOTS], [DROVE, AT]
)
DEPOT = Dimension(table="x.depots", column="name", label="영업소")


def test_a_table_by_what_several_share_is_not_one_of_each_thing():
    """By role and depot, a row is of all who share the two: the depot's name is not theirs,
    though its column is called as theirs is."""
    of = spec(dimensions=[ROLE.model_copy(update={"fill": True}), DEPOT])
    roster = roster_of(OF_DEPOTS, of)
    rows = [["DR", "동부", "9"], *(["OF", f"영업소{i}", "0"] for i in range(5))]
    assert roster.table.id == "x.staff" and not measured(of, rows, roster, OF_DEPOTS)
    # Beside the name of each, it is one more thing said of them.
    of = spec(dimensions=[EVERY, DEPOT])
    rows = [[name, "동부", n] for name, n in rows_of(7, 5)]
    assert measured(of, rows, roster_of(OF_DEPOTS, of), OF_DEPOTS)


@pytest.mark.parametrize(
    ("by", "of", "looked"),
    [
        # By its key, where no column is known to be its name.
        (BY_ID, {"names": {}}, True),
        # By a name several may have, or a number of their own beside the key.
        (EVERY, {"names": {}, "repeated_names": {"staff_id": "name"}}, True),
        ("badge", {}, True),
        # By one of two columns that tell them apart together, several share each value.
        ("desk", {}, False),
    ],
)
def test_a_table_is_of_each_thing_by_its_key_its_name_or_what_tells_it_alone(by, of, looked):
    """What is taken off is one registered thing with nothing, never a group of several."""
    if isinstance(by, str):
        by = Dimension(table="x.staff", column=by, label=by, fill=True)
    own = [column(name, "string", "attribute") for name in ("badge", "desk", "shift")]
    register = with_columns(*own, unique_sets=[["badge"], ["desk", "shift"]], **of)
    known = snapshot([register, runs_table()], [DROVE])
    of_them = spec(dimensions=[by])
    assert measured(of_them, rows_of(7, 5), roster_of(known, of_them), known) == looked


def test_a_table_by_a_number_shown_with_the_name_of_each_is_of_each():
    """A card says who holds it: no count says that each has one, the name beside it does."""
    cards = table("x.cards", [column("card", "string", "identifier")], key_columns=["card"])
    holds = {"names": {"staff_id": "name", "card": "name"}}
    register = with_columns(column("card", "string", "attribute"), **holds)
    held = join("x.cards", "x.staff", ("card", "card"))
    known = snapshot([register, runs_table(), cards], [DROVE, held])
    of = spec(dimensions=[Dimension(table="x.staff", column="card", label="카드", fill=True)])
    rows = [[str(at), *row] for at, row in enumerate(rows_of(7, 5))]
    roster = roster_of(known, of)
    assert [(c.name, name.name) for _, c, name in roster.keys] == [("card", "name")]
    assert measured(of, rows, roster, known)


# ----- Which columns put them in kinds ------------------------------------------------------


def columns_of(register: TableKnowledge, *domains: CodeDomain, roster=None) -> list[str]:
    roster = roster or roster_of()
    roster = replace(roster, table=replace(roster.table, knowledge=register))
    known = KNOWN.model_copy(update={"code_domains": [*domains]})
    return [c.name for c in kind_columns(known, roster)]


def test_what_tells_one_from_another_is_no_kind_though_its_values_are_known():
    """A key, a name, a number with its name and the day a row was kept: a "kind" of one of them
    would take off a thing by who it is."""
    listed = {"values": ["a", "b", "c"]}
    own = [
        column(name, "string", "code", **listed)
        for name in ("desk_id", "desk", "badge", "nickname", "area")
    ]
    kept = column("kept_in", "string", "code", partition_key=True, **listed)
    register = with_columns(
        *own,
        kept,
        names={"desk_id": "desk"},
        repeated_names={"badge": "nickname"},
    )
    known_key = [
        c.model_copy(update={"role": "code", **listed}) if c.name in ("staff_id", "name") else c
        for c in register.columns
    ]
    keyed = register.model_copy(update={"columns": known_key})
    # (Whose name is known by no key of theirs is a column as any other.)
    assert columns_of(keyed) == ["name", "role", "area"]


def test_numbers_are_kinds_where_something_says_what_each_is():
    """A code, a labelled number and one of a code list are; a bare number is an amount. Codes
    and dimensions are read before what is only told of a thing, eight at the most."""
    labels = {v: ValueLabel(meaning=m) for v, m in {"1": "정규", "2": "임시"}.items()}
    listed = {"values": ["1", "2"]}
    register = with_columns(
        column("note", "string", "attribute", values=["a", "b"]),
        column("shift", "int", "code", **listed),
        column("contract", "int", "dimension", value_labels=labels),
        column("team", "int", "dimension", code_domain="teams"),
        column("office", "int", "identifier", code_domain="teams"),
        column("score", "int", "dimension", **listed),
        column("room", "string", "dimension", values=["x", "y"]),
    )
    teams = CodeDomain(
        id="teams", table="x.teams", code_column="team", label_column=None,
        values={"1": "동부", "2": "서부"},
    )  # fmt: skip
    found = columns_of(register, teams)
    assert found == ["role", "shift", "contract", "team", "room", "note", "office"]
    many = [column(f"t{i}", "string", "attribute", values=["a", "b"]) for i in range(9)]
    assert len(columns_of(with_columns(*many))) == 8


def test_a_condition_on_another_tables_column_of_that_name_is_none_on_this_one():
    """Of the drivers of one grade of depot, the drivers' own grade is still read."""
    grade = column("grade", "string", "dimension", values=["1", "2"])
    register = staff_table()
    own = [grade if c.name == "grade" else c for c in register.columns]
    depot = column("depot_id", "string", "identifier")
    register = register.model_copy(update={"columns": [*own, depot]})
    known = snapshot([register, runs_table(), DEPOTS], [DROVE, AT])

    def read(*filters: Condition) -> list[str]:
        return [c.name for c in kind_columns(known, roster_of(known, spec(filters=[*filters])))]

    assert read(where("x.depots", "grade", "a")) == ["role", "grade"]
    assert read(where("x.staff", "grade", "1")) == ["role"]


# ----- What is measured of them -------------------------------------------------------------


def test_things_named_by_another_column_than_their_key_are_not_measured():
    """Whether a thing was ever named is asked by its key: counted by a badge, or by either, a
    driver would be told to have no run."""
    register = with_columns(column("badge", "string", "identifier"), unique_sets=[["badge"]])
    by_badge = join("x.runs", "x.staff", ("checker_id", "badge"))
    roster, other = roster_of(), roster_of(snapshot([register, runs_table()], [by_badge]))
    columns = kind_columns(KNOWN, roster)
    assert measuring(roster, columns) is not None and measuring(other, columns) is None
    either = replace(roster, named_by=(*roster.named_by, *other.named_by))
    assert measuring(either, columns) is None


def test_what_is_named_by_a_row_between_is_measured_and_said_by_that_row():
    """A run names its van and the van its driver: who drove none is asked through the vans."""
    vans = table(
        "x.vans",
        [
            column("van_id", "string", "identifier"),
            column("driver_id", "string", "identifier", label="기사"),
        ],
        role="dimension",
        key_columns=["van_id"],
        key_verified=True,
        label="차량",
    )
    runs = runs_table()
    of_van = column("van_id", "string", "identifier", label="차량")
    runs = runs.model_copy(
        update={"columns": [of_van if c.name == "driver_id" else c for c in runs.columns]}
    )
    known = snapshot(
        [staff_table(), runs, vans],
        [
            join("x.runs", "x.vans", ("van_id", "van_id")),
            join("x.vans", "x.staff", ("driver_id", "staff_id")),
        ],
    )
    by_van = [(r[0], f"v{r[1][1:]}", *r[2:]) for r in ROWS["x.runs"]]
    of_each = [(f"v{i}", f"d{i}") for i in range(1, 9)]
    model = Reader(spec())
    found, _ = asked(model, known, rows={**ROWS, "x.runs": by_van, "x.vans": of_each})
    assert found.rows == [*COUNTED, ["기사8", "0"]]
    assert sent(model)["records"] == [{"table": "차량", "names_it_by": "기사"}]
    [told] = sent(model)["kinds"]
    assert told["named"] == [{"value": "DR", "means": "기사", "registered": 8, "named": 8}]


# ----- What is told apart -------------------------------------------------------------------


def apart_by(of, *each: tuple[Any, bool, int]) -> list[Kinds]:
    """Of one column, as (its value, whether they are named, how many there are)."""
    said_as = {True: roster_kinds.NAMED, False: "없음"}
    return told_apart([of], [Group((v, said_as[named]), (None, None), n) for v, named, n in each])


def test_a_thing_whose_kind_is_not_written_is_of_none():
    """Not known to be an office worker, it is never taken off as one: no value, a blank, or what
    the column writes for none."""
    role = column("role", "string", "code", values=list(ROLES), no_value_marker="-")
    [found] = apart_by(
        role, ("DR", True, 8), ("OF", False, 9), (None, False, 2), ("", False, 3), (" ", False, 4),
        ("-", False, 5),
    )  # fmt: skip
    assert [k.value for k in found.kinds] == ["OF", "DR"] and found.empty == 14


def test_kinds_are_of_two_things_each_on_the_whole():
    """Of fewer a column says who each is, and a "kind" of one driver would take a driver off."""
    role = column("role", "string", "code", values=list(ROLES))
    [found] = apart_by(role, ("DR", True, 2), ("OF", False, 2))
    assert [k.value for k in found.never] == ["OF"]
    assert apart_by(role, ("DR", True, 2), ("OF", False, 1)) == []
    # Those of as many things are told in one order, so that one question is asked one way.
    [found] = apart_by(role, ("OF", False, 3), ("DR", True, 3), ("MG", False, 3))
    assert [k.value for k in found.kinds] == ["DR", "MG", "OF"]


def test_a_kind_called_as_a_thing_named_is_called_is_not_one_named_for_it():
    """A licence held or not is written with the word a presence is: it is no run of theirs."""
    licence = column("licence", "string", "code", values=["있음", "없음"])
    [found] = apart_by(licence, ("없음", True, 8), ("있음", False, 9))
    assert [(k.value, k.named) for k in found.kinds] == [("있음", 0), ("없음", 8)]


def test_kinds_of_yes_and_no_are_the_ones_the_register_holds():
    """Of a column of true and false, those left out are those of "false" as its SQL reads it."""
    drives = column("role", "boolean", "code", label="운전 여부", values=["true", "false"])
    known = snapshot([staff_table(drives), runs_table()], [DROVE])
    rows = {**ROWS, "x.staff": [(i, n, r == "DR", *rest) for i, n, r, *rest in STAFF]}
    model = Reader(spec(), kinds=OTHERS | {"left_out": ["false"]})
    found, _ = asked(model, known, rows=rows)
    assert found.rows == [*COUNTED, ["기사8", "0"]]
    assert found.spec.dimensions[0].unlisted == Unlisted(column="role", values=["false"])


# ----- What is asked, and what of an answer is taken ----------------------------------------


def test_what_is_sent_is_what_the_service_takes_and_says_no_more_than_is_known():
    """A tool that must be called, of one form; the words of a document are held to be no orders;
    and where nothing says what a code means, or is told, nothing is said of it."""
    register = staff_table(column("role", "string", "code", values=list(ROLES)), description="")
    known = snapshot([register, runs_table()], [DROVE])
    apart = [Kinds("role", (Kind("OF", 9, 0), Kind("DR", 8, 8)))]
    columns = ["기사", "배송 건수"]
    request = roster_kinds.request(
        known, roster_of(known), QUESTION, (), ["기사"], columns, apart, "m"
    )
    [tool] = request["toolConfig"]["tools"]
    assert tool["toolSpec"].pop("description")
    asked_ = {
        "question": QUESTION,
        "by": ["기사"],
        "columns": columns,
        "register": {"table": "직원"},
        "records": [{"table": "배송", "names_it_by": "기사"}],
        "kinds": [
            {
                "number": 1,
                "column": "role",
                "named": [{"value": "DR", "registered": 8, "named": 8}],
                "never_named": [{"value": "OF", "registered": 9}],
            }
        ],
    }
    fields = {
        "called": {"type": "string"},
        "column": {"type": "integer"},
        "left_out": {"type": "array", "items": {"type": "string"}},
    }
    form = {"type": "object", "properties": fields, "required": ["called", "column", "left_out"]}
    text = json.dumps(asked_, ensure_ascii=False)
    assert request == {
        "modelId": "m",
        "system": [{"text": roster_kinds.system()}, BLOCK],
        "messages": [{"role": "user", "content": [{"text": text}]}],
        "toolConfig": {
            "tools": [{"toolSpec": {"name": "record_kinds", "inputSchema": {"json": form}}}],
            "toolChoice": {"tool": {"name": "record_kinds"}},
        },
        "inferenceConfig": {"maxTokens": SHORT_ANSWER_TOKENS},
    }


def test_each_column_is_told_with_what_it_says_and_by_its_own_code_list():
    """Two columns of one register hold 1 and 2: what a code means is never read of the other's."""

    def domain(name: str, *means: str) -> CodeDomain:
        values = {str(i): m for i, m in enumerate(means, 1)}
        return CodeDomain(
            id=name, table="x.codes", code_column="code", label_column=None, values=values
        )

    register = with_columns(
        column("job", "int", "code", code_domain="jobs", description="하는 일"),
        column("floor", "string", "dimension", values=["1", "2"]),
    )
    known = snapshot([register, runs_table()], [DROVE])
    known = known.model_copy(
        update={"code_domains": [domain("cold", "냉장", "상온"), domain("jobs", "운전", "사무")]}
    )
    apart = [Kinds(name, (Kind("2", 9, 0), Kind("1", 8, 8))) for name in ("job", "floor")]
    request = roster_kinds.request(known, roster_of(known), QUESTION, (), [], [], apart, "m")
    [job, floor] = json.loads(request["messages"][0]["content"][0]["text"])["kinds"]
    assert (job["about"], job["never_named"][0]["means"]) == ("하는 일", "사무")
    assert "about" not in floor and "means" not in floor["never_named"][0]


def read(given: Any, *apart: Kinds) -> Left | None:
    """What an answer of these blocks, or of one call of the tool so, leaves out."""
    blocks = given if isinstance(given, list) else [used(given, roster_kinds.TOOL)]
    return left_of({"output": {"message": {"content": blocks}}}, apart, "기사별 배송")


SHORT = Kinds("role", (Kind("O", 9, 0), Kind("D", 8, 8), Kind("M", 3, 0)))


@pytest.mark.parametrize(
    "left_out",
    ["O", "OM", {"O": True}, None, 0, ["O", None], ["O", 1], [{"value": "O"}], [["O"]]],
)
def test_kinds_named_in_another_form_than_a_list_of_them_are_not_read(left_out):
    """A word whose letters are kinds is no list of them: nothing is taken off by it. One given
    as the kinds were told of (their value beside what it means) ended the whole answer."""
    assert read(OTHERS | {"left_out": left_out}, SHORT) is None


@pytest.mark.parametrize("column", [True, 1.0, "1", None, 0, 2, [1]])
def test_a_column_is_named_by_its_number_alone(column):
    assert read(OTHERS | {"column": column, "left_out": ["O"]}, SHORT) is None
    assert read(OTHERS | {"column": 1, "left_out": ["O"]}, SHORT) is not None


def test_a_kind_given_as_it_was_told_of_leaves_the_answer_as_it_is():
    whole, _ = asked(Reader(spec(), kinds=None))
    for given in ([{"value": "MG"}], [["MG"]]):
        found, ran = asked(Reader(spec(), kinds=OTHERS | {"left_out": given}))
        assert (found.status, found.rows) == ("answered", whole.rows)
        assert not found.fallthrough and len(ran) == len(asked(Reader(spec(), kinds=None))[1])


@pytest.mark.parametrize("blocks", [[None], [3], ["toolUse"], [None, "O"]])
def test_an_answer_of_no_blocks_is_no_failure(blocks):
    """What the model gives is read, whatever it is: the question has its answer already."""
    assert read(blocks, SHORT) is None


def test_only_the_kinds_an_answer_names_are_left_out():
    """The managers alone are said to be none: the office workers, never named either, stay."""
    [left, both] = [read(OTHERS | {"left_out": said}, SHORT) for said in (["M"], ["M", "O"])]
    assert left is not None and left.values == ("M",)
    assert both is not None and both.values == ("O", "M")
    model = Reader(spec(), kinds=OTHERS | {"left_out": ["MG"]})
    found, _ = asked(model)
    assert len(found.rows) == 17 and note_of(found).params["n"] == 3
    assert sum(name.startswith("사무") for name, _ in found.rows) == 9


def test_kinds_are_left_out_by_the_column_an_answer_names():
    """Each of two columns has a kind "N" never named, of other people."""
    team, floor = (Kinds(name, (Kind("N", 9, 0), Kind("S", 8, 8))) for name in ("team", "floor"))
    for number, of in ((1, team), (2, floor)):
        left = read(OTHERS | {"column": number, "left_out": ["N"]}, team, floor)
        assert left == Left(of, ("N",), "기사")


@pytest.mark.parametrize(
    ("question", "told", "by", "rule", "taken"),
    [
        ("운전원별 배송", None, [], None, True),
        ("배송 건수", [{"term": "담당", "meaning": "운전원"}], [], None, True),
        ("배송 건수", None, ["운전원"], None, True),
        ("배송 건수", None, [], "표에는 운전원을 싣는다.", True),
        ("배송 건수", None, ["사람"], "표에는 모두 싣는다.", False),
    ],
)
def test_the_word_of_the_things_is_one_that_was_read(question, told, by, rule, taken):
    """Of the question, of what was told, of the table or of a rule: a word of none of them is no
    reading of who the table is of. What the reading took is told all the same."""
    model = Reader(spec(), kinds={"called": "운전원", "column": 1, "left_out": ["O"]})
    left, spent = roster_kinds.read_kinds(
        model, "m", question, told, ruled(rule) if rule else KNOWN, roster_of(), by, [], [SHORT]
    )
    assert (left is not None) == taken
    assert (spent["input"], spent["output"]) == (100, 10)


def test_a_kind_nothing_names_is_said_by_its_own_value():
    """Where no label says what a code is, the answer says the code, and no word beside it."""
    plain = column("role", "string", "dimension", label="역할", values=list(ROLES))
    found, _ = asked(Reader(spec()), snapshot([staff_table(plain), runs_table()], [DROVE]))
    told = note_of(found).params
    assert (told["kinds"], told["left"], told["n"]) == ("DR", "OF, MG", 12)


# ----- What is run again, and held to what was shown ----------------------------------------


def test_a_thing_with_any_figure_is_never_taken_off():
    """Three runs of no box, or boxes of a run not counted: one figure of 0 beside another is no
    row of nothing."""
    two = spec([COUNT, BOXES])
    for row in (["c", "3", "0"], ["c", "3", None], ["c", "0", "2.5"], ["c", None, "2.5"]):
        assert only_fewer([["a", "1", "1.0"], row], [["a", "1", "1.0"]], two) == 0
    assert only_fewer([["a", "1", "1.0"], ["c", "0", None]], [["a", "1", "1.0"]], two) == 1
    # Nor is a table of such rows looked at.
    rows = [["기사1", "3", "1.0"], *([f"기사{i}", "3", "0"] for i in range(2, 9))]
    assert not measured(two, rows, roster_of(spec_=two))


def test_two_of_one_name_are_not_told_apart_by_it():
    """Which of the two stands in the second table is not known, so the first one does."""
    was = [["기사1", "3"], ["기사1", "0"], ["기사2", "0"]]
    assert only_fewer(was, [["기사1", "3"]], spec()) == 0
    assert only_fewer(was[1:], [["기사1", "0"]], spec()) == 1


def test_rows_by_two_breakdowns_are_told_apart_by_both():
    """Two at one depot are two rows: what is gone is the one with nothing."""
    was = [["동부", "a", "1"], ["동부", "b", "0"], ["서부", "a", "0"]]
    both = spec(dimensions=[DEPOT, EVERY])
    assert only_fewer(was, was[:1], both) == 2 and only_fewer(was, was[1:], both) == 0


def test_a_label_of_nothing_is_nothing_and_one_changed_is_another_table():
    """What a figure is called says nothing of its own; called otherwise, the rows are not those
    that were shown, and the answer stands."""
    few = {"when": {"figure": {"measure": 0, "op": "<", "value": 2}}, "label": "적음"}
    named = Measure.model_validate(
        {"label": "등급", "labels": {"branches": [few], "otherwise": "많음"}}
    )
    of = spec([COUNT, named])
    was = [["a", "3", "많음"], ["b", "0", "적음"]]
    assert only_fewer(was, was[:1], of) == 1
    assert only_fewer(was, [["a", "3", "적음"]], of) == 0


def test_the_mark_is_on_the_breakdown_that_lists_every_one():
    """A role shown before each name lists none: what is left out is left out of the names."""
    found, _ = asked(Reader(spec(dimensions=[ROLE, EVERY])))
    assert len(found.rows) == 8 and {r[0] for r in found.rows} == {"DR"}
    shown, every = found.spec.dimensions
    assert shown.unlisted is None and every.unlisted == Unlisted(column="role", values=["OF", "MG"])


@pytest.mark.parametrize(("mark", "queries"), [("rows_in", 1), ("unlisted", 2)])
def test_the_answer_stands_where_no_plan_is_made_of_what_is_asked_beside(
    monkeypatch, mark, queries
):
    """A plan that refuses the measuring, or the table without a kind, is no failure of an answer
    that is there."""
    made = path._more_compiled

    def refused(snapshot_, more, *rest, **options):
        marked = any(getattr(d, mark) for d in more.dimensions)
        return None if marked else made(snapshot_, more, *rest, **options)

    monkeypatch.setattr(path, "_more_compiled", refused)
    model = Reader(spec())
    found, ran = asked(model)
    stands(model, found, ran, queries)


def test_as_many_rows_and_groups_as_are_shown_are_all_of_them(monkeypatch):
    """Twenty of twenty are not cut: what is told apart of them is known."""
    monkeypatch.setattr(written_as, "ROWS_SHOWN", len(STAFF))
    shift = column("shift", "string", "dimension", values=[f"s{i}" for i in range(10)])
    known = snapshot([with_columns(shift), runs_table()], [DROVE])
    rows = {**ROWS, "x.staff": [(*r, f"s{i % 10}") for i, r in enumerate(STAFF)]}
    found, ran = asked(Reader(spec()), known, rows=rows)
    assert len(found.rows) == 8 and len(ran) == 3


def test_a_group_is_read_by_its_value_its_name_and_its_number_wherever_each_stands():
    """Beside a value its SQL may show whose number it is, or its name: a kind is never called by
    another's, nor counted by one."""
    by = [Dimension(table="x.staff", column=name, label=name) for name in ("number", "job", "role")]
    ready = path._Ready(
        sql="", checked_sql="", base_table="x.staff", notes=[], rows=lambda rows: (rows, []),
        kind_columns={"d0": "own"}, name_columns={"d0": "called", "d1": "called"},
    )  # fmt: skip
    row = ["7", "own", "칠", "1", "운전", "DR", "9"]
    [group] = path._as_groups(spec(dimensions=by), ready, [row])
    assert group == Group(("7", "1", "DR"), ("칠", "운전", None), 9)


def test_the_mark_makes_no_other_question_of_a_breakdown():
    """What a follow-up keeps, its order too, is told by what the rows are by: a table without a
    kind is by the same things, however either is called."""
    mark = {"unlisted": Unlisted(column="role", values=["OF"])}
    marked = EVERY.model_copy(update=mark | {"label": "운전원"})
    of = [spec(dimensions=[d]) for d in (EVERY, marked, BY_NAME, ROLE)]
    every, without, few, role = (dimension_of(s, 0) for s in of)
    assert every == without and len({every, few, role}) == 3
    # What each row is of is the same however many are shown, and whatever they show for none.
    blank = marked.model_copy(update={"blank": True})
    assert grain_of(blank) == grain_of(marked) == grain_of(EVERY) == grain_of(BY_NAME)
    assert grain_of(BY_NAME) != grain_of(ROLE)


def test_its_writer_is_not_shown_the_mark_of_one_breakdown_among_others():
    """Shown it, a writer would write it, or take a table of the drivers for the whole staff's."""
    mark = {"unlisted": Unlisted(column="role", values=["OF"])}
    shown = as_written(spec(dimensions=[ROLE, EVERY.model_copy(update=mark)]))
    assert shown == spec(dimensions=[ROLE, EVERY])


@pytest.mark.parametrize(
    "of",
    [
        {},
        {"label": "운전원"},
        {"via": [DROVE.id]},
        {"fill": True},
        {"fill": True, "blank": True},
        {"fill": True, "unlisted": Unlisted(column="role", values=["OF"])},
    ],
)
def test_a_breakdown_of_the_rows_within_is_read_as_the_column_it_is(of):
    """How its rows within are called or shown makes the drivers of a question no others."""
    within = BY_NAME.model_copy(update=of)
    over = Dimension(table="over", column="d0", label="기사")
    most = Measure(table="over", aggregation="max", column="m0", label="하루 최대")
    each = InnerQuery(measures=[COUNT], dimensions=[within])
    [read_by] = _read_through(spec([most], [over], period=None, over=each)).dimensions
    assert (read_by.table, read_by.column, read_by.via) == ("x.staff", "name", within.via)


def test_a_rule_is_read_beside_what_was_measured():
    """The document's words are sent with the kinds, and none where there is no rule."""
    model = Reader(spec())
    asked(model, ruled(LISTED))
    assert [r["says"] for r in sent(model)["rules"]] == [LISTED] and "told" not in sent(model)
    model = Reader(spec())
    asked(model)
    assert "rules" not in sent(model) and sent(model)["register"]["about"]


def test_two_tables_that_name_the_things_are_each_said_by_their_own_column():
    """Who drove and who repaired: the answer says where a thing left out was looked for."""
    fixes = runs_table("x.fixes", "정비")
    named = {"label": "정비사"}
    own = [c.model_copy(update=named) if c.name == "driver_id" else c for c in fixes.columns]
    fixes = fixes.model_copy(update={"columns": own})
    fixed = join("x.fixes", "x.staff", ("driver_id", "staff_id"))
    known = snapshot([staff_table(), runs_table(), fixes], [DROVE, fixed])
    repaired = Measure(table="x.fixes", aggregation="count", label="정비 건수")
    rows = {**ROWS, "x.fixes": [("f1", "d1", "o1", D(2026, 3, 5), "north", 1.0)]}
    found, _ = asked(Reader(spec([COUNT, repaired])), known, rows=rows)
    told = note_of(found).params
    assert (told["counted"], told["reference"]) == ("배송, 정비", "기사, 정비사")


def test_a_rule_that_lists_only_some_is_told_to_the_path_after():
    """A table a document narrows is not answered without its words, by a figure for everyone."""
    some = "기사별 표에는 이번 달에 배송한 기사만 싣는다."
    model = Reader(spec(dimensions=[BY_NAME]), listing=listed_as(only=["이번 달에 배송한 기사만"]))
    found, _ = asked(model, ruled(some))
    assert found.status == "not_answerable" and some in (found.message or "")
    assert model.kinds_read == [] and [f.code for f in found.fallthrough] == [RULE_UNHELD]


def test_what_is_measured_and_read_is_told_among_the_answers_own_steps():
    """The time of a query and of a reading is the answer's, by the names its other ones have."""
    plain, _ = asked(Reader(spec(dimensions=[BY_NAME])))
    found, ran = asked(Reader(spec()))
    assert len(ran) == 3 and {*found.elapsed_ms} == {*plain.elapsed_ms}
