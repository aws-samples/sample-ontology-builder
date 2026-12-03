"""One measure of two sides (departure and arrival delay): a figure on one read on the
other where the knowledge compares it so, and a question naming no side asked which, in
one question with the thresholds ("지연된 항공편 비율" is not read as the departure's,
never asked). Synthetic tables only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge
from core.knowledge.thresholds import parallel, with_parallel_readings, with_threshold_readings
from core.query.metric_choice import threshold_choice
from core.query.spec import Measure, QuerySpec, Stated

TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("out_late", "bigint", "measure", label="출발 지연"),
        column("in_late", "bigint", "measure", label="도착 지연"),
        column("air", "bigint", "measure", label="비행 시간"),
        column("far", "bigint", "measure", label="비행 거리"),
    ],
    key_columns=["id"],
    key_verified=True,
)


def count(name, label, *filters, over=None, unknowns=()):
    return MetricKnowledge(
        id=f"d.trips.{name}", name=name, label=label, table="d.trips", aggregation="count",
        target_column=None, filters=list(filters), time_column=None,
        divide_by=f"d.trips.{over}" if over else None, unknowns=list(unknowns),
    )  # fmt: skip


ALL = count("trips", "운행 건수")
OUT_RATE = count(
    "out_rate", "출발 지연 비율", Filter(column="out_late", op=">", value="0"), over="trips"
)
IN_COUNT = count(
    "in_late", "도착 지연 건수", Filter(column="in_late", op=">", value="0"),
    unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
)  # fmt: skip


def known():
    base = snapshot([TRIPS], metrics=[ALL, OUT_RATE, IN_COUNT])
    return with_threshold_readings(with_parallel_readings(base))


def test_parallel_columns_are_read_from_their_labels():
    assert parallel(TRIPS, "out_late", "in_late")
    assert not parallel(TRIPS, "air", "far")  # what they measure differs
    assert not parallel(TRIPS, "out_late", "air")


def test_a_figure_on_one_side_is_read_on_the_other_the_knowledge_compares_so():
    names = {m.name: m for m in known().metrics}
    made = names["out_rate_on_in_late"]
    assert made.label == "도착 지연 비율"
    assert [(f.column, f.op, f.value) for f in made.filters] == [("in_late", ">", "0")]
    assert "out_rate_on_in_late_at_15" in names and "out_rate_at_15" in names
    # No side the knowledge compares so: none.
    bare = snapshot([TRIPS], metrics=[ALL, OUT_RATE])
    assert with_parallel_readings(bare) == bare


def spec():
    return QuerySpec(answerable=True, measures=[Measure(metric=OUT_RATE.id, label="지연 비율")])


def said(written: QuerySpec, value: float, op: str, quote: str) -> QuerySpec:
    """`written` with the number the intent read the question comparing each metric's
    column with: listed once (QuerySpec.stated), each such measure holding its place
    (Measure.stated)."""
    number = Stated(kind="number", value=value, op=op, quote=quote)
    place = len(written.stated)
    return written.model_copy(
        update={
            "stated": [*written.stated, number],
            "measures": [
                m.model_copy(update={"stated": [*m.stated, place]}) if m.metric else m
                for m in written.measures
            ],
        }
    )


def test_a_question_naming_no_side_is_asked_once_with_the_readings():
    data = known()
    by = {m.id: m for m in data.metrics}
    _, asked = threshold_choice(data, spec(), "지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 4
    _, asked = threshold_choice(data, spec(), "출발 지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 2
    assert all("출발" in o.label for o in asked.options)
    out, asked = threshold_choice(
        data, said(spec(), 15, ">", "15분 넘게"), "도착이 15분 넘게 지연된 운행 비율은?"
    )
    assert asked is None and by[out.measures[0].metric].name == "out_rate_on_in_late_at_15"
    _, asked = threshold_choice(
        data, said(spec(), 15, ">", "15분 넘게"), "15분 넘게 지연된 운행 비율은?"
    )
    assert asked is not None and len(asked.options) == 2


def test_the_copy_reads_every_reference_on_the_other_side():
    """The question "도착 지연 평균" averages the arrival column, not the departure's (6.67
    for 20). The column it computes, each condition and what it divides by move; one that
    cannot is no copy."""
    from test_query_semantics import _ran, loaded

    from core.query.plan import compile_plan

    late_out = Filter(column="out_late", op=">", value="0")
    mean = MetricKnowledge(
        id="d.trips.out_mean", name="out_mean", label="출발 지연 평균", table="d.trips",
        aggregation="avg", target_column="out_late", filters=[late_out], time_column=None,
    )  # fmt: skip
    made = {
        m.name: m
        for m in with_parallel_readings(snapshot([TRIPS], metrics=[ALL, mean, IN_COUNT])).metrics
    }
    copy = made["out_mean_on_in_late"]
    assert (copy.target_column, [f.column for f in copy.filters]) == ("in_late", ["in_late"])
    known = snapshot([TRIPS], metrics=[ALL, mean, IN_COUNT, copy])
    rows = {"d.trips": [("a", 5, 30, 1, 1), ("b", 10, 10, 1, 1), ("c", 0, 0, 1, 1)]}
    sql = compile_plan(
        known, QuerySpec(answerable=True, measures=[Measure(metric=copy.id, label="x")])
    ).sql
    assert _ran(loaded(known, rows), sql) == [(20.0,)]
    # Divided by a count of the departure column that no metric reads on arrival: none.
    timed = count(
        "out_timed", "출발 기록 수", Filter(column="out_late", op="is not null", value="")
    )
    share = count("out_share", "출발 지연 비율", late_out, over="out_timed")
    bare = snapshot([TRIPS], metrics=[ALL, timed, share, IN_COUNT])
    assert "out_share_on_in_late" not in {m.name for m in with_parallel_readings(bare).metrics}


def test_a_question_asking_every_side_reads_each():
    """The question "출발·도착 지연 비율을 각각 비교" is not asked to pick one. Each side a
    measure; the readings asked once when the question says none."""
    from core.query.answer import _edited

    data = known()
    by = {m.id: m for m in data.metrics}
    out, asked = threshold_choice(data, spec(), "출발·도착 지연 비율을 각각 비교해줘")
    assert asked is not None and len(asked.options) == 2
    assert [by[m.metric].name for m in out.measures] == ["out_rate", "out_rate_on_in_late"]
    # An option reads both sides at its reading.
    edited = _edited(data, out, asked.options[1])
    assert edited is not None
    assert [by[m.metric].name for m in edited.measures] == [
        "out_rate_at_15",
        "out_rate_on_in_late_at_15",
    ]
    out, asked = threshold_choice(
        data, said(spec(), 15, ">", "15분 넘게"), "출발과 도착이 15분 넘게 지연된 비율을 비교해줘"
    )
    assert asked is None
    assert [by[m.metric].name for m in out.measures] == [
        "out_rate_at_15",
        "out_rate_on_in_late_at_15",
    ]


def test_a_rate_with_no_reading_of_its_own_is_asked_as_its_count_over_its_denominator():
    """The model reading "지연된 항공편 비율은?" on a rate published before its readings
    were made ("출발 지연 비율", dep_delay > 0 over every flight) is not answered unasked.
    The rate is its count over its denominator: the count's sides and readings are asked,
    and every option divides by the rate's denominator."""
    from core.query.answer import _edited

    out_count = count(
        "out_late", "출발 지연 건수", Filter(column="out_late", op=">", value="0"),
        unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
    )  # fmt: skip
    counted = with_threshold_readings(snapshot([TRIPS], metrics=[ALL, out_count, IN_COUNT]))
    data = counted.model_copy(update={"metrics": [*counted.metrics, OUT_RATE]})
    out, asked = threshold_choice(data, spec(), "지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 4
    assert out.measures[0].divide_by == ALL.id
    for option in asked.options:
        edited = _edited(data, out, option)
        assert edited is not None and edited.measures[0].divide_by == ALL.id


def test_each_option_says_what_it_computes():
    """A label like "출발 지연 편수(15분 초과) (출발 지연 > 0)" reads as contradictory: an
    option's label is its side, threshold and kind, from its column and comparison."""
    from core.knowledge.model import TextForm
    from core.query.metric_choice import reading_label

    out_count = count(
        "out_late", "출발 지연 편수(15분 초과)", Filter(column="out_late", op=">", value="0"),
        unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
    )  # fmt: skip
    counted = with_threshold_readings(snapshot([TRIPS], metrics=[ALL, out_count, IN_COUNT]))
    data = counted.model_copy(update={"metrics": [*counted.metrics, OUT_RATE]})
    _, asked = threshold_choice(data, spec(), "지연된 운행 비율은?")
    assert asked is not None
    assert [o.label for o in asked.options] == [
        "출발 지연 0 초과 비율",
        "도착 지연 0 초과 비율",
        "출발 지연 15 초과 비율",
        "도착 지연 15 초과 비율",
    ]
    # Its unit, and the knowledge's language with the column's words in it.
    timed = TRIPS.model_copy(
        update={
            "columns": [
                c.model_copy(
                    update={
                        "unit": "min",
                        "i18n": {
                            "ja": TextForm(label="出発遅延", origin="generated", basis="b"),
                            "en": TextForm(label="Departure delay", origin="generated", basis="b"),
                        },
                    }
                )
                if c.name == "out_late"
                else c
                for c in TRIPS.columns
            ]
        }
    )
    ko = snapshot([timed])
    assert reading_label(ko, timed, ["out_late"], ">=", 15.0, "count") == "출발 지연 15min 이상 수"
    en = ko.model_copy(update={"base_language": "en"})
    assert (
        reading_label(en, timed, ["out_late"], ">", 15.0, "ratio")
        == "Departure delay over 15 min share"
    )
    ja = ko.model_copy(update={"base_language": "ja"})
    assert reading_label(ja, timed, ["out_late"], ">", 15.0, "ratio") == "出発遅延 15min超の割合"


def test_options_are_said_in_the_reader_s_language():
    """The options of one question back are in the language it was asked in, the columns'
    translations where the knowledge holds them, else their base labels."""
    from core.knowledge.model import TextForm

    def form(label):
        return TextForm(label=label, origin="generated", basis="b")

    words = {"out_late": ("Departure delay", "出発遅延"), "in_late": ("Arrival delay", "到着遅延")}
    trips = TRIPS.model_copy(
        update={
            "columns": [
                c.model_copy(
                    update={"i18n": {"en": form(words[c.name][0]), "ja": form(words[c.name][1])}}
                )
                if c.name in words
                else c
                for c in TRIPS.columns
            ]
        }
    )
    base = snapshot([trips], metrics=[ALL, OUT_RATE, IN_COUNT])
    data = with_threshold_readings(with_parallel_readings(base))
    for question, first in (
        ("지연된 운행 비율은?", "출발 지연 0 초과 비율"),
        ("What share of trips were late?", "Departure delay over 0 share"),
        ("遅延した運行の割合は?", "出発遅延 0超の割合"),
    ):
        _, asked = threshold_choice(data, spec(), question)
        assert asked is not None and asked.options[0].label == first, question
    # No translation: the base label, the reader's words around it.
    bare = with_threshold_readings(
        with_parallel_readings(snapshot([TRIPS], metrics=[ALL, OUT_RATE, IN_COUNT]))
    )
    _, asked = threshold_choice(bare, spec(), "What share of trips were late?")
    assert asked is not None and asked.options[0].label == "출발 지연 over 0 share"


def _own_denominators():
    """Each side's rate over its own side's recorded rows."""
    from core.knowledge.definitions import threshold_pairs
    from core.knowledge.model import DefinitionPair

    trips = TRIPS.model_copy(
        update={"columns": [*TRIPS.columns, column("origin", "string", "code", label="출발 공항")]}
    )
    metrics = []
    for side in ("out_late", "in_late"):
        for value in ("0", "15"):
            metrics.append(
                count(
                    f"{side}_{value}", f"{side} {value}", Filter(column=side, op=">", value=value)
                )
            )
        metrics.append(
            count(
                f"{side}_present", f"{side} 기록", Filter(column=side, op="is not null", value="")
            )
        )
        metrics.append(
            count(
                f"{side}_rate",
                f"{side} 비율",
                Filter(column=side, op=">", value="0"),
                over=f"{side}_present",
            )
        )
    data = snapshot([trips], metrics=metrics)
    return data.model_copy(
        update={
            "definition_pairs": [
                DefinitionPair(metrics=(a.id, b.id)) for a, b in threshold_pairs(data)
            ]
        }
    )


ROWS = {
    "d.trips": [
        ("a", 10, 10, 1, 1, "JFK"),
        ("b", None, 0, 1, 1, "JFK"),
        ("c", 0, None, 1, 1, "JFK"),
        ("d", 0, None, 1, 1, "LGA"),
    ]
}


def _ran_spec(data, spec_, question):
    from test_query_semantics import _ran, loaded

    from core.query.plan import compile_plan

    sql = compile_plan(data, spec_, question=question).sql
    return [round(v, 4) for v in _ran(loaded(data, ROWS), sql)[0]]


def test_each_side_divides_by_its_own_side_s_denominator():
    """The arrival count spread from the departure rate does not keep the departures'
    denominator ([1/3, 1/2], not [1/3, 1])."""
    data = _own_denominators()
    rate = QuerySpec(
        answerable=True, measures=[Measure(metric="d.trips.out_late_rate", label="지연 비율")]
    )
    rate = said(rate, 0, ">", "0분 넘게")
    question = "출발과 도착이 0분 넘게 지연된 운행 비율을 각각 비교해줘"
    out, asked = threshold_choice(data, rate, question)
    assert asked is None and _ran_spec(data, out, question) == [round(1 / 3, 4), 0.5]
    question = "도착이 0분 넘게 지연된 운행 비율은?"
    out, asked = threshold_choice(data, rate, question)
    assert asked is None and _ran_spec(data, out, question) == [0.5]


def test_a_spec_reading_both_sides_is_one_measure_a_side():
    """[출발, 도착] is not read as [출발, 도착, 도착]; and a side word inside another
    column's label ("출발 공항") is no side asked."""
    data = _own_denominators()
    both = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="d.trips.out_late_rate", label="출발 지연 비율"),
            Measure(metric="d.trips.in_late_rate", label="도착 지연 비율"),
        ],
    )
    question = "출발이 0분 넘게 지연된 운행 비율과 도착이 0분 넘게 지연된 운행 비율을 각각 비교해줘"
    out, asked = threshold_choice(data, said(both, 0, ">", "0분 넘게"), question)
    assert asked is None and len(out.measures) == 2
    assert _ran_spec(data, out, question) == [round(1 / 3, 4), 0.5]
    arrival = QuerySpec(
        answerable=True, measures=[Measure(metric="d.trips.in_late_rate", label="도착 지연 비율")]
    )
    question = "출발 공항이 JFK인 운행 중 도착이 0분 넘게 지연된 운행 비율은?"
    out, asked = threshold_choice(data, said(arrival, 0, ">", "0분 넘게"), question)
    assert asked is None and len(out.measures) == 1
    assert _ran_spec(data, out, question) == [0.5]


