"""A table that lists every registered thing it is by, where the table that registers them holds
things of other kinds beside (query/roster_kinds.py), run on rows. A made-up haulier: twenty on
its staff, eight of whom drive; seven of those drove in March, one only in February."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryFailed, QueryResult, ScanStopped
from core.documents.evidence import GivenRule
from core.knowledge.model import CodeDomain, ValueLabel
from core.query import roster_kinds, whole_list
from core.query.engines import ReplayEngine
from core.query.firewall import DataScope, visible
from core.query.previous_answer import PreviousAnswer, following
from core.query.roster_kinds import (
    FEW,
    MOST_COLUMNS,
    TOOL,
    Group,
    kind_columns,
    left_of,
    only_fewer,
    told_apart,
)
from core.query.row_scope import RowScope, restricted_sql, restrictions
from core.query.spec import (
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
    Top,
    Unlisted,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_roster import where
from test_query_semantics import column, join, loaded, snapshot, table
from test_whole_list import Model, asked_of, codes, used, written
from trino_duckdb import to_duckdb

D = date
QUESTION = "2026년 3월 기사별 배송 건수를 보여 줘"
MARCH = Period(start=D(2026, 3, 1), end=D(2026, 3, 31), quote="2026년 3월")
LISTED = "기사별 표에는 모든 기사를 싣는다. 실적이 없는 기사는 0으로 적지 않고 비워 둔다."
ROLES = {"DR": "기사", "OF": "사무직", "MG": "관리자"}


def staff_table(role=None, **of):
    return table(
        "x.staff",
        [
            column("staff_id", "string", "identifier", label="사번"),
            column("name", "string", "attribute", label="이름", values=[n for _, n, *_ in STAFF]),
            role
            or column(
                *("role", "string", "code"),
                label="역할",
                values=list(ROLES),
                value_labels={v: ValueLabel(meaning=m) for v, m in ROLES.items()},
            ),
            column("joined", "date", "time", label="입사일"),
            column("grade", "int", "dimension", label="호봉", values=["1", "2"]),
        ],
        **{
            "role": "dimension",
            "label": "직원",
            "description": "회사에 등록된 직원 전체",
            "key_columns": ["staff_id"],
            "key_verified": True,
            "names": {"staff_id": "name"},
        }
        | of,
    )


def runs_table(name="x.runs", label="배송"):
    return table(
        name,
        [
            column("run_id", "string", "identifier"),
            column("driver_id", "string", "identifier", label="기사"),
            column("checker_id", "string", "identifier", label="검수자"),
            column("done_on", "date", "time"),
            column("zone", "string", "dimension", label="구역", values=["north", "south"]),
            column("boxes", "double", "measure", label="상자"),
        ],
        key_columns=["run_id"],
        key_verified=True,
        label=label,
    )


DRIVERS = [(f"d{i}", f"기사{i}", "DR", D(2020, 1, i), 1 + i % 2) for i in range(1, 9)]
OFFICE = [(f"o{i}", f"사무{i}", "OF", D(2021, 1, i), 1 + i % 2) for i in range(1, 10)]
MANAGERS = [(f"m{i}", f"관리{i}", "MG", D(2019, 1, i), 1 + i % 2) for i in range(1, 4)]
STAFF = [*DRIVERS, *OFFICE, *MANAGERS]
DROVE = join("x.runs", "x.staff", ("driver_id", "staff_id"))
CHECKED = join("x.runs", "x.staff", ("checker_id", "staff_id")).model_copy(update={"id": "checks"})
KNOWN = snapshot([staff_table(), runs_table()], [DROVE])


def runs(*more, zone="north"):
    """Seven drivers' runs in March, one more for each of them than for the next; the eighth
    driver's one in February. An office worker checked each, a manager one."""
    made = [
        (f"r{i}-{n}", f"d{i}", "o1", D(2026, 3, n + 1), zone, float(i))
        for i in range(1, 8)
        for n in range(9 - i)
    ]
    return [*made, ("r8", "d8", "m1", D(2026, 2, 3), zone, 8.0), *more]


ROWS = {"x.staff": STAFF, "x.runs": runs()}
COUNT = Measure(table="x.runs", aggregation="count", label="배송 건수")
BOXES = Measure(table="x.runs", aggregation="sum", column="boxes", label="상자 수")
BY_NAME = Dimension(table="x.staff", column="name", label="기사")
EVERY = BY_NAME.model_copy(update={"fill": True})
BY_ID = Dimension(table="x.runs", column="driver_id", label="기사", fill=True)
COUNTED = [[f"기사{i}", str(9 - i)] for i in range(1, 8)]
NOT_DRIVERS = {"called": "기사", "column": 1, "left_out": ["OF", "MG"]}
ALL_OF_THEM = {"called": "기사", "column": 0, "left_out": []}


def spec(measures=(COUNT,), dimensions=(EVERY,), period=MARCH, **fields) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[*measures],
        dimensions=[*dimensions],
        period=period,
        **fields,
    )


