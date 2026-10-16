"""A page's processing tier (docs/web-sources/STRATEGY.md §3), by general signals: its URL
and title, its length, and how much of it is tables, code and links.

    A  definitions and rules    read at full depth
    B  general guide            read for a summary and its key statements
    C  structured, repetitive   release notes, knowledge base articles, FAQs: by code
    D  reference                API references, specifications, code tables: by code
    E  empty or an index        no document; kept in the menu tree

The rules are a table, tried in order, the first that matches deciding, with B when none
does. A site's own table can be given as JSON (`rules_from_json`); nothing in the
defaults names a site.
"""

import json
import re
from dataclasses import asdict, dataclass
from urllib.parse import unquote, urlsplit

TIERS = ("A", "B", "C", "D", "E")
DEFAULT_TIER = "B"

_FENCE = re.compile(r"^\s*(```|~~~)")
_LINK = re.compile(r"!?\[([^\]]*)\]\(([^)\s]*)\)")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_HEADING = re.compile(r"^#{1,6}\s")
_LIST_LINE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")
# Words that state a rule or a definition (a page's share of them is its normative density).
_NORMATIVE = re.compile(
    r"\b(?:must|must not|required|requires|cannot|can't|only if|only when|at least|at most|"
    r"maximum|minimum|limit|limits|is defined as|refers to|means|policy|policies|license|"
    r"licenses|licensing|prerequisite|prerequisites|not supported|supported|restriction|"
    r"restrictions|permission|permissions|eligible|entitle|entitled)\b",
    re.I,
)


@dataclass(frozen=True)
class Signals:
    """What a page's Markdown is made of, in characters (links counted by their words)."""

    chars: int
    text_chars: int
    code_chars: int
    table_chars: int
    link_chars: int
    links: int
    headings: int
    heading_chars: int
    list_lines: int
    normative: int

    @property
    def prose_chars(self) -> int:
        """What the page says besides its headings and its links' words (code and tables
        included): what is left of a page that only lists or points."""
        return max(0, self.text_chars - self.link_chars - self.heading_chars)

    def share(self, part: int) -> float:
        return part / self.text_chars if self.text_chars else 0.0

    def ratios(self) -> dict[str, float]:
        return {
            "code": round(self.share(self.code_chars), 3),
            "table": round(self.share(self.table_chars), 3),
            "link": round(self.share(self.link_chars), 3),
            "normative_per_1k": round(1000 * self.normative / max(1, self.prose_chars), 2),
        }


def signals(markdown: str) -> Signals:
    code = table = links = link_chars = headings = heading_chars = list_lines = 0
    text_parts: list[str] = []
    fenced = False
    for line in markdown.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            code += len(line) + 1
            continue
        if _TABLE_LINE.match(line):
            table += len(_LINK.sub(r"\1", line))
        if _HEADING.match(line):
            headings += 1
            heading_chars += len(re.sub(r"\s*\{#[^}]*\}\s*$", "", line.lstrip("# ")))
        if _LIST_LINE.match(line):
            list_lines += 1
        found = _LINK.findall(line)
        links += len(found)
        link_chars += sum(len(words) for words, _ in found)
        text_parts.append(_LINK.sub(r"\1", line))
    text = "\n".join(text_parts)
    plain = len(" ".join(text.split()))
    return Signals(
        chars=len(markdown),
        text_chars=plain + code,
        code_chars=code,
        table_chars=table,
        link_chars=link_chars,
        links=links,
        headings=headings,
        heading_chars=heading_chars,
        list_lines=list_lines,
        normative=len(_NORMATIVE.findall(text)),
    )