def test_the_question_back_is_asked_in_the_reader_s_language():
    """The sentence of a question back follows the question's language too, as its options
    do (asked_words); Korean where none is set."""
    from core.query.asked_words import READER, asked

    data = with_threshold_readings(
        with_parallel_readings(snapshot([TRIPS], metrics=[ALL, OUT_RATE, IN_COUNT]))
    )
    for question, head in (
        ("지연된 운행 비율은?", "'지연 비율'은(는) 어느 기준으로 볼까요?"),
        ("What share of trips were late?", "Which threshold do you mean for '지연 비율'?"),
        ("遅延した運行の割合は?", "「지연 비율」はどの基準で見ますか?"),
    ):
        _, asking = threshold_choice(data, spec(), question)
        assert asking is not None and asking.question.startswith(head), question
    assert asked("service", options="A, B") == "어느 서비스 기준으로 볼까요? A, B"
    token = READER.set("en")
    try:
        assert asked("service", options="A, B") == "Which service do you mean? A, B"
        assert (
            asked("metric", word="sales", options="x") == "Which figure do you mean by 'sales'? x"
        )
    finally:
        READER.reset(token)
    assert asked("year", word="7월", options="2024年", language="ja").startswith("データには")


@pytest.mark.parametrize(
    ("question", "language", "opening"),
    [
        ("What share of trips were late?", None, "Which threshold do you mean"),
        ("지연된 운행 비율은?", "en", "Which threshold do you mean"),
        ("지연된 운행 비율은?", "ja", "「지연 비율」はどの基準で見ますか?"),
        ("What share of trips were late?", "ko", "'지연 비율'은(는) 어느 기준으로 볼까요?"),
    ],
)
def test_the_answer_path_uses_the_selected_language_before_the_question_s(
    question, language, opening
):
    from datetime import date

    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.asked_words import READER

    data = with_threshold_readings(
        with_parallel_readings(snapshot([TRIPS], metrics=[ALL, OUT_RATE, IN_COUNT]))
    )
    counter = iter(range(100))
    before = READER.get()
    got = answer(
        question, data, client=FakeModel(spec().model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [[str(next(counter))]], 0),
        today=date(2026, 10, 25), response_language=language,
    )  # fmt: skip
    assert got.status == "needs_clarification"
    assert got.clarification is not None
    assert got.clarification.question.startswith(opening)
    assert READER.get() == before


