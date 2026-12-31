"""A value the person gave between quote marks in a reply (a label to put on rows) is the
one the answer shows, on the QuerySpec path as on the others (query/told_parts.py,
spec_quotes_unheld): a spec writing labels that does not write it as told is sent back
once, told which, on whichever reading answers; written otherwise again, the answer says
so (told.value_unheld), never shows other words in silence.

BIRD-Interact s2v disaster_5: the question asked for the labels 'Health Crisis' and
'Normal Health Status'; asked back, the person defined the crisis and said to label the
areas 'Public Health Emergency' and the rest 'Standard Health Status'. The spec wrote the
question's labels on the reply's rule, its reason saying "as you asked", the first turn
on the reading after an unreadable one (never checked), the follow-up on a reading checked
for numbers alone."""

import sys
from pathlib import Path
from typing import Any

import pytest

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, ValueLabel
from core.query.answer import answer
from core.query.asked_outputs import AskedOutput
from core.query.engines import Authored
from core.query.intent import IntentError
from core.query.restricting_words import Restricting
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    QuerySpec,
)
from core.query.told_parts import (
    Told,
    quoted,
    said,
    spec_quotes_unheld,
    spec_repair,
    spec_unheld,
    told_with,
    unheld,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_join_choices import world as flights
from test_query import SNAPSHOT, FakeModel, told
from test_query_semantics import TODAY, column, join, on_duck, snapshot, table

# The real failed question, its two replies and its follow-up (s2v disaster_5), word for word
# (the replies' multiplication sign and the follow-up's typographic quotes escaped).
QUESTION = (
    "Could you calculate the Health Resilience Score for all disaster areas and identify which "
    "ones are facing a Health Crisis? List the registry ID, the actual Health Resilience Score "
    "value, and label each area that meets Health Crisis standard as 'Health Crisis', otherwise "
    "'Normal Health Status'. Please sort the results."
)
SCORE_REPLY = (
    "It's the Public Health Resilience Score: water quality index \u00d7 0.4 + sanitation "
    "coverage \u00d7 0.3 + vaccination coverage \u00d7 0.3. Round it to 2 decimal places."
)
CRISIS_REPLY = (
    "By Health Crisis I mean what we call a Public Health Emergency. An area qualifies when all "
    "three of these are true:\n- Disease risk is High.\n- Water quality index is below 50.\n- The "
    "Health Resilience Score is below 40. That's the same score you described: water quality "
    "\u00d7 0.4 + sanitation coverage \u00d7 0.3 + vaccination coverage \u00d7 0.3.\n\nNone of "
    "your four options matches exactly. Medical emergency capacity isn't part of it.\n\nLabel "
    "those areas 'Public Health Emergency' and all others 'Standard Health Status'. Please also "
    "show both the "
    "environment health registry ID and the disaster registry ID. Sort by score from lowest to "
    "highest."
)
FOLLOW_UP = (
    "Now I just want the information of disasters whose hazard type is \u2018Earthquake\u2019."
)
ANSWERED = [
    {"term": "Health Resilience Score", "meaning": SCORE_REPLY},
    {"term": "Health Crisis", "meaning": CRISIS_REPLY},
]
TOLD = ("Public Health Emergency", "Standard Health Status")
ASKED = ("Health Crisis", "Normal Health Status")
LABELLED = "Label those areas 'Public Health Emergency' and all others 'Standard Health Status'."

AREAS = "health.areas"
KNOWN = snapshot(
    [
        table(
            AREAS,
            [
                column("area_id", "string", "identifier", label="Environment health registry ID"),
                column("disaster_id", "string", "identifier", label="Disaster registry ID"),
                column(
                    "disease_risk", "string", "code", label="Disease risk", values=["High", "Low"]
                ),
                column("water_quality", "double", "measure", label="Water quality index"),
                column("sanitation", "double", "measure", label="Sanitation coverage"),
                column("vaccination", "double", "measure", label="Vaccination coverage"),
            ],
        ),
        table(
            "health.disasters",
            [
                column("disaster_id", "string", "identifier", label="Disaster registry ID"),
                column(
                    "hazard_type",
                    "string",
                    "code",
                    label="Hazard type",
                    values=["Earthquake", "Flood"],
                ),
            ],
            role="dimension",
        ),
    ],
    [join(AREAS, "health.disasters", ("disaster_id", "disaster_id"))],
)
# Scores (water * 0.4 + sanitation * 0.3 + vaccination * 0.3): A1 36, A2 48, A3 26, A4 30,
# A5 19. Each of the crisis's three conditions keeps one area out of it (A2 its score, A3
# its Low risk, A4 its water 60): A1 and A5 alone are in it. D1 and D3 are earthquakes.
ROWS = {
    AREAS: [
        ("A1", "D1", "High", 30.0, 40.0, 40.0),
        ("A2", "D1", "High", 45.0, 50.0, 50.0),
        ("A3", "D2", "Low", 20.0, 30.0, 30.0),
        ("A4", "D2", "High", 60.0, 10.0, 10.0),
        ("A5", "D3", "High", 10.0, 20.0, 30.0),
    ],
    "health.disasters": [("D1", "Earthquake"), ("D2", "Flood"), ("D3", "Earthquake")],
}


def _column(name: str) -> dict[str, Any]:
    return {"column": {"table": AREAS, "column": name}}


def _times(e: dict[str, Any], n: float) -> dict[str, Any]:
    return {"op": "*", "left": e, "right": {"number": n}}


SCORE = {
    "op": "+",
    "left": {
        "op": "+",
        "left": _times(_column("water_quality"), 0.4),
        "right": _times(_column("sanitation"), 0.3),
    },
    "right": _times(_column("vaccination"), 0.3),
}


def labelled(crisis: str, otherwise: str, *, earthquake: bool = False) -> dict[str, Any]:
    """s2v's reading of the question: each area's two registry IDs, its label by the crisis
    the reply defined, and its score, lowest first; of the earthquakes alone (the follow-up)."""
    risky = {"table": AREAS, "column": "disease_risk", "op": "=", "value": "High"}
    unsafe = {"table": AREAS, "column": "water_quality", "op": "<", "value": "50"}
    low = {"compared": {"expression": SCORE, "op": "<", "value": 40}}
    return {
        "answerable": True,
        "reason": "Areas are labelled as you asked.",
        "dimensions": [
            {"table": AREAS, "column": "area_id", "label": "Environment health registry ID"},
            {"table": AREAS, "column": "disaster_id", "label": "Disaster registry ID"},
            {
                "table": AREAS,
                "label": "Health status",
                "labels": {
                    "branches": [{"when": {"all_of": [risky, unsafe, low]}, "label": crisis}],
                    "otherwise": otherwise,
                },
            },
        ],
        "measures": [{"table": AREAS, "aggregation": "max", "expression": SCORE, "label": "Score"}],
        "sort": {"measure": 0, "lowest": True},
        "filters": (
            [
                {
                    "table": "health.disasters",
                    "column": "hazard_type",
                    "op": "=",
                    "value": "Earthquake",
                }
            ]
            if earthquake
            else []
        ),
    }


class Written:
    """The specs as the model would have written them, one a reading (the last again past
    them; None a reading not in shape), each request kept."""

    name = "written"

    def __init__(self, *specs: dict[str, Any] | None) -> None:
        self.specs = specs
        self.requests: list[Any] = []

    def author(self, request: Any) -> Authored:
        self.requests.append(request)
        spec = self.specs[min(len(self.requests), len(self.specs)) - 1]
        if spec is None:
            raise IntentError("not a spec", raw='{"answerable": "yes"}')
        return Authored(QuerySpec.model_validate(spec), {})


def asked(question: str, *specs: dict[str, Any] | None, **options: Any):
    engine = Written(*specs)
    options.setdefault("answered", ANSWERED)
    got = answer(
        question,
        KNOWN,
        client=None,
        model_id="m",
        run_sql=on_duck(KNOWN, ROWS),
        today=TODAY,
        engine=engine,
        later=(),
        check=False,
        **options,
    )
    return got, engine.requests


def shown(got) -> list[list[str]]:
    """Each row's area, its label and its score."""
    return [[r[0], r[2], r[3]] for r in got.rows]


def unwritten(got) -> list[str]:
    return [n.params["value"] for n in got.notes if n.code == "told.value_unheld"]


ALL = [
    ("A5", 0, "19.0"),
    ("A3", 1, "26.0"),
    ("A4", 1, "30.0"),
    ("A1", 0, "36.0"),
    ("A2", 1, "48.0"),
]


def rows(labels: tuple[str, str], *, earthquake: bool = False) -> list[list[str]]:
    return [[a, labels[k], s] for a, k, s in ALL if not earthquake or a not in ("A3", "A4")]


def test_a_label_a_reply_quotes_that_the_spec_writes_otherwise_is_unheld():
    with told_with(ANSWERED, [QUESTION]):
        lost = spec_quotes_unheld(KNOWN, QuerySpec.model_validate(labelled(*ASKED)))
        assert [(u.kind, u.term, u.missing, u.words) for u in lost] == [
            ("value", "Health Crisis", "Public Health Emergency", LABELLED),
            ("value", "Health Crisis", "Standard Health Status", LABELLED),
        ]
        assert spec_quotes_unheld(KNOWN, QuerySpec.model_validate(labelled(*TOLD))) == []
        # Its reason saying the reply's labels writes none of them.
        said_so = labelled(*ASKED) | {"reason": f"Labelled '{TOLD[0]}' or '{TOLD[1]}'."}
        assert len(spec_quotes_unheld(KNOWN, QuerySpec.model_validate(said_so))) == 2


def test_the_real_question_s_reading_is_sent_back_once_told_the_reply_s_labels():
    got, requests = asked(QUESTION, labelled(*ASKED), labelled(*TOLD))
    assert got.status == "answered" and len(requests) == 2
    assert shown(got) == rows(TOLD)
    retry = requests[1].failed[1]
    assert f"'{TOLD[0]}'" in retry and f"'{TOLD[1]}'" in retry
    # The labels it wrote, beside them: what to change, never what to add.
    assert f"'{ASKED[0]}', '{ASKED[1]}'" in retry
    assert unwritten(got) == []


def test_a_reading_writing_the_question_s_labels_again_is_answered_and_says_the_reply_s():
    got, requests = asked(QUESTION, labelled(*ASKED))
    assert got.status == "answered" and len(requests) == 2
    assert f"'{TOLD[0]}'" in requests[1].failed[1]
    assert shown(got) == rows(ASKED)
    assert unwritten(got) == list(TOLD)


def test_the_reading_after_an_unreadable_one_is_held_to_the_reply_s_labels_too():
    # s2v's first turn: its first reading not in shape, the one after it never checked.
    got, requests = asked(QUESTION, None, labelled(*ASKED), labelled(*TOLD))
    assert got.status == "answered" and len(requests) == 3
    assert shown(got) == rows(TOLD)
    assert unwritten(got) == []


def test_a_follow_up_is_held_to_the_reply_s_labels_as_its_first_question_was():
    history = [{"question": QUESTION, "summary": "Each area's label and score."}]
    got, requests = asked(
        FOLLOW_UP,
        labelled(*ASKED, earthquake=True),
        labelled(*TOLD, earthquake=True),
        history=history,
    )
    assert got.status == "answered" and len(requests) == 2
    assert f"'{TOLD[0]}'" in requests[1].failed[1]
    assert shown(got) == rows(TOLD, earthquake=True)
    assert unwritten(got) == []


def test_a_reply_quoting_no_label_leaves_the_question_s_and_sends_no_label_back():
    answered = [
        ANSWERED[0],
        {"term": "Health Crisis", "meaning": CRISIS_REPLY.replace(LABELLED, "")},
    ]
    got, requests = asked(QUESTION, labelled(*ASKED), answered=answered)
    assert got.status == "answered"
    assert shown(got) == rows(ASKED)
    assert unwritten(got) == []
    # Sent back for the score's rounding alone (a number its spec holds nowhere), as before.
    spec = QuerySpec.model_validate(labelled(*ASKED))
    with told_with(answered, [QUESTION]):
        assert spec_quotes_unheld(KNOWN, spec) == []
        assert [r.failed[1] for r in requests[1:]] == [spec_repair(spec_unheld(KNOWN, spec), spec)]


def test_a_column_a_reply_names_in_quote_marks_is_held_by_the_answer_s_column_so_named():
    # The spec's SQL names its outputs d0, m0: the answer shows them by its labels.
    reply = f"{CRISIS_REPLY} Show the score as 'Resilience Index'."
    spec = labelled(*TOLD)
    spec["measures"][0]["label"] = "Resilience Index"
    got, _ = asked(
        QUESTION, spec, answered=[ANSWERED[0], {"term": "Health Crisis", "meaning": reply}]
    )
    assert got.status == "answered" and "Resilience Index" in got.columns
    assert unwritten(got) == []


# The question in Korean, its reply quoting the labels by other quote marks: in Korean, or
# in English in a Korean reply (the words quoted, never translated into the question's).
KO_QUESTION = (
    "모든 재난 지역의 보건 회복력 점수를 계산하고 어느 곳이 보건 위기인지 알려 주세요. 등록 ID와 "
    "점수를 보여 주고, 기준에 맞는 지역은 '보건 위기', 그 밖에는 '정상 보건 상태'로 표시해 주세요."
)
KO_CRISIS = (
    "보건 위기는 질병 위험이 High이고 수질 지수가 50 미만이고 보건 회복력 점수가 40 미만인 "
    "지역입니다. 그런 지역은 {crisis}, 나머지는 모두 {otherwise}(으)로 표시해 주세요."
)
KO_SCORE = "수질 지수 \u00d7 0.4 + 위생 시설 보급률 \u00d7 0.3 + 백신 접종률 \u00d7 0.3"


@pytest.mark.parametrize(
    ("marks", "labels"),
    [
        ("「{}」", ("공중보건 비상", "표준 보건 상태")),
        ("“{}”", TOLD),
    ],
)
def test_labels_quoted_by_other_marks_or_in_another_language_are_written_as_quoted(marks, labels):
    reply = KO_CRISIS.format(crisis=marks.format(labels[0]), otherwise=marks.format(labels[1]))
    answered = [
        {"term": "보건 회복력 점수", "meaning": KO_SCORE},
        {"term": "보건 위기", "meaning": reply},
    ]
    got, requests = asked(
        KO_QUESTION, labelled("보건 위기", "정상 보건 상태"), labelled(*labels), answered=answered
    )
    assert got.status == "answered" and len(requests) == 2
    assert shown(got) == rows(labels)
    assert unwritten(got) == []


def test_the_writer_is_told_the_reply_s_labels_in_the_conversation_it_reads():
    bad, good = labelled(*ASKED), labelled(*TOLD)

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = bad if not self.calls else good
            return super().converse(**request)

    model = Model(bad)
    got = answer(
        QUESTION, KNOWN, client=model, model_id="m", run_sql=on_duck(KNOWN, ROWS), today=TODAY,
        later=(), check=False, answered=ANSWERED,
    )  # fmt: skip
    assert got.status == "answered" and len(model.calls) == 2
    assert LABELLED in told(model.calls[1])
    assert shown(got) == rows(TOLD)


def test_a_reading_that_chose_a_relationship_is_never_sent_back_and_says_the_label():
    # Only that reading may run (a role chosen): sent back, none would follow it.
    known, spec, rows_of = flights()
    busy = Measure(
        label="규모",
        labels=Labels(
            branches=[
                LabelBranch(
                    when=ConditionTree(figure=MeasureCompare(measure=0, op=">=", value=2)),
                    label="많음",
                )
            ],
            otherwise="적음",
        ),
    )
    chosen = spec.model_copy(
        update={
            "dimensions": [spec.dimensions[0].model_copy(update={"via": ["origin"]})],
            "measures": [*spec.measures, busy],
        }
    )
    engine = Written(chosen.model_dump(mode="json"))
    reply = "2편 이상이면 '바쁨', 아니면 '한산'으로 표시해 주세요."
    got = answer(
        "출발 주별 항공편 수와 규모", known, client=None, model_id="m",
        run_sql=on_duck(known, rows_of), today=TODAY, engine=engine, later=(), check=False,
        answered=[{"term": "규모", "meaning": reply}],
    )  # fmt: skip
    assert got.status == "answered" and len(engine.requests) == 1
    assert unwritten(got) == ["바쁨", "한산"]


def _by_size(**extra: Any) -> QuerySpec:
    """Sales by country (test_query.SNAPSHOT) with a size label on each row."""
    size = Dimension(
        table="dw.sales",
        label="크기",
        labels=Labels(
            branches=[
                LabelBranch(
                    when=Condition(table="dw.sales", column="amt", op=">", value="5"), label="High"
                )
            ],
            otherwise="Low",
        ),
    )
    by_country = Dimension(table="dw.sales", column="country_cd", label="국가")
    return QuerySpec(
        answerable=True,
        **{
            "measures": [Measure(metric="dw.sales.revenue", label="매출")],
            "dimensions": [by_country, size],
            **extra,
        },
    )


RISK = [
    {
        "term": "risk zone",
        "meaning": "By 'risk zone' I mean the 'risky' sales, over 5: call them 'Risk' and the "
        "rest 'Safe'.",
    }
]


def test_a_quote_naming_a_word_is_no_value_and_a_spec_of_no_labels_shows_none():
    """A quote of a definition's word in hand, or of words the person's questions write
    whole, names something: no value to write. A spec writing no labels shows none of the
    reply's words as values: its SQL is held to them (said), it is never sent back."""
    with told_with(RISK, ["Label the risky sales."]):
        assert [u.missing for u in spec_quotes_unheld(SNAPSHOT, _by_size())] == ["Risk", "Safe"]
        plain = _by_size().model_copy(update={"dimensions": _by_size().dimensions[:1]})
        assert spec_quotes_unheld(SNAPSHOT, plain) == []
    with told_with(RISK):
        assert [u.missing for u in spec_quotes_unheld(SNAPSHOT, _by_size())] == [
            "risky",
            "Risk",
            "Safe",
        ]


def test_a_value_its_own_texts_write_is_held_and_its_words_hold_none():
    with told_with(RISK, ["Label the risky sales."]):
        # A label, a condition's value, an inner query's label: its own texts.
        relabelled = _by_size(
            filters=[Condition(table="dw.sales", column="server_cd", op="!=", value="Safe")]
        )
        assert [u.missing for u in spec_quotes_unheld(SNAPSHOT, relabelled)] == ["Risk"]
        inner = QuerySpec(
            answerable=True,
            over=InnerQuery(
                dimensions=_by_size().dimensions,
                measures=[Measure(metric="dw.sales.revenue", label="매출")],
            ),
            measures=[Measure(table="over", aggregation="count", label="수")],
        )
        assert [u.missing for u in spec_quotes_unheld(SNAPSHOT, inner)] == ["Risk", "Safe"]
        # What narrows its rows, the question's words for what it shows: none of them.
        worded = _by_size(
            restricting=[Restricting(words="Risk", by=["dw.sales.amt"])],
            outputs=[AskedOutput(asked="Risk or Safe", column="크기")],
        )
        assert [u.missing for u in spec_quotes_unheld(SNAPSHOT, worded)] == ["Risk", "Safe"]
    # A metric it names holds its own conditions' values.
    flagged = MetricKnowledge(
        id="dw.sales.flagged", name="flagged", label="flagged", table="dw.sales",
        aggregation="sum", target_column="amt", time_column="base_dt",
        filters=[Filter(column="expt_yn", op="=", value="Flagged")],
    )  # fmt: skip
    known = SNAPSHOT.model_copy(update={"metrics": [*SNAPSHOT.metrics, flagged]})
    kept = [{"term": "kept sales", "meaning": "Only the 'Flagged' sales; label them 'High'."}]
    with told_with(kept):
        named = _by_size(measures=[Measure(metric="dw.sales.flagged", label="flagged")])
        assert spec_quotes_unheld(known, named) == []
        assert [u.missing for u in spec_quotes_unheld(known, _by_size())] == ["Flagged"]


FLEET = "depot.vehicles"
_LOAD = {"table": FLEET, "column": "load", "op": ">", "value": "10"}
TRUCKS = {"table": FLEET, "column": "kind", "op": "=", "value": "Truck"}
ONLY = "I mean the 'Truck' kind only, not 'Van'. One is overloaded when its load is over 10."


def fleet(**kind: Any):
    return snapshot(
        [
            table(
                FLEET,
                [
                    column("vehicle_id", "string", "identifier", label="Vehicle"),
                    column("kind", "string", "code", label="Kind", **kind),
                    column("load", "double", "measure", label="Load"),
                ],
            )
        ]
    )


DEPOT = fleet(values=["Truck", "Van", "Bus"])


def overloaded(reason: str, *filters: dict[str, Any]) -> dict[str, Any]:
    return {
        "answerable": True,
        "reason": reason,
        "dimensions": [
            {"table": FLEET, "column": "vehicle_id", "label": "Vehicle"},
            {
                "table": FLEET,
                "label": "Overloaded",
                "labels": {"branches": [{"when": _LOAD, "label": "Yes"}], "otherwise": "No"},
            },
        ],
        "measures": [{"table": FLEET, "aggregation": "max", "column": "load", "label": "Load"}],
        "sort": {"measure": 0},
        "filters": list(filters),
    }


def of_the_fleet(reason: str):
    engine = Written(overloaded(reason, TRUCKS))
    got = answer(
        "Which trucks are overloaded? Mark each one Yes or No.",
        DEPOT,
        client=None,
        model_id="m",
        run_sql=on_duck(
            DEPOT,
            {FLEET: [("V1", "Truck", 12.0), ("V2", "Truck", 8.0), ("V3", "Van", 20.0)]},
        ),
        today=TODAY,
        engine=engine,
        later=(),
        check=False,
        answered=[{"term": "trucks", "meaning": ONLY}],
    )
    assert got.status == "answered" and shown_load(got) == [["V1", "Yes"], ["V2", "No"]]
    return got, engine.requests


def shown_load(got) -> list[list[str]]:
    return [r[:2] for r in got.rows]


def test_a_value_the_rows_are_kept_from_is_applied_where_the_answer_says_so():
    """A person who keeps one value of a column and says which they do not mean quotes both: the
    second is applied by the condition on the first, and is no text the spec has to write."""
    got, requests = of_the_fleet("Trucks only (Van is left out).")
    assert len(requests) == 1 and unwritten(got) == []
    # Its reason naming it nowhere, it may have been missed: told once, then said.
    got, requests = of_the_fleet("Trucks only.")
    assert len(requests) == 2 and unwritten(got) == ["Van"]
    assert "'trucks'의 답이 준 'Van'" in requests[1].failed[1]
    assert "'trucks'의 답이 준 'Truck'" not in requests[1].failed[1]


IN = TRUCKS | {"op": "in", "value": ["Truck", "Bus"]}
BOTH = ["Truck", "Van"]


@pytest.mark.parametrize(
    "words, filters, left",
    [
        (ONLY, [TRUCKS], []),
        (ONLY, [IN], []),
        (ONLY, [{"all_of": [_LOAD, {"all_of": [TRUCKS]}]}], []),
        # No condition on the kind, one on another column, one only some rows have to meet.
        (ONLY, [], BOTH),
        (ONLY, [_LOAD], BOTH),
        (ONLY, [{"any_of": [TRUCKS, _LOAD]}], ["Van"]),
        ("The 'Truck' kind, not 'Van' or 'Bus'.", [TRUCKS | {"op": "!=", "value": "Bus"}], BOTH),
        # A value the column is not seen to hold: another word for something, never applied.
        ("I mean the 'Truck' kind only, not 'Tram'.", [TRUCKS], ["Tram"]),
        # Said apart from the value kept: a label for the rest, not what is left out.
        ("I mean the 'Truck' kind. Call the light ones 'Van'.", [TRUCKS], ["Van"]),
    ],
)
def test_only_a_value_of_the_column_the_rows_are_kept_by_is_left_out_by_it(words, filters, left):
    reason = "Trucks only; Van and Tram are left out."
    spec = QuerySpec.model_validate(overloaded(reason, *filters))
    with told_with([{"term": "trucks", "meaning": words}], ["Which are overloaded, Yes or No?"]):
        assert [u.missing for u in spec_quotes_unheld(DEPOT, spec)] == left


def test_a_code_is_kept_and_left_out_by_its_name_and_an_inner_query_keeps_its_rows_too():
    coded = fleet(
        values=["1", "2"],
        value_labels={
            code: ValueLabel(meaning=name) for code, name in (("1", "Truck"), ("2", "Van"))
        },
    )
    told = [{"term": "trucks", "meaning": ONLY}]
    with told_with(told, ["Which are overloaded, Yes or No?"]):
        one = QuerySpec.model_validate(
            overloaded("Trucks only (Van left out).", TRUCKS | {"value": "1"})
        )
        assert "Van" not in [u.missing for u in spec_quotes_unheld(coded, one)]
        other = QuerySpec.model_validate(
            overloaded("Trucks only (Van left out).", TRUCKS | {"value": "2"})
        )
        assert "Truck" in [u.missing for u in spec_quotes_unheld(coded, other)]
        inner = overloaded("How many trucks are overloaded (Van left out).", TRUCKS)
        counted = QuerySpec.model_validate(
            {
                "answerable": True,
                "reason": inner["reason"],
                "over": {k: inner[k] for k in ("dimensions", "measures", "filters")},
                "measures": [{"table": "over", "aggregation": "count", "label": "Vehicles"}],
            }
        )
        assert spec_quotes_unheld(DEPOT, counted) == []


def test_a_particle_of_another_script_right_after_a_quote_closes_it():
    # As after a number (0.3을): a Latin letter or a digit after it makes one word.
    assert quoted("2편 이상이면 '바쁨', 아니면 '한산'으로, \"VIP\"는 따로 표시해 주세요.") == [
        "바쁨",
        "한산",
        "VIP",
    ]
    assert quoted("it's the 'Gold' tier, not the customers' 'Silver's") == ["Gold"]


def test_a_stop_closing_a_quoted_value_inside_its_quote_marks_is_no_part_of_it():
    efficiency = Told("efficiency", 'Show the ratio as "cost efficiency."')
    sql = 'SELECT SUM(t.amt) AS "cost efficiency" FROM dw.sales AS t'
    assert unheld([efficiency], [], sql) == []
    assert [u.missing for u in unheld([efficiency], [], sql.replace("cost ", ""))] == [
        "cost efficiency."
    ]


def test_an_answer_s_column_shown_by_the_quoted_name_holds_it_its_sql_naming_it_m0():
    reply = [{"term": "total", "meaning": "Show the sum of the amounts as 'Total Revenue'."}]
    sql = 'SELECT SUM(t.amt) AS "m0" FROM dw.sales AS t'
    with told_with(reply):
        assert [n.params["value"] for n in said(SNAPSHOT, sql)] == ["Total Revenue"]
        assert said(SNAPSHOT, sql, shown=["Total Revenue"]) == []
