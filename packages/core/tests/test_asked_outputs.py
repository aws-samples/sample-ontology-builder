"""The answer has the shape the question asked for, and nothing it did not ask
(query/asked_outputs.py). A writer of its own query records each output the question
asks for (its words, its form, whether an id itself was asked, the output showing it);
what ran is held to that record: an output not shown, or not in its form, goes back to
the writer once, then is said (the QuerySpec's result too, its writer's record held as
the others'); a key's name or a code's label goes only beside an asked
thing's column. Joined text and a JSON array are two forms, each held to its own
(2026-12-10, museum_6). Synthetic tables; the model and the paths are fakes."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_key_names import GROUPED, KNOWN
from test_query import SNAPSHOT as SALES_KNOWN
from test_query import FakeModel, by_country, result_rows, told
from test_query_semantics import column
from test_sparql_loop import AMOUNT, SNAPSHOT, Model
from test_told_parts import HELD, UNFILTERED
from test_told_parts import _direct as _told_direct

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import table_class
from core.query.answer import ASKED_UNSHOWN, answer
from core.query.asked_outputs import UNSHOWN_SAID, AskedOutput, labelled, sent_back, unshown
from core.query.direct import WrittenSql, answer_directly
from core.query.joined_text import in_spec, in_sql
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer
from core.query.sparql import projected, to_sparql
from core.query.spec import Measure


def out(asked, column, form="value", **more):
    return AskedOutput(asked=asked, column=column, form=form, **more)


def test_an_output_no_column_shows_or_not_in_its_form_is_unshown_and_named_back():
    asked = [out("container ID", "container"), out("alert types", "alerts", "list")]
    # A list asked, a string of joined values shown (its engine type says varchar).
    missed = unshown(asked, ["Container", "alerts"], ("varchar", "varchar"), [["C1", "a, b"]])
    assert [(u.output.asked, u.why) for u in missed] == [("alert types", "form")]
    # A list is one JSON array: an engine's array comes back unquoted, a value holding a
    # comma no longer told from two.
    assert unshown(asked, ["container", "alerts"], ("varchar", "json"), [["C1", '["a","b"]']]) == []
    missed = unshown(asked, ["container", "alerts"], ("varchar", "array"), [["C1", "[a, b]"]])
    assert [u.why for u in missed] == ["form"]
    assert "JSON" in sent_back(missed)
    # No type told: the values say it.
    assert unshown(asked, ["container", "alerts"], (), [["C1", '["a, b"]']]) == []
    assert [u.why for u in unshown(asked, ["container", "alerts"], (), [["C1", "[a, b]"]])] == [
        "form"
    ]
    assert [u.why for u in unshown(asked, ["container"], ())] == ["missing"]
    told = sent_back(unshown(asked, ["container"], ()))
    assert "alert types" in told and "'alerts'" in told


def test_an_object_is_one_json_or_map_cell_holding_the_keys_the_person_named():
    asked = [out("profile", "p", "object", keys=["id", "score"])]
    assert unshown(asked, ["p"], ("json",), [['{"id": 1, "score": 2}']]) == []
    assert [u.why for u in unshown(asked, ["p"], ("json",), [['{"id": 1}']])] == ["keys"]
    assert unshown(asked, ["p"], ("map",), [["{id=1, score=2}"]]) == []
    assert [u.why for u in unshown(asked, ["p", "q"], ("bigint", "x"), [["1", "2"]])] == ["form"]


def test_names_and_labels_go_beside_an_asked_thing_only_once_a_record_is_kept():
    columns = ["audio_id", "maker", "country"]
    asked = [
        out("audio ID", "audio_id", identifier=True),
        out("maker name", "maker"),
        out("country", "country"),
    ]
    assert labelled(asked, columns) == {1, 2}
    assert labelled([], columns) is None  # nothing recorded: as before


def _through(outputs, unshown_words=(), more=(), known=KNOWN):
    def run_sql(table_id, query, *_):
        if table_id == "dw.genre":
            return QueryResult(["key", "name"], [["13", "New"]], 0)
        return QueryResult(["genre_id", "rentals"], [["13", "8"]], 0)

    first = AnswerPath(
        engine="ontop",
        run=lambda q, s, p: PathAnswer(
            status="answered",
            sql=GROUPED,
            columns=["genre_id", "rentals"],
            rows=[["13", "8"]],
            outputs=outputs,
            unshown=list(unshown_words),
        ),
    )
    return answer(
        "장르별 대여 횟수", known, client=FakeModel({"answerable": False, "unsupported": "x",
                                               "reason": "표현 못 함"}),
        model_id="m", run_sql=run_sql, today=date(2026, 10, 26), later=[first, *more],
    )  # fmt: skip


def test_a_key_asked_as_an_id_gets_no_name_and_a_thing_asked_by_its_key_does():
    as_id = _through([out("genre ID", "genre_id", identifier=True), out("rentals", "rentals")])
    assert as_id.status == "answered" and as_id.columns == ["genre_id", "rentals"]
    as_thing = _through([out("genre", "genre_id"), out("rentals", "rentals")])
    assert as_thing.columns == ["genre_id", "장르 이름", "rentals"]
    unasked = _through([out("rentals", "rentals")])
    assert unasked.columns == ["genre_id", "rentals"]


@pytest.mark.parametrize(
    ("words", "named"),
    [
        ("장르별", True),
        ("each genre", True),
        ("genre", True),  # a part of the key's name, and the table's own
        ("genre ID", False),
        ("the genre_id", False),
        ("ID", False),  # a part of the key's name alone
        ("장르 코드별", False),
        ("코드", False),
        ("", False),  # of whose words nothing is known
    ],
)
def test_a_key_recorded_as_an_id_is_one_asked_for_only_where_the_words_say_the_key(words, named):
    """Shown by store, an answer was recorded as asked for the store's code, a code being what
    its query shows, and held codes alone (2026-12-31)."""
    known = KNOWN.model_copy(deep=True)
    [key] = [c for c in known.table("dw.genre").columns if c.name == "genre_id"]
    key.label, key.synonyms = "장르 코드", ["genre code"]
    said = _through(
        [out(words, "genre_id", identifier=True), out("rentals", "rentals")], known=known
    )
    assert said.status == "answered"
    beside = ["장르 이름"] if named else []
    assert said.columns == ["genre_id", *beside, "rentals"]


@pytest.mark.parametrize(
    ("asked", "called", "named"),
    [
        # The key's column is called as its thing is.
        ([out("장르별", "genre_id", identifier=True)], {"dw.genre.genre_id": "장르"}, True),
        # A part of the key's name, and the name of the column that names it.
        (
            [out("title", "genre_id", identifier=True)],
            {"dw.genre.genre_id": "title code", "dw.genre.name": "title"},
            True,
        ),
        # Another column of the thing is not its key.
        ([out("장르의 연령대", "genre_id", identifier=True)], {"dw.genre.age": "연령대"}, True),
        # What the counted rows' own column of the key is called is the key's name too.
        (
            [out("분류 번호별", "genre_id", identifier=True)],
            {"dw.item_genre.genre_id": "분류 번호"},
            False,
        ),
        # One of the two asked by this column is the id.
        (
            [
                out("장르별", "genre_id", identifier=True),
                out("genre ID", "genre_id", identifier=True),
            ],
            {},
            False,
        ),
        # Recorded as the thing, it is one by whatever words.
        ([out("genre ID", "genre_id")], {}, True),
    ],
)
def test_the_words_say_the_key_by_what_the_knowledge_calls_it_and_not_its_thing(
    asked, called, named
):
    known = KNOWN.model_copy(deep=True)
    known.table("dw.genre").columns.append(column("age", "string", "code"))
    for place, label in called.items():
        table, _, name = place.rpartition(".")
        [found] = [c for c in known.table(table).columns if c.name == name]
        found.label = label
    said = _through([*asked, out("rentals", "rentals")], known=known)
    assert said.status == "answered" and len(said.columns) == (3 if named else 2)


def test_a_later_path_not_showing_an_asked_output_passes_on_and_is_kept_if_none_answers():
    asked = [out("genre", "genre_id"), out("rentals", "rentals"), out("rank", "")]
    shown = AnswerPath(
        engine="direct",
        run=lambda q, s, p: PathAnswer(
            status="answered",
            sql='SELECT genre_id, rentals, rnk FROM "dw"."rentals"',
            columns=["genre_id", "rentals", "rnk"],
            rows=[["13", "8", "1"]],
            outputs=[*asked[:2], out("rank", "rnk")],
        ),
    )
    got = _through(asked, ["rank"], [shown])
    assert got.engine == "direct" and got.columns[-1] == "rnk"
    assert [f.code for f in got.fallthrough if f.engine == "ontop"] == [ASKED_UNSHOWN]
    assert ASKED_UNSHOWN not in {n.code for n in got.notes}
    failed = AnswerPath(engine="direct", run=lambda q, s, p: PathAnswer(status="failed"))
    kept = _through(asked, ["rank"], [failed])
    assert kept.engine == "ontop" and kept.status == "answered"
    [said] = [n for n in kept.notes if n.code == ASKED_UNSHOWN]
    assert said.params["outputs"] == "rank"


SALES = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime(2026, 11, 7, tzinfo=UTC),
    tables=[
        TableKnowledge(
            id="dw.sales",
            source_id="source",
            database="dw",
            name="sales",
            description="",
            columns=[
                ColumnKnowledge(name="region", type="string", description=""),
                ColumnKnowledge(name="amount", type="bigint", description=""),
            ],
        )
    ],
    joins=[],
    metrics=[],
    concepts=[],
    code_domains=[],
    analysis_runs=[],
)
ASKED = [out("region", "Region"), out("total", "Total"), out("average", "Average")]
SHORT = 'SELECT region AS "Region", SUM(amount) AS "Total" FROM dw.sales GROUP BY 1'
WHOLE = (
    'SELECT region AS "Region", SUM(amount) AS "Total", AVG(amount) AS "Average" '
    "FROM dw.sales GROUP BY 1"
)


def _direct(monkeypatch, *sqls):
    writes = []

    def written(*args, **kwargs):
        writes.append(kwargs.get("failed"))
        return WrittenSql(answerable=True, outputs=ASKED, sql=sqls[len(writes) - 1]), {}

    def run(_base, sql):
        whole = "AVG" in sql
        columns = ["Region", "Total", *(["Average"] if whole else [])]
        return QueryResult(columns, [["north", "9", *(["4.5"] if whole else [])]], 1)

    monkeypatch.setattr("core.query.direct.write_sql", written)
    got = answer_directly(
        "Total and average by region",
        SALES,
        client=None,
        model_id="m",
        run_sql=run,
        today=date(2026, 11, 7),
    )
    return got, writes


def test_direct_sql_missing_an_asked_output_is_written_again_once_told_which(monkeypatch):
    # Its SELECT names no output for it: sent back before it runs.
    got, writes = _direct(monkeypatch, SHORT, WHOLE)
    assert got.status == "answered" and got.columns == ["Region", "Total", "Average"]
    assert got.unshown == [] and got.scanned_bytes == 1
    assert writes[0] is None and writes[1][0] == SHORT and "average" in writes[1][1]
    assert writes[1][1].startswith(UNSHOWN_SAID)


def test_a_told_part_and_an_asked_output_left_out_are_sent_back_together_once():
    class Writer(FakeModel):
        def converse(self, **request):
            self.spec = {
                "answerable": True,
                "outputs": [
                    {"asked": "country", "column": "country"},
                    {"asked": "average amount", "column": "average amount"},
                    {"asked": "number of sales", "column": "sales"},
                ],
                "sql": UNFILTERED if not self.calls else HELD,
                "reason": "r",
            }
            return super().converse(**request)

    model = Writer({})
    got = _told_direct(model)
    assert got.status == "answered" and len(model.calls) == 2
    retry = told(model.calls[1])
    assert "500" in retry and "number of sales" in retry
    # Still not shown once run: said, never sent back a second time.
    assert got.unshown == ["number of sales"]


def test_direct_sql_still_missing_it_is_answered_saying_what_is_not_shown(monkeypatch):
    got, writes = _direct(monkeypatch, SHORT, SHORT)
    assert got.status == "answered" and got.unshown == ["average"]
    assert len(writes) == 2


def test_sparql_selecting_no_variable_for_an_asked_output_goes_back_once_then_is_taken():
    rows = f"?r a <{table_class(SNAPSHOT, 'dw.events')}> . ?r {AMOUNT} ?a"
    total = f"SELECT (SUM(?a) AS ?s) WHERE {{ {rows} }}"
    both = f"SELECT (SUM(?a) AS ?s) (MAX(?a) AS ?n) WHERE {{ {rows} }}"
    asked = [{"asked": "total", "column": "s"}, {"asked": "largest", "column": "n"}]
    assert projected(both) == ["s", "n"]
    model = Model(
        {"answerable": True, "outputs": asked, "sparql": total},
        {"answerable": True, "outputs": asked, "sparql": both},
    )
    written, _ = to_sparql("합계와 최댓값", SNAPSHOT, model, "m", date(2026, 7, 30))
    assert written.sparql == both and "largest" in model.sent[1][-1]["content"][0]["text"]
    again = Model(
        {"answerable": True, "outputs": asked, "sparql": total},
        {"answerable": True, "outputs": asked, "sparql": total},
    )
    kept, _ = to_sparql("합계와 최댓값", SNAPSHOT, again, "m", date(2026, 7, 30))
    assert kept.answerable and kept.sparql == total and len(again.sent) == 2


# The QuerySpec path holds its result to its writer's record as the later paths do.
RANKED = (
    "SELECT country_cd, SUM(amt) AS revenue, RANK() OVER (ORDER BY SUM(amt) DESC) AS rnk "
    "FROM dw.sales GROUP BY country_cd"
)


def _spec(*outputs: AskedOutput) -> dict:
    return by_country(outputs=list(outputs)).model_dump(mode="json")


def _by_spec(model, *later, question="국가별 매출과 그 순위"):
    return answer(
        question, SALES_KNOWN, client=model, model_id="m",
        run_sql=lambda *_: result_rows(), today=date(2026, 9, 24), later=list(later),
    )  # fmt: skip


def _ranked():
    shown = PathAnswer(
        status="answered",
        sql=RANKED,
        columns=["country_cd", "revenue", "rnk"],
        rows=[["KR", "1", "1"]],
        outputs=[out("country", "country_cd"), out("revenue", "revenue"), out("ranking", "rnk")],
    )
    return AnswerPath(engine="direct", run=lambda q, s, p: shown)


@pytest.mark.parametrize(
    "unshowable",
    [
        # A ranking the writer left without a column (credit-like): none it wrote shows one.
        out("their ranking", ""),
        # A status the question tells to mark every row with (a constant label).
        out("mark them with a 'Flagged' status", ""),
    ],
)
def test_a_spec_result_missing_an_output_no_field_shows_passes_on_unsent(unshowable):
    asked = (out("country", "국가"), out("revenue", "매출"), unshowable)
    model = FakeModel(_spec(*asked))
    got = _by_spec(model, _ranked())
    # Its writer left it without a column: no reading again, the next path asked.
    assert len(model.calls) == 1
    assert got.status == "answered" and got.engine == "direct" and got.columns[-1] == "rnk"
    [fell] = [f for f in got.fallthrough if f.engine == "queryspec"]
    assert fell.code == ASKED_UNSHOWN and unshowable.asked in fell.reason
    failed = AnswerPath(engine="direct", run=lambda q, s, p: PathAnswer(status="failed"))
    # No path after it answers, or none is after it: the spec's answer is never served
    # without it, refused saying what it cannot show, its rows not shown.
    for refused in (_by_spec(FakeModel(_spec(*asked)), failed), _by_spec(FakeModel(_spec(*asked)))):
        assert refused.status == "not_answerable" and refused.engine == "queryspec"
        assert refused.refusal is not None and refused.refusal.code == ASKED_UNSHOWN
        assert refused.refusal.params == {"outputs": unshowable.asked}
        assert unshowable.asked in refused.message
        assert refused.rows == [] and refused.columns == [] and refused.column_types == []
        assert [f.code for f in refused.fallthrough if f.engine == "queryspec"] == [ASKED_UNSHOWN]


@pytest.mark.parametrize("form", ["list", "object"])
def test_unnamed_json_output_is_impossible_before_query_execution(form):
    paths = []

    def refused(*_):
        paths.append("ontop")
        return PathAnswer(status="failed")

    model = FakeModel(_spec(out("country", "국가"), out("details", "", form)))
    got = answer(
        "국가별 매출과 JSON 상세",
        SALES_KNOWN,
        client=model,
        model_id="m",
        run_sql=lambda *_: pytest.fail("no result could fill the unnamed JSON field"),
        today=date(2026, 9, 24),
        later=[AnswerPath(engine="ontop", run=refused)],
    )
    assert paths == ["ontop"]
    assert got.status == "not_answerable" and not got.rows and not got.sql
    assert got.refusal.code == ASKED_UNSHOWN
    # How the result is shown, not a calculation the spec cannot say (kind "shape").
    fell = got.fallthrough[0]
    assert (fell.kind, fell.code, fell.shape, fell.sql) == (ASKED_UNSHOWN, ASKED_UNSHOWN, "", "")


@pytest.mark.parametrize("form", ["list", "object"])
def test_a_json_output_left_without_a_column_once_sent_back_is_not_run_again(form):
    """Told to leave empty what no field shows, the writer does: passed on as never run,
    not under the SQL of the reading before it."""
    wrong = _spec(out("country", "국가"), out("details", "상세", form))
    right = _spec(out("country", "국가"), out("details", "", form))

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = wrong if not self.calls else right
            return super().converse(**request)

    ran = []

    def run_sql(*_):
        ran.append(1)
        return result_rows()

    got = answer(
        "국가별 매출과 JSON 상세",
        SALES_KNOWN,
        client=(model := Model(wrong)),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 9, 24),
        later=[_ranked()],
        check=False,
    )
    assert len(model.calls) == 2 and len(ran) == 1
    assert got.status == "answered" and got.engine == "direct"
    [fell] = [f for f in got.fallthrough if f.engine == "queryspec"]
    assert (fell.kind, fell.sql) == (ASKED_UNSHOWN, "")


def test_an_output_waiting_for_an_external_definition_still_asks_for_it():
    model = FakeModel(
        _spec(out("revenue", "매출"), out("details", "", "object", needs="external codes"))
    )
    got = _by_spec(model)
    assert got.status == "needs_clarification" and got.clarification


def test_a_spec_showing_every_asked_output_is_answered_as_before():
    model = FakeModel(_spec(out("country", "국가"), out("revenue", "매출")))
    got = _by_spec(model, _ranked(), question="국가별 매출")
    assert got.status == "answered" and got.engine == "queryspec" and len(model.calls) == 1
    assert ASKED_UNSHOWN not in {n.code for n in got.notes} and not got.fallthrough


def test_the_days_a_question_asks_of_are_no_column_it_wants_shown():
    """Asked to show July, the figures of July are what is shown, by the period they are of."""
    july = {"period": {"start": "2026-07-01", "end": "2026-07-31", "quote": "2026년 7월"}}
    said = {"stated": [{"kind": "period", "quote": "2026년 7월"}]}
    shown = [out("country", "국가"), out("revenue", "매출")]

    def asked(days: str, column: str = "", **more):
        spec = _spec(*shown, out(days, column)) | more
        return _by_spec(FakeModel(spec), _ranked(), question="2026년 7월 국가별 매출")

    got = asked("2026년  7월", **july, **said)
    assert (got.status, got.engine, got.fallthrough) == ("answered", "queryspec", [])
    # The month of each row is a column, by whatever name it is asked.
    for more in (
        asked("월", **july, **said),
        asked("2026년 7월", column="월", **july, **said),
        asked("2026년 7월", **july),
    ):
        assert more.engine == "direct"
        assert ASKED_UNSHOWN in [f.code for f in more.fallthrough if f.engine == "queryspec"]


def test_a_spec_output_named_but_not_in_its_result_is_sent_back_once_told_which():
    wrong = _spec(out("country", "국가"), out("total revenue", "총 매출"))
    right = _spec(out("country", "국가"), out("total revenue", "매출"))

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = wrong if not self.calls else right
            return super().converse(**request)

    model = Model(wrong)
    got = _by_spec(model, _ranked(), question="국가별 총 매출")
    assert got.status == "answered" and got.engine == "queryspec" and len(model.calls) == 2
    retry = told(model.calls[1])
    assert UNSHOWN_SAID in retry and "'총 매출'" in retry and "label" in retry
    assert "answer.retried_unshown" in {n.code for n in got.notes}
    assert ASKED_UNSHOWN not in {n.code for n in got.notes}


def test_a_spec_still_not_showing_it_once_sent_back_passes_on():
    model = FakeModel(_spec(out("country", "국가"), out("total revenue", "총 매출")))
    got = _by_spec(model, _ranked(), question="국가별 총 매출")
    assert len(model.calls) == 2 and got.engine == "direct"
    assert [f.code for f in got.fallthrough if f.engine == "queryspec"] == [ASKED_UNSHOWN]


@pytest.mark.parametrize("difference", ["", "figure"])
def test_a_later_answer_held_only_by_a_doubt_is_served_over_a_spec_missing_an_output(
    monkeypatch, difference
):
    # The spec's result lacks an asked output (measured on its columns); the model's SQL
    # shows every one and is doubted by its review alone: that answer is served, unless
    # its doubt refuses it, where the doubt's refusal is the answer: the spec's, lacking
    # what was asked, is never served.
    import importlib

    from core.query.path import Fallthrough

    answer_module = importlib.import_module("core.query.answer")
    doubt = Fallthrough(
        engine="direct", kind="doubted", reason="읽기가 다름", difference=difference
    )
    monkeypatch.setattr(answer_module, "_later_doubt", lambda *_a, **_k: (doubt, {}))
    asked = (out("country", "국가"), out("revenue", "매출"), out("their ranking", ""))
    got = answer(
        "국가별 매출과 그 순위", SALES_KNOWN, client=FakeModel(_spec(*asked)), model_id="m",
        run_sql=lambda *_: result_rows(), today=date(2026, 9, 24), later=[_ranked()], check=True,
    )  # fmt: skip
    if difference:
        assert got.status == "not_answerable" and got.engine == "direct" and got.rows == []
        assert got.refusal is not None and got.refusal.code == "review.figure"
        assert [f.code for f in got.fallthrough if f.engine == "queryspec"] == [ASKED_UNSHOWN]
        return
    assert got.status == "answered" and got.engine == "direct" and got.columns[-1] == "rnk"
    assert [f.code for f in got.fallthrough if f.engine == "queryspec"] == [ASKED_UNSHOWN]
    assert "doubted" in {f.kind for f in got.fallthrough}


# Joined text and a JSON array are two forms (2026-12-10, museum_6: a "comma-separated
# list" asked, one JSON array cell shown, a single id as ["ART36303"]). The same values
# asked as a JSON array, joined by commas and joined by semicolons; values holding the
# separator, a quote and a backslash: joined text holds them as they are, a JSON array
# keeps each value's edges, the engine's text of an array keeps neither.
SAME = ["ART36303", "a, b", 'c"d', "e\\f"]
AS_JSON = json.dumps(SAME)
BY_COMMA = ", ".join(SAME)
BY_SEMICOLON = "; ".join(SAME)
ENGINE = "[" + ", ".join(SAME) + "]"


def joined(asked, column, separator, **more):
    return out(asked, column, "joined", separator=separator, **more)


AS_LIST = out("IDs as a JSON array", "ids", "list")
COMMAS = joined("comma-separated IDs", "ids", ", ")
SEMICOLONS = joined("IDs separated by semicolons", "ids", "; ")
ONE_TEXT = joined("the IDs as one string", "ids", "")


@pytest.mark.parametrize(
    ("asked", "type_", "cell", "joined_by", "why"),
    [
        # A JSON array: one JSON cell, never joined text nor the engine's array.
        (AS_LIST, "json", AS_JSON, {"ids": None}, None),
        (AS_LIST, "varchar", BY_COMMA, {"ids": ", "}, "form"),
        (AS_LIST, "array", ENGINE, {"ids": None}, "form"),
        # Joined by commas: text, joined by its separator as its SQL writes it.
        (COMMAS, "varchar", BY_COMMA, {"ids": ", "}, None),
        (COMMAS, "json", AS_JSON, {"ids": None}, "form"),
        (COMMAS, "array", ENGINE, {}, "form"),
        (COMMAS, "varchar", BY_SEMICOLON, {"ids": "; "}, "separator"),
        # JSON written as text (json_format): the type says varchar, its SQL says JSON.
        (COMMAS, "varchar", AS_JSON, {"ids": None}, "form"),
        # Joined by semicolons.
        (SEMICOLONS, "varchar", BY_SEMICOLON, {"ids": "; "}, None),
        (SEMICOLONS, "varchar", BY_COMMA, {"ids": ", "}, "separator"),
        (SEMICOLONS, "json", AS_JSON, {"ids": None}, "form"),
        # One text, no separator named: any join holds it, JSON does not.
        (ONE_TEXT, "varchar", BY_SEMICOLON, {"ids": "; "}, None),
        (ONE_TEXT, "json", AS_JSON, {"ids": None}, "form"),
    ],
)
def test_the_same_values_asked_as_a_json_array_or_as_joined_text_are_held_to_each_form(
    asked, type_, cell, joined_by, why
):
    missed = unshown([asked], ["ids"], (type_,), [[cell]], joined=joined_by)
    assert [u.why for u in missed] == ([why] if why else [])


def test_values_holding_the_separator_a_quote_or_a_backslash_are_shown_as_they_are():
    # Each value's edges: a JSON array reads them back, joined text and the engine's
    # array text do not (a value holding the separator is no longer told from two).
    assert json.loads(AS_JSON) == SAME
    assert BY_COMMA.split(", ") != SAME and ENGINE != AS_JSON
    asked = [joined("쉼표로 연결한 유물 ID", "ids", ", ")]
    assert unshown(asked, ["ids"], ("varchar",), [[BY_COMMA]], joined={"ids": ", "}) == []
    # No type told: the values say it, JSON's against a text's.
    assert unshown(asked, ["ids"], (), [[BY_COMMA]]) == []
    assert unshown(asked, ["ids"], (), [["ART36303"]]) == []
    assert [u.why for u in unshown(asked, ["ids"], (), [[AS_JSON]])] == ["form"]
    as_list = [out("유물 ID 배열", "ids", "list")]
    assert unshown(as_list, ["ids"], (), [[AS_JSON]]) == []
    assert [u.why for u in unshown(as_list, ["ids"], (), [[ENGINE]])] == ["form"]
    assert [u.why for u in unshown(as_list, ["ids"], (), [["ART36303"]])] == ["form"]


# The separator asked against the one a query joins by (the 2026-12-10 decision after
# lf1/lf2): a mark named alone, held as that mark with at most one ASCII space before it
# and one after, never a tab or a line break; characters the person fixed (no spaces, a
# comma and a space, a tab, nothing between), exactly; none named, any. The model's SQL
# is read by what it writes (joined_text.in_sql), a QuerySpec by its list measure's
# separator (joined_text.in_spec).
NAMED = joined("comma-separated IDs", "ids", ", ")
UNSPACED = joined("IDs joined by commas without spaces", "ids", ",", separator_exact=True)
SPACED = joined("IDs joined by ', '", "ids", ", ", separator_exact=True)
TABBED = joined("tab-separated IDs", "ids", "\t", separator_exact=True)
TOGETHER = joined("IDs run together with no separator", "ids", "", separator_exact=True)
SEPARATORS = [
    (NAMED, ", ", True),
    (NAMED, ",", True),
    (NAMED, " , ", True),
    (NAMED, ",  ", False),
    (NAMED, ",\t", False),
    (NAMED, ",\n", False),
    (NAMED, "", False),
    (NAMED, "、", False),
    (UNSPACED, ",", True),
    (UNSPACED, ", ", False),
    (SPACED, ", ", True),
    (SPACED, ",", False),
    (SPACED, " , ", False),
    (TABBED, "\t", True),
    (TABBED, " \t", False),
    (TABBED, "    ", False),
    (TOGETHER, "", True),
    (TOGETHER, ", ", False),
    (ONE_TEXT, "", True),
    (ONE_TEXT, "; ", True),
    (ONE_TEXT, "\t", True),
]


def _in_trino(separator: str) -> str:
    """The separator as Trino SQL writes it: its text quoted, a tab or a line break as CHR
    of it (a Trino string reads no backslash escape), the parts joined by ||."""
    parts: list[str] = []
    for c in separator:
        if c in "\t\n":
            parts.append(f"CHR({ord(c)})")
        elif parts and parts[-1].startswith("'"):
            parts[-1] = parts[-1][:-1] + c.replace("'", "''") + "'"
        else:
            parts.append("'" + c.replace("'", "''") + "'")
    return " || ".join(parts) or "''"


@pytest.mark.parametrize(("asked", "written", "held"), SEPARATORS)
def test_a_separator_asked_holds_the_model_s_sql_as_the_decision_reads_it(asked, written, held):
    sql = f"SELECT ARRAY_JOIN(ARRAY_AGG(id ORDER BY id), {_in_trino(written)}) AS ids FROM db.a"
    joined_by = in_sql(sql)
    assert joined_by == {"ids": written}
    missed = unshown([asked], ["ids"], ("varchar",), [], joined=joined_by)
    assert [(u.why, u.by) for u in missed] == ([] if held else [("separator", written)])


@pytest.mark.parametrize(("asked", "written", "held"), SEPARATORS)
def test_a_separator_asked_holds_the_spec_s_list_measure_alike(asked, written, held):
    listed = Measure(
        table="dw.sales", aggregation="list", column="guid", label="ids", separator=written
    )
    joined_by = in_spec(by_country(measures=[listed], outputs=[asked]))
    assert joined_by["ids"] == written
    missed = unshown([asked], ["ids"], ("varchar",), [], joined=joined_by)
    assert [(u.why, u.by) for u in missed] == ([] if held else [("separator", written)])


def test_a_record_stored_before_the_separator_was_fixed_or_not_reads_as_none_named():
    stored = AskedOutput.model_validate(
        {"asked": "the IDs as one string", "form": "joined", "separator": "", "column": "ids"}
    )
    assert stored.separator_exact is False
    assert unshown([stored], ["ids"], ("varchar",), [], joined={"ids": "|"}) == []
    # A separator of whitespace alone has no mark to space: exactly, whoever recorded it.
    spaced = [joined("space-separated IDs", "ids", " ")]
    by_line = unshown(spaced, ["ids"], ("varchar",), [["a\nb"]], joined={"ids": "\n"})
    assert [u.why for u in by_line] == ["separator"]
    # What the query does not tell is not claimed: its type alone is read.
    assert unshown([UNSPACED], ["ids"], ("varchar",), [["a; b"]], joined={}) == []


def test_values_asked_with_no_cell_said_are_rows_never_sent_back_for_being_rows():
    # "List the artifact IDs": a value a row, whatever the word "list".
    asked = [out("artifact IDs", "id")]
    rows = [["ART1"], ["ART2"], ["ART3"]]
    for type_, joined_by in (("varchar", {}), ("varchar", {"id": None}), ("json", {})):
        assert unshown(asked, ["id"], (type_,), rows, joined=joined_by) == []


def test_what_is_sent_back_says_the_separator_asked_and_the_one_written():
    told_json = sent_back(unshown([SEMICOLONS], ["ids"], ("json",), [[AS_JSON]]))
    assert "'; '(으)로 이어 붙인 텍스트" in told_json and "(json)" in told_json
    assert "JSON이나 배열이 아닌 텍스트" in told_json
    by_other = unshown([SEMICOLONS], ["ids"], ("varchar",), [[BY_COMMA]], joined={"ids": ", "})
    told_other = sent_back(by_other)
    assert "'; '(으)로 이어 붙인" in told_other and "', '(으)로 이었습니다" in told_other
    told_text = sent_back(unshown([ONE_TEXT], ["ids"], ("json",), [[AS_JSON]]))
    assert "값들을 이어 붙인 텍스트 하나로 물었는데" in told_text
    told_list = sent_back(unshown([AS_LIST], ["ids"], ("varchar",), [[BY_COMMA]]))
    assert "목록(JSON 배열) 하나" in told_list and "(varchar)" in told_list
    # Characters fixed are said so; a tab is seen as one; nothing between is said so.
    told_exact = sent_back(unshown([UNSPACED], ["ids"], ("varchar",), [], joined={"ids": ", "}))
    assert "정확히 ','(으)로 이어 붙인" in told_exact and "', '(으)로 이었습니다" in told_exact
    told_tab = sent_back(unshown([TABBED], ["ids"], ("varchar",), [], joined={"ids": "    "}))
    assert "정확히 '\\t'(으)로 이어 붙인" in told_tab
    told_none = sent_back(unshown([TOGETHER], ["ids"], ("varchar",), [], joined={"ids": ", "}))
    assert "값들을 구분자 없이 이어 붙인" in told_none
    told_unjoined = sent_back(unshown([NAMED], ["ids"], ("varchar",), [], joined={"ids": ""}))
    assert "구분자 없이 이었습니다" in told_unjoined


# The model's SQL: each region's amounts as a JSON array, or joined by a separator.
AMOUNTS = "ARRAY_AGG(CAST(amount AS VARCHAR) ORDER BY amount)"


def _region(amounts: str) -> str:
    return f'SELECT region AS "Region", {amounts} AS "Amounts" FROM dw.sales GROUP BY 1'


JSON_SQL = _region(f"CAST({AMOUNTS} AS JSON)")


def _joined_sql(separator: str) -> str:
    return _region(f"ARRAY_JOIN({AMOUNTS}, '{separator}')")


def _held(monkeypatch, question, outputs, sqls, cells):
    """answer_directly, the writer writing `sqls` in turn and the warehouse returning each
    run's (type, cell) of the amounts in turn."""
    writes, ran = [], []

    def written(*args, **kwargs):
        writes.append(kwargs.get("failed"))
        return WrittenSql(answerable=True, outputs=outputs, sql=sqls[len(writes) - 1]), {}

    def run(_base, sql):
        type_, cell = cells[len(ran)]
        ran.append(sql)
        return QueryResult(["Region", "Amounts"], [["north", cell]], 1, types=("varchar", type_))

    monkeypatch.setattr("core.query.direct.write_sql", written)
    got = answer_directly(
        question, SALES, client=None, model_id="m", run_sql=run, today=date(2026, 11, 7)
    )
    return got, writes, ran


