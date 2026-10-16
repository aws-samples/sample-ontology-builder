"""What a web source would read, before any page body is fetched: its sections (the first
path levels under the start URL's folder) with their page counts and lastmod ranges, and
an estimate of the tokens, money and time of reading them."""

from dataclasses import dataclass, field
from math import ceil
from typing import Any
from urllib.parse import unquote, urlsplit

from core.web import estimate


@dataclass
class Section:
    name: str
    pages: int = 0
    first: str | None = None
    last: str | None = None
    children: dict[str, Section] = field(default_factory=dict)

    def add(self, lastmod: str | None) -> None:
        self.pages += 1
        day = (lastmod or "")[:10] or None
        if day:
            self.first = min(self.first or day, day)
            self.last = max(self.last or day, day)

    def said(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "pages": self.pages,
            "lastmod": [self.first, self.last] if self.first else None,
            "children": [c.said() for c in sorted(self.children.values(), key=lambda c: -c.pages)],
        }


def tree(pages: list[tuple[str, str | None]], prefix: str, levels: int = 2) -> Section:
    """The pages (URL, lastmod) under `prefix`, counted by their first `levels` folders."""
    root = Section(prefix)
    for url, lastmod in pages:
        path = unquote(urlsplit(url).path)
        rest = path[len(prefix) :] if path.startswith(prefix) else path.lstrip("/")
        parts = [p for p in rest.split("/") if p][:levels]
        node = root
        node.add(lastmod)
        for part in parts:
            node = node.children.setdefault(part, Section(part))
            node.add(lastmod)
    return root


def lines(section: Section, depth: int = 0) -> list[str]:
    """The tree as text, a line a section."""
    span = f"  {section.first}..{section.last}" if section.first else ""
    out = [f"{'  ' * depth}{section.name}  {section.pages}{span}"]
    for child in sorted(section.children.values(), key=lambda c: -c.pages):
        out += lines(child, depth + 1)
    return out


def guess(page_count: int, assume: estimate.Assumptions = estimate.DEFAULT) -> dict[str, Any]:
    """An estimate before fetching: every page assumed of the mean length, every one read
    each scenario's way as if of tier A and B (no tier is known yet: the upper bound)."""
    chars = estimate.ASSUMED_PAGE_CHARS
    full = estimate.cost([("A", chars)] * page_count, estimate.SCENARIOS[0], assume)
    return {
        "pages": page_count,
        "assumed_chars_per_page": chars,
        "tokens": estimate.tokens(chars) * page_count,
        "fetch_minutes": round(ceil(page_count / assume.fetch_per_second) / 60, 1),
        "upper_bound_all_sonnet_full": {"dollars": full.dollars, "hours": full.hours},
    }
