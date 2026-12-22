"""What a model call costs and how much it may write: a Converse response's usage counted
as every path counts it, its price by the model that answered, and the output ceilings.
The client is made in adapters.models.bedrock."""

import re
from dataclasses import dataclass
from typing import Any

# The most a Claude 5.5 model writes in one answer: maxTokens 128000 is taken by Sonnet,
# Opus and Haiku 5.5 and 128001 refused.
MAX_OUTPUT_TOKENS = 128_000
# The ceiling of a call whose answer grows with what it reads: a page's description and
# transcription, a batch's extraction, a table's interpretation, a batch of translations.
# Below the model's most for two reasons:
# - time: Sonnet 5.5 wrote a dense Korean extraction at 134 to 144 tokens a second (14k to
#   45k tokens out). 128k is about 15 minutes, the worker's whole 900 s; 32k is about 4,
#   inside a call's read timeout (LONG_CALL_READ_S), with room in the same invocation for
#   the halves a cut batch is asked again as (core.documents.extract.extract_split);
# - quota: a request takes its input and its maxTokens from the model's tokens-a-minute
#   quota as it starts (Bedrock's token burndown; Sonnet 5.5's global quota is 6M a
#   minute, shared with the questions). A document's peak is about 72 calls at once (8
#   batches, each reading up to 8 pages, then extracting): some 3M at 32k, some 10M at
#   128k, which would be throttled as it starts.
# What does not fit is split, not cut: a batch is extracted in halves, a page described
# compactly (core.documents).
LONG_OUTPUT_TOKENS = 32_000
# A page's reading, which ends in no extraction (a page image read as a whole: its
# summary, key information, figures): measured (Sonnet 5.5, 171 page reads of a
# synthetic collection) at 1,099 tokens on average, 2,720 at p95, 5,956 at most, none
# over 8k. One cut is described again compactly (pages.compact). 30 at once reserve some
# 0.4M of the 6M a minute at it, 1.1M at LONG_OUTPUT_TOKENS.
PAGE_OUTPUT_TOKENS = 8_000
# A page image's transcription (its words as written, no compact form to fall back to):
# measured at 837 at most on synthetic scans; a dense real page writes a few thousand.
TRANSCRIPTION_TOKENS = 16_000
# How long a call writing up to LONG_OUTPUT_TOKENS waits for its answer (Converse answers
# whole, at the end): 32k at 80 tokens a second, well under the speed measured.
LONG_CALL_READ_S = 420
# The ceilings of the calls a question makes (and the probes and shape names asked beside
# them), whose answer is of a known, bounded size. The 5.5 models reason before they
# answer, unasked, and the reasoning is written from the same maxTokens: a ceiling sized
# for the answer alone is eaten. Linking's table list at 400 was cut on a live 202-table
# catalog 2 of 2 on Sonnet 5.5, and on a 201-table synthetic one 9 of 12 on Haiku 5.5 and
# 1 of 12 on Sonnet; review's verdict at 600, 1 of 3 on Haiku. A cut answer is no answer:
# linking falls back to BM25 alone, review lets the answer be (the cut is said:
# adapters.models.forced_tool.cut).
# Each is a few times the most measured with every 5.5 model, and bounded:
# - time: a question's call waits 120 s for its answer (adapters.models.bedrock
#   QUESTION_CONFIG), an evaluation's grade 60 s (adapters.models.evaluation): at 80
#   tokens a second, under the speeds measured, 8k is 100 s and 4k 50 s, each written
#   within its wait;
# - quota: a request takes its maxTokens from the tokens-a-minute quota as it starts
#   (LONG_OUTPUT_TOKENS). A question's calls are made one after another, so it holds at
#   most one ceiling at a time, beside an input of up to 50k (the intent prompt over a
#   linked catalog): its reservation is the prompt's, not the ceiling's.
# An answer of a few fields: linking's table list, review's verdict, a term drafted from
# a person's words, an evaluation's grade, a page region read again (a document's
# read_region, core.documents.page_tools). The most measured: 657 (a term, Haiku 5.5).
SHORT_ANSWER_TOKENS = 4_000
# An answer that is a whole reading: intent's QuerySpec, direct's SQL, a SPARQL query,
# the shape names gathered, the probes written, a document's overview (at most 30
# findings; one cut is asked again for 6, core.documents.overview). The most measured:
# 3,223 (intent, Haiku 5.5).
READING_ANSWER_TOKENS = 8_000
# A turn of an SQL writer that may look at the data first (core.query.explore): it works
# out a calculation of several steps before it writes it. One written at once is as long
# as READING_ANSWER_TOKENS' (record_sql: 7,930 at most of 1,346 stored calls, 3,968 at
# p90); twice that is room for the reasoning between looks. Waited for by a client of its
# own (adapters.models.bedrock.exploring_client), past a question call's 120 s; one cut at
# it is asked once more at LONG_OUTPUT_TOKENS.
EXPLORING_ANSWER_TOKENS = 16_000