@pytest.mark.parametrize(
    ("question", "asked", "separator"),
    [
        ("지역별 금액을 쉼표로 연결해서 보여줘", "쉼표로 연결한 금액", ", "),
        ("Show each region's amounts separated by semicolons", "amounts separated by ;", "; "),
        ("地域ごとの金額を読点区切りで見せて", "読点区切りの金額", "、"),
    ],
)
def test_joined_text_written_as_json_is_sent_back_before_it_runs(
    monkeypatch, question, asked, separator
):
    outputs = [out("region", "Region"), joined(asked, "Amounts", separator)]
    shown_cell = separator.join(["5", "9"])
    sqls = [JSON_SQL, _joined_sql(separator)]
    got, writes, ran = _held(monkeypatch, question, outputs, sqls, [("varchar", shown_cell)])
    assert got.status == "answered" and got.unshown == [] and len(ran) == 1
    assert got.rows[0][-1] == shown_cell
    assert writes[0] is None and writes[1][0] == JSON_SQL
    assert writes[1][1].startswith(UNSHOWN_SAID) and f"'{separator}'" in writes[1][1]


def test_joined_text_written_by_another_separator_is_sent_back_naming_both(monkeypatch):
    outputs = [out("region", "Region"), joined("comma-separated amounts", "Amounts", ", ")]
    sqls = [_joined_sql("; "), _joined_sql(", ")]
    got, writes, ran = _held(monkeypatch, "Amounts by region", outputs, sqls, [("varchar", "5, 9")])
    assert got.status == "answered" and got.unshown == [] and len(ran) == 1
    assert writes[1][0] == sqls[0] and "'; '(으)로 이었습니다" in writes[1][1]