class Reader(Model):
    """Beside what Model does, reads which kinds the table is no table of as `kinds` (a tool
    input, a whole answer's blocks, or an error raised)."""

    def __init__(self, *specs, kinds=NOT_DRIVERS, **more):
        super().__init__(*specs, **more)
        self.kinds, self.kinds_read = kinds, []

    def converse(self, **request):
        choice = request.get("toolConfig", {}).get("toolChoice", {})
        if choice.get("tool", {}).get("name") != TOOL:
            return super().converse(**request)
        self.kinds_read.append(request)
        if isinstance(self.kinds, Exception):
            raise self.kinds
        given = self.kinds if isinstance(self.kinds, list) else [used(self.kinds, TOOL)]
        return {
            "output": {"message": {"content": given}},
            "usage": {"inputTokens": 100, "outputTokens": 10},
            "stopReason": "tool_use",
        }


def ruled(*rules, of=KNOWN):
    view = of.model_copy()
    view._document_rules = []
    for words in rules:
        given = GivenRule(says=words, document="배차 규정")
        given.groups = True
        view._document_rules.append(given)
    return view


def asked(model, view=KNOWN, *, question=QUESTION, rows=ROWS, **more):
    return asked_of(model, view, question=question, rows=rows, **more)


def with_nothing(found) -> int:
    figures = len(found.spec.measures)
    return sum(all(v in (None, "0", "0.0") for v in row[-figures:]) for row in found.rows)


def note_of(found, code="roster.never_named"):
    [told] = [n for n in found.notes if n.code == code]
    return told


# ----- What a table by driver lists -------------------------------------------------------


@pytest.mark.parametrize("rule", [LISTED, None], ids=["the document", "its writer"])
@pytest.mark.parametrize("by", [EVERY, BY_ID], ids=["name", "id"])
def test_only_what_the_table_is_of_is_listed_and_no_figure_changes(rule, by):
    """Twenty rows, thirteen with nothing, are eight, one with nothing."""
    fill = rule is None
    model = Reader(spec(dimensions=[by.model_copy(update={"fill": fill})]))
    view = ruled(rule) if rule else KNOWN
    found, ran = asked(model, view)
    assert found.status == "answered" and len(found.rows) == 8 and with_nothing(found) == 1
    empty = None if rule else "0"
    assert [[row[-2], row[-1]] for row in found.rows] == [*COUNTED, ["기사8", empty]]
    # The answer's own query (and the one listing every one), what was measured, and the last.
    assert len(ran) == (4 if rule else 3) and len(model.kinds_read) == 1
    assert len(model.read) == (1 if rule else 0) and len(model.wrote) == 1
    # Said once: what the word was read as, and who was left out.
    assert note_of(found).text == (
        "'기사'은(는) 직원 가운데 역할이(가) 기사인 항목으로 보았습니다. 기간과 상관없이 배송의 "
        "기사에서 찾을 수 없는 나머지 12개(사무직, 관리자)는 표에 싣지 않았습니다."
    )
    assert "roster.unlisted" not in codes(found)
    assert ("document.whole_list" in codes(found)) == (rule is not None)
    # The spec that ran is the answer's, and the SQL shown is what ran.
    [shown] = found.spec.dimensions
    assert shown.fill and shown.unlisted == Unlisted(column="role", values=["OF", "MG"])
    assert found.sql == ran[-1] and "review" in found.elapsed_ms and found.tokens["input"] > 100


def test_what_its_writer_listed_is_left_empty_as_the_rule_has_it_and_of_its_kind():
    model = Reader(spec())
    found, ran = asked(model, ruled(LISTED))
    assert found.rows == [*COUNTED, ["기사8", None]] and len(ran) == 4
    assert len(model.read) == len(model.kinds_read) == 1
    assert {"document.whole_list", "roster.every_blank"} <= {*codes(found)}
    [shown] = found.spec.dimensions
    assert shown.blank and shown.unlisted


def test_what_is_read_is_the_question_the_rules_and_what_was_measured():
    model = Reader(spec())
    asked(model, ruled(LISTED), answered=[{"term": "기사", "meaning": "배송하는 직원"}])
    [request] = model.kinds_read
    assert request["system"][0]["text"] == roster_kinds.system()
    assert json.loads(request["messages"][0]["content"][0]["text"]) == {
        "question": QUESTION,
        "told": [{"term": "기사", "meaning": "배송하는 직원"}],
        "by": ["기사"],
        "columns": ["기사", "배송 건수"],
        "rules": [{"says": LISTED, "document": "배차 규정"}],
        "register": {"table": "직원", "about": "회사에 등록된 직원 전체"},
        "records": [{"table": "배송", "names_it_by": "기사"}],
        "kinds": [
            {
                "number": 1,
                "column": "역할",
                "named": [{"value": "DR", "means": "기사", "registered": 8, "named": 8}],
                "never_named": [
                    {"value": "OF", "means": "사무직", "registered": 9},
                    {"value": "MG", "means": "관리자", "registered": 3},
                ],
            }
        ],
    }
    [tool] = request["toolConfig"]["tools"]
    schema = tool["toolSpec"]["inputSchema"]["json"]
    assert {*schema["required"]} == {*schema["properties"]} == {*NOT_DRIVERS}
    # What the listing's own reading is sent is what it was sent without the kinds.
    [listing] = model.read
    told = json.loads(listing["messages"][0]["content"][0]["text"])
    assert {*told} == {"question", "told", "by", "columns", "rules"}
    assert listing["system"][0]["text"] == whole_list.system()