def test_rewriting_sides_keeps_every_measure_and_what_refers_to_it():
    """A departure count beside the departure and arrival rates is not taken for the
    departure rate and dropped, the difference of the two rates reading the arrival rate
    less the count (-1.75 for 0.25). Measures keep their places."""
    from core.query.spec import Derived

    data = _own_denominators()
    written = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="d.trips.out_late_rate", label="출발 지연 비율"),
            Measure(metric="d.trips.in_late_rate", label="도착 지연 비율"),
            Measure(metric="d.trips.out_late_0", label="출발 지연 건수"),
            Measure(label="비율 차이", derive=Derived(op="difference", of=0, other=1)),
        ],
    )
    question = (
        "출발과 도착이 0분 넘게 지연된 운행 비율을 각각 비교하고, "
        "출발 지연 운행 수와 두 비율의 차이도 알려줘"
    )
    out, asked = threshold_choice(data, said(written, 0, ">", "0분 넘게"), question)
    assert asked is None and len(out.measures) == 4
    assert _ran_spec(data, out, question) == [round(1 / 3, 4), 0.5, 1, round(1 / 3 - 0.5, 4)]


def test_each_side_asked_without_its_words_is_the_intent_s_reading_of_every_one():
    """ "지연 비율 둘 다 보여줘" names no side: every side is read where the intent read every
    one of the delays (stated_scopes), never by a list of words; a quote the question does
    not hold reads no side asked."""
    from core.query.spec import StatedScope

    data = known()
    question = "지연 비율 둘 다 보여줘"
    every = StatedScope(reading="every", of="지연", quote="지연 비율 둘 다")
    out, _ = threshold_choice(data, spec().model_copy(update={"scopes": [every]}), question)
    assert len(out.measures) == 2
    misquoted = every.model_copy(update={"quote": "지연 비율 각각"})
    out, asked = threshold_choice(data, spec().model_copy(update={"scopes": [misquoted]}), question)
    assert len(out.measures) == 1 and asked is not None