@pytest.mark.parametrize(
    ("question", "asked"),
    [
        ("지역별 금액을 공백 없이 쉼표로 이어서", "공백 없이 쉼표로 이은 금액"),
        ("Each region's amounts joined by commas without spaces", "amounts, no spaces"),
        ("地域ごとの金額をスペースなしのカンマで", "スペースなしのカンマ区切りの金額"),
    ],
)
def test_characters_fixed_are_sent_back_spaced_otherwise_a_mark_named_alone_is_not(
    monkeypatch, question, asked
):
    fixed = [out("region", "Region"), joined(asked, "Amounts", ",", separator_exact=True)]
    sqls = [_joined_sql(", "), _joined_sql(",")]
    got, writes, ran = _held(monkeypatch, question, fixed, sqls, [("varchar", "5,9")])
    assert got.status == "answered" and got.unshown == [] and len(ran) == 1
    assert writes[1][0] == sqls[0] and "정확히 ','(으)로 이어 붙인" in writes[1][1]
    # The mark named alone: either spacing of it is the answer, never sent back.
    named = [out("region", "Region"), joined("comma-separated amounts", "Amounts", ", ")]
    asked_named = "Each region's amounts, comma-separated"
    got, writes, ran = _held(monkeypatch, asked_named, named, [sqls[1]], [("varchar", "5,9")])
    assert got.status == "answered" and writes == [None] and len(ran) == 1