def test_how_many_are_named_is_told_of_any_day_and_whatever_the_question_keeps():
    """One driver of eight drove in the north in March: the others drove at other times."""
    south = runs(zone="south")
    north = ("n1", "d1", "o1", D(2026, 3, 2), "north", 1.0)
    model = Reader(spec(filters=[where("x.runs", "zone", "north")]))
    question = "2026년 3월 north 구역의 기사별 배송 건수를 보여 줘"
    found, _ = asked(model, question=question, rows={**ROWS, "x.runs": [*south, north]})
    [told] = json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])["kinds"]
    assert told["named"] == [{"value": "DR", "means": "기사", "registered": 8, "named": 8}]
    assert len(found.rows) == 8 and with_nothing(found) == 7


def test_a_kind_is_said_by_its_code_list_and_one_of_none_beside_it():
    """A code whose names are another table's; two of the staff have no role yet, and stay."""
    role = column("role", "int", "code", label="직무", code_domain="roles")
    codes_of = {"DR": 1, "OF": 2, "MG": 3}
    roles = CodeDomain(
        id="roles", table="x.staff", code_column="role", label_column=None,
        values={"1": "기사", "2": "사무직", "3": "관리자"},
    )  # fmt: skip
    known = snapshot([staff_table(role), runs_table()], [DROVE])
    known = known.model_copy(update={"code_domains": [roles]})
    rows = [(i, n, codes_of[r], *rest) for i, n, r, *rest in STAFF]
    new = [("z1", "신입1", None, D(2026, 3, 1), 1), ("z2", "신입2", None, D(2026, 3, 1), 1)]
    model = Reader(spec(), kinds={"called": "기사", "column": 1, "left_out": ["2", "3"]})
    found, _ = asked(model, known, rows={**ROWS, "x.staff": [*rows, *new]})
    assert [row[0] for row in found.rows][7:] == ["기사8", "신입1", "신입2"]
    told = note_of(found)
    assert "직무이(가) 기사 또는 빈칸인" in told.text and "12개(사무직, 관리자)" in told.text


def test_a_kind_kept_as_a_number_is_said_by_the_name_of_what_it_refers_to():
    """The staff hold the number of their job; the jobs' own table says what each is."""
    jobs = table(
        "x.jobs",
        [column("job_id", "int", "identifier"), column("job", "string", "attribute")],
        role="dimension",
        key_columns=["job_id"],
        key_verified=True,
        names={"job_id": "job"},
    )
    job = column("role", "int", "identifier", label="직무", values=["1", "2", "3"])
    known = snapshot(
        [staff_table(job), runs_table(), jobs],
        [DROVE, join("x.staff", "x.jobs", ("role", "job_id"))],
    )
    of = {"DR": 1, "OF": 2, "MG": 3}
    rows = {
        **ROWS,
        "x.staff": [(i, n, of[r], *rest) for i, n, r, *rest in STAFF],
        "x.jobs": [(1, "운전기사"), (2, "사무"), (3, "소장")],
    }
    model = Reader(spec(), kinds={"called": "기사", "column": 1, "left_out": ["2", "3"]})
    found, _ = asked(model, known, rows=rows)
    [told] = json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])["kinds"]
    assert [k["means"] for k in (*told["named"], *told["never_named"])] == [
        "운전기사",
        "사무",
        "소장",
    ]
    assert len(found.rows) == 8 and "운전기사인" in note_of(found).text
    assert found.spec.dimensions[0].unlisted == Unlisted(column="role", values=["2", "3"])
    # One that refers to nothing named is a number, and tells no kind.
    bare = snapshot([staff_table(job), runs_table()], [DROVE])
    found, ran = asked(Reader(spec()), bare, rows=rows)
    assert len(found.rows) == 20 and len(ran) == 1


def test_figures_of_two_tables_name_the_things_by_either():
    """Who repaired a van drove none: a mechanic is named by the repairs alone."""
    fixes = runs_table("x.fixes", "정비")
    fixed = join("x.fixes", "x.staff", ("driver_id", "staff_id"))
    known = snapshot([staff_table(), runs_table(), fixes], [DROVE, fixed])
    repaired = Measure(table="x.fixes", aggregation="count", label="정비 건수")
    rows = {**ROWS, "x.fixes": [("f1", "m1", "o1", D(2026, 3, 5), "north", 1.0)]}
    model = Reader(spec([COUNT, repaired]), kinds=NOT_DRIVERS | {"left_out": ["OF"]})
    found, _ = asked(model, known, rows=rows, question="2026년 3월 기사별 배송과 정비 건수")
    [told] = json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])["kinds"]
    assert [k["value"] for k in told["never_named"]] == ["OF"]
    assert {k["value"]: k["named"] for k in told["named"]} == {"DR": 8, "MG": 1}
    assert len(found.rows) == 11 and ["관리1", "0", "1"] in found.rows
    assert "배송, 정비의 기사" in note_of(found).text


