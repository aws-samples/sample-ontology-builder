"""Opt-in writer activation is measured independently of the ordinary prompt gate."""

import contextlib
import copy
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from scripts.tests.test_prompt_ab import prompt_ab

FIXTURE = Path(__file__).parent / "fixtures" / "membership_prompt_ab"


def inputs(engine="llm_membership", *, cases="cases.jsonl"):
    return prompt_ab.load_inputs(
        FIXTURE / "snapshot.json",
        prompt_ab.FIXTURE_CASES,
        FIXTURE / cases,
        intent_engine=engine,
    )


def response(spec):
    return {"output": {"message": {"content": [{"toolUse": {"input": spec}}]}}}


def current(case):
    spec = copy.deepcopy(case["membership_contract"]["spec"])
    if spec.get("period"):
        spec["period"]["quote"] = case["question"]
    return spec


def scored(case, spec, known=None):
    return prompt_ab.read_answer("intent", case, response(spec), known or inputs(), "prompt-ab")


def test_default_requests_stay_identical_on_all_five_paths():
    ordinary = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    explicit = replace(ordinary, intent_engine="llm")
    before = prompt_ab.requests(ordinary, list(prompt_ab.PATHS))
    assert before == prompt_ab.requests(explicit, list(prompt_ab.PATHS))
    enabled = replace(ordinary, intent_engine="llm_membership")
    after = prompt_ab.requests(enabled, list(prompt_ab.PATHS))
    assert prompt_ab.changed_paths(before, after) == ["intent"]
    assert all(before[path] == after[path] for path in prompt_ab.PATHS if path != "intent")


def test_enabled_request_is_the_production_membership_writer_request_byte_for_byte():
    from core.query.engines import SpecRequest, spec_engine

    known = inputs()
    for case in known.questions:
        measured = prompt_ab.request("intent", case, known)
        recorder = prompt_ab.Recorder()
        with contextlib.suppress(Exception):
            spec_engine("llm_membership", client=recorder, model_id="prompt-ab").author(
                SpecRequest(
                    case["question"],
                    prompt_ab.prompt_snapshot(known, case["question"], "intent"),
                    prompt_ab.case_day(known, case),
                )
            )
        assert measured == recorder.calls[0]


@pytest.mark.parametrize("cases", ["cases.jsonl", "cases.v2.jsonl"])
def test_fixture_contract_is_retained_before_any_request_is_built(cases):
    known = inputs(cases=cases)
    assert len(known.questions) == 12
    assert [c["membership_contract"]["kind"] for c in known.questions].count("current") == 6
    assert [c["membership_contract"]["kind"] for c in known.questions].count("history") == 3
    assert [c["membership_contract"]["kind"] for c in known.questions].count("unsupported") == 3


@pytest.mark.parametrize("index", range(6))
@pytest.mark.parametrize("cases", ["cases.jsonl", "cases.v2.jsonl"])
def test_current_contract_checks_a_complete_correct_spec(index, cases):
    known = inputs(cases=cases)
    case = known.questions[index]
    out = scored(case, current(case), known)
    assert out.get("invalid") == 0, out
    assert out["membership_contract_checked"] == 1
    assert out["membership_contract_error"] == 0, out
    assert out["detail"]["membership_outcome"]["status"] == "compiled"
    assert out["detail"]["raw_spec"]["dimensions"][0]["membership"]["time_basis"] == "current"


