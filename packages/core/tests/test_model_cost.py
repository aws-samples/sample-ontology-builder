"""What a model call cost, said the same way on every question path: the tokens read
fresh, read from the cache, written to it (the dearest part of a cold question), and
answered; and in dollars by the one price table the reports use too."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.bedrock import PRICES, tokens_of, usd
from knoria_core.query import direct, intent, review, sparql

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country

USAGE = {
    "inputTokens": 10,
    "cacheReadInputTokens": 900,
    "cacheWriteInputTokens": 40_000,
    "outputTokens": 5,
}


class Cold(FakeModel):
    def converse(self, **request):
        return super().converse(**request) | {"usage": USAGE}


def test_a_call_s_tokens_name_what_it_wrote_to_the_cache():
    assert tokens_of(USAGE) == {"input": 10, "cached": 900, "written": 40_000, "output": 5}
    assert tokens_of({}) == {"input": 0, "cached": 0, "written": 0, "output": 0}


def test_its_dollars_are_the_price_table_s():
    tokens = tokens_of(USAGE)
    assert usd(tokens) == pytest.approx(
        (
            10 * PRICES["input"]
            + 900 * PRICES["read"]
            + 40_000 * PRICES["write"]
            + 5 * PRICES["output"]
        )
        / 1e6
    )


def test_the_question_paths_count_what_they_wrote(monkeypatch):
    spec = {"query_spec": by_country().model_dump(mode="json")}
    _, said = intent.to_spec("매출", SNAPSHOT, Cold(spec), "m", date(2026, 9, 30))
    assert said["written"] == 40_000

    for module in (sparql, direct):
        sources = [n for n in dir(module) if n.startswith("_tokens") or n == "tokens_of"]
        assert "tokens_of" in sources, module.__name__  # the one reading of usage
    assert "tokens_of" in dir(review)


def test_the_reports_price_by_the_same_table():
    sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
    import model_budget

    assert model_budget.PRICES is PRICES
