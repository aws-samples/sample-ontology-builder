"""What a web source would cost to read, before and after it is fetched: tokens at four
characters each, model calls at one a section (core.documents.prepare's
MAX_SECTION_CHARS), and the price under each scenario's model and depth per tier.

The prices are core.bedrock's (per million tokens, STRATEGY.md §0's too). The depth of a
reading is its output tokens per token of page text. The document reading (read_segment)
was measured on 90 pages (STRATEGY.md §10): Sonnet 5.5 writes about 3.3 times what it
reads, Haiku 5.5 about 6.6; a summary with its key statements is assumed a third. Every
call also sends the fixed prompt (system prompt, tool schema, the ontology), about 6,800
tokens, and the reading path sends it with no cache point: at the input price unless
`prompt_cached`."""

from dataclasses import asdict, dataclass, field
from math import ceil

from core.bedrock import Price, price_of
from core.documents.prepare import MAX_SECTION_CHARS

CHARS_PER_TOKEN = 4
# Before a page is fetched its length is unknown: STRATEGY.md §0's mean source page.
ASSUMED_PAGE_CHARS = 4800


# The models a tier may be read by, priced by core.bedrock's one table.
MODELS = {
    "sonnet": "global.anthropic.claude-sonnet-5-5",
    "haiku": "global.anthropic.claude-haiku-5-5",
}


def _price(model: str) -> Price:
    """A model's price: by its short name here, or by its Bedrock id."""
    price = price_of(MODELS.get(model, model))
    if price is None:
        raise ValueError(f"No price for {model}: core.bedrock.PRICES")
    return price


@dataclass(frozen=True)
class Reading:
    """How a tier's pages are read: by which model (a short name here, or a Bedrock id)
    and how deep, or by code (None)."""

    model: str | None
    output_per_input: float = 0.0


# What the document reading (read_segment) writes per token of page text, by model, as
# measured (STRATEGY.md §10: tiers A, B and C, 30 pages each): the depth a configured
# tier is estimated at.
DEPTH = {"sonnet": 3.3, "haiku": 6.6}
FULL = DEPTH["sonnet"]
SUMMARY = 0.33


def depth_of(model: str) -> float:
    """A model's depth, by its short name or its Bedrock id."""
    return next((d for name, d in DEPTH.items() if name in model), FULL)


@dataclass(frozen=True)
class Scenario:
    name: str
    tiers: dict[str, Reading]


SCENARIOS = (
    Scenario("all_sonnet_full", {t: Reading("sonnet", FULL) for t in "ABCDE"}),
    Scenario(
        "tiered",
        {
            "A": Reading("sonnet", FULL),
            "B": Reading("haiku", SUMMARY),
            "C": Reading(None),
            "D": Reading(None),
            "E": Reading(None),
        },
    ),
)


@dataclass(frozen=True)
class Assumptions:
    prompt_tokens_per_call: int = 6800
    # Whether the fixed prompt is read from the prompt cache (the reading path has no
    # cache point yet: it is not).
    prompt_cached: bool = False
    concurrency: int = 8
    seconds_per_call: float = 25.0
    fetch_per_second: float = 3.0


DEFAULT = Assumptions()


def tokens(chars: int) -> int:
    return ceil(chars / CHARS_PER_TOKEN)


def calls(chars: int) -> int:
    return max(1, ceil(chars / MAX_SECTION_CHARS))


@dataclass
class Cost:
    scenario: str
    calls: int = 0
    input_tokens: int = 0
    prompt_cache_tokens: int = 0
    output_tokens: int = 0
    dollars: float = 0.0
    hours: float = 0.0
    by_tier: dict[str, dict[str, float]] = field(default_factory=dict)


def cost(pages: list[tuple[str, int]], scenario: Scenario, assume: Assumptions = DEFAULT) -> Cost:
    """The cost of reading `pages` (tier, Markdown characters) the scenario's way."""
    out = Cost(scenario.name)
    for tier, chars in pages:
        reading = scenario.tiers.get(tier, Reading(None))
        row = out.by_tier.setdefault(tier, {"pages": 0, "calls": 0, "dollars": 0.0})
        row["pages"] += 1
        if reading.model is None:
            continue
        price = _price(reading.model)
        made = calls(chars)
        read = tokens(chars)
        written = ceil(read * reading.output_per_input)
        cached = made * assume.prompt_tokens_per_call
        prompt = price.read if assume.prompt_cached else price.input
        dollars = (read * price.input + cached * prompt + written * price.output) / 1_000_000
        out.calls += made
        out.input_tokens += read
        out.prompt_cache_tokens += cached
        out.output_tokens += written
        out.dollars += dollars
        row["calls"] += made
        row["dollars"] += dollars
    out.dollars = round(out.dollars, 4)
    for row in out.by_tier.values():
        row["dollars"] = round(row["dollars"], 4)
    out.hours = round(out.calls * assume.seconds_per_call / assume.concurrency / 3600, 2)
    return out


def costs(pages: list[tuple[str, int]], assume: Assumptions = DEFAULT) -> list[Cost]:
    return [cost(pages, s, assume) for s in SCENARIOS]


def assumptions_said(assume: Assumptions = DEFAULT) -> dict[str, object]:
    return {
        **asdict(assume),
        "chars_per_token": CHARS_PER_TOKEN,
        "section_chars": MAX_SECTION_CHARS,
        "assumed_page_chars_before_fetch": ASSUMED_PAGE_CHARS,
        "prices_per_million": {k: asdict(_price(k)) for k in MODELS},
        "scenarios": {s.name: {t: asdict(r) for t, r in s.tiers.items()} for s in SCENARIOS},
    }


def percentiles(values: list[int], points: tuple[int, ...] = (50, 90, 99)) -> dict[str, int]:
    """Nearest-rank percentiles, and the largest."""
    if not values:
        return {**{f"p{p}": 0 for p in points}, "max": 0}
    ordered = sorted(values)
    said = {f"p{p}": ordered[max(0, ceil(p / 100 * len(ordered)) - 1)] for p in points}
    said["max"] = ordered[-1]
    return said