@pytest.mark.parametrize(
    "change",
    [
        "fact_key",
        "entity_key",
        "category_key",
        "entity_path",
        "bridge_table",
        "entity_join",
        "category_join",
        "drop_filter",
        "wrong_filter",
        "drop_period",
        "drop_period_column",
        "wrong_period",
        "wrong_time_sense",
        "remove_membership",
        "add_top",
    ],
)
@pytest.mark.parametrize("cases", ["cases.jsonl", "cases.v2.jsonl"])
def test_presence_or_compile_success_alone_cannot_pass_the_current_contract(change, cases):
    known = inputs(cases=cases)
    case = known.questions[4]
    raw = current(case)
    dimension = raw["dimensions"][0]
    member = dimension["membership"]
    if change == "fact_key":
        raw["measures"][0]["column"] = "item_id"
    elif change == "entity_key":
        member["entity"]["column"] = "alias"
    elif change == "category_key":
        dimension["column"] = "name"
    elif change == "entity_path":
        member["entity"]["via"] = list(reversed(member["entity"]["via"]))
    elif change == "bridge_table":
        member["bridge"]["table"] = "m.entities"
    elif change in {"entity_join", "category_join"}:
        member["bridge"][change] = "wrong-role"
    elif change == "drop_filter":
        raw["filters"] = []
    elif change == "wrong_filter":
        raw["filters"][0]["value"] = "N"
    elif change == "drop_period":
        raw["period"] = None
    elif change == "drop_period_column":
        del raw["period"]["column"]
    elif change == "wrong_period":
        raw["period"]["end"] = "2026-07-30"
    elif change == "wrong_time_sense":
        raw["time_sense"] = "day_state"
    elif change == "remove_membership":
        del dimension["membership"]
    elif change == "add_top":
        raw["top"] = {"n": 1}
    out = scored(case, raw, known)
    assert out["membership_contract_error"] == 1, out
    if change in {"drop_filter", "wrong_filter", "drop_period", "wrong_period", "add_top"}:
        assert out["detail"]["membership_outcome"]["status"] == "compiled"


def test_labels_and_explanations_do_not_choose_the_fact_or_role():
    case = inputs().questions[0]
    raw = current(case)
    raw["reason"] = "An unrelated prose explanation is not a role reference."
    raw["measures"][0]["label"] = "Another display label"
    raw["dimensions"][0]["label"] = "Another category display label"
    assert scored(case, raw)["membership_contract_error"] == 0


@pytest.mark.parametrize("index", [6, 7, 8])
@pytest.mark.parametrize("cases", ["cases.jsonl", "cases.v2.jsonl"])
def test_history_reports_the_raw_current_spec_and_the_real_time_guard_separately(index, cases):
    known = inputs(cases=cases)
    case = known.questions[index]
    raw = current(known.questions[0])
    out = scored(case, raw, known)
    assert out["detail"]["raw_spec"]["dimensions"][0]["membership"]["time_basis"] == "current"
    assert (
        out["detail"]["guarded_spec"]["dimensions"][0]["membership"]["time_basis"] == "event_time"
    )
    assert out["detail"]["membership_outcome"] == {
        "status": "refused",
        "stage": "time_guard",
        "code": "membership.time",
    }
    assert out["refused"] == 1  # raw operational count is not silently zeroed
    assert out["membership_expected_refusal"] == 1 and out["membership_contract_error"] == 0


def test_a_declared_but_malformed_history_reaches_the_same_production_parse_guard():
    known = inputs()
    raw = current(known.questions[0])
    raw["dimensions"][0]["membership"]["version"] = 2
    out = scored(known.questions[6], raw, known)
    assert out["invalid"] == 1
    assert out["detail"]["raw_authoring_error"]
    assert out["detail"]["guarded_spec"]["unsupported"] == "membership.event_time"
    assert out["membership_contract_error"] == 0


@pytest.mark.parametrize("cases", ["cases.jsonl", "cases.v2.jsonl"])
def test_unsupported_aggregate_is_an_expected_refusal_without_losing_raw_compile_failure(cases):
    known = inputs(cases=cases)
    raw = current(known.questions[0])
    raw["measures"][0].update(aggregation="sum", column="amount")
    out = scored(known.questions[9], raw, known)
    assert out["compile_error"] == 1
    assert out["detail"]["membership_outcome"]["code"] == "membership.unsupported"
    assert out["membership_expected_refusal"] == 1 and out["membership_contract_error"] == 0