def test_a_table_over_what_each_day_came_to_is_of_the_same_things():
    """The most each driver did in a day: every one of the staff, or of the drivers."""
    each = InnerQuery(
        measures=[COUNT],
        dimensions=[
            BY_NAME,
            Dimension(table="x.runs", column="done_on", label="날", time_grain="day"),
        ],
        period=MARCH,
    )
    most = Measure(table="over", aggregation="max", column="m0", label="하루 최대")
    of = Dimension(table="over", column="d0", label="기사", fill=True)
    model = Reader(spec([most], [of], period=None, over=each))
    found, ran = asked(model, question="2026년 3월 기사별 하루 최대 배송 건수")
    assert len(ran) == 3 and len(found.rows) == 8 and with_nothing(found) == 1


# ----- By the relationship asked, of the rows its asker may read ----------------------------


def test_who_is_named_another_way_is_not_named_by_the_one_asked():
    """The same runs name who drove and who checked them: a table by driver is told of the first."""
    known = snapshot([staff_table(), runs_table()], [DROVE, CHECKED])
    drivers = EVERY.model_copy(update={"via": [DROVE.id]})
    model = Reader(spec(dimensions=[drivers]))
    found, ran = asked(model, known)
    assert len(found.rows) == 8 and "checker_id" not in ran[1]
    # By who checked: an office worker and a manager did, and it is the drivers that never did.
    checkers = EVERY.model_copy(update={"via": ["checks"], "label": "검수자"})
    never = {"called": "검수자", "column": 1, "left_out": ["DR"]}
    model = Reader(spec(dimensions=[checkers]), kinds=never)
    found, _ = asked(model, known, question="2026년 3월 검수자별 배송 건수를 보여 줘")
    [told] = json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])["kinds"]
    assert {k["value"]: k["named"] for k in told["named"]} == {"MG": 1, "OF": 1}
    assert len(found.rows) == 12 and note_of(found).params["reference"] == "검수자"


def kept_to(scope: DataScope, known=KNOWN, rows=ROWS):
    """What a person of `scope` is asked on, and what runs their SQL over the rows they read."""
    db, ran = loaded(known, rows), []
    places = {t.id: (t.database, t.name) for t in known.tables}
    held, _ = restrictions(known, scope.rows)

    def run_sql(table_: str, sql: str, *checked, **options) -> QueryResult:
        ran.append(sql)
        read = db.execute(to_duckdb(restricted_sql(sql, places, held)))
        found = [[None if v is None else str(v) for v in r] for r in read.fetchall()]
        return QueryResult([c[0] for c in read.description], found, 0)

    return visible(known, scope), run_sql, ran


def test_what_is_told_and_said_is_of_the_rows_its_asker_may_read():
    """Of the south alone they read, where two drivers drove: nothing says that others did, or how
    many runs there are."""
    south = [
        ("s1", "d1", "o1", D(2026, 3, 2), "south", 1.0),
        ("s2", "d2", "o1", D(2026, 3, 3), "south", 1.0),
    ]
    rows = {**ROWS, "x.runs": runs(("x1", "m1", "o1", D(2026, 3, 9), "north", 1.0), *south)}
    only = DataScope(rows=(RowScope(values=frozenset({"south"}), table="x.runs", column="zone"),))
    view, run_sql, ran = kept_to(only, rows=rows)
    model = Reader(spec())
    found, _ = asked(model, view, run_sql=run_sql)
    [told] = json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])["kinds"]
    assert told["named"] == [{"value": "DR", "means": "기사", "registered": 8, "named": 2}]
    # (A manager drove once in the north: to them, none did.)
    assert [k["value"] for k in told["never_named"]] == ["OF", "MG"]
    assert len(ran) == 3 and len(found.rows) == 8 and with_nothing(found) == 6
    assert note_of(found).params["n"] == 12
    # Of someone who reads every row, a kind one of whom drove once is one the runs name.
    model = Reader(spec(), kinds=NOT_DRIVERS | {"left_out": ["OF"]})
    found, _ = asked(model, rows=rows)
    assert len(found.rows) == 11 and note_of(found).params["n"] == 9


def test_what_is_registered_is_told_of_the_rows_its_asker_may_read():
    """Of part of the staff they read, no number told or said is of the others."""
    few = DataScope(rows=(RowScope(values=frozenset({"1"}), table="x.staff", column="grade"),))
    view, run_sql, _ = kept_to(few)
    model = Reader(spec())
    found, _ = asked(model, view, run_sql=run_sql)
    [told] = json.loads(model.kinds_read[0]["messages"][0]["content"][0]["text"])["kinds"]
    assert told["named"] == [{"value": "DR", "means": "기사", "registered": 4, "named": 4}]
    assert {k["value"]: k["registered"] for k in told["never_named"]} == {"OF": 4, "MG": 1}
    assert len(found.rows) == 4 and note_of(found).params["n"] == 5


