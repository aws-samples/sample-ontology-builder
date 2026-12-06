"""The question-to-answer bench (scripts/spec_exec_bench.py), with no model: its case files
hold their rules, a spec written by hand gives each case's rows and its twin's gives
others, the rows are compared as the oracle compares them, and each way an answer can
end is told apart (a scripted engine and a scripted review in place of the model)."""

import dataclasses
import json
import sys
from pathlib import Path

import pytest

from core.query.answer import Answer
from core.query.intent import IntentError
from core.query.path import Fallthrough

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import spec_exec_bench as bench
    from model_budget import BudgetSpent
finally:
    sys.path.pop(0)

WORLDS = bench.worlds()
BY_ID = {c.id: (w, c) for w in WORLDS for c in w.cases}


def ask(case_id, spec=None, *, client=None, engine=None, language="ko"):
    world, case = BY_ID[case_id]
    return bench.run_case(
        world,
        case,
        language,
        client=client or bench.NoModel(),
        model="scripted",
        engine=engine or bench.Scripted(spec if spec is not None else case.spec_in(language)),
    )


def test_the_case_files_hold_their_rules():
    assert bench.problems(WORLDS) == []
    cases = [c for w in WORLDS for c in w.cases]
    assert len(cases) >= 30
    # Every case is one of a pair; the units not on main are marked, each with its cases.
    assert {c.until for c in cases} == {
        "",
        "predicate-or",
        "case-labels",
        "measure-overall",
        "rank-then-filter",
        "inner-tree",
    }


def test_a_chain_has_a_twin_for_each_step_and_a_case_of_a_unit_not_on_main_no_spec():
    world = next(w for w in WORLDS if w.name == "composition")
    by_id = {c.id: c for c in world.cases}
    full = by_id["comp_full"]
    assert len(full.twins) == 6
    # Each step's twin names the full chain (and its paraphrase) back, and differs from it.
    assert all({"comp_full", "comp_full_paraphrase"} <= set(by_id[t].twins) for t in full.twins)
    # What main cannot say carries rows and a derivation, no spec; what it can, a spec.
    assert all((c.spec is None) == bool(c.until) for c in world.cases)
    assert {c.until for c in world.cases} == {"", "inner-tree", "case-labels"}


def test_the_rules_find_a_twin_that_does_not_name_the_case_back_and_a_follow_up_unbuilt(
    tmp_path,
):
    data = json.loads((bench.CASES / "composition.json").read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in data["cases"]}
    cases["comp_full_top_3"]["twin"] = ["comp_full"]
    del cases["comp_follow_keeps_matches"]["previous"]["spec"]
    cases["comp_follow_drops_matches"]["previous"]["question"]["en"] = ""
    (tmp_path / "composition.json").write_text(json.dumps(data), encoding="utf-8")
    said = bench.problems(bench.worlds(tmp_path))
    assert "comp_full_paraphrase: its twin comp_full_top_3 names comp_full as its own" in said
    assert "comp_follow_keeps_matches/previous: no reference spec (a case on main has one)" in said
    assert "comp_follow_drops_matches/previous: no en question" in said


def test_each_reference_spec_gives_its_case_s_rows_and_not_its_twin_s():
    """The sums written by hand agree with main's compiler on a spec written by hand, in
    each language, and each pair's two readings give other rows on main too."""
    assert bench.reference_problems(WORLDS) == []


def test_the_rules_find_a_pair_that_tells_nothing_apart_and_a_missing_reference(tmp_path):
    data = json.loads((bench.CASES / "trades.json").read_text(encoding="utf-8"))
    data["cases"][1]["expected"]["rows"] = data["cases"][0]["expected"]["rows"]
    del data["cases"][0]["spec"]
    data["rows"]["desk.trades"].append(["t5", "A", "2026-07-05"])
    (tmp_path / "trades.json").write_text(json.dumps(data), encoding="utf-8")
    said = bench.problems(bench.worlds(tmp_path))
    assert (
        "trades_average_per_trade: its twin trades_average_of_trader_averages expects the same rows"
        in said
    )
    assert "trades_average_per_trade: no reference spec (a case on main has one)" in said
    assert "trades: a row of desk.trades is not 4 wide" in said


