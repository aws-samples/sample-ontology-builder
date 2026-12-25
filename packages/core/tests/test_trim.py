"""A path's catalog is cut toward the target only when past it: below, the prompt is the
catalog as it always was, byte for byte. Past it, detail is taken out in a fixed order
until the prompt fits, each cut logged, and an answer over a cut catalog says so."""

import json
import logging
import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from core.query import direct, intent, sparql, trim
from core.query.answer import answer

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
    whole = intent.fitted_catalog(VALUED).text
    around = (
        intent.system_for(VALUED)
        + intent.BLOCK["text"]
        + json.dumps(intent.tool_spec(VALUED), ensure_ascii=False)
    )
    # A target the catalog without its non-category values fits under, the whole one not.
    shown = trim._values_of_non_categories(VALUED)
    cut = "CATALOG " + json.dumps(intent.catalog(shown), ensure_ascii=False)
    assert len(cut) < len(whole)
    monkeypatch.setattr(trim, "TARGET_TOKENS", trim.estimated_tokens(around + cut))
    caplog.set_level(logging.WARNING, logger="core.query.trim")

    got = intent.fitted_catalog(VALUED)

    assert got.dropped == ("values.non_category",) and got.text == cut
    assert "context.trimmed path=intent" in caplog.text
    assert "dropped=[values.non_category]" in caplog.text and "over_target" not in caplog.text


def test_a_catalog_that_cannot_reach_the_target_is_not_sent(monkeypatch, caplog):
    monkeypatch.setattr(trim, "TARGET_TOKENS", 1)
    caplog.set_level(logging.WARNING, logger="core.query.trim")

    with pytest.raises(trim.ContextTooLarge):
        intent.fitted_catalog(SNAPSHOT)
    assert "over_target" in caplog.text
    # Alike metrics are listed once, as groups, not beside each metric.
    shown = intent.catalog(SNAPSHOT, alike_grouped=True)
    assert all("alike" not in m for m in shown["metrics"])
    assert all(len(group) > 1 for group in shown.get("alike", []))
    monkeypatch.setattr(trim, "TARGET_TOKENS", 200_000)
    # The paths without `alike` never take it out.
    assert "alike" not in sparql.fitted_vocabulary(SNAPSHOT).dropped


def test_a_request_that_cannot_fit_is_refused_before_model_execution(monkeypatch):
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
    calls = len(model.calls)
    monkeypatch.setattr(trim, "TARGET_TOKENS", 1)
    refused = asked()
    assert not refused.sql
    assert "context.too_large" in refused.message
    assert len(model.calls) == calls