def test_a_json_array_asked_is_answered_as_before_and_joined_text_for_it_sent_back(monkeypatch):
    # vaccine_6's "an array of alert types": one JSON array cell, kept so.
    outputs = [out("region", "Region"), out("an array of the amounts", "Amounts", "list")]
    cell = ("json", '["5","9"]')
    got, writes, ran = _held(monkeypatch, "Amounts by region", outputs, [JSON_SQL], [cell])
    assert got.status == "answered" and got.unshown == [] and writes == [None] and len(ran) == 1
    sqls = [_joined_sql(", "), JSON_SQL]
    got, writes, ran = _held(monkeypatch, "Amounts by region", outputs, sqls, [cell])
    assert got.status == "answered" and got.unshown == [] and len(ran) == 1
    assert writes[1][0] == sqls[0] and "목록(JSON 배열) 하나" in writes[1][1]


def test_joined_text_its_sql_does_not_tell_is_held_by_the_engine_s_type_once_run(monkeypatch):
    outputs = [out("region", "Region"), joined("comma-separated amounts", "Amounts", ", ")]
    # A CASE's branches are not followed: what it writes is the engine's type to say.
    untold = _region(f"CASE WHEN COUNT(*) > 1 THEN CAST({AMOUNTS} AS JSON) END")
    assert in_sql(untold) == {}
    sqls = [untold, _joined_sql(", ")]
    cells = [("json", '["5","9"]'), ("varchar", "5, 9")]
    got, writes, ran = _held(monkeypatch, "Amounts by region", outputs, sqls, cells)
    assert got.status == "answered" and got.unshown == [] and len(ran) == 2
    assert writes[1][0] == untold and "(json)" in writes[1][1]