def test_a_right_spec_passes_with_its_spec_sql_and_rows_recorded():
    found = ask("trades_average_of_trader_averages")
    assert found["stage"] == "pass"
    assert found["rows"] == [["20.0"]]
    assert "GROUP BY" in found["sql"]
    assert found["written"][0]["spec"]["over"]["dimensions"][0]["column"] == "trader_id"
    assert "spec_alone" not in found


def test_the_other_reading_is_wrong_rows_and_its_spec_alone_is_wrong_too():
    _, twin = BY_ID["trades_average_per_trade"]
    found = ask("trades_average_of_trader_averages", twin.spec)
    assert found["stage"] == "wrong_rows"
    assert found["rows"] == [["25.0"]]
    assert found["problem"] == "missing (20,) (got (25.0,))"
    assert found["spec_alone"]["matches"] is False


@pytest.mark.parametrize(
    ("spec", "stage"),
    [
        (
            {
                "answerable": False,
                "clarify": {"term": "평균", "question": "어떤 평균인가요?", "kind": "term"},
            },
            "asked_back",
        ),
        (
            {
                "answerable": False,
                "reason": "이 계산은 표현할 수 없습니다.",
                "refused_for": "shape",
                "unsupported": "평균의 평균",
            },
            "refused",
        ),
        (
            {"answerable": False, "parts": ["거래 건수는?", "트레이더 수는?"]},
            "split",
        ),
        (
            {
                "answerable": True,
                "measures": [
                    {
                        "table": "desk.trades",
                        "column": "amount",
                        "aggregation": "avg",
                        "label": "평균",
                    }
                ],
                "filters": [{"table": "desk.trades", "column": "amount", "op": ">", "value": "열"}],
            },
            "compile_error",
        ),
    ],
)
def test_each_way_an_answer_ends_without_rows_is_its_stage(spec, stage):
    found = ask("trades_average_per_trade", spec)
    assert found["stage"] == stage, found
    assert found.get("rows", []) == []
    if stage == "compile_error":
        assert found["code"] == "filter.value_type"


def test_a_question_the_plan_held_from_every_later_path_is_refused():
    held = Fallthrough(
        engine="queryspec",
        kind="plan_refused",
        reason="read again into other relationships",
        code="spec.relationship_unkept",
        held_by="join.via",
    )
    found = Answer(question="q", status="not_answerable", knowledge_version=1, fallthrough=[held])
    assert bench.stage_of(found, []) == ("refused", "spec.relationship_unkept")
    # Held with no code of its own: its kind.
    bare = held.model_copy(update={"code": ""})
    assert bench.stage_of(found.model_copy(update={"fallthrough": [bare]}), []) == (
        "refused",
        "plan_refused",
    )


ASKED_BACK = {
    "answerable": False,
    "clarify": {
        "kind": "term",
        "term": "upkeep score",
        "question": "How is the upkeep score computed?",
        "reads_as": "computed",
    },
}


def test_a_case_expecting_a_question_back_passes_when_asked_and_fails_when_answered():
    world, case = BY_ID["plants_capacity_beside_cost"]
    asks = dataclasses.replace(case, expect="ask", expected=[])

    def run(spec):
        return bench.run_case(
            world, asks, "en", client=bench.NoModel(), model="scripted",
            engine=bench.Scripted(spec),
        )  # fmt: skip

    found = run(ASKED_BACK)
    assert found["stage"] == "pass" and found["code"] == "upkeep score"
    # Answered, its rows right or not, it is wrong: the reading was to ask.
    assert run(case.spec_in("en"))["stage"] == "answered"
    refused = {"answerable": False, "reason": "cannot", "refused_for": "shape"}
    assert run(refused)["stage"] == "refused"
    assert bench.summary([found | {"run": 0}])["passed"] == 1


def test_a_question_back_case_is_held_to_its_rules(tmp_path):
    data = json.loads((bench.CASES / "plants.json").read_text(encoding="utf-8"))
    first = data["cases"][0]
    first |= {"expect": "ask", "spec": ASKED_BACK}
    (tmp_path / "plants.json").write_text(json.dumps(data), encoding="utf-8")
    # It still expects the rows it was written with: a question back expects none.
    said = bench.problems(bench.worlds(tmp_path))
    assert said == [
        "plants_capacity_beside_cost: a question back expects no rows and a twin of rows"
    ]
    del first["expected"]
    (tmp_path / "plants.json").write_text(json.dumps(data), encoding="utf-8")
    held = bench.worlds(tmp_path)
    assert bench.problems(held) == [] and bench.reference_problems(held) == []
    first["expect"] = "maybe"
    (tmp_path / "plants.json").write_text(json.dumps(data), encoding="utf-8")
    assert bench.problems(bench.worlds(tmp_path))[0].startswith(
        "plants_capacity_beside_cost: expects 'maybe'"
    )