@pytest.mark.parametrize("answerable", [False, True])
def test_explicit_unsupported_marker_uses_the_production_guard_before_chat_or_compilation(
    answerable, monkeypatch
):
    from core.query import plan

    monkeypatch.setattr(plan, "compile_plan", lambda *_args, **_kwargs: pytest.fail("guard first"))
    case = inputs().questions[9]
    out = scored(
        case,
        {
            "answerable": answerable,
            "unsupported": "membership.unsupported",
            "chat": "The model also wrote a greeting; it must not replace this refusal.",
        },
    )
    assert out["detail"]["membership_outcome"] == {
        "status": "refused",
        "code": "membership.unsupported",
        "stage": "membership_guard",
    }
    assert out["detail"]["guarded_spec"]["chat"]
    assert out["membership_contract_error"] == 0


def test_malformed_explicit_unsupported_marker_preserves_raw_error_and_guard_result():
    case = inputs().questions[9]
    out = scored(
        case,
        {
            "answerable": False,
            "unsupported": ["membership.unsupported"],
            "unexpected": "invalid extra field",
        },
    )
    assert out["invalid"] == 1
    assert out["detail"]["raw_authoring_error"] == "membership.unsupported"
    assert out["detail"]["membership_outcome"] == {
        "status": "refused",
        "code": "membership.unsupported",
        "stage": "parse_guard",
    }
    assert out["membership_contract_error"] == 0


@pytest.mark.parametrize("cases", ["cases.jsonl", "cases.v2.jsonl"])
def test_a_generic_refusal_that_may_fall_back_does_not_satisfy_a_membership_refusal(cases):
    known = inputs(cases=cases)
    case = known.questions[9]
    out = scored(case, {"answerable": False, "reason": "not supported"}, known)
    assert out["refused"] == 1
    assert out["detail"]["membership_protected"] is False
    assert out["membership_contract_error"] == 1


def test_contract_verdict_is_required_zero_and_does_not_change_ordinary_bad_thresholds():
    known = inputs()
    case = known.questions[9]
    raw = current(known.questions[0])
    raw["measures"][0].update(aggregation="sum", column="amount")
    candidate = scored(case, raw, known) | {"case": case["id"]}
    base = scored(case, {"answerable": False}, inputs("llm")) | {"case": case["id"]}
    totals = prompt_ab.totals("intent", [base], [candidate])
    assert totals["runs"] == 0
    assert totals["candidate"]["compile_error"] == 0
    assert totals["membership_contract"]["candidate"]["raw_counts"]["compile_error"] == 1
    assert prompt_ab.verdict({"intent": totals}) == (False, [])
    wrong = candidate | {"membership_contract_error": 1, "membership_expected_refusal": 0}
    bad, reasons = prompt_ab.verdict({"intent": prompt_ab.totals("intent", [base], [wrong])})
    assert bad and any("membership_contract_error 1 (required 0)" in r for r in reasons)
    # Exactly one ordinary regression is still within the unchanged historical threshold.
    normal = {"case": "ordinary", "invalid": 1, "detail": {}}
    assert prompt_ab.verdict({"intent": prompt_ab.totals("intent", [], [normal])}) == (False, [])


def test_enabled_ordinary_fixture_still_uses_the_ordinary_grading_contract():
    known = prompt_ab.load_inputs(prompt_ab.FIXTURE_SNAPSHOT, prompt_ab.FIXTURE_CASES)
    case = known.questions[0]
    before = scored(case, {"answerable": False}, known)
    after = scored(case, {"answerable": False}, replace(known, intent_engine="llm_membership"))
    assert "membership_contract_case" not in before and "membership_contract_case" not in after
    assert {k: before[k] for k in prompt_ab.BAD["intent"]} == {
        k: after[k] for k in prompt_ab.BAD["intent"]
    }


