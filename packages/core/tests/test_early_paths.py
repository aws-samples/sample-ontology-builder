"""After an answer a later path wrote, the later paths are begun beside the QuerySpec, which most
often hands such a question to them (answer._cascade). What is answered, and what is said of the
paths before it, is as it was when they waited for the QuerySpec's word. Synthetic tables only."""

import sys
import threading
import time
from pathlib import Path as File

import pytest

from core.query.answer import OUT_OF_TIME, SPEC_ASIDE, answer
from core.query.asked_outputs import AskedOutput
from core.query.engines import Authored
from core.query.path import Path, PathAnswer
from core.query.path_progress import doing
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import ColumnRef, Measure, Period, QuerySpec
from core.stopping import Cancelled, SetAside, answered_after, setting_aside, unwanted

sys.path.insert(0, str(File(__file__).parent))
from test_explore import ORDERS, QUESTION, SNAPSHOT, TODAY, TOTAL, Engine

BY_SQL = PreviousAnswer(question="before", engine="direct", sql=TOTAL)
BY_ONTOP = PreviousAnswer(question="before", engine="ontop", sql=TOTAL)
BY_SPEC = PreviousAnswer(question="before", engine="queryspec", sql=TOTAL)
HANDED = QuerySpec(answerable=False, refused_for="shape", unsupported="목록")
SUMMED = Measure(table=ORDERS, column="amount", aggregation="sum", label="total")


class Reader:
    """The QuerySpec's writer: it says `spec` when `before`, if any, lets it."""

    name = "test"

    def __init__(self, spec=HANDED, before=lambda: None):
        self.spec, self.before, self.saw = spec, before, None

    def author(self, request):
        self.saw = self.before()
        return Authored(self.spec, {"input": 1})


class Runs:
    """A later path, each of its runs kept with what it was given."""

    def __init__(self, engine="direct", rows=(("150",),), during=lambda: None, **given):
        self.engine, self.given, self.asked, self.begun = engine, given, [], threading.Event()
        self.rows, self.during = [list(r) for r in rows], during

    def __call__(self, question, seen, periods):
        self.asked.append((question, seen, periods))
        self.begun.set()
        self.during()
        said = {"status": "answered", "sql": TOTAL, "columns": ["total"], "rows": self.rows}
        return PathAnswer(**{**said, "tokens": {"input": 7}, **self.given})

    @property
    def path(self):
        return Path(self.engine, self)


def refused(engine="ontop", **more):
    return Runs(engine, status="not_answerable", rows=(), message="못 함", **more)


def asked(reader, *later, before=BY_SQL, **options):
    def ask():
        return answer(
            QUESTION,
            SNAPSHOT,
            client=None,
            model_id="m",
            run_sql=Engine(),
            today=TODAY,
            engine=reader,
            later=[run.path for run in later],
            **options,
        )

    if before is None:
        return ask()
    with following(before):
        return ask()


@pytest.mark.parametrize(
    "before, early", [(BY_SQL, True), (BY_ONTOP, True), (BY_SPEC, False), (None, False)]
)
def test_a_question_after_a_later_path_s_answer_has_them_begun_beside_the_queryspec(before, early):
    sparql, sql = refused(), Runs()

    def both():
        return sparql.begun.wait(5 if early else 0.05) and sql.begun.wait(5)

    reader = Reader(before=both)
    got = asked(reader, sparql, sql, before=before)
    assert bool(reader.saw) == early
    # Each is asked once, and all else is the same whenever it was begun.
    assert (got.status, got.engine, got.rows) == ("answered", "direct", [["150"]])
    assert [(f.engine, f.kind) for f in got.fallthrough][1:] == [("ontop", "not_answerable")]
    assert got.fallthrough[0].engine == "queryspec"
    for run in (sparql, sql):
        assert run.asked == [(QUESTION, SNAPSHOT, ())]
    assert got.tokens["input"] == 15


def test_one_of_no_path_here_is_any_question():
    # The path that wrote it is not among the ones asked after the QuerySpec now.
    sql = Runs()
    reader = Reader(before=lambda: sql.begun.wait(0.05))
    assert asked(reader, sql, before=BY_ONTOP).engine == "direct"
    assert reader.saw is False


def test_the_one_later_path_is_begun_beside_it_too():
    sql = Runs()
    reader = Reader(before=lambda: sql.begun.wait(5))
    got = asked(reader, sql)
    assert reader.saw is True and got.engine == "direct" and len(sql.asked) == 1


def test_what_the_queryspec_answers_itself_is_the_answer():
    ended = threading.Event()
    sql = Runs(rows=[["999"]], during=ended.set)
    reader = Reader(
        QuerySpec(answerable=True, measures=[SUMMED]), before=lambda: ended.wait(5) and None
    )
    got = asked(reader, sql)
    assert (got.status, got.engine, got.rows) == ("answered", "queryspec", [["150"]])
    assert got.fallthrough == []
    # What the other spent is this question's all the same.
    assert got.tokens["input"] == 8