# The QuerySpec path: joined text is a list measure joining by its separator.
LISTED = Measure(table="dw.sales", aggregation="list", column="guid", label="유저들")


def _listed(*outputs: AskedOutput, separator: str = ", ") -> dict:
    measure = LISTED.model_copy(update={"separator": separator})
    return by_country(measures=[measure], outputs=list(outputs)).model_dump(mode="json")


def _listed_rows(*_):
    return QueryResult(
        ["d0", "d0_name", "m0"], [["KR", "대한민국", "u1, u2"]], 0, types=("varchar",) * 3
    )


def _by_listed(model, question):
    return answer(
        question, SALES_KNOWN, client=model, model_id="m", run_sql=_listed_rows,
        today=date(2026, 9, 24), later=[_ranked()],
    )  # fmt: skip


@pytest.mark.parametrize(
    ("question", "asked", "separator"),
    [
        ("국가별 유저를 쉼표로 연결해서", "쉼표로 연결한 유저", ", "),
        ("Users of each country, separated by semicolons", "users separated by ;", "; "),
        ("国ごとのユーザーを読点区切りで", "読点区切りのユーザー", "、"),
    ],
)
def test_joined_text_a_list_measure_shows_by_its_separator_is_the_spec_s_answer(
    question, asked, separator
):
    record = (out("country", "국가"), joined(asked, "유저들", separator))
    model = FakeModel(_listed(*record, separator=separator))
    got = _by_listed(model, question)
    assert got.status == "answered" and got.engine == "queryspec" and len(model.calls) == 1
    assert ASKED_UNSHOWN not in {n.code for n in got.notes} and not got.fallthrough
    assert got.rows[0][-1] == "u1, u2"


