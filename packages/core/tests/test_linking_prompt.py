"""Past the target a question's prompt is its tables in full and one line of every table;
below it nothing changes. What is linked is the person's view, so no prompt names a
table they may not see; what an answer is compiled and checked against is the whole
view still."""

import json
import sys
from datetime import date
from pathlib import Path

from knoria_core.query import intent, linking, trim
from knoria_core.query.answer import answer
from knoria_core.query.firewall import DataScope, visible

sys.path.insert(0, str(Path(__file__).parent))
from test_linking import KNOWLEDGE, Picking
from test_query import SNAPSHOT, FakeModel, by_country, result_rows


class Model(FakeModel):
    """Picks `picked` when asked for tables; writes `spec` when asked for a spec."""

    def __init__(self, spec, *picked):
        super().__init__(spec)
        self.picking = Picking(*picked)

    def converse(self, **request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_tables":
            return self.picking.converse(**request)
        return super().converse(**request)


def spec_prompt(model: Model) -> list[dict]:
    return next(c["system"] for c in model.calls)


def test_below_the_target_nothing_is_linked():
    assert not linking.needed(SNAPSHOT)


def test_a_linked_prompt_sends_every_table_as_a_line_and_the_chosen_ones_in_full():
    model = Model(by_country().model_dump(mode="json"), "dw.sales")
    chosen = linking.link("국가별 매출", SNAPSHOT, model, "m", most=1)
    assert "dw.sales" in chosen.tables and "dw.users" not in chosen.tables

    got = answer(
        "국가별 매출",
        linking.linked(SNAPSHOT, chosen),
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 29),
    )

    system = spec_prompt(model)
    tiers = system[2]["text"]
    assert tiers.startswith("TABLES ") and "dw.users" in tiers  # every table, a line each
    assert system[3] == {"cachePoint": {"type": "default"}}
    detail = system[4]["text"]
    assert detail.startswith("LINKED:") and "dw.sales" in detail and '"dw.users"' not in detail
    assert got.status == "answered"
    assert "answer.catalog_linked" in [n.code for n in got.notes]


def test_a_person_s_linked_prompt_names_no_table_they_may_not_see():
    view = visible(KNOWLEDGE, DataScope(tables=frozenset({"dw.sales", "meta.codes"})))
    model = Model({}, "dw.sales", "dw.events")

    chosen = linking.link("접속 수와 매출", view, model, "m")

    offered = model.picking.calls[0]["system"][1]["text"]
    assert "dw.events" not in offered and "dw.users" not in offered
    assert chosen.tables <= {"dw.sales", "meta.codes"}
    assert all(line[0] in {"dw.sales", "meta.codes"} for line in chosen.tier0)


def test_a_linked_catalog_past_the_target_is_cut_as_any_catalog(monkeypatch):
    monkeypatch.setattr(trim, "TARGET_TOKENS", 1)
    chosen = linking.Linked(frozenset({"dw.sales"}), linking.tier0(SNAPSHOT), linking.MOST)

    fitted = intent.fitted_catalog(linking.linked(SNAPSHOT, chosen))

    assert fitted.linked and fitted.dropped == trim.TRIM_ORDER
    assert json.loads(fitted.text.removeprefix("TABLES "))[0][0] == SNAPSHOT.tables[0].id


def test_every_question_says_its_whole_prompt_s_size_and_one_near_the_target_warns(
    monkeypatch, caplog
):
    import logging

    caplog.set_level(logging.INFO, logger="knoria_core.query.linking")
    linking.needed(SNAPSHOT)
    assert "context.size path=intent" in caplog.text and "near_target" not in caplog.text

    monkeypatch.setattr(linking, "NEAR_TOKENS", 1)
    linking.needed(SNAPSHOT)
    assert "near_target" in caplog.text