@dataclass(frozen=True)
class TierRule:
    """A rule: every condition it sets holds. Patterns are regular expressions searched
    (case-insensitively) in the URL's path and in the title; sizes are characters of
    text; ratios are shares of the text."""

    tier: str
    reason: str
    path: str | None = None
    title: str | None = None
    max_text: int | None = None
    min_text: int | None = None
    min_code: float | None = None
    min_table: float | None = None
    min_link: float | None = None
    max_prose: int | None = None
    min_normative_per_1k: float | None = None
    # Only a page whose content a script draws (an API reference widget).
    api_widget: bool | None = None

    def matches(self, path: str, title: str, s: Signals, api_widget: bool) -> bool:
        ratios = s.ratios()
        checks = [
            self.path is None or re.search(self.path, path, re.I) is not None,
            self.title is None or re.search(self.title, title, re.I) is not None,
            self.max_text is None or s.text_chars <= self.max_text,
            self.min_text is None or s.text_chars >= self.min_text,
            self.min_code is None or ratios["code"] >= self.min_code,
            self.min_table is None or ratios["table"] >= self.min_table,
            self.min_link is None or ratios["link"] >= self.min_link,
            self.max_prose is None or s.prose_chars <= self.max_prose,
            self.min_normative_per_1k is None
            or ratios["normative_per_1k"] >= self.min_normative_per_1k,
            self.api_widget is None or self.api_widget == api_widget,
        ]
        return all(checks)


_SEGMENT = r"(?:^|/)"
_END = r"(?:/|$|[-_])"

DEFAULT_RULES: tuple[TierRule, ...] = (
    TierRule("D", "api_reference_widget", api_widget=True),
    TierRule("E", "empty", max_prose=40),
    TierRule("E", "index_page", min_link=0.5, max_prose=600),
    TierRule(
        "C",
        "release_notes",
        path=_SEGMENT + r"(?:release-?notes?|changelogs?|change-?log|whats-?new|"
        r"what-s-new|updates|known-issues)" + _END,
    ),
    TierRule("C", "release_notes_title", title=r"\b(?:release notes?|changelog|what'?s new)\b"),
    TierRule("C", "knowledge_base", path=_SEGMENT + r"(?:kbas?|kb|knowledge-?base|kba-\d+)" + _END),
    TierRule("C", "faq", path=_SEGMENT + r"(?:faqs?|frequently-asked-questions)" + _END),
    TierRule("C", "faq_title", title=r"\b(?:faqs?|frequently asked questions)\b"),
    TierRule(
        "D",
        "api_reference",
        path=_SEGMENT + r"(?:api-?reference|api-?docs?|api|apis|reference|javadoc|"
        r"openapi|swagger|sdk-?reference)" + _END,
    ),
    TierRule("D", "api_reference_title", title=r"\bapi\b.*\breference\b|\breference\b.*\bapi\b"),
    # A table of terms is a glossary before it is a reference table.
    TierRule(
        "A",
        "glossary_title",
        title=r"\b(?:glossary|terms|terminology|definitions?|key terms)\b",
    ),
    TierRule("D", "code_heavy", min_code=0.5),
    TierRule("D", "table_heavy", min_table=0.6, min_text=400),
    TierRule(
        "A",
        "definitions_title",
        title=r"\b(?:overview|concepts?|about|introduction|glossary|terms|terminology|"
        r"definitions?|polic(?:y|ies)|licens\w*|requirements?|limitations?|permissions?|"
        r"roles?|what is)\b",
    ),
    TierRule(
        "A",
        "definitions_path",
        path=_SEGMENT + r"(?:glossary|concepts?|overview|policies|licens\w*|"
        r"requirements?|limitations?|permissions?|terms)" + _END,
    ),
    TierRule("A", "normative_density", min_normative_per_1k=4.0, min_text=500),
)


@dataclass(frozen=True)
class Tiered:
    tier: str
    reason: str


def tier_of(
    url: str,
    title: str,
    s: Signals,
    *,
    api_widget: bool = False,
    rules: tuple[TierRule, ...] = DEFAULT_RULES,
) -> Tiered:
    path = unquote(urlsplit(url).path)
    for rule in rules:
        if rule.matches(path, title, s, api_widget):
            return Tiered(rule.tier, rule.reason)
    return Tiered(DEFAULT_TIER, "default_guide")


def rules_from_json(text: str) -> tuple[TierRule, ...]:
    """A site's tier table (a JSON list of TierRule's fields), in place of the defaults."""
    rules = tuple(TierRule(**item) for item in json.loads(text))
    if any(r.tier not in TIERS for r in rules):
        raise ValueError(f"A tier is one of {', '.join(TIERS)}")
    return rules


def rules_as_json(rules: tuple[TierRule, ...] = DEFAULT_RULES) -> list[dict[str, object]]:
    return [{k: v for k, v in asdict(r).items() if v is not None} for r in rules]