def test_the_spec_s_list_measure_for_a_json_array_asked_is_passed_on_as_before():
    record = (out("country", "국가"), out("users as a JSON array", "유저들", "list"))
    model = FakeModel(_listed(*record))
    got = _by_listed(model, "Users of each country as a JSON array")
    assert len(model.calls) == 1 and got.engine == "direct"
    assert [f.code for f in got.fallthrough if f.engine == "queryspec"] == [ASKED_UNSHOWN]


@pytest.mark.parametrize(
    ("question", "asked", "said"),
    [
        (
            "Users of each country, separated by semicolons",
            joined("users separated by semicolons", "유저들", "; "),
            "'; '(으)로 이어 붙인",
        ),
        (
            "국가별 유저를 공백 없이 쉼표로 이어서",
            joined("공백 없이 쉼표로 이은 유저", "유저들", ",", separator_exact=True),
            "정확히 ','(으)로 이어 붙인",
        ),
    ],
)
def test_joined_text_its_list_measure_joins_by_another_separator_is_sent_back_once(
    question, asked, said
):
    # The writer's list measure first joins by its default, ', ', then as asked.
    record = (out("country", "국가"), asked)
    wrong, right = _listed(*record), _listed(*record, separator=asked.separator)

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = wrong if not self.calls else right
            return super().converse(**request)

    model = Model(wrong)
    got = _by_listed(model, question)
    assert got.status == "answered" and got.engine == "queryspec" and len(model.calls) == 2
    retry = told(model.calls[1])
    assert UNSHOWN_SAID in retry and said in retry
    assert "', '(으)로 이었습니다" in retry


def test_joined_text_no_list_measure_shows_is_passed_on_unsent():
    # The countries recorded as joined text, the spec showing them a row each.
    asked = (joined("countries, comma-separated", "국가", ", "), out("revenue", "매출"))
    model = FakeModel(_spec(*asked))
    got = _by_spec(model, _ranked())
    assert len(model.calls) == 1 and got.engine == "direct"
    assert [f.code for f in got.fallthrough if f.engine == "queryspec"] == [ASKED_UNSHOWN]