class Unwritten:
    """An engine whose model answered no valid spec."""

    name = "llm"

    def author(self, request):
        raise IntentError("모델이 질문을 해석하지 못했습니다.")


def test_a_spec_that_does_not_validate_is_invalid():
    found = ask("trades_average_per_trade", engine=Unwritten())
    assert found["stage"] == "invalid"
    assert found["written"] and "error" in found["written"][0]


class Doubting(bench.NoModel):
    """A review that says every answer computes another figure."""

    def __init__(self):
        self.reviews = 0

    def converse(self, **request):
        self.reviews += 1
        doubt = {"answers": False, "problem": "다른 평균입니다.", "kind": "figure"}
        return {"output": {"message": {"content": [{"toolUse": {"input": doubt}}]}}}


def test_an_answer_the_review_refuses_is_doubted_and_its_spec_alone_still_judged():
    found = ask("trades_average_per_trade", client=Doubting())
    assert found["stage"] == "doubted"
    # The spec was right: the gate, not the reading, kept the answer from the person.
    assert found["spec_alone"]["matches"] is True


class Mended:
    """An engine whose first spec does not compile and whose second is right."""

    name = "llm"

    def __init__(self, first, then):
        self.specs = [first, then]

    def author(self, request):
        return bench.Scripted(self.specs[min(1, request.failed is not None)]).author(request)


def test_a_reading_sent_back_and_mended_is_recorded_with_why_it_was_sent_back():
    _, right = BY_ID["trades_average_per_trade"]
    broken = json.loads(json.dumps(right.spec))
    broken["filters"] = [{"table": "desk.trades", "column": "amount", "op": ">", "value": "열"}]
    found = ask("trades_average_per_trade", engine=Mended(broken, right.spec))
    assert (found["stage"], found["attempts"]) == ("pass", 2)
    assert "sent_back" not in found["written"][0]
    assert "열" in found["written"][1]["sent_back"]
    # The first spec was mended, not right: it compiles to nothing.
    assert "error" in found["first_spec"]
    totals = bench.summary([found])
    assert (totals["passed"], totals["passed_first"], totals["sent_back_right"]) == (1, 0, 0)


def test_a_right_first_spec_a_form_check_sent_back_is_told_from_a_mended_one():
    _, right = BY_ID["shop_amount_july_1_before_4"]
    # Its period quoted from the other language's question: not the question's words.
    unquoted = right.spec_in("en")
    found = ask("shop_amount_july_1_before_4", engine=Mended(unquoted, right.spec_in("ko")))
    assert (found["stage"], found["attempts"]) == ("pass", 2)
    assert found["first_spec"]["matches"] is True
    assert bench.summary([found])["sent_back_right"] == 1


class Spent(bench.NoModel):
    def converse(self, **request):
        raise BudgetSpent("stopped before call 1")


def test_a_case_the_ceiling_stopped_within_is_unasked_not_failed():
    jobs = bench.jobs_of([BY_ID["trades_average_per_trade"]], ["ko"], 1)
    found = bench.measure(
        jobs,
        client=Spent(),
        model="scripted",
        workers=1,
        max_calls=None,
        engine_for=lambda case: bench.Scripted(case.spec_in("ko")),
    )
    assert [r["stage"] for r in found] == ["unasked"]


def test_max_calls_stops_the_run_and_the_rest_is_unasked():
    chosen = [BY_ID["trades_average_per_trade"], BY_ID["trades_average_of_trader_averages"]]
    jobs = bench.jobs_of(chosen, ["ko", "en"], 1)
    found = bench.measure(
        jobs,
        client=bench.NoModel(),
        model="scripted",
        workers=1,
        max_calls=2,  # each answer's review is one call
        engine_for=lambda case: bench.Scripted(case.spec_in("ko")),
    )
    assert [r["stage"] for r in found] == ["pass", "pass", "unasked", "unasked"]
    assert [r["calls"] for r in found] == [1, 1, 0, 0]
    totals = bench.summary(found)
    assert (totals["asked"], totals["unasked"], totals["passed"]) == (2, 2, 2)


