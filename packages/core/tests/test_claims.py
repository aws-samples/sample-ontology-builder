"""A reason's words are held to the SQL that ran (claims.held_to_sql): a sentence its writer
says denies a step (said.Said, quoting it) is dropped when the SQL takes that step; and a name
several rows share is said (shared_names). Chinook-like synthetic tables and SQL. The model's
claims are given as a fake model returns them: the words themselves are never read for one."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.claims import held_to_sql, scale_factors, steps_taken
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.said import Said
from core.query.shared_names import shared_name_notes
from core.query.spec import Condition, Measure, QuerySpec


def said(kind, quote, value=""):
    return Said(kind=kind, quote=quote, value=value)


SELF_JOIN = (
    "SELECT r2.employee_id, r2.first_name FROM (SELECT employee_id, first_name FROM hr.employee)"
    " AS r1, (SELECT employee_id, first_name, reports_to FROM hr.employee) AS r2"
    " WHERE r1.employee_id = r2.reports_to AND 'Nancy' = r1.first_name"
)
MINUTES = "SELECT AVG(milliseconds) / CAST(60000 AS DOUBLE) AS v0 FROM music.track"


def test_a_sentence_denying_a_step_the_sql_takes_is_dropped():
    text = (
        "상급자 ID는 직원 ID를 가리키는데, 이름에서 ID를 찾아 다시 찾는 자기 참조 조회가 "
        "필요합니다. 카탈로그에는 Nancy의 직원 ID가 명시되어 있지 않아 ID를 추측해 필터링하지 "
        "않았습니다."
    )
    assert steps_taken(SELF_JOIN) == {"filter", "join"}
    kept = "상급자 ID는 직원 ID를 가리키는데, 이름에서 ID를 찾아 다시 찾는 자기 참조 조회가 "
    guessed = said(
        "not_filtered",
        "Nancy의 직원 ID가 명시되어 있지 않아 ID를 추측해 필터링하지 않았습니다",
        "Nancy",
    )
    assert held_to_sql(text, [guessed], SELF_JOIN) == kept + "필요합니다."
    # Said by no claim, the same words stay: the prose is never read for a denial.
    assert held_to_sql(text, [], SELF_JOIN) == text
    minutes = (
        "트랙 평균 재생 시간은 밀리초 단위로만 계산할 수 있고, 분으로 바꾸는 단위 환산 필드가 "
        "없습니다. 트랙 테이블의 재생 시간 평균입니다."
    )
    unconverted = said("not_converted", "분으로 바꾸는 단위 환산 필드가 없습니다", "60000")
    assert held_to_sql(minutes, [unconverted], MINUTES) == "트랙 테이블의 재생 시간 평균입니다."
    for english, claim in (
        ("No unit conversion was applied.", "not_converted"),
        ("It was not filtered by Nancy.", "not_filtered"),
    ):
        value = "Nancy" if claim == "not_filtered" else ""
        denied = [said(claim, english.rstrip("."), value)]
        assert held_to_sql(english, denied, SELF_JOIN + " AND x / 60000 > 1") == "", english
    # A claim quoting words the text does not hold says nothing of it.
    assert held_to_sql(minutes, [said("not_converted", "단위를 바꾸지 않았습니다")], MINUTES) == (
        minutes
    )


def test_a_sentence_the_sql_does_not_contradict_stays():
    plain = "SELECT SUM(total) FROM shop.invoice"
    for text, claims, sql in (
        # A filter it names no value of: not the SQL's filter by 'Nancy'.
        ("기간 조건이 없어 전체 기간을 셌습니다.", ["not_filtered"], SELF_JOIN),
        ("필터링하지 않고 전체 청구서를 더했습니다.", ["not_filtered"], plain),  # no filter ran
        ("단위 환산 없이 원 단위로 더했습니다.", ["not_converted"], plain),
        ("직원 테이블의 Nancy 아래 직원입니다.", [], SELF_JOIN),  # no denial
    ):
        denied = [said(kind, text.rstrip(".")) for kind in claims]
        assert held_to_sql(text, denied, sql) == text, text


def test_the_queryspec_s_reason_shown_is_held_to_its_sql():
    spec = by_country(
        filters=[Condition(table="dw.sales", column="country_cd", op="=", value="KR")],
        reason="국가별 매출입니다. KR로 필터링하지는 않았습니다.",
        said=[said("not_filtered", "KR로 필터링하지는 않았습니다", "KR")],
    )
    model = FakeModel(spec.model_dump(mode="json"))
    day = date(2026, 7, 29)
    found = answer(
        "KR 국가별 매출", SNAPSHOT, client=model, model_id="m",
        run_sql=lambda *a: result_rows(), today=day,
    )  # fmt: skip
    assert found.reason_shown == "국가별 매출입니다."


def test_a_later_path_s_reason_is_its_own_words_held_to_its_sql():
    words = "밀리초로만 계산할 수 있고 분으로 바꾸는 단위 환산이 없습니다."
    refused = by_country(
        answerable=False, unsupported="단위 환산", reason=words,
        said=[said("not_converted", words.rstrip("."), "60000")],
    )  # fmt: skip

    def ontop(question, seen, periods):
        return PathAnswer(
            status="answered", sql=MINUTES, columns=["v0"], rows=[["6.56"]],
            notes=["재생 시간 평균을 60000으로 나누어 분으로 환산했습니다."],
        )  # fmt: skip

    found = answer("트랙 평균 길이는 몇 분이야?", SNAPSHOT,
                   client=FakeModel(refused.model_dump(mode="json")), model_id="m",
                   run_sql=lambda *a: result_rows(), today=date(2026, 7, 29),
                   later=[LaterPath("ontop", ontop)])  # fmt: skip
    assert found.engine == "ontop"
    assert found.reason_shown == "재생 시간 평균을 60000으로 나누어 분으로 환산했습니다."
    # The QuerySpec's attempt, shown neutrally beside it: its words kept only for the
    # fall-through report.
    from core.query.claims import OTHER_PATH
    from core.query.notes import KO

    [attempt] = found.fallthrough
    assert attempt.reason == words and attempt.shown is not None
    assert attempt.shown.code == OTHER_PATH
    assert found.spec is not None and found.spec.reason == KO[OTHER_PATH]
    # Said in the reader's language, as the reason it ends is written.
    english = answer("What is the average track length in minutes?", SNAPSHOT,
                     client=FakeModel(refused.model_dump(mode="json")), model_id="m",
                     run_sql=lambda *a: result_rows(), today=date(2026, 7, 29),
                     later=[LaterPath("ontop", ontop)], response_language="en")  # fmt: skip
    assert english.spec is not None
    assert english.spec.reason == (
        "The structured query could not express this calculation, so another path computed it."
    )
    # An attempt whose words the SQL does not contradict is shown as it is.
    plain = by_country(answerable=False, unsupported="자기 참조", reason="자기 참조 조회입니다.")
    kept = answer("트랙 평균 길이는 몇 분이야?", SNAPSHOT,
                  client=FakeModel(plain.model_dump(mode="json")), model_id="m",
                  run_sql=lambda *a: result_rows(), today=date(2026, 7, 29),
                  later=[LaterPath("ontop", ontop)])  # fmt: skip
    assert kept.fallthrough[0].shown is None and kept.spec.reason == "자기 참조 조회입니다."


PLAYLIST = table(
    "music.playlist",
    [column("playlist_id", "string", "identifier"), column("name", "string", "attribute")],
    role="dimension",
    grain_columns=["playlist_id"],
    # The name the analysis measured for the key: what a name filtered by is (audit row B6).
    names={"playlist_id": "name"},
)
ENTRY = table(
    "music.playlist_track",
    [column("playlist_id", "string", "identifier"), column("track_id", "string", "identifier")],
)
MUSIC = snapshot(
    [PLAYLIST, ENTRY], joins=[join("music.playlist_track", "music.playlist",
                                   ("playlist_id", "playlist_id"))],
)  # fmt: skip


def _named(value: str) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="music.playlist_track", aggregation="count", label="트랙 수")],
        filters=[Condition(table="music.playlist", column="name", op="=", value=value)],
    )


def test_a_name_several_rows_share_is_said():
    asked: list[str] = []

    def run(table_id, sql):
        asked.append(sql)
        rows = [["1"], ["8"]] if "'Music'" in sql else [["3"]]
        return QueryResult(columns=["key"], rows=rows, scanned_bytes=0)

    [said] = shared_name_notes(MUSIC, _named("Music"), run)
    assert said.code == "filter.shared_name" and "1, 8" in said.text and "2개" in said.text
    assert shared_name_notes(MUSIC, _named("Jazz"), run) == []  # one row: nothing said
    # The key itself, or no runner: nothing read.
    by_key = _named("1").model_copy(update={"filters": [
        Condition(table="music.playlist", column="playlist_id", op="=", value="1")]})  # fmt: skip
    assert (
        shared_name_notes(MUSIC, by_key, run) == []
        and shared_name_notes(MUSIC, _named("Music"), None) == []
    )


def test_a_denial_of_another_step_than_the_sql_s_is_true_and_stays():
    """A sentence "환율 정보가 없어 원화로 환산하지 않았습니다" beside a SQL turning
    cents into dollars by / 100 is kept: it answers a part of the question, truly (a
    conversion by a rate is no fixed factor's: its writer claims no not_converted)."""
    cents = "SELECT SUM(cents) / CAST(100 AS DOUBLE) AS usd FROM shop.invoice"
    text = "센트 단위를 달러로 환산했습니다. 환율 정보가 없어 원화로 환산하지 않았습니다."
    assert held_to_sql(text, [], cents) == text
    # The very conversion denied: dropped, by its factor.
    for denial in ("달러로 환산하지 않았습니다.", "100으로 나누지 않았습니다."):
        assert held_to_sql(denial, [said("not_converted", denial, "100")], cents) == ""
    # Another factor than the SQL's: another conversion, kept.
    seconds = "초를 분으로 바꾸지 않았습니다."
    assert held_to_sql(seconds, [said("not_converted", seconds, "60")], cents) == seconds
    # A filter by another value than the SQL's, a join to itself the SQL does not make.
    by_status = "SELECT COUNT(*) FROM shop.invoice WHERE status = 'paid'"
    country = "국가로 필터링하지 않았습니다."
    assert held_to_sql(country, [said("not_filtered", country, "KR")], by_status) == country
    joined = "SELECT * FROM shop.invoice i JOIN shop.customer c ON i.cid = c.id"
    kept = "자기 참조 조회는 하지 않았습니다."
    itself = [said("not_self_joined", kept)]
    assert held_to_sql(kept, itself, joined) == kept and held_to_sql(kept, itself, SELF_JOIN) == ""
    # A denial of any join, beside one.
    unjoined = "고객 테이블과 조인하지 않았습니다."
    assert held_to_sql(unjoined, [said("not_joined", unjoined)], joined) == ""


def test_a_column_is_a_name_as_measured_not_as_called():
    """A column called `name` the analysis measured no name of the key (no names entry)
    is read for no shared name; one measured so is, whatever it is called."""
    asked: list[str] = []

    def run(table_id, sql):
        asked.append(sql)
        return QueryResult(columns=["key"], rows=[["1"], ["8"]], scanned_bytes=0)

    unnamed = MUSIC.model_copy(
        update={"tables": [PLAYLIST.model_copy(update={"names": {}}), ENTRY]}
    )
    assert shared_name_notes(unnamed, _named("Music"), run) == [] and asked == []
    titled = PLAYLIST.model_copy(
        update={
            "columns": [*PLAYLIST.columns[:1], column("x1", "string", "attribute")],
            "names": {"playlist_id": "x1"},
        }
    )
    spec = _named("Music").model_copy(
        update={"filters": [Condition(table="music.playlist", column="x1", op="=", value="Music")]}
    )
    known = MUSIC.model_copy(update={"tables": [titled, ENTRY]})
    assert [n.code for n in shared_name_notes(known, spec, run)] == ["filter.shared_name"]


def test_a_shared_name_is_read_with_the_rows_the_answer_kept():
    """A question's "playlist_id 1인 Music" counts playlist 1 alone; the note must not
    say 1 and 8 were counted together (the probe reading the name alone)."""
    asked: list[str] = []

    def run(table_id, sql):
        asked.append(sql)
        rows = [["1"]] if "'1'" in sql else [["1"], ["8"]]
        return QueryResult(columns=["key"], rows=rows, scanned_bytes=0)

    scoped = _named("Music").model_copy(
        update={"filters": [*_named("Music").filters,
                            Condition(table="music.playlist", column="playlist_id", op="=",
                                      value="1")]}
    )  # fmt: skip
    assert shared_name_notes(MUSIC, scoped, run) == []
    assert "'Music'" in asked[-1] and "'1'" in asked[-1]
    # The name alone: both, said.
    assert [n.code for n in shared_name_notes(MUSIC, _named("Music"), run)] == [
        "filter.shared_name"
    ]


def test_a_conversion_between_other_units_than_the_sql_s_is_kept():
    """A sentence "환율 정보가 없어 달러를 원화로 환산하지 않았습니다" beside a SQL
    turning cents into dollars by / 100 is kept, in any language: its writer claims no
    fixed factor's conversion."""
    cents = "SELECT SUM(cents) / CAST(100 AS DOUBLE) AS usd FROM shop.invoice"
    for kept in (
        "환율 정보가 없어 달러를 원화로 환산하지 않았습니다.",
        "Dollars were not converted to KRW.",
        "ドルを円に換算していません。",
    ):
        assert held_to_sql(kept, [], cents) == kept, kept
    cut = "センチをドルに換算していません。"
    assert held_to_sql(cut, [said("not_converted", cut, "100")], cents) == ""


@pytest.mark.parametrize(
    ("scaled", "factors"),
    [
        # As a plan writes a unit turned exactly: a hundredth of it is it over a hundred.
        ("SUM(t.cents * CAST('0.01' AS DECIMAL(3, 2)))", {"0.01", "100"}),
        ("SUM(t.cents * CAST('0.001' AS DECIMAL(4, 3)))", {"0.001", "1000"}),
        ("SUM(t.cents) * 0.01", {"0.01", "100"}),
        ("SUM(t.packs * CAST('500' AS DECIMAL(3, 0)))", {"500"}),
        ("SUM(t.cents) * 0.3", {"0.3"}),
        ("SUM(t.cents) / CAST(100 AS DOUBLE)", {"100"}),
        # A text that is no number a plan writes, and a value that is no part of one.
        ("SUM(t.cents * CAST('0.01' AS VARCHAR))", set()),
        ("SUM(t.cents * t.rate)", set()),
        ("SUM(t.cents)", set()),
    ],
)
def test_the_numbers_a_value_is_scaled_by_are_read_as_a_plan_writes_them(
    scaled: str, factors: set[str]
):
    sql = f"SELECT {scaled} AS x FROM shop.invoice t"
    assert scale_factors(sql) == factors
    denied = "It was not converted to dollars."
    kept = held_to_sql(denied, [said("not_converted", denied, "100")], sql)
    assert kept == ("" if "100" in factors else denied)


SCORED = table(
    "music.playlist",
    [column("playlist_id", "bigint", "identifier"), column("name", "string", "attribute"),
     column("score", "bigint", "measure")],
    role="dimension",
    grain_columns=["playlist_id"],
    names={"playlist_id": "name"},
)  # fmt: skip


def test_a_numeric_condition_is_read_as_a_number():
    """`score >= 10` is read as a number in the name probe (as text, '2' >= '10'), so a
    playlist the answer left out is never said to be counted."""
    known = snapshot([SCORED, ENTRY], joins=[join("music.playlist_track", "music.playlist",
                                                  ("playlist_id", "playlist_id"))])  # fmt: skip
    asked: list[str] = []

    def run(table_id, sql):
        asked.append(sql)
        return QueryResult(columns=["key"], rows=[["8"]], scanned_bytes=0)

    scored = _named("Music").model_copy(
        update={"filters": [*_named("Music").filters,
                            Condition(table="music.playlist", column="score", op=">=",
                                      value="10")]}
    )  # fmt: skip
    assert shared_name_notes(known, scored, run) == []
    assert '"score" >= 10' in asked[-1] and "'10'" not in asked[-1]
    # A value not of the column's type says nothing (no probe).
    odd = scored.model_copy(update={"filters": [*_named("Music").filters, Condition(
        table="music.playlist", column="score", op=">=", value="ten")]})  # fmt: skip
    asked.clear()
    assert shared_name_notes(known, odd, run) == [] and asked == []


def test_a_metrics_unknown_is_noted_in_the_readers_language():
    from core.knowledge.forms import unknown_id
    from core.knowledge.model import TextForm

    said = "환불 여부를 나타내는 컬럼이 없어 모든 결제가 포함된다."
    english = "No column tells refunds apart, so every payment is included."
    metric = next(m for m in SNAPSHOT.metrics if m.id == "dw.sales.revenue")
    assert unknown_id(metric, said).startswith("dw.sales.revenue#")
    noted = metric.model_copy(
        update={
            "unknowns": [said],
            "unknown_forms": {
                said: {"en": TextForm(description=english, origin="generated", basis="b")}
            },
        }
    )
    known = SNAPSHOT.model_copy(
        update={"metrics": [noted if m.id == metric.id else m for m in SNAPSHOT.metrics]}
    )

    def caveats(question, **language):
        found = answer(
            question, known, client=FakeModel(by_country().model_dump(mode="json")),
            model_id="m", run_sql=lambda *a: result_rows(), today=date(2026, 7, 29), **language,
        )  # fmt: skip
        return [n.params["text"] for n in found.notes if n.code == "metric.caveat"]

    assert caveats("국가별 매출") == [said]
    assert caveats("Revenue by country", response_language="en") == [english]
    # A language it has no form in says its own words.
    assert caveats("国別の売上", response_language="ja") == [said]