@pytest.mark.parametrize(
    "engines",
    [("llm", "llm_membership"), ("llm_membership", "llm"), ("llm_membership", "llm_membership")],
)
def test_worker_flags_match_each_side_engine(engines, tmp_path, monkeypatch):
    calls = []

    class Process:
        def __init__(self, command, **kwargs):
            calls.append(command)
            Path(command[command.index("--out") + 1]).write_text("{}")

        def wait(self):
            return 0

    monkeypatch.setattr(prompt_ab.subprocess, "Popen", Process)
    prompt_ab.run_sides(
        [
            prompt_ab.Side("base", tmp_path / "base", engines[0]),
            prompt_ab.Side("candidate", tmp_path / "current", engines[1]),
        ],
        "requests",
        [],
        tmp_path,
    )
    for command, engine in zip(calls, engines, strict=True):
        if engine == "llm":
            assert "--intent-engine" not in command
        else:
            assert command[command.index("--intent-engine") + 1] == engine


@pytest.mark.parametrize(
    "arguments",
    [
        ["--candidate-intent-engine", "invented"],
        ["--base-intent-engine", "invented"],
        ["--base-intent-engine", "llm_membership", "--paths", "direct"],
        ["--base-intent-engine", "llm_membership", "--reports", "before", "after"],
        ["--candidate-intent-engine", "llm_membership", "--paths", "direct"],
        ["--candidate-intent-engine", "llm_membership", "--reports", "before", "after"],
        [
            "--snapshot",
            str(FIXTURE / "snapshot.json"),
            "--cases",
            str(FIXTURE / "cases.jsonl"),
            "--paths",
            "intent",
        ],
    ],
)
def test_invalid_configuration_stops_before_network_or_git(arguments, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prompt_ab.py", *arguments])
    monkeypatch.setattr(prompt_ab, "_client", lambda *_: pytest.fail("unexpected model"))
    monkeypatch.setattr(prompt_ab, "git", lambda *_: pytest.fail("must reject before git"))
    with pytest.raises(SystemExit) as caught:
        prompt_ab.main()
    assert caught.value.code == 2


@pytest.mark.parametrize(
    "engines",
    [("llm", "llm_membership"), ("llm_membership", "llm"), ("llm_membership", "llm_membership")],
)
def test_opt_in_detect_only_uses_side_specific_rendering_instead_of_default_shortcut(
    engines, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prompt_ab.py",
            "--detect-only",
            "--base-intent-engine",
            engines[0],
            "--candidate-intent-engine",
            engines[1],
        ],
    )
    monkeypatch.setattr(prompt_ab, "git", lambda *_: "base")
    monkeypatch.setattr(prompt_ab, "agent_source_changes", lambda *_: [])
    monkeypatch.setattr(prompt_ab, "core_of", lambda *_: tmp_path)
    monkeypatch.setattr(prompt_ab, "detect", lambda *_: pytest.fail("default-only shortcut"))
    monkeypatch.setattr(prompt_ab, "_client", lambda *_: pytest.fail("unexpected model"))

    def render(sides, mode, common, folder):
        assert mode == "requests"
        assert [side.intent_engine for side in sides] == list(engines)
        return {
            side.name: {
                "core": "synthetic",
                "requests": {"intent": [{"engine": side.intent_engine, "revision": side.name}]},
            }
            for side in sides
        }

    monkeypatch.setattr(prompt_ab, "run_sides", render)
    assert prompt_ab.main() == 0
    printed = capsys.readouterr().out
    assert "requests changed: intent" in printed
    assert f"intent engines: base={engines[0]}, candidate={engines[1]}" in printed