def case(expected, *, ordered=False, either=(), by_language=None, only=False):
    return bench.Case(
        id="c",
        world="w",
        reading="r",
        twins=("t",),
        questions={"ko": "q", "en": "q"},
        expected=expected,
        derivation="d",
        ordered=ordered,
        only=only,
        either=list(either),
        by_language=by_language or {},
    )


def test_rows_are_compared_on_the_columns_that_give_them_in_any_order():
    want = case([["c1", 80], ["c3", 90]])
    ok, problem, columns = bench.matched(want, [["90.0", "c3", "x"], ["80", "c1", "y"]])
    assert (ok, problem, columns) == (True, "", [1, 0])
    # A row more, or a figure off, is wrong whichever columns are read.
    assert not bench.matched(want, [["c1", "80"], ["c3", "90"], ["c4", "30"]])[0]
    assert not bench.matched(want, [["c1", "80"], ["c3", "91"]])[0]
    assert bench.matched(want, [["c1"]])[1] == "width: 1 columns, expected 2"


def test_numbers_are_compared_as_the_oracle_compares_them():
    # Two floats within 1e-6; an integer and a float of one value alike; text as written.
    assert bench.matched(case([[0.416667]]), [["0.4166666"]])[0]
    assert not bench.matched(case([[0.4167]]), [["0.416667"]])[0]
    assert bench.matched(case([[40]]), [["40.0"]])[0]
    assert not bench.matched(case([["001"]]), [["1"]])[0]
    assert bench.matched(case([[None]]), [[None]])[0]
    # A day and its midnight alike (oracle.engine.plain).
    assert bench.matched(case([["2026-07-01"]]), [["2026-07-01 00:00:00"]])[0]


def test_an_ordered_case_holds_the_order_and_another_reading_may_be_right():
    ranked = case([["S1", 100], ["S3", 80]], ordered=True)
    assert bench.matched(ranked, [["S1", "100"], ["S3", "80"]])[0]
    ok, problem, _ = bench.matched(ranked, [["S3", "80"], ["S1", "100"]])
    assert not ok and problem.startswith("order")
    loose = case([[1]], either=[[[2]]])
    assert bench.matched(loose, [["2"]])[0]
    named = case([["대형", 3]], by_language={"en": [["large", 3]]})
    assert bench.matched(named, [["large", "3"]], "en")[0]
    assert not bench.matched(named, [["large", "3"]], "ko")[0]


def record(case, stage, *, reading="r1", until="", language="ko", attempts=1):
    return {
        "case": case,
        "language": language,
        "reading": reading,
        "until": until,
        "stage": stage,
        "code": "",
        "attempts": attempts,
        "uses": ["aggregation"] if reading == "r1" else ["case"],
    }


def test_the_summary_counts_each_reading_apart_from_the_units_not_on_main():
    records = [
        record("a", "pass"),
        record("a", "wrong_rows"),
        record("b", "asked_back"),
        record("e", "pass", attempts=2),
        record("c", "wrong_rows", reading="r2", until="case-labels"),
        record("d", "unasked", reading="r2", language="en"),
    ]
    totals = bench.summary(records)
    assert totals["readings"] == {"r1": {"total": 4, "pass": 2}}
    assert totals["until"] == {"case-labels": {"total": 1, "pass": 0}}
    assert totals["stages"] == {"pass": 2, "wrong_rows": 2, "asked_back": 1, "unasked": 1}
    assert (totals["passed"], totals["supported"], totals["unasked"]) == (2, 4, 1)
    # Right after a reading was sent back is not right on the first spec.
    assert totals["passed_first"] == 1
    assert totals["unstable"] == ["a/ko"]
    # A wrong answer of a unit not on main is said apart from the supported cases'.
    assert (totals["silent_wrong"], totals["until_wrong"]) == (["a/ko"], ["c/ko"])
    # Per feature, over the supported cases only.
    assert totals["features"] == {"aggregation": {"total": 4, "pass": 2}}


