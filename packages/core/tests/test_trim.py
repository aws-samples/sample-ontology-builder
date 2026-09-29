"""A path's catalog is cut toward the target only when past it: below, the prompt is the
catalog as it always was, byte for byte. Past it, detail is taken out in a fixed order
until the prompt fits, each cut logged, and an answer over a cut catalog says so."""

import json
import logging
import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from knoria_core.query import direct, intent, sparql, trim
from knoria_core.query.answer import answer

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

FITS = [
    (
        intent.fitted_catalog,
        lambda s: "CATALOG " + json.dumps(intent.catalog(s), ensure_ascii=False),
    ),
    (
        sparql.fitted_vocabulary,
        lambda s: "VOCABULARY " + json.dumps(sparql.vocabulary(s), ensure_ascii=False),
    ),
    (
        direct.fitted_catalog,
        lambda s: "CATALOG " + json.dumps(direct.catalog(s), ensure_ascii=False),
    ),
]


@pytest.mark.parametrize(("fitted", "whole"), FITS)
def test_below_the_target_the_catalog_is_sent_as_it_always_was(fitted, whole):
    got = fitted(SNAPSHOT)

    assert got.text == whole(SNAPSHOT) and got.dropped == ()


# The same knowledge with sample values on its id and amount columns too.
VALUED = SNAPSHOT.model_copy(
    update={
        "tables": [
            t.model_copy(
                update={
                    "columns": [
                        c.model_copy(update={"values": ["v1", "v2", "v3"]})
                        if c.role in {"identifier", "measure", "time"}
                        else c
                        for c in t.columns
                    ]
                }
            )
            for t in SNAPSHOT.tables
        ]
    }
)


def test_past_the_target_detail_is_taken_out_in_order_until_it_fits(monkeypatch, caplog):
    # The intent catalog shows no non-category values and groups the alike already
    # (intent.catalog): those steps take nothing out of it, the code lists' cap does.
    monkeypatch.setattr(trim, "CODES_KEPT", 0)
    whole = intent.fitted_catalog(VALUED).text
    around = (
        intent.SYSTEM + intent.BLOCK["text"] + json.dumps(intent.tool_spec(), ensure_ascii=False)
    )
    shown = trim._code_lists_capped(trim._values_of_non_categories(VALUED))
    cut = "CATALOG " + json.dumps(intent.catalog(shown), ensure_ascii=False)
    assert len(cut) < len(whole)
    monkeypatch.setattr(trim, "TARGET_TOKENS", trim.estimated_tokens(around + cut))
    caplog.set_level(logging.WARNING, logger="knoria_core.query.trim")

    got = intent.fitted_catalog(VALUED)

    assert got.dropped == ("values.non_category", "alike", "code_lists.capped")
    assert got.text == cut
    assert "context.trimmed path=intent" in caplog.text and "over_target" not in caplog.text


def test_a_catalog_that_cannot_reach_the_target_is_sent_cut_as_far_as_it_goes(monkeypatch, caplog):
    monkeypatch.setattr(trim, "TARGET_TOKENS", 1)
    caplog.set_level(logging.WARNING, logger="knoria_core.query.trim")

    got = intent.fitted_catalog(SNAPSHOT)

    assert got.dropped == trim.TRIM_ORDER
    assert "over_target" in caplog.text
    # Alike metrics are listed once, as groups, not beside each metric.
    shown = json.loads(got.text.removeprefix("CATALOG "))
    assert all("alike" not in m for m in shown["metrics"])
    assert all(len(group) > 1 for group in shown.get("alike", []))
    # The paths without `alike` never take it out.
    assert "alike" not in sparql.fitted_vocabulary(SNAPSHOT).dropped


def test_an_answer_written_over_a_cut_catalog_says_so(monkeypatch):
    model = FakeModel(by_country().model_dump(mode="json"))

    def asked():
        return answer(
            "국가별 매출",
            SNAPSHOT,
            client=model,
            model_id="m",
            run_sql=lambda *_: result_rows(),
            today=date(2026, 9, 29),
        )

    assert "answer.catalog_trimmed" not in [n.code for n in asked().notes]
    monkeypatch.setattr(trim, "TARGET_TOKENS", 1)
    assert "answer.catalog_trimmed" in [n.code for n in asked().notes]