# ----- What stands as it was ----------------------------------------------------------------


def stands(model, found, ran, queries, rows=20):
    """The answer as it was, by so many queries, with nothing said of any kind."""
    assert found.status == "answered" and len(found.rows) == rows and len(ran) == queries
    assert not {"roster.never_named", "roster.unlisted"} & {*codes(found)}
    assert all(d.unlisted is None for d in found.spec.dimensions)


@pytest.mark.parametrize("daily", [False, True])
def test_a_table_every_kind_of_which_was_named_once_stands(daily):
    """A shop closed for years has old records, and so has every kind here: nothing is read. Of a
    table kept by the day they are looked for on every one, not on the newest it is read by."""
    old = [
        ("a1", "o3", "o1", D(2015, 6, 1), "north", 1.0),
        ("a2", "m2", "o1", D(2014, 6, 1), "north", 1.0),
    ]
    known, rows = KNOWN, runs(*old)
    if daily:
        kept = runs_table()
        day = column("day", "string", "time", partition_key=True)
        by_day = {"temporal_partition_keys": ["day"], "latest_partition": {"day": "2026-03-31"}}
        kept = kept.model_copy(update={"columns": [*kept.columns, day], **by_day})
        known, rows = snapshot([staff_table(), kept], [DROVE]), [(*r, str(r[3])) for r in rows]
    model = Reader(spec())
    found, ran = asked(model, known, rows={**ROWS, "x.runs": rows})
    stands(model, found, ran, 2)
    assert model.kinds_read == []
    # But for those old ones, the kinds are told apart.
    model = Reader(spec())
    found, _ = asked(model, known, rows={**ROWS, "x.runs": rows[:-2]})
    assert len(model.kinds_read) == 1 and len(found.rows) == 8


def test_a_kind_never_named_that_the_table_is_of_all_the_same_stands():
    """The shops of a region opened last week have sold nothing, and are shops."""
    region = column("role", "string", "dimension", label="지역", values=["DR", "OF", "MG"])
    known = snapshot([staff_table(region, label="매장"), runs_table()], [DROVE])
    model = Reader(spec(), kinds=ALL_OF_THEM)
    found, ran = asked(model, known)
    stands(model, found, ran, 2)
    assert len(model.kinds_read) == 1 and with_nothing(found) == 13


@pytest.mark.parametrize(
    "role",
    [
        # A role of values the catalog does not know, one that tells one from another, a number.
        column("role", "string", "attribute", label="역할"),
        column("role", "string", "identifier", label="역할", values=list(ROLES)),
        column("role", "string", "measure", label="역할", values=list(ROLES)),
        column("role", "string", "time", label="역할", values=list(ROLES)),
        # Every one of them of the same.
        column("role", "string", "code", label="역할", values=["DR"]),
    ],
)
def test_a_table_registered_by_no_kinds_stands(role):
    model = Reader(spec())
    known = snapshot([staff_table(role), runs_table()], [DROVE])
    found, ran = asked(model, known)
    stands(model, found, ran, 1)
    assert model.kinds_read == []


def test_a_role_kept_in_another_table_leaves_the_table_as_it_is():
    """Whoever may be of several kinds: the table registering them says none of it."""
    plays = table(
        "x.plays",
        [
            column("staff_id", "string", "identifier"),
            column("role", "string", "code", values=list(ROLES)),
        ],
        key_columns=["staff_id", "role"],
        key_verified=True,
    )
    plain = column("role", "string", "attribute", label="역할")
    known = snapshot(
        [staff_table(plain), runs_table(), plays],
        [DROVE, join("x.plays", "x.staff", ("staff_id", "staff_id"))],
    )
    rows = {**ROWS, "x.plays": [(i, r) for i, _, r, *_ in STAFF] + [("d1", "OF")]}
    model = Reader(spec())
    found, ran = asked(model, known, rows=rows)
    stands(model, found, ran, 1)


@pytest.mark.parametrize(
    ("fields", "queries", "rows"),
    [
        # Of the first few alone; by day; of the staff themselves; by what several share.
        ({"top": Top(n=5)}, 1, 5),
        ({"top": Top(n=5, lowest=True)}, 1, 5),
        ({"offset": 2}, 1, 18),
        (
            {
                "dimensions": [
                    Dimension(
                        table="x.runs", column="done_on", label="날", time_grain="day", fill=True
                    )
                ]
            },
            1,
            31,
        ),
        (
            {
                "measures": [
                    Measure(
                        table="x.staff",
                        aggregation="count",
                        label="운전",
                        filters=[where("x.staff", "role", "DR")],
                    )
                ],
                "dimensions": [
                    Dimension(table="x.staff", column="staff_id", label="사번", fill=True)
                ],
                "period": None,
            },
            1,
            20,
        ),
        (
            {"dimensions": [Dimension(table="x.staff", column="role", label="역할", fill=True)]},
            1,
            3,
        ),
    ],
)
def test_a_table_that_is_not_of_each_registered_thing_stands(fields, queries, rows):
    model = Reader(spec(**fields))
    found, ran = asked(model, check=False)
    stands(model, found, ran, queries, rows)
    assert model.kinds_read == []