def test_told_definitions_are_added_as_terms_and_sent_as_answered():
    world, told = BY_ID["game_score_kills_weighted"]
    snapshot, answered = bench.told(world.snapshot, told, "en")
    assert answered == [
        {
            "term": "contribution score",
            "meaning": "a score computed for each match: 2 points per kill and 1 point per assist",
            "asked": "meaning",
        }
    ]
    assert [t.term for t in snapshot.terms] == ["contribution score"]
    assert world.snapshot.terms == []


class Read:
    """A scripted engine that keeps the knowledge each request was written with."""

    name = "scripted"

    def __init__(self, spec):
        self.spec, self.read = spec, []

    def author(self, request):
        self.read.append(request.snapshot)
        return bench.Scripted(self.spec).author(request)


def test_a_world_s_documents_are_given_to_the_question_saying_their_words_and_gate_it():
    world, case = BY_ID["flows_high_risk_count"]
    # Held as a project's documents are: a formula's columns bound, a class of none.
    assert {d.word: d.named for d in world.snapshot._document_definitions} == {
        "Risk Exposure Score (RES)": [("net.flows", "RiskAssess"), ("net.flows", "CtrlEff")],
        "High-Risk Data Flow": [],
    }
    # Given to the question saying the class, and the formula it is built on, as terms.
    engine = Read(case.spec)
    assert ask(case.id, engine=engine, language="en")["stage"] == "pass"
    terms = {t.term: t.meaning for t in engine.read[0].terms}
    assert set(terms) == {"High-Risk Data Flow", "Risk Exposure Score (RES)"}
    assert "RES is greater than 0.7" in terms["High-Risk Data Flow"]
    # Its twin's spec, the risk assessment alone read for the class, is never answered:
    # sent back once, then left to a later path by the formula gate, coded by it.
    raw = BY_ID["flows_raw_risk_count"][1].spec
    got = ask(case.id, raw, language="en")
    assert (got["stage"], got["code"]) == ("refused", "gate.definition.formula")
    assert got["attempts"] == 2 and "sent_back.formula_uncomputed" in got["notes"]
    # The twin's own question says no document's word: read with none, answered.
    twin = Read(raw)
    assert ask("flows_raw_risk_count", engine=twin, language="en")["stage"] == "pass"
    assert twin.read[0].terms == []


def test_the_rules_find_a_document_s_definition_without_words_or_written_twice(tmp_path):
    data = json.loads((bench.CASES / "flows.json").read_text(encoding="utf-8"))
    data["documents"].append(dict(data["documents"][0]))
    data["documents"].append({"word": "Quiet Flow", "meaning": " ", "kind": "definition"})
    (tmp_path / "flows.json").write_text(json.dumps(data), encoding="utf-8")
    said = bench.problems(bench.worlds(tmp_path))
    assert "flows: two documents' definitions of Risk Exposure Score (RES)" in said
    assert "flows: a document's definition without its words" in said


class Heard:
    """A scripted engine that keeps what each request was asked in: the answer it builds
    on (previous_answer) and the turns before it."""

    name = "scripted"

    def __init__(self, spec):
        self.spec, self.heard = spec, []

    def author(self, request):
        from core.query.previous_answer import previous_answer

        self.heard.append((previous_answer(), request.history))
        return bench.Scripted(self.spec).author(request)


def test_a_follow_up_is_asked_after_its_question_on_the_answer_shown_before_it():
    world, keeps = BY_ID["comp_follow_keeps_matches"]
    first, then = Heard(keeps.previous.spec), Heard(keeps.spec)
    found = bench.run_case(
        world, keeps, "ko", client=bench.NoModel(), model="scripted", engine=then, before=first
    )
    assert found["stage"] == "pass", found
    assert found["previous"]["stage"] == "pass"
    assert found["previous"]["question"] == "7월 선수별 킬 합계와 경기 수를 보여 주세요."
    # The first question is asked on no answer; the follow-up on the July answer, its spec
    # and columns, and in the light of that turn, as the question runner asks it.
    assert first.heard == [(None, None)]
    ((previous, history),) = then.heard
    assert previous.question == keeps.previous.questions["ko"]
    assert previous.engine == "queryspec"
    # The July of the answer shown: its days, as the answer path found them.
    assert (previous.spec.period.start.isoformat(), previous.spec.period.end.isoformat()) == (
        "2026-07-01",
        "2026-07-31",
    )
    assert len(previous.columns) == 3
    assert [t["question"] for t in history] == [keeps.previous.questions["ko"]]


