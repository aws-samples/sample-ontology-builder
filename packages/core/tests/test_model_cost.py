"""What a model call cost, said the same way on every question path: the tokens read
fresh, read from the cache, written to it (the dearest part of a cold question), and
answered; and in dollars by the one price table the reports use too, at the price of the
model that answered (an unknown model is said unknown, never priced as another)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.bedrock import PRICES, price_of, tokens_of, usd
from core.query import direct, intent, review, sparql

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


SONNET = "global.anthropic.claude-sonnet-5-5"
OPUS = "global.anthropic.claude-opus-5-5"
HAIKU = "global.anthropic.claude-haiku-5-5"


def test_its_dollars_are_its_model_s_price():
    tokens = tokens_of(USAGE)
    for model in (SONNET, OPUS, HAIKU):
        price = PRICES[model.removeprefix("global.")]
        assert usd(tokens, model) == pytest.approx(
            (10 * price.input + 900 * price.read + 40_000 * price.write + 5 * price.output) / 1e6
        )
    assert usd(tokens, OPUS) > usd(tokens, SONNET) > usd(tokens, HAIKU)  # type: ignore[operator]


def test_a_profile_is_priced_as_the_model_it_routes_to():
    for profile in ("global.", "us.", "apac.", ""):
        assert (
            price_of(f"{profile}anthropic.claude-sonnet-5-5")
            == PRICES["anthropic.claude-sonnet-5-5"]
        )


def test_a_model_no_longer_asked_keeps_its_price():
    """Stored questions and runs name the models asked before the 5.5 ones."""
    for model in ("global.anthropic.claude-sonnet-5", "global.anthropic.claude-opus-5"):
        assert usd(tokens_of(USAGE), model) is not None


def test_a_model_without_a_price_is_said_unknown_not_priced_as_another():
    assert price_of("global.anthropic.claude-sonnet-9") is None
    assert usd(tokens_of(USAGE), "global.anthropic.claude-sonnet-9") is None
    assert usd(tokens_of(USAGE), "") is None


def test_the_question_paths_count_what_they_wrote():
    today = date(2026, 9, 30)
    spec = {"query_spec": by_country().model_dump(mode="json")}
    refused = {"answerable": False, "reason": "없음"}
    _, by_spec = intent.to_spec("매출", SNAPSHOT, Cold(spec), "m", today)
    _, by_sparql = sparql.to_sparql("매출", SNAPSHOT, Cold(refused), "m", today)
    _, by_sql = direct.write_sql("매출", SNAPSHOT, Cold(refused), "m", today)
    assert by_spec["written"] == by_sparql["written"] == by_sql["written"] == 40_000
    assert "tokens_of" in dir(review)  # the one reading of usage


def test_the_reports_price_by_the_same_table():
    sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
    import gold_derive
    import model_budget

    assert model_budget.priced(SONNET) is PRICES["anthropic.claude-sonnet-5-5"]
    assert gold_derive.price_of is price_of