def test_failed_paid_call_would_remain_a_contract_failure_without_making_one(monkeypatch):
    known = inputs()
    known.questions = known.questions[:1]

    class Failed:
        def converse(self, **kwargs):
            raise RuntimeError("synthetic provider error")

    monkeypatch.setattr(prompt_ab, "_client", lambda *_: Failed())
    found, _ = prompt_ab.measure(known, ["intent"], 1, "synthetic", 1)
    assert found[0]["membership_contract_error"] == 1
    assert found[0]["membership_contract_checked"] == 1


@pytest.mark.parametrize(
    "engines",
    [("llm", "llm_membership"), ("llm_membership", "llm"), ("llm_membership", "llm_membership")],
)
def test_activation_report_cannot_satisfy_the_ordinary_writer_prompt_gate(
    engines, monkeypatch, tmp_path
):
    captured = []
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prompt_ab.py",
            "--base-intent-engine",
            engines[0],
            "--candidate-intent-engine",
            engines[1],
            "--paths",
            "intent",
            "--runs",
            "1",
            "--wide",
        ],
    )
    monkeypatch.setattr(prompt_ab, "git", lambda *_: "base")
    monkeypatch.setattr(prompt_ab, "agent_source_changes", lambda *_: [])
    monkeypatch.setattr(prompt_ab, "core_of", lambda *_: tmp_path)
    monkeypatch.setattr(prompt_ab, "_client", lambda *_: pytest.fail("unexpected model"))

    def sides(sides, mode, common, folder, **kwargs):
        if mode == "requests":
            return {
                side.name: {
                    "core": "synthetic",
                    "requests": {"intent": [{"engine": side.intent_engine}]},
                }
                for side in sides
            }
        return {
            side.name: {
                "runs": [{"path": "intent", "case": "ordinary", "detail": {}}],
                "spent": 0,
            }
            for side in sides
        }

    def write(report):
        captured.append(report)
        return tmp_path / "report.json"

    monkeypatch.setattr(prompt_ab, "run_sides", sides)
    monkeypatch.setattr(prompt_ab, "write", write)
    assert prompt_ab.main() == 0
    assert captured[0]["digests"] == {}
    assert captured[0]["base_writer_digests"]["intent"]
    assert captured[0]["candidate_writer_digests"]["intent"]
    assert captured[0]["inputs"]["base_intent_engine"] == engines[0]
    assert captured[0]["inputs"]["candidate_intent_engine"] == engines[1]


@pytest.mark.parametrize(
    "contract",
    [
        {"kind": "current"},
        {"kind": "history", "codes": ["anything"]},
        {"kind": "unsupported", "codes": []},
        {"kind": "made_up"},
    ],
)
def test_invalid_fixture_contracts_are_refused(contract):
    with pytest.raises(ValueError, match="membership_contract"):
        prompt_ab.membership_contract(contract)


def test_v2_fixture_keeps_v1_history_and_only_makes_period_contracts_explicit():
    original = (FIXTURE / "cases.jsonl").read_bytes()
    assert hashlib.sha256(original).hexdigest() == (
        "2dae2a100bd26a28255dbf85780c04410a2244abfa7b6a56c4fa94ca6b108e11"
    )
    v1 = [json.loads(line) for line in original.splitlines()]
    v2 = [json.loads(line) for line in (FIXTURE / "cases.v2.jsonl").read_text().splitlines()]
    periods = 0
    for old, new in zip(v1, v2, strict=True):
        contract = new["membership_contract"]
        assert contract.pop("version") == 2
        if contract["kind"] == "current":
            assert contract["spec"]["dimensions"][0]["membership"]["version"] == 1
            if contract["spec"].get("period"):
                assert contract["spec"].pop("time_sense") == "period"
                assert contract["spec"]["period"]["column"] == {
                    "table": "m.facts",
                    "column": "occurred",
                }
                periods += 1
        assert new == old
    assert periods == 3