@dataclass(frozen=True)
class Price:
    """Dollars a million tokens of one model: read fresh, written to the cache, read from
    it, and answered."""

    input: float
    write: float
    read: float
    output: float


def cached_at(input: float, output: float) -> Price:
    """A model's price with Bedrock's prompt-cache pricing: a cache write is 1.25 times an
    input token, a cache read a tenth of one."""
    return Price(input, input * 1.25, input * 0.1, output)


# Bedrock's on-demand prices; none is read from AWS here. Each says where it comes from. A
# model not here has no price: its cost is said as unknown, never as another model's (usd).
# The Claude 5 and 5.5 models: the account's Bedrock price table (USD a million
# tokens; a cache write at the 5-minute cache's price, the cache the paths use).
HAIKU_5_5 = Price(input=0.11, write=0.1375, read=0.011, output=0.55)
SONNET_5_5 = Price(input=2.20, write=2.75, read=0.11, output=11.00)
OPUS_5_5 = Price(input=4.40, write=5.50, read=0.22, output=22.00)
SONNET_5 = Price(input=2.20, write=2.75, read=0.22, output=11.00)
OPUS_5 = Price(input=5.50, write=6.875, read=0.55, output=27.50)
# The judge model's on-demand price, $1 in / $5 out (scripts/knowledge_vs_reference.py).
HAIKU_4_5 = cached_at(1.0, 5.0)

# By the model's own id (a Bedrock model id, its inference-profile prefix dropped: model).
# The models no longer asked keep their price: stored questions and runs name them.
PRICES: dict[str, Price] = {
    "anthropic.claude-sonnet-5-5": SONNET_5_5,
    "anthropic.claude-opus-5-5": OPUS_5_5,
    "anthropic.claude-haiku-5-5": HAIKU_5_5,
    "anthropic.claude-sonnet-5": SONNET_5,
    "anthropic.claude-opus-5": OPUS_5,
    "anthropic.claude-haiku-4-5-20251001-v1:0": HAIKU_4_5,
}

# A cross-region inference profile's prefix (global., us., apac., ...): the profile routes
# to the model it names, priced as that model.
_PROFILE = re.compile(r"^[a-z]{2,6}\.(?=anthropic\.)")


def model(model_id: str) -> str:
    """The model `model_id` calls: an inference profile's prefix dropped."""
    return _PROFILE.sub("", model_id)


def price_of(model_id: str) -> Price | None:
    """`model_id`'s price (a model or its inference profile); None: not known."""
    return PRICES.get(model(model_id))


def tokens_of(usage: dict[str, Any]) -> dict[str, int]:
    """A Converse response's usage as every path counts it: read fresh, read from the
    cache, written to it (a cold question's dearest part), and answered."""
    return {
        "input": usage.get("inputTokens", 0),
        "cached": usage.get("cacheReadInputTokens", 0),
        "written": usage.get("cacheWriteInputTokens", 0),
        "output": usage.get("outputTokens", 0),
    }


def usd(tokens: dict[str, int], model_id: str) -> float | None:
    """What `tokens` (tokens_of, or their sum) cost at `model_id`'s price; None: the
    model has no price here (said as unknown, not priced as another)."""
    price = price_of(model_id)
    if price is None:
        return None
    return (
        tokens.get("input", 0) * price.input
        + tokens.get("cached", 0) * price.read
        + tokens.get("written", 0) * price.write
        + tokens.get("output", 0) * price.output
    ) / 1e6
