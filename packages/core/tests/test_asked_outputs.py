"""The answer has the shape the question asked for, and nothing it did not ask
(query/asked_outputs.py). A writer of its own query records each output the question
asks for (its words, its form, whether an id itself was asked, the output showing it);
what ran is held to that record: an output not shown, or not in its form, goes back to
the writer once, then is said (the QuerySpec's result too, its writer's record held as
the others'); a key's name or a code's label goes only beside an asked
thing's column. Synthetic tables; the model and the paths are fakes."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_key_names import GROUPED, KNOWN
from test_query import SNAPSHOT as SALES_KNOWN
from test_query import FakeModel, by_country, result_rows, told
from test_sparql_loop import AMOUNT, SNAPSHOT, Model
from test_told_parts import HELD, UNFILTERED
from test_told_parts import _direct as _told_direct

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import table_class
from core.query.answer import ASKED_UNSHOWN, answer
from core.query.asked_outputs import UNSHOWN_SAID, AskedOutput, labelled, sent_back, unshown
from core.query.direct import WrittenSql, answer_directly
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer
from core.query.sparql import projected, to_sparql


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


def _through(outputs, unshown_words=(), more=()):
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
        "장르별 대여 횟수", KNOWN, client=FakeModel({"answerable": False, "unsupported": "x",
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


def test_a_spec_showing_every_asked_output_is_answered_as_before():
    model = FakeModel(_spec(out("country", "국가"), out("revenue", "매출")))
    got = _by_spec(model, _ranked(), question="국가별 매출")
    assert got.status == "answered" and got.engine == "queryspec" and len(model.calls) == 1
    assert ASKED_UNSHOWN not in {n.code for n in got.notes} and not got.fallthrough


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