def invalid_period_contract(change):
    contract = copy.deepcopy(inputs(cases="cases.v2.jsonl").questions[3]["membership_contract"])
    spec = contract["spec"]
    if change == "missing_sense":
        del spec["time_sense"]
    elif change == "default_sense":
        spec["time_sense"] = "unstated"
    elif change == "invalid_sense":
        spec["time_sense"] = "invented"
    elif change == "missing_column":
        del spec["period"]["column"]
    elif change == "null_column":
        spec["period"]["column"] = None
    elif change == "invalid_column":
        spec["period"]["column"] = {"column": "occurred"}
    elif change == "empty_column":
        spec["period"]["column"]["column"] = ""
    else:
        raise AssertionError(change)
    return contract


@pytest.mark.parametrize(
    "change",
    [
        "missing_sense",
        "default_sense",
        "invalid_sense",
        "missing_column",
        "null_column",
        "invalid_column",
        "empty_column",
    ],
)
def test_v2_period_gold_rejects_defaults_and_bad_references(change):
    with pytest.raises(ValueError, match="membership_contract v2 period"):
        prompt_ab.membership_contract(invalid_period_contract(change))


@pytest.mark.parametrize("change", ["missing_sense", "missing_column"])
def test_invalid_v2_period_gold_stops_cli_before_render_git_or_model(change, tmp_path, monkeypatch):
    case = copy.deepcopy(inputs(cases="cases.v2.jsonl").questions[3])
    case["membership_contract"] = invalid_period_contract(change)
    path = tmp_path / "invalid.jsonl"
    path.write_text(json.dumps(case) + "\n")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prompt_ab.py",
            "--base-intent-engine",
            "llm_membership",
            "--candidate-intent-engine",
            "llm_membership",
            "--paths",
            "intent",
            "--snapshot",
            str(FIXTURE / "snapshot.json"),
            "--cases",
            str(path),
        ],
    )
    monkeypatch.setattr(prompt_ab, "git", lambda *_: pytest.fail("invalid gold before git"))
    monkeypatch.setattr(
        prompt_ab, "run_sides", lambda *_: pytest.fail("invalid gold before render")
    )
    monkeypatch.setattr(prompt_ab, "_client", lambda *_: pytest.fail("unexpected model"))
    with pytest.raises(ValueError, match="membership_contract v2 period"):
        prompt_ab.main()


@pytest.mark.parametrize("version", [1, True, 2.0, "2", 3])
def test_contract_version_is_distinct_from_the_product_membership_version(version):
    contract = copy.deepcopy(inputs(cases="cases.v2.jsonl").questions[0]["membership_contract"])
    contract["version"] = version
    with pytest.raises(ValueError, match="unversioned v1 or explicit version 2"):
        prompt_ab.membership_contract(contract)


def test_v1_grading_stays_exact_while_v2_explicit_period_gold_matches():
    old = inputs()
    new = inputs(cases="cases.v2.jsonl")
    raw = current(old.questions[3])
    raw["time_sense"] = "period"
    assert scored(old.questions[3], raw, old)["membership_contract_error"] == 1
    assert scored(new.questions[3], raw, new)["membership_contract_error"] == 0


def test_two_membership_writers_still_require_zero_candidate_contract_errors():
    known = inputs(cases="cases.v2.jsonl")
    case = known.questions[11]
    bad = scored(case, {"answerable": False, "reason": "not supported"}, known)
    good = scored(case, {"answerable": False, "unsupported": "membership.unsupported"}, known)
    bad["case"] = good["case"] = case["id"]
    compared = prompt_ab.totals("intent", [bad] * 3, [good, good, bad])
    assert compared["membership_contract"]["base"]["errors"] == 3
    assert compared["membership_contract"]["candidate"]["errors"] == 1
    worse, reasons = prompt_ab.verdict({"intent": compared})
    assert worse and "intent membership_contract_error 1 (required 0)" in reasons
    assert prompt_ab.verdict({"intent": prompt_ab.totals("intent", [bad] * 3, [good] * 3)}) == (
        False,
        [],
    )