def test_a_follow_up_reads_the_definitions_told_before_it_as_told_never_as_its_own():
    world, counts = BY_ID["cabins_follow_home_heater_counts"]
    found = bench.run_case(
        world,
        counts,
        "en",
        client=bench.NoModel(),
        model="scripted",
        engine=bench.Scripted(counts.spec),
        before=bench.Scripted(counts.previous.spec),
    )
    assert found["stage"] == "pass", found
    # The follow-up counts the units with a margin: the margin's numbers and the fit
    # threshold, told in reply to the question before it, are no numbers it is sent back
    # to write (told_earlier, as the question runner passes them).
    assert found["attempts"] == 1
    # The question before it, by a relationship chosen among two, is sent back once for
    # its told rounding (no field of a spec writes it) and read again, its relationship
    # kept.
    first, again = found["previous"]["written"]
    assert "sent_back" not in first and "Round the result to 2 decimals." in again["sent_back"]
    assert found["previous"]["stage"] == "pass"


def test_a_follow_up_whose_first_answer_is_wrong_is_not_asked():
    world, keeps = BY_ID["comp_follow_keeps_matches"]
    then = Heard(keeps.spec)
    # The first answer for August, not July: not the answer the follow-up builds on.
    found = bench.run_case(
        world,
        keeps,
        "en",
        client=bench.NoModel(),
        model="scripted",
        engine=then,
        before=bench.Scripted(keeps.spec),
    )
    assert (found["stage"], found["code"]) == ("previous", "wrong_rows")
    assert found["previous"]["rows"] and then.heard == []
    assert bench.summary([found])["stages"] == {"previous": 1}


def test_an_answer_keeping_a_column_asked_out_is_wrong_and_one_dropping_a_kept_one_too():
    world, keeps = BY_ID["comp_follow_keeps_matches"]
    _, drops = BY_ID["comp_follow_drops_matches"]

    def asked(case, spec):
        return bench.run_case(
            world,
            case,
            "ko",
            client=bench.NoModel(),
            model="scripted",
            engine=bench.Scripted(spec),
            before=bench.Scripted(case.previous.spec),
        )

    kept = asked(drops, keeps.spec)
    assert (kept["stage"], kept["problem"]) == ("wrong_rows", "width: 3 columns, expected 2")
    dropped = asked(keeps, drops.spec)
    assert (dropped["stage"], dropped["problem"]) == ("wrong_rows", "width: 2 columns, expected 3")
    # A column more is said, not failed, where the case does not show only its columns.
    assert bench.matched(case([["P1", 14]]), [["P1", "14", "3"]])[0]
    assert not bench.matched(case([["P1", 14]], only=True), [["P1", "14", "3"]])[0]


def test_only_a_claude_model_is_asked():
    assert bench.claude_only("global.anthropic.claude-sonnet-5-5")
    with pytest.raises(SystemExit):
        bench.claude_only("amazon.nova-pro-v1:0")
    assert "anthropic.claude" in bench.default_model()


def test_the_check_runs_from_main_with_no_model(capsys):
    assert bench.main(["--check"]) == 0
    # Every world in the case folder is read and holds (a unit adding a world adds a file).
    worlds = len(list(bench.CASES.glob("*.json")))
    assert f"cases in {worlds} worlds hold" in capsys.readouterr().out


def test_the_filter_picks_cases_by_id_reading_or_world():
    assert {c.id for _, c in bench.picked(WORLDS, "trades")} == {
        "trades_average_per_trade",
        "trades_average_of_trader_averages",
    }
    assert {c.reading for _, c in bench.picked(WORLDS, "over_vs_*")} == {"over_vs_at_least"}
    assert len(bench.picked(WORLDS, "")) == len(BY_ID)
    assert {c.id for _, c in bench.picked(WORLDS, "measure-overall")} == {
        "shop_customers_above_overall_average",
        "shop_customers_above_average_of_customers",
    }
    # A case with no question in a language is not asked in it.
    assert len(bench.jobs_of(bench.picked(WORLDS, "trades"), ["ko", "en"], 2)) == 8


def test_reports_go_beside_prompt_ab_s_in_the_git_common_dir():
    assert bench.reports().parts[-2:] == ("knoria", "spec-exec")