def test_one_still_running_then_is_told_and_its_answer_is_not_waited_for():
    told, sql = [], None

    def until_told():
        for _ in range(1000):
            if unwanted():
                told.append(True)
                return
            time.sleep(0.005)

    sql = Runs(during=until_told)
    reader = Reader(QuerySpec(answerable=True, measures=[SUMMED]), before=lambda: sql.begun.wait(5))
    aside = SetAside()
    with setting_aside(aside):
        got = asked(reader, sql)
    assert got.engine == "queryspec" and got.tokens["input"] == 1
    assert aside.ended(5) and told == [True]


MARCH = Period(start="2025-03-01", end="2025-03-31", quote="3월")


def test_a_period_the_queryspec_read_is_told_to_paths_begun_again():
    period = MARCH.model_copy(update={"column": ColumnRef(table=ORDERS, column="order_no")})
    sql = Runs()
    reader = Reader(HANDED.model_copy(update={"period": period}), before=lambda: sql.begun.wait(5))
    got = asked(reader, sql)
    assert got.engine == "direct"
    (_, _, first), (_, _, then) = sql.asked
    assert first == () and [p.column for p in then] == [f"{ORDERS}.order_no"]
    # Both runs are billed, the one nobody read too.
    assert got.tokens["input"] == 15


@pytest.mark.parametrize("newer", [False, True])
def test_newer_data_found_since_has_them_begun_again(newer):
    def fresh(known):
        table, *rest = known.tables
        day = {"newest_date": "2025-12-31"} if newer else {}
        return known.model_copy(update={"tables": [table.model_copy(update=day), *rest]})

    sql = Runs()
    got = asked(Reader(before=lambda: sql.begun.wait(5)), sql, fresh=fresh)
    assert got.engine == "direct"
    # Measured again and found as it was, what they read is what they would be given.
    days = [seen.tables[0].newest_date for _, seen, _ in sql.asked]
    assert days == ([None, "2025-12-31"] if newer else [None])


def test_paths_the_queryspec_leaves_out_are_not_read():
    # A list each day: SPARQL has no value of that form, and is not asked for one (lean).
    amounts = AskedOutput(asked="amounts of each day", form="list")
    sparql, sql = Runs("ontop", rows=[["7"]]), Runs()
    reader = Reader(
        HANDED.model_copy(update={"outputs": [amounts]}), before=lambda: sparql.begun.wait(5)
    )
    got = asked(reader, sparql, sql, lean=True)
    assert (got.engine, got.rows) == ("direct", [["150"]])
    assert [f.engine for f in got.fallthrough] == ["queryspec", "ontop"]


@pytest.mark.parametrize("lean", [False, True])
def test_the_first_is_told_all_the_same_when_one_beside_it_has_answered(lean):
    ended, heard = threading.Event(), []

    def after_the_other():
        assert ended.wait(5)
        for _ in range(100):  # the other's end is said just after it
            if answered_after():
                break
            time.sleep(0.005)
        heard.append(answered_after())

    sparql = Runs("ontop", rows=[["7"]], during=after_the_other)
    got = asked(Reader(), sparql, Runs(during=ended.set), lean=lean)
    assert heard == [lean] and (got.engine, got.rows) == ("ontop", [["7"]])


def test_a_question_stopped_meanwhile_ends_once_what_it_began_has():
    ended = []

    def until_told():
        while not unwanted():
            time.sleep(0.005)
        ended.append(True)

    sql = Runs(during=until_told)

    def stop():
        sql.begun.wait(5)
        raise Cancelled()

    with pytest.raises(Cancelled):
        asked(Reader(before=stop), sql)
    assert ended == [True]


def test_none_is_begun_past_the_time_to_begin_them():
    sql = Runs()
    got = asked(Reader(before=lambda: sql.begun.wait(0.05)), sql, start_by=time.monotonic() - 1)
    assert sql.asked == [] and OUT_OF_TIME in [f.kind for f in got.fallthrough]


def test_with_the_queryspec_not_asked_they_are_begun_as_they_were():
    reader, sql = Reader(), Runs()
    got = asked(reader, sql, spec_aside=True)
    assert got.engine == "direct" and len(sql.asked) == 1
    assert [f.kind for f in got.fallthrough] == [SPEC_ASIDE]


def test_what_they_do_is_shown_only_once_the_queryspec_has_handed_the_question_over():
    seen, wrote, go_on = [], threading.Event(), threading.Event()

    def writing():
        doing("direct_write")
        wrote.set()
        assert go_on.wait(5)
        doing("direct_run")

    sql = Runs(during=writing)

    def reading():
        wrote.wait(5)
        seen.append("still reading")
        return True

    def tell(step):
        seen.append(step)
        if step == "direct_write":
            go_on.set()

    asked(Reader(before=reading), sql, on_step=tell)
    at = seen.index("still reading")
    assert not [s for s in seen[:at] if s.startswith("direct")]
    assert next(s for s in seen[at:] if s.startswith("direct")) == "direct_write"
