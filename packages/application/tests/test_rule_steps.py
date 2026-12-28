"""A rule that a document's analysis places as a step of the computing is given to a reading as one
(core.documents.definition_rules.of_steps), and a reading that says it is carried out and has
none of its numbers is asked once, on the way a registration goes."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents import calculation_readings as module
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query.held import HeldDefinition

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_codes import reader
from test_calculation_readings import registered, ruled, said
from test_query_semantics import column, run, snapshot, table

__all__ = ["reader"]
KNOWN = snapshot([table("dw.jobs", [column("fee", "double", "measure")])])
# A figure of the guide's and another; then a rule of the first, and what the manual says of the
# unit its fees are kept in.
TAKINGS = {
    "en": (
        ("Takings", "Takings are the fees the customers paid, added up."),
        ("Pace", "Pace is told by the hour."),
        "The takings are told of a whole month.",
        "The fees in the takings are kept in small units: 100 stand for one crown.",
    ),
    "ko": (
        ("수납액", "수납액은 고객이 낸 수리비를 모두 더한 값이다."),
        ("속도", "속도는 시간마다 적는다."),
        "수납액은 한 달 전체로 말한다.",
        "수납액에 더하는 수리비는 100이 1원인 단위로 적는다.",
    ),
    "ja": (
        ("入金額", "入金額は、お客様が支払った修理料金の合計である。"),
        ("速さ", "速さは一時間ごとに記す。"),
        "入金額はひと月の全体でいう。",
        "入金額に足す修理料金は、100が1円にあたる単位で記録する。",
    ),
}


def takings(language: str) -> list[DocumentDefinition]:
    whole = {"mapped": True, "table": "dw.jobs", "aggregation": "sum", "column": "fee"}
    of = {"kind": "metric", "usable": True, "structure": whole}
    return [
        said(word, says, candidate_id=f"c{n}", quotes=[says], **of)
        for n, (word, says) in enumerate(TAKINGS[language][:2])
    ]


@pytest.mark.parametrize("language", TAKINGS)
def test_a_step_of_the_computing_is_given_as_one_whatever_word_it_is_placed_on(
    reader, monkeypatch, language
):
    """The unit amounts are kept in is of whatever reads them: placed on another figure, or on
    everything a document defines, it is no less a step of this one."""
    (word, says), (other, _), whole_month, unit = TAKINGS[language]
    d, beside = takings(language)
    records = registered([d, beside])
    given: list[list[tuple[str, bool, str]]] = []

    def read(_client, _model, _snapshot, _d, _others, _shown, rules):
        given.append([(r.says, r.steps, r.about) for r in rules])
        return ReadCalculation(why="missing")

    monkeypatch.setattr(module.dc, "read", read)

    def marked(role: str, of_manual: str, *, on: str = word, every: bool = False) -> list:
        ruled(reader, "guide", {whole_month: word}, says, role=role)
        ruled(reader, "manual", {unit: on}, role=of_manual, every=every)
        given.clear()
        reader(KNOWN, [d], records)
        return given

    assert marked("computes", "shown") == [[(whole_month, True, ""), (unit, False, "")]]
    # Which role it has is part of what is read: with another it is read again, and once.
    assert marked("shown", "computes") == [[(whole_month, False, ""), (unit, True, "")]]
    assert marked("belongs", "computes") == []
    assert marked("belongs", "computes", every=True) == []
    assert marked("belongs", "computes", on=other) == [
        [(whole_month, False, ""), (unit, True, other)]
    ]


class Reads:
    """A model that says it carries every rule out, and adds the fees up as they stand until it is
    asked; then as it `answers`, each rule what it is called `since`."""

    def __init__(self, word: str, says: str, answers: str, since: str = "computed"):
        self.word, self.says, self.answers, self.since = word, says, answers, since
        self.told: list[str] = []

    def converse(self, **asked: Any) -> dict[str, Any]:
        first, *more = asked["messages"]
        given = json.loads(first["content"][0]["text"])
        sent = [c["toolResult"]["content"][0]["text"] for c in more[-1]["content"]] if more else []
        self.told += sent
        sql, use = (self.answers, self.since) if sent else ("SUM(jobs.fee)", "computed")
        record = {
            "kind": "measures",
            "says_how": self.says,
            "measures": [{"label": self.word, "sql": sql}],
            "rules": [{"n": r["n"], "use": use} for r in given["rules"]],
        }
        call = {"toolUseId": "1", "name": module.dc.TOOL, "input": record}
        message = {"role": "assistant", "content": [{"toolUse": call}]}
        return {"output": {"message": message}, "stopReason": "tool_use", "usage": {}}


def read_with(
    reader: Any, language: str, model: Reads, role: str = "computes"
) -> tuple[float, ReadCalculation]:
    """What the takings come to as `model` reads them, and what is kept of that: the guide says
    what they are, and the manual the unit of their fees."""
    (word, says), _, _, unit = TAKINGS[language]
    reader.files.items.clear()
    ruled(reader, "guide", {}, says)
    ruled(reader, "manual", {unit: word}, role=role)
    reader.client = lambda: model
    [d, _] = takings(language)
    [found] = reader(KNOWN, [d], registered([d]))
    read = found.calculation
    assert read is not None and read.held is not None, read
    spec = module.dc.alone(HeldDefinition.model_validate(read.held))
    [row] = run(KNOWN, spec, {"dw.jobs": [(7000.0,), (2000.0,)]})
    return row[-1], read


@pytest.mark.parametrize("language", TAKINGS)
def test_a_unit_said_to_be_carried_out_is_asked_of_once_as_a_document_is_registered(
    reader, language
):
    """Its number was in no part of what was held, a hundred times too big, and nothing told."""
    word, says = TAKINGS[language][0]

    def held(answers: str, role: str = "computes") -> tuple[float, list[str], list[str]]:
        """What the takings come to, whose that is and what the readings were told."""
        model = Reads(word, says, answers)
        comes_to, read = read_with(reader, language, model, role)
        return comes_to, read.taken_from, model.told

    comes_to, of, told = held("SUM(jobs.fee) / 100")
    assert (comes_to, of) == (90.0, ["manual"])
    assert len(told) == 2 and all("1: 100 (in " in said for said in told)
    # One that writes the same again is taken at its word; what is no step is not asked of.
    assert held("SUM(jobs.fee)") == (9000.0, ["manual"], told)
    assert held("SUM(jobs.fee)", role="shown") == (9000.0, ["manual"], [])


@pytest.mark.parametrize("since", ["computed", "unchanged", "asked"])
@pytest.mark.parametrize("language", TAKINGS)
def test_what_a_unit_was_carried_out_in_is_of_its_document_whatever_it_is_called_since(
    reader, language, since
):
    """Asked of its number, a model wrote the same SQL and called the rule one that changes
    nothing: who may not read the manual was given what its rule computes, and who is given the
    guide's sentence alone was not told of the rule."""
    (word, says), _, _, unit = TAKINGS[language]
    model = Reads(word, says, "SUM(jobs.fee)", since)
    comes_to, read = read_with(reader, language, model)
    assert model.told and (comes_to, read.taken_from) == (9000.0, ["manual"])
    beside = read.not_in_it if since == "asked" else read.in_it
    assert [(left.says, left.of) for left in beside] == [(unit, ["manual"])]