@pytest.mark.parametrize("fill", [True, False])
def test_a_table_with_few_or_none_empty_is_asked_nothing_more(fill):
    """The queries and the requests of such a question are those it had."""
    for left in range(FEW + 1):
        rows = {**ROWS, "x.staff": [*DRIVERS[:7], *OFFICE[:left]]}
        model = Reader(spec(dimensions=[BY_NAME.model_copy(update={"fill": fill})]))
        found, ran = asked(model, rows={**rows, "x.runs": runs()[:-1]})
        stands(model, found, ran, 1, 7 + (left if fill else 0))
        assert model.kinds_read == [] and model.read == []


def test_a_question_that_says_which_kind_itself_stands():
    drivers = where("x.staff", "role", "DR")
    model = Reader(spec(filters=[drivers]))
    question = "2026년 3월 역할이 DR인 직원별 배송 건수를 보여 줘"
    seldom = [r for r in runs() if r[1] in ("d1", "d2")]
    found, ran = asked(model, question=question, rows={**ROWS, "x.runs": seldom})
    stands(model, found, ran, 1, 8)
    assert with_nothing(found) == 6 and model.kinds_read == []


MALFORMED = [
    ALL_OF_THEM,
    NOT_DRIVERS | {"column": 0},
    NOT_DRIVERS | {"column": 2},
    NOT_DRIVERS | {"column": "1"},
    NOT_DRIVERS | {"left_out": []},
    # A kind that was named, or one nobody registered, is none to leave out.
    NOT_DRIVERS | {"left_out": ["OF", "DR"]},
    NOT_DRIVERS | {"left_out": ["XX"]},
    NOT_DRIVERS | {"left_out": "OF"},
    # By a word that is nowhere in the question, the rules or the table.
    NOT_DRIVERS | {"called": "운전원"},
    NOT_DRIVERS | {"called": " "},
    {"column": 1, "left_out": ["OF"]},
    {},
    [{"text": "OF"}],
    [used(NOT_DRIVERS, TOOL), used(NOT_DRIVERS, TOOL)],
    [used(NOT_DRIVERS, "record_listing")],
    RuntimeError("model down"),
]


@pytest.mark.parametrize("kinds", MALFORMED)
def test_the_answer_stands_where_no_kind_is_read_as_left_out(kinds):
    model = Reader(spec(), kinds=kinds)
    found, ran = asked(model)
    stands(model, found, ran, 2)
    assert len(model.kinds_read) == 1


@pytest.mark.parametrize("at", [2, 3])
@pytest.mark.parametrize("error", [QueryFailed("no"), ScanStopped("stopped", 1)])
def test_the_answer_stands_where_a_query_beside_it_fails(at, error):
    db, ran = loaded(KNOWN, ROWS), []

    def run_sql(table_: str, sql: str, *checked, **options) -> QueryResult:
        ran.append(sql)
        if len(ran) == at:
            raise error
        read = db.execute(to_duckdb(sql))
        return QueryResult(
            [c[0] for c in read.description],
            [[None if v is None else str(v) for v in r] for r in read.fetchall()],
            0,
        )

    model = Reader(spec())
    found, _ = asked(model, run_sql=run_sql)
    stands(model, found, ran, at)


def test_the_answer_stands_where_measuring_would_read_past_the_questions_budget(monkeypatch):
    from core.query import answer as path

    real = path.estimate

    class Over:
        refusing_bytes = path.QUESTION_SCAN_BUDGET_BYTES + 1

    def sized(source, sql):
        return Over() if "EXISTS" in sql else real(source, sql)

    monkeypatch.setattr(path, "estimate", sized)
    model = Reader(spec())
    found, ran = asked(model)
    stands(model, found, ran, 1)


def test_the_answer_stands_where_a_figure_would_change(monkeypatch):
    """What is told apart is what is shown: a query whose rows are otherwise is not taken."""
    db, ran = loaded(KNOWN, ROWS), []

    def run_sql(table_: str, sql: str, *checked, **options) -> QueryResult:
        ran.append(sql)
        if len(ran) == 3:  # a run came in between
            db.execute(
                "INSERT INTO x.runs VALUES ('new', 'd7', 'o1', DATE '2026-03-30', 'north', 1.0)"
            )
        read = db.execute(to_duckdb(sql))
        return QueryResult(
            [c[0] for c in read.description],
            [[None if v is None else str(v) for v in r] for r in read.fetchall()],
            0,
        )

    model = Reader(spec())
    found, _ = asked(model, run_sql=run_sql)
    stands(model, found, ran, 3)
    assert ["기사7", "2"] in found.rows


