"""A page's processing tier (docs/web-sources/STRATEGY.md §3), by general signals: its
length, how much of it is tables, code and links, and how its sections are made (headings
that are versions or dates, headings that are questions, terms each with what it is).

    A  definitions and rules    read at full depth
    B  general guide            read for a summary and its key statements
    C  structured, repetitive   release notes, knowledge base articles, FAQs: by code
    D  reference                API references, specifications, code tables: by code
    E  empty or an index        no document; kept in the menu tree

The rules are a table, tried in order, the first that matches deciding, with B when none
does. A site's own table can be given as JSON (`rules_from_json`), with patterns of its
URLs and titles; the defaults name no site and no word of any language: a page's
structure alone decides them.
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
# A section heading (below the page's title), its words after its marks and its anchor.
_SECTION = re.compile(r"^#{2,6}\s+(.*?)(?:\s*\{#[^}]*\})?\s*$")
# A version a heading is (26.10, v3.2.1): digits joined by dots.
_VERSION = re.compile(r"(?<![\w.])v?\d+(?:\.\d+)+(?![\w.])", re.I)
# A line that opens with a bold term and goes on to say what it is (**Kiosk**: …).
_BOLD_LEAD = re.compile(r"^\s*(?:[-*+]\s+|\d+\.\s+)?\*\*([^*]{1,60})\*\*\s*[:\-\u2013\u2014]?\s*\S")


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
    # Section headings that are a version or a date (a release's notes), and those that
    # are a question (a FAQ's), of `sections` headings below the title.
    sections: int = 0
    dated_sections: int = 0
    question_sections: int = 0
    # Terms each said with what it is: a section whose first line names its heading's
    # word, a line opening with a bold term, a row of a two-column table; of `items`
    # (sections, list lines and table rows) a page could hold them in.
    defined: int = 0
    items: int = 0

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
            "dated_sections": round(self.dated_sections / self.sections, 3)
            if self.sections
            else 0.0,
            "question_sections": (
                round(self.question_sections / self.sections, 3) if self.sections else 0.0
            ),
            "defined": round(self.defined / self.items, 3) if self.items else 0.0,
        }


def _dated(words: str) -> bool:
    from core.web.page import date_in

    return bool(_VERSION.search(words)) or date_in(words) is not None


def signals(markdown: str) -> Signals:
    code = table = links = link_chars = headings = heading_chars = list_lines = 0
    sections = dated = questions = defined = items = 0
    text_parts: list[str] = []
    fenced = False
    # The section whose first line is still to come (its heading's words), and the
    # current table's width (its header's cells; 0 outside a table).
    opened: str | None = None
    width = 0
    for line in markdown.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            code += len(line) + 1
            continue
        plain_line = _LINK.sub(r"\1", line)
        if _TABLE_LINE.match(line):
            table += len(plain_line)
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if re.fullmatch(r"[\s|:-]*-{3,}[\s|:-]*", line):
                pass
            elif not width:
                width = len(cells)
            else:
                items += 1
                defined += width == 2 and len(cells) == 2 and all(cells)
        else:
            width = 0
        if _HEADING.match(line):
            headings += 1
            heading_chars += len(re.sub(r"\s*\{#[^}]*\}\s*$", "", line.lstrip("# ")))
            section = _SECTION.match(line)
            if section:
                words = section.group(1).strip()
                sections += 1
                items += 1
                dated += _dated(words)
                questions += words.endswith(("?", "\uff1f"))
                opened = words
                found = _LINK.findall(line)
                links += len(found)
                link_chars += sum(len(w) for w, _ in found)
                text_parts.append(plain_line)
                continue
        elif line.strip() and opened is not None and not _TABLE_LINE.match(line):
            key = " ".join(opened.casefold().split())
            defined += len(key) >= 2 and key in " ".join(plain_line.casefold().split())
            opened = None
        if _LIST_LINE.match(line):
            list_lines += 1
            items += 1
        if _BOLD_LEAD.match(line) and not _HEADING.match(line):
            defined += 1
            items += not _LIST_LINE.match(line)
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
        sections=sections,
        dated_sections=dated,
        question_sections=questions,
        defined=defined,
        items=items,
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
    # Of its section headings (at least `min_sections`), the share that are a version or
    # a date, and that are a question; of its items, the share that are terms defined.
    min_sections: int | None = None
    min_dated_sections: float | None = None
    min_question_sections: float | None = None
    min_defined: float | None = None
    min_defined_count: int | None = None
    # Only a page whose content a script draws (an API reference widget).
    api_widget: bool | None = None
    # Only a page holding a form asking for a password (a sign-in page).
    password_form: bool | None = None

    def matches(
        self, path: str, title: str, s: Signals, api_widget: bool, password_form: bool = False
    ) -> bool:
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
            self.min_sections is None or s.sections >= self.min_sections,
            self.min_dated_sections is None or ratios["dated_sections"] >= self.min_dated_sections,
            self.min_question_sections is None
            or ratios["question_sections"] >= self.min_question_sections,
            self.min_defined is None or ratios["defined"] >= self.min_defined,
            self.min_defined_count is None or s.defined >= self.min_defined_count,
            self.api_widget is None or self.api_widget == api_widget,
            self.password_form is None or self.password_form == password_form,
        ]
        return all(checks)


DEFAULT_RULES: tuple[TierRule, ...] = (
    TierRule("D", "api_reference_widget", api_widget=True),
    TierRule("E", "sign_in", password_form=True),
    TierRule("E", "empty", max_prose=40),
    TierRule("E", "index_page", min_link=0.5, max_prose=600),
    # A release's notes: sections that are each a version or a date.
    TierRule("C", "dated_sections", min_sections=3, min_dated_sections=0.5),
    # A FAQ: sections that are each a question.
    TierRule("C", "question_sections", min_sections=3, min_question_sections=0.5),
    # A table of terms is a glossary before it is a reference table.
    TierRule("A", "defined_terms", min_defined=0.5, min_defined_count=5),
    TierRule("D", "code_heavy", min_code=0.5),
    TierRule("D", "table_heavy", min_table=0.6, min_text=400),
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
    password_form: bool = False,
    rules: tuple[TierRule, ...] = DEFAULT_RULES,
) -> Tiered:
    path = unquote(urlsplit(url).path)
    for rule in rules:
        if rule.matches(path, title, s, api_widget, password_form):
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