# ----- Asked again, and asked on ------------------------------------------------------------


def test_an_answer_run_again_leaves_out_the_kind_and_never_a_run():
    """An office worker drove since: that run is counted, and its driver shown."""
    first, _ = asked(Reader(spec()))
    later = {**ROWS, "x.runs": runs(("n1", "o5", "o1", D(2026, 3, 20), "north", 1.0))}
    model = Reader(spec())
    again, ran = asked(model, engine=ReplayEngine(first.spec), rows=later)
    assert again.rows == [*COUNTED, ["사무5", "1"], ["기사8", "0"]]
    assert len(ran) == 1 and model.kinds_read == [] and "roster.never_named" not in codes(again)
    assert note_of(again, "roster.unlisted").text == (
        "직원 가운데 역할이(가) 사무직, 관리자인 항목은 맞는 행이 없으면 표에 싣지 않았습니다."
    )


def before(answered) -> PreviousAnswer:
    return PreviousAnswer(
        question=QUESTION, engine="queryspec", sql=answered.sql, spec=answered.spec,
        columns=tuple(answered.columns), tables=frozenset({"x.runs", "x.staff"}),
    )  # fmt: skip


def test_a_follow_up_is_read_with_its_own_words_and_its_writer_never_sees_the_mark():
    first, _ = asked(Reader(spec()))
    model = Reader(written(spec()) | {"edits_previous": True, "changed": []}, kinds=ALL_OF_THEM)
    with following(before(first)):
        found, ran = asked(model, question="2026년 3월 나머지 직원도 모두 보여 줘")
    stands(model, found, ran, 2)
    assert len(model.kinds_read) == 1
    wrote = json.dumps(model.wrote[0], ensure_ascii=False)
    assert '\\"fill\\": true' in wrote and "unlisted" not in wrote
    # Of the same drivers in another month, it is read to be of them again.
    february = MARCH.model_copy(
        update={"start": D(2026, 2, 1), "end": D(2026, 2, 28), "quote": "2026년 2월"}
    )
    model = Reader(written(spec(period=february)) | {"edits_previous": True, "changed": []})
    with following(before(first)):
        found, _ = asked(model, question="2026년 2월 기사별 배송 건수는?")
    assert len(found.rows) == 8 and with_nothing(found) == 7


def test_one_doubted_is_sent_back_as_it_was_written():
    doubt = {"answers": False, "problem": "the runs are of every month", "kind": "figure"}
    model = Reader(spec(), spec(), reviews=[doubt, doubt])
    found, _ = asked(model, ruled(LISTED))
    assert found.status == "answered" and len(found.rows) == 8
    assert len(model.wrote) == 2 and "unlisted" not in json.dumps(model.wrote[1])
    assert any("역할" in told for told in model.reviewed[0]["notes"])


def test_figures_made_of_the_others_and_groups_kept_by_theirs_are_the_same():
    """A share of all the runs, a place among the rows, and those under five runs: no row of a
    driver changes."""
    share = Measure(label="비중", derive=Derived(op="share", of=0))
    place = Measure(label="순위", derive=Derived(op="rank", of=0, lowest=False))
    model = Reader(spec([COUNT, share, place]))
    found, _ = asked(model, question="2026년 3월 기사별 배송 건수와 비중, 순위")
    assert [r[:2] + r[3:] for r in found.rows] == [
        *([*row, str(at)] for at, row in enumerate(COUNTED, 1)),
        ["기사8", "0", "8"],
    ]
    few = MeasureCompare(measure=0, op="<", value=5)
    model = Reader(spec(compare=[few]))
    found, _ = asked(model, question="2026년 3월 배송이 5건보다 적은 기사별 배송 건수")
    assert [r[0] for r in found.rows] == ["기사5", "기사6", "기사7", "기사8"]
    # Where a row's place among the rows is of how many there are, the answer stands.
    part = Measure(label="위치", derive=Derived(op="percent_rank", of=0, lowest=False))
    model = Reader(spec([COUNT, part]))
    found, ran = asked(model, question="2026년 3월 기사별 배송 건수와 백분위")
    stands(model, found, ran, 3)


# ----- What is told apart, and what is held to it -------------------------------------------


def roster_of(known=KNOWN, spec_=None):
    from core.query.plan import compile_plan

    return compile_plan(known, spec_ or spec(), today_is=D(2026, 9, 27)).bound.roster


def groups(*each):
    """Of one column, as (its value, whether they are named, how many there are)."""
    said_as = {True: roster_kinds.NAMED, False: "없음"}
    return [Group((value, said_as[named]), (None, None), n) for value, named, n in each]


def test_kinds_are_told_by_a_column_several_share():
    role = column("role", "string", "code", values=list(ROLES))
    [found] = told_apart(
        [role], groups(("DR", True, 7), ("DR", False, 1), ("OF", False, 9), (None, False, 2))
    )
    assert [(k.value, k.registered, k.named) for k in found.kinds] == [("OF", 9, 0), ("DR", 8, 7)]
    assert [k.value for k in found.never] == ["OF"] and found.empty == 2
    # Nearly a value each, one kind, every one of them named, or none: no kind is told from another.
    for none_told in (
        [(f"v{i}", i > 0, 1) for i in range(4)],
        [("DR", True, 8)],
        [("DR", True, 8), ("OF", True, 9)],
        [("DR", False, 8), ("OF", False, 9)],
    ):
        assert told_apart([role], groups(*none_told)) == []
    # What a column writes for no value is none of its kinds.
    marked = role.model_copy(update={"no_value_marker": "-"})
    assert told_apart([marked], groups(("DR", True, 8), ("-", False, 9))) == []


def test_the_columns_read_are_those_of_a_kind():
    assert [c.name for c in kind_columns(KNOWN, roster_of())] == ["role"]
    held = roster_of(spec_=spec(filters=[where("x.staff", "role", "DR")]))
    assert kind_columns(KNOWN, held) == []
    # No more of them than one query reads, those said to be codes before what is only told.
    told = [column(f"t{i}", "string", "attribute", values=["a", "b"]) for i in range(9)]
    wide = staff_table()
    wide = wide.model_copy(update={"columns": [*told, *wide.columns]})
    known = snapshot([wide, runs_table()], [DROVE])
    names = [c.name for c in kind_columns(known, roster_of(known))]
    assert names == ["role", *(f"t{i}" for i in range(MOST_COLUMNS - 1))]


def test_a_role_shown_beside_each_is_a_kind_of_theirs_all_the_same():
    role = Dimension(table="x.staff", column="role", label="역할")
    found, _ = asked(Reader(spec(dimensions=[EVERY, role])))
    assert len(found.rows) == 8 and {r[1] for r in found.rows} == {"DR"}
    assert found.spec.dimensions[0].unlisted and found.spec.dimensions[1].unlisted is None


def test_what_is_more_than_one_query_shows_is_not_measured(monkeypatch):
    """Of groups past those shown some are cut, and what is not among them is not known: here
    twenty, of a table of the nine whose grade is asked."""
    from core.query import spec as written_as

    monkeypatch.setattr(written_as, "ROWS_SHOWN", 12)
    shift = column("shift", "string", "dimension", values=[f"s{i}" for i in range(10)])
    register = staff_table()
    register = register.model_copy(update={"columns": [*register.columns, shift]})
    rows = {**ROWS, "x.staff": [(*r, f"s{i % 10}") for i, r in enumerate(STAFF)]}
    model = Reader(spec(filters=[where("x.staff", "grade", "1")]))
    question = "2026년 3월 호봉이 1인 기사별 배송 건수를 보여 줘"
    known = snapshot([register, runs_table()], [DROVE])
    found, ran = asked(model, known, question=question, rows=rows)
    stands(model, found, ran, 2, 9)
    assert model.kinds_read == [] and "EXISTS" in ran[1]


@pytest.mark.parametrize(
    "of",
    [
        # Named by no one key, or by none that was counted to be one; and by a name no one knows
        # to be that of each.
        {"key_columns": ["staff_id", "grade"]},
        {"key_verified": False},
        {"names": {}},
    ],
)
def test_a_register_of_no_one_key_is_not_measured(of):
    known = snapshot([staff_table(**of), runs_table()], [DROVE])
    model = Reader(spec())
    found, ran = asked(model, known)
    stands(model, found, ran, 1)
    assert model.kinds_read == []


def test_a_row_more_or_a_figure_changed_is_not_the_same_table():
    was = [["a", "2", "1.5"], ["b", "1", "2.5"], ["c", "0", None], ["d", None, "0.0"]]
    two = spec([COUNT, BOXES])
    assert only_fewer(was, was[:3], two) == 1 and only_fewer(was, was[:2], two) == 2
    assert only_fewer(was, [["a", "2", "1.5000000000001"], was[1]], two) == 2
    for otherwise in (
        was,
        was[1:],  # one with figures gone
        [["a", "3", "1.5"], was[1]],
        [["a", None, "1.5"], was[1]],
        [*was[:2], ["e", None, None]],  # one that was not there
        [was[0], was[0], was[1]],
    ):
        assert only_fewer(was, otherwise, two) == 0


def test_a_word_is_held_to_what_was_read():
    role = column("role", "string", "code", values=list(ROLES))
    [found] = told_apart([role], groups(("DR", True, 8), ("OF", False, 9)))

    def read(**given):
        call = {"called": "Driver", "column": 1, "left_out": ["OF"]} | given
        return left_of(
            {"output": {"message": {"content": [used(call, TOOL)]}}}, [found], "by driver"
        )

    left = read()
    assert left is not None and (left.values, left.called) == (("OF",), "Driver")
    assert read(called="courier") is None
    for response in ({}, {"output": {}}, {"output": {"message": {"content": ["text"]}}}):
        assert left_of(response, [found], "by driver") is None
